# -*- coding: utf-8 -*-
"""Patch 194A-1：正式政务界面清理（去非庄重图标、去开发期术语）契约测试。"""
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    txt = (BASE / rel).read_text(encoding="utf-8")
    txt = re.sub(r"\{#.*?#\}", "", txt, flags=re.S)
    txt = re.sub(r"<!--.*?-->", "", txt, flags=re.S)
    txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
    return txt


def test_194a1_no_unsolemn_emojis_in_ui_tables_and_prompts():
    """核心表格与操作提示中不再出现非正式 Emoji（如 🔒 / ✅ / ⚠️ / 💡 / ☦ / ✎）。"""
    a4_js = _read("static/js/pages/dynatable_a4_view.js")
    assert "🔒" not in a4_js
    assert "标准二维表" not in a4_js
    assert "4 锚点轻索引" not in a4_js
    assert "所见即所得" not in a4_js

    upload_html = _read("templates/dynatable/upload.html")
    assert "懒人" not in upload_html
    assert "自动认路防重" not in upload_html
    assert "✅" not in upload_html

    word_html = _read("templates/word_form/index.html")
    assert "✅" not in word_html
    assert "操作 3 步走" not in word_html

    sim_js = _read("static/js/components/simple_import_modal.js")
    assert "🔒" not in sim_js
    assert "⚠️" not in sim_js
    assert "一般不用点" not in sim_js

    wiz_js = _read("static/js/import_wizard.js")
    assert "✅" not in wiz_js
    assert "💡" not in wiz_js

    res_modal_js = _read("static/js/pages/resident_detail_modal.js")
    assert "☦" not in res_modal_js

    elder_js = _read("static/js/pages/elder_subsidy_list.js")
    assert "side_by_side" not in elder_js

    upload_js = _read("static/js/pages/dynatable_v2_upload.js")
    assert "mode_label || '标准二维表'" not in upload_js
    assert "强制：原样表单画布" not in upload_js
    assert "强制：标准 / 超宽二维表" not in upload_js


def test_194a1_no_dev_stage_jargon_leaked_in_templates():
    """面向社区工作人员的页面模板不暴露开发阶段架构术语（R12 / ext_data / side_by_side / 409 / 物理台账等）。"""
    checks = {
        "templates/party/list.html": ["4 独立状态列优先", "R12"],
        "templates/resident/list.html": ["ext_data"],
        "templates/elder_subsidy/list.html": ["side_by_side", "软表 V2", "R12"],
        "templates/safety/archive.html": ["V2 软表", "R12"],
        "templates/safety/emergency.html": ["R12", "三表同构归一"],
        "templates/sanitation/index.html": ["双物理台账", "软表 V2", "R12"],
        "templates/organization/militia.html": ["scope = militia", "独立物理台账"],
        "templates/veteran/list.html": ["ext_data", "无损入"],
        "templates/youshu/list.html": ["ext_data", "R12"],
        "templates/demand/index.html": ["返回 409"],
        "templates/governance/petition.html": ["返回 409"],
        "templates/employment/employment.html": ["后端校验"],
    }
    for rel, forbidden in checks.items():
        text = _read(rel)
        for token in forbidden:
            assert token not in text, f"{rel} 仍残留开发期文案：{token}"
