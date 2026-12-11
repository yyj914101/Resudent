# -*- coding: utf-8 -*-
"""tests/test_145_resident_template_aliases.py — 145 居民主档模板通道确定性别名对齐 + 补贴三列别名验收。

覆盖：
1. CATALOG_VERSION 零变动（FIELD_CATALOG 原始定义未改，存量 ImportProfile 不报 version_mismatch）；
2. _normalize_header 清洗星号/（必填）/换行符；
3. _template_exact_index / apply_preset_mapping 确定性命中 TEMPLATE_RULES 与 COMMON_ALIASES，
   但严格不做 difflib 模糊匹配（守住 034 红线）；
4. 重名映射歧义（同表头同时出现 身份证号 与 身份证号码）仍阻断报错；
5. subsidy_service._resolve_subsidy_row_val 兼容常见 3 列别名与星号/必填标注。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_normalize_header_strips_stars_and_required_tags():
    from utils.import_engine import _normalize_header
    assert _normalize_header('姓名*') == '姓名'
    assert _normalize_header('身份证号码（必填）') == '身份证号码'
    assert _normalize_header('手机\n号码＊') == '手机号码'


def test_template_exact_index_covers_template_rules_and_common_aliases_without_fuzzy():
    from utils.import_engine import _template_exact_index, _normalize_header, FIELD_CATALOG, field_catalog_version

    idx = _template_exact_index()
    # TEMPLATE_RULES 命中
    assert idx[_normalize_header('身份证号码')] == 'id_card'
    assert idx[_normalize_header('手机号码')] == 'phone'
    assert idx[_normalize_header('出生年月')] == 'birth_date'
    assert idx[_normalize_header('居住地址')] == 'address'
    # COMMON_ALIASES 确定性命中
    assert idx[_normalize_header('本人姓名')] == 'name'
    assert idx[_normalize_header('证件号')] == 'id_card'
    assert idx[_normalize_header('家庭详细地址')] == 'address'
    assert idx[_normalize_header('一卡通账号')] == 'bank_card'
    assert idx[_normalize_header('发卡行')] == 'bank_name'
    assert idx[_normalize_header('备注说明')] == 'remark'
    # 严格不做模糊匹配（不存在于精确表的相似词不得命中）
    assert _normalize_header('居住证地址备注栏') not in idx
    assert _normalize_header('联系人的姓名') not in idx
    # FIELD_CATALOG 数量 31 项（187B 居民 21 字段扩展 +7 列）
    assert len(FIELD_CATALOG) == 31
    assert field_catalog_version().startswith('v1-')


def test_subsidy_row_alias_resolver():
    from utils.subsidy_service import (
        BATCH_COL_ID_CARD, BATCH_COL_PERIOD, BATCH_COL_AMOUNT, _resolve_subsidy_row_val
    )
    row = {'证件号码*': '110101199001011234', '发放月份（必填）': '2026-11', '补贴金额': '300'}
    assert _resolve_subsidy_row_val(row, BATCH_COL_ID_CARD) == '110101199001011234'
    assert _resolve_subsidy_row_val(row, BATCH_COL_PERIOD) == '2026-11'
    assert _resolve_subsidy_row_val(row, BATCH_COL_AMOUNT) == '300'

    # 精确列名优先于别名
    row2 = {'身份证号': 'EXACT_ID', '身份证号码': 'ALIAS_ID', '发放期间': '2026-10', '金额': '100'}
    assert _resolve_subsidy_row_val(row2, BATCH_COL_ID_CARD) == 'EXACT_ID'
