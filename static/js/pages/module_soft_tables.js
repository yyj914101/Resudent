/* module_soft_tables.js — 业务模块软表台账工作台公共组件（Patch 198）
 * 展示归属于指定 module_key / anchor_tab_key 的已建软表，并提供一键上传 Excel 建软表入口。
 * 与 module_word_docs.js 配套构成「软表台账 + Word 文档」双引擎工作台。
 */
(function (global) {
    'use strict';

    function esc(s) {
        if (s == null) return '';
        return String(s).replace(/[&<>"']/g, function (c) {
            return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
        });
    }

    function initModuleSoftTables(opts) {
        opts = opts || {};
        var container = document.getElementById(opts.containerId || '');
        if (!container) return null;

        var moduleKey = String(opts.moduleKey || '').trim();
        var anchorTabKey = String(opts.anchorTabKey || '').trim();
        var moduleLabel = String(opts.moduleLabel || '当前模块').trim();
        var uploadUrl = String(opts.uploadUrl || ('/dynatable/upload?module_key=' + encodeURIComponent(moduleKey) + (anchorTabKey ? '&anchor_tab_key=' + encodeURIComponent(anchorTabKey) : '')));

        var state = { items: [], keyword: '' };

        function apiUrl() {
            var qs = [];
            if (moduleKey) qs.push('module_key=' + encodeURIComponent(moduleKey));
            if (anchorTabKey) qs.push('anchor_tab_key=' + encodeURIComponent(anchorTabKey));
            return '/dynatable/api/list' + (qs.length ? ('?' + qs.join('&')) : '');
        }

        function renderShell() {
            container.innerHTML =
                '<div class="mst-head" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px;">' +
                    '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">' +
                        '<h3 style="margin:0;font-size:1.02rem;font-weight:600;color:var(--c-ink-1,#1e293b);">' +
                            '<i class="bi bi-table" style="margin-right:6px;color:var(--c-primary,#1d4ed8);"></i>' +
                            esc(moduleLabel) + '软表台账' +
                        '</h3>' +
                        '<span class="sc-badge" id="' + esc(opts.containerId) + '_count" style="font-size:12px;">加载中…</span>' +
                    '</div>' +
                    '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">' +
                        '<input type="text" class="sc-input" id="' + esc(opts.containerId) + '_search" placeholder="筛选台账名称…" style="width:190px;height:34px;">' +
                        '<button type="button" class="sc-btn sc-btn--secondary" id="' + esc(opts.containerId) + '_refresh" style="height:34px;">' +
                            '<i class="bi bi-arrow-clockwise"></i> 刷新' +
                        '</button>' +
                        '<a class="sc-btn sc-btn--primary" href="' + esc(uploadUrl) + '" style="height:34px;">' +
                            '<i class="bi bi-file-earmark-spreadsheet"></i> 上传 Excel 建软表' +
                        '</a>' +
                    '</div>' +
                '</div>' +
                '<div id="' + esc(opts.containerId) + '_body"></div>';

            var searchInput = document.getElementById(opts.containerId + '_search');
            var refreshBtn = document.getElementById(opts.containerId + '_refresh');
            if (searchInput) {
                searchInput.addEventListener('input', function () {
                    state.keyword = (searchInput.value || '').trim().toLowerCase();
                    renderList();
                });
            }
            if (refreshBtn) {
                refreshBtn.addEventListener('click', load);
            }
        }

        function renderList() {
            var body = document.getElementById(opts.containerId + '_body');
            var countEl = document.getElementById(opts.containerId + '_count');
            if (!body) return;

            var filtered = state.items.filter(function (it) {
                if (!state.keyword) return true;
                var hay = ((it.name || '') + ' ' + (it.group_name || '') + ' ' + (it.period_tag || '') + ' ' + (it.description || '')).toLowerCase();
                return hay.indexOf(state.keyword) >= 0;
            });

            if (countEl) {
                countEl.textContent = '共 ' + state.items.length + ' 张台账';
            }

            if (!state.items.length) {
                body.innerHTML =
                    '<div style="border:1px dashed var(--c-border,#cbd5e1);border-radius:10px;padding:28px 20px;text-align:center;background:var(--c-surface-subtle,#f8fafc);">' +
                        '<div style="font-size:14px;font-weight:600;color:var(--c-ink-1,#1e293b);margin-bottom:6px;">暂未建立' + esc(moduleLabel) + '软表台账</div>' +
                        '<div style="font-size:12.5px;color:var(--c-muted,#64748b);margin-bottom:14px;">直接上传现有 Excel 表格，系统自动识别表头并生成可录入、查询、导出的在线台账。</div>' +
                        '<a class="sc-btn sc-btn--primary" href="' + esc(uploadUrl) + '">' +
                            '<i class="bi bi-file-earmark-spreadsheet"></i> 上传 Excel 建立第一张软表' +
                        '</a>' +
                    '</div>';
                return;
            }

            if (!filtered.length) {
                body.innerHTML =
                    '<div style="padding:20px;text-align:center;font-size:13px;color:var(--c-muted,#64748b);">未找到匹配的软表台账</div>';
                return;
            }

            var rowsHtml = filtered.map(function (it, idx) {
                var meta = [];
                if (it.period_tag) meta.push(esc(it.period_tag));
                if (it.group_name) meta.push(esc(it.group_name));
                var metaStr = meta.length ? meta.join(' · ') : '—';
                var openUrl = '/dynatable/t/' + encodeURIComponent(it.code);
                return '<tr>' +
                    '<td style="text-align:center;color:var(--c-muted,#64748b);">' + (idx + 1) + '</td>' +
                    '<td><strong><a href="' + openUrl + '" style="color:var(--c-ink-1,#0f172a);text-decoration:none;">' + esc(it.name) + '</a></strong></td>' +
                    '<td style="color:var(--c-ink-3,#475569);">' + metaStr + '</td>' +
                    '<td style="text-align:center;">' + Number(it.field_count || 0) + ' 列</td>' +
                    '<td style="text-align:center;"><strong>' + Number(it.record_count || 0) + '</strong> 条</td>' +
                    '<td style="color:var(--c-muted,#64748b);font-size:12.5px;">' + esc(it.updated_at || '—') + '</td>' +
                    '<td style="text-align:right;white-space:nowrap;">' +
                        '<a class="sc-btn sc-btn--secondary" href="' + openUrl + '" style="padding:4px 12px;font-size:12.5px;">打开台账</a>' +
                    '</td>' +
                '</tr>';
            }).join('');

            body.innerHTML =
                '<div class="sc-table-wrap">' +
                    '<table class="sc-table">' +
                        '<thead class="sc-table__head">' +
                            '<tr>' +
                                '<th class="sc-table__th" style="width:52px;text-align:center;">序号</th>' +
                                '<th class="sc-table__th">台账名称</th>' +
                                '<th class="sc-table__th" style="width:160px;">期次 / 分组</th>' +
                                '<th class="sc-table__th" style="width:80px;text-align:center;">字段数</th>' +
                                '<th class="sc-table__th" style="width:88px;text-align:center;">数据量</th>' +
                                '<th class="sc-table__th" style="width:150px;">最近更新</th>' +
                                '<th class="sc-table__th" style="width:110px;text-align:right;">操作</th>' +
                            '</tr>' +
                        '</thead>' +
                        '<tbody>' + rowsHtml + '</tbody>' +
                    '</table>' +
                '</div>';
        }

        function load() {
            var countEl = document.getElementById(opts.containerId + '_count');
            if (countEl) countEl.textContent = '加载中…';
            fetch(apiUrl(), { credentials: 'same-origin' })
                .then(function (r) { return r.json(); })
                .then(function (resp) {
                    if (resp && resp.success && Array.isArray(resp.data)) {
                        state.items = resp.data;
                    } else {
                        state.items = [];
                    }
                    renderList();
                })
                .catch(function () {
                    state.items = [];
                    renderList();
                });
        }

        renderShell();
        load();

        return { reload: load };
    }

    global.initModuleSoftTables = initModuleSoftTables;
})(window);
