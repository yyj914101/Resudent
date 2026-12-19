# -*- coding: utf-8 -*-
"""Patch 213 回归：关爱对象重构（去重胶囊、统一 ext_data 入库、禁姓名盲配串人、补齐生产列）
+ 应急管理修复（释放后端文件名自动识别、导入后复位筛选、兼容交通劝导表、隐藏行跳过、0行异构表拦截）。
"""
import io
import os
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_xlsx(sheets, hidden_rows=None):
    wb = openpyxl.Workbook()
    first = True
    for sname, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=sname)
        if first:
            ws.title = sname
            first = False
        for r in rows:
            ws.append(r)
        for rnum in (hidden_rows or ()):
            ws.row_dimensions[rnum].hidden = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p213-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t213.db'
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri)
    os.makedirs(tmp_path / 'uploads', exist_ok=True)
    os.makedirs(tmp_path / 'temp', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': db_uri})
    with app.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        admin.must_change_password = False
        db.session.commit()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
        sess['csrf_token'] = 'csrf_213'
    return app, client


def test_01_care_ui_dedup_and_production_columns(tmp_path, monkeypatch):
    """关爱对象页面移除重复 #careCatSeg 胶囊条，JS 视图补齐身份证号/备注/家庭生活情况/救助措施。"""
    _app, client = _make_client(tmp_path, monkeypatch)
    resp = client.get('/care/target?cat=elder')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="careTopTabs"' in html
    assert 'id="careCatSeg"' not in html
    assert 'id="btnCareAllView"' in html

    with open('static/js/pages/care_target_list.js', 'r', encoding='utf-8') as f:
        js = f.read()
    assert "l: '身份证号'" in js
    assert "l: '备注'" in js
    assert "l: '家庭生活情况'" in js
    assert "l: '救助措施'" in js


def test_02_care_target_import_writes_ext_and_no_blind_name_match(tmp_path, monkeypatch):
    """UI 入口 /care/api/target/import 必须无损写入 ext_data（含备注/能力程度/年龄）且禁止按姓名盲配串人。"""
    app, client = _make_client(tmp_path, monkeypatch)
    from models import CareTarget, Resident, db
    from utils.crypto import key_holder, sha256_hash

    with app.app_context():
        r_exist = Resident(
            name='王五',
            gender='男',
            id_card_enc=key_holder.encrypt('511324195001010011'),
            id_card_hash=sha256_hash('511324195001010011'),
            village_group='一组',
        )
        db.session.add(r_exist)
        db.session.commit()

    raw = _make_xlsx({
        '特殊困难老人': [
            ['序号', '姓名', '性别', '年龄', '身份证号码', '村（社区）', '家庭住址', '联系电话', '对象类型', '能力程度', '经济情况', '是否为重点对象', '走访次数', '备注'],
            [1, '王五', '男', 72, '511324195403040099', '石垭社区', '新建街8号', '13800138000', '独居老人', '半失能', '低保', '是', 4, '行动不便需重点探访'],
            [2, '王五', '女', 70, '', '石垭社区', '老街2号', '13900139000', '空巢老人', '完全自理', '一般', '否', 2, '无身份证核验测试'],
        ]
    })
    resp = client.post(
        '/care/api/target/import',
        data={'file': (io.BytesIO(raw), '日兴镇特殊困难老年人基础信息台账.xlsx'), 'category': 'elder'},
        content_type='multipart/form-data',
        headers={'X-CSRF-Token': 'csrf_213'},
    )
    body = resp.get_json()
    assert resp.status_code == 200 and body['success'] is True, body
    assert body['data']['imported'] == 2

    with app.app_context():
        rows = CareTarget.query.filter_by(target_type='老人', status='有效').all()
        assert len(rows) == 2
        # 两条「王五」身份证与库内居民不一致或为空，绝不允许按姓名盲配串人
        assert all(x.resident_id is None for x in rows)

    list_resp = client.get('/care/api/target/list?category=elder')
    items = list_resp.get_json()['data']['data']
    assert len(items) == 2
    by_remark = {it['ext'].get('remark'): it for it in items}
    assert '行动不便需重点探访' in by_remark
    it1 = by_remark['行动不便需重点探访']
    assert it1['ext'].get('ability_level') == '半失能'
    assert it1['ext'].get('economy_status') == '低保'
    assert str(it1['age']) == '72'
    assert it1['id_card'].startswith('511324') and '*' in it1['id_card']


def test_03_emergency_multi_category_supplies_and_mismatch_guard(tmp_path, monkeypatch):
    """应急物资连续导入三类清单（不传 category）自动归类并全量可见；误传异构存放点表返回失败而非假成功。"""
    _app, client = _make_client(tmp_path, monkeypatch)

    # 校验前端不再硬编码 || '应急物资' 与 || '防汛减灾'
    with open('static/js/pages/safety_emergency.js', 'r', encoding='utf-8') as f:
        js = f.read()
    assert "|| '应急物资'" not in js
    assert "|| '防汛减灾'" not in js
    assert '#emImportSupCat' in js
    assert '#emImportDutyType' in js

    f1 = _make_xlsx({'Sheet1': [
        ['石垭社区应急物资清单'],
        ['序号', '名称', '数量', '是否正常', '是否增补', '存放地点', '备注'],
        [1, '应急手电筒', 10, '是', '否', '社区办公室', '完好'],
    ]})
    f2 = _make_xlsx({'Sheet1': [
        ['石垭社区消防物资清单登记表'],
        ['序号', '名称', '数量', '是否正常', '是否增补', '存放地点', '备注'],
        [1, '干粉灭火器', 20, '是', '否', '器材室', ''],
    ]})
    f3 = _make_xlsx({'Sheet1': [
        ['日兴镇石垭社区防汛减灾清单'],
        ['名称', '数量', '是否正常', '存放地点', '备注'],
        ['编织沙袋', 200, '是', '防汛仓库', ''],
    ]})
    for fname, raw, expected_cat in [
        ('石垭社区应急物资清单.xlsx', f1, '应急物资'),
        ('石垭社区消防物资清单登记表.xlsx', f2, '消防物资'),
        ('日兴镇石垭社区防汛减灾清单.xlsx', f3, '防汛减灾'),
    ]:
        r = client.post(
            '/safety/api/emergency/supplies/import',
            data={'file': (io.BytesIO(raw), fname)},
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': 'csrf_213'},
        )
        j = r.get_json()
        assert r.status_code == 200 and j['success'] is True, j
        assert j['data']['category'] == expected_cat
        assert j['data']['added'] == 1

    # 全部类别均可查出
    lst = client.get('/safety/api/emergency/supplies').get_json()['data']
    assert lst['total'] == 3
    assert set(lst['categories']) == {'应急物资', '消防物资', '防汛减灾'}

    # 异构表《应急消防器材存放点.xlsx》（无「名称」列）必须拦截，禁止 0 条假成功
    bad = _make_xlsx({'Sheet1': [
        ['应急消防器材存放点'],
        ['序号', '街道', '姓名', '领取数量', '电话号码', '领取人签字'],
        [1, '新建街', '张三', 2, '13800001111', ''],
    ]})
    r_bad = client.post(
        '/safety/api/emergency/supplies/import',
        data={'file': (io.BytesIO(bad), '应急消防器材存放点.xlsx')},
        content_type='multipart/form-data',
        headers={'X-CSRF-Token': 'csrf_213'},
    )
    j_bad = r_bad.get_json()
    assert j_bad['success'] is False
    assert j_bad['data']['added'] == 0


def test_04_emergency_duty_persuasion_table_and_hidden_rows(tmp_path, monkeypatch):
    """值班表兼容《春节交通劝导人员安排表模板》并默认跳过隐藏行。"""
    _app, client = _make_client(tmp_path, monkeypatch)

    # 1. 春节交通劝导表（时间 + 带班人员 + 劝导人员 + 交通劝导值勤点位）
    traffic = _make_xlsx({'Sheet1': [
        ['春节交通劝导人员安排表'],
        ['时间', '带班人员', '劝导人员', '交通劝导值勤点位', '备注'],
        ['2026-01-29', '林蛟', '杨柳、张三', '场镇十字路口', '上午班'],
    ]})
    r1 = client.post(
        '/safety/api/emergency/duty/import',
        data={'file': (io.BytesIO(traffic), '春节交通劝导人员安排表模板.xlsx')},
        content_type='multipart/form-data',
        headers={'X-CSRF-Token': 'csrf_213'},
    )
    j1 = r1.get_json()
    assert r1.status_code == 200 and j1['success'] is True, j1
    assert j1['data']['duty_type'] == '交通劝导'
    assert j1['data']['added'] == 1

    # 2. 防汛值班表带隐藏行（row 3 隐藏），仅可见行入库
    flood = _make_xlsx(
        {'2026': [
            ['日 期', '周数', '值班人员', '值班电话'],
            ['2026-06-01', '第23周', '可见值班员', '13911112222'],
            ['2026-06-02', '第23周', '隐藏值班员', '13911113333'],
        ]},
        hidden_rows=(3,),
    )
    r2 = client.post(
        '/safety/api/emergency/duty/import',
        data={'file': (io.BytesIO(flood), '石垭社区2026年防汛减灾值班表.xlsx')},
        content_type='multipart/form-data',
        headers={'X-CSRF-Token': 'csrf_213'},
    )
    j2 = r2.get_json()
    assert r2.status_code == 200 and j2['success'] is True, j2
    assert j2['data']['added'] == 1
    assert j2['data']['duty_type'] == '防汛减灾'
