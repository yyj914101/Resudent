# -*- coding: utf-8 -*-
"""scripts/prepare_gitee_release.py — 发版辅助脚本（Patch 196）。

用法：
  python scripts/prepare_gitee_release.py --version 2.46.0 --installer dist/installers/社区综合管理系统服务端_Setup.exe --note "新增办事指南中心" --note "新增党员发展Word专区"

输出：
  1. 在同目录生成 latest.json（随安装包一起上传至 Gitee Release 附件）；
  2. 打印可直接粘贴到 Gitee Release 正文的更新说明与 SHA256 校验值。
"""
import argparse
import hashlib
import json
import os
import urllib.parse
from datetime import datetime


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def main():
    parser = argparse.ArgumentParser(description='生成 Gitee Release 清单 latest.json 与 SHA256 摘要')
    parser.add_argument('--version', required=True, help='新版本号，如 2.46.0')
    parser.add_argument('--installer', required=True, help='服务端安装包 .exe 路径')
    parser.add_argument('--repo', default='twz4532/server-setup', help='Gitee 发布仓库 owner/repo')
    parser.add_argument('--tag', default='', help='Gitee Release Tag；留空时使用 v<version>')
    parser.add_argument('--channel', default='stable', choices=['stable', 'beta'], help='发布通道')
    parser.add_argument('--note', action='append', default=[], help='更新日志条目（可多次传入）')
    args = parser.parse_args()

    inst_path = os.path.abspath(args.installer)
    if not os.path.isfile(inst_path):
        raise SystemExit(f'错误：找不到安装包 {inst_path}')
    if not inst_path.lower().endswith('.exe'):
        raise SystemExit('错误：服务端安装包必须为 .exe 文件')
    size_bytes = os.path.getsize(inst_path)
    if size_bytes < 64 or size_bytes > 180 * 1024 * 1024:
        raise SystemExit('错误：安装包体积异常（必须小于 180MB）')
    with open(inst_path, 'rb') as f:
        if not f.read(2).startswith(b'MZ'):
            raise SystemExit('错误：安装包文件头不是 MZ，可能下载不完整或并非 Windows 安装程序')

    ver = args.version.lstrip('vV')
    if not ver:
        raise SystemExit('错误：版本号不能为空')
    tag = (args.tag or f'v{ver}').strip()
    fname = os.path.basename(inst_path)
    digest = sha256_file(inst_path)
    notes = args.note or ['常规功能优化与问题修复']
    download_url = (
        f'https://gitee.com/{urllib.parse.quote(args.repo, safe="/")}'
        f'/releases/download/{urllib.parse.quote(tag, safe="")}'
        f'/{urllib.parse.quote(fname)}'
    )

    manifest = {
        'version': ver,
        'channel': args.channel,
        'package_type': 'installer',
        'released_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'filename': fname,
        'size_bytes': size_bytes,
        'sha256': digest,
        'download_url': download_url,
        'changelog': notes,
    }
    out_json = os.path.join(os.path.dirname(inst_path), 'latest.json')
    with open(out_json, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f'已生成清单：{out_json}')
    print(f'安装包大小：{size_bytes / (1024 * 1024):.2f} MB')
    print('\n--- 可直接粘贴到 Gitee Release 正文 ---')
    for idx, line in enumerate(notes, 1):
        print(f'{idx}. {line}')
    print(f'\nSHA256: {digest}')


if __name__ == '__main__':
    main()
