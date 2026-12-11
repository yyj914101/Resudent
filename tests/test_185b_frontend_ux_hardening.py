# -*- coding: utf-8 -*-
"""185b 回归测试（patch_185b 套打，按仓规以任务号命名）：应急页非阻塞提示、自定义导入向导加载态与 423 解锁引导、
公示未保存守卫、民兵导入在册人数口径。

与 185B 外发补丁的差异（套打后真模型复核，内嵌浏览器实证）：
- 补丁自带测试的民兵用例只改了库地址、没隔离密钥/上传/备份目录（本仓全量下会把密钥写到应用根的开发目录）
  → 改用 isolated_app_factory。
- 真实页面实证揪出 4 处补丁未覆盖/无效的点，回归钉在这里：
  ① 锁定态下向导第一步「上传名单」的 423 没有解锁链接、「上传中…」也不撤（补丁只给映射/校验/执行加了链接）
  ② 应急页导入、居民新增页批量导入被 423 拦下后弹两条相同提示（页面自己的 + 全局 ajaxError 兜底）
  ③ 公示页模板未保存高亮用 btn-warning，叠在 sc-btn--primary 上不生效（实测底色纹丝不动）
  ④ 公示页记录模式自动保存：落库目标取「触发时」的当前记录，600ms 内切换记录就把内容存错地方、原记录丢改动；
     保存回填整表重绘还会让正在输入的格子失焦；同族还有三处同根因（防抖还没触发）的漏洞——
     离开页面改动丢失、导出/发布拿到的是改动前的旧表
  ⑤ 发布/撤回后状态胶囊与按钮不刷新（原先要等下一次重绘才变）
  ⑥ 跳过整表重绘后合计行停在旧值（合计原先只在整表重绘里算）→ 合计行抽成独立函数、单独刷新
"""
import io
import os

import openpyxl
import pytest

APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


def _read(rel_path):
    with open(os.path.join(APP_ROOT, rel_path), 'r', encoding='utf-8') as f:
        return f.read()


def _make_client(app, username='t185b_admin'):
    from models import db, User
    with app.app_context():
        user = User(username=username, password_hash='x', role_id=1, is_active=True)
        db.session.add(user)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = username
        sess['csrf_token'] = 'tok-185b'
    return client


@pytest.fixture()
def ctx(isolated_app_factory):
    """隔离应用（临时库 + 隔离的数据/上传/备份目录）+ 已解锁密钥 + 超管登录态。"""
    import config  # noqa: F401
    # 先在常规环境下完成 config 的首次 import：它的路径常量在 import 那一刻按环境变量固化，
    # 若首次 import 发生在隔离工厂内部（环境变量已指向临时目录），测试结束后 monkeypatch「恢复」的
    # 就是那组临时路径，后续裸 create_app() 的存量用例会绑到本用例的残留库上（实测连带 test_158 误红）。
    from utils.crypto import key_holder, generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('t185b-test', salt=generate_salt())
    app = isolated_app_factory()
    return app, _make_client(app)


def _lock(monkeypatch):
    from utils.crypto import key_holder
    monkeypatch.setattr(type(key_holder), 'is_initialized', property(lambda self: False))


def _post_file(client, url, raw, filename='t185b.xlsx', **form):
    data = {'file': (io.BytesIO(raw), filename)}
    for k, v in form.items():
        data[k] = v
    return client.post(url, data=data, content_type='multipart/form-data')


def _militia_bytes():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['序号', '姓名', '职务', '政治面貌', '联系电话'])
    ws.append([1, '张三', '班长', '中共党员', '13800000001'])
    ws.append([2, '李四', '队员', '群众', '13800000002'])
    ws.append([3, '张三', '排长', '中共党员', '13800000001'])   # 同表重名 → 更新，不新增
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ══════════════════════════════ 民兵导入在册人数口径 ══════════════════════════════

def test_01_militia_import_reports_active_total(ctx):
    """回执报「新增/更新/当前在册」，在册数与页面计数同口径；原口径「共 N 人」把更新数也加进去。"""
    app, c = ctx
    from models import db
    from models.organization import OrganizationMember
    raw = _militia_bytes()
    with app.app_context():
        # 预置一名已不在册的同类型成员：不计入「当前在册」
        db.session.add(OrganizationMember(org_type='普通民兵', serial_no='99', name='王五',
                                          position='队员', politics_status='群众', is_current=False))
        db.session.commit()

    resp = _post_file(c, '/organization/api/import-militia', raw, org_type='普通民兵')
    body = resp.get_json()
    assert resp.status_code == 200 and body['success'] is True, body
    assert {k: body['data'][k] for k in ('imported', 'updated', 'total', 'active_total', 'org_type')} == {
        'imported': 2, 'updated': 1, 'total': 2, 'active_total': 2, 'org_type': '普通民兵'}
    assert '新增 2 人，更新 1 条' in body['msg'] and '当前在册共 2 人' in body['msg']
    assert '共 3 人' not in body['msg']            # 原回执「共 3 人（新增 2，更新 1）」与页面「共 2 人」对不上
    with app.app_context():
        assert OrganizationMember.query.filter_by(org_type='普通民兵', is_current=True).count() == 2

    # 重复导入：新增 0、更新 3，在册仍是 2
    resp = _post_file(c, '/organization/api/import-militia', raw, org_type='普通民兵')
    body = resp.get_json()
    assert body['success'] is True
    assert (body['data']['imported'], body['data']['updated'], body['data']['total']) == (0, 3, 2)
    assert '当前在册共 2 人' in body['msg']


# ══════════════════════════════ 锁定态 423 契约 ══════════════════════════════

def test_02_locked_import_endpoints_423_with_unlock_url(ctx, monkeypatch):
    """前端取 msg / code / unlock_url 渲染解锁指引——三处在锁定态都按同一契约回。"""
    app, c = ctx
    _lock(monkeypatch)
    for url, form in (('/organization/api/import-militia', {'org_type': '普通民兵'}),
                      ('/import/upload', {}),
                      ('/resident/api/import', {'mode': 'append'})):
        resp = _post_file(c, url, b'PK\x03\x04-not-a-real-workbook', **form)
        body = resp.get_json()
        assert resp.status_code == 423, (url, resp.status_code)
        assert body['success'] is False and body['code'] == 'CRYPTO_LOCKED'
        assert body['unlock_url'] == '/auth/unlock' and '解锁' in body['msg']


# ══════════════════════════════ 前端契约 ══════════════════════════════

def test_03_safety_emergency_non_blocking_and_single_notice():
    src = _read('static/js/pages/safety_emergency.js')
    assert 'window.alert(' not in src                      # 阻塞弹窗会让页面失去响应
    assert 'function notify(' in src and 'function respMsg(' in src
    assert 'resp.msg || resp.message' in src               # 后端回执字段是 msg（原代码读不存在的 message）
    # 导入失败（含 423 解锁指引）已就地提示 → 须标记 __handled，否则全局兜底再弹一条
    fail_block = src[src.index("urlMap[currentImportTarget]"):src.index("if (window.initModuleWordDocs)")]
    assert 'xhr.__handled = true;' in fail_block


def test_04_import_wizard_loading_state_and_423_guidance():
    src = _read('static/js/import_wizard.js')
    assert 'function parseResp(' in src and 'r.json().then(' in src          # 非 2xx 也解析 JSON 体
    assert 'function alertMsg(type, text, unlockUrl)' in src and '前往解锁' in src
    assert 'scrollIntoView(' in src and '正在核对列名…' in src and '保存并校验中…' in src
    # 映射没载入前「保存映射」置灰（列表里没有下拉，否则会提交空映射）
    load_block = src[src.index('function loadMapping('):src.index('// 036 F2：方案列表')]
    assert 'saveBtn.disabled = true' in load_block and 'saveBtn.disabled = false' in load_block
    # 上传步是锁定态下遇到的第一个 423：同样带解锁链接，并撤掉「上传中…」
    upload_block = src[src.index("$('btn-upload').addEventListener"):src.index("$('btn-save-mapping').addEventListener")]
    assert "alertMsg('error', res.msg, res.unlock_url)" in upload_block
    assert upload_block.count("$('upload-msg').textContent = ''") >= 2      # 失败分支 + 网络异常分支
    # 执行/校验/保存映射三处错误回调透传 unlock_url
    assert src.count('res && res.unlock_url') >= 3
    # 完成摘要：引擎回的是「导入完成：{json}」，须拆成可读句式
    assert 'function progressSummary(' in src and "alertMsg('ok', progressSummary(d.result_summary))" in src


def test_05_resident_add_surfaces_crypto_locked_423_once():
    src = _read('static/js/pages/resident_add.js')
    assert 'error: function(xhr)' in src and 'xhr.responseJSON' in src
    assert "body.code === 'CRYPTO_LOCKED'" in src and 'body.unlock_url' in src and '前往解锁' in src
    assert 'xhr.__handled = true;' in src                 # 已在结果区就地显示，不再触发全局兜底 toast


def test_06_notice_unsaved_guard_and_target_safe_autosave():
    src = _read('static/js/pages/notice_list.js')
    assert 'window.alert(' not in src                     # toast 兜底不再用阻塞 alert
    assert 'var tplDirty = false;' in src and 'function setTplDirty(' in src
    assert "state.mode === 'template' && tplDirty" in src and '保存模板' in src
    # 未保存高亮须是设计系统的警示描边：btn-warning 叠在 sc-btn--primary 上不生效
    assert "toggleClass('sc-btn--warning', tplDirty)" in src
    assert "toggleClass('btn-warning'" not in src

    # 自动保存：落库目标在排定时器时定格（防抖 600ms 内可能已切记录/切模式/离开页面）
    assert 'var pendingSave = null;' in src
    sched = src[src.index('function scheduleAutosave('):src.index('// opts.beacon：')]
    assert 'recId: state.rec.id,' in sched and 'snapTable: readTable()' in sched
    run = src[src.index('function runPendingSave(opts)'):src.index('// 导出/发布走服务端读库')]
    assert "var stillHere = state.mode === 'record' && state.rec && state.rec.id === job.recId;" in run
    assert "ajax(url, { type: 'POST', contentType: 'application/json', data: payload })" in run
    assert 'table_data: stillHere ? readTable() : job.snapTable' in run
    assert 'if (!state.rec || state.rec.id !== job.recId) return;' in run      # 已切到别的记录：只落库，不回填
    assert 'if (!saveTimer && !isEditingSheet())' in run                       # 正在编辑不重绘
    assert 'function isEditingSheet(' in src
    # 跳过整表重绘时合计行必须单独刷新——合计原先只在整表重绘里算，否则「改一格点进下一格」后合计停在旧值
    assert 'renderSums(readTable());' in run
    assert 'function sumFooterHtml(cols, rows)' in src and 'function renderSums(data)' in src
    table = src[src.index('function renderTable(data, opts)'):src.index('// 合计行（记录模式）')]
    assert 'html += sumFooterHtml(cols, rows);' in table and '<tfoot>' not in table   # 合计行只在一处生成
    assert "toast((res && res.msg) || '自动保存失败', 'danger');" in run         # 保存失败不能悄无声息
    # 触发时才读当前记录的原写法只剩「更正年月」——那是用户当场操作，目标就是屏幕上的记录
    assert src.count("'/api/record/update/' + state.rec.id") == 1
    assert "'/api/record/update/' + state.rec.id" in src[src.index("$('#btnApplyPeriod').on('click'"):src.index('// ── 记录列表与生成')]

    # 同族补洞：防抖还没触发就离开页面 / 导出 / 发布
    assert "new Blob([payload], { type: 'application/json' })" in run          # sendBeacon 带不了自定义头 → JSON 体走 CSRF 的 JSON 豁免
    hide = src[src.index("$(window).on('pagehide'"):src.index("$(document).on('change', '#noticeTable .cell-in")]
    assert 'clearTimeout(saveTimer);' in hide and 'runPendingSave({ beacon: true });' in hide
    assert 'function flushPendingSave(done)' in src and 'runPendingSave({ done: done });' in src
    export_block = src[src.index("$('#btnExportRec').on('click'"):src.index("$('#btnPrintRec').on('click'")]
    assert 'flushPendingSave(function (ok) {' in export_block and 'if (ok) window.location.href = exportUrl;' in export_block
    assert "window.location.href = BASE + '/api/record/export/' + state.rec.id" not in src   # 原写法：不等保存直接导出旧表
    pub_block = src[src.index("$('#btnPubRec').on('click'"):src.index("$('#btnWithdraw').on('click'")]
    assert 'flushPendingSave(function (ok) {' in pub_block and 'if (!ok) return;' in pub_block
    # 发布/撤回后当场刷新状态胶囊与按钮
    assert pub_block[pub_block.index("toast('已发布，居民端同步可见');"):].count('updateChrome();') == 1
    wd_block = src[src.index("$('#btnWithdraw').on('click'"):src.index("$('#btnDelRec').on('click'")]
    assert 'updateChrome();' in wd_block


def test_07_record_update_json_body_passes_csrf_for_lan_client(ctx, monkeypatch):
    """离开前补存走 sendBeacon（带不了自定义头）：JSON 体须被 CSRF 放行——局域网客户端也能存；表单仍受保护。"""
    import json
    app, c = ctx
    # 非回环请求先过「局域网授权」与「设备准入」两道门，这里只验 CSRF 口径 → 授权置 1、设备准入关
    monkeypatch.setenv('SHUCUN_LAN_AUTHORIZED', '1')
    monkeypatch.setenv('SHUCUN_DEVICE_ADMISSION', '0')
    from models import db
    from models.notice import NoticeTemplate, NoticeRecord
    with app.app_context():
        tpl = NoticeTemplate(name='低保公示模板', notice_type='dibao', title='低保公示')
        db.session.add(tpl)
        db.session.commit()
        db.session.add(NoticeRecord(template_id=tpl.id, notice_type='dibao', period='2026-12', title='低保公示'))
        db.session.commit()
        rid = NoticeRecord.query.one().id

    lan = {'REMOTE_ADDR': '192.168.1.20'}                 # 非回环：CSRF 校验生效
    resp = c.post(f'/notice/api/record/update/{rid}', data={'title': '无令牌的表单'}, environ_base=lan)
    assert resp.status_code == 400 and 'CSRF' in resp.get_data(as_text=True)

    table = {'columns': [{'key': 'name', 'label': '户主姓名', 'width': 120}], 'rows': [['张甲']]}
    resp = c.post(f'/notice/api/record/update/{rid}',
                  json={'title': '离开前补存', 'table_data': table}, environ_base=lan)
    body = resp.get_json()
    assert resp.status_code == 200 and body['success'] is True, body
    with app.app_context():
        rec = NoticeRecord.query.get(rid)
        assert rec.title == '离开前补存'
        assert json.loads(rec.table_data)['rows'][0][0] == '张甲'
