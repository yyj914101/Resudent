# -*- coding: utf-8 -*-
"""Patch 226 回归测试：安全工作 6 项功能/交互/文案缺陷修复。"""
import io
from pathlib import Path
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent


def _login_admin(app):
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        key_holder.initialize("test-passphrase-226")
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1
        sess['role_name'] = '超级管理员'
        sess['perms'] = {'schema_version': 3, 'safety.view': True, 'safety.edit': True, 'safety.delete': True}
    return client


def _make_two_sheet_xlsx() -> bytes:
    wb = Workbook()
    ws1 = wb.active
    ws1.title = '育英驾驶员'
    ws1.append(['编号', '片区', '驾驶人姓名', '联系电话', '状态'])
    ws1.append(['01', '育英片区', '张三', '13800138001', '正常'])
    ws1.append(['02', '育英片区', '李四', '13800138002', '正常'])
    ws1.append(['03', '场镇片区', '王五', '13800138003', '正常'])

    ws2 = wb.create_sheet('育英车辆')
    ws2.append(['编号', '片区', '车牌号', '驾驶证号', '状态'])
    ws2.append(['01', '育英片区', '川A12345', '511324199001010019', '在用'])
    ws2.append(['02', '育英片区', '川A67890', '511324199002020024', '在用'])
    ws2.append(['03', '场镇片区', '川A11111', '511324199003030031', '在用'])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_226_multi_sheet_upload_enum_fallback_and_group_purge(isolated_app_factory):
    """验证多工作表上传识别、enum 降级不报错、以及整组彻底删除清理底层 DynamicTable。"""
    from models.safety import SafetyNode
    from models.dynamic_table import DynamicTable, DynamicField, DynamicRecord

    app = isolated_app_factory()
    client = _login_admin(app)

    roots = client.get('/safety/api/children?parent_id=0').get_json()['data']['items']
    folder = next(it for it in roots if it['name'] == '交通资料')
    fid = folder['id']

    # 1. 上传双工作表 Excel，验证 sheets_preview 完整返回 2 张表
    up = client.post('/safety/api/table/upload', data={
        'file': (io.BytesIO(_make_two_sheet_xlsx()), '石垭驾车台账.xlsx')
    }, content_type='multipart/form-data')
    assert up.status_code == 200
    up_json = up.get_json()
    assert up_json['success'] is True
    data = up_json['data']
    assert data['sheet_count'] == 2
    sheet_names = [s['sheet_name'] for s in data['sheets_preview']]
    assert sheet_names == ['育英驾驶员', '育英车辆']

    # 2. 调用 create-multi（含片区/状态等低基数文本列，旧版会因 enum 缺 enum_category 崩溃）
    cr = client.post('/safety/api/table/create-multi', json={
        'parent_id': fid,
        'token': data['token'],
        'base_name': '石垭驾车台账',
        'sheet_names': sheet_names,
    })
    assert cr.status_code == 200
    cr_json = cr.get_json()
    assert cr_json['success'] is True, cr_json
    created = cr_json['data']['items']
    assert len(created) == 2

    node_ids = [it['id'] for it in created]
    table_codes = [it['code'] for it in created]

    with app.app_context():
        for code in table_codes:
            tbl = DynamicTable.query.filter_by(code=code).first()
            assert tbl is not None
            assert DynamicRecord.query.filter_by(table_id=tbl.id).count() == 3

    # 验证解码后的记录包含真实单元格数据（非空占位符），且敏感列已脱敏
    rec_texts = []
    for code in table_codes:
        rec_resp = client.get(f'/dynatable/api/t/{code}/records?page=1&limit=10').get_json()
        assert rec_resp['success'] is True and len(rec_resp['data']) == 3
        rec_texts.append(str(rec_resp['data']))
    joined = ' '.join(rec_texts)
    assert '育英片区' in joined and '川A12345' in joined and '张三' in joined
    assert '13800138001' not in joined  # 敏感电话已脱敏

    # 3. 整组彻底删除（action=purge + 逗号拼接 ids）→ 节点与底层台账全部清理
    dl = client.post('/safety/api/table', data={
        'action': 'purge',
        'ids': ','.join(str(i) for i in node_ids),
    })
    assert dl.status_code == 200
    assert dl.get_json()['success'] is True

    with app.app_context():
        for nid in node_ids:
            assert SafetyNode.query.get(nid) is None
        for code in table_codes:
            assert DynamicTable.query.filter_by(code=code).first() is None


def test_226_table_unlink_preserves_dynamic_table(isolated_app_factory):
    """取消勾选彻底删除时（action=unlink），仅移出目录，底层台账保留在未挂载列表。"""
    from models.safety import SafetyNode
    from models.dynamic_table import DynamicTable

    app = isolated_app_factory()
    client = _login_admin(app)
    roots = client.get('/safety/api/children?parent_id=0').get_json()['data']['items']
    fid = next(it for it in roots if it['name'] == '燃气资料')['id']

    up = client.post('/safety/api/table/upload', data={
        'file': (io.BytesIO(_make_two_sheet_xlsx()), '燃气台账.xlsx')
    }, content_type='multipart/form-data').get_json()
    cr = client.post('/safety/api/table/create-multi', json={
        'parent_id': fid,
        'token': up['data']['token'],
        'base_name': '燃气台账',
        'sheet_names': ['育英驾驶员'],
    }).get_json()
    item = cr['data']['items'][0]

    res = client.post('/safety/api/table', data={'action': 'unlink', 'id': item['id']})
    assert res.status_code == 200 and res.get_json()['success'] is True

    with app.app_context():
        assert SafetyNode.query.get(item['id']) is None
        assert DynamicTable.query.filter_by(code=item['code']).first() is not None

    unlinked = client.get('/safety/api/table/unlinked').get_json()['data']['items']
    assert any(u['code'] == item['code'] for u in unlinked)


def test_226_file_download_url_and_no_jargon(isolated_app_factory):
    """验证归档文件下载/预览路由正确、卡片具备就地删除、Word 卡片带分类下拉、界面无开发黑话。"""
    app = isolated_app_factory()
    client = _login_admin(app)

    # 1. 页面无开发黑话
    html = client.get('/safety/').get_data(as_text=True)
    for jargon in (
        'folder + file + V2 table 同构树',
        '21 目录同构档案与 V2 软表仓',
        '+ 多 Sheet V2 极速建表',
        '本目录传 Excel 建软表',
        '展开 V2 数据预览',
        'module_key=safety',
        'R12 脱敏',
    ):
        assert jargon not in html, f'Found jargon in HTML: {jargon}'

    # 2. JS 契约检查：正确下载/预览端点、就地删除、多工作表提交、无黑话
    js = (ROOT / 'static/js/pages/safety_archive.js').read_text(encoding='utf-8')
    assert "/safety/file/' + n.id + '/download" in js
    assert "/safety/file/' + n.id + '/preview" in js
    assert '?download=1' not in js
    assert 'js-card-delete' in js
    assert '/safety/api/table/create-multi' in js
    assert 'sfBtnCreateMultiSubmit' in js
    for jargon in ('同构树', 'V2软表', 'V2 软表', '展开 V2 数据预览', 'R12 脱敏', '(R12)'):
        assert jargon not in js, f'Found jargon in JS: {jargon}'

    # 3. 精简模式 Word 卡片包含分类选择下拉
    wjs = (ROOT / 'static/js/pages/module_word_docs.js').read_text(encoding='utf-8')
    assert 'sf-word-card__actions' in wjs
    assert 'catControlHtml' in wjs
