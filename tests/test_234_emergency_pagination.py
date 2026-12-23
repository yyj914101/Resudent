"""任务 234：应急管理三张台账（分队/物资/值班）一页 15 条分页契约。"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


def test_emergency_template_has_pagers():
    html = _read("templates/safety/emergency.html")
    for pager_id in ('emTeamsPager', 'emSuppliesPager', 'emDutyPager'):
        assert f'id="{pager_id}"' in html
        assert 'class="sc-pagination__pager"' in html
    assert html.count('每页 15 条') >= 3


def test_emergency_js_paginates_15_per_page():
    js = _read("static/js/pages/safety_emergency.js")
    assert 'EM_PAGE_SIZE = 15' in js
    assert "renderPagination(pagerSel" in js
    assert 'items.slice(start, start + EM_PAGE_SIZE)' in js
    for fn in ('renderTeamsPage', 'renderSuppliesPage', 'renderDutyPage'):
        assert f'function {fn}()' in js
    # 筛选变更重置到第 1 页
    assert 'emCurrentPage.supplies = 1' in js
    assert 'emCurrentPage.duty = 1' in js
    assert 'emCurrentPage.teams = 1' in js
