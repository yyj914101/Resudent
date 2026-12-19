# -*- coding: utf-8 -*-
"""Patch 175 回归测试：
1. 居民管理 404 修复 + 工具栏原型对齐 + /resident/api/stats 动态 filter_options
2. 党建 / 退休人员 / 应急管理 动态筛选接口
3. elder_subsidy 与 retired_persons 接入主档同步、死亡软失效与级联撤回
4. lint_legacy_classes.py 门禁全绿
"""
import json
import os
import subprocess
import sys
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _make_app(tmp_path, monkeypatch):
    from config import Config
    monkeypatch.setattr(Config, 'SQLALCHEMY_DATABASE_URI', f'sqlite:///{tmp_path / "t175.db"}')
    monkeypatch.setenv('SECRET_KEY', 'test-secret-175')
    monkeypatch.setenv('WTF_CSRF_ENABLED', 'false')
    from app import create_app
    from models import db, User, Role
    from utils.crypto import key_holder
    app = create_app()
    app.config['TESTING'] = True
    with app.app_context():
        db.create_all()
        from cryptography.fernet import Fernet; key_holder._key = Fernet.generate_key()
        role = Role.query.filter_by(name='admin').first()
        if not role:
            role = Role(name='admin', description='管理员', permissions='*')
            db.session.add(role)
            db.session.flush()
        u = User.query.filter_by(username='admin').first()
        if not u:
            u = User(username='admin', real_name='测试管理员', role_id=role.id, is_active=True)
            u.set_password('Admin123456!')
            db.session.add(u)
            db.session.commit()
    return app


def _login_client(app):
    client = app.test_client()
    with client.session_transaction() as s:
        from models import User
        with app.app_context():
            u = User.query.filter_by(username='admin').first()
            s['user_id'] = u.id
            s['username'] = u.username
            s['role'] = 'admin'
            s['is_admin'] = True
    return client


def test_resident_ui_contracts_and_no_broken_dicts_api():
    js = open(os.path.join(ROOT, 'static/js/pages/resident_list.js'), encoding='utf-8').read()
    assert "$.get('/api/dicts/" not in js and 'fetch("/api/dicts/' not in js, 'resident_list.js 不应再请求不存在的 /api/dicts/ 端点'
    assert 'filter_options' in js
    assert "refresh.cs" in js

    html = open(os.path.join(ROOT, 'templates/resident/list.html'), encoding='utf-8').read()
    assert 'id="searchStatus"' in html and 'width:118px' in html
    assert 'id="searchFlowStatus"' in html
    assert 'id="searchHouseholdProp"' in html and 'width:152px' in html
    assert 'id="btnSearch"' in html and 'sc-btn--primary' in html
    assert '<option value="脱贫户">' not in html, '户属性筛选应由真实业务数据动态填充'
    assert '<option value="农业户口">' not in html, '户别筛选应由真实业务数据动态填充'


def test_dynamic_filter_options_across_modules(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    client = _login_client(app)

    from models import db, Resident, PartyMember, RetiredPerson, EmergencySupply, EmergencyDutySchedule
    from utils.crypto import sha256_hash

    with app.app_context():
        db.session.add_all([
            Resident(
                name='测试居民甲', id_card_hash=sha256_hash('450000199001010011'),
                village_group='红星一组', politics_status='中共党员',
                household_type='农村户籍', household_property='一般农户', status='normal'
            ),
            Resident(
                name='测试居民乙', id_card_hash=sha256_hash('450000199102020022'),
                village_group='红星二组', politics_status='群众',
                household_type='城镇户籍', household_property='低保户', status='normal'
            ),
            PartyMember(
                name='测试党员甲', id_card_hash=sha256_hash('450000199001010011'),
                branch='测试村第一党支部', member_type='正式党员'
            ),
            RetiredPerson(
                name='测试退休甲', id_card_hash=sha256_hash('450000195501010033'),
                village_group='红星三组', unit_type='企业'
            ),
            RetiredPerson(
                name='测试退休乙', id_card_hash=sha256_hash('450000195601010044'),
                village_group='', unit_type='失地农民'
            ),
            EmergencySupply(category='防汛物资', name='抽水泵', quantity=2),
            EmergencyDutySchedule(
                duty_type='森林防火', duty_year='2027', duty_date='2027-04-01', staff_name='值班员甲'
            ),
        ])
        db.session.commit()

    # 1. /resident/api/stats
    r = client.get('/resident/api/stats').get_json()
    assert r['success'] is True
    fo = r['data']['filter_options']
    assert fo['village_groups'] == ['红星一组', '红星二组']
    assert set(fo['politics_statuses']) == {'中共党员', '群众'}
    assert set(fo['household_types']) == {'农村户籍', '城镇户籍'}
    assert set(fo['household_props']) == {'一般农户', '低保户'}

    # 2. /party/api/filter-options
    rp = client.get('/party/api/filter-options').get_json()
    assert rp['success'] is True
    assert rp['data']['branches'] == ['测试村第一党支部']
    assert all('三合村' not in b for b in rp['data']['branches'])
    assert isinstance(rp['data']['identities'], list)

    # 3. /pension/retired/api/stats
    rr = client.get('/pension/retired/api/stats').get_json()
    assert rr['success'] is True
    assert rr['data']['village_groups'] == ['红星三组']
    assert rr['data']['has_empty_group'] is True

    # 4. /safety/api/emergency/supplies & /duty
    rs = client.get('/safety/api/emergency/supplies').get_json()
    assert rs['success'] is True
    assert rs['data']['categories'] == ['防汛物资']

    rd = client.get('/safety/api/emergency/duty').get_json()
    assert rd['success'] is True
    assert rd['data']['years'] == ['2027']
    assert rd['data']['duty_types'] == ['森林防火']


def test_elder_subsidy_and_retired_persons_sync_and_death_cascade(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)

    from models import db, Resident, ElderSubsidy, RetiredPerson, DeathReport, CascadeChecklist
    from models.death_report import CascadeService
    from utils.crypto import sha256_hash, key_holder
    from utils.resident_sync import ResidentSyncService

    id_no = '450000194001010099'
    id_hash = sha256_hash(id_no)
    old_phone = '13800001111'
    new_phone = '13900002222'

    with app.app_context():
        res = Resident(
            name='高龄测试老人',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            gender='男',
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
            address='测试村旧址1号',
            village_group='一组',
            status='normal',
        )
        db.session.add(res)
        db.session.flush()

        es = ElderSubsidy(
            name='高龄测试老人',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            gender='男',
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
            registered_detail_address='测试村旧址1号',
            issue_status='正常发放',
            status='有效',
        )
        rp = RetiredPerson(
            resident_id=res.id,
            name='高龄测试老人',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            gender='男',
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
            home_address='测试村旧址1号',
            village_group='一组',
            status='有效',
        )
        db.session.add_all([es, rp])
        db.session.commit()

        # ① 主档同步到 elder_subsidy & retired_persons
        res.name = '高龄老人新名'
        res.phone_enc = key_holder.encrypt(new_phone)
        res.phone_hash = sha256_hash(new_phone)
        res.address = '测试村新址88号'
        res.village_group = '二组'
        changes = {
            'name': ('高龄测试老人', '高龄老人新名'),
            'phone': (old_phone, new_phone),
            'address': ('测试村旧址1号', '测试村新址88号'),
            'village_group': ('一组', '二组'),
        }
        affected = ResidentSyncService.propagate(res, changes, operator='admin')
        db.session.commit()

        assert affected.get('elder_subsidy') == 1
        assert affected.get('retired_persons') == 1
        db.session.refresh(es)
        db.session.refresh(rp)
        assert es.name == '高龄老人新名'
        assert es.registered_detail_address == '测试村新址88号'
        assert key_holder.decrypt(es.phone_enc) == new_phone
        assert rp.name == '高龄老人新名'
        assert rp.home_address == '测试村新址88号'
        assert rp.village_group == '二组'
        assert key_holder.decrypt(rp.phone_enc) == new_phone

        # ② 死亡级联：软失效 + 停发
        dr = DeathReport(
            deceased_name='高龄老人新名',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            death_date=date(2026, 12, 1),
            cascade_status='pending',
        )
        db.session.add(dr)
        db.session.commit()

        c_res = CascadeService.run_cascade(dr, operator_id='admin')
        db.session.commit()
        assert c_res['elder_subsidy'] == 1
        assert c_res['retired_persons'] == 1

        db.session.refresh(es)
        db.session.refresh(rp)
        assert es.status == '失效'
        assert es.issue_status == '已停发'
        assert es.invalid_reason == '死亡注销'
        assert rp.status == '失效'
        assert rp.invalid_reason == '死亡注销'

        chk = CascadeChecklist.query.get(c_res['checklist_id'])
        chk_data = json.loads(chk.affected_items)
        assert chk_data['counts']['elder_subsidy'] == 1
        assert chk_data['counts']['retired_persons'] == 1

        # ③ 死亡级联撤回：恢复有效与正常发放
        r_res = CascadeService.revoke_cascade(dr, operator_id='admin')
        db.session.commit()
        assert r_res['elder_subsidy'] == 1
        assert r_res['retired_persons'] == 1

        db.session.refresh(es)
        db.session.refresh(rp)
        assert es.status == '有效'
        assert es.issue_status == '正常发放'
        assert es.invalid_reason is None
        assert rp.status == '有效'
        assert rp.invalid_reason is None


def test_lint_legacy_classes_gate_passes():
    p = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'scripts/checks/lint_legacy_classes.py')],
        capture_output=True, text=True, cwd=ROOT
    )
    assert p.returncode == 0, f'lint_legacy_classes.py failed:\n{p.stdout}\n{p.stderr}'
    assert 'PASS' in p.stdout


def test_project_wide_toolbar_widths_and_no_hardcoded_groups():
    civ = open(os.path.join(ROOT, 'templates/civilization/index.html'), encoding='utf-8').read()
    assert 'id="actFilterSelect" style="width:' in civ
    notice = open(os.path.join(ROOT, 'templates/notice/list.html'), encoding='utf-8').read()
    assert 'id="recYear"' in notice and 'width:104px' in notice
    assert 'id="recMonth"' in notice and 'width:88px' in notice
    assert 'id="exportFormat"' in notice and 'width:92px' in notice
    cert = open(os.path.join(ROOT, 'templates/certificate/list.html'), encoding='utf-8').read()
    assert 'id="editorBlock"' in cert and 'width:92px' in cert
    assert 'id="editorFontName"' in cert and 'width:136px' in cert
    assert 'id="editorFontSize"' in cert and 'width:76px' in cert
    retired = open(os.path.join(ROOT, 'templates/pension/retired.html'), encoding='utf-8').read()
    assert '<option value="1组">' not in retired
    screen = open(os.path.join(ROOT, 'templates/screen/manage.html'), encoding='utf-8').read()
    assert '三合村' not in screen


def test_youshu_death_cascade_and_extended_resident_sync(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)

    from models import (
        db, Resident, Youshu, PartyDevelopment, SanitationCleaner,
        WelfareFlexSubsidy, DeathReport, CascadeChecklist
    )
    from models.death_report import CascadeService
    from utils.crypto import sha256_hash, key_holder
    from utils.resident_sync import ResidentSyncService

    id_no = '450000195001010088'
    id_hash = sha256_hash(id_no)
    old_phone = '13600001111'
    new_phone = '13700002222'

    with app.app_context():
        res = Resident(
            name='联动测试甲',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            gender='男',
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
            status='normal',
        )
        db.session.add(res)
        db.session.flush()

        ys = Youshu(
            name='联动测试甲',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
            status='有效',
        )
        pd = PartyDevelopment(
            name='联动测试甲',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
        )
        sc = SanitationCleaner(
            name='联动测试甲',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            phone_enc=key_holder.encrypt(old_phone),
            phone_hash=sha256_hash(old_phone),
        )
        wf = WelfareFlexSubsidy(
            resident_id=res.id,
            name='联动测试甲',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            apply_year=2026,
            subsidy_type='4050社保补贴',
        )
        db.session.add_all([ys, pd, sc, wf])
        db.session.commit()

        # ① 主档同步：覆盖 party_development / sanitation_cleaners / welfare_flex_subsidy
        res.name = '联动测试新名'
        res.phone_enc = key_holder.encrypt(new_phone)
        res.phone_hash = sha256_hash(new_phone)
        affected = ResidentSyncService.propagate(
            res, {'name': ('联动测试甲', '联动测试新名'), 'phone': (old_phone, new_phone)}, operator='admin'
        )
        db.session.commit()
        assert affected.get('party_development') == 1
        assert affected.get('sanitation_cleaners') == 1
        assert affected.get('welfare_flex_subsidy') == 1
        db.session.refresh(pd)
        db.session.refresh(sc)
        db.session.refresh(wf)
        assert pd.name == '联动测试新名' and key_holder.decrypt(pd.phone_enc) == new_phone
        assert sc.name == '联动测试新名' and key_holder.decrypt(sc.phone_enc) == new_phone
        assert wf.name == '联动测试新名'

        # ② 死亡级联 + 撤回：覆盖 youshu
        dr = DeathReport(
            deceased_name='联动测试新名',
            id_card_enc=key_holder.encrypt(id_no),
            id_card_hash=id_hash,
            death_date=date(2026, 12, 2),
            cascade_status='pending',
        )
        db.session.add(dr)
        db.session.commit()

        c_res = CascadeService.run_cascade(dr, operator_id='admin')
        db.session.commit()
        assert c_res['youshu'] == 1
        db.session.refresh(ys)
        assert ys.status == '失效' and ys.invalid_reason == '死亡注销'
        chk = CascadeChecklist.query.get(c_res['checklist_id'])
        assert json.loads(chk.affected_items)['counts']['youshu'] == 1

        r_res = CascadeService.revoke_cascade(dr, operator_id='admin')
        db.session.commit()
        assert r_res['youshu'] == 1
        db.session.refresh(ys)
        assert ys.status == '有效' and ys.invalid_reason is None
