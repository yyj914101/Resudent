# -*- coding: utf-8 -*-
"""tests/test_195_party_dev_word_and_welfare_guide.py — Patch 195 回归测试。

覆盖：
1. 【党员发展】页面挂载 Word 文书模板与通知专区（module_key=party_development，四类预设标签，双页签切换）；
2. 【民生保障】侧栏新增【办事指南】一级入口（/word-form/welfare-guide），支持默认 8 分类 + 无限自定义分类增删；
3. 支持直接上传到自定义分类（覆盖无独立业务模块的专项事项）以及通过 /api/template/<id>/meta 调整分类；
4. 历史低保/残疾页上传的 category='办事指南' 文档自动归集到【办事指南】中心，并保留原来源标识；
5. 民生业务页（低保/残疾/医保/养老）通过公共宏统一渲染只读「查看本类办事指南」直达按钮，且低保/残疾页本地 Word 上传分类不再混入「办事指南」。
"""
import io
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_minimal_docx(paragraphs):
    body_xml = ''.join(
        f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{body_xml}<w:sectPr/></w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>')
        zf.writestr('word/document.xml', doc_xml.encode('utf-8'))
    return buf.getvalue()


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'


def test_nav_spec_includes_welfare_guide():
    from utils.nav_spec import NAV_GROUPS
    from app import _NAV_ITEM_GUARDS
    welfare = next(g for g in NAV_GROUPS if g['key'] == 'welfare')
    endpoints = [it['endpoint'] for it in welfare['items']]
    labels = [it['label'] for it in welfare['items']]
    assert 'word_form.welfare_guide_page' in endpoints
    assert '办事指南' in labels
    assert _NAV_ITEM_GUARDS.get('word_form.welfare_guide_page') == 'notice.view'


def test_party_development_mounts_word_docs_and_upload_isolated(isolated_app_factory, tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    app = isolated_app_factory({'SHUCUN_LAN_AUTHORIZED': '1'})
    client = app.test_client()
    _login_admin(client)

    resp = client.get('/party/development')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="partyDevViewTabs"' in html
    assert 'id="partyDevWordDocsMount"' in html
    assert "moduleKey: 'party_development'" in html
    assert '申请与汇报' in html and '通知与批复' in html

    # Upload a party development notice docx and verify isolation from module_key=party
    docx_bytes = _make_minimal_docx(['关于召开预备党员转正支部大会的通知', '请各位党员准时参加。'])
    up = client.post(
        '/word-form/api/template/upload',
        data={
            'file': (io.BytesIO(docx_bytes), '转正支部大会通知.docx'),
            'module_key': 'party_development',
            'category': '通知与批复',
        },
        content_type='multipart/form-data',
    )
    assert up.status_code == 200
    body = up.get_json()
    assert body['success'] is True

    list_pd = client.get('/word-form/api/templates?module_key=party_development').get_json()
    assert len(list_pd['data']) == 1
    assert list_pd['data'][0]['category'] == '通知与批复'

    list_party = client.get('/word-form/api/templates?module_key=party').get_json()
    assert len(list_party['data']) == 0


def test_welfare_guide_custom_categories_legacy_migration_and_meta_update(isolated_app_factory, tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    app = isolated_app_factory({'SHUCUN_LAN_AUTHORIZED': '1'})
    client = app.test_client()
    _login_admin(client)

    # 1. Page renders 200
    page = client.get('/word-form/welfare-guide')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert '民生保障 · 办事指南中心' in html
    assert 'wgCustomCatModal' in html

    # 2. Add a custom category for an affair without a dedicated business module
    add_cat = client.post('/word-form/api/welfare-guides/categories', json={'name': '适老化改造'})
    assert add_cat.status_code == 200
    assert add_cat.get_json()['success'] is True

    # 3. Upload a guide directly into the custom category
    docx_custom = _make_minimal_docx(['社区家庭适老化改造补贴申办指南', '携带身份证、房产证及申请表。'])
    up_custom = client.post(
        '/word-form/api/template/upload',
        data={
            'file': (io.BytesIO(docx_custom), '适老化改造指南.docx'),
            'module_key': 'welfare_guide',
            'category': '适老化改造',
        },
        content_type='multipart/form-data',
    )
    assert up_custom.get_json()['success'] is True
    custom_tid = up_custom.get_json()['data']['id']

    # 4. Upload a legacy guide under disabled + category='办事指南' -> must auto-aggregate
    docx_legacy = _make_minimal_docx(['残疾人两项补贴办理流程', '携带残疾人证和社保卡。'])
    up_legacy = client.post(
        '/word-form/api/template/upload',
        data={
            'file': (io.BytesIO(docx_legacy), '残疾人两项补贴流程.docx'),
            'module_key': 'disabled',
            'category': '办事指南',
        },
        content_type='multipart/form-data',
    )
    assert up_legacy.get_json()['success'] is True

    # 5. Query aggregated welfare guides
    res = client.get('/word-form/api/welfare-guides').get_json()
    assert res['success'] is True
    data = res['data']
    assert '适老化改造' in data['custom_categories']
    assert '适老化改造' in data['categories']
    assert len(data['items']) == 2
    by_cat = {it['category']: it for it in data['items']}
    assert '适老化改造' in by_cat
    assert '残疾人服务' in by_cat
    assert by_cat['残疾人服务']['migrated_from'] == '残疾查询'

    # 6. Recategorize guide to a brand-new custom category via /meta
    meta_res = client.post(
        f'/word-form/api/template/{custom_tid}/meta',
        json={'title': '适老化改造与加装电梯指南', 'category': '居家养老专项', 'module_key': 'welfare_guide'},
    ).get_json()
    assert meta_res['success'] is True
    assert meta_res['data']['category'] == '居家养老专项'

    res2 = client.get('/word-form/api/welfare-guides?category=居家养老专项').get_json()
    assert len(res2['data']['items']) == 1
    assert '居家养老专项' in res2['data']['custom_categories']

    # 7. Default category cannot be deleted, custom category can be deleted
    del_default = client.post('/word-form/api/welfare-guides/categories/delete', json={'name': '低保救助'}).get_json()
    assert del_default['success'] is False
    del_custom = client.post('/word-form/api/welfare-guides/categories/delete', json={'name': '适老化改造'}).get_json()
    assert del_custom['success'] is True

    # 8. Deleting a category with documents moves them to the built-in fallback category
    docx_move = _make_minimal_docx(['临时专项救助办理指南', '携带身份证和申请表。'])
    up_move = client.post(
        '/word-form/api/template/upload',
        data={
            'file': (io.BytesIO(docx_move), '临时专项救助指南.docx'),
            'module_key': 'welfare_guide',
            'category': '临时专项',
        },
        content_type='multipart/form-data',
    ).get_json()
    assert up_move['success'] is True
    move_tid = up_move['data']['id']
    del_with_docs = client.post(
        '/word-form/api/welfare-guides/categories/delete',
        json={'name': '临时专项'},
    ).get_json()
    assert del_with_docs['success'] is True
    assert del_with_docs['data']['moved_docs'] == 1
    moved_item = client.get(f'/word-form/api/template/{move_tid}').get_json()['data']
    assert moved_item['category'] == '综合办事'
    guides_after = client.get('/word-form/api/welfare-guides').get_json()['data']
    assert '临时专项' not in guides_after['categories']
    assert any(it['id'] == move_tid and it['category'] == '综合办事' for it in guides_after['items'])


def test_welfare_business_pages_show_readonly_shortcut_and_dedupe_guide_upload(isolated_app_factory):
    app = isolated_app_factory({'SHUCUN_LAN_AUTHORIZED': '1'})
    client = app.test_client()
    _login_admin(client)

    checks = [
        ('/dibao/', '低保救助'),
        ('/disabled/', '残疾人服务'),
        ('/medical-insurance/', '医保参保'),
        ('/pension/', '养老与高龄'),
    ]
    for url, expected_cat in checks:
        resp = client.get(url)
        assert resp.status_code == 200, f'{url} failed'
        html = resp.get_data(as_text=True)
        assert f'data-welfare-guide-shortcut="{expected_cat}"' in html, f'{url} missing shortcut for {expected_cat}'
        assert '查看本类办事指南' in html, f'{url} missing readonly guide button label'
        assert '/word-form/welfare-guide?' in html

    # dibao & disabled local word docs should no longer offer '办事指南' in local categories
    dibao_html = client.get('/dibao/').get_data(as_text=True)
    assert "categories: ['低保申请', '复审公示']," in dibao_html
    assert "excludeCategories: ['办事指南']," in dibao_html

    disabled_html = client.get('/disabled/').get_data(as_text=True)
    assert "categories: ['补贴申请', '评定公示']," in disabled_html
    assert "excludeCategories: ['办事指南']," in disabled_html
