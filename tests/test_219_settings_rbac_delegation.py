"""Patch 219 专项：设置权限下放、逐动作鉴权与管理员红线。"""
import json
import re
from unittest import mock

import pytest

from models import (
    db,
    DictCategory,
    DictItem,
    DeviceRegistry,
    ImportFieldRegistry,
    Role,
    User,
)
from utils.permissions import (
    DB_ADMIN_ADD_ACTIONS,
    DB_ADMIN_EDIT_ACTIONS,
    SETTINGS_DELEGATABLE_PERMISSIONS,
    normalize_role_permissions,
)


SETTINGS_ENDPOINTS = (
    "dict_mgmt.list",
    "resident_enhance.import_registry",
    "settings.linkage_config",
    "settings.branding",
    "settings.notification",
    "screen_admin.manage",
    "db_admin.index",
)


def _perms(*keys):
    payload = {
        "__schema_version__": 3,
        "special": {
            "view_sensitive": False,
            "death_confirm": False,
            "import_batch": False,
            "backup_restore": False,
            "mask_config": False,
        },
    }
    for key in keys:
        payload[key] = True
    return payload


def _mk_user(app, username, perms):
    with app.app_context():
        role = Role(
            name=f"role_{username}",
            description="",
            permissions=json.dumps(perms, ensure_ascii=False),
            is_system=False,
        )
        db.session.add(role)
        db.session.flush()
        user = User(
            username=username,
            role_id=role.id,
            is_active=True,
            must_change_password=False,
        )
        user.set_password("{{SECRET_2s6mwg1h}}")
        db.session.add(user)
        db.session.commit()
        return user.id


def _client_for(app, user_id, username="clerk219"):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = username
    return client


def _admin_client(app):
    with app.app_context():
        admin = User.query.filter_by(username="admin").first()
        assert admin is not None
        admin_id = admin.id
    return _client_for(app, admin_id, "admin")


def _url(app, endpoint):
    with app.test_request_context("/"):
        from flask import url_for
        return url_for(endpoint)


def _mkdir_internal_dict(app):
    result = {}
    with app.app_context():
        for name in ("系统设置", "用户界面偏好"):
            cat = DictCategory.query.filter_by(name=name).first()
            if cat is None:
                cat = DictCategory(name=name, description=name, sort_order=990)
                db.session.add(cat)
                db.session.flush()
            item = DictItem.query.filter_by(category_id=cat.id, label="219内部项").first()
            if item is None:
                item = DictItem(
                    category_id=cat.id,
                    label="219内部项",
                    value="internal-secret-219",
                    sort_order=0,
                )
                db.session.add(item)
                db.session.flush()
            result[name] = (cat.id, item.id)
        db.session.commit()
    return result


def _ext_dict(app, name):
    with app.app_context():
        cat = DictCategory(name=name, description=name, sort_order=900)
        db.session.add(cat)
        db.session.flush()
        item = DictItem(
            category_id=cat.id,
            label=f"{name}旧值",
            value=f"{name}-old",
            sort_order=0,
        )
        db.session.add(item)
        db.session.commit()
        return cat.id, item.id


def _hub_titles(html):
    return re.findall(r'class="sc-set-card__title">([^<]+)</span>', html)


def test_anonymous_and_unprivileged_settings_are_denied(isolated_app_factory):
    app = isolated_app_factory()
    anon = app.test_client()
    assert anon.get(_url(app, "settings.api_branding_data")).status_code == 401
    login_redirect = anon.get(_url(app, "settings.branding"))
    assert login_redirect.status_code == 302
    assert "/auth/login" in login_redirect.headers["Location"]

    uid = _mk_user(app, "settings_none", _perms())
    client = _client_for(app, uid, "settings_none")
    for endpoint in SETTINGS_ENDPOINTS:
        assert client.get(_url(app, endpoint)).status_code == 403, endpoint

    center = client.get(_url(app, "settings.center"))
    assert center.status_code == 200
    assert _hub_titles(center.get_data(as_text=True)) == []


def test_legacy_wildcard_and_resident_role_do_not_inherit_settings(isolated_app_factory):
    app = isolated_app_factory()
    wildcard = _perms()
    wildcard["*"] = True
    uid = _mk_user(app, "legacy_wildcard", wildcard)
    client = _client_for(app, uid, "legacy_wildcard")

    for endpoint in SETTINGS_ENDPOINTS:
        assert client.get(_url(app, endpoint)).status_code == 403, endpoint
    dashboard = client.get(_url(app, "dashboard.index"))
    assert dashboard.status_code == 200
    settings_url = _url(app, "settings.center")
    assert f'href="{settings_url}"' not in dashboard.get_data(as_text=True)

    resident_uid = _mk_user(app, "legacy_resident", _perms("resident.view"))
    resident_client = _client_for(app, resident_uid, "legacy_resident")
    assert resident_client.get(
        _url(app, "resident_enhance.import_registry")
    ).status_code == 403

    registry_uid = _mk_user(
        app, "registry_viewer", _perms("import_registry.view")
    )
    registry_client = _client_for(app, registry_uid, "registry_viewer")
    center = registry_client.get(settings_url)
    assert center.status_code == 200
    assert _hub_titles(center.get_data(as_text=True)) == ["字段注册审批"]
    dashboard = registry_client.get(_url(app, "dashboard.index"))
    assert f'href="{settings_url}"' in dashboard.get_data(as_text=True)


def test_dict_exact_actions_internal_guard_and_invalid_ids(isolated_app_factory):
    app = isolated_app_factory()
    internal = _mkdir_internal_dict(app)
    ext_cat, ext_item = _ext_dict(app, "219外部字典")

    view_uid = _mk_user(app, "dict_view", _perms("dict.view"))
    view_client = _client_for(app, view_uid, "dict_view")
    categories = view_client.get("/dict/api/categories")
    assert categories.status_code == 200
    names = [row["name"] for row in categories.get_json()["data"]]
    assert "219外部字典" in names
    assert "系统设置" not in names and "用户界面偏好" not in names
    assert view_client.get(f"/dict/api/items/{ext_cat}").status_code == 200
    for path, data in (
        ("/dict/api/category/save", {"name": "无权限分类"}),
        ("/dict/api/item/save", {"category_id": ext_cat, "label": "无权限项"}),
        (f"/dict/api/item/toggle/{ext_item}", {}),
        (f"/dict/api/category/delete/{ext_cat}", {}),
        (f"/dict/api/item/delete/{ext_item}", {}),
    ):
        assert view_client.post(path, data=data).status_code == 403, path

    add_uid = _mk_user(app, "dict_add", _perms("dict.add"))
    add_client = _client_for(app, add_uid, "dict_add")
    created = add_client.post("/dict/api/category/save", data={
        "name": "219新增分类", "description": "add",
    })
    assert created.status_code == 200 and created.get_json()["success"] is True
    with app.app_context():
        new_cat = DictCategory.query.filter_by(name="219新增分类").first()
        assert new_cat is not None
        new_cat_id = new_cat.id
    created_item = add_client.post("/dict/api/item/save", data={
        "category_id": new_cat_id, "label": "219新增项", "value": "new-v",
    })
    assert created_item.status_code == 200 and created_item.get_json()["success"] is True
    assert add_client.post("/dict/api/category/save", data={
        "id": ext_cat, "name": "借新增改分类",
    }).status_code == 403
    assert add_client.post("/dict/api/item/save", data={
        "id": ext_item, "category_id": ext_cat, "label": "借新增改项",
    }).status_code == 403
    assert add_client.post(f"/dict/api/item/toggle/{ext_item}").status_code == 403
    assert add_client.post(f"/dict/api/item/delete/{ext_item}").status_code == 403
    assert add_client.post("/dict/api/item/save", data={
        "id": "not-an-int", "category_id": ext_cat, "label": "坏ID",
    }).status_code == 400
    assert add_client.post("/dict/api/category/save", data={
        "id": "0", "name": "坏ID",
    }).status_code == 400

    edit_uid = _mk_user(app, "dict_edit", _perms("dict.edit"))
    edit_client = _client_for(app, edit_uid, "dict_edit")
    assert edit_client.post("/dict/api/category/save", data={
        "id": ext_cat, "name": "219外部字典改",
    }).status_code == 200
    assert edit_client.post("/dict/api/item/save", data={
        "id": ext_item, "category_id": ext_cat,
        "label": "219外部字典新标签", "value": "edited",
    }).status_code == 200
    assert edit_client.post(f"/dict/api/item/toggle/{ext_item}").status_code == 200
    assert edit_client.post("/dict/api/category/save", data={
        "name": "借编辑新增分类",
    }).status_code == 403
    assert edit_client.post("/dict/api/item/save", data={
        "category_id": ext_cat, "label": "借编辑新增项",
    }).status_code == 403
    assert edit_client.post(f"/dict/api/category/delete/{ext_cat}").status_code == 403
    assert edit_client.post(f"/dict/api/item/delete/{ext_item}").status_code == 403
    assert edit_client.post("/dict/api/item/save", data={
        "id": "bad-id", "category_id": ext_cat, "label": "坏ID",
    }).status_code == 400

    delete_uid = _mk_user(app, "dict_delete", _perms("dict.delete"))
    delete_client = _client_for(app, delete_uid, "dict_delete")
    del_cat, _ = _ext_dict(app, "219待删分类")
    del_cat2, del_item2 = _ext_dict(app, "219待删条目")
    assert delete_client.post(f"/dict/api/category/delete/{del_cat}").status_code == 200
    assert delete_client.post(f"/dict/api/item/delete/{del_item2}").status_code == 200
    assert delete_client.post("/dict/api/category/save", data={
        "name": "借删除新增",
    }).status_code == 403
    assert delete_client.post("/dict/api/category/save", data={
        "id": del_cat2, "name": "借删除编辑",
    }).status_code == 403
    assert delete_client.post(f"/dict/api/item/toggle/{del_item2}").status_code == 403

    all_uid = _mk_user(
        app, "dict_all", _perms("dict.view", "dict.add", "dict.edit", "dict.delete")
    )
    all_client = _client_for(app, all_uid, "dict_all")
    internal_cat, internal_item = internal["系统设置"]
    assert all_client.get(f"/dict/api/items/{internal_cat}").status_code == 403
    assert all_client.post("/dict/api/category/save", data={
        "id": internal_cat, "name": "系统设置",
    }).status_code == 403
    assert all_client.post(f"/dict/api/category/delete/{internal_cat}").status_code == 403
    assert all_client.post("/dict/api/item/save", data={
        "category_id": internal_cat, "label": "越权写入",
    }).status_code == 403
    assert all_client.post(f"/dict/api/item/toggle/{internal_item}").status_code == 403
    assert all_client.post(f"/dict/api/item/delete/{internal_item}").status_code == 403
    assert all_client.post("/dict/api/item/save", data={
        "id": internal_item, "category_id": ext_cat, "label": "搬出内部项",
    }).status_code == 403

    rename_cat, _ = _ext_dict(app, "219伪装内部")
    assert all_client.post("/dict/api/category/save", data={
        "id": rename_cat, "name": "系统设置",
    }).status_code == 403
    assert all_client.post("/dict/api/category/save", data={
        "name": "用户界面偏好",
    }).status_code == 403
    with app.app_context():
        unchanged = DictCategory.query.get(rename_cat)
        assert unchanged.name == "219伪装内部"


def test_import_registry_view_and_edit_are_exact(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        db.session.add_all([
            ImportFieldRegistry(code="field219a", display_name="字段A", status="draft"),
            ImportFieldRegistry(code="field219b", display_name="字段B", status="draft"),
        ])
        db.session.commit()

    view_uid = _mk_user(app, "registry_view", _perms("import_registry.view"))
    view_client = _client_for(app, view_uid, "registry_view")
    page = view_client.get("/import/registry")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "当前角色仅可查看字段注册情况" in html
    assert "registry-approve-" not in html
    assert view_client.post("/import/registry/field219a/approve").status_code == 403
    assert view_client.post("/import/registry/field219a/reject").status_code == 403

    edit_uid = _mk_user(app, "registry_edit", _perms("import_registry.edit"))
    edit_client = _client_for(app, edit_uid, "registry_edit")
    assert edit_client.post("/import/registry/field219a/approve", data={
        "definition_note": "口径", "definition_usage": "统计",
    }).status_code == 302
    assert edit_client.post("/import/registry/field219b/reject").status_code == 302
    with app.app_context():
        assert ImportFieldRegistry.query.filter_by(code="field219a").first().status == "approved"
        assert ImportFieldRegistry.query.filter_by(code="field219b").first().status == "rejected"


def test_branding_notification_and_linkage_exact_actions(isolated_app_factory):
    app = isolated_app_factory()
    view_uid = _mk_user(
        app, "cfg_view",
        _perms("branding.view", "notification.view", "linkage_config.view"),
    )
    view_client = _client_for(app, view_uid, "cfg_view")
    for endpoint in ("settings.branding", "settings.notification", "settings.linkage_config"):
        page = view_client.get(_url(app, endpoint))
        assert page.status_code == 200
        assert 'data-can-edit="0"' in page.get_data(as_text=True)
    assert view_client.get("/settings/api/branding/data").status_code == 200
    assert view_client.get("/settings/api/notification/data").status_code == 200
    assert view_client.get("/settings/api/linkage/data").status_code == 200
    assert view_client.post("/settings/api/branding", data={
        "system_title": "无权限",
    }).status_code == 403
    assert view_client.post("/settings/api/notification", data={
        "enable_birthday_reminder": "1",
    }).status_code == 403
    for path in (
        "/settings/api/linkage/policy",
        "/settings/api/linkage/sync",
        "/settings/api/linkage/reset",
    ):
        assert view_client.post(path, json={}).status_code == 403

    edit_uid = _mk_user(
        app, "cfg_edit",
        _perms(
            "branding.view", "branding.edit",
            "notification.view", "notification.edit",
            "linkage_config.view", "linkage_config.edit",
        ),
    )
    edit_client = _client_for(app, edit_uid, "cfg_edit")
    assert edit_client.post("/settings/api/branding", data={
        "system_title": "219权限标题", "village_name": "219测试村",
    }).status_code == 200
    branding_data = edit_client.get("/settings/api/branding/data").get_json()["data"]
    assert branding_data["system_title"] == "219权限标题"
    assert branding_data["village_name"] == "219测试村"
    assert edit_client.post("/settings/api/notification", data={
        "enable_birthday_reminder": "1", "send_time": "09:30",
    }).status_code == 200

    with mock.patch("utils.linkage_config.save_policy_config") as save_policy, \
         mock.patch("utils.linkage_config.save_sync_config") as save_sync, \
         mock.patch("utils.linkage_config.reset_linkage_config") as reset_cfg:
        assert edit_client.post("/settings/api/linkage/policy", json={"items": []}).status_code == 200
        assert edit_client.post("/settings/api/linkage/sync", json={"items": []}).status_code == 200
        assert edit_client.post("/settings/api/linkage/reset", json={"scope": "all"}).status_code == 200
    save_policy.assert_called_once()
    save_sync.assert_called_once()
    reset_cfg.assert_called_once_with("all")


def test_screen_admin_full_page_and_credential_actions(isolated_app_factory):
    app = isolated_app_factory()
    admin = _admin_client(app)
    created = admin.post("/screen-admin/api/screens", data={"name": "219主屏"})
    assert created.status_code == 200
    created_item = created.get_json()["data"]["item"]
    screen_id = created_item["id"]
    assert created_item["token"]

    view_uid = _mk_user(app, "screen_view", _perms("screen_admin.view"))
    view_client = _client_for(app, view_uid, "screen_view")
    page = view_client.get("/screen-admin/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'data-can-add="0"' in html
    assert 'data-can-edit="0"' in html
    assert 'data-can-delete="0"' in html
    assert "可查看投屏配置与访问凭证" in html
    config = view_client.get("/screen-admin/api/config")
    assert config.status_code == 200
    body = config.get_json()["data"]
    assert body["token"]
    assert body["screen_url"].endswith(body["token"])
    assert any(s["id"] == screen_id and s["token"] for s in body["screens"])
    assert view_client.get("/screen-admin/api/screens").status_code == 200
    assert view_client.post("/screen-admin/api/screens", data={"name": "未授权"}).status_code == 403
    assert view_client.post(f"/screen-admin/api/screens/{screen_id}/rotate").status_code == 403
    assert view_client.post(f"/screen-admin/api/screens/{screen_id}/revoke").status_code == 403
    assert view_client.delete(f"/screen-admin/api/screens/{screen_id}").status_code == 403
    assert view_client.post("/screen-admin/api/config/save", data={
        "refresh_seconds": "60", "work_start": "08:00", "work_end": "18:00",
    }).status_code == 403
    assert view_client.post("/screen-admin/api/token/rotate").status_code == 403

    add_uid = _mk_user(app, "screen_add", _perms("screen_admin.view", "screen_admin.add"))
    add_client = _client_for(app, add_uid, "screen_add")
    add_r = add_client.post("/screen-admin/api/screens", data={"name": "219新增屏"})
    assert add_r.status_code == 200
    assert add_client.post(f"/screen-admin/api/screens/{screen_id}/rotate").status_code == 403
    assert add_client.delete(f"/screen-admin/api/screens/{screen_id}").status_code == 403

    edit_uid = _mk_user(app, "screen_edit", _perms("screen_admin.view", "screen_admin.edit"))
    edit_client = _client_for(app, edit_uid, "screen_edit")
    rotate = edit_client.post(f"/screen-admin/api/screens/{screen_id}/rotate")
    assert rotate.status_code == 200
    assert rotate.get_json()["data"]["item"]["token"] != created_item["token"]
    assert edit_client.post(f"/screen-admin/api/screens/{screen_id}/revoke").status_code == 200
    assert edit_client.post("/screen-admin/api/config/save", data={
        "refresh_seconds": "120", "work_start": "08:00", "work_end": "18:00",
        "village_name": "219村", "title": "219大屏", "enabled": "1", "show_death_count": "0",
    }).status_code == 200
    assert edit_client.post("/screen-admin/api/token/rotate").status_code == 200
    assert edit_client.post("/screen-admin/api/screens", data={"name": "未授权新增"}).status_code == 403
    assert edit_client.delete(f"/screen-admin/api/screens/{screen_id}").status_code == 403

    delete_uid = _mk_user(app, "screen_delete", _perms("screen_admin.view", "screen_admin.delete"))
    delete_client = _client_for(app, delete_uid, "screen_delete")
    other = admin.post("/screen-admin/api/screens", data={"name": "219删除屏"})
    other_id = other.get_json()["data"]["item"]["id"]
    assert delete_client.post(f"/screen-admin/api/screens/{screen_id}/rotate").status_code == 403
    assert delete_client.delete(f"/screen-admin/api/screens/{other_id}").status_code == 200


def test_db_admin_green_yellow_precise_and_redline(isolated_app_factory):
    app = isolated_app_factory()
    from utils import ddl_guard

    add_uid = _mk_user(app, "db_add", _perms("db_admin.view", "db_admin.add"))
    add_client = _client_for(app, add_uid, "db_add")
    for path in (
        "/db-admin/",
        "/db-admin/api/overview",
        "/db-admin/api/tables",
        "/db-admin/api/table/residents",
        "/db-admin/api/check",
        "/db-admin/api/reconcile",
        "/db-admin/api/audit",
    ):
        assert add_client.get(path).status_code == 200, path

    edit_uid = _mk_user(app, "db_edit", _perms("db_admin.view", "db_admin.edit"))
    edit_client = _client_for(app, edit_uid, "db_edit")

    def fake_plan(action, payload):
        return {
            "sql": "SELECT 1",
            "target": "demo219",
            "app_table": False,
            "warning": "",
        }

    def fake_execute(action, payload, operator):
        return {
            "backup_file": "demo219.wbak",
            "sql": "SELECT 1",
            "target": "demo219",
            "size_before": 1,
            "size_after": 1,
        }

    with mock.patch.object(ddl_guard, "plan", side_effect=fake_plan), \
         mock.patch.object(ddl_guard, "execute", side_effect=fake_execute):
        for action in DB_ADMIN_ADD_ACTIONS:
            body = {"action": action, "payload": {"name": "demo219"}}
            assert add_client.post("/db-admin/api/preview", json=body).status_code == 200
            assert add_client.post("/db-admin/api/execute", json=body).status_code == 200
            assert edit_client.post("/db-admin/api/preview", json=body).status_code == 403
            assert edit_client.post("/db-admin/api/execute", json=body).status_code == 403
        for action in DB_ADMIN_EDIT_ACTIONS:
            body = {"action": action, "payload": {}}
            assert edit_client.post("/db-admin/api/preview", json=body).status_code == 200
            assert edit_client.post("/db-admin/api/execute", json=body).status_code == 200
            assert add_client.post("/db-admin/api/preview", json=body).status_code == 403
            assert add_client.post("/db-admin/api/execute", json=body).status_code == 403

    no_uid = _mk_user(app, "db_none", _perms())
    no_client = _client_for(app, no_uid, "db_none")
    assert no_client.post("/db-admin/api/preview", json={
        "action": "create_table", "payload": {},
    }).status_code == 403
    assert no_client.post("/db-admin/api/execute", json={
        "action": "analyze", "payload": {},
    }).status_code == 403

    red_perms = _perms("db_admin.view", "db_admin.add", "db_admin.edit")
    red_perms["db_admin.delete"] = True
    red_perms["db_admin.export"] = True
    red_perms["*"] = True
    red_uid = _mk_user(app, "db_red_residual", red_perms)
    red_client = _client_for(app, red_uid, "db_red_residual")
    red_body = {"action": "drop_table", "payload": {"table": "demo219"}}
    assert red_client.post("/db-admin/api/red/preview", json=red_body).status_code == 403
    assert red_client.post("/db-admin/api/red/execute", json=red_body).status_code == 403

    assert add_client.post("/db-admin/api/execute", json={
        "action": "drop_table", "payload": {},
    }).status_code == 400
    assert add_client.post("/db-admin/api/preview", json=["not-a-dict"]).status_code == 400
    assert _admin_client(app).get("/db-admin/").status_code == 200


def test_role_save_copy_catalog_and_redline_ui_contract(isolated_app_factory):
    app = isolated_app_factory()
    admin = _admin_client(app)

    blocked = admin.post("/role-mgmt/api/save", data={
        "name": "219不可下放角色",
        "permissions": json.dumps(_perms("db_admin.delete"), ensure_ascii=False),
    })
    assert blocked.status_code == 400
    assert blocked.get_json()["success"] is False
    assert "db_admin.delete" in blocked.get_json()["msg"]

    invalid_action = admin.post("/role-mgmt/api/save", data={
        "name": "219无效动作角色",
        "permissions": json.dumps(_perms("branding.add"), ensure_ascii=False),
    })
    assert invalid_action.status_code == 400
    assert "branding.add" in invalid_action.get_json()["msg"]

    valid = admin.post("/role-mgmt/api/save", data={
        "name": "219合法配置角色",
        "permissions": json.dumps(
            _perms("db_admin.view", "db_admin.add", "screen_admin.view"),
            ensure_ascii=False,
        ),
    })
    assert valid.status_code == 200 and valid.get_json()["success"] is True

    raw_perms = _perms("resident.view", "branding.view", "db_admin.delete",
                       "screen_admin.export")
    raw_perms["*"] = True
    with app.app_context():
        source = Role(
            name="219旧脏角色",
            description="legacy",
            permissions=json.dumps(raw_perms, ensure_ascii=False),
            is_system=False,
        )
        db.session.add(source)
        db.session.commit()
        source_id = source.id

    copied = admin.post(f"/role-mgmt/api/copy/{source_id}", data={"name": "219复制净化角色"})
    assert copied.status_code == 200 and copied.get_json()["success"] is True
    with app.app_context():
        copied_role = Role.query.filter_by(name="219复制净化角色").first()
        copied_perms = json.loads(copied_role.permissions)
        assert "db_admin.delete" not in copied_perms
        assert "screen_admin.export" not in copied_perms
        assert copied_perms["resident.view"] is True
        assert copied_perms["branding.view"] is True
        assert copied_role.permissions.find("db_admin.delete") == -1

    listed = admin.get("/role-mgmt/api/list?page=1&limit=100").get_json()["data"]
    legacy = next(row for row in listed if row["id"] == source_id)
    assert "db_admin.delete" not in legacy["permissions"]
    assert "screen_admin.export" not in legacy["permissions"]
    assert isinstance(legacy["permissions"]["special"], dict)

    page = admin.get("/role-mgmt/")
    assert page.status_code == 200
    match = re.search(
        r"window\.__SETTINGS_PERMISSION_CATALOG__\s*=\s*(\{.*?\});",
        page.get_data(as_text=True),
        re.S,
    )
    assert match, "角色页未注入服务端设置权限目录"
    catalog = json.loads(match.group(1))
    assert set(catalog["modules"]) == {
        "dict", "import_registry", "linkage_config", "branding",
        "notification", "screen_admin", "db_admin",
    }
    assert catalog["modules"]["db_admin"]["actions"] == ["view", "add", "edit"]
    assert catalog["modules"]["screen_admin"]["actions"] == [
        "view", "add", "edit", "delete",
    ]
    assert "投屏地址与访问凭证" in catalog["modules"]["screen_admin"]["hint"]
    for forbidden in (
        "db_admin.delete", "db_admin.export", "branding.add",
        "screen_admin.export", "dict.export",
    ):
        assert forbidden not in catalog["delegatable_keys"]

    js = open("static/js/pages/role_mgmt_list.js", encoding="utf-8").read()
    assert "function moduleActions(" in js
    assert "function supportsAction(" in js
    assert "db_admin' && ak === 'delete'" in js
    assert "groupActions = actionKeys.filter" in js
    assert "modules: settingsModuleKeys" in js
    grant_block = js[js.index("function handleGrantAllToggle"):js.index("function handleRolePreset")]
    batch_block = js[js.index("function handlePermissionBatch"):js.index("function handlePermissionAction")]
    input_block = js[js.index("function updatePermissionsInput"):js.index("function saveData")]
    build_block = js[js.index("function buildPermissions"):js.index("function renderPermissions")]
    preset_block = js[js.index("function buildPresetPerms"):js.index("var list = crudTable")]
    assert "moduleActions(mk)" in grant_block
    assert "actionKeys.forEach" not in grant_block
    assert "moduleActions(mk)" in batch_block and "supportsAction(mk, 'view')" in batch_block
    assert "!supportsAction(parts[0], parts[1])" in input_block
    assert "!supportsAction(parts[0], parts[1])" in build_block
    assert "settingsModuleKeys" not in preset_block


def test_high_risk_settings_remain_admin_and_readonly_pages_hide_controls(isolated_app_factory):
    app = isolated_app_factory()
    all_views = _perms(*[
        "dict.view", "import_registry.view", "linkage_config.view",
        "branding.view", "notification.view", "screen_admin.view",
        "db_admin.view",
    ])
    uid = _mk_user(app, "settings_viewer219", all_views)
    client = _client_for(app, uid, "settings_viewer219")

    for endpoint in SETTINGS_ENDPOINTS:
        assert client.get(_url(app, endpoint)).status_code == 200, endpoint
    admin_only = (
        "user_mgmt.list",
        "role_mgmt.list",
        "settings.startup_passphrase",
        "backup.index",
        "device_mgmt.index",
        "log.list",
        "settings.system_update",
    )
    for endpoint in admin_only:
        assert client.get(_url(app, endpoint)).status_code == 403, endpoint
    center = client.get(_url(app, "settings.center"))
    assert _hub_titles(center.get_data(as_text=True)) == [
        "字典管理", "字段注册审批", "数据联动与补贴口径",
        "界面设置", "通知配置", "大屏管理", "数据库管理面板",
    ]

    with app.app_context():
        db.session.add(ImportFieldRegistry(
            code="field219ro", display_name="只读字段", status="draft",
        ))
        db.session.commit()

    dict_html = client.get("/dict/").get_data(as_text=True)
    assert 'data-can-add="0"' in dict_html and 'data-can-edit="0"' in dict_html
    assert 'data-can-delete="0"' in dict_html
    assert "当前角色仅可查看字典" in dict_html
    assert 'onclick="showItemAdd()"' not in dict_html
    assert 'onclick="showCategoryAdd()"' not in dict_html

    registry_html = client.get("/import/registry").get_data(as_text=True)
    assert "当前角色仅可查看字段注册情况" in registry_html
    assert "registry-approve-" not in registry_html

    branding_html = client.get("/settings/branding").get_data(as_text=True)
    assert 'data-can-edit="0"' in branding_html
    assert "当前角色仅可查看界面设置" in branding_html
    assert " disabled>" in branding_html
    assert 'id="logoFile"' not in branding_html
    assert '<button type="submit" class="sc-btn sc-btn--primary">保存</button>' not in branding_html

    notification_html = client.get("/settings/notification").get_data(as_text=True)
    assert 'data-can-edit="0"' in notification_html
    assert "当前角色仅可查看通知配置" in notification_html
    assert " disabled>" in notification_html
    assert '<button type="submit" class="sc-btn sc-btn--primary" style="margin-top:var(--sp-4)">保存</button>' not in notification_html

    linkage_html = client.get("/settings/linkage").get_data(as_text=True)
    assert 'data-can-edit="0"' in linkage_html
    assert "当前角色仅可查看数据联动与补贴口径" in linkage_html
    assert 'id="btnSaveLinkage"' not in linkage_html
    assert 'id="btnResetLinkage"' not in linkage_html
    assert 'id="softAddForm" hidden' in linkage_html

    screen_html = client.get("/screen-admin/").get_data(as_text=True)
    assert 'data-can-add="0"' in screen_html
    assert 'data-can-edit="0"' in screen_html
    assert 'data-can-delete="0"' in screen_html
    assert "可查看投屏配置与访问凭证" in screen_html

    db_html = client.get("/db-admin/").get_data(as_text=True)
    assert "当前角色仅有数据库只读查看/体检权限" in db_html
    assert 'id="btnCreateTable"' not in db_html
    assert 'id="btnRedDropTable"' not in db_html
    assert "高风险清理与改表" not in db_html

    admin = _admin_client(app)
    for endpoint in admin_only:
        assert admin.get(_url(app, endpoint)).status_code == 200, endpoint
    admin_center = admin.get(_url(app, "settings.center")).get_data(as_text=True)
    assert len(_hub_titles(admin_center)) == 14
