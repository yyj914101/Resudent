# -*- coding: utf-8 -*-
"""tests/test_202_remove_guardian_consent_todo.py — 202 移除「监护人同意待补录」待办提醒回归。

覆盖：
  1) 手工保存关爱对象（guardian_consent 空→待补录）不再生成 care_guardian_consent 待办；
  2) Excel 导入关爱对象不再生成该待办；
  3) /care/api/target/consent/<did> 端点已移除（404）；前端无 btn-consent 确认按钮/handler；
  4) screen.py 移除 care_guardian_consent 中文标签并列入大屏隐藏类型；
  5) 清理脚本只删 care_guardian_consent 待办、幂等可重跑、dry-run 不删。
"""
import importlib.util
import io
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _unlock_keyholder():
    from utils.crypto import key_holder, generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('测试口令123', salt=generate_salt())


def _admin_client(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    return client


def _make_resident(app, name, birth_date, id_card=None):
    from models import db, Resident
    from utils.crypto import key_holder, sha256_hash, sha256_prefix_hash
    _unlock_keyholder()
    with app.app_context():
        r = Resident(name=name, birth_date=birth_date)
        if id_card:
            r.id_card = None
            r.id_card_enc = key_holder.encrypt(id_card)
            r.id_card_hash = sha256_hash(id_card)
            r.id_card_prefix_hash = sha256_prefix_hash(id_card, 6)
        db.session.add(r)
        db.session.commit()
        return r.id


def _years_ago(n):
    return date.today().replace(year=date.today().year - n)


def test_save_does_not_create_consent_todo(isolated_app_factory):
    app = isolated_app_factory()
    rid = _make_resident(app, '困境儿童测试甲', _years_ago(10), '110101201601011234')
    client = _admin_client(app)
    r = client.post('/care/api/target/save', data={
        'resident_id': rid, 'target_type': '儿童', 'child_type': '困境', 'source': '镇级名单',
        'guardian_consent': ''})
    j = r.get_json()
    assert j['success'] is True
    ct_id = j['data']['id']
    with app.app_context():
        from models import db, TodoItem, CareTarget
        assert TodoItem.query.filter_by(todo_type='care_guardian_consent').count() == 0
        assert CareTarget.query.get(ct_id).guardian_consent == '待补录'


def test_import_does_not_create_consent_todo(isolated_app_factory, tmp_path):
    import openpyxl
    app = isolated_app_factory()
    _unlock_keyholder()
    xlsx = tmp_path / "target.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['姓名', '身份证号', '目标类型', '老人类型', '儿童类型', '来源', '困难原因', '需求', '监护人', '监护人同意'])
    ws.append(['名单老人测试乙', '110101194301011234', '老人', '困难', '', '镇级名单', '独居', '照护', '', ''])
    wb.save(str(xlsx))
    client = _admin_client(app)
    with open(str(xlsx), 'rb') as f:
        r = client.post('/care/api/target/import', data={
            'file': (io.BytesIO(f.read()), 'target.xlsx'),
        }, content_type='multipart/form-data')
    j = r.get_json()
    assert j['success'] is True and '新增1条' in j['msg']
    with app.app_context():
        from models import TodoItem
        assert TodoItem.query.filter_by(todo_type='care_guardian_consent').count() == 0


def test_consent_endpoint_removed_and_frontend_no_button(isolated_app_factory):
    app = isolated_app_factory()
    client = _admin_client(app)
    client.get('/care/target')
    r = client.post('/care/api/target/consent/1', data={'way': '现场确认'})
    assert r.status_code == 404

    js = open(os.path.join(ROOT, 'static', 'js', 'pages', 'care_target_list.js'), encoding='utf-8').read()
    assert 'btn-consent' not in js
    assert '/care/api/target/consent' not in js
    assert '受监护人同意待办约束' not in js
    # 字段展示保留
    assert 'guardian_consent' in js and 'sc-badge--warning' in js


def test_screen_hidden_consent_type():
    txt = open(os.path.join(ROOT, 'routes', 'screen.py'), encoding='utf-8').read()
    assert "'care_guardian_consent': '监护确认'" not in txt
    assert "'care_guardian_consent'" in txt  # 已列入 SCREEN_HIDDEN_TODO_TYPES 兜底


def test_cleanup_script_deletes_only_consent_todos(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        from models import db, TodoItem
        import config
        db.session.add_all([
            TodoItem(title='监护人同意待补录', content='x', todo_type='care_guardian_consent', status='todo'),
            TodoItem(title='监护人同意待补录', content='y', todo_type='care_guardian_consent', status='done'),
            TodoItem(title='对账提醒', content='z', todo_type='reconcile', status='todo'),
        ])
        db.session.commit()
        db_path = config.DB_PATH

    spec = importlib.util.spec_from_file_location(
        'cleanup_guardian_consent_todos',
        os.path.join(ROOT, 'scripts', 'cleanup_guardian_consent_todos.py'),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.cleanup_guardian_consent_todos(db_path, dry_run=True) == 2
    with app.app_context():
        from models import TodoItem
        assert TodoItem.query.filter_by(todo_type='care_guardian_consent').count() == 2
    assert mod.cleanup_guardian_consent_todos(db_path, dry_run=False) == 2
    with app.app_context():
        from models import TodoItem
        assert TodoItem.query.filter_by(todo_type='care_guardian_consent').count() == 0
        assert TodoItem.query.filter_by(todo_type='reconcile').count() == 1
    assert mod.cleanup_guardian_consent_todos(db_path, dry_run=False) == 0
