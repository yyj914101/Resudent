# -*- coding: utf-8 -*-
"""Patch 232 集成回归：投放区守卫、局域网投屏地址、离线二维码与大屏驾驶舱。"""

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest

from utils.net_utils import (
    detect_lan_ipv4,
    is_loopback_host,
    list_lan_ipv4_candidates,
    normalize_public_origin,
    parse_windows_ipconfig_ipv4,
    resolve_screen_base_url,
)
from utils.qr_svg import render_qr_svg


ROOT = Path(__file__).resolve().parent.parent


def _balanced_block(text, open_index, opener='{', closer='}'):
    depth = 0
    quote = ''
    escaped = False
    for index in range(open_index, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = ''
            continue
        if char in ('"', "'", '`'):
            quote = char
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[open_index + 1:index], index + 1
    return '', open_index


def _inline_handler(code, start):
    tail = code[start:]
    function_match = re.match(r'\s*function\s*(?:[A-Za-z_$][\w$]*)?\s*\([^)]*\)\s*\{', tail)
    arrow_match = re.match(r'\s*(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>\s*\{', tail)
    match = function_match or arrow_match
    if not match:
        return None
    brace = start + match.end() - 1
    body, _end = _balanced_block(code, brace)
    return body


def _drop_click_handlers(code):
    call_pattern = re.compile(
        r'(?P<target>\$\([^)]*\)|\$[A-Za-z_$][\w$]*|document\.getElementById\([^)]*\)|'
        r'[A-Za-z_$][\w$]*)\s*'
        r'(?:\.on\(\s*[\'"]click(?:\.[^\'"]*)?[\'"]\s*,\s*|'
        r'\.addEventListener\(\s*[\'"]click[\'"]\s*,\s*)',
        re.S,
    )
    handlers = []
    for match in call_pattern.finditer(code):
        target = match.group('target')
        lowered = target.lower()
        is_drop = 'drop' in lowered or 'zone' in lowered
        if target == 'box' and 'sc-dz-box' in code and 'data-sc-dropzone' in code:
            is_drop = True
        if not is_drop:
            continue
        body = _inline_handler(code, match.end())
        if body is None:
            raise AssertionError(f'无法提取投放区点击处理器：{target}')
        handlers.append((target, body))
    return handlers


def _drop_keydown_handlers(code):
    call_pattern = re.compile(
        r'(?:\.on\(\s*[\'"]keydown(?:\.[^\'"]*)?[\'"]\s*,\s*|'
        r'\.addEventListener\(\s*[\'"]keydown[\'"]\s*,\s*)',
        re.S,
    )
    handlers = []
    for match in call_pattern.finditer(code):
        prefix = code[max(0, match.start() - 800):match.start()]
        if not re.search(
            r'drop|dropzone|data-sc-dropzone|sc-dz-box|impZone|\$inp',
            prefix,
            flags=re.I,
        ):
            continue
        body = _inline_handler(code, match.end())
        if body is not None:
            handlers.append(('keydown-target', body))
    return handlers


def _first_file_trigger(body):
    matches = [
        match.start() for match in re.finditer(
            r'(?:\.click\s*\(|\.trigger\s*\(\s*[\'"]click[\'"]\s*\))',
            body,
        )
    ]
    return min(matches) if matches else -1


def _if_conditions_before(body, limit):
    conditions = []
    for match in re.finditer(r'\bif\s*\(', body[:limit]):
        open_index = match.end() - 1
        condition, end = _balanced_block(body, open_index, '(', ')')
        if not condition and end == open_index:
            continue
        tail = body[end:]
        action = re.match(r'\s*(return\b|\{)', tail)
        conditions.append((condition, bool(action)))
    return conditions


def _has_target_guard(body, trigger_at, require_not_equal=False):
    for condition, has_action in _if_conditions_before(body, trigger_at):
        if not re.search(r'\btarget\b', condition) or not has_action:
            continue
        if require_not_equal and not re.search(r'!==?', condition):
            continue
        return True
    return False


class TestDropzoneGuardAllRepo:
    @pytest.mark.parametrize('rel_path', [
        'static/js/pages/election_voters.js',
        'static/js/pages/medical_insurance.js',
        'static/js/pages/pension_ledger.js',
        'static/js/pages/resident_add.js',
        'static/js/pages/dynatable_v2_upload.js',
        'static/js/pages/party_list.js',
        'static/js/pages/party_development.js',
        'static/js/pages/retired_persons.js',
        'static/js/pages/resident_list.js',
        'static/js/app.js',
    ])
    def test_known_dropzones_expose_guarded_click_handler(self, rel_path):
        code = (ROOT / rel_path).read_text(encoding='utf-8')
        handlers = [
            body for _target, body in _drop_click_handlers(code)
            if _first_file_trigger(body) >= 0
        ]
        assert handlers, f'{rel_path} 未扫描到触发文件选择的投放区处理器'
        for body in handlers:
            trigger_at = _first_file_trigger(body)
            assert _has_target_guard(body, trigger_at), (
                f'{rel_path} 投放区处理器缺少目标守卫：{body[:180]}'
            )

    def test_repo_wide_dropzone_click_handlers_are_fully_scanned(self):
        scanned = []
        violations = []
        for path in sorted((ROOT / 'static/js').rglob('*.js')):
            code = path.read_text(encoding='utf-8', errors='ignore')
            for target, body in _drop_click_handlers(code):
                scanned.append((path.relative_to(ROOT), target, body))
                trigger_at = _first_file_trigger(body)
                if trigger_at < 0:
                    continue
                if not _has_target_guard(body, trigger_at):
                    violations.append(f'{path.relative_to(ROOT)}::{target}')
        assert len(scanned) >= 12
        assert violations == []

    def test_all_dropzone_keyboard_handlers_require_self_focus(self):
        violations = []
        checked = 0
        for path in sorted((ROOT / 'static/js').rglob('*.js')):
            code = path.read_text(encoding='utf-8', errors='ignore')
            for target, body in _drop_keydown_handlers(code):
                checked += 1
                trigger_at = _first_file_trigger(body)
                if trigger_at < 0:
                    continue
                if not _has_target_guard(body, trigger_at, require_not_equal=True):
                    violations.append(f'{path.relative_to(ROOT)}::{target}: {body[:160]}')
        assert checked >= 10
        assert violations == []

    def test_v2_dropzone_accessible_contract(self):
        html = (ROOT / 'templates/dynatable/upload.html').read_text(encoding='utf-8')
        assert 'id="v2DropZone" role="button" tabindex="0"' in html
        assert 'aria-label="点击或拖拽上传表格或 Word 文件"' in html

    def test_six_previously_missing_page_handlers(self):
        expected = {
            'election_voters.js': 'if (e.target === $impInput[0]) return;',
            'medical_insurance.js': 'if (e.target === $impInput[0]) return;',
            'pension_ledger.js': 'if (e.target === $inp[0]) return;',
            'resident_add.js': 'if (e.target === $importInput[0]) return;',
            'dynatable_v2_upload.js': 'e.target === fileInput',
        }
        for filename, needle in expected.items():
            code = (ROOT / 'static/js/pages' / filename).read_text(encoding='utf-8')
            assert needle in code
        resident_add = (ROOT / 'static/js/pages/resident_add.js').read_text(encoding='utf-8')
        assert 'if (e.target === $customInput[0]) return;' in resident_add


class TestLanAddressAndQr:
    def test_loopback_detection(self):
        assert is_loopback_host('localhost:5099') is True
        assert is_loopback_host('127.0.0.1:5000') is True
        assert is_loopback_host('[::1]:5000') is True
        assert is_loopback_host('192.168.1.10:5000') is False
        assert is_loopback_host('10.20.30.40:5099') is False

    @pytest.mark.parametrize('raw,expected', [
        ('', ''),
        ('192.168.1.10:5000/', 'http://192.168.1.10:5000'),
        ('https://screen.local:8443/app/', 'https://screen.local:8443/app'),
        ('[fe80::1]:5099/gate/', 'http://[fe80::1]:5099/gate'),
    ])
    def test_normalize_public_origin_valid(self, raw, expected):
        assert normalize_public_origin(raw) == expected

    @pytest.mark.parametrize('raw', [
        'http://user:pw@192.168.1.10:5000',
        'http://192.168.1.10:99999',
        'http://192.168.1.10:5000/?x=1',
        'http://192.168.1.10:5000/#frag',
        'ftp://192.168.1.10',
        'http://bad host:5000',
        'http://192.168.1.10/../admin',
    ])
    def test_normalize_public_origin_rejects_unsafe_values(self, raw):
        assert normalize_public_origin(raw) == ''

    def test_windows_parser_excludes_gateway_and_dns(self):
        output = """
Windows IP Configuration

Unknown adapter Tailscale:
   IPv4 Address. . . . . . . . . . . : 100.64.0.8

Ethernet adapter Embedded LOM:
   Description . . . . . . . . . . . : Realtek PCIe GbE
   IPv4 Address. . . . . . . . . . . : 192.168.1.88
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 192.168.1.1
   DNS Servers . . . . . . . . . . . : 192.168.1.1
"""
        assert parse_windows_ipconfig_ipv4(output) == [
            ('100.64.0.8', 'Unknown adapter Tailscale'),
            ('192.168.1.88', 'Ethernet adapter Embedded LOM'),
        ]

    def test_virtual_adapters_sort_after_physical_lan_nics(self):
        discovered = {
            '192.168.56.10': 'vEthernet (WSL)',
            '10.0.0.9': 'Docker vEthernet',
            '192.168.1.20': 'Ethernet',
            '10.0.0.8': 'Wi-Fi',
            '172.16.1.9': 'Ethernet 2',
            '100.64.0.5': 'Tailscale',
        }
        with patch('utils.net_utils._discover_interface_ipv4', return_value=discovered), \
             patch('utils.net_utils.detect_lan_ipv4', return_value=''):
            candidates = list_lan_ipv4_candidates()
        assert candidates[:3] == ['192.168.1.20', '10.0.0.8', '172.16.1.9']
        assert candidates[3:] == ['192.168.56.10', '10.0.0.9', '100.64.0.5']

    def test_udp_probe_uses_rfc1918_targets(self):
        targets = []

        class _Socket:
            def __init__(self, *args, **kwargs):
                pass

            def settimeout(self, value):
                pass

            def connect(self, target):
                targets.append(target)

            def getsockname(self):
                return ('192.168.1.88', 50000)

            def close(self):
                pass

        with patch('utils.net_utils.socket.socket', _Socket):
            assert detect_lan_ipv4() == '192.168.1.88'
        assert targets == [('192.168.255.255', 1)]

    def test_resolve_replaces_loopback_and_preserves_port_and_path(self):
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=['192.168.1.88']):
            info = resolve_screen_base_url(
                'http://localhost:5099/community/',
                configured_origin='',
            )
        assert info['origin'] == 'http://192.168.1.88:5099/community'
        assert info['source'] == 'detected_lan'
        assert info['is_loopback'] is False
        assert info['candidates'] == ['http://192.168.1.88:5099/community']

    def test_resolve_non_loopback_request_keeps_actual_no_port_and_ipv6(self):
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=['192.168.1.88']):
            http_info = resolve_screen_base_url('http://192.168.5.12/app/', fallback_port='5000')
            ipv6_info = resolve_screen_base_url('https://[2001:db8::10]/app/', fallback_port='5000')
        assert http_info['origin'] == 'http://192.168.5.12/app'
        assert http_info['source'] == 'request'
        assert ipv6_info['origin'] == 'https://[2001:db8::10]/app'
        assert ipv6_info['source'] == 'request'

    def test_configured_origin_has_priority_and_loopback_warning(self):
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=['192.168.1.88']):
            info = resolve_screen_base_url(
                'http://192.168.5.12:5000/',
                configured_origin='192.168.2.200:5099/community/',
            )
        assert info['origin'] == 'http://192.168.2.200:5099/community'
        assert info['source'] == 'configured'

        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=['192.168.1.88']):
            rooted = resolve_screen_base_url(
                'http://127.0.0.1:5000/community/',
                configured_origin='192.168.2.200:5099',
            )
        assert rooted['origin'] == 'http://192.168.2.200:5099/community'

        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            warning = resolve_screen_base_url('http://127.0.0.1:5000/', fallback_port='5000')
        assert warning['source'] == 'loopback_fallback'
        assert warning['is_loopback'] is True

    def test_offline_qr_svg_is_utf8_safe_xml_and_capacity_bounded(self):
        svg = render_qr_svg('https://例子.测试/大屏?x=<tag>&token=secret-token')
        ET.fromstring(svg)
        assert 'secret-token' not in svg
        assert 'aria-label="大屏投屏二维码"' in svg
        assert svg.count('<path') == 1
        assert render_qr_svg('a' * 271).endswith('</svg>')
        with pytest.raises(ValueError):
            render_qr_svg('a' * 272)

    def test_qr_quiet_zone_changes_canvas_without_embedding_payload(self):
        compact = render_qr_svg('http://192.168.1.88:5099/screen/?token=abc', quiet=0)
        padded = render_qr_svg('http://192.168.1.88:5099/screen/?token=abc', quiet=3)
        compact_box = int(re.search(r'viewBox="0 0 (\d+)', compact).group(1))
        padded_box = int(re.search(r'viewBox="0 0 (\d+)', padded).group(1))
        assert padded_box - compact_box == 6
        assert '192.168.1.88' not in padded

    @pytest.mark.parametrize('text', [
        'http://192.168.1.88:5099/screen/?token=abc',
        'https://例子.测试/大屏?x=<tag>',
        'a' * 271,
    ])
    def test_qr_matrix_matches_independent_encoder(self, text):
        from reportlab.graphics.barcode import qrencoder
        from utils.qr_svg import _build_matrix, _pick_version

        version = _pick_version(len(text.encode('utf-8')))
        reference = qrencoder.QRCode(version, qrencoder.QRErrorCorrectLevel.L)
        reference.addData(qrencoder.QR8bitByte(text))
        reference.makeImpl(False, 0)
        expected = [[bool(value) for value in row] for row in reference.modules]
        assert _build_matrix(text) == expected

    def test_qr_rejects_invalid_options(self):
        with pytest.raises(ValueError):
            render_qr_svg('')
        with pytest.raises(ValueError):
            render_qr_svg('x', quiet=-1)
        with pytest.raises(ValueError):
            render_qr_svg('x', fg='red')


def _perms(*keys):
    payload = {
        '__schema_version__': 3,
        'special': {
            'view_sensitive': False,
            'death_confirm': False,
            'import_batch': False,
            'backup_restore': False,
            'mask_config': False,
        },
    }
    for key in keys:
        payload[key] = True
    return payload


def _mk_user(app, username, perms):
    from models import db, Role, User
    with app.app_context():
        role = Role(
            name=f'role_{username}',
            description='',
            permissions=json.dumps(perms, ensure_ascii=False),
            is_system=False,
        )
        db.session.add(role)
        db.session.flush()
        user = User(
            username=username,
            role_id=role.id,
            is_active=True,
            must_change_password=False,
        )
        user.set_password('TestPass232')
        db.session.add(user)
        db.session.commit()
        return user.id


def _client_for(app, user_id, username):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = user_id
        sess['username'] = username
    return client


def _admin_client(app):
    from models import User
    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        assert admin is not None
        return _client_for(app, admin.id, admin.username)


@pytest.fixture()
def app(isolated_app_factory):
    return isolated_app_factory()


class TestScreenRedesignAndEndpoints:
    def test_theme_death_switch_and_public_config_privacy(self, app):
        admin = _admin_client(app)
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            cfg = admin.get('/screen-admin/api/config').get_json()['data']
        token = cfg['token']
        assert cfg['config']['theme'] == 'dark'
        assert cfg['config']['show_death_count'] is True

        dark_html = app.test_client().get(f'/screen/?token={token}').get_data(as_text=True)
        assert 'data-theme="dark"' in dark_html
        assert 'class="kpi-strip has-death"' in dark_html
        assert dark_html.count('<article class="kpi"') == 7
        assert 'specialSupport' not in dark_html
        assert 'height: 100vh;' in dark_html
        assert 'overflow: hidden;' in dark_html

        light_html = app.test_client().get(
            f'/screen/?token={token}&theme=light'
        ).get_data(as_text=True)
        assert 'data-theme="light"' in light_html

        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            saved = admin.post('/screen-admin/api/config/save', data={
                'enabled': '1',
                'village_name': '测试社区',
                'title': '测试大屏',
                'refresh_seconds': '60',
                'work_start': '08:00',
                'work_end': '18:00',
                'show_death_count': '0',
                'theme': 'light',
                'public_origin': '192.168.8.18:5099/community/',
            }).get_json()
        assert saved['success'] is True
        assert saved['data']['config']['theme'] == 'light'
        assert saved['data']['config']['public_origin'] == (
            'http://192.168.8.18:5099/community'
        )

        off_html = app.test_client().get(f'/screen/?token={token}').get_data(as_text=True)
        assert 'data-theme="light"' in off_html
        assert 'id="kpiDeathCard" style="--kpi-accent: var(--rose);" hidden' in off_html
        assert 'class="kpi-strip has-death"' not in off_html

        invalid_theme = app.test_client().get(
            f'/screen/?token={token}&theme=sepia'
        ).get_data(as_text=True)
        assert 'data-theme="light"' in invalid_theme

        overview = app.test_client().get(
            f'/screen/api/overview?token={token}'
        ).get_json()
        assert overview['success'] is True
        assert overview['data']['current_month_death_count'] is None
        assert 'public_origin' not in overview['config']
        assert 'age_distribution' in overview['data']
        assert 'todo_summary' in overview['data']
        assert 'http://192.168.8.18:5099/community' not in json.dumps(
            overview, ensure_ascii=False
        )

        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            manage = admin.get('/screen-admin/').get_data(as_text=True)
        preview = re.search(r'id="previewButton"\s+href="([^"]+)"', manage)
        assert preview and preview.group(1).startswith('http://localhost/screen/?token=')
        assert '192.168.8.18' not in preview.group(1)

        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            api = admin.get('/screen-admin/api/config').get_json()['data']
        assert api['screen_url'].startswith(
            'http://192.168.8.18:5099/community/screen/?token='
        )
        assert api['local_screen_url'].startswith('http://localhost/screen/?token=')
        assert api['lan_info']['origin'] == 'http://192.168.8.18:5099/community'

    def test_invalid_public_origin_is_rejected_without_changing_old_value(self, app):
        admin = _admin_client(app)
        base = {
            'enabled': '1',
            'village_name': '测试社区',
            'title': '测试大屏',
            'refresh_seconds': '60',
            'work_start': '08:00',
            'work_end': '18:00',
            'show_death_count': '1',
            'theme': 'dark',
        }
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            first = admin.post(
                '/screen-admin/api/config/save',
                data=dict(base, public_origin='192.168.9.20:5099/base'),
            ).get_json()
            assert first['success'] is True
            invalid = admin.post(
                '/screen-admin/api/config/save',
                data=dict(base, public_origin='http://user:pw@192.168.9.21:5099'),
            ).get_json()
            current = admin.get('/screen-admin/api/config').get_json()['data']['config']
        assert invalid['success'] is False
        assert '格式无效' in invalid['msg']
        assert current['public_origin'] == 'http://192.168.9.20:5099/base'

    def test_qr_permission_no_store_and_revoked_credential_rejection(self, app):
        admin = _admin_client(app)
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            admin.post('/screen-admin/api/config/save', data={
                'enabled': '1',
                'village_name': '测试社区',
                'title': '测试大屏',
                'refresh_seconds': '60',
                'work_start': '08:00',
                'work_end': '18:00',
                'show_death_count': '1',
                'theme': 'dark',
                'public_origin': '192.168.9.30:5099/base',
            })
            created = admin.post('/screen-admin/api/screens', data={'name': '二维码屏'}).get_json()
            item = created['data']['item']
            screen_id = item['id']
            token = item['token']
            viewer_id = _mk_user(app, 'screen_qr_view', _perms('screen_admin.view'))
            viewer = _client_for(app, viewer_id, 'screen_qr_view')
            response = viewer.get(f'/screen-admin/api/screens/{screen_id}/qr')
            body = response.get_json()
            denial_id = _mk_user(app, 'screen_qr_denied', _perms())
            denial = _client_for(app, denial_id, 'screen_qr_denied')

        assert response.status_code == 200
        assert response.headers.get('Cache-Control') == 'no-store'
        assert body['success'] is True
        assert body['data']['url'].startswith(
            'http://192.168.9.30:5099/base/screen/?token='
        )
        assert body['data']['is_loopback'] is False
        assert token not in body['data']['svg']
        assert ET.fromstring(body['data']['svg']).tag.endswith('svg')
        assert denial.get(f'/screen-admin/api/screens/{screen_id}/qr').status_code == 403

        admin.post(f'/screen-admin/api/screens/{screen_id}/revoke')
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            revoked = viewer.get(f'/screen-admin/api/screens/{screen_id}/qr')
        revoked_body = revoked.get_json()
        assert revoked.headers.get('Cache-Control') == 'no-store'
        assert revoked_body['success'] is False
        assert token not in revoked.get_data(as_text=True)
        assert '<svg' not in revoked.get_data(as_text=True)

    def test_todo_summary_covers_all_visible_items_while_list_is_limited(self, app):
        from models import db, TodoItem
        with app.app_context():
            TodoItem.query.delete()
            for index in range(28):
                db.session.add(TodoItem(
                    title=f'走访 {index}',
                    todo_type='care_visit' if index == 0 else 'visit',
                    status='todo',
                ))
            db.session.add(TodoItem(title='对账任务', todo_type='reconcile', status='todo'))
            db.session.commit()

        admin = _admin_client(app)
        with patch('utils.net_utils.list_lan_ipv4_candidates', return_value=[]):
            token = admin.get('/screen-admin/api/config').get_json()['data']['token']
        overview = app.test_client().get(
            f'/screen/api/overview?token={token}'
        ).get_json()['data']
        assert overview['todo_count'] == 28
        assert len(overview['screen_todos']) == 24
        summary = {row['category']: row['count'] for row in overview['todo_summary']}
        assert summary['关爱走访'] == 1
        assert summary['网格走访'] == 27
        assert sum(summary.values()) == overview['todo_count']
        assert '对账任务' not in summary

    def test_screen_template_consumes_aggregate_sources_and_death_polling_contract(self):
        html = (ROOT / 'templates/screen/screen.html').read_text(encoding='utf-8')
        assert 'renderAges(data.age_labels, data.age_distribution)' in html
        assert 'renderMedicalGroups(data.medical_group_stats)' in html
        assert 'renderCareLedger(data)' in html
        assert 'data.todo_summary' in html
        assert "document.getElementById('kpiDeathCard').hidden = !showDeath" in html
        assert "classList.toggle('has-death', showDeath)" in html
        assert 'http://' not in html and 'https://' not in html

    def test_manage_page_keeps_three_independent_actions(self, app):
        admin = _admin_client(app)
        html = admin.get('/screen-admin/').get_data(as_text=True)
        assert '复制电视地址' in html
        assert '扫码' in html
        assert '本机预览' in html
        assert 'name="public_origin"' in html
        assert 'name="theme"' in html
