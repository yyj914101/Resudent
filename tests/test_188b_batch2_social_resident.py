# -*- coding: utf-8 -*-
"""188B 第 2 批回归测试：医保 14 列 + 养老保险/农保 17 列解耦 + 居民查询 21 列生产字段前端切换。"""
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
        key_holder.initialize('p188b-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t188b.db'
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


class TestMedical14ColumnSwitch:
    def test_template_has_quick_type_segment_without_breaking_guards(self):
        html = _read('templates/medical_insurance/list.html')
        assert 'id="miTypeSeg"' in html
        assert 'data-type="resident"' in html
        assert 'data-type="employee"' in html
        assert 'data-type="other"' in html
        assert 'insuranceTabs' not in html
        assert 'sc-chip nav-link' not in html

    def test_js_exposes_14_production_columns_and_page_size_15(self):
        js = _read('static/js/pages/medical_insurance.js')
        for key in (
            'village_group', 'name', 'id_card', 'gender', 'contact_phone',
            'payment_year', 'household_property', 'is_paid', 'insurance_status',
            'retire_type', 'insurance_type', 'is_local_hukou', 'address', 'remark',
        ):
            assert f"'{key}'" in js, f'medical_insurance.js 缺失字段 {key}'
        assert 'defaultVisibleLabels' in js
        assert '每页 15 条' in js
        assert '每页 20 条' not in js
        assert 'syncTypeSegUI' in js


class TestMedicalBranchFilter:
    def test_stats_returns_branch_counts_and_none_person(self, tmp_path, monkeypatch):
        app, client = _make_client(tmp_path, monkeypatch)
        year = 2027
        for name, itype, status in (
            ('居民甲', 'resident', '正常参保'),
            ('职工乙', 'employee', '正常参保'),
            ('外地丙', 'other', '暂停参保'),
            ('无此人丁', 'resident', '医保系统无此人'),
        ):
            resp = client.post('/medical-insurance/api/save', data={
                'name': name, 'id_card': '51132419800101123' + str(len(name)),
                'gender': '男', 'village_group': '1组', 'payment_year': year,
                'insurance_type': itype, 'insurance_status': status, 'is_paid': '否',
            })
            assert resp.get_json()['success'] is True, resp.get_json()

        # 农保记录直接建模型：医保端点按设计拒绝 rural_pension（回落居民）
        from models import MedicalInsurance, db
        with app.app_context():
            db.session.add(MedicalInsurance(
                name='农保戊', payment_year=year, insurance_type='rural_pension',
                insurance_status='正常参保', is_paid='否', gender='男', village_group='1组',
            ))
            db.session.commit()

        stats = client.get(f'/medical-insurance/api/stats?payment_year={year}').get_json()['data']
        assert stats['total'] == 4, stats          # 农保不计入医保分流
        assert stats['by_type'] == {'resident': 2, 'employee': 1, 'other': 1}, stats
        assert stats['none_person'] == 1, stats

        # 「无此人」分流按参保状态真实过滤；险种分流按 insurance_type 过滤
        none_rows = client.get(
            f'/medical-insurance/api/list?payment_year={year}&insurance_status=医保系统无此人'
        ).get_json()
        assert [r['name'] for r in none_rows['data']] == ['无此人丁']
        assert none_rows['total'] == 1
        resident_rows = client.get(
            f'/medical-insurance/api/list?payment_year={year}&insurance_type=resident'
        ).get_json()
        assert sorted(r['name'] for r in resident_rows['data']) == ['居民甲', '无此人丁']
        assert resident_rows['total'] == 2

    def test_template_wires_none_branch_to_hidden_status_filter(self):
        html = _read('templates/medical_insurance/list.html')
        js = _read('static/js/pages/medical_insurance.js')
        assert 'name="insurance_status" id="miStatusFilter"' in html
        assert 'var currentBranch' in js
        assert 'MI_NONE_STATUS' in js
        assert 'function isNoneBranch() { return currentBranch === \'none\'; }' in js


class TestMedicalExtDataFilter:
    """188B 遗留：ext_data 内 is_local_hukou / retire_type 的精确等值筛选。"""

    def _seed(self, client, year=2027):
        rows = (
            ('本地失地甲', '511324198001011231', '是', '失地农民'),
            ('本地正常乙', '511324198001011232', '是', '正常退休'),
            ('外地失地丙', '511324198001011233', '否', '失地农民'),
        )
        for name, id_card, local, retire in rows:
            resp = client.post('/medical-insurance/api/save', data={
                'name': name, 'id_card': id_card, 'gender': '男',
                'village_group': '1组', 'payment_year': year,
                'insurance_type': 'resident', 'insurance_status': '正常参保',
                'is_paid': '否', 'is_local_hukou': local, 'retire_type': retire,
            })
            assert resp.get_json()['success'] is True, resp.get_json()

    def test_query_uses_json_extract_not_like(self):
        src = _read('routes/medical_insurance.py')
        assert "func.json_extract(MedicalInsurance.ext_data" in src
        assert 'is_local_hukou' in src and 'retire_type' in src
        assert "_ext_eq('is_local_hukou'" in src
        assert "_ext_eq('retire_type'" in src
        assert "LIKE '%\\\"is_local_hukou" not in src

    def test_filters_are_exact_match_on_ext_data(self, tmp_path, monkeypatch):
        _, client = _make_client(tmp_path, monkeypatch)
        self._seed(client)
        base = '/medical-insurance/api/list?payment_year=2027'

        local_yes = client.get(base + '&is_local_hukou=是').get_json()
        assert sorted(r['name'] for r in local_yes['data']) == ['本地失地甲', '本地正常乙']
        local_no = client.get(base + '&is_local_hukou=否').get_json()
        assert [r['name'] for r in local_no['data']] == ['外地失地丙']

        lost_land = client.get(base + '&retire_type=失地农民').get_json()
        assert sorted(r['name'] for r in lost_land['data']) == ['外地失地丙', '本地失地甲']
        normal = client.get(base + '&retire_type=正常退休').get_json()
        assert [r['name'] for r in normal['data']] == ['本地正常乙']

        # 组合筛选 + 非精确子串不命中（证明不是 LIKE 模糊匹配）
        combo = client.get(base + '&is_local_hukou=是&retire_type=失地农民').get_json()
        assert [r['name'] for r in combo['data']] == ['本地失地甲']
        partial = client.get(base + '&retire_type=失地').get_json()
        assert partial['total'] == 0

    def test_options_expose_distinct_ext_values_and_template_wires_them(self):
        html = _read('templates/medical_insurance/list.html')
        js = _read('static/js/pages/medical_insurance.js')
        assert 'name="is_local_hukou" id="searchLocalHukou"' in html
        assert 'name="retire_type" id="searchRetireType"' in html
        assert "fillSelect('#searchRetireType', options.retire_type_values" in js
        # 户籍下拉：模板固定本地/非本地，JS 追加历史非标准值（避免这些行筛不到）
        assert "options.local_hukou_values" in js and "v !== '是' && v !== '否'" in js

    def test_options_endpoint_returns_ext_values(self, tmp_path, monkeypatch):
        _, client = _make_client(tmp_path, monkeypatch)
        self._seed(client)
        data = client.get('/medical-insurance/api/options').get_json()['data']
        assert data['retire_type_values'] == ['失地农民', '正常退休']
        assert data['local_hukou_values'] == ['否', '是']


class TestPension17ColumnDecoupling:
    def test_template_and_js_decoupled_from_medical_payment_deduction(self):
        html = _read('templates/pension/ledger.html')
        js = _read('static/js/pages/pension_ledger.js')
        assert 'name="is_paid"' not in html
        assert '缴费与资助核减' not in js
        assert 'RP2_COND' not in js
        assert 'is_state_paid' not in js
        assert 'is_deductible' not in js
        assert '每页 20 条' not in js
        assert '每页 15 条' in js
        for key in (
            'village_group', 'name', 'id_card', 'gender', 'contact_phone',
            'person_type', 'benefit_cert_status', 'is_local_hukou',
            'hukou_address', 'address', 'health_status', 'cert_history', 'remark',
        ):
            assert f"'{key}'" in js, f'pension_ledger.js 缺失农保字段 {key}'
        assert 'defaultVisibleLabels' in js
        assert 'cert_year_' in js

    def test_pension_save_and_detail_roundtrip_cert_history(self, tmp_path, monkeypatch):
        _, client = _make_client(tmp_path, monkeypatch)
        resp = client.post('/pension/api/save', data={
            'name': '王农保',
            'id_card': '511324195501011234',
            'gender': '男',
            'village_group': '1组',
            'contact_phone': '13800138000',
            'person_type': '农保待遇领取人',
            'benefit_cert_status': '已认证',
            'is_local_hukou': '是',
            'hukou_address': '仪陇县日兴镇1组1号',
            'address': '仪陇县日兴镇1组1号',
            'health_status': '健康',
            'cert_year_2018': '认',
            'cert_year_2019': '认',
            'cert_year_2021': '微认',
            'cert_year_2022': '认',
            'remark': '生产口径测试',
        })
        body = resp.get_json()
        assert resp.status_code == 200 and body['success'] is True, body
        rid = body['data']['id']

        det = client.get(f'/pension/api/detail/{rid}').get_json()
        assert det['success'] is True
        d = det['data']
        assert d['person_type'] == '农保待遇领取人'
        assert d['is_local_hukou'] == '是'
        assert d['hukou_address'] == '仪陇县日兴镇1组1号'
        assert d['health_status'] == '健康'
        assert d['cert_history'] == {'2018': '认', '2019': '认', '2021': '微认', '2022': '认'}


class TestResident21ColumnSwitch:
    def test_template_and_js_expose_21_production_fields(self):
        html = _read('templates/resident/list.html')
        js = _read('static/js/pages/resident_list.js')
        modal_js = _read('static/js/pages/resident_detail_modal.js')

        assert '每页 15 条' in html
        assert '每页 20 条' not in html
        for col_label in ('户号', '户主姓名', '是否本地', '户属性', '身份细节', '死亡时间', '备注'):
            assert f'>{col_label}</th>' in html, f'resident/list.html 缺失表头 {col_label}'

        assert 'fixed: [0, 1, 22]' in js
        assert 'defaultVisibleLabels' in js
        assert 'r.household_code' in js and 'r.is_local' in js and 'r.identity_detail' in js

        for key in ('is_local', 'is_dibao', 'is_disabled', 'is_retired', 'is_party_member', 'identity_detail', 'death_time'):
            assert key in modal_js, f'resident_detail_modal.js 缺失字段 {key}'

    def test_resident_api_save_and_detail_roundtrip_production_fields(self, tmp_path, monkeypatch):
        _, client = _make_client(tmp_path, monkeypatch)
        resp = client.post('/resident/api/save', data={
            'name': '李生产',
            'id_card': '511324198002021234',
            'gender': '女',
            'village_group': '2组',
            'household_code': 'H8801',
            'household_name': '李生产',
            'relationship': '户主',
            'household_property': '低保户',
            'is_local': '是',
            'is_dibao': '是',
            'is_disabled': '否',
            'is_retired': '是',
            'is_party_member': '是',
            'identity_detail': '失地农民',
            'death_time': '',
            'remark': '21列验证',
        })
        body = resp.get_json()
        assert resp.status_code == 200 and body['success'] is True, body
        rid = body['data']['id']

        det = client.get(f'/resident/api/detail/{rid}').get_json()
        assert det['success'] is True
        d = det['data']['detail']
        assert d['household_code'] == 'H8801'
        assert d['is_local'] == '是'
        assert d['is_dibao'] == '是'
        assert d['is_disabled'] == '否'
        assert d['is_retired'] == '是'
        assert d['is_party_member'] == '是'
        assert d['identity_detail'] == '失地农民'
