# -*- coding: utf-8 -*-
"""tests/test_191e_table_alignment.py — Patch 191E 全站台账表头与数据上下左右居中对齐守卫。"""
import os
import re

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(BASE, rel), 'r', encoding='utf-8') as f:
        return f.read()


def test_global_sc_table_header_and_cells_centered():
    css = _read('static/css/components.css')

    th_block = re.search(r'\.sc-table th,\s*\.sc-table__th\s*\{(.*?)\}', css, re.S)
    assert th_block, '缺少 .sc-table th, .sc-table__th 统一样式块'
    assert 'text-align: center;' in th_block.group(1)
    assert 'vertical-align: middle;' in th_block.group(1)

    td_block = re.search(r'\.sc-table td\s*\{(.*?)\}', css, re.S)
    assert td_block, '缺少 .sc-table td 统一样式块'
    assert 'text-align: center;' in td_block.group(1)
    assert 'vertical-align: middle;' in td_block.group(1)

    assert '.sc-table td .pm-badge-row' in css
    assert '.sc-table td > .d-flex' in css
    assert '.sc-table td .sc-actions' in css
    assert '.sc-table td .rq-badge-row' in css
    assert 'justify-content: center;' in css
    assert 'align-items: center;' in css

    num_block = re.search(r'\.sc-table__th--num[^{]*\{(.*?)\}', css, re.S)
    assert num_block, '缺少 num 列居中样式块'
    assert '.sc-table__td--num' in num_block.group(0)
    assert 'text-align: center;' in num_block.group(1)
    assert 'text-align: right;' not in num_block.group(1)


def test_party_and_civilization_table_cells_centered():
    pv2 = _read('static/css/pages/party_list_v2.css')
    pm_block = re.search(r'\.pm-badge-row\s*\{(.*?)\}', pv2, re.S)
    assert pm_block and 'justify-content: center;' in pm_block.group(1)
    assert 'align-items: center;' in pm_block.group(1)
    assert '.pm-actions-cell { white-space: nowrap; text-align: center; }' in pv2

    civ = _read('static/css/pages/civilization.css')
    assert '.cv-table__op { text-align: center; }' in civ
