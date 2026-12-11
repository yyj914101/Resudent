/* softtable_anchor_bar.js — 软表 V2 方案 C：全站零侵入页头专属软表自动注入器（Patch 184） */
(function () {
    'use strict';

    var BAR_ID = 'stAnchorBar';
    var lastPath = '';
    var pendingTimer = null;

    function _esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function _normPath(p) {
        var s = String(p || '/').split('?')[0].split('#')[0].trim();
        if (!s) return '/';
        if (s !== '/' && s.endsWith('/')) s = s.slice(0, -1);
        return s;
    }

    function _removeExisting(root) {
        var old = (root || document).querySelector('#' + BAR_ID);
        if (old && old.parentNode) old.parentNode.removeChild(old);
    }

    function _buildBarEl(anchor, tables) {
        var bar = document.createElement('div');
        bar.id = BAR_ID;
        bar.className = 'st-anchor-bar';
        bar.setAttribute('data-anchor-key', anchor.anchor_key || '');

        var itemsHtml = '';
        if (tables.length <= 3) {
            itemsHtml = tables.map(function (t) {
                var meta = (t.sub_count > 1 ? (t.sub_count + '表 · ') : '') + (t.row_count || 0) + '行';
                return '<a class="st-anchor-pill" href="' + _esc(t.url) + '" title="' + _esc(t.name) + '">' +
                    '<i class="bi bi-table" aria-hidden="true"></i>' +
                    '<span class="st-anchor-pill__name">' + _esc(t.name) + '</span>' +
                    '<span class="st-anchor-pill__meta">' + _esc(meta) + '</span>' +
                '</a>';
            }).join('');
        } else {
            var headTwo = tables.slice(0, 2).map(function (t) {
                return '<a class="st-anchor-pill" href="' + _esc(t.url) + '" title="' + _esc(t.name) + '">' +
                    '<i class="bi bi-table" aria-hidden="true"></i>' +
                    '<span class="st-anchor-pill__name">' + _esc(t.name) + '</span>' +
                    '<span class="st-anchor-pill__meta">' + (t.row_count || 0) + '行</span>' +
                '</a>';
            }).join('');
            var menuHtml = tables.map(function (t) {
                var subParts = [];
                if (t.period_tag) subParts.push('期次：' + t.period_tag);
                if (t.sub_count > 1) subParts.push(t.sub_count + ' 张子表');
                return '<a class="st-anchor-menu__item" href="' + _esc(t.url) + '">' +
                    '<div>' +
                        '<div class="st-anchor-menu__name"><i class="bi bi-table" aria-hidden="true"></i> ' + _esc(t.name) + '</div>' +
                        (subParts.length ? '<div class="st-anchor-menu__sub">' + _esc(subParts.join(' · ')) + '</div>' : '') +
                    '</div>' +
                    '<span class="st-anchor-menu__badge">' + (t.row_count || 0) + ' 行</span>' +
                '</a>';
            }).join('');
            itemsHtml = headTwo +
                '<div class="st-anchor-dropdown">' +
                    '<button type="button" class="st-anchor-pill st-anchor-pill--more" data-st-anchor-toggle="1" aria-expanded="false">' +
                        '全部关联软表 (' + tables.length + ') ▾' +
                    '</button>' +
                    '<div class="st-anchor-menu" hidden>' + menuHtml + '</div>' +
                '</div>';
        }

        var uploadUrl = '/dynatable/upload?module_key=' + encodeURIComponent(anchor.module_key || '') +
            '&anchor_tab_key=' + encodeURIComponent(anchor.anchor_key || '');
        bar.innerHTML =
            '<div class="st-anchor-bar__left">' +
                '<span class="st-anchor-bar__tag"><i class="bi bi-stars" aria-hidden="true"></i>「' + _esc(anchor.label || '') + '」专属软表</span>' +
                itemsHtml +
            '</div>' +
            '<div class="st-anchor-bar__right">' +
                '<a class="st-anchor-add" href="' + _esc(uploadUrl) + '">＋ 挂新软表到此</a>' +
            '</div>';
        return bar;
    }

    // 页头选择器：通用页头 .sc-page-head + 文明实践站自有页头 .cv-head（该页无通用页头/胶囊，
    // 补丁原只认 .sc-page-head / .sc-chips → 挂到「文明实践站」锚点的表页头条永不出现、全站无入口）
    var HEAD_SEL = '.sc-page-head, .cv-head';
    var CHIP_SEL = '.sc-chips';

    // 条子落点：「页头（主标题）+ 模块胶囊」整块之下、业务内容之上。站内两种页序并存：
    // 民政系「页头 → 胶囊」，党建 / 综治 / 社保 / 居民系「胶囊 → 页头」——取文档序靠后的那个之后插入
    //（补丁原「优先胶囊之后」在胶囊在前的页面会把条子插到主标题上方）。
    function _findTarget(container) {
        var chips = container.querySelector(CHIP_SEL);
        var heads = container.querySelectorAll(HEAD_SEL);
        var pageHead = heads.length ? heads[0] : null;
        var target = pageHead || chips;
        if (chips && pageHead && (pageHead.compareDocumentPosition(chips) & Node.DOCUMENT_POSITION_FOLLOWING)) {
            target = chips;
        }
        return target;
    }

    function _injectBar(root, anchor, tables) {
        _removeExisting(root);
        if (!anchor || !tables || !tables.length) return;
        var container = root || document.getElementById('contentArea') || document.body;
        if (!container) return;
        var target = _findTarget(container);
        if (!target || !target.parentNode) return;
        var bar = _buildBarEl(anchor, tables);
        target.parentNode.insertBefore(bar, target.nextSibling);
    }

    function refresh(force) {
        var path = _normPath(window.location.pathname);
        if (path.indexOf('/dynatable') === 0 || path.indexOf('/login') === 0) {
            _removeExisting(document.getElementById('contentArea'));
            lastPath = path;
            return;
        }
        var container = document.getElementById('contentArea') || document.body;
        if (!container || !_findTarget(container)) {
            return;
        }
        if (!force && path === lastPath && container.querySelector('#' + BAR_ID)) {
            return;
        }
        lastPath = path;
        var url = '/dynatable/api/anchored?path=' + encodeURIComponent(path);
        fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (resp) { return resp.ok ? resp.json() : null; })
            .then(function (res) {
                if (!res || !res.success || !res.data) return;
                if (_normPath(window.location.pathname) !== path) return;
                _injectBar(container, res.data.anchor, res.data.tables || []);
            })
            .catch(function () {});
    }

    function scheduleRefresh() {
        if (pendingTimer) clearTimeout(pendingTimer);
        pendingTimer = setTimeout(function () { refresh(true); }, 60);
    }

    // 折叠下拉开关与外部点击关闭
    document.addEventListener('click', function (e) {
        var toggle = e.target.closest('[data-st-anchor-toggle="1"]');
        if (toggle) {
            var wrap = toggle.closest('.st-anchor-dropdown');
            var menu = wrap && wrap.querySelector('.st-anchor-menu');
            if (menu) {
                var willOpen = menu.hidden;
                menu.hidden = !willOpen;
                toggle.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
            }
            return;
        }
        document.querySelectorAll('.st-anchor-menu:not([hidden])').forEach(function (m) {
            if (!m.contains(e.target)) {
                m.hidden = true;
                var btn = m.parentNode && m.parentNode.querySelector('[data-st-anchor-toggle="1"]');
                if (btn) btn.setAttribute('aria-expanded', 'false');
            }
        });
    });

    var _booted = false;
    function boot() {
        if (_booted) return;
        _booted = true;
        refresh(true);
        var contentArea = document.getElementById('contentArea');
        if (contentArea && typeof MutationObserver === 'function') {
            var obs = new MutationObserver(function (mutations) {
                for (var i = 0; i < mutations.length; i++) {
                    var added = mutations[i].addedNodes;
                    for (var j = 0; j < added.length; j++) {
                        if (added[j].nodeType === 1 && added[j].id !== BAR_ID) {
                            scheduleRefresh();
                            return;
                        }
                    }
                }
            });
            obs.observe(contentArea, { childList: true });
        }
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }

    window.addEventListener('popstate', scheduleRefresh);
    window.SofttableAnchorBar = { refresh: refresh };
})();
