# -*- coding: utf-8 -*-
"""tests/test_248_known_failures.py — D-06 已知失败清单与全量运行入口守卫。

覆盖：
1) 清单恰为 12 条、无重复、每条指向真实测试文件；
2) runner 默认对 12 条追加 --deselect，--include-known 不跳过；
3) `--list-known` CLI 输出 12 条。
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / 'scripts' / 'run_full_pytest.py'


def _load_runner():
    spec = importlib.util.spec_from_file_location('run_full_pytest', RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_known_failures_list_has_12_and_files_exist():
    mod = _load_runner()
    ids = mod.load_known_ids()
    assert len(ids) == 12, ids
    assert len(set(ids)) == 12
    for nodeid in ids:
        path_part, _, name_part = nodeid.partition('::')
        assert path_part and name_part, nodeid
        assert (ROOT / path_part).is_file(), path_part


def test_runner_skips_known_by_default_and_can_include():
    mod = _load_runner()
    ids = mod.load_known_ids()
    default = mod.build_args(ids, ['-q', '--junitxml=x.xml'])
    assert default[:2] == ['-m', 'pytest']
    assert default.count('--deselect') == 12
    for nodeid in ids:
        assert nodeid in default
    assert default[-2:] == ['-q', '--junitxml=x.xml']

    full = mod.build_args(ids, ['-q'], include_known=True)
    assert full == ['-m', 'pytest', '-q']


def test_runner_list_known_cli():
    out = subprocess.run(
        [sys.executable, str(RUNNER), '--list-known'],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    assert out.returncode == 0, out.stderr
    lines = [l for l in out.stdout.splitlines() if l.strip()]
    assert len(lines) == 12, lines
