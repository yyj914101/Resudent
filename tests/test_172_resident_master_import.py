# -*- coding: utf-8 -*-
"""tests/test_172_resident_master_import.py — 172 居民主档导入引擎适配回归单测（纯 Mock 数据）。

覆盖：
1. FIELD_CATALOG 31 项（187B +7 列扩展）与 CATALOG_VERSION 同步；
2. 模板模式无「户主姓名」列时，具备「户号 + 与户主关系」自动放行并按户主行回填户主姓名；
3. 「人员状态=已死亡」与「是否死亡=是」兜底置 status='deceased'，且「死亡时间」（含时分秒）写入 status_date；
4. 「是否本地=否（党员在册户籍不在）」映射 flow_status='流入'（保留原值在 ext_data），纳入首页活跃人口口径；
5. 「所在组」纯数字/小数/社（'1'/'2.0'/'3社'/'4组'）统一规范化为 '1组'/'2组'/'3组'/'4组'；
6. 「是否党员=是」在政治面貌为空时自动回填 '中共党员'；
7. 「是否低保户=是」/「户属性=低保户」派生单条 '低保户' ResidentTag（去重不重复生成）；
8. 「是否残疾=是」与「是否退休=是」仅留 ext_data，严禁生成 ResidentTag（零漂移）。
"""
import io
import json
import os
import sys
from datetime import date

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_valid_id_card(area='510104', birth='19800101', seq='001'):
    """构造带合法 GB 11643-1999 校验码的纯合成 18 位测试身份证号。"""
    body = f'{area}{birth}{seq}'
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check_map = '10X98765432'
    total = sum(int(ch) * w for ch, w in zip(body, weights))
    return body + check_map[total % 11]


@pytest.fixture
def app_ctx(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun.db')
    for k, v in {
        'SHUCUN_DB_PATH': db_path,
        'SHUCUN_TEMP_DIR': str(tmp_path / 'temp'),
        'SHUCUN_UPLOAD_DIR': str(tmp_path / 'uploads'),
        'SHUCUN_BACKUP_DIR': str(tmp_path / 'backups'),
        'SHUCUN_DATA_DIR': str(tmp_path / 'data'),
        'SHUCUN_LAN_AUTHORIZED': '1',
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(
        config.Config,
        'SQLALCHEMY_DATABASE_URI',
        f'sqlite:///{db_path}?check_same_thread=False',
    )
    from app import create_app
    from utils.crypto import key_holder

    app = create_app()
    app.config['TESTING'] = True
    if not key_holder.is_initialized:
        key_holder.initialize('test-passphrase-172', iterations=1000)
    with app.app_context():
        yield app


def test_catalog_version_and_value_helpers():
    from utils.import_engine import (
        FIELD_CATALOG,
        field_catalog_version,
        parse_date_value,
        apply_value_domain,
        _normalize_import_status_value,
    )

    assert len(FIELD_CATALOG) == 31
    assert field_catalog_version().startswith('v1-')

    # 死亡时间含时分秒解析
    assert parse_date_value('2025-08-29 00:00:00') == date(2025, 8, 29)
    assert parse_date_value('2025/08/29 12:30:00') == date(2025, 8, 29)
    assert parse_date_value('2025-08-29') == date(2025, 8, 29)

    # 人员状态含「已死亡」
    assert _normalize_import_status_value('已死亡') == 'deceased'
    assert _normalize_import_status_value('正常') == 'normal'

    # 所在组规范化
    assert apply_value_domain('village_group', '1') == '1组'
    assert apply_value_domain('village_group', '2.0') == '2组'
    assert apply_value_domain('village_group', '3社') == '3组'
    assert apply_value_domain('village_group', '4组') == '4组'
    assert apply_value_domain('village_group', '社区直属') == '社区直属'


def test_template_mode_end_to_end_master_adapt(app_ctx, tmp_path):
    from werkzeug.datastructures import FileStorage
    from models import Resident, ResidentTag, ImportBatch
    from utils.import_engine import (
        start_batch,
        read_import_file,
        apply_preset_mapping,
        load_mapping,
        validate_rows,
        run_import,
        TEMPLATE_REQUIRED_CODES,
    )
    from utils.resident_flow import FLOW_RESIDENT, FLOW_IN

    headers = [
        '户号', '姓名', '身份证号', '性别', '民族', '年龄', '与户主关系', '联系电话',
        '住址', '所在组', '是否本地', '户口类型', '人员状态', '是否低保户', '户属性',
        '是否残疾', '是否死亡', '是否退休', '是否党员', '身份详情', '死亡时间', '备注',
    ]

    id_head = _make_valid_id_card(birth='19600510', seq='101')
    id_spouse = _make_valid_id_card(birth='19620815', seq='102')
    id_inflow = _make_valid_id_card(birth='19780320', seq='201')
    id_dead = _make_valid_id_card(birth='19401105', seq='301')

    rows = [
        # 1. 户主：所在组='1'、低保户（双列同标不重复建标签）、残疾+退休（仅留 ext_data 不建标签）
        ['HH1001', '测试户主甲', id_head, '男', '汉族', 66, '户主', '13800001001',
         '测试街道1号', '1', '是', '城镇户口', '正常', '是', '低保户',
         '是', '否', '是', '否', '退休/残疾测试', '', '测试备注1'],
        # 2. 户内成员：无户主姓名列时自动回填「测试户主甲」；所在组='2.0' -> '2组'；仅是否低保户='是'
        ['HH1001', '测试配偶乙', id_spouse, '女', '汉族', 64, '配偶', '13800001002',
         '测试街道1号', '2.0', '是', '统一居民户口', '正常', '是', '',
         '否', '否', '是', '是', '', '', ''],
        # 3. 党员在册户籍不在 -> flow_status='流入'，政治面貌自动回填 '中共党员'，所在组='3社' -> '3组'
        ['HH1002', '测试党员丙', id_inflow, '男', '汉族', 48, '户主', '13800002001',
         '测试街道2号', '3社', '否（党员在册户籍不在）', '农村户口', '正常', '否', '',
         '否', '否', '否', '是', '流出支部测试', '', ''],
        # 4. 已死亡 + 死亡时间（带 00:00:00）+ 是否死亡='是' 兜底
        ['HH1003', '测试已故丁', id_dead, '男', '汉族', 85, '户主', '',
         '测试街道3号', '4', '是', '城镇户口', '已死亡', '否', '',
         '否', '是', '是', '否', '', '2025-08-29 00:00:00', ''],
    ]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    fs = FileStorage(
        stream=buf,
        filename='mock_resident_master_172.xlsx',
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    batch, err, was_dup = start_batch(fs, 1, 'template')
    assert err is None and not was_dup

    read_headers, read_rows = read_import_file(batch.source_path)
    preset = apply_preset_mapping(batch.batch_id, read_headers)
    assert preset['ok'] is True, f'无户主姓名列但有户号+与户主关系时应放行，实得: {preset}'
    assert preset['missing'] == []
    # 扩展列不应被丢入 extra，仅「年龄」属于未映射忽略列
    assert preset['extra'] == ['年龄']

    col_map = load_mapping(batch.batch_id)
    summary = validate_rows(
        batch.batch_id, read_headers, read_rows, col_map,
        required_codes=TEMPLATE_REQUIRED_CODES,
    )
    assert summary['fail'] == 0, f'校验不应有失败: {summary["errors"]}'
    assert summary['valid'] == 4

    run_import('test-task-172', batch.batch_id)

    done_batch = ImportBatch.query.filter_by(batch_id=batch.batch_id).first()
    assert done_batch.status == 'done'
    assert done_batch.success_rows == 4
    assert done_batch.fail_rows == 0

    r_head = Resident.query.filter_by(name='测试户主甲').first()
    r_spouse = Resident.query.filter_by(name='测试配偶乙').first()
    r_inflow = Resident.query.filter_by(name='测试党员丙').first()
    r_dead = Resident.query.filter_by(name='测试已故丁').first()

    # 户主姓名自动回填
    assert r_head.household_name == '测试户主甲'
    assert r_spouse.household_name == '测试户主甲'
    assert r_inflow.household_name == '测试党员丙'

    # 所在组规范化
    assert r_head.village_group == '1组'
    assert r_spouse.village_group == '2组'
    assert r_inflow.village_group == '3组'
    assert r_dead.village_group == '4组'

    # 是否本地='否（党员在册户籍不在）' -> 流入；其余默认常住
    assert r_head.flow_status == FLOW_RESIDENT
    assert r_inflow.flow_status == FLOW_IN
    # 187B：is_local 升正式列，值落列（ext_data 不再冗余保留）
    assert r_inflow.is_local == '否（党员在册户籍不在）'

    # 是否党员 -> 自动回填中共党员
    assert r_spouse.politics_status == '中共党员'
    assert r_inflow.politics_status == '中共党员'
    assert not r_head.politics_status

    # 已死亡 + 死亡时间写入 status_date
    assert r_dead.status == 'deceased'
    assert r_dead.status_date == date(2025, 8, 29)

    # 标签验证：低保户仅生成 1 条不重复；是否残疾/是否退休绝不生成 ResidentTag（零漂移）
    head_tags = [t.tag_code for t in ResidentTag.query.filter_by(resident_id=r_head.id).all()]
    spouse_tags = [t.tag_code for t in ResidentTag.query.filter_by(resident_id=r_spouse.id).all()]
    dead_tags = [t.tag_code for t in ResidentTag.query.filter_by(resident_id=r_dead.id).all()]
    assert head_tags == ['低保户']  # 户主行显式「户属性=低保户」仍派生标签（既有路径）
    # 187B：is_dibao='是'（无显式户属性）→ 回填列 household_property，不派生 ResidentTag
    assert r_spouse.is_dibao == '是' and r_spouse.household_property == '低保户'
    assert spouse_tags == []
    assert dead_tags == []

    # 187B：是否残疾/退休升正式列（is_disabled/is_retired），不再写 ext_data
    assert r_head.is_disabled == '是'
    assert r_head.is_retired == '是'


def test_template_mode_still_blocks_without_household_name_or_code(app_ctx):
    from models import ImportBatch, db
    from utils.import_engine import apply_preset_mapping

    batch = ImportBatch(batch_id='b_block_172', source_file='t.xlsx', source_path='t.xlsx',
                        source_hash='h172', mode='template', status='pending')
    db.session.add(batch)
    db.session.commit()

    # 既没有户主姓名，也没有户号 -> 必须继续阻断
    res = apply_preset_mapping('b_block_172', ['姓名', '身份证号', '与户主关系'])
    assert res['ok'] is False
    assert 'household_name' in res['missing']
