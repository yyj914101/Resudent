# -*- coding: utf-8 -*-
"""186 回归测试（patch_186a UI 热修套打，按仓规以任务号命名）：居民详情拆包、角色弹窗内滚动、
1024 窄屏页头/软表表单、图标按钮可访问名、同步 alert 清零、巡检探针降噪。

与 186A 外发补丁的差异（套打后真模型复核，隔离实例 + 浏览器 A/B 实证）：
- 补丁自带测试 tests/test_patch186a_ui_hotfix.py 改名 test_186。
- B7 补丁口径只清 window.alert(；static/js 还有 24 处裸 alert(（8 处无条件）同根因一并清，守卫正则同步覆盖。
- 作废批次失败：页面自己弹 toast 后没置 xhr.__handled，全局 ajaxError 再弹一条（实测两条）。
- 多 Sheet 建表回执读不存在的 message（端点走 json_response，字段是 msg），失败原因被兜底文案吞掉。
- 居民详情加载失败分支同样读 message。
- 角色弹窗 max-height 用 100vh - 3rem，比 BS 对话块可用高度（100vh - 2×--bs-modal-margin）多 8px，
  视口高 < 505px 时遮罩层多出 8px 滚动。
- 巡检探针：补丁「表头取末行」在 rowspan 表头（报表统计表）会按索引错配 → 改为按列位占位取叶子表头；
  「关闭钮重叠」不计裁剪祖先 → 权限表被滚动容器裁掉的部分误报 11 条，改为可见矩形求交。
"""
import os
import re
from datetime import date

APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
ALERT_RE = r'(?<![\w$.])(?:window\.)?alert\s*\('


def _read(rel_path):
    with open(os.path.join(APP_ROOT, rel_path), 'r', encoding='utf-8') as f:
        return f.read()


def _js_files():
    out = []
    for root, _, files in os.walk(os.path.join(APP_ROOT, 'static', 'js')):
        for fn in files:
            rel = os.path.relpath(os.path.join(root, fn), APP_ROOT).replace(os.sep, '/')
            if fn.endswith('.js') and 'vendor' not in rel and 'lib/' not in rel:
                out.append(rel)
    return sorted(out)


def _make_client(app, username='t186_admin'):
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
        sess['csrf_token'] = 'tok-186'
    return client


def _isolated_app(isolated_app_factory):
    """隔离应用 + 已解锁密钥。config 的首次 import 须在进隔离工厂前完成（见 test_185b 夹具注释）。"""
    import config  # noqa: F401
    from utils.crypto import key_holder, generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('t186-test', salt=generate_salt())
    return isolated_app_factory()


# ── B5：居民详情弹窗拆包 ─────────────────────────────────────────────────

def test_b5_detail_api_returns_detail_and_members(isolated_app_factory):
    """/resident/api/detail/<id> 外层没有 id：把整包当 detail 传入就是「详情全是 -」的根因。"""
    app = _isolated_app(isolated_app_factory)
    from models import db, Resident
    with app.app_context():
        head = Resident(name='甲', household_code='H186', household_name='甲', relationship='户主本人',
                        birth_date=date(1960, 1, 1), village_group='一组')
        wife = Resident(name='乙', household_code='H186', household_name='甲', relationship='配偶')
        lone = Resident(name='丙', household_code='H999', relationship='户主本人')
        db.session.add_all([head, wife, lone])
        db.session.commit()
        head_id, lone_id = head.id, lone.id
    client = _make_client(app)
    j = client.get('/resident/api/detail/%d' % head_id).get_json()
    assert j['success']
    assert j['data']['detail']['id'] == head_id and j['data']['detail']['name'] == '甲'
    assert sorted(m['name'] for m in j['data']['members']) == ['乙', '甲']
    assert 'id' not in j['data'] and 'name' not in j['data']
    j2 = client.get('/resident/api/detail/%d' % lone_id).get_json()
    assert [m['name'] for m in j2['data']['members']] == ['丙']
    assert 'msg' in client.get('/resident/api/detail/999999').get_json()   # 失败分支字段是 msg


def test_b5_every_detail_modal_caller_unpacks_payload():
    for rel in _js_files():
        hits = re.findall(r'renderDetailModal\(\s*[\w.]+\.data\s*\)', _read(rel))
        assert not hits, '%s 仍把 {detail, members} 整包当 detail 传入: %s' % (rel, hits)
    list_js = _read('static/js/pages/resident_list.js')
    assert 'window.renderDetailModal(payload.detail, payload.members || [])' in list_js
    assert "esc((res && res.msg) || '加载失败')" in list_js   # 原读不存在的 message，失败原因永远显示「加载失败」
    modal_js = _read('static/js/pages/resident_detail_modal.js')
    assert "if (!members && detail && typeof detail === 'object' && detail.detail)" in modal_js   # 兼容旧调用形态
    assert 'detail = detail.detail;' in modal_js


# ── 角色弹窗：头尾固定、正文内滚动 ─────────────────────────────────────────

def test_role_modal_flex_scroll():
    css = _read('static/css/components.css')
    assert '.sc-modal--flex-scroll {' in css
    assert 'max-height: calc(100vh - var(--bs-modal-margin, 1.75rem) * 2);' in css   # 与 BS 对话块上下外边距对齐
    assert '.sc-modal--flex-scroll .sc-modal__body {' in css
    assert 'overflow-y: auto;' in css
    tpl = _read('templates/role_mgmt/list.html')
    assert 'sc-modal sc-modal--lg sc-modal--flex-scroll' in tpl
    assert 'id="permissionsContainer"' in tpl
    assert '46vh' in tpl  # 192I：一键勾选/分组预设后权限区增高


# ── 1024 窄屏：软表表单 / 公示、安全页头 ───────────────────────────────────

def test_1024_layout_fixes_linkage_notice_safety():
    linkage_css = _read('static/css/pages/settings_linkage.css')
    assert '.sl-soft-form .sc-field {' in linkage_css
    assert 'min-width: 0;' in linkage_css
    assert '@media (max-width: 1280px)' in linkage_css
    assert 'repeat(3, minmax(0, 1fr))' in linkage_css

    notice_tpl = _read('templates/notice/list.html')
    assert '.notice-head-side .sc-btn { white-space: nowrap; flex-shrink: 0; }' in notice_tpl

    # 188A：安全页内联 <style> 已外移到 static/css/pages/safety_archive.css
    safety_css = _read('static/css/pages/safety_archive.css')
    assert '.safety-head-side .sc-btn { white-space: nowrap; flex-shrink: 0; }' in safety_css


# ── B4：图标按钮可访问名 ───────────────────────────────────────────────────

def test_b4_unlabeled_icon_buttons_fixed():
    crud_js = _read('static/js/crud.js')
    assert 'aria-label="\' + escAttr(ariaLabel)' in crud_js
    assert 'title="\' + escAttr(ariaLabel)' in crud_js

    care_js = _read('static/js/pages/care_target_list.js')
    assert 'btn-del" rid="\' + x.id + \'" title="删除" aria-label="删除"' in care_js
    assert 'title="服务事项" aria-label="服务事项"' in care_js

    dibao_js = _read('static/js/pages/dibao_list.js')
    assert 'title="删除" aria-label="删除" onclick="event.stopPropagation();del(' in dibao_js

    san_js = _read('static/js/pages/sanitation.js')
    assert 'title="删除" aria-label="删除" onclick="event.stopPropagation();delCleaner(' in san_js
    assert 'title="删除" aria-label="删除" onclick="event.stopPropagation();delBin(' in san_js


def test_b4_row_action_icon_buttons_have_accessible_name():
    """crud 行内操作：凡只渲染图标的按钮，aria-label 必须来自 title/label/动作名，且经属性转义。"""
    crud_js = _read('static/js/crud.js')
    m = re.search(r'function renderActions\(key\) \{(.*?)\n        \}', crud_js, re.S)
    assert m, 'crud.js 找不到 renderActions'
    body = m.group(1)
    assert "var ariaLabel = a.title || a.label ||" in body
    assert "+ ' title=\"' + escAttr(ariaLabel) + '\" aria-label=\"' + escAttr(ariaLabel) + '\"'" in body


# ── B7：同步阻塞弹窗清零 ───────────────────────────────────────────────────

def test_b7_zero_blocking_alert_in_static_js():
    hits = []
    for rel in _js_files():
        for idx, line in enumerate(_read(rel).splitlines(), 1):
            if re.search(ALERT_RE, line):
                hits.append('%s:%d: %s' % (rel, idx, line.strip()))
    assert hits == [], '仍有阻塞弹窗 alert( 残留: %s' % hits


def test_void_batch_failure_shows_single_toast():
    src = _read('static/js/pages/import_batches.js')
    m = re.search(r"\+ '/void'.*?error:\s*function\s*\(xhr\)\s*\{(.*?)\}", src, re.S)
    assert m, 'import_batches.js 找不到作废请求的 error 回调'
    assert 'showToast(' in m.group(1)
    assert 'xhr.__handled = true' in m.group(1)   # 已就地提示，须跳过全局 ajaxError 兜底（否则弹两条）


def test_multi_sheet_create_toast_reads_msg_field(isolated_app_factory):
    app = _isolated_app(isolated_app_factory)
    client = _make_client(app)
    j = client.post('/safety/api/table/create-multi',
                    json={'token': 'not-a-token', 'parent_id': 0, 'base_name': 'x'}).get_json()
    assert j['success'] is False
    assert j.get('msg') and 'message' not in j   # 回执字段是 msg
    src = _read('static/js/pages/safety_archive.js')
    m = re.search(r"url: '/safety/api/table/create-multi'.*?\.always\(", src, re.S)
    assert m, 'safety_archive.js 找不到多 Sheet 建表请求'
    assert '(resp && resp.msg)' in m.group(0) and 'resp.message' not in m.group(0)
    assert "setTimeout(function () { window.location.reload(); }, 600);" in m.group(0)   # 留出提示展示时间


# ── 巡检探针降噪 ───────────────────────────────────────────────────────────

def test_ui_walk_186_probe_noise_fixes():
    walk_py = _read('scripts/checks/ui_walk_186.py')
    compile(walk_py, 'ui_walk_186.py', 'exec')   # 巡检脚本不进 import 链，单独钉语法
    assert "!el.closest('.driver-popover')" in walk_py                 # 引导气泡内按钮不参与重叠
    assert 'const headGrid = [];' in walk_py                            # 表头按列位占位取叶子
    assert 'const lastHeadRow = headGrid.length ? headGrid.length - 1 : -1;' in walk_py
    assert '(c.colSpan || 1) === 1' in walk_py
    assert 'if (!th) continue;' in walk_py or 'if (!ths[i]) continue;' in walk_py   # 分组表头列位不比对（186C 后= cellIndex Map 缺叶子跳过）
    assert 'const isCreateOrImport' in walk_py                          # 新增/导入空表单不判填充率
    assert '(mroot, triggerText) => {' in walk_py
    assert 'const valEls = isCreateOrImport ? [] :' in walk_py
    assert "' return f(roots[roots.length - 1], trig); }'" in walk_py
    assert 'const clipRect = (el) => {' in walk_py                      # 关闭钮重叠按可见矩形
    assert 'const rc = clipRect(c);' in walk_py and 'const ro = clipRect(o);' in walk_py
    assert ALERT_RE in walk_py                                           # 静态体检同步覆盖裸 alert(


def test_ui_walk_186_static_audit_regex_covers_bare_and_window_alert():
    assert re.search(ALERT_RE, 'alert(msg)')
    assert re.search(ALERT_RE, 'window.alert(msg)')
    assert re.search(ALERT_RE, "else alert('请选择');")
    assert not re.search(ALERT_RE, 'showAlert(msg)')
    assert not re.search(ALERT_RE, '$alert(msg)')
    assert not re.search(ALERT_RE, 'this.alert(msg)')
