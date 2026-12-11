/* ==========================================================================
 * word_workbench.js — Patch 183 Word 通用引擎「纯 API 底座 + 原地全屏抽屉工作台」
 * 全站 8 个业务模块共用单一渲染内核，彻底取消跨模块跳入【民政对象管理-报表审批】。
 * ========================================================================== */
(function (global) {
    'use strict';

    var BASE = '/word-form';
    var MODULE_LABELS = {
        party: '党建工作 · 党务活动',
        civilization: '党建工作 · 文明实践站',
        election: '党建工作 · 选举管理',
        emergency: '社区治理 · 应急管理',
        safety: '社区治理 · 安全工作',
        governance: '社区治理 · 综治管理',
        disabled: '民政对象 · 残疾查询',
        veteran: '便民服务 · 退役军人服务',
        civil: '民政对象 · 报表审批'
    };
    var CHECKED = '\u2611';   // ☑
    var UNCHECKED = '\u2610'; // ☐
    var CB_SPLIT_RE = /([\u25a1\u2610\u2611\u2612])/g;
    var CB_CHECKED_RE = /^[\u2611\u2612]$/;

    var state = {
        open: false,
        moduleKey: '',
        moduleLabel: '',
        tpl: null,
        values: {},
        recId: null,
        residentId: null,
        docEditable: false,
        onSaved: null
    };

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function csrfToken() {
        var m = document.querySelector('meta[name="csrf-token"]');
        return m ? m.getAttribute('content') : '';
    }

    function notify(msg, type) {
        if (typeof global.showToast === 'function') {
            global.showToast(msg, type || 'success');
        } else if (typeof console !== 'undefined' && console.warn) {
            console.warn('[word_workbench]', msg);
        }
    }

    function apiMsg(resp, fallback) {
        return (resp && (resp.msg || resp.message)) || fallback || '操作失败';
    }

    function ensureDrawer() {
        var el = document.getElementById('scWordWorkbenchBackdrop');
        if (el) return el;
        var wrap = document.createElement('div');
        wrap.id = 'scWordWorkbenchBackdrop';
        wrap.className = 'wb-backdrop';
        wrap.setAttribute('role', 'dialog');
        wrap.setAttribute('aria-modal', 'true');
        wrap.innerHTML =
            '<div class="wb-drawer">' +
                '<div class="wb-header">' +
                    '<div class="wb-header__left">' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" id="wbBtnClose">\u2190 \u5173\u95ed\u5e76\u8fd4\u56de\u539f\u9875</button>' +
                        '<span class="wb-module-tag" id="wbModTag"></span>' +
                        '<span class="wb-title" id="wbDocTitle"></span>' +
                    '</div>' +
                    '<div class="wb-header__right">' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" id="wbBtnHistory" style="display:none">\u5386\u53f2\u8bb0\u5f55</button>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" id="wbBtnToggleEdit" style="display:none">\u5f00\u542f\u5728\u7ebf\u6539\u5b57</button>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" id="wbBtnSave">\u4fdd\u5b58\u8bb0\u5f55\uff08R12 \u52a0\u5bc6\uff09</button>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" id="wbBtnPrint">\u9694\u79bb\u6253\u5370</button>' +
                        '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" id="wbBtnExport">\u5bfc\u51fa\u539f\u4f4d .docx</button>' +
                    '</div>' +
                '</div>' +
                '<div class="wb-subbar">' +
                    '<div class="wb-subbar__group">' +
                        '<span class="wb-pill wb-pill--ok" id="wbKindBadge"></span>' +
                        '<span class="wb-pill wb-pill--r12">R12 \u52a0\u5bc6\u843d\u76d8 \u00b7 \u539f\u5730\u9694\u79bb</span>' +
                    '</div>' +
                    '<div class="wb-subbar__group">' +
                        '<label style="color:var(--c-muted)">\u7eb8\u5f20\uff1a</label>' +
                        // 183：下拉须带内联 width——customSelect 对无内联宽的 select 强制 block/100%（表单列口径），
                        // 在横排副栏里会纵向堆叠撑高整条（同 175 rq-toolbar / 176 pm-toolbar 同族缺陷）
                        '<select class="sc-select" id="wbOrientSel" style="width:118px;height:27px;font-size:12px">' +
                            '<option value="portrait">A4 \u7eb5\u5411</option>' +
                            '<option value="landscape">A4 \u6a2a\u5411</option>' +
                        '</select>' +
                        '<label style="color:var(--c-muted)">\u9875\u8fb9\u8ddd\uff1a</label>' +
                        '<select class="sc-select" id="wbMarginSel" style="width:118px;height:27px;font-size:12px">' +
                            '<option value="normal">\u6807\u51c6 (15mm)</option>' +
                            '<option value="narrow">\u7d27\u51d1 (10mm)</option>' +
                            '<option value="wide">\u5bbd\u677e (20mm)</option>' +
                        '</select>' +
                    '</div>' +
                '</div>' +
                '<div class="wb-body" id="wbBody">' +
                    '<aside class="wb-side" id="wbSide">' +
                        '<div class="wb-side-box" id="wbResBox">' +
                            '<div class="wb-side-box__title"><span>\u5c45\u6c11\u4e3b\u6863\u4e00\u952e\u56de\u586b</span><span style="font-weight:400;color:var(--c-muted)">\u591a\u53f7\u53d6\u4e3b\u53f7</span></div>' +
                            '<input type="search" class="sc-input" id="wbResSearch" placeholder="\u6309\u59d3\u540d\u641c\u5c45\u6c11..." style="width:100%">' +
                            '<div class="wb-list" id="wbResList"></div>' +
                        '</div>' +
                        '<div class="wb-side-box">' +
                            '<div class="wb-side-box__title"><span>\u5386\u53f2\u586b\u62a5\u8bb0\u5f55</span><span style="font-weight:400;color:#4338CA">R12 \u52a0\u5bc6</span></div>' +
                            '<div class="wb-list" id="wbRecList"></div>' +
                        '</div>' +
                    '</aside>' +
                    '<div class="wb-canvas-wrap">' +
                        '<div class="wb-a4-sheet" id="wbA4Sheet"></div>' +
                    '</div>' +
                '</div>' +
            '</div>';
        document.body.appendChild(wrap);
        bindDrawerEvents(wrap);
        return wrap;
    }

    function bindDrawerEvents(wrap) {
        wrap.addEventListener('click', function (e) {
            if (e.target === wrap) close();
        });
        wrap.querySelector('#wbBtnClose').addEventListener('click', close);
        // 183：下拉 change 须走 jQuery 绑定——全站 customSelect 点选项后以 $sel.trigger('change') 派发，
        // 原生 addEventListener('change') 收不到（画布不随纸张/页边距切换、导出不随改=死控件）
        $(wrap.querySelector('#wbOrientSel')).on('change', function () {
            if (state.tpl) state.tpl.paper_orient = this.value;
            renderCanvas();
        });
        $(wrap.querySelector('#wbMarginSel')).on('change', function () {
            if (state.tpl) state.tpl.paper_margin = this.value;
            renderCanvas();
        });
        wrap.querySelector('#wbBtnToggleEdit').addEventListener('click', function () {
            state.docEditable = !state.docEditable;
            this.textContent = state.docEditable ? '\u9501\u5b9a\u53ea\u8bfb\u67e5\u9605' : '\u5f00\u542f\u5728\u7ebf\u6539\u5b57';
            renderCanvas();
        });
        wrap.querySelector('#wbBtnSave').addEventListener('click', saveRecord);
        wrap.querySelector('#wbBtnExport').addEventListener('click', exportDocx);
        wrap.querySelector('#wbBtnPrint').addEventListener('click', printIsolated);
        wrap.querySelector('#wbBtnHistory').addEventListener('click', function () {
            // 183：纯文档默认全宽画布；此处展开/收起侧栏（历史填报记录），保存后的改字可再次载入
            var sideOn = !wrap.querySelector('#wbBody').classList.toggle('is-doc-mode');
            wrap.querySelector('#wbSide').style.display = sideOn ? 'flex' : 'none';
        });

        var resTimer = null;
        wrap.querySelector('#wbResSearch').addEventListener('input', function () {
            var q = this.value;
            clearTimeout(resTimer);
            resTimer = setTimeout(function () { loadResidents(q); }, 220);
        });
        wrap.querySelector('#wbResList').addEventListener('click', function (e) {
            var btn = e.target.closest('[data-wb-res-id]');
            if (btn) applyResidentAutofill(btn.getAttribute('data-wb-res-id'));
        });
        wrap.querySelector('#wbRecList').addEventListener('click', function (e) {
            var delBtn = e.target.closest('[data-wb-del-rec]');
            if (delBtn) { deleteRecord(delBtn.getAttribute('data-wb-del-rec')); return; }
            var loadEl = e.target.closest('[data-wb-load-rec]');
            if (loadEl) loadRecord(loadEl.getAttribute('data-wb-load-rec'));
        });

        var sheet = wrap.querySelector('#wbA4Sheet');
        sheet.addEventListener('click', function (e) {
            var cb = e.target.closest('.wb-cb');
            if (!cb) return;
            var td = cb.closest('[data-wb-cid]');
            if (!td || td.getAttribute('contenteditable') !== 'true') return;
            var was = CB_CHECKED_RE.test(cb.textContent);
            cb.textContent = was ? UNCHECKED : CHECKED;
            state.values[td.getAttribute('data-wb-cid')] = td.innerText;
        });
        sheet.addEventListener('input', function (e) {
            var p = e.target.closest('[data-wb-pkey]');
            if (p) {
                state.values[p.getAttribute('data-wb-pkey')] = p.innerText;
                return;
            }
            var td = e.target.closest('[data-wb-cid]');
            if (td) {
                state.values[td.getAttribute('data-wb-cid')] = td.innerText;
            }
        });

        // 183：全站自定义下拉用 Escape 关浮层——按下 Escape 的瞬间浮层若展开，则这次按键只关浮层，
        // 不连带关抽屉（否则未保存的改字随抽屉一起丢失）。浮层由目标处理器先关，冒泡阶段已看不到，
        // 故在捕获阶段先行记录。
        var escMenuOpen = false;
        document.addEventListener('keydown', function (e) {
            escMenuOpen = e.key === 'Escape' && !!document.querySelector('.custom-select__menu.is-open');
        }, true);
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && state.open && !escMenuOpen) close();
            escMenuOpen = false;
        });
    }

    function renderTextWithCheckboxes(txt) {
        return esc(txt || '').replace(CB_SPLIT_RE, function (m) {
            return '<span class="wb-cb" contenteditable="false">' + m + '</span>';
        });
    }

    function renderCanvas() {
        var sheet = document.getElementById('wbA4Sheet');
        if (!sheet || !state.tpl) return;
        var tpl = state.tpl;
        var isForm = (tpl.doc_kind || 'form') === 'form';
        var editable = isForm || state.docEditable;

        var orient = tpl.paper_orient || 'portrait';
        var margin = tpl.paper_margin || 'normal';
        sheet.className = 'wb-a4-sheet'
            + (orient === 'landscape' ? ' is-landscape' : '')
            + (margin !== 'normal' ? ' margin-' + margin : '');

        var html = [];
        var blocks = tpl.blocks || [];
        for (var bi = 0; bi < blocks.length; bi++) {
            var b = blocks[bi];
            if (b.type === 'paragraph') {
                var pKey = 'p_' + bi;
                var pVal = (pKey in state.values) ? state.values[pKey] : (b.text || '');
                // 数值字段过 Number()：schema 可经 /schema 端点任意写入，防 style 属性逃逸
                var pSize = Number(b.font_px) || 14;
                var pStyle = 'text-align:' + esc(b.align || 'left')
                    + ';font-size:' + pSize + 'px'
                    + (b.bold ? ';font-weight:700' : '');
                html.push('<p class="wb-para" data-wb-pkey="' + pKey + '" contenteditable="' + (editable ? 'true' : 'false') + '" style="' + pStyle + '">' + esc(pVal) + '</p>');
            } else if (b.type === 'table') {
                var colPcts = b.col_pcts || [];
                var colgroup = colPcts.length
                    ? '<colgroup>' + colPcts.map(function (w) { return '<col style="width:' + Number(w).toFixed(2) + '%">'; }).join('') + '</colgroup>'
                    : '';
                var rowsHtml = (b.rows || []).map(function (row) {
                    var tds = row.map(function (cell) {
                        var cid = cell.id || '';
                        var val = (cid && cid in state.values) ? state.values[cid] : (cell.text || '');
                        var cSize = Number(cell.font_px) || 13;
                        var colSpan = Number(cell.colspan) || 1;
                        var rowSpan = Number(cell.rowspan) || 1;
                        var style = 'text-align:' + esc(cell.align || 'center')
                            + ';vertical-align:' + esc(cell.valign || 'middle')
                            + ';font-size:' + cSize + 'px'
                            + (cell.bold ? ';font-weight:700' : '');
                        var attrs = ' data-wb-cid="' + esc(cid) + '"'
                            + (colSpan > 1 ? ' colspan="' + colSpan + '"' : '')
                            + (rowSpan > 1 ? ' rowspan="' + rowSpan + '"' : '')
                            + ' contenteditable="' + (editable ? 'true' : 'false') + '"'
                            + ' style="' + style + '"';
                        return '<td' + attrs + '>' + renderTextWithCheckboxes(val) + '</td>';
                    }).join('');
                    return '<tr>' + tds + '</tr>';
                }).join('');
                html.push('<table class="wb-a4-table">' + colgroup + '<tbody>' + rowsHtml + '</tbody></table>');
            }
        }
        sheet.innerHTML = html.join('') || '<p style="color:var(--c-muted);text-align:center">\u6a21\u677f\u5185\u5bb9\u4e3a\u7a7a</p>';
    }

    function loadResidents(q) {
        var box = document.getElementById('wbResList');
        if (!box) return;
        var url = BASE + '/api/residents/search?q=' + encodeURIComponent(q || '')
            + (state.moduleKey ? '&module_key=' + encodeURIComponent(state.moduleKey) : '');
        fetch(url, { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                var items = (resp && resp.success && resp.data) ? resp.data : [];
                if (!items.length) {
                    box.innerHTML = '<div style="font-size:12px;color:var(--c-muted)">\u6682\u65e0\u5339\u914d\u5c45\u6c11</div>';
                    return;
                }
                box.innerHTML = items.slice(0, 8).map(function (it) {
                    return '<button type="button" class="wb-res-item" data-wb-res-id="' + esc(it.id) + '">' +
                        '<div class="wb-res-item__name"><span>' + esc(it.name) + '</span><span style="color:#2563EB;font-size:11px">\u4e00\u952e\u56de\u586b</span></div>' +
                        '<div class="wb-res-item__meta">' + esc(it.label || '') + '</div>' +
                    '</button>';
                }).join('');
            })
            .catch(function () {});
    }

    function applyResidentAutofill(resId) {
        if (!state.tpl) return;
        var url = BASE + '/api/residents/' + encodeURIComponent(resId) + '/autofill'
            + (state.moduleKey ? '?module_key=' + encodeURIComponent(state.moduleKey) : '');
        fetch(url, { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                if (!resp || !resp.success || !resp.data) {
                    notify(apiMsg(resp, '\u83b7\u53d6\u5c45\u6c11\u4fe1\u606f\u5931\u8d25'), 'warning');
                    return;
                }
                var d = resp.data;
                state.residentId = Number(resId) || null;
                var filled = 0;
                (state.tpl.blocks || []).forEach(function (b) {
                    if (b.type !== 'table') return;
                    (b.rows || []).forEach(function (row) {
                        row.forEach(function (cell) {
                            if (cell.bind && d[cell.bind]) {
                                state.values[cell.id] = String(d[cell.bind]);
                                filled++;
                            }
                        });
                    });
                });
                renderCanvas();
                notify('\u5df2\u4e00\u952e\u56de\u586b\u300c' + (d.name || '') + '\u300d\uff08\u547d\u4e2d ' + filled + ' \u4e2a\u5b57\u6bb5\uff0c\u591a\u7535\u8bdd\u5df2\u81ea\u52a8\u53d6\u4e3b\u53f7\uff09', 'success');
            });
    }

    function loadRecords() {
        var box = document.getElementById('wbRecList');
        if (!box || !state.tpl) return;
        var url = BASE + '/api/records?template_id=' + encodeURIComponent(state.tpl.id)
            + (state.moduleKey ? '&module_key=' + encodeURIComponent(state.moduleKey) : '');
        fetch(url, { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                var items = (resp && resp.success && resp.data) ? resp.data : [];
                var histBtn = document.getElementById('wbBtnHistory');
                if (histBtn && histBtn.style.display !== 'none') {
                    histBtn.textContent = '\u5386\u53f2\u8bb0\u5f55\uff08' + items.length + '\uff09';
                }
                if (!items.length) {
                    box.innerHTML = '<div style="font-size:12px;color:var(--c-muted)">\u6682\u65e0\u5386\u53f2\u8bb0\u5f55</div>';
                    return;
                }
                box.innerHTML = items.map(function (rec) {
                    return '<div class="wb-rec-item">' +
                        '<div class="wb-rec-item__info" data-wb-load-rec="' + esc(rec.id) + '">' +
                            '<div class="wb-rec-item__title">' + esc(rec.title) + '</div>' +
                            '<div class="wb-rec-item__time">' + esc((rec.updated_at || '').slice(0, 16)) + (rec.r12_encrypted ? ' \u00b7 R12' : '') + '</div>' +
                        '</div>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-wb-del-rec="' + esc(rec.id) + '" style="height:24px;padding:0 7px">\u5220</button>' +
                    '</div>';
                }).join('');
            })
            .catch(function () {});
    }

    function loadRecord(recId) {
        var url = BASE + '/api/record/' + encodeURIComponent(recId)
            + (state.moduleKey ? '?module_key=' + encodeURIComponent(state.moduleKey) : '');
        fetch(url, { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                if (!resp || !resp.success || !resp.data) {
                    notify(apiMsg(resp, '\u8f7d\u5165\u8bb0\u5f55\u5931\u8d25'), 'warning');
                    return;
                }
                state.recId = resp.data.id;
                state.residentId = resp.data.resident_id || null;
                state.values = Object.assign({}, resp.data.values || {});
                // 183：恢复保存时的纸张/页边距——记录随带了 schema_snapshot 却不读，载入后直接导出会丢纸张设置
                // （只取纸张两项；正文 blocks 仍以服务器模板为真源，模板后续改版不被旧快照覆盖）
                var snap = resp.data.schema_snapshot;
                if (state.tpl && snap) {
                    if (snap.paper_orient) state.tpl.paper_orient = snap.paper_orient;
                    if (snap.paper_margin) state.tpl.paper_margin = snap.paper_margin;
                    syncPaperControls();
                }
                renderCanvas();
                notify('\u5df2\u8f7d\u5165\u8bb0\u5f55\uff1a' + (resp.data.title || ''), 'success');
            });
    }

    function syncPaperControls() {
        // 程序化赋值不触发 change：按全站契约补 refresh.cs 同步自定义下拉触发器文案
        $(document.getElementById('wbOrientSel')).val(state.tpl.paper_orient || 'portrait').trigger('refresh.cs');
        $(document.getElementById('wbMarginSel')).val(state.tpl.paper_margin || 'normal').trigger('refresh.cs');
    }

    function deleteRecord(recId) {
        if (!window.confirm('\u786e\u8ba4\u5220\u9664\u8be5\u6761\u586b\u62a5\u8bb0\u5f55\uff1f')) return;
        fetch(BASE + '/api/record/' + encodeURIComponent(recId) + '/delete', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
            body: JSON.stringify({ module_key: state.moduleKey })
        })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                if (resp && resp.success) {
                    if (state.recId === recId) state.recId = null;
                    loadRecords();
                    notify('\u5df2\u5220\u9664\u8bb0\u5f55', 'success');
                } else {
                    notify(apiMsg(resp, '\u5220\u9664\u5931\u8d25'), 'warning');
                }
            });
    }

    function saveRecord() {
        if (!state.tpl) return;
        var title = (state.tpl.title || '\u586b\u62a5\u8bb0\u5f55');
        fetch(BASE + '/api/record/save', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
            body: JSON.stringify({
                id: state.recId,
                template_id: state.tpl.id,
                module_key: state.moduleKey,
                title: title,
                values: state.values,
                resident_id: state.residentId,
                schema_snapshot: state.tpl
            })
        })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                if (resp && resp.success && resp.data) {
                    state.recId = resp.data.id;
                    loadRecords();
                    notify('\u5df2\u4fdd\u5b58\uff08\u654f\u611f\u5b57\u6bb5\u5df2\u6309 R12 \u52a0\u5bc6\u843d\u76d8\uff09', 'success');
                    if (typeof state.onSaved === 'function') state.onSaved(resp.data);
                } else {
                    notify(apiMsg(resp, '\u4fdd\u5b58\u5931\u8d25'), 'warning');
                }
            });
    }

    function exportDocx() {
        if (!state.tpl) return;
        fetch(BASE + '/api/export-docx', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
            body: JSON.stringify({
                template_id: state.tpl.id,
                module_key: state.moduleKey,
                title: state.tpl.title,
                schema: state.tpl,
                values: state.values
            })
        }).then(function (res) {
            if (!res.ok) {
                return res.json().catch(function () { return {}; }).then(function (d) {
                    throw new Error(apiMsg(d, '\u5bfc\u51fa .docx \u5931\u8d25'));
                });
            }
            return res.blob();
        }).then(function (blob) {
            var a = document.createElement('a');
            var url = URL.createObjectURL(blob);
            a.href = url;
            a.download = (state.tpl.title || '\u8868\u5355\u5bfc\u51fa') + '.docx';
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
            notify('\u5df2\u539f\u4f4d\u5bfc\u51fa .docx', 'success');
        }).catch(function (err) {
            notify(err.message || '\u5bfc\u51fa\u5931\u8d25', 'warning');
        });
    }

    function printIsolated() {
        var sheet = document.getElementById('wbA4Sheet');
        if (!sheet || !state.tpl) return;
        var orient = state.tpl.paper_orient === 'landscape' ? 'landscape' : 'portrait';
        var marginMap = { narrow: '10mm', normal: '15mm', wide: '20mm' };
        var margin = marginMap[state.tpl.paper_margin || 'normal'] || '15mm';
        var iframe = document.createElement('iframe');
        iframe.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden';
        document.body.appendChild(iframe);
        var doc = iframe.contentWindow.document;
        doc.open();
        doc.write('<!DOCTYPE html><html><head><meta charset="utf-8"><style>' +
            '@page{size:A4 ' + orient + ';margin:' + margin + '}' +
            'body{font-family:"FangSong","SimSun",serif;color:#000;margin:0;padding:0}' +
            'table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13px}' +
            'td{border:1px solid #000;padding:5px 6px;word-break:break-word;white-space:pre-wrap}' +
            'p{margin:0 0 8px;line-height:1.75;white-space:pre-wrap}' +
            '</style></head><body>' + sheet.innerHTML + '</body></html>');
        doc.close();
        iframe.contentWindow.focus();
        iframe.contentWindow.print();
        setTimeout(function () { iframe.remove(); }, 1500);
    }

    var _prevBodyOverflow = null;

    function open(opts) {
        opts = opts || {};
        if (!opts.tplId) return;
        var wrap = ensureDrawer();
        if (!state.open && document.body) {
            _prevBodyOverflow = document.body.style.overflow;
            document.body.style.overflow = 'hidden';
        }
        state.open = true;
        state.tpl = null;
        state.values = {};
        state.recId = null;
        state.residentId = null;
        state.docEditable = false;
        state.moduleKey = opts.moduleKey || '';
        state.moduleLabel = opts.moduleLabel || MODULE_LABELS[state.moduleKey] || '\u4e1a\u52a1\u6a21\u5757';
        state.onSaved = opts.onSaved || null;

        wrap.querySelector('#wbModTag').textContent = state.moduleLabel;
        wrap.querySelector('#wbDocTitle').textContent = opts.title || '\u6b63\u5728\u52a0\u8f7d\u6a21\u677f...';
        wrap.querySelector('#wbA4Sheet').innerHTML = '<p style="text-align:center;color:var(--c-muted);padding:60px 0">\u6b63\u5728\u89e3\u6790 Word \u6a21\u677f...</p>';
        wrap.classList.add('is-open');

        var url = BASE + '/api/template/' + encodeURIComponent(opts.tplId)
            + (state.moduleKey ? '?module_key=' + encodeURIComponent(state.moduleKey) : '');
        fetch(url, { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (resp) {
                if (!resp || !resp.success || !resp.data) {
                    notify(apiMsg(resp, '\u52a0\u8f7d Word \u6a21\u677f\u5931\u8d25'), 'warning');
                    close();
                    return;
                }
                state.tpl = resp.data;
                if (!state.moduleKey && state.tpl.module_key) {
                    state.moduleKey = state.tpl.module_key;
                    state.moduleLabel = MODULE_LABELS[state.moduleKey] || state.moduleLabel;
                    wrap.querySelector('#wbModTag').textContent = state.moduleLabel;
                }
                wrap.querySelector('#wbDocTitle').textContent = state.tpl.title || state.tpl.filename || '\u672a\u547d\u540d\u6587\u6863';
                // 程序化赋值不触发 change：syncPaperControls 按全站契约补 refresh.cs 同步自定义下拉触发器文案
                syncPaperControls();

                var isForm = (state.tpl.doc_kind || 'form') === 'form';
                wrap.querySelector('#wbKindBadge').textContent = isForm
                    ? '\u53ef\u586b\u62a5\u8868\u5355 \u00b7 \u652f\u6301\u5c45\u6c11\u4e00\u952e\u56de\u586b'
                    : '\u7eaf\u6587\u6863\u5f52\u6863 \u00b7 \u9ed8\u8ba4\u53ea\u8bfb\u67e5\u9605';
                var toggleBtn = wrap.querySelector('#wbBtnToggleEdit');
                toggleBtn.style.display = isForm ? 'none' : 'inline-flex';
                toggleBtn.textContent = '\u5f00\u542f\u5728\u7ebf\u6539\u5b57';
                wrap.querySelector('#wbBody').classList.toggle('is-doc-mode', !isForm);
                wrap.querySelector('#wbSide').style.display = isForm ? 'flex' : 'none';
                // 183：纯文档无居民回填——回填盒隐藏；侧栏经「历史记录」按钮展开，保存后的改字可再次载入
                wrap.querySelector('#wbResBox').style.display = isForm ? '' : 'none';
                wrap.querySelector('#wbBtnHistory').style.display = isForm ? 'none' : 'inline-flex';

                if (isForm) {
                    wrap.querySelector('#wbResSearch').value = '';
                    loadResidents('');
                }
                loadRecords();
                renderCanvas();
            })
            .catch(function () {
                notify('\u7f51\u7edc\u5f02\u5e38\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5', 'warning');
                close();
            });
    }

    function close() {
        var el = document.getElementById('scWordWorkbenchBackdrop');
        if (el) el.classList.remove('is-open');
        if (state.open && document.body && _prevBodyOverflow !== null) {
            document.body.style.overflow = _prevBodyOverflow;
            _prevBodyOverflow = null;
        }
        state.open = false;
    }

    // 183：自动拦截非 /word-form/ 业务页中指向 /word-form/?tpl_id=... 的链接，原地呼出抽屉（零跨模块跳转）
    document.addEventListener('click', function (e) {
        if (window.location.pathname.indexOf('/word-form') === 0) return;
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        var a = e.target.closest('a[href*="/word-form/?tpl_id="]');
        if (!a) return;
        var href = a.getAttribute('href') || '';
        var m = href.match(/[?&]tpl_id=([^&#]+)/);
        if (!m) return;
        e.preventDefault();
        open({ tplId: decodeURIComponent(m[1]) });
    });

    global.WordWorkbench = {
        open: open,
        close: close
    };
})(window);
