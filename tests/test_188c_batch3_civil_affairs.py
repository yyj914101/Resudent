# -*- coding: utf-8 -*-
"""188C 第 3 批回归测试：民政单行紧凑胶囊 + 低保 Word 审批页签 + 高龄补贴同页软表 V2 联动一键回填。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding='utf-8')


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p188c-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t188c.db'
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
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return app, client


class TestCivilSingleRowCompactCapsules:
    def test_macro_and_css_enable_compact_single_row_for_civil(self):
        tpl = _read('templates/components/_macros/module_tabs.html')
        css = _read('static/css/components.css')
        assert "sc-chips--civil-compact" in tpl
        assert ".sc-chips--civil-compact .sc-chips__grid" in css
        assert "display: flex;" in css


class TestDibaoWordTabAndColPicker:
    def test_dibao_template_has_word_tab_and_full_col_picker(self):
        html = _read('templates/dibao/list.html')
        assert 'id="dibaoViewTabs"' in html
        assert 'id="dibaoWordSection"' in html
        assert 'id="dibaoWordDocsMount"' in html
        assert "moduleKey: 'dibao'" in html
        assert 'module_word_docs.js' in html
        assert '成员姓名|成员身份证号|家庭编号/地区' in html


class TestElderSubsidyInlineSideBySideSofttable:
    def test_template_and_js_embed_side_by_side_and_autofill(self):
        html = _read('templates/elder_subsidy/list.html')
        js = _read('static/js/pages/elder_subsidy_list.js')
        css = _read('static/css/pages/civil_pages.css')

        for dom_id in ('esViewTabs', 'esChangeSection', 'esChangeSideGrid', 'esAutofillBar', 'esAutofillInput', 'esAutofillResults'):
            assert f'id="{dom_id}"' in html, f'elder_subsidy/list.html 缺失 #{dom_id}'

        assert '/a4-data' in js
        assert '/dynatable/api/elder-subsidy/search' in js
        assert 'elder_subsidy_id' in js
        # 软表工作台真实路由是 /dynatable/t/<code>；写死 /dynatable/v2/ 会 404（本批真模型修）
        assert "'/dynatable/t/' + encodeURIComponent(hit.code)" in js
        assert '/dynatable/v2/' not in js
        assert '.es-sbs-grid' in css and '.es-sbs-panel' in css

    def test_dynatable_create_record_with_elder_subsidy_id_autofill(self, tmp_path, monkeypatch):
        from models import DynamicField, DynamicTable, ElderSubsidy, db
        from utils.crypto import key_holder, sha256_hash

        app, client = _make_client(tmp_path, monkeypatch)
        with app.app_context():
            es = ElderSubsidy(
                name='张高龄',
                id_card_enc=key_holder.encrypt('511324193805061234'),
                id_card_hash=sha256_hash('511324193805061234'),
                gender='男',
                age=88,
                subsidy_month='2026-10',
                standard_amount=100.0,
                reissue_amount=0.0,
                total_amount=100.0,
                registered_address='日兴镇石垭社区1组',
                issue_status='正常发放',
                status='有效',
            )
            db.session.add(es)
            tbl = DynamicTable(
                code='test_gaoling_188c',
                name='高龄津贴增减变动表（减少侧）',
                module_key='civil',
                group_name='民政对象',
            )
            db.session.add(tbl)
            db.session.flush()
            for idx, (ck, dn, dt, sens) in enumerate([
                ('f01', '序号', 'number', 'none'),
                ('f02', '姓名', 'text', 'none'),
                ('f03', '身份证号', 'text', 'identity'),
                ('f04', '年龄', 'number', 'none'),
                ('f05', '户籍地址', 'text', 'none'),
            ]):
                db.session.add(DynamicField(
                    table_id=tbl.id, code=ck, display_name=dn, data_type=dt, sensitivity=sens, sort_order=idx
                ))
            db.session.commit()
            es_id = es.id

        resp = client.post(
            '/dynatable/api/t/test_gaoling_188c/record/create',
            json={'elder_subsidy_id': es_id},
        )
        body = resp.get_json()
        assert resp.status_code == 200 and body['success'] is True, body

        a4 = client.get('/dynatable/api/t/test_gaoling_188c/a4-data').get_json()
        assert a4['success'] is True
        recs = a4['data']['records']
        assert len(recs) == 1
        assert recs[0]['f02'] == '张高龄'
        assert str(recs[0]['f04']) == '88'
        assert '石垭社区' in str(recs[0]['f05'])
