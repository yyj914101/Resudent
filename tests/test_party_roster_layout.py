# -*- coding: utf-8 -*-
"""tests/test_party_roster_layout.py — 党员名册页布局与 api_summary 口径断言（176 同步升级）。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture()
def app(isolated_app_factory):
    return isolated_app_factory()


def _admin_client(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    return client


def _roster_html(app):
    resp = _admin_client(app).get('/party/')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _slice(html, start, end):
    i = html.index(start)
    j = html.index(end, i)
    return html[i:j]


class TestPartyRosterStructure:
    def test_header_kpi_rail_table_order(self, app):
        html = _roster_html(app)
        assert html.index('sc-page-head') < html.index('pm-kpi-grid') < html.index('pm-rail-bar') < html.index('party-list-card')

    def test_page_head_single_primary(self, app):
        html = _roster_html(app)
        head = _slice(html, '<header class="sc-page-head">', '</header>')
        assert '党员管理' in head
        assert head.count('sc-btn--primary') == 1
        assert 'id="btnAdd"' in head

    def test_six_kpi_cards_present(self, app):
        html = _roster_html(app)
        grid = _slice(html, '<section class="pm-kpi-grid"', '</section>')
        assert len(re.findall(r'class="pm-kpi-card[^"]*"', grid)) == 6
        for label in ('在册党员', '在家党员', '流动党员', '未纳入流入地管理', '退休党员', '已转出 / 自动识别'):
            assert label in grid

    def test_import_modal_drop_zone_and_template(self, app):
        html = _roster_html(app)
        imp = html[html.index('id="impModal"'):]
        for dom_id in ('impMode', 'impFile', 'impRes', 'impDrop', 'impStaged', 'impSubmit'):
            assert f'id="{dom_id}"' in imp
        assert '/party/api/template' in imp
        assert '下载标准导入模板' in imp
        assert 'value="append"' in imp and 'value="overwrite"' in imp

    def test_privacy_switch_present(self, app):
        html = _roster_html(app)
        assert 'id="pwPrivacySwitch"' in html
        assert 'aria-checked="true"' in html


def _seed_roster(app):
    from models import PartyMember, Resident, db
    with app.app_context():
        db.session.query(PartyMember).delete()
        db.session.query(Resident).delete()
        db.session.commit()
        db.session.add_all([
            PartyMember(name='正式甲', member_identity='正式党员', member_mobility='在家',
                        employment_status='退休', party_status='在册', branch='A支部'),
            PartyMember(name='正式乙', member_identity='正式党员', member_mobility='在家',
                        employment_status='在职', party_status='在册', branch='B支部'),
            PartyMember(name='预备丙', member_identity='预备党员', member_mobility='在家',
                        party_status='在册', branch=''),
            PartyMember(name='流动丁', member_identity='', member_mobility='流动',
                        managed_by_inflow_org='否', party_status='在册', branch='A支部'),
            PartyMember(name='转出戊', member_identity='', member_mobility='',
                        party_status='已转出', branch='A支部'),
            Resident(name='自动己', politics_status='中共党员', id_card_hash='a' * 64),
        ])
        db.session.commit()


def _summary(app):
    resp = _admin_client(app).get('/party/api/summary')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'], body
    return body['data']


class TestPartySummaryBranchStats:
    def test_counts(self, app):
        _seed_roster(app)
        d = _summary(app)
        assert d['total_archived'] == 5
        assert d['on_roll'] == 4
        assert d['formal'] == 2
        assert d['probation'] == 1
        assert d['floating'] == 1
        assert d['retired'] == 1
        assert d['transferred'] == 1
        assert d['auto'] == 1
        assert d['home'] == 3
        assert d['unmanaged_floating'] == 1
        assert d['employed'] == 1

    def test_transferred_excluded_and_unassigned(self, app):
        _seed_roster(app)
        d = _summary(app)
        stats = {x['branch']: x['count'] for x in d['branch_stats']}
        assert stats['A支部'] == 2, '已转出人员不得计入支部人数'
        assert stats['B支部'] == 1
        assert stats['未分配党支部'] == 2, '空支部预备党员 + auto 居民应合并未分配'
        assert d['unassigned_branch'] == stats['未分配党支部']

    def test_sort_order(self, app):
        _seed_roster(app)
        d = _summary(app)
        expected = sorted(
            {'A支部': 2, 'B支部': 1, '未分配党支部': 2}.items(),
            key=lambda kv: (-kv[1], kv[0]))
        assert [(x['branch'], x['count']) for x in d['branch_stats']] == expected

    def test_formal_to_transferred_reduces_counts(self, app):
        from models import PartyMember, db
        _seed_roster(app)
        with app.app_context():
            m = PartyMember.query.filter_by(name='正式甲').first()
            m.member_identity = ''
            m.member_mobility = ''
            m.party_status = '已转出'
            db.session.commit()
        d = _summary(app)
        assert d['formal'] == 1
        assert d['on_roll'] == 3
        assert d['total_archived'] == 4
        stats = {x['branch']: x['count'] for x in d['branch_stats']}
        assert stats['A支部'] == 1
