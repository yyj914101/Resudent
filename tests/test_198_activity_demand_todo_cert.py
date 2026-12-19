# -*- coding: utf-8 -*-
"""Patch 198 验收测试：
1. 【党务活动】与【民生诉求】彻底移除旧固定台账，改用「软表台账 + Word 文档」双引擎工作台；
2. 【待办提醒】困境儿童月度走访频次自动生成/更新/达标自动销号 + 80 岁高龄老人未来一周提醒（含已满 80 岁未登记高龄补贴，按人严格去重不刷屏）；
3. 【证明开具】修复新建/编辑模板「插入变量」点击不生效 Bug（Jinja2 {% raw %} 保护）+ 移除「证明编号」展示与模板变量。
"""
import json
from datetime import date, timedelta

import pytest

from app import create_app
from models import (
    CareTarget,
    DynamicTable,
    ElderSubsidy,
    Resident,
    TodoItem,
    VisitRecord,
    db,
)
from routes.todo import (
    _parse_monthly_visit_target,
    check_age_reminders,
    check_care_visit_reminders,
)
from utils.certificate_catalog import SYSTEM_PLACEHOLDER_KEYS
from utils.crypto import sha256_hash
from utils.dynatable_modules import ANCHOR_OPTIONS, MODULE_KEYS, MODULE_LABELS, MODULE_PERM_MAP


@pytest.fixture
def app_ctx(tmp_path, monkeypatch):
    import config
    monkeypatch.setenv('SHUCUN_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'data'))
    db_file = tmp_path / 'test_198.db'
    app = create_app()
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{db_file}',
        WTF_CSRF_ENABLED=False,
    )
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'


# ── 1. 党务活动 & 民生诉求双引擎工作台 ──────────────────────────────

def test_party_activity_and_demand_dual_engine_pages(app_ctx):
    assert 'demand' in MODULE_KEYS
    assert MODULE_LABELS['demand'] == '民生诉求'
    assert MODULE_PERM_MAP['demand'] == 'demand'
    assert 'demand' in ANCHOR_OPTIONS

    client = app_ctx.test_client()
    _login_admin(client)

    # 党务活动页：旧固定台账已移除，挂载软表 + Word 双引擎
    r_pa = client.get('/party/activity')
    assert r_pa.status_code == 200
    html_pa = r_pa.get_data(as_text=True)
    assert 'partyActivitySoftTablesMount' in html_pa
    assert 'partyActivityWordDocsMount' in html_pa
    assert 'module_soft_tables.js' in html_pa
    assert 'module_word_docs.js' in html_pa
    assert 'anchor_tab_key=party-activity' in html_pa
    assert 'kpiSession' not in html_pa
    assert 'reviewTable' not in html_pa

    # 民生诉求页：旧固定台账已移除，挂载软表 + Word 双引擎
    r_dm = client.get('/demand/')
    assert r_dm.status_code == 200
    html_dm = r_dm.get_data(as_text=True)
    assert 'demandSoftTablesMount' in html_dm
    assert 'demandWordDocsMount' in html_dm
    assert 'module_soft_tables.js' in html_dm
    assert 'module_word_docs.js' in html_dm
    assert 'module_key=demand' in html_dm
    assert 'f_petitioner_name' not in html_dm
    assert 'dataTable' not in html_dm


def test_dynatable_api_list_filters_by_module_and_anchor(app_ctx):
    client = app_ctx.test_client()
    _login_admin(client)

    from routes.dynatable import _layout_store

    t1 = DynamicTable(code='pa_test_tbl', name='2026三会一课记录表', module_key='organization')
    t2 = DynamicTable(code='dm_test_tbl', name='2026民生诉求汇总表', module_key='demand')
    db.session.add_all([t1, t2])
    db.session.commit()

    store = _layout_store()
    store.save_layout('pa_test_tbl', {'title': t1.name, 'anchor_tab_key': 'party-activity'})
    store.save_layout('dm_test_tbl', {'title': t2.name, 'anchor_tab_key': 'demand'})

    r1 = client.get('/dynatable/api/list?module_key=organization&anchor_tab_key=party-activity')
    d1 = r1.get_json()
    assert d1['success'] is True
    codes1 = [x['code'] for x in d1['data']]
    assert 'pa_test_tbl' in codes1
    assert 'dm_test_tbl' not in codes1

    r2 = client.get('/dynatable/api/list?module_key=demand&anchor_tab_key=demand')
    d2 = r2.get_json()
    assert d2['success'] is True
    codes2 = [x['code'] for x in d2['data']]
    assert 'dm_test_tbl' in codes2
    assert 'pa_test_tbl' not in codes2


# ── 2. 待办提醒：困境儿童月度走访 + 未来一周 80 岁高龄提醒 ──────────

def test_parse_monthly_visit_target_variants():
    assert _parse_monthly_visit_target('一月两次') == 2
    assert _parse_monthly_visit_target('一月四次') == 4
    assert _parse_monthly_visit_target('每月2次') == 2
    assert _parse_monthly_visit_target('每月至少3次') == 3
    assert _parse_monthly_visit_target('半月一次') == 2
    assert _parse_monthly_visit_target('每周一次') == 4
    assert _parse_monthly_visit_target('网格员张三（一月两次）') == 2
    assert _parse_monthly_visit_target('') == 0


def test_care_visit_reminders_create_update_and_auto_close(app_ctx):
    today = date.today()
    res = Resident(name='小明', gender='男', status='normal')
    db.session.add(res)
    db.session.flush()

    care = CareTarget(
        resident_id=res.id,
        target_type='儿童',
        status='有效',
        ext_data=json.dumps({
            'child_cat': '困境儿童',
            'grid_worker': '张网格（一月两次）',
            'child_director': '李主任（一月四次）',
        }, ensure_ascii=False),
    )
    db.session.add(care)
    db.session.commit()

    # 初次检测：应生成 1 条本月走访待办（要求 4 次，已访 0/4）
    check_care_visit_reminders(today=today)
    items = TodoItem.query.filter_by(todo_type='care_visit', related_id=care.id).all()
    assert len(items) == 1
    assert items[0].status == 'todo'
    assert '已访0/4次' in items[0].title

    # 幂等复跑不重复生成
    check_care_visit_reminders(today=today)
    assert TodoItem.query.filter_by(todo_type='care_visit', related_id=care.id).count() == 1

    # 新增 2 条本月走访记录 → 原待办进度更新为 2/4
    for _ in range(2):
        db.session.add(VisitRecord(
            resident_id=res.id, visit_date=today, visitor_id=1, visit_type='入户', content='入户走访'
        ))
    db.session.commit()
    check_care_visit_reminders(today=today)
    item = TodoItem.query.filter_by(todo_type='care_visit', related_id=care.id).first()
    assert item.status == 'todo'
    assert '已访2/4次' in item.title

    # 再补 2 条走访记录达到 4/4 → 自动销号为 done
    for _ in range(2):
        db.session.add(VisitRecord(
            resident_id=res.id, visit_date=today, visitor_id=1, visit_type='电话', content='电话回访'
        ))
    db.session.commit()
    check_care_visit_reminders(today=today)
    item = TodoItem.query.filter_by(todo_type='care_visit', related_id=care.id).first()
    assert item.status == 'done'
    assert item.completed_by == '系统自动销号'


def test_age_80_reminders_next_week_and_unregistered_dedup(app_ctx):
    today = date(2026, 6, 15)

    # A: 5 天后满 80 岁（未来一周内） → 应提醒
    r_soon = Resident(
        name='王大爷', status='normal',
        birth_date=date(1946, 6, 20),
        id_card_hash=sha256_hash('110101194606200011'),
    )
    # B: 15 天后满 80 岁（超出未来一周） → 不应提醒
    r_later = Resident(
        name='赵奶奶', status='normal',
        birth_date=date(1946, 6, 30),
        id_card_hash=sha256_hash('110101194606300022'),
    )
    # C: 已满 82 岁且未登记高龄补贴 → 应提醒 1 次
    r_over_unreg = Resident(
        name='孙爷爷', status='normal',
        birth_date=date(1944, 3, 10),
        id_card_hash=sha256_hash('110101194403100033'),
    )
    # D: 已满 83 岁且已在高龄补贴表登记 → 不应提醒
    r_over_reg = Resident(
        name='周婆婆', status='normal',
        birth_date=date(1943, 1, 5),
        id_card_hash=sha256_hash('110101194301050044'),
    )
    db.session.add_all([r_soon, r_later, r_over_unreg, r_over_reg])
    db.session.add(ElderSubsidy(
        name='周婆婆',
        id_card_hash=sha256_hash('110101194301050044'),
        subsidy_month='2026-06',
        status='有效',
    ))
    db.session.commit()

    check_age_reminders(today=today)

    todos = TodoItem.query.filter_by(todo_type='age_reminder').all()
    by_rid = {t.related_id: t for t in todos}
    assert r_soon.id in by_rid
    assert '未来7天内' in by_rid[r_soon.id].content
    assert r_later.id not in by_rid
    assert r_over_unreg.id in by_rid
    assert r_over_reg.id not in by_rid

    # 次日再跑：按人严格去重，绝不重复刷屏
    check_age_reminders(today=today + timedelta(days=1))
    assert TodoItem.query.filter_by(todo_type='age_reminder', related_id=r_soon.id).count() == 1
    assert TodoItem.query.filter_by(todo_type='age_reminder', related_id=r_over_unreg.id).count() == 1

    # 当孙爷爷录入高龄补贴后，再检测自动销号
    db.session.add(ElderSubsidy(
        name='孙爷爷',
        id_card_hash=sha256_hash('110101194403100033'),
        subsidy_month='2026-06',
        status='有效',
    ))
    db.session.commit()
    check_age_reminders(today=today + timedelta(days=2))
    sun_todo = TodoItem.query.filter_by(todo_type='age_reminder', related_id=r_over_unreg.id).first()
    assert sun_todo.status == 'done'
    assert sun_todo.completed_by == '系统自动销号'


# ── 3. 证明开具：修复变量插入 Bug + 移除证明编号 ──────────────────────

def test_certificate_var_chips_rendered_and_serial_removed(app_ctx):
    assert '证明编号' not in SYSTEM_PLACEHOLDER_KEYS

    client = app_ctx.test_client()
    _login_admin(client)

    resp = client.get('/certificate/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 变量按钮的 data-var 不再被 Jinja2 渲染为空串
    assert 'data-var="{{姓名}}"' in html
    assert 'data-var="{{性别}}"' in html
    assert 'data-var="{{身份证号}}"' in html
    assert 'data-var="{{村组}}"' in html
    assert 'data-var="{{现住址}}"' in html
    assert 'data-var="{{联系电话}}"' in html
    assert 'data-var="{{申请用途}}"' in html
    assert 'data-var=""' not in html

    # 界面不再展示「证明编号」
    assert 'data-var="{{证明编号}}"' not in html
    assert 'id="previewSerial"' not in html
    assert '<th>证明编号</th>' not in html
