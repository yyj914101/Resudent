/* static/js/pages/election_ext.js — 158 选举管理扩展：7.1 妇联换届 + 7.3 残协考察站内直导 + 换届 Word 公文 */
(function () {
    'use strict';

    var API = {
        rosters: '/election/api/ext-rosters',
        importRoster: '/election/api/ext-rosters/import',
        clearRoster: '/election/api/ext-rosters/clear',
        delRowBase: '/election/api/ext-rosters/',
        wordList: '/word-form/api/templates?module_key=election',
        wordUpload: '/word-form/api/template/upload',
        wordDeleteBase: '/word-form/api/template/'
    };

    var _flKind = 'fl_reps'; // 'fl_reps' | 'fl_candidates' | 'fl_committee'
    var _flData = { headers: [], rows: [], counts: {} };
    var _cxData = { headers: [], rows: [], counts: {} };

    function req(url, opts) {
        return fetch(url, opts || {}).then(function (r) {
            if (r.status === 401) { window.location.href = '/auth/login'; return null; }
            return r.json().catch(function () { return { success: false, msg: '响应解析失败' }; });
        }, function () {
            return { success: false, msg: '网络异常，请稍后重试' };
        });
    }

    function postJson(url, payload) {
        return req(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload || {})
        });
    }

    function tip(body, okMsg) {
        if (!body) return;
        showToast(body.success ? (okMsg || body.msg || '操作成功') : (body.msg || '操作失败'),
            body.success ? 'success' : 'warning');
    }

    function d(v) { return (v === null || v === undefined || v === '') ? '—' : String(v); }

    function syncCounts(counts) {
        if (!counts) return;
        var flTotal = (counts.fl_reps || 0) + (counts.fl_candidates || 0) + (counts.fl_committee || 0);
        var setText = function (id, val) { var el = document.getElementById(id); if (el) el.textContent = String(val); };
        setText('elTabFlCnt', flTotal);
        setText('elTabCxCnt', counts.cx_review || 0);
        setText('elKpiFlSummary', (counts.fl_reps || 0) + ' / ' + (counts.fl_candidates || 0) + ' / ' + (counts.fl_committee || 0));
        setText('elKpiCxCnt', (counts.cx_review || 0) + ' 人');
        setText('elFlSubReps', '7-3 妇女代表明细表（' + (counts.fl_reps || 0) + '）');
        setText('elFlSubCand', '7-2 执委候选人花名册（' + (counts.fl_candidates || 0) + '）');
        setText('elFlSubComm', '14 换届班子统计（' + (counts.fl_committee || 0) + '）');
    }

    var PER_PAGE = 15;
    var _pageState = { elFlTbody: 1, elCxTbody: 1 };

    function renderTable(theadId, tbodyId, kind, headers, rows, keyword, page) {
        var thead = document.getElementById(theadId);
        var tbody = document.getElementById(tbodyId);
        if (!thead || !tbody) return;
        var statId = tbodyId === 'elFlTbody' ? 'elFlPageStat' : 'elCxPageStat';
        var pagerId = tbodyId === 'elFlTbody' ? 'elFlPagination' : 'elCxPagination';
        thead.innerHTML = '<tr><th class="sc-table__th" style="width:48px">#</th>' +
            headers.map(function (h) { return '<th class="sc-table__th">' + esc(h) + '</th>'; }).join('') +
            '<th class="sc-table__th" style="width:168px;text-align:right">操作</th></tr>';
        var q = (keyword || '').trim().toLowerCase();
        var filtered = (rows || []).filter(function (row) {
            if (!q) return true;
            return headers.some(function (h) { return String(row[h] || '').toLowerCase().indexOf(q) !== -1; });
        });
        var total = filtered.length;
        var pages = Math.max(1, Math.ceil(total / PER_PAGE));
        var cur = page != null ? page : (_pageState[tbodyId] || 1);
        if (cur < 1) cur = 1;
        if (cur > pages) cur = pages;
        _pageState[tbodyId] = cur;
        var statEl = document.getElementById(statId);
        if (statEl) statEl.textContent = '共 ' + total + ' 条 · 每页 ' + PER_PAGE + ' 条 · 第 ' + cur + ' / ' + pages + ' 页';
        if (typeof window.renderPagination === 'function' && document.getElementById(pagerId)) {
            window.renderPagination('#' + pagerId, pages, cur, function (p) {
                renderTable(theadId, tbodyId, kind, headers, rows, keyword, p);
            });
        }
        if (!total) {
            tbody.innerHTML = '<tr><td colspan="' + (headers.length + 2) + '" style="text-align:center;padding:28px;color:var(--c-muted)">暂无记录，点击右上角「站内直导 (.xlsx)」即可一键导入</td></tr>';
            return;
        }
        var startIdx = (cur - 1) * PER_PAGE;
        var slice = filtered.slice(startIdx, startIdx + PER_PAGE);
        tbody.innerHTML = slice.map(function (row, idx) {
            return '<tr><td>' + (startIdx + idx + 1) + '</td>' +
                headers.map(function (h) {
                    var val = d(row[h]);
                    return '<td>' + (h === '姓名' ? ('<strong>' + esc(val) + '</strong>') : esc(val)) + '</td>';
                }).join('') +
                '<td style="text-align:right;white-space:nowrap"><div class="sc-row-actions" style="justify-content:flex-end">' +
                '<button type="button" class="sc-btn sc-btn--text" data-el-view="' + escAttr(kind) + ':' + row.id + '">详情</button>' +
                '<button type="button" class="sc-btn sc-btn--text" data-el-edit="' + escAttr(kind) + ':' + row.id + '">编辑</button>' +
                '<button type="button" class="sc-btn sc-btn--text is-danger" data-el-del="' + escAttr(kind) + ':' + row.id + '">删除</button>' +
                '</div></td></tr>';
        }).join('');
    }

    function loadFl() {
        req(API.rosters + '?kind=' + encodeURIComponent(_flKind)).then(function (body) {
            if (!body || !body.success || !body.data) return;
            _flData = body.data;
            syncCounts(_flData.counts);
            var q = (document.getElementById('elFlSearch') && document.getElementById('elFlSearch').value) || '';
            renderTable('elFlThead', 'elFlTbody', _flKind, _flData.headers || [], _flData.rows || [], q);
        });
    }

    function loadCx() {
        req(API.rosters + '?kind=cx_review').then(function (body) {
            if (!body || !body.success || !body.data) return;
            _cxData = body.data;
            syncCounts(_cxData.counts);
            var q = (document.getElementById('elCxSearch') && document.getElementById('elCxSearch').value) || '';
            renderTable('elCxThead', 'elCxTbody', 'cx_review', _cxData.headers || [], _cxData.rows || [], q);
        });
    }

    function loadWordDocs() {
        req(API.wordList).then(function (body) {
            if (!body || !body.success) return;
            var items = body.data || [];
            var cnt = document.getElementById('elTabWordCnt');
            if (cnt) cnt.textContent = String(items.length);
            var kpiW = document.getElementById('elKpiWordCnt');
            if (kpiW) kpiW.textContent = items.length + ' 份';
            var grid = document.getElementById('elWordDocsGrid');
            if (!grid) return;
            if (!items.length) {
                grid.innerHTML = '<p style="margin:0;color:var(--c-muted);font-size:13px">暂无换届 Word 公文，点击右上角「上传换届 .docx」即可添加。</p>';
                return;
            }
            grid.innerHTML = items.map(function (doc) {
                var meta = (doc.paragraphs_count || 0) + ' 段' + (doc.updated_at ? (' · ' + doc.updated_at.slice(0, 10)) : '');
                return '<div style="border:1px solid var(--c-line);border-radius:var(--r-ctrl);padding:16px;background:var(--c-surface);display:flex;flex-direction:column;justify-content:space-between;gap:12px">' +
                    '<div><div style="font-weight:600;font-size:14px;color:var(--c-ink);word-break:break-word;line-height:1.45">' + esc(doc.filename || doc.title) + '</div>' +
                    '<div style="font-size:12px;color:var(--c-muted);margin-top:6px;line-height:1.55">' + esc(doc.excerpt || '支持在线改字并导出打印') + '</div></div>' +
                    '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-top:10px;border-top:1px solid var(--c-line-2);font-size:12px;color:var(--c-muted)">' +
                    '<span style="white-space:nowrap">' + esc(meta) + '</span>' +
                    '<div style="display:flex;gap:8px;flex-shrink:0;align-items:center">' +
                    '<button type="button" class="sc-btn sc-btn--secondary" style="white-space:nowrap;flex-shrink:0" data-el-del-word="' + escAttr(doc.id) + '">删除</button>' +
                    '<a class="sc-btn sc-btn--secondary" style="white-space:nowrap;flex-shrink:0" href="/word-form/?tpl_id=' + encodeURIComponent(doc.id) + '">在线改字 / 导出打印</a>' +
                    '</div></div></div>';
            }).join('');
        });
    }

    function uploadRoster(file, kind) {
        var fd = new FormData();
        fd.append('file', file);
        fd.append('kind', kind);
        req(API.importRoster, { method: 'POST', body: fd }).then(function (body) {
            tip(body, '换届名册导入成功');
            if (body && body.success) {
                if (kind === 'cx_review') loadCx(); else loadFl();
            }
        });
    }

    function boot() {
        if (!document.getElementById('elExtWorkspace')) return;
        loadFl();
        loadCx();
        loadWordDocs();

        document.querySelectorAll('[data-el-ext-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var k = this.getAttribute('data-el-ext-tab');
                document.querySelectorAll('[data-el-ext-tab]').forEach(function (b) {
                    var on = b.getAttribute('data-el-ext-tab') === k;
                    b.classList.toggle('is-active', on);
                });
                document.querySelectorAll('[data-el-ext-panel]').forEach(function (p) {
                    p.style.display = (p.getAttribute('data-el-ext-panel') === k) ? '' : 'none';
                });
            });
        });

        [
            ['elFlSubReps', 'fl_reps'],
            ['elFlSubCand', 'fl_candidates'],
            ['elFlSubComm', 'fl_committee']
        ].forEach(function (pair) {
            var btn = document.getElementById(pair[0]);
            if (!btn) return;
            btn.addEventListener('click', function () {
                _flKind = pair[1];
                _pageState.elFlTbody = 1;
                ['elFlSubReps', 'elFlSubCand', 'elFlSubComm'].forEach(function (id) {
                    var b = document.getElementById(id);
                    if (!b) return;
                    var on = (id === pair[0]);
                    b.classList.toggle('is-active', on);
                });
                loadFl();
            });
        });

        var flSearch = document.getElementById('elFlSearch');
        if (flSearch) flSearch.addEventListener('input', function () {
            renderTable('elFlThead', 'elFlTbody', _flKind, _flData.headers || [], _flData.rows || [], this.value, 1);
        });
        var cxSearch = document.getElementById('elCxSearch');
        if (cxSearch) cxSearch.addEventListener('input', function () {
            renderTable('elCxThead', 'elCxTbody', 'cx_review', _cxData.headers || [], _cxData.rows || [], this.value, 1);
        });

        var flUp = document.getElementById('elFlUploadInput');
        if (flUp) flUp.addEventListener('change', function () {
            if (this.files && this.files[0]) { uploadRoster(this.files[0], _flKind); this.value = ''; }
        });
        var cxUp = document.getElementById('elCxUploadInput');
        if (cxUp) cxUp.addEventListener('change', function () {
            if (this.files && this.files[0]) { uploadRoster(this.files[0], 'cx_review'); this.value = ''; }
        });
        var wUp = document.getElementById('elWordUploadInput');
        if (wUp) wUp.addEventListener('change', function () {
            if (!this.files || !this.files[0]) return;
            var fd = new FormData();
            fd.append('file', this.files[0]);
            fd.append('module_key', 'election');
            fd.append('category', 'doc');
            this.value = '';
            req(API.wordUpload, { method: 'POST', body: fd }).then(function (body) {
                tip(body, '已上传换届 Word 公文');
                if (body && body.success) loadWordDocs();
            });
        });

        var flClr = document.getElementById('elFlClearBtn');
        if (flClr) flClr.addEventListener('click', function () {
            if (!window.confirm('确认清空当前妇联换届子表以便重新导入？')) return;
            postJson(API.clearRoster, { kind: _flKind }).then(function (body) {
                tip(body, '已清空当前子表');
                if (body && body.success) loadFl();
            });
        });
        var cxClr = document.getElementById('elCxClearBtn');
        if (cxClr) cxClr.addEventListener('click', function () {
            if (!window.confirm('确认清空残协代表考察名单以便重新导入？')) return;
            postJson(API.clearRoster, { kind: 'cx_review' }).then(function (body) {
                tip(body, '已清空残协考察名单');
                if (body && body.success) loadCx();
            });
        });

        var _activeExtDetail = null;
        var _activeExtEditHeaders = [];

        function openExtDetail(kind, rid) {
            req(API.delRowBase + encodeURIComponent(kind) + '/' + encodeURIComponent(rid)).then(function (body) {
                if (!body || !body.success || !body.data) {
                    tip(body, '读取详情失败');
                    return;
                }
                var data = body.data;
                _activeExtDetail = { kind: kind, id: rid, data: data };
                var titleEl = document.getElementById('elExtDetailTitle');
                var bodyEl = document.getElementById('elExtDetailBody');
                if (titleEl) titleEl.textContent = (data.name || '换届名册') + ' · 详情';
                if (bodyEl) {
                    var row = data.row || {};
                    bodyEl.innerHTML = (data.headers || []).map(function (h) {
                        return '<div style="padding:8px 10px;border:1px solid var(--c-line-2);border-radius:var(--r-ctrl);background:var(--c-side)">' +
                            '<div style="font-size:11.5px;color:var(--c-muted)">' + esc(h) + '</div>' +
                            '<div style="font-size:13.5px;font-weight:500;color:var(--c-ink);margin-top:3px;word-break:break-word">' + esc(d(row[h])) + '</div></div>';
                    }).join('');
                }
                var mEl = document.getElementById('elExtDetailModal');
                if (mEl && window.bootstrap && bootstrap.Modal) {
                    bootstrap.Modal.getOrCreateInstance(mEl).show();
                }
            });
        }

        function openExtEdit(kind, rid) {
            req(API.delRowBase + encodeURIComponent(kind) + '/' + encodeURIComponent(rid)).then(function (body) {
                if (!body || !body.success || !body.data) {
                    tip(body, '读取记录失败');
                    return;
                }
                var data = body.data;
                _activeExtEditHeaders = data.headers || [];
                var kindIn = document.getElementById('elExtEditKind');
                var idIn = document.getElementById('elExtEditId');
                var titleEl = document.getElementById('elExtEditTitle');
                var fieldsEl = document.getElementById('elExtEditFields');
                if (kindIn) kindIn.value = kind;
                if (idIn) idIn.value = String(rid);
                if (titleEl) titleEl.textContent = '编辑 · ' + (data.name || '换届名册');
                if (fieldsEl) {
                    var row = data.row || {};
                    fieldsEl.innerHTML = _activeExtEditHeaders.map(function (h, idx) {
                        var v = row[h] == null ? '' : String(row[h]);
                        var isLong = /备注|说明|意见|情况|简历|地址/.test(h);
                        var spanStyle = isLong ? 'grid-column:1 / -1;' : '';
                        return '<div style="' + spanStyle + 'display:flex;flex-direction:column;gap:5px">' +
                            '<label class="el-modal-label" for="elExtFld_' + idx + '">' + esc(h) + '</label>' +
                            '<input type="text" class="sc-input" id="elExtFld_' + idx + '" data-el-field="' + escAttr(h) + '" value="' + escAttr(v) + '" style="width:100%">' +
                            '</div>';
                    }).join('');
                }
                var mEl = document.getElementById('elExtEditModal');
                if (mEl && window.bootstrap && bootstrap.Modal) {
                    bootstrap.Modal.getOrCreateInstance(mEl).show();
                }
            });
        }

        var detailEditBtn = document.getElementById('elExtDetailEditBtn');
        if (detailEditBtn) detailEditBtn.addEventListener('click', function () {
            if (!_activeExtDetail) return;
            var dEl = document.getElementById('elExtDetailModal');
            if (dEl && window.bootstrap && bootstrap.Modal) {
                bootstrap.Modal.getOrCreateInstance(dEl).hide();
            }
            openExtEdit(_activeExtDetail.kind, _activeExtDetail.id);
        });

        var editForm = document.getElementById('elExtEditForm');
        if (editForm) editForm.addEventListener('submit', function (evt) {
            evt.preventDefault();
            var kind = (document.getElementById('elExtEditKind') && document.getElementById('elExtEditKind').value) || '';
            var rid = (document.getElementById('elExtEditId') && document.getElementById('elExtEditId').value) || '';
            if (!kind || !rid) return;
            var fields = {};
            editForm.querySelectorAll('[data-el-field]').forEach(function (inp) {
                fields[inp.getAttribute('data-el-field')] = inp.value;
            });
            postJson(API.delRowBase + encodeURIComponent(kind) + '/' + encodeURIComponent(rid) + '/update', { fields: fields }).then(function (body) {
                tip(body, '已保存修改');
                if (body && body.success) {
                    var mEl = document.getElementById('elExtEditModal');
                    if (mEl && window.bootstrap && bootstrap.Modal) {
                        bootstrap.Modal.getOrCreateInstance(mEl).hide();
                    }
                    if (kind === 'cx_review') loadCx(); else loadFl();
                }
            });
        });

        document.getElementById('elExtWorkspace').addEventListener('click', function (evt) {
            var viewRow = evt.target.closest('[data-el-view]');
            if (viewRow) {
                var vp = viewRow.getAttribute('data-el-view').split(':');
                openExtDetail(vp[0], vp[1]);
                return;
            }
            var editRow = evt.target.closest('[data-el-edit]');
            if (editRow) {
                var ep = editRow.getAttribute('data-el-edit').split(':');
                openExtEdit(ep[0], ep[1]);
                return;
            }
            var delRow = evt.target.closest('[data-el-del]');
            if (delRow) {
                if (!window.confirm('确认删除该条记录？')) return;
                var parts = delRow.getAttribute('data-el-del').split(':');
                postJson(API.delRowBase + encodeURIComponent(parts[0]) + '/' + encodeURIComponent(parts[1]) + '/delete', {}).then(function (body) {
                    tip(body, '已删除记录');
                    if (body && body.success) { if (parts[0] === 'cx_review') loadCx(); else loadFl(); }
                });
                return;
            }
            var delWord = evt.target.closest('[data-el-del-word]');
            if (delWord) {
                if (!window.confirm('确认删除该换届 Word 公文？')) return;
                postJson(API.wordDeleteBase + encodeURIComponent(delWord.getAttribute('data-el-del-word')) + '/delete', {}).then(function (body) {
                    tip(body, '已删除换届 Word 公文');
                    if (body && body.success) loadWordDocs();
                });
            }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
