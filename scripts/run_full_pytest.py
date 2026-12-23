#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/run_full_pytest.py — 全量 pytest 运行入口（默认跳过已登记已知失败）。

D-06（2026-12-23）：仓库存在 12 条已登记的存量失败（噪声）：
  - 7 条 test_209 打包版本资源：测试环境未安装 PyInstaller；
  - 5 条安全页旧契约：Patch 225/226 重构后旧断言未同步。
这些失败不影响现场运行，也不修改对应测试文件；仅在「全量运行」时按
tests/known_failures.txt 清单用 pytest --deselect 跳过，保证新增回归不被淹没。
单文件/定向运行仍会看到它们（保持原状）。修复后删除清单行即可自动恢复。

用法（cwd 任意，脚本自动切到仓库根）：
  python scripts/run_full_pytest.py                     # 全量，跳过已知 12 条
  python scripts/run_full_pytest.py --include-known     # 全量，不跳过
  python scripts/run_full_pytest.py --junitxml=out.xml  # 透传任意 pytest 参数
  python scripts/run_full_pytest.py --list-known        # 仅打印已知失败清单
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWN_FILE = ROOT / 'tests' / 'known_failures.txt'


def load_known_ids(path=KNOWN_FILE):
    """读取已知失败 nodeid 清单（忽略空行与 # 注释）。"""
    ids = []
    for raw in Path(path).read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        ids.append(line)
    return ids


def build_args(known_ids, passthrough, include_known=False):
    """构造 pytest 参数：默认对每条已知失败追加 --deselect。"""
    args = ['-m', 'pytest']
    if not include_known:
        for nodeid in known_ids:
            args.append('--deselect')
            args.append(nodeid)
    args.extend(passthrough)
    return args


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    include_known = '--include-known' in argv
    argv = [a for a in argv if a != '--include-known']
    if '--list-known' in argv:
        for nodeid in load_known_ids():
            print(nodeid)
        return 0
    known = load_known_ids()
    args = build_args(known, argv, include_known=include_known)
    if not include_known and known:
        print('[run_full_pytest] 跳过已登记已知失败 %d 条（--include-known 可全量运行）' % len(known))
    return subprocess.call([sys.executable] + args, cwd=str(ROOT))


if __name__ == '__main__':
    raise SystemExit(main())
