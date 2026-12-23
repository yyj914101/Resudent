# -*- coding: utf-8 -*-
"""Patch 221 回归测试：
1. 首页户口类型与家庭户属性分布改为真实业务数据动态聚合（去写死、不显示未登记柱子）；
2. 顶栏常驻全局搜索快捷候选 + 居民 360° 个人全景聚合（方案 A 居中弹窗 + 独立页 + RBAC 权限隔离）。
"""
import re
from datetime import date
from pathlib import Path

import pytest

from models import db
from models.care_target import CareTarget, SpecialSupport, UnsupportedChild
from models.dibao import Dibao
from models.dict_model import DictCategory, DictItem
from models.disabled import Disabled
from models.elder_subsidy import ElderSubsidy
from models.log import OperationLog
from models.medical_insurance import MedicalInsurance
from models.party import PartyMember
from models.resident import Resident
from models.resident_tag import ResidentTag
from models.retired_person import RetiredPerson
from models.subsidy_project import SubsidyProject, SubsidyRecord
from models.user import Role, User
from models.veteran import Veteran
from models.welfare_flex_subsidy import WelfareFlexSubsidy
from models.welfare_job import WelfareJob
from models.youshu import Youshu
from utils.crypto import generate_salt, key_holder, sha256_hash
from utils.medical_field_catalog import PENSION_INSURANCE_TYPE

ROOT = Path(__file__).resolve().parent.parent


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user.id
        sess['username'] = user.username
        sess['role_id'] = user.role_id


def _make_role_and_user(app, role_name, perm_keys, username, special_keys=()):
    import json
    payload = {
        '__schema_version__': 3,
        'special': {
            'view_sensitive': False,
            'death_confirm': False,
            'import_batch': False,
            'backup_restore': False,
            'mask_config': False,
        },
    }
    for key in special_keys:
        payload['special'][key] = True
    for k in perm_keys:
        payload[k] = True
    with app.app_context():
        role = Role(name=role_name, description='test', permissions=json.dumps(payload))
        db.session.add(role)
        db.session.flush()
        user = User(username=username, real_name=username, role_id=role.id, is_active=True)
        user.set_password('Test@123456')
        db.session.add(user)
        db.session.commit()
        return user.id, role.id


def _seed_profile_matrix(app):
    """建立覆盖所有 360° 数据来源的真实记录，供权限矩阵逐项断言。"""
    id_card = '51012219600101001X'
    id_hash = sha256_hash(id_card)
    with app.app_context():
        key_holder.initialize(
            'patch221-profile-test',
            salt=generate_salt(),
            iterations=1000,
        )
        resident = Resident(
            name='矩阵居民',
            id_card=None,
            id_card_hash=id_hash,
            id_card_enc=key_holder.encrypt(id_card),
            gender='男',
            birth_date=date(1960, 1, 1),
            nation='汉族',
            phone=None,
            phone_enc=key_holder.encrypt('13800001234'),
            village_group='一组',
            household_code='H900',
            household_name='矩阵居民',
            relationship='户主',
            household_type='城镇户口',
            household_property='低保户',
            address='测试地址',
            status='normal',
            is_dibao='是',
            is_party_member='是',
            politics_status='中共党员',
        )
        db.session.add(resident)
        db.session.flush()
        rid = resident.id

        dibao = Dibao(
            resident_id=rid,
            name=resident.name,
            id_card_hash=id_hash,
            household_id_card_hash=id_hash,
            dibao_type='农村低保A类',
            household_amount=510.0,
            payment_month='2026-12',
            support_status='已认定',
            status='有效',
        )
        party = PartyMember(
            name=resident.name,
            id_card_hash=id_hash,
            branch='第一党支部',
            join_date=date(2000, 7, 1),
            member_identity='正式党员',
            party_status='在册',
            fee_note='正常缴纳',
        )
        medical = MedicalInsurance(
            resident_id=rid,
            name=resident.name,
            id_card_hash=id_hash,
            payment_year=2026,
            insurance_type='城乡居民医保',
            is_paid='已缴费',
            insurance_status='正常参保',
        )
        pension = MedicalInsurance(
            resident_id=rid,
            name=resident.name,
            id_card_hash=id_hash,
            payment_year=2026,
            insurance_type=PENSION_INSURANCE_TYPE,
            is_paid='已缴费',
            benefit_cert_status='已认证',
        )
        retired = RetiredPerson(
            resident_id=rid,
            name=resident.name,
            id_card_hash=id_hash,
            retire_nature='企业退休',
            unit_type='企业',
            verify_status='已认证',
            status='有效',
        )
        project = SubsidyProject(
            name='专项补贴项目',
            project_type='其他',
            cycle='年度',
            status='启用',
        )
        subsidy_record = SubsidyRecord(
            resident_id=rid,
            project_id=None,
            issue_date=date(2026, 6, 1),
            period='2026-06',
            amount=620.0,
            status='正常',
        )
        elder = ElderSubsidy(
            name=resident.name,
            id_card_hash=id_hash,
            total_amount=110.0,
            subsidy_month='2026-12',
            issue_status='已发放',
            status='有效',
        )
        youshu = Youshu(
            name=resident.name,
            id_card_hash=id_hash,
            care_category='伤残军人',
            amount=130.0,
            support_status='已认定',
            status='有效',
        )
        special = SpecialSupport(
            household_name=resident.name,
            household_id_card_hash=id_hash,
            support_mode='分散供养',
            payment_month='2026-12',
            guarantee_amount=710.0,
            status='有效',
        )
        welfare_flex = WelfareFlexSubsidy(
            name=resident.name,
            id_card_hash=id_hash,
            resident_id=rid,
            apply_year=2026,
            subsidy_type='社保补贴',
            amount=320.0,
            apply_status='已发放',
        )
        welfare_job = WelfareJob(
            name=resident.name,
            id_card_hash=id_hash,
            job_type='保洁员',
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            monthly_amount=210.0,
        )
        disabled = Disabled(
            resident_id=rid,
            name=resident.name,
            id_card_hash=id_hash,
            disability_type='肢体',
            disability_level='四级',
            subsidy_living=80.0,
            subsidy_nursing=40.0,
            status='有效',
        )
        veteran = Veteran(
            name=resident.name,
            id_card_hash=id_hash,
            retire_category='自主就业',
            key_group_category='重点优抚',
        )
        care = CareTarget(
            resident_id=rid,
            name=resident.name,
            id_card_hash=id_hash,
            target_type='老人',
            elder_type='困难',
            care_type='重点关爱',
            status='有效',
        )
        tags = [
            ResidentTag(resident_id=rid, tag_code=code, status='有效')
            for code in (
                '低保', '高龄补贴', '优抚对象', '残疾', '困难老人', '特困供养',
                '退役军人', '留守儿童', '困境儿童', '人工标签',
            )
        ]
        tags.extend([
            ResidentTag(resident_id=rid, tag_code='历史人工标签', status=''),
            ResidentTag(resident_id=rid, tag_code='失效标签', status='失效'),
            ResidentTag(resident_id=rid, tag_code='invalid标签', status='invalid'),
        ])
        db.session.add_all([
            dibao,
            party,
            medical,
            pension,
            retired,
            project,
            elder,
            youshu,
            special,
            welfare_flex,
            welfare_job,
            disabled,
            veteran,
            care,
            *tags,
        ])
        db.session.flush()
        subsidy_record.project_id = project.id
        db.session.add(subsidy_record)
        db.session.commit()
        return {
            'resident_id': rid,
            'id_card': id_card,
            'id_hash': id_hash,
            'amounts': {
                'dibao': 510.0,
                'subsidy': 620.0,
                'elder': 110.0,
                'youshu': 130.0,
                'special': 710.0,
                'welfare_flex': 320.0,
                'welfare_job': 210.0,
                'disabled_living': 80.0,
                'disabled_nursing': 40.0,
            },
        }


def test_dashboard_dynamic_hukou_and_household_property_no_unregistered_bar(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        # 清空居民后写入真实业务形态数据：城镇户口/农村户口/统一居民户口 + 仅低保户 + 未登记空值
        Resident.query.delete()
        rows = [
            Resident(name='张三', household_code='H101', household_type='统一居民户口', household_property='低保户', village_group='一组', status='normal'),
            Resident(name='张四', household_code='H101', household_type='统一居民户口', household_property='低保户', village_group='一组', status='normal'),
            Resident(name='李五', household_code='H102', household_type='农村户口', household_property='', village_group='一组', status='normal'),
            Resident(name='王六', household_code='H103', household_type='城镇户口', household_property=None, village_group='二组', status='normal'),
            Resident(name='赵七', household_code='H104', household_type='', household_property='', village_group='二组', status='normal'),
        ]
        db.session.add_all(rows)
        db.session.commit()

        from routes.dashboard import _stats_payload
        payload = _stats_payload()

        ht = payload['household_type_stats']
        hp = payload['household_prop_stats']

        # 户口类型仅包含真实存在的 3 类，不含旧种子「农业户口/非农业户口」和「未登记」
        assert set(ht.keys()) == {'统一居民户口', '农村户口', '城镇户口'}
        assert ht['统一居民户口']['people_count'] == 2
        assert ht['农村户口']['people_count'] == 1
        assert ht['城镇户口']['people_count'] == 1
        assert '农业户口' not in ht and '非农业户口' not in ht and '未登记' not in ht

        # 家庭户属性分布仅包含真实存在的「低保户」，不含旧种子「一般农户/五保户/监测户/脱贫户」和「未登记」
        assert set(hp.keys()) == {'低保户'}
        assert hp['低保户']['count'] == 1  # H101 为同一户
        assert hp['低保户']['people_count'] == 2
        for stale in ('一般农户', '五保户', '监测户', '脱贫户', '未登记'):
            assert stale not in hp

        # 后续用户新增任意新户属性，自动出现无需改代码
        db.session.add(Resident(name='周八', household_code='H105', household_type='城镇户口', household_property='重点帮扶户', village_group='二组', status='normal'))
        db.session.commit()
        payload2 = _stats_payload()
        assert '重点帮扶户' in payload2['household_prop_stats']
        assert payload2['household_prop_stats']['重点帮扶户']['count'] == 1


def test_quick_search_and_profile_360_full_aggregation_and_rbac_isolation(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    id_card_1 = '51012219590412381X'
    id_hash_1 = sha256_hash(id_card_1)
    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        assert admin is not None

        r1 = Resident(
            name='张建国',
            id_card=id_card_1,
            id_card_hash=id_hash_1,
            gender='男',
            birth_date=date(1959, 4, 12),
            nation='汉族',
            phone='13880245619',
            village_group='向阳组',
            household_code='H0038',
            relationship='户主',
            household_type='统一居民户口',
            household_property='低保户',
            politics_status='中共党员',
            is_dibao='是',
            is_party_member='是',
            status='normal',
        )
        r2 = Resident(
            name='王桂芳',
            id_card='510122196209214026',
            id_card_hash=sha256_hash('510122196209214026'),
            gender='女',
            birth_date=date(1962, 9, 21),
            village_group='向阳组',
            household_code='H0038',
            relationship='配偶',
            household_type='统一居民户口',
            household_property='低保户',
            status='normal',
        )
        db.session.add_all([r1, r2])
        db.session.flush()
        r1_id = r1.id

        db.session.add(Dibao(
            resident_id=r1_id,
            name='张建国',
            id_card_hash=id_hash_1,
            dibao_type='农村低保A类',
            household_amount=680.0,
            payment_month='2026-12',
            support_status='在保',
            status='valid',
        ))
        db.session.add(PartyMember(
            name='张建国',
            id_card_hash=id_hash_1,
            branch='村第一党支部',
            party_status='正式党员',
            fee_note='2026年已缴清',
        ))
        db.session.add(MedicalInsurance(
            resident_id=r1_id,
            name='张建国',
            id_card_hash=id_hash_1,
            payment_year=2026,
            insurance_type='城乡居民医保',
            is_paid='已缴费',
        ))
        db.session.add(MedicalInsurance(
            resident_id=r1_id,
            name='张建国',
            id_card_hash=id_hash_1,
            payment_year=2026,
            insurance_type=PENSION_INSURANCE_TYPE,
            is_paid='已缴费',
            benefit_cert_status='已认证',
        ))
        proj = SubsidyProject(name='耕地地力保护补贴', project_type='惠农补贴', cycle='年度', status='启用')
        db.session.add(proj)
        db.session.flush()
        db.session.add(SubsidyRecord(
            resident_id=r1_id,
            project_id=proj.id,
            issue_date=date(2026, 6, 1),
            period='2026',
            amount=620.0,
            status='已发放',
        ))
        db.session.add(ElderSubsidy(
            name='张建国',
            id_card_hash=id_hash_1,
            total_amount=100.0,
            subsidy_month='2026-12',
            issue_status='已发放',
            status='valid',
        ))
        db.session.add(WelfareFlexSubsidy(
            resident_id=r1_id,
            name='张建国',
            id_card_hash=id_hash_1,
            apply_year=2026,
            subsidy_type='社保补贴',
            amount=300.0,
            apply_status='已发放',
        ))
        db.session.add(Disabled(
            resident_id=r1_id,
            name='张建国',
            id_card_hash=id_hash_1,
            disability_type='肢体',
            disability_level='四级',
            subsidy_living=80.0,
            subsidy_nursing=0.0,
            status='valid',
        ))
        db.session.commit()

    # 1. 管理员快捷搜索（按姓名、户号、身份证号）
    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
    _login(client, admin)

    resp_q = client.get('/resident/api/quick-search?q=H0038')
    assert resp_q.status_code == 200
    jq = resp_q.get_json()
    assert jq['success'] is True and jq['total'] == 2
    assert all('****' in it['id_card_masked'] for it in jq['data'])

    resp_id = client.get(f'/resident/api/quick-search?q={id_card_1}')
    assert resp_id.status_code == 200
    assert resp_id.get_json()['total'] == 1

    # 2. 管理员 360° 全景接口
    resp_360 = client.get(f'/resident/api/profile-360/{r1_id}')
    assert resp_360.status_code == 200
    d = resp_360.get_json()['data']
    assert d['basic']['name'] == '张建国'
    assert d['basic']['household_type'] == '统一居民户口'
    assert d['basic']['household_property'] == '低保户'
    assert len(d['family_members']) == 2
    assert d['dibao']['allowed'] is True and d['dibao']['active'] is True and d['dibao']['monthly_amount'] == 680.0
    assert d['party']['allowed'] is True and d['party']['active'] is True and d['party']['branch'] == '村第一党支部'
    assert d['medical']['allowed'] is True and d['medical']['paid'] is True and d['medical']['year'] == 2026
    assert d['pension']['allowed'] is True and d['pension']['certified'] is True
    assert d['subsidies']['allowed'] is True
    # 680(低保) + 620(耕地) + 100(高龄) + 300(灵活就业) + 80(困难残疾生活) = 1780
    assert d['subsidies']['total_amount'] == pytest.approx(1780.0)

    # 3. 独立页路由
    resp_page = client.get(f'/resident/profile/{r1_id}')
    assert resp_page.status_code == 200
    html = resp_page.get_data(as_text=True)
    assert 'scProfile360Standalone' in html
    assert f'data-resident-id="{r1_id}"' in html

    # 4. RBAC 权限隔离：仅有 resident.view + party.view 的角色，不得看到低保/医保/农保/补贴金额
    lim_uid, _ = _make_role_and_user(
        app,
        '仅居民党建专员',
        ['resident.view', 'party.view'],
        'limited_p221_user',
    )
    with app.app_context():
        lim_user = db.session.get(User, lim_uid)
    _login(client, lim_user)

    resp_lim = client.get(f'/resident/api/profile-360/{r1_id}')
    assert resp_lim.status_code == 200
    dl = resp_lim.get_json()['data']
    assert dl['party']['allowed'] is True
    assert dl['dibao']['allowed'] is False
    assert dl['medical']['allowed'] is False
    assert dl['pension']['allowed'] is False
    assert dl['subsidies']['allowed'] is False
    assert dl['subsidies']['items'] == []
    assert dl['subsidies']['total_amount'] == 0

    # 5. 无 resident.view 权限的角色应被拒绝（403）
    nores_uid, _ = _make_role_and_user(
        app,
        '无居民权角色',
        ['party.view'],
        'nores_p221_user',
    )
    with app.app_context():
        nores_user = db.session.get(User, nores_uid)
    _login(client, nores_user)
    assert client.get('/resident/api/quick-search?q=张建国').status_code == 403
    assert client.get(f'/resident/api/profile-360/{r1_id}').status_code == 403
    assert client.get(f'/resident/profile/{r1_id}').status_code == 403


def _login_user_id(client, app, user_id):
    with app.app_context():
        user = db.session.get(User, user_id)
    _login(client, user)


def _extra_value(data, label):
    for item in data.get('extras') or []:
        if item.get('label') == label:
            return item.get('value') or ''
    return ''


def _active_tag_set(data):
    raw = _extra_value(data, '有效人群标签')
    return set(raw.split('、')) if raw and raw != '无' else set()


def test_profile_360_module_permission_matrix_and_masking_isolation(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    seed = _seed_profile_matrix(app)
    rid = seed['resident_id']

    only_uid, _ = _make_role_and_user(
        app, '仅居民查看221', ['resident.view'], 'only_res_221',
    )
    _login_user_id(client, app, only_uid)

    least = client.get(f'/resident/api/profile-360/{rid}')
    assert least.status_code == 200
    assert least.headers.get('Cache-Control') == 'no-store'
    body = least.get_data(as_text=True)
    assert seed['id_card'] not in body
    assert '13800001234' not in body
    least_data = least.get_json()['data']
    assert least_data['dibao'] == {'allowed': False}
    assert least_data['party'] == {'allowed': False}
    assert least_data['medical'] == {'allowed': False}
    assert least_data['pension'] == {'allowed': False}
    assert least_data['subsidies']['allowed'] is False
    assert least_data['subsidies']['items'] == []
    assert least_data['subsidies']['total_amount'] == 0
    assert not least_data['basic'].get('can_view_sensitive')
    assert 'id_card_full' not in least_data['basic']
    assert 'phone_full' not in least_data['basic']
    assert _active_tag_set(least_data) == {'人工标签', '历史人工标签'}

    # Patch 228 升级：支持身份证片段/后12位模糊检索，但无 view_sensitive 时仍严格脱敏不泄露明文。
    partial = client.get('/resident/api/quick-search?q=5101221960')
    assert partial.status_code == 200 and partial.get_json()['total'] == 1
    assert seed['id_card'] not in partial.get_data(as_text=True)
    exact = client.get('/resident/api/quick-search?q=510122%2019600101001x')
    assert exact.status_code == 200 and exact.get_json()['total'] == 1
    exact_item = exact.get_json()['data'][0]
    assert exact_item['is_dibao'] is False
    assert exact_item['is_party_member'] is False
    assert exact_item['can_medical'] is False
    assert seed['id_card'] not in exact.get_data(as_text=True)
    assert '13800001234' not in exact.get_data(as_text=True)

    matrix = [
        (
            '低保限权221', ['resident.view', 'dibao.view'],
            {
                'dibao': True, 'party': False, 'medical': False, 'pension': False,
                'subsidy_allowed': True, 'total': 750.0,
                'types': ('低保金', '高龄补贴', '优抚补贴'),
                'tags': {'低保', '高龄补贴', '优抚对象', '人工标签', '历史人工标签'},
            },
        ),
        (
            '关爱限权221', ['resident.view', 'care.view'],
            {
                'dibao': False, 'party': False, 'medical': False, 'pension': False,
                'subsidy_allowed': True, 'total': 710.0,
                'types': ('特困供养',),
                'tags': {'困难老人', '特困供养', '人工标签', '历史人工标签'},
            },
        ),
        (
            '残疾限权221', ['resident.view', 'disabled.view'],
            {
                'dibao': False, 'party': False, 'medical': False, 'pension': False,
                'subsidy_allowed': True, 'total': 120.0,
                'types': ('残疾',),
                'tags': {'残疾', '人工标签', '历史人工标签'},
            },
        ),
        (
            '退役限权221', ['resident.view', 'veteran.view'],
            {
                'dibao': False, 'party': False, 'medical': False, 'pension': False,
                'subsidy_allowed': False, 'total': 0.0,
                'types': (),
                'tags': {'退役军人', '人工标签', '历史人工标签'},
            },
        ),
        (
            '医保限权221', ['resident.view', 'medical_insurance.view'],
            {
                'dibao': False, 'party': False, 'medical': True, 'pension': False,
                'subsidy_allowed': False, 'total': 0.0,
                'types': (),
                'tags': {'人工标签', '历史人工标签'},
            },
        ),
        (
            '养老限权221', ['resident.view', 'pension.view'],
            {
                'dibao': False, 'party': False, 'medical': False, 'pension': True,
                'subsidy_allowed': False, 'total': 0.0,
                'types': (),
                'tags': {'人工标签', '历史人工标签'},
            },
        ),
        (
            '补贴限权221', ['resident.view', 'subsidy.view'],
            {
                'dibao': False, 'party': False, 'medical': False, 'pension': False,
                'subsidy_allowed': True, 'total': 620.0,
                'types': ('专项补贴项目',),
                'tags': {'人工标签', '历史人工标签'},
            },
        ),
        (
            '就业限权221', ['resident.view', 'welfare.view'],
            {
                'dibao': False, 'party': False, 'medical': False, 'pension': False,
                'subsidy_allowed': True, 'total': 530.0,
                'types': ('灵活就业补贴', '公益性岗位补贴'),
                'tags': {'人工标签', '历史人工标签'},
            },
        ),
    ]

    for role_name, perms, expected in matrix:
        uid, _ = _make_role_and_user(
            app, role_name, perms, f'u_{role_name}',
        )
        _login_user_id(client, app, uid)
        resp = client.get(f'/resident/api/profile-360/{rid}')
        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['dibao']['allowed'] is expected['dibao']
        assert data['party']['allowed'] is expected['party']
        assert data['medical']['allowed'] is expected['medical']
        assert data['pension']['allowed'] is expected['pension']
        assert data['subsidies']['allowed'] is expected['subsidy_allowed']
        assert data['subsidies']['total_amount'] == pytest.approx(expected['total'])
        joined_types = '|'.join(item['type'] for item in data['subsidies']['items'])
        for needle in expected['types']:
            assert needle in joined_types
        if expected['total'] == 0:
            assert data['subsidies']['items'] == []
        assert _active_tag_set(data) == expected['tags']

    # 管理员具备儿童行级可见性；普通限权角色不能看到留守/困境儿童标签。
    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
    _login(client, admin)
    admin_data = client.get(f'/resident/api/profile-360/{rid}').get_json()['data']
    admin_tags = _active_tag_set(admin_data)
    assert {'留守儿童', '困境儿童'} <= admin_tags
    assert '失效标签' not in admin_tags and 'invalid标签' not in admin_tags


def test_profile_360_reveal_requires_second_authorized_request_and_audits(
    isolated_app_factory,
):
    app = isolated_app_factory()
    client = app.test_client()
    seed = _seed_profile_matrix(app)
    rid = seed['resident_id']

    no_sensitive_uid, _ = _make_role_and_user(
        app, '无明文限权221', ['resident.view'], 'no_sensitive_221',
    )
    _login_user_id(client, app, no_sensitive_uid)
    denied = client.get(f'/resident/api/profile-360/{rid}?reveal=1')
    assert denied.status_code == 403
    with app.app_context():
        assert OperationLog.query.filter_by(action='view_sensitive').count() == 0

    sensitive_uid, _ = _make_role_and_user(
        app, '可明文限权221', ['resident.view'], 'sensitive_221',
        special_keys=('view_sensitive',),
    )
    _login_user_id(client, app, sensitive_uid)

    masked = client.get(f'/resident/api/profile-360/{rid}')
    assert masked.status_code == 200
    masked_text = masked.get_data(as_text=True)
    masked_data = masked.get_json()['data']['basic']
    with app.app_context():
        resident_row = db.session.get(Resident, rid)
        assert resident_row.id_card is None and resident_row.phone is None
        assert resident_row.id_card_enc and resident_row.phone_enc
    assert masked_data['can_view_sensitive'] is True
    assert masked_data['id_card_masked'] == '510122********001X'
    assert masked_data['phone_masked'] == '138****1234'
    assert 'id_card_full' not in masked_data and 'phone_full' not in masked_data
    assert seed['id_card'] not in masked_text
    assert '13800001234' not in masked_text

    revealed = client.get(f'/resident/api/profile-360/{rid}?reveal=1')
    assert revealed.status_code == 200
    assert revealed.headers.get('Cache-Control') == 'no-store'
    revealed_basic = revealed.get_json()['data']['basic']
    assert revealed_basic['id_card_full'] == seed['id_card']
    assert revealed_basic['phone_full'] == '13800001234'

    with app.app_context():
        logs = OperationLog.query.filter_by(action='view_sensitive').all()
        assert len(logs) == 1
        log = logs[0]
        assert log.module == 'resident' and log.result == 'success'
        assert f'#{rid}' in log.summary
        assert 'id_card' in log.summary and 'phone' in log.summary
        persisted = f'{log.summary}\n{log.detail}'
        assert seed['id_card'] not in persisted
        assert '13800001234' not in persisted


def test_profile_360_child_isolation_same_name_party_and_soft_invalidation(
    isolated_app_factory,
):
    app = isolated_app_factory()
    client = app.test_client()
    seed = _seed_profile_matrix(app)
    rid = seed['resident_id']

    child_card = '510122201503150011'
    child_hash = sha256_hash(child_card)
    other_card = '510122196202020022'
    other_hash = sha256_hash(other_card)
    with app.app_context():
        child = Resident(
            name='儿童隔离样本221',
            id_card=child_card,
            id_card_hash=child_hash,
            gender='女',
            birth_date=date(2015, 3, 15),
            village_group='二组',
            household_code='H-CHILD-221',
            relationship='子女',
            status='normal',
        )
        same_name = Resident(
            name='矩阵居民',
            id_card=other_card,
            id_card_hash=other_hash,
            gender='男',
            birth_date=date(1962, 2, 2),
            village_group='二组',
            household_code='H-SAME-221',
            relationship='户主',
            status='normal',
        )
        db.session.add_all([child, same_name])
        db.session.commit()
        child_id, same_name_id = child.id, same_name.id

    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
    _login(client, admin)
    admin_same = client.get(f'/resident/api/profile-360/{same_name_id}').get_json()['data']
    # 党内档案按身份证哈希关联，不得因为同名把 seed 居民的党员档案串到此人。
    assert admin_same['party']['allowed'] is True
    assert admin_same['party']['active'] is False
    assert admin_same['party']['branch'] == ''
    assert client.get('/resident/api/quick-search?q=儿童隔离样本221').get_json()['total'] == 1
    assert client.get(f'/resident/api/profile-360/{child_id}').status_code == 200
    assert client.get(f'/resident/profile/{child_id}').status_code == 200

    limited_uid, _ = _make_role_and_user(
        app, '儿童隔离限权221', ['resident.view', 'care.view'], 'child_limited_221',
    )
    _login_user_id(client, app, limited_uid)
    assert client.get('/resident/api/quick-search?q=儿童隔离样本221').get_json()['total'] == 0
    assert client.get(f'/resident/api/profile-360/{child_id}').status_code == 404
    assert client.get(f'/resident/profile/{child_id}').status_code == 404

    # 失效兼容值与历史空状态：失效/invalid 必须排除，旧空状态记录沿用有效语义。
    invalid_card = '510122197010101234'
    invalid_hash = sha256_hash(invalid_card)
    legacy_card = '510122195010101234'
    legacy_hash = sha256_hash(legacy_card)
    with app.app_context():
        invalid_resident = Resident(
            name='软失效样本221',
            id_card=invalid_card,
            id_card_hash=invalid_hash,
            gender='男',
            birth_date=date(1970, 10, 10),
            household_property='',
            is_dibao='否',
            status='normal',
        )
        legacy_resident = Resident(
            name='历史空状态样本221',
            id_card=legacy_card,
            id_card_hash=legacy_hash,
            gender='男',
            birth_date=date(1950, 10, 10),
            household_property='',
            is_dibao='否',
            status='normal',
        )
        db.session.add_all([invalid_resident, legacy_resident])
        db.session.flush()
        db.session.add_all([
            Dibao(
                resident_id=invalid_resident.id,
                name=invalid_resident.name,
                id_card_hash=invalid_hash,
                household_amount=999.0,
                status='失效',
            ),
            Disabled(
                resident_id=invalid_resident.id,
                name=invalid_resident.name,
                id_card_hash=invalid_hash,
                disability_type='肢体',
                subsidy_living=888.0,
                status='invalid',
            ),
            ElderSubsidy(
                name=invalid_resident.name,
                id_card_hash=invalid_hash,
                total_amount=777.0,
                status='invalid',
            ),
            SpecialSupport(
                household_name=invalid_resident.name,
                household_id_card_hash=invalid_hash,
                guarantee_amount=666.0,
                status='失效',
            ),
            Dibao(
                resident_id=legacy_resident.id,
                name=legacy_resident.name,
                id_card_hash=legacy_hash,
                dibao_type='农村低保B类',
                household_amount=321.0,
                status='',
            ),
            ElderSubsidy(
                name=legacy_resident.name,
                id_card_hash=legacy_hash,
                total_amount=55.0,
                status='',
            ),
        ])
        db.session.commit()
        invalid_id, legacy_id = invalid_resident.id, legacy_resident.id

    _login(client, admin)
    invalid_resp = client.get(f'/resident/api/profile-360/{invalid_id}')
    assert invalid_resp.status_code == 200
    invalid_data = invalid_resp.get_json()['data']
    assert invalid_data['dibao']['active'] is False
    assert invalid_data['subsidies']['total_amount'] == 0
    assert '999' not in invalid_resp.get_data(as_text=True)
    assert '888' not in invalid_resp.get_data(as_text=True)
    assert '777' not in invalid_resp.get_data(as_text=True)
    assert '666' not in invalid_resp.get_data(as_text=True)

    legacy_data = client.get(
        f'/resident/api/profile-360/{legacy_id}'
    ).get_json()['data']
    assert legacy_data['dibao']['active'] is True
    assert legacy_data['dibao']['monthly_amount'] == 321.0
    assert legacy_data['subsidies']['total_amount'] == pytest.approx(376.0)


def test_base_template_and_css_token_contracts_for_global_search_360():
    base_html = (ROOT / 'templates/base.html').read_text(encoding='utf-8')
    assert 'css/components/global_search_360.css' in base_html
    assert 'js/components/global_search_360.js' in base_html
    assert 'components/_partials/resident_360_modal.html' in base_html

    css_text = (ROOT / 'static/css/components/global_search_360.css').read_text(encoding='utf-8')
    # ADR-022 门禁：组件样式不得硬编码裸十六进制色值
    assert re.search(r'#[0-9a-fA-F]{3,6}\b', css_text) is None
    assert '.sc-p360-backdrop' in css_text
    assert 'align-items: center' in css_text and 'justify-content: center' in css_text
    assert 'z-index: 1080' in css_text

    component_js = (ROOT / 'static/js/components/global_search_360.js').read_text(encoding='utf-8')
    spa_js = (ROOT / 'static/js/spa.js').read_text(encoding='utf-8')
    shell_js = (ROOT / 'static/js/shell.js').read_text(encoding='utf-8')
    standalone_html = (ROOT / 'templates/resident/profile_360.html').read_text(encoding='utf-8')

    # Ctrl+K 继续由 shell.js 单点负责；组件不得再绑一套全局快捷键。
    assert 'function initHotkey()' in shell_js
    assert "e.key !== 'k'" in shell_js
    assert 'ctrlKey' not in component_js
    # 独立页不能依赖 extra_js 内联脚本先于全局组件执行，SPA 完成后由组件幂等接管。
    assert 'window.ScResident360' not in standalone_html
    assert 'sc:spa-content-loaded' in component_js
    assert 'sc:spa-content-loaded' in spa_js
    assert 'function initStandalone()' in component_js
    # 敏感字段只在用户点击“明文”后发起第二次显式请求，默认响应不缓存。
    assert "if (revealSensitive) url += '?reveal=1'" in component_js
    assert 'window.history.pushState' in component_js
    assert 'locked_modules' not in component_js
    assert 'modalSeq' in component_js and 'standaloneSeq' in component_js
    assert 'modal.contains(document.activeElement)' in component_js
    # Enter 必须显式打开当前候选；焦点先落在弹窗容器，关闭后回到全局搜索框，
    # 防止表单隐式提交失效、同键误触关闭按钮或焦点落到已被移除的候选项。
    assert "input.addEventListener('keydown'" in component_js
    assert "e.key === 'Enter'" in component_js
    assert 'openModal(picked.id);' in component_js
    assert 'queryQuickSearch(form, input.value.trim(), true);' in component_js
    assert "modal.querySelector('.sc-p360-modal') || modal" in component_js
    assert "var fromSearchDropdown = !!(dropdownEl && dropdownEl.classList.contains('is-open'))" in component_js
    assert "active.closest('#scGlobalSearchDropdown, .sc-topbar__search')" in component_js
    assert 'active = searchInput;' in component_js


def test_dashboard_dynamic_distribution_handles_blank_unregistered_collisions_and_order(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        Resident.query.delete()
        prop_cat = DictCategory.query.filter_by(name='户属性').first()
        type_cat = DictCategory.query.filter_by(name='户口类型').first()
        assert prop_cat is not None and type_cat is not None
        next_prop_sort = db.session.query(db.func.max(DictItem.sort_order)).filter_by(
            category_id=prop_cat.id
        ).scalar() or 0
        next_type_sort = db.session.query(db.func.max(DictItem.sort_order)).filter_by(
            category_id=type_cat.id
        ).scalar() or 0
        db.session.add_all([
            DictItem(category_id=prop_cat.id, label='同标签属性', value='真实属性甲', sort_order=next_prop_sort + 10),
            DictItem(category_id=prop_cat.id, label='同标签属性', value='真实属性乙', sort_order=next_prop_sort + 20),
            DictItem(category_id=type_cat.id, label='同标签类型', value='真实户籍甲', sort_order=next_type_sort + 10),
            DictItem(category_id=type_cat.id, label='同标签类型', value='真实户籍乙', sort_order=next_type_sort + 20),
        ])
        db.session.add_all([
            Resident(
                name='甲一', household_code='H201', household_type='真实户籍甲',
                household_property='真实属性甲', status='normal',
            ),
            Resident(
                name='甲二', household_code='H201', household_type='真实户籍甲',
                household_property='真实属性甲', status='normal',
            ),
            Resident(
                name='乙一', household_code='H202', household_type='真实户籍乙',
                household_property='真实属性乙', status='normal',
            ),
            Resident(
                name='丙一', household_code='H203', household_type='完全未知类型',
                household_property='未登记', status='normal',
            ),
            Resident(
                name='丁一', household_code='H204', household_type='   ',
                household_property='', status='normal',
            ),
        ])
        db.session.commit()

        from routes.dashboard import _stats_payload
        payload = _stats_payload()
        type_stats = payload['household_type_stats']
        prop_stats = payload['household_prop_stats']

        # 两个真实原值共享同一字典标签时不得互相覆盖；未登记和空值绝不生成柱子。
        assert set(type_stats) == {
            '同标签类型（真实户籍甲）',
            '同标签类型（真实户籍乙）',
            '完全未知类型',
        }
        assert type_stats['同标签类型（真实户籍甲）']['people_count'] == 2
        assert type_stats['同标签类型（真实户籍甲）']['count'] == 1
        assert type_stats['同标签类型（真实户籍乙）']['people_count'] == 1
        assert '未登记' not in type_stats and '' not in type_stats

        assert set(prop_stats) == {
            '同标签属性（真实属性甲）',
            '同标签属性（真实属性乙）',
        }
        assert prop_stats['同标签属性（真实属性甲）']['people_count'] == 2
        assert prop_stats['同标签属性（真实属性甲）']['count'] == 1
        assert prop_stats['同标签属性（真实属性乙）']['people_count'] == 1
        assert '未登记' not in prop_stats

        # 家庭户属性主排序为户数、人数；同标签冲突通过追加原值保证确定性。
        assert list(prop_stats)[0] == '同标签属性（真实属性甲）'
        assert list(type_stats)[0] == '同标签类型（真实户籍甲）'
