# -*- coding: utf-8 -*-
"""局域网地址探测与投屏访问基址解析（纯标准库实现）。"""

import ipaddress
import os
import re
import socket
import subprocess
from urllib.parse import urlsplit, urlunsplit


_LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '::1', '0.0.0.0'}
_VIRTUAL_ADAPTER_HINTS = (
    'docker', 'wsl', 'hyper-v', 'vethernet', 'vmware', 'virtualbox', 'vbox',
    'virbr', 'veth', 'br-', 'bridge', 'tailscale', 'zerotier', 'openvpn',
    'tun', 'tap', 'loopback',
)
_UDP_PROBE_TARGETS = (
    ('192.168.255.255', 1),
    ('10.255.255.255', 1),
    ('172.16.255.255', 1),
)


def _hostname_from_value(value: str) -> str:
    raw = str(value or '').strip().lower()
    if not raw:
        return ''
    if '://' in raw:
        parsed = urlsplit(raw)
        return (parsed.hostname or '').strip('[]')
    if raw.startswith('['):
        end = raw.find(']')
        return raw[1:end] if end > 0 else raw.strip('[]')
    return raw.split(':', 1)[0].strip('[]')


def is_loopback_host(host: str) -> bool:
    """判断 host/URL 是否指向本机回环或不可路由地址。"""
    hostname = _hostname_from_value(host)
    if not hostname:
        return True
    if hostname in _LOOPBACK_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(hostname)
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return hostname.endswith('.localhost')


def _is_usable_lan_ipv4(ip_str: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(str(ip_str).strip())
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return False
    if ip.is_private:
        return True
    return ip in ipaddress.ip_network('100.64.0.0/10')


def _adapter_is_virtual(name: str) -> bool:
    lowered = str(name or '').lower()
    return any(hint in lowered for hint in _VIRTUAL_ADAPTER_HINTS)


def _lan_sort_key(item):
    ip_str, adapter = item
    ip = ipaddress.IPv4Address(ip_str)
    octets = ip.packed
    if octets[0] == 192 and octets[1] == 168:
        subnet_rank = 0
    elif octets[0] == 10:
        subnet_rank = 1
    elif octets[0] == 172 and 16 <= octets[1] <= 31:
        subnet_rank = 2
    else:
        subnet_rank = 3
    return (1 if _adapter_is_virtual(adapter) else 0, subnet_rank, ip_str, adapter)


def parse_windows_ipconfig_ipv4(output: str) -> list:
    """仅从网卡段落的 IPv4 字段提取本机地址，忽略网关和 DNS。"""
    result = []
    adapter = ''
    for raw_line in str(output or '').splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if not raw_line[:1].isspace() and stripped.endswith(':'):
            adapter = stripped[:-1].strip()
            continue
        if 'gateway' in stripped.lower() or '网关' in stripped or 'dns' in stripped.lower():
            continue
        match = re.match(
            r'^\s*(?:Autoconfiguration\s+)?IPv4(?:\s+Address|\s*地址)?[^:：]*[:：]\s*'
            r'([0-9]{1,3}(?:\.[0-9]{1,3}){3})',
            stripped,
            flags=re.IGNORECASE,
        )
        if match and _is_usable_lan_ipv4(match.group(1)):
            result.append((match.group(1), adapter))
    return result


def parse_linux_ip_addr_ipv4(output: str) -> list:
    result = []
    for line in str(output or '').splitlines():
        match = re.match(
            r'^\s*\d+:\s+([^:\s]+)(?:@[^:\s]+)?\s+inet\s+'
            r'([0-9]{1,3}(?:\.[0-9]{1,3}){3})/',
            line,
        )
        if match and _is_usable_lan_ipv4(match.group(2)):
            result.append((match.group(2), match.group(1)))
    return result


def _discover_interface_ipv4() -> dict:
    found = {}
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if _is_usable_lan_ipv4(ip):
                found.setdefault(ip, '')
    except OSError:
        pass

    if os.name == 'nt':
        cmds = [['ipconfig']]
        parser = parse_windows_ipconfig_ipv4
    else:
        cmds = [['ip', '-4', '-o', 'addr', 'show']]
        parser = parse_linux_ip_addr_ipv4
    for cmd in cmds:
        try:
            output = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True, timeout=1.5)
        except Exception:
            continue
        for ip, adapter in parser(output):
            if not found.get(ip):
                found[ip] = adapter
    return found


def detect_lan_ipv4() -> str:
    """通过 UDP 路由选择探测默认局域网出口，不发送应用数据包。"""
    for probe_target in _UDP_PROBE_TARGETS:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.2)
            sock.connect(probe_target)
            ip = sock.getsockname()[0]
            if _is_usable_lan_ipv4(ip):
                return ip
        except OSError:
            continue
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    return ''


def list_lan_ipv4_candidates(include_udp_probe: bool = True) -> list:
    """列出本机私网 IPv4，优先物理网卡与常见局域网网段。"""
    found = _discover_interface_ipv4()
    primary = detect_lan_ipv4() if include_udp_probe else ''
    if primary:
        found.setdefault(primary, '')
    ordered = sorted(found.items(), key=_lan_sort_key)
    return [ip for ip, _adapter in ordered]


def normalize_public_origin(raw: str) -> str:
    """校验并规范化投屏访问基址；非法值返回空串。"""
    text = str(raw or '').strip()
    if not text:
        return ''
    if any(ord(char) < 32 or char.isspace() for char in text):
        return ''
    if '#' in text or '?' in text:
        return ''
    if '://' in text and not re.match(r'^https?://', text, flags=re.IGNORECASE):
        return ''
    if not re.match(r'^https?://', text, flags=re.IGNORECASE):
        text = 'http://' + text

    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        return ''
    scheme = parsed.scheme.lower()
    if scheme not in ('http', 'https') or not parsed.hostname:
        return ''
    if parsed.username is not None or parsed.password is not None:
        return ''
    if port is not None and not (1 <= port <= 65535):
        return ''

    host = parsed.hostname.rstrip('.')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not re.fullmatch(
            r'(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)'
            r'(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*',
            host,
        ):
            return ''

    path = parsed.path or ''
    if path:
        if not path.startswith('/') or '..' in path.split('/'):
            return ''
        path = re.sub(r'/+', '/', path).rstrip('/')
    host_part = f'[{host}]' if ':' in host else host
    netloc = host_part + (f':{port}' if port is not None else '')
    return urlunsplit((scheme, netloc, path, '', ''))


def _request_parts(request_host_url: str, fallback_port: str):
    raw = str(request_host_url or '').strip()
    if not raw:
        raw = 'http://127.0.0.1/'
    if '://' not in raw:
        raw = 'http://' + raw
    try:
        parsed = urlsplit(raw)
        parsed_port = parsed.port
    except ValueError:
        parsed = urlsplit('http://127.0.0.1/')
        parsed_port = None
    scheme = parsed.scheme.lower() if parsed.scheme in ('http', 'https') else 'http'
    hostname = parsed.hostname or '127.0.0.1'
    port = parsed_port
    if port is None and is_loopback_host(hostname) and fallback_port:
        try:
            port = int(str(fallback_port))
        except (TypeError, ValueError):
            port = None
    if port is not None and not (1 <= port <= 65535):
        port = None
    default_port = (scheme == 'http' and port == 80) or (scheme == 'https' and port == 443)
    host_part = f'[{hostname}]' if ':' in hostname else hostname
    netloc = host_part + (f':{port}' if port is not None and not default_port else '')
    port_suffix = '' if default_port or port is None else f':{port}'
    path = (parsed.path or '').rstrip('/')
    return scheme, hostname, netloc, port_suffix, path


def resolve_screen_base_url(
    request_host_url: str,
    configured_origin: str = '',
    fallback_port: str = '5000',
) -> dict:
    """按“手动锁定 > 非回环请求 > 自动探测”解析局域网投屏基址。"""
    scheme, req_host, req_netloc, port_suffix, req_path = _request_parts(
        request_host_url, fallback_port
    )
    candidates = list_lan_ipv4_candidates()
    candidate_origins = [
        f'{scheme}://{ip}{port_suffix}{req_path}' for ip in candidates
    ]

    fixed = normalize_public_origin(configured_origin)
    if fixed:
        fixed_parts = urlsplit(fixed)
        if not fixed_parts.path and req_path:
            fixed = urlunsplit((
                fixed_parts.scheme,
                fixed_parts.netloc,
                req_path,
                '',
                '',
            ))
        fixed_host = urlsplit(fixed).hostname or ''
        return {
            'origin': fixed,
            'source': 'configured',
            'is_loopback': is_loopback_host(fixed_host),
            'candidates': candidate_origins,
            'detected_ip': candidates[0] if candidates else '',
        }

    if req_netloc and not is_loopback_host(req_host):
        return {
            'origin': f'{scheme}://{req_netloc}{req_path}',
            'source': 'request',
            'is_loopback': False,
            'candidates': candidate_origins,
            'detected_ip': candidates[0] if candidates else '',
        }

    if candidates:
        return {
            'origin': f'{scheme}://{candidates[0]}{port_suffix}{req_path}',
            'source': 'detected_lan',
            'is_loopback': False,
            'candidates': candidate_origins,
            'detected_ip': candidates[0],
        }

    return {
        'origin': f'{scheme}://{req_netloc}{req_path}',
        'source': 'loopback_fallback',
        'is_loopback': True,
        'candidates': [],
        'detected_ip': '',
    }
