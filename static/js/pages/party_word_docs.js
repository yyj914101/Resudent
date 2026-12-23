/* static/js/pages/party_word_docs.js — 158/183 党务活动独立挂载党建计划与学习方案（Word 通用引擎 module_key=party）
 * Patch 183：补齐 X-CSRF-Token 请求头（修复局域网上传 400）+ 原地拉起 WordWorkbench 抽屉（不再跳入民政）。
 */
(function () {
    'use strict';

    var API = {
        list: '/word-form/api/templates?module_key=party',
        upload: '/word-form/api/template/upload',
        delBase: '/word-form/api/template/'
    };

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function req(url, opts) {
        opts = opts || {};
        opts.credentials = 'same-origin';
        var method = (opts.method || 'GET').toUpperCase();
        if (method !== 'GET' && method !== 'HEAD') {
            opts.headers = Object.assign({ 'X-CSRF-Token': csrfToken() }, opts.headers || {});
        }
        return fetch(url, opts).then(function (r) {
            if (r.status === 401) { window.location.href = '/auth/login'; return null; }
            return r.json().catch(function () { return { success: false, msg: '响应解析失败' }; });
        }, function () {
            return { success: false, msg: '网络异常，请稍后重试' };
        });
    }

    function loadDocs() {
        var grid = document.getElementById('partyWordDocsGrid');
        if (!grid) return;
        req(API.list).then(function (body) {
            if (!body || !body.success) return;
            var items = body.data || [];
            var cnt = document.getElementById('partyWordDocsCount');
            if (cnt) cnt.textContent = items.length + ' 份';
            if (!items.length) {
                grid.innerHTML = '<p style="margin:0;color:var(--c-muted);font-size:13px">暂无党建工作计划或学习方案 .docx，点击右上角「上传党建 .docx」即可接入 Word 通用引擎。</p>';
                return;
            }
            grid.innerHTML = items.map(function (doc) {
                var meta = (doc.paragraphs_count || 0) + ' 段' + (doc.updated_at ? (' · ' + doc.updated_at.slice(0, 10)) : '');
                return '<div style="border:1px solid var(--c-line);border-radius:var(--r-ctrl);padding:16px;background:var(--c-surface);display:flex;flex-direction:column;justify-content:space-between;gap:12px">' +
                    '<div><div style="font-weight:600;font-size:14px;color:var(--c-ink);word-break:break-word;line-height:1.45">' + esc(doc.filename || doc.title) + '</div>' +
                    '<div style="font-size:12px;color:var(--c-muted);margin-top:6px;line-height:1.55">' + esc(doc.excerpt || '党建年度计划 / 学习方案，支持原地 A4 查阅、改字与原位导出') + '</div></div>' +
                    '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-top:10px;border-top:1px solid var(--c-line-2);font-size:12px;color:var(--c-muted)">' +
                    '<span style="white-space:nowrap">' + esc(meta) + '</span>' +
                    '<div style="display:flex;gap:8px;flex-shrink:0;align-items:center">' +
                    '<button type="button" class="sc-btn sc-btn--secondary" style="white-space:nowrap;flex-shrink:0" data-del-party-word="' + escAttr(doc.id) + '">删除</button>' +
                    '<button type="button" class="sc-btn sc-btn--secondary" style="white-space:nowrap;flex-shrink:0" data-open-party-word="' + escAttr(doc.id) + '" data-open-party-title="' + escAttr(doc.title || doc.filename || '') + '">原地查阅 / A4 导出</button>' +
                    '</div></div></div>';
            }).join('');
        });
    }

    function boot() {
        var grid = document.getElementById('partyWordDocsGrid');
        if (!grid) return;
        loadDocs();

        var input = document.getElementById('partyWordDocInput');
        if (input) {
            input.addEventListener('change', function () {
                if (!this.files || !this.files[0]) return;
                var fd = new FormData();
                fd.append('file', this.files[0]);
                fd.append('module_key', 'party');
                fd.append('category', 'plan');
                this.value = '';
                req(API.upload, { method: 'POST', body: fd }).then(function (body) {
                    showToast((body && body.success) ? '已上传党建计划至 Word 通用引擎' : ((body && (body.msg || body.message)) || '上传失败'),
                        (body && body.success) ? 'success' : 'warning');
                    if (body && body.success) loadDocs();
                });
            });
        }

        grid.addEventListener('click', function (evt) {
            var openBtn = evt.target.closest('[data-open-party-word]');
            if (openBtn) {
                var tid = openBtn.getAttribute('data-open-party-word');
                if (window.WordWorkbench && typeof window.WordWorkbench.open === 'function') {
                    window.WordWorkbench.open({
                        moduleKey: 'party',
                        moduleLabel: '党建工作 · 党务活动',
                        tplId: tid,
                        title: openBtn.getAttribute('data-open-party-title') || ''
                    });
                } else {
                    window.location.href = '/word-form/?tpl_id=' + encodeURIComponent(tid);
                }
                return;
            }
            var btn = evt.target.closest('[data-del-party-word]');
            if (!btn || !window.confirm('确认删除该党建 Word 文档？')) return;
            req(API.delBase + encodeURIComponent(btn.getAttribute('data-del-party-word')) + '/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: '{}'
            }).then(function (body) {
                showToast((body && body.success) ? '已删除文档' : ((body && (body.msg || body.message)) || '删除失败'),
                    (body && body.success) ? 'success' : 'warning');
                if (body && body.success) loadDocs();
            });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
