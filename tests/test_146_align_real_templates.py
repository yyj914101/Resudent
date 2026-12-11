# -*- coding: utf-8 -*-
"""tests/test_146_align_real_templates.py — Patch C-4 真实民政字段清单模板对齐验收。"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _load(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_real_excel_headers_resolve_cleanly():
    ha = _load('ha', 'utils/header_aliases.py')

    # 1. 城镇低保人员档案（30 业务列）
    dibao_hdrs = [
        '家庭编号', '成员姓名', '性别', '身份证号', '年龄', '出生日期', '家庭关系',
        '户主姓名', '户主身份证', '开户人', '银行', '银行账号', '保障人口数', '保障金额',
        '申请类别', '分类施保', '分类施保金额', '民族', '联系电话', '健康状况',
        '文化程度', '个人月收入', '居住地址', '详细地址', '残疾等级', '残疾类型',
        '重病名称', '参保类型', '录入时间', '始发年月',
    ]
    c_db = ha.build_header_index(dibao_hdrs, domain='dibao')
    assert c_db['成员姓名'] == 1
    assert c_db['成员身份证号'] == 3
    assert c_db['与户主关系'] == 6
    assert c_db['户主身份证号'] == 8
    assert c_db['开户银行种类'] == 10
    assert c_db['享受人口数'] == 12
    assert c_db['户救助金额'] == 13
    assert c_db['救助类别'] == 14
    assert c_db['救助细类'] == 15
    assert c_db['开始享受时间'] == 29

    # 2. 导出残疾持证数据
    dis_hdrs = ['姓名', '身份证号', '性别', '民族', '文化程度', '婚姻状况', '户口类型',
                '固话', '手机', '街道区划', '社区区划', '居住地地址', '户籍地地址',
                '监护人姓名', '监护人与残疾人关系', '监护人固话', '监护人手机',
                '残疾证号', '残疾类别', '残疾等级', '残疾详情']
    c_dis = ha.build_header_index(dis_hdrs, domain='disabled')
    assert c_dis['姓名'] == 0 and c_dis['所在组'] == 10 and c_dis['手机'] == 8 and c_dis['残疾证号'] == 17

    # 3. 日兴退役军人建档立卡花名册
    vet_hdrs = ['姓名', '性别', '民族', '出生日期', '政治面貌', '身份证号', '联系电话',
                '工作情况', '身份类别', '户籍地', '村居', '户籍地详细地址']
    c_vet = ha.build_header_index(vet_hdrs, domain='veteran')
    assert c_vet['身份证号码'] == 5 and c_vet['本人联系方式'] == 6
    assert c_vet['安置情况'] == 7 and c_vet['退役类别'] == 8
    assert c_vet['户口所在地'] == 9 and c_vet['所在网格'] == 10 and c_vet['家庭详细地址'] == 11

    # 4. 特殊困难老年人基础信息台账 -> 特困人员（care_special）
    sp_hdrs = ['姓名', '性别', '身份证号码', '家庭住址', '联系电话', '对象类型',
               '能力程度', '经济情况', '是否为重点对象', '走访次数']
    c_sp = ha.build_header_index(sp_hdrs, domain='care_special')
    assert c_sp['户主姓名'] == 0 and c_sp['户主身份证号'] == 2
    assert c_sp['家庭地址'] == 3 and c_sp['供养方式'] == 5 and c_sp['自理能力'] == 6

    # 5. 困境/流动/留守儿童 -> 一老一小关怀台账（care_target）
    flow_hdrs = ['儿童姓名', '身份证号', '儿童性别', '就读学校', '家庭生活情况', '救助措施',
                 '委托照料人_照料人姓名']
    c_ct = ha.build_header_index(flow_hdrs, domain='care_target')
    assert c_ct['姓名'] == 0 and c_ct['身份证号'] == 1 and c_ct['就读学校'] == 3
    assert c_ct['困难原因'] == 4 and c_ct['需求'] == 5 and c_ct['监护人'] == 6

    # 6. 日兴10月优抚对象花名册 -> 优抚对象（youshu）
    ys_hdrs = ['服务事项', '乡镇', '村', '应付年月', '身份证号', '姓名', '人员类别',
               '申报金额', '发放批次', '银行账号', '发放银行', '联系方式']
    c_ys = ha.build_header_index(ys_hdrs, domain='youshu')
    assert c_ys['姓名'] == 5 and c_ys['身份证号'] == 4 and c_ys['人员类别'] == 6
    assert c_ys['申报金额'] == 7 and c_ys['联系方式'] == 11


def test_care_target_flow_child_and_smart_routes():
    care_model_src = open(os.path.join(ROOT, 'models', 'care_target.py'), encoding='utf-8').read()
    assert "POLICY_CHILD_TYPES = ('留守', '困境', '流动')" in care_model_src
    target_html = open(os.path.join(ROOT, 'templates', 'care', 'target_list.html'), encoding='utf-8').read()
    assert target_html.count('<option value="流动">流动</option>') >= 2

    sr = _load('sr', 'utils/softtable_smart_route.py')
    # 残疾人辅具审批情况表 -> 豁免物理表拦截，走软表 V2（挂民政 civil）
    r_assist = sr.detect_smart_route('2026年残疾人辅具审批情况表.xls', {
        'workbook_group': '2026年残疾人辅具审批情况表',
        'sheets': [{'tables': [{'fields': [{'display_name': '补贴类型'}, {'display_name': '辅具名称'}, {'display_name': '残疾类别'}]}]}],
    })
    assert r_assist['kind'] == 'softtable_v2' and r_assist['recommended_module'] == 'civil'

    # 146 本仓补齐：辅具表即便带满残疾物理指纹列（证号/类别/等级）也必须显式豁免走 V2
    r_assist2 = sr.detect_smart_route('残疾人辅具发放明细.xlsx', {
        'workbook_group': '残疾人辅具发放明细',
        'sheets': [{'tables': [{'fields': [{'display_name': '残疾证号'}, {'display_name': '残疾类别'}, {'display_name': '残疾等级'}]}]}],
    })
    assert r_assist2['kind'] == 'softtable_v2' and r_assist2['recommended_module'] == 'civil'

    # 高龄补贴明细 -> Patch 167 已升格为物理表 elder_subsidy
    r_age = sr.detect_smart_route('2026年高龄补贴明细 (3)(1).xlsx', {
        'workbook_group': '2026年高龄补贴明细',
        'sheets': [{'tables': [{'fields': [{'display_name': '姓名'}, {'display_name': '补贴总额'}, {'display_name': '补贴月份'}]}]}],
    })
    assert r_age['kind'] == 'physical_table' and r_age['target_key'] == 'elder_subsidy'
