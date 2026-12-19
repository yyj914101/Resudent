# -*- coding: utf-8 -*-
"""Patch 194A-2：全站 57 页防遮挡 driver.js 操作指引契约测试。"""
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (BASE / rel).read_text(encoding="utf-8")


def test_194a2_driver_tour_full_coverage_and_anti_occlusion():
    """driver.js 覆盖全站主要业务页面，且具备真实尺寸可见校验、顶栏避让滚动与弹窗自动关闭机制。"""
    js = _read("static/js/tour_registry.js")
    css = _read("static/css/tour.css")

    required_ids = (
        "shell_overview", "todo_list",
        "organization_list", "organization_militia", "party_list", "party_dues",
        "party_activity", "party_development", "election_index", "election_voters", "civilization_index",
        "medical_insurance", "pension_ledger", "pension_retired", "dibao_list", "disabled_list",
        "care_pages", "elder_subsidy", "youshu_list", "welfare_job", "employment_page",
        "resident_vulnerable", "word_form", "reconcile_index", "report_views",
        "resident_list", "resident_add", "shop_list", "mediation_list", "governance_petition",
        "visit_pages", "safety_archive", "safety_emergency", "sanitation_index", "death_report",
        "veteran_list", "certificate_issue", "demand_page", "notice_list", "subsidy_pages",
        "dynatable_guide", "dynatable_upload", "dynatable_workbench", "batch_import_ops",
        "settings_center", "settings_system_update", "settings_branding", "settings_notification", "settings_linkage",
        "settings_passphrase", "user_mgmt", "role_mgmt",
        "dict_mgmt_guide", "backup_list", "device_mgmt", "log_list", "db_admin_guide",
    )
    for tid in required_ids:
        assert f"id: '{tid}'" in js, f"缺少页面指引：{tid}"

    assert "getBoundingClientRect" in js
    assert "ensureElementInSafeViewport" in js
    assert "show.bs.modal.resudentTour" in js
    assert "GENERIC_TOUR" in js
    assert "#btnIssueAndDownload" in js
    assert ".sc-set-grid" in js
    assert ".sc-toolbar" in js
    assert ".custom-select:has(+ select[name=\"source_module\"])" in js
    assert "#categoryList .sc-list__item" in js
    assert "#dtGroupList .dtv2-group-head" in js
    assert ".sc-topbar__burger--mobile" in js
    assert "step('#settingsForm'" not in js
    assert "step('#categoryList'" not in js
    assert "behavior: 'smooth'" not in js
    assert "document.documentElement.style.scrollBehavior = 'auto'" in js
    assert "restorePageSmoothScroll" in js
    assert ".cert-paper-wrap" not in js
    assert ".sc-settings-grid" not in js
    assert "'.sc-filter'" not in js
    assert "scroll-margin-top" in css
    assert "max-height" in css
    assert "overflow-x: hidden" in css
