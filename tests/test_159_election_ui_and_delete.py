# -*- coding: utf-8 -*-
"""tests/test_159_election_ui_and_delete.py — 159 回归：选举届次删除 + 换届工作台有效链接（非404） + 宽版弹窗与不换行公文卡。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p159-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t159.db'
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri)
    os.makedirs(tmp_path / 'uploads', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': db_uri})
    with app.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        if not admin:
            admin = User(username='admin', role='admin')
            admin.set_password('Admin@123456')
            db.session.add(admin)
            db.session.commit()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return app, client


def test_election_round_delete_and_workbench_urls_no_404(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import DynamicTable, ElectionRound, ElectionVoter, ElectionResult, db

    # 1. 空库未建换届软表时，/election/ 平滑回落到 /dynatable/ 且返回 200（不再 404）
    r_idx = client.get('/election/')
    assert r_idx.status_code == 200
    assert 'id="elWorkbenchBtn" href="/dynatable/"' in r_idx.get_data(as_text=True)
    assert client.get('/dynatable/').status_code == 200

    # 2. 创建换届软表 election_fl_reps 后，优先指向 /dynatable/t/election_fl_reps 且返回 200
    with app.app_context():
        db.session.add(DynamicTable(code='election_fl_reps', name='7-3 妇女代表明细表', module_key='election'))
        if not DynamicTable.query.filter_by(code='civilization_activity').first():
            db.session.add(DynamicTable(code='civilization_activity', name='文明实践活动记录', module_key='civilization'))
        db.session.commit()

    r_idx2 = client.get('/election/')
    assert r_idx2.status_code == 200
    assert 'id="elWorkbenchBtn" href="/dynatable/t/election_fl_reps"' in r_idx2.get_data(as_text=True)
    assert client.get('/dynatable/t/election_fl_reps').status_code == 200
    assert client.get('/dynatable/t/civilization_activity').status_code == 200

    # 3. 新增选举届次 + 挂选民/结果 -> 调用 POST /election/api/rounds/<id>/delete 联动删除
    r_add = client.post('/election/api/rounds/add', data={
        'round_name': '第十二届测试换届',
        'start_date': '2026-11-01',
        'end_date': '2026-11-30',
        'register_start': '2026-11-03',
        'register_end': '2026-11-18',
        'vote_date': '2026-11-29',
        'remark': '测试删除',
    })
    assert r_add.status_code == 200
    body_add = r_add.get_json()
    assert body_add['success'] is True
    rid = body_add['data']['id']

    with app.app_context():
        db.session.add(ElectionVoter(round_id=rid, name='张三', id_card_hash='hash_test_001', register_status='已登记'))
        db.session.add(ElectionResult(round_id=rid, position='村委会主任', winner_name='张三', votes=120, is_elected=True))
        db.session.commit()

    r_del = client.post(f'/election/api/rounds/{rid}/delete')
    assert r_del.status_code == 200
    body_del = r_del.get_json()
    assert body_del['success'] is True
    assert body_del['data']['voters_deleted'] == 1
    assert body_del['data']['results_deleted'] == 1

    with app.app_context():
        assert ElectionRound.query.get(rid) is None
        assert ElectionVoter.query.filter_by(round_id=rid).count() == 0
        assert ElectionResult.query.filter_by(round_id=rid).count() == 0


def test_election_ui_guards_wide_modal_and_nowrap_word_cards():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tpl = open(os.path.join(root, 'templates/election/index.html'), encoding='utf-8').read()
    ejs = open(os.path.join(root, 'static/js/pages/election.js'), encoding='utf-8').read()
    ext = open(os.path.join(root, 'static/js/pages/election_ext.js'), encoding='utf-8').read()
    pjs = open(os.path.join(root, 'static/js/pages/party_word_docs.js'), encoding='utf-8').read()
    el_css = open(os.path.join(root, 'static/css/pages/election_index.css'), encoding='utf-8').read()
    party_css = open(os.path.join(root, 'static/css/pages/adr022_modules.css'), encoding='utf-8').read()

    # 1. 届次弹窗宽版上下标签两列布局（保持契约 ID）
    assert 'id="fmModal"' in tpl and 'id="rmForm"' in tpl and 'id="rmId"' in tpl
    assert 'max-width:720px' in tpl
    assert 'sc-modal__body--grid' not in tpl

    # 2. 届次列表含删除按钮与 deleteRound 导出
    assert 'deleteRound(' in ejs and '/election/api/rounds/' in ejs and 'deleteRound: deleteRound' in ejs

    # 3. 换届与党建 Word 公文卡均加宽至 minmax(360px,1fr) 且按钮防换行
    assert 'id="elWordDocsGrid"' in tpl
    assert '#elWordDocsGrid' in el_css and 'minmax(360px,1fr)' in el_css
    assert 'partyActivityWordDocsMount' in open(
        os.path.join(root, 'templates/party/activity.html'), encoding='utf-8').read()
    assert 'minmax(360px,1fr)' in party_css
    assert 'white-space:nowrap;flex-shrink:0' in ext and 'white-space:nowrap;flex-shrink:0' in pjs
