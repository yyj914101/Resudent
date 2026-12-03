/* static/js/pages/election_ext.js — 158 选举管理扩展：7.1 妇联换届 + 7.3 残协考察站内直导 + 换届 Word 公文（module_key=election） */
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
        setText('elFlSubReps', '7-3 妇女代表明细表（' + (counts.fl_reps || 0) + '）');
        setText('elFlSubCand', '7-2 执委候选人花名册（' + (counts.fl_candidates || 0) + '）');
        setText('elFlSubComm', '14 换届班子统计（' + (counts.fl_committee || 0) + '）');
    }

    function renderTable(theadId, tbodyId, kind, headers, rows, keyword) {
        var thead = document.getElementById(theadId);
        var tbody = document.getElementById(tbodyId);
        if (!thead || !tbody) return;
        thead.innerHTML = '<tr><th class="sc-table__th" style="width:48px">#</th>' +
            headers.map(function (h) { return '<th class="sc-table__th">' + esc(h) + '</th>'; }).join('') +
            '<th class="sc-table__th" style="width:74px;text-align:right">操作</th></tr>';
        var q = (keyword || '').trim().toLowerCase();
        var filtered = (rows || []).filter(function (row) {
            if (!q) return true;
            return headers.some(function (h) { return String(row[h] || '').toLowerCase().indexOf(q) !== -1; });
        });
        if (!filtered.length) {
            tbody.innerHTML = '<tr><td colspan="' + (headers.length + 2) + '" style="text-align:center;padding:28px;color:var(--c-muted)">暂无记录，点击右上角「站内直导 (.xlsx)」即可一键导入</td></tr>';
            return;
        }
        tbody.innerHTML = filtered.map(function (row, idx) {
            return '<tr><td>' + (idx + 1) + '</td>' +
                headers.map(function (h) {
                    var val = d(row[h]);
                    return '<td>' + (h === '姓名' ? ('<strong>' + esc(val) + '</strong>') : esc(val)) + '</td>';
                }).join('') +
                '<td style="text-align:right"><button type="button" class="sc-btn sc-btn--secondary" data-el-del="' + escAttr(kind) + ':' + row.id + '">删除</button></td></tr>';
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
            var grid = document.getElementById('elWordDocsGrid');
            if (!grid) return;
            if (!items.length) {
                grid.innerHTML = '<p style="margin:0;color:var(--c-muted);font-size:13px">暂无换届 Word 公文，点击右上角「上传换届 .docx」即可接入 Word 通用引擎。</p>';
                return;
            }
            grid.innerHTML = items.map(function (doc) {
                var meta = (doc.paragraphs_count || 0) + ' 段' + (doc.updated_at ? (' · ' + doc.updated_at.slice(0, 10)) : '');
                return '<div style="border:1px solid var(--c-line);border-radius:var(--r-ctrl);padding:16px;background:var(--c-surface);display:flex;flex-direction:column;justify-content:space-between;gap:12px">' +
                    '<div><div style="font-weight:600;font-size:14px;color:var(--c-ink);word-break:break-word;line-height:1.45">' + esc(doc.filename || doc.title) + '</div>' +
                    '<div style="font-size:12px;color:var(--c-muted);margin-top:6px;line-height:1.55">' + esc(doc.excerpt || '支持在线 A4 改字与原位导出 .docx') + '</div></div>' +
                    '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-top:10px;border-top:1px solid var(--c-line-2);font-size:12px;color:var(--c-muted)">' +
                    '<span style="white-space:nowrap">' + esc(meta) + '</span>' +
                    '<div style="display:flex;gap:8px;flex-shrink:0;align-items:center">' +
                    '<button type="button" class="sc-btn sc-btn--secondary" style="white-space:nowrap;flex-shrink:0" data-el-del-word="' + escAttr(doc.id) + '">删除</button>' +
                    '<a class="sc-btn sc-btn--secondary" style="white-space:nowrap;flex-shrink:0" href="/word-form/?tpl_id=' + encodeURIComponent(doc.id) + '">在线编辑 / A4 导出</a>' +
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
                    b.classList.toggle('sc-btn--primary', on);
                    b.classList.toggle('sc-btn--secondary', !on);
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
                ['elFlSubReps', 'elFlSubCand', 'elFlSubComm'].forEach(function (id) {
                    var b = document.getElementById(id);
                    if (!b) return;
                    var on = (id === pair[0]);
                    b.classList.toggle('sc-btn--primary', on);
                    b.classList.toggle('sc-btn--secondary', !on);
                });
                loadFl();
            });
        });

        var flSearch = document.getElementById('elFlSearch');
        if (flSearch) flSearch.addEventListener('input', function () {
            renderTable('elFlThead', 'elFlTbody', _flKind, _flData.headers || [], _flData.rows || [], this.value);
        });
        var cxSearch = document.getElementById('elCxSearch');
        if (cxSearch) cxSearch.addEventListener('input', function () {
            renderTable('elCxThead', 'elCxTbody', 'cx_review', _cxData.headers || [], _cxData.rows || [], this.value);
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

        document.getElementById('elExtWorkspace').addEventListener('click', function (evt) {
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
