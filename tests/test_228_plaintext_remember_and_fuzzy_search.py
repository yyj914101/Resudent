# -*- coding: utf-8 -*-
"""Patch 228 综合回归测试：
1. 明文展示与角色开关重构：
   - 角色管理 UI 具备 special.view_sensitive 开关，全选/岗位预设联动；
   - 设置中心仅超管可配置「界面明文展示模式（plain_display_mode）」；
   - 开启后：拥有 view_sensitive 的授权账号在居民列表、关爱对象、民生诉求、360° 全景卡默认直出明文，
     无 view_sensitive 的受限账号仍强制脱敏，且 ?reveal=0 支持临时隐藏防窥；
   - 数据库 R12 落盘密文与大屏脱敏边界不受影响。
2. 两端记住登录状态路由修复：
   - 勾选记住登录后，重新访问 `/`（服务端入口）与 `/auth/login?device_token=...`（客户端/备机入口）
     均自动 302 跳转 `/dashboard/`，且 `device_token` Cookie 正常落盘；
   - 退出登录（`/auth/logout`）后正常回落登录页；强制改密账号仍被拦截到改密页。
3. Ctrl+K 身份证模糊搜索升级：
   - 支持 18 位完整身份证、后 12 位（如 198702138656）、8 位出生日期、后 4 位尾号与手机号片段检索；
   - 严格遵守未成年人行级隔离（can_see_children）。
"""
import json
from datetime import date
from pathlib import Path

from models import db
from models.care_target import CareTarget
from models.demand import Demand
from models.log import OperationLog
from models.organization import OrganizationMember
from models.resident import Resident
from models.resident_search_index import (
    ResidentSearchIndexState,
    ResidentSearchToken,
)
from models.user import Role, User
from utils.crypto import generate_salt, key_holder, sha256_hash, sha256_prefix_hash
from utils.masking import is_plain_display_mode_enabled
from utils.resident_search_index import (
    rebuild_resident_search_index,
    resident_search_index_status,
)

ROOT = Path(__file__).resolve().parent.parent


def _make_user(app, role_name, perm_keys, username, view_sensitive=False, must_change=False):
    payload = {
        '__schema_version__': 3,
        'special': {
            'view_sensitive': bool(view_sensitive),
            'death_confirm': False,
            'import_batch': False,
            'backup_restore': False,
            'mask_config': False,
        },
    }
    for k in perm_keys:
        payload[k] = True
    with app.app_context():
        role = Role(name=role_name, description='patch228', permissions=json.dumps(payload))
        db.session.add(role)
        db.session.flush()
        user = User(
            username=username,
            real_name=username,
            role_id=role.id,
            is_active=True,
            must_change_password=must_change,
        )
        user.set_password('Test@123456')
        db.session.add(user)
        db.session.commit()
        return user.id, role.id


def _login_session(client, user_id, username):
    with client.session_transaction() as sess:
        sess['user_id'] = user_id
        sess['username'] = username


def test_patch228_role_ui_and_settings_display_policy_templates():
    role_html = (ROOT / 'templates' / 'role_mgmt' / 'list.html').read_text(encoding='utf-8')
    role_js = (ROOT / 'static' / 'js' / 'pages' / 'role_mgmt_list.js').read_text(encoding='utf-8')
    brand_html = (ROOT / 'templates' / 'settings' / 'branding.html').read_text(encoding='utf-8')
    brand_js = (ROOT / 'static' / 'js' / 'pages' / 'settings_branding.js').read_text(encoding='utf-8')
    base_html = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')

    assert 'id="chkSpecialViewSensitive"' in role_html
    assert 'handleSpecialSensitiveToggle' in role_js
    assert 'currentSpecial.view_sensitive = true' in role_js
    assert "currentSpecial.view_sensitive = (preset === 'cadre' || preset === 'livelihood')" in role_js
    assert 'currentSpecial.view_sensitive = false' in role_js
    assert 'id="plainDisplayMode"' in brand_html
    assert 'plain_display_mode' in brand_js
    assert 'data-plain-display=' in base_html
    assert '后12位' in base_html
    search_js = (ROOT / 'static' / 'js' / 'components' / 'global_search_360.js').read_text(encoding='utf-8')
    assert 'index_status' in search_js
    assert '片段索引尚未就绪' in search_js


def test_patch228_plain_display_mode_rbac_and_hardcoded_list_unification(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
        'SHUCUN_DEVICE_ADMISSION': '0',
    })
    id_card = '511324198702138656'
    phone = '13988776655'

    with app.app_context():
        key_holder.initialize('patch228-test-key', salt=generate_salt(), iterations=1000)
        res = Resident(
            name='李明文',
            id_card=None,
            id_card_enc=key_holder.encrypt(id_card),
            id_card_hash=sha256_hash(id_card),
            id_card_prefix_hash=sha256_prefix_hash(id_card, 6),
            phone=None,
            phone_enc=key_holder.encrypt(phone),
            phone_hash=sha256_hash(phone),
            birth_date=date(1987, 2, 13),
            gender='男',
            village_group='一组',
            household_code='H228',
            relationship='户主',
            status='normal',
        )
        db.session.add(res)
        db.session.flush()
        rid = res.id

        care = CareTarget(
            resident_id=rid,
            name='李明文',
            id_card_enc=key_holder.encrypt(id_card),
            id_card_hash=sha256_hash(id_card),
            guardian_phone=None,
            guardian_phone_enc=key_holder.encrypt(phone),
            target_type='老人',
            elder_type='独居老人',
        )
        demand = Demand(
            petitioner_name='李明文',
            contact=None,
            contact_enc=key_holder.encrypt(phone),
            contact_hash=sha256_hash(phone),
            id_card=None,
            id_card_enc=key_holder.encrypt(id_card),
            id_card_hash=sha256_hash(id_card),
            address='四川省南充市蓬安县石垭社区一组88号',
            category='民生服务',
            source='现场来访',
            summary='测试诉求明文展示',
            accept_date=date(2026, 12, 22),
            status='待处理',
        )
        org_member = OrganizationMember(
            org_type='社区党委',
            name='组织明文样本',
            id_card_enc=key_holder.encrypt(id_card),
            phone_enc=key_holder.encrypt(phone),
            is_current=True,
        )
        militia_member = OrganizationMember(
            org_type='普通民兵',
            name='民兵明文样本',
            id_card_enc=key_holder.encrypt(id_card),
            phone_enc=key_holder.encrypt(phone),
            is_current=True,
        )
        db.session.add_all([care, demand, org_member, militia_member])
        db.session.commit()

    perms = [
        'resident.view',
        'care.view',
        'demand.view',
        'organization.view',
        'branding.view',
    ]
    auth_uid, _ = _make_user(app, '全权业务员', perms, 'staff_plain', view_sensitive=True)
    limited_uid, _ = _make_user(app, '受限只读员', perms, 'staff_masked', view_sensitive=False)

    # 1. 非超管不能修改 display-policy
    c_staff = app.test_client()
    _login_session(c_staff, auth_uid, 'staff_plain')
    assert c_staff.post('/settings/api/display-policy', json={'plain_display_mode': True}).status_code == 403
    assert 'plain_display_mode' not in c_staff.get('/settings/api/branding/data').get_json()['data']

    # 2. 默认关闭 plain_display_mode 时，360° 与列表保持原脱敏行为
    r_360_off = c_staff.get(f'/resident/api/profile-360/{rid}').get_json()
    assert r_360_off['success'] is True
    assert r_360_off['data']['basic']['can_view_sensitive'] is True
    assert r_360_off['data']['basic']['default_reveal_sensitive'] is False
    assert 'id_card_full' not in r_360_off['data']['basic']

    # 3. 超管开启「界面明文展示模式」
    c_admin = app.test_client()
    _login_session(c_admin, 1, 'admin')
    resp_on = c_admin.post('/settings/api/display-policy', json={'plain_display_mode': True}).get_json()
    assert resp_on['success'] is True and resp_on['data']['plain_display_mode'] is True
    with app.app_context():
        assert is_plain_display_mode_enabled() is True
        # 数据库 R12 落盘仍保持密文态（明文列为 NULL）
        db_res = db.session.get(Resident, rid)
        assert db_res.id_card is None and db_res.id_card_enc is not None
        assert db_res.phone is None and db_res.phone_enc is not None

    # 4. 开启后：有 view_sensitive 的客户端业务员在 360°、关爱列表、诉求列表均默认直出明文
    r_360_on = c_staff.get(f'/resident/api/profile-360/{rid}').get_json()
    assert r_360_on['data']['basic']['default_reveal_sensitive'] is True
    assert r_360_on['data']['basic']['id_card_full'] == id_card
    assert r_360_on['data']['basic']['phone_full'] == phone

    # 4b. ?reveal=0 仍可一键临时隐藏防窥
    r_360_hide = c_staff.get(f'/resident/api/profile-360/{rid}?reveal=0').get_json()
    assert 'id_card_full' not in r_360_hide['data']['basic']
    assert 'phone_full' not in r_360_hide['data']['basic']

    # 4c. 关爱对象与民生诉求列表均直出明文（不再硬编码打码）
    r_care = c_staff.get('/care/api/target/list').get_json()
    assert r_care['success'] is True
    care_data = r_care.get('data')
    care_rows = (care_data.get('data') or care_data.get('items') or []) if isinstance(care_data, dict) else (care_data or [])
    assert any(row.get('phone') == phone and row.get('id_card') == id_card for row in care_rows)

    r_demand = c_staff.get('/demand/api/list').get_json()
    assert r_demand['success'] is True
    demand_items = (r_demand.get('data') or {}).get('items') or []
    assert any(row.get('contact') == phone for row in demand_items)

    r_org = c_staff.get('/organization/api/list?scope=org').get_json()
    assert any(row.get('id_card') == id_card and row.get('phone') == phone for row in r_org['data'])
    r_militia = c_staff.get('/organization/api/list?scope=militia').get_json()
    assert any(row.get('id_card') == id_card and row.get('phone') == phone for row in r_militia['data'])

    # 5. 无 view_sensitive 权限的受限角色，即使开启了界面明文模式也依然强制脱敏
    c_lim = app.test_client()
    _login_session(c_lim, limited_uid, 'staff_masked')
    r_lim_360 = c_lim.get(f'/resident/api/profile-360/{rid}').get_json()
    assert r_lim_360['data']['basic']['can_view_sensitive'] is False
    assert 'id_card_full' not in r_lim_360['data']['basic']
    assert 'phone_full' not in r_lim_360['data']['basic']

    r_lim_demand = c_lim.get('/demand/api/list').get_json()
    lim_items = (r_lim_demand.get('data') or {}).get('items') or []
    assert all(row.get('contact') != phone and '*' in (row.get('contact') or '') for row in lim_items)
    r_lim_org = c_lim.get('/organization/api/list?scope=org').get_json()
    assert all(row.get('id_card') != id_card and row.get('phone') != phone for row in r_lim_org['data'])
    r_lim_militia = c_lim.get('/organization/api/list?scope=militia').get_json()
    assert all(row.get('phone') != phone for row in r_lim_militia['data'])

    r_360_explicit = c_staff.get(f'/resident/api/profile-360/{rid}?reveal=1')
    assert r_360_explicit.status_code == 200
    with app.app_context():
        logs = OperationLog.query.filter_by(action='view_sensitive').all()
        details = [row.detail or '' for row in logs]
        assert any('模式:默认明文模式' in detail for detail in details)
        assert any('模式:显式请求' in detail for detail in details)
        assert any(row.module == 'care' for row in logs)
        assert any(row.module == 'demand' for row in logs)
        assert any(row.module == 'organization' for row in logs)
        assert any(row.module == 'militia' for row in logs)
        assert all(id_card not in (row.summary or '') + (row.detail or '') for row in logs)
        assert all(phone not in (row.summary or '') + (row.detail or '') for row in logs)


def test_patch228_remember_login_redirects_on_root_and_login_with_device_token(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
        'SHUCUN_DEVICE_ADMISSION': '1',
    })
    with app.app_context():
        adm = User.query.filter_by(username='admin').first()
        adm.must_change_password = False
        db.session.commit()
    c = app.test_client()

    # 未登录时 / -> /auth/login，/auth/login -> 200 登录页
    r_root_anon = c.get('/')
    assert r_root_anon.status_code == 302 and '/auth/login' in r_root_anon.headers['Location']
    r_login_anon = c.get('/auth/login')
    assert r_login_anon.status_code == 200 and '登录系统' in r_login_anon.get_data(as_text=True)

    # 勾选记住登录状态
    r_post = c.post('/auth/login', data={
        'username': 'admin', 'password': 'admin123', 'remember_me': '1'
    })
    assert r_post.status_code == 302 and '/dashboard/' in r_post.headers['Location']

    # 模拟服务端桌面壳重启后打开 `/` -> 直接 302 到 `/dashboard/`
    r_root_authed = c.get('/')
    assert r_root_authed.status_code == 302 and '/dashboard/' in r_root_authed.headers['Location']

    # 模拟客户端/备机重启后打开 `/auth/login?device_token=...` -> 写回 Cookie 并直接 302 到 `/dashboard/`
    from utils import device_auth
    device_auth.reset_cache()
    device_token = device_auth.issue_session('PATCH228-CLIENT')
    r_client_reopen = c.get(
        f'/auth/login?device_token={device_token}',
        environ_base={'REMOTE_ADDR': '192.168.1.88'},
    )
    assert r_client_reopen.status_code == 302 and '/dashboard/' in r_client_reopen.headers['Location']
    assert f'device_token={device_token}' in (r_client_reopen.headers.get('Set-Cookie') or '')

    # 主动退出登录后恢复展示登录页
    r_out = c.get('/auth/logout')
    assert r_out.status_code == 302 and '/auth/login' in r_out.headers['Location']
    assert c.get('/auth/login').status_code == 200

    inactive_uid, _ = _make_user(
        app,
        '停用会话角色',
        ['resident.view'],
        'inactive_session_user',
    )
    with app.app_context():
        inactive_user = db.session.get(User, inactive_uid)
        inactive_user.is_active = False
        db.session.commit()
    _login_session(c, inactive_uid, 'inactive_session_user')
    r_inactive = c.get('/auth/login')
    assert r_inactive.status_code == 200
    with c.session_transaction() as sess:
        assert 'user_id' not in sess


def test_patch228_remember_login_still_enforces_must_change_password(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '0',
        'SHUCUN_DEVICE_ADMISSION': '0',
    })
    uid, _ = _make_user(app, '需改密角色', ['resident.view'], 'must_chg_user', must_change=True)
    c = app.test_client()
    _login_session(c, uid, 'must_chg_user')

    r1 = c.get('/')
    assert r1.status_code == 302 and '/auth/change-password' in r1.headers['Location']
    r2 = c.get('/auth/login')
    assert r2.status_code == 302 and '/auth/change-password' in r2.headers['Location']


def test_patch228_ctrl_k_fuzzy_id_card_suffix12_birth8_tail4_and_phone(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
        'SHUCUN_DEVICE_ADMISSION': '0',
    })
    id_target = '511324198702138656'
    phone_target = '13890127788'
    id_minor = '511324201605061234'

    with app.app_context():
        key_holder.initialize('patch228-search-key', salt=generate_salt(), iterations=1000)
        r_adult = Resident(
            name='王志强',
            id_card=None,
            id_card_enc=key_holder.encrypt(id_target),
            id_card_hash=sha256_hash(id_target),
            id_card_prefix_hash=sha256_prefix_hash(id_target, 6),
            phone=None,
            phone_enc=key_holder.encrypt(phone_target),
            phone_hash=sha256_hash(phone_target),
            birth_date=date(1987, 2, 13),
            gender='男',
            village_group='三组',
            household_code='H301',
            relationship='户主',
            status='normal',
        )
        # 历史缺失 birth_date 的记录（走兜底后缀扫描通道）
        id_nobd = '51132419900815991X'
        r_nobd = Resident(
            name='赵无生日',
            id_card=None,
            id_card_enc=key_holder.encrypt(id_nobd),
            id_card_hash=sha256_hash(id_nobd),
            id_card_prefix_hash=sha256_prefix_hash(id_nobd, 6),
            birth_date=None,
            gender='女',
            village_group='三组',
            household_code='H302',
            relationship='户主',
            status='normal',
        )
        # 未成年人（受行级保护）
        r_child = Resident(
            name='王小明',
            id_card=None,
            id_card_enc=key_holder.encrypt(id_minor),
            id_card_hash=sha256_hash(id_minor),
            birth_date=date(2016, 5, 6),
            gender='男',
            village_group='三组',
            household_code='H301',
            relationship='子',
            status='normal',
        )
        db.session.add_all([r_adult, r_nobd, r_child])
        db.session.commit()

    c = app.test_client()
    _login_session(c, 1, 'admin')

    # 1. 核心用户痛点：不带前6位，直接输入后12位 `198702138656`
    res12 = c.get('/resident/api/quick-search?q=198702138656').get_json()
    assert res12['success'] is True
    assert any(x['name'] == '王志强' for x in res12['data'])

    # 2. 完整 18 位精准搜索仍生效
    res18 = c.get(f'/resident/api/quick-search?q={id_target}').get_json()
    assert any(x['name'] == '王志强' for x in res18['data'])

    # 3. 8 位出生日期模糊搜索
    res8 = c.get('/resident/api/quick-search?q=19870213').get_json()
    assert any(x['name'] == '王志强' for x in res8['data'])

    # 4. 后 4 位尾号搜索（含 X 大小写不敏感）
    res4 = c.get('/resident/api/quick-search?q=8656').get_json()
    assert any(x['name'] == '王志强' for x in res4['data'])
    res_nobd = c.get('/resident/api/quick-search?q=19900815991x').get_json()
    assert any(x['name'] == '赵无生日' for x in res_nobd['data'])

    # 5. 手机号尾号搜索
    res_ph = c.get('/resident/api/quick-search?q=7788').get_json()
    assert any(x['name'] == '王志强' for x in res_ph['data'])

    # 6. 非管理员无儿童查看权时，搜未成年人后 12 位不可越权泄露
    no_child_uid, _ = _make_user(app, '普通居民查', ['resident.view'], 'no_child_u', view_sensitive=False)
    c_nc = app.test_client()
    _login_session(c_nc, no_child_uid, 'no_child_u')
    res_minor = c_nc.get('/resident/api/quick-search?q=201605061234').get_json()
    assert all(x['name'] != '王小明' for x in res_minor['data'])


def test_patch228_fragment_index_tracks_updates_rebuilds_and_avoids_full_scan(
    isolated_app_factory,
    monkeypatch,
):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
        'SHUCUN_DEVICE_ADMISSION': '0',
    })
    first_id = '511324198702138656'
    second_id = '51132419910815991X'

    with app.app_context():
        key_holder.initialize('patch228-index-key', salt=generate_salt(), iterations=1000)
        resident = Resident(
            name='索引更新居民',
            id_card=None,
            id_card_enc=key_holder.encrypt(first_id),
            id_card_hash=sha256_hash(first_id),
            id_card_prefix_hash=sha256_prefix_hash(first_id, 6),
            phone=None,
            phone_enc=key_holder.encrypt('13890127788'),
            phone_hash=sha256_hash('13890127788'),
            birth_date=date(1987, 2, 13),
            status='normal',
        )
        db.session.add(resident)
        db.session.commit()
        resident_id = resident.id
        assert ResidentSearchToken.query.filter_by(resident_id=resident_id).count() > 0

    client = app.test_client()
    _login_session(client, 1, 'admin')
    first = client.get('/resident/api/quick-search?q=198702138656').get_json()
    assert first['index_status']['ready'] is True
    assert any(item['name'] == '索引更新居民' for item in first['data'])

    with app.app_context():
        resident = db.session.get(Resident, resident_id)
        resident.id_card_enc = key_holder.encrypt(second_id)
        resident.id_card_hash = sha256_hash(second_id)
        resident.id_card_prefix_hash = sha256_prefix_hash(second_id, 6)
        db.session.commit()

    old_result = client.get('/resident/api/quick-search?q=198702138656').get_json()
    new_result = client.get('/resident/api/quick-search?q=19910815991x').get_json()
    assert all(item['name'] != '索引更新居民' for item in old_result['data'])
    assert any(item['name'] == '索引更新居民' for item in new_result['data'])

    original_decrypt = key_holder.decrypt
    decrypt_calls = []
    monkeypatch.setattr(
        key_holder,
        'decrypt',
        lambda ciphertext: decrypt_calls.append(ciphertext) or original_decrypt(ciphertext),
    )
    for suffix in [f'7{index:03d}' for index in range(30)]:
        no_match = client.get(f'/resident/api/quick-search?q={suffix}').get_json()
        assert no_match['index_status']['ready'] is True
        assert no_match['data'] == []
    assert decrypt_calls == []

    # 外部误删索引行时，即使状态标记仍为 complete，也必须主动判定不完整并可重建。
    with app.app_context():
        db.session.query(ResidentSearchToken).delete(synchronize_session=False)
        db.session.commit()

    lost_tokens = client.get('/resident/api/quick-search?q=19910815991x').get_json()
    assert lost_tokens['index_status']['ready'] is False
    assert lost_tokens['index_status']['reason'] == 'incomplete'
    assert '尚未就绪' in lost_tokens['index_status']['message']

    exact_while_incomplete = client.get(f'/resident/api/quick-search?q={second_id}').get_json()
    assert any(item['name'] == '索引更新居民' for item in exact_while_incomplete['data'])

    with app.app_context():
        rebuilt_after_loss = rebuild_resident_search_index()
        assert rebuilt_after_loss['ready'] is True

    with app.app_context():
        db.session.query(ResidentSearchToken).delete(synchronize_session=False)
        state = db.session.get(ResidentSearchIndexState, 1)
        if state is not None:
            state.complete = False
            db.session.commit()
        else:
            db.session.add(ResidentSearchIndexState(
                id=1,
                key_fingerprint='stale',
                complete=False,
                indexed_count=0,
            ))
            db.session.commit()

    incomplete = client.get('/resident/api/quick-search?q=19910815991x').get_json()
    assert incomplete['index_status']['ready'] is False
    assert '尚未就绪' in incomplete['index_status']['message']

    exact = client.get(f'/resident/api/quick-search?q={second_id}').get_json()
    assert any(item['name'] == '索引更新居民' for item in exact['data'])

    with app.app_context():
        rebuilt = rebuild_resident_search_index()
        assert rebuilt['ready'] is True
        assert rebuilt['indexed'] == 1

    restored = client.get('/resident/api/quick-search?q=19910815991x').get_json()
    assert restored['index_status']['ready'] is True
    assert any(item['name'] == '索引更新居民' for item in restored['data'])

    with app.app_context():
        key_holder.lock()
    locked = client.get('/resident/api/quick-search?q=19910815991x').get_json()
    assert locked['index_status']['ready'] is False
    assert locked['index_status']['reason'] == 'locked'
    assert '片段索引尚未就绪' in locked['index_status']['message']
    locked_exact = client.get(f'/resident/api/quick-search?q={second_id}').get_json()
    assert any(item['name'] == '索引更新居民' for item in locked_exact['data'])
    locked_name = client.get('/resident/api/quick-search?q=索引更新居民').get_json()
    assert any(item['id'] == resident_id for item in locked_name['data'])

    with app.app_context():
        key_holder.initialize('patch228-index-key', salt=generate_salt(), iterations=1000)
        resident = db.session.get(Resident, resident_id)
        db.session.delete(resident)
        db.session.commit()
        assert ResidentSearchToken.query.filter_by(resident_id=resident_id).count() == 0


def test_patch228_search_index_marker_keeps_status_ready_for_short_pii(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
        'SHUCUN_DEVICE_ADMISSION': '0',
    })
    with app.app_context():
        key_holder.initialize('patch228-marker-key', salt=generate_salt(), iterations=1000)
        resident = Resident(
            name='短号居民',
            id_card=None,
            id_card_enc=key_holder.encrypt('123'),
            id_card_hash=sha256_hash('123'),
            birth_date=date(1990, 1, 1),
            status='normal',
        )
        db.session.add(resident)
        db.session.commit()
        assert ResidentSearchToken.query.filter_by(
            resident_id=resident.id,
            field='marker',
        ).count() == 1
        assert resident_search_index_status()['ready'] is True


def test_patch228_quick_search_orders_deceased_last(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
        'SHUCUN_DEVICE_ADMISSION': '0',
    })
    with app.app_context():
        key_holder.initialize('patch228-order-key', salt=generate_salt(), iterations=1000)
        samples = [
            ('死亡排序样本', '511324198001018888', 'normal'),
            ('死亡排序样本', '511324198101018888', 'deceased'),
            ('死亡排序样本', '511324198201018888', '死亡'),
        ]
        for name, id_card, status in samples:
            db.session.add(Resident(
                name=name,
                id_card=None,
                id_card_enc=key_holder.encrypt(id_card),
                id_card_hash=sha256_hash(id_card),
                birth_date=date(1980, 1, 1),
                status=status,
            ))
        db.session.commit()

    client = app.test_client()
    _login_session(client, 1, 'admin')

    by_name = client.get('/resident/api/quick-search?q=死亡排序样本').get_json()['data']
    assert [item['status'] for item in by_name[:3]] == ['normal', 'deceased', '死亡']
    by_fragment = client.get('/resident/api/quick-search?q=8888').get_json()['data']
    assert [item['status'] for item in by_fragment[:3]] == ['normal', 'deceased', '死亡']


def test_patch228_search_index_migration_and_rekey_invalidation(tmp_path):
    import importlib.util
    import sqlite3

    def _load(name, relative_path):
        spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    db_path = tmp_path / 'search-index-migration.db'
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript("""
            CREATE TABLE residents (id INTEGER PRIMARY KEY);
            CREATE TABLE resident_search_tokens (
                id INTEGER PRIMARY KEY,
                resident_id INTEGER NOT NULL,
                field TEXT NOT NULL,
                token_hash TEXT NOT NULL
            );
            CREATE TABLE resident_search_index_state (
                id INTEGER PRIMARY KEY,
                key_fingerprint TEXT NOT NULL,
                complete INTEGER NOT NULL,
                indexed_count INTEGER NOT NULL,
                updated_at DATETIME NOT NULL
            );
            INSERT INTO resident_search_tokens
                (resident_id, field, token_hash) VALUES (1, 'id_card', 'old');
            INSERT INTO resident_search_index_state
                (id, key_fingerprint, complete, indexed_count, updated_at)
                VALUES (1, 'old-key', 1, 1, CURRENT_TIMESTAMP);
        """)
        connection.commit()
    finally:
        connection.close()

    m054 = _load('m054_for_patch228', 'scripts/migrations/m054_resident_search_index.py')
    m054.migrate(str(db_path))
    m054.migrate(str(db_path))

    rekey = _load('rekey_for_patch228', 'scripts/migrations/rekey.py')
    connection = sqlite3.connect(db_path)
    try:
        rekey.invalidate_resident_search_index(connection)
        token_count = connection.execute(
            'SELECT COUNT(*) FROM resident_search_tokens'
        ).fetchone()[0]
        state = connection.execute(
            'SELECT complete, key_fingerprint FROM resident_search_index_state WHERE id = 1'
        ).fetchone()
    finally:
        connection.close()

    assert token_count == 0
    assert state == (0, '')
