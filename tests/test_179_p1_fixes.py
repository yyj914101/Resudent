# -*- coding: utf-8 -*-
"""Patch 179（P1 剩余 6 项实测问题）回归测试。

覆盖：
1. 三.2.1 残疾查询筛选工具栏规整布局（不再单行平铺断行）
2. 三.1.1 低保「全部救助类别」筛选与【字典管理】+ 库内实际业务值（如「城保A类」）联动
3. 三.1.4 低保批量上传多 Sheet 预解析（/dibao/api/import/sheets）与勾选指定 Sheet 导入
4. 三.1.2 & 三.2.2 低保/残疾详情与编辑弹窗扩宽紧凑栅格（去纵向滚动条）
5. 一.2.1 & 一.2.2 党员详情/编辑弹窗居中修复 + 单字段单列渲染（保留四维状态列）
6. 二.2 退休人员列表取消纵向堆叠，改为单字段单列渲染
"""
import io
import json
import os
import sys

import openpyxl
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


@pytest.fixture()
def app(isolated_app_factory):
    from utils.crypto import generate_salt, key_holder
    a = isolated_app_factory()
    if not key_holder.is_initialized:
        key_holder.initialize('p179-test', salt=generate_salt())
    return a


def _admin_client(app):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return c


class TestDibaoFilterAndDictLinkage:
    """三.1.1：低保筛选下拉合并字典管理 + 库内实际业务值，筛选同时兼容字典大类与复合业务值。"""

    def test_filter_options_merges_dict_and_db_values(self, app):
        from models import Dibao, db
        with app.app_context():
            db.session.add(Dibao(
                name='测试低保甲', dibao_type='城保A类', sub_category='城市低保',
                support_status='已认定',
            ))
            db.session.commit()

        c = _admin_client(app)
        resp = c.get('/dibao/api/filter-options')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['success'] is True
        types = body['data']['dibao_types']
        assert '城保A类' in types, '库内实际业务值必须出现在筛选下拉中'
        assert 'A类' in types, '字典管理中的救助类别必须保持联动'

        # 用精确业务值「城保A类」可筛出
        r1 = c.get('/dibao/api/list?dibao_type=城保A类').get_json()
        assert r1['success'] and r1['data']['total'] == 1
        assert r1['data']['data'][0]['name'] == '测试低保甲'

        # 用字典基础类别「A类」亦可模糊命中「城保A类」
        r2 = c.get('/dibao/api/list?dibao_type=A类').get_json()
        assert r2['success'] and r2['data']['total'] == 1

        # 用救助细类「城市低保」亦可命中
        r3 = c.get('/dibao/api/list?dibao_type=城市低保').get_json()
        assert r3['success'] and r3['data']['total'] == 1


class TestDibaoMultiSheetImport:
    """三.1.4：低保批量上传支持多工作表预解析与按勾选 Sheet 导入。"""

    def _make_multi_sheet_xlsx(self):
        wb = openpyxl.Workbook()
        ws1 = wb.active
        ws1.title = '农村低保'
        ws1.append(['成员姓名', '成员身份证号', '救助类别', '保障人数'])
        ws1.append(['张三', '511324197001010011', '农保A类', 2])

        ws2 = wb.create_sheet('城市低保')
        ws2.append(['成员姓名', '成员身份证号', '救助类别', '保障人数'])
        ws2.append(['李四', '511324197202020022', '城保A类', 1])

        ws3 = wb.create_sheet('填写说明')
        ws3.append(['说明内容'])
        ws3.append(['本表为填报说明，无业务字段'])

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return buf.getvalue()

    def test_inspect_sheets_and_selective_import(self, app):
        c = _admin_client(app)
        raw = self._make_multi_sheet_xlsx()

        # 1. 预解析多 Sheet
        resp = c.post('/dibao/api/import/sheets', data={
            'file': (io.BytesIO(raw), '多表低保.xlsx'),
        }, content_type='multipart/form-data')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['success'] is True
        assert body['data']['multi'] is True
        sheets = {s['name']: s for s in body['data']['sheets']}
        assert sheets['农村低保']['valid'] is True and sheets['农村低保']['row_count'] == 1
        assert sheets['城市低保']['valid'] is True and sheets['城市低保']['row_count'] == 1
        assert sheets['填写说明']['valid'] is False

        # 2. 仅勾选「城市低保」导入
        r_sel = c.post('/dibao/api/import', data={
            'file': (io.BytesIO(raw), '多表低保.xlsx'),
            'mode': 'append',
            'sheet_names': json.dumps(['城市低保'], ensure_ascii=False),
        }, content_type='multipart/form-data')
        j_sel = r_sel.get_json()
        assert j_sel['success'] is True, j_sel
        assert j_sel['data']['imported'] == 1
        assert j_sel['data']['imported_sheets'] == ['城市低保']

        # 3. 再次全量默认导入（不传 sheet_names）应自动解析全部有效 Sheet，新增「张三」、跳过「李四」
        r_all = c.post('/dibao/api/import', data={
            'file': (io.BytesIO(raw), '多表低保.xlsx'),
            'mode': 'append',
        }, content_type='multipart/form-data')
        j_all = r_all.get_json()
        assert j_all['success'] is True, j_all
        assert j_all['data']['imported'] == 1
        assert j_all['data']['skipped'] == 1
        assert set(j_all['data']['imported_sheets']) == {'农村低保', '城市低保'}


class TestUiLayoutGuards:
    """前端结构与样式回归守卫（三.2.1 / 三.1.2 / 三.2.2 / 一.2.1 / 一.2.2 / 二.2）。"""

    def test_disabled_toolbar_structured_grid(self):
        html = _read('templates/disabled/list.html')
        css = _read('static/css/pages/civil_pages.css')
        assert 'sc-toolbar--disabled' in html
        assert 'ds-filter-fields' in html and 'ds-filter-actions' in html
        assert '.ds-filter-fields' in css and 'grid-template-columns: repeat(4' in css

    def test_dibao_and_disabled_modals_compact_no_scroll(self):
        css = _read('static/css/pages/civil_pages.css')
        for sel in ('#dibaoDetailModal', '#dibaoFormModal', '#dtModal', '#fmModal'):
            assert sel in css
        assert 'width: min(1240px, 95vw)' in css
        assert 'overflow-y: visible' in css
        assert 'grid-template-columns: repeat(6, minmax(0, 1fr))' in css

    def test_party_modals_centered_and_single_field_columns(self):
        css = _read('static/css/pages/party_list.css')
        html = _read('templates/party/list.html')
        js = _read('static/js/pages/party_list.js')
        assert '#fmModal .sc-modal--lg' in css and 'width: 100%' in css
        assert '#dtModal .modal-dialog' in css and 'margin-left: auto' in css
        # 取消纵向堆叠复合表头，改为单字段单列，同时保留「党员状态（四维）」
        for old_stacked in ('姓名 / 性别 / 年龄', '身份证号 / 联系电话', '入党 / 转正 / 党龄', '党费情况 / 备注'):
            assert old_stacked not in html
        for col in ('>姓名<', '>性别<', '>年龄<', '>身份证号<', '>联系电话<', '>入党时间<', '>转正时间<', '>党龄<', '>党员状态（四维）<', '>流动去向<', '>家庭住址<', '>党费情况<', '>备注<'):
            assert col in html
        assert 'colspan="16"' in html and 'colspan="16"' in js

    def test_retired_persons_single_field_columns(self):
        html = _read('templates/pension/retired.html')
        js = _read('static/js/pages/retired_persons.js')
        for old_stacked in ('姓名 / 性别', '单位类型 / 退休性质'):
            assert old_stacked not in html
        for col in ('>姓名<', '>性别<', '>户籍类型<', '>单位类型<', '>退休性质<'):
            assert col in html
        assert 'colspan="14"' in js
