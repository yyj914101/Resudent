/* spa.js — 壳层运行时（011：自 base.html 内联 <script> 外移）
 *
 * 组成（严格保持原内联顺序，执行时序等价）：
 *   ① CSRF 前端自动携带（原第 1 个内联 script）
 *   ② 侧栏权限菜单 + 标签栏 + 伪 SPA 导航（原第 2 个；权限表改读 window.__SPA_CFG__）
 *   ③ showProfile（原第 3 个）
 *
 * 约束：
 *   - 全局函数名与签名保持不变（各页内联事件直接依赖这些全局符号）
 *   - 值等价搬运，零行为变更
 *   - 引入位置：base.html 的 {% block extra_js %} 之后（与原内联块位置一致，避免覆盖顺序反转）
 */

/* P2-1 整改：CSRF 前端自动携带。
   1) jQuery AJAX → 统一注入 X-CSRF-Token 头（ajaxSend 全局钩子，不被单次 beforeSend 覆盖）
   2) 原生 fetch → 包装统一注入 X-CSRF-Token 头（import_wizard.js 等原生 fetch 场景）
   3) 传统 form submit → 提交前自动补 hidden input[name=csrf_token]（事件委托，兼容 SPA 动态表单）
*/
(function () {
    function csrfToken() {
        var m = document.querySelector('meta[name="csrf-token"]');
        return m ? m.getAttribute('content') : '';
    }
    // 1) jQuery AJAX
    if (window.jQuery) {
        jQuery(document).ajaxSend(function (event, xhr, settings) {
            var method = (settings.type || 'GET').toUpperCase();
            if (['POST', 'PUT', 'PATCH', 'DELETE'].indexOf(method) >= 0) {
                xhr.setRequestHeader('X-CSRF-Token', csrfToken());
            }
        });
    }
    // 2) 原生 fetch 包装（仅补状态变更方法的 token 头）
    var _origFetch = window.fetch;
    if (_origFetch) {
        window.fetch = function (url, opts) {
            opts = opts || {};
            var method = (opts.method || 'GET').toUpperCase();
            if (['POST', 'PUT', 'PATCH', 'DELETE'].indexOf(method) >= 0) {
                var headers = new Headers(opts.headers || {});
                if (!headers.has('X-CSRF-Token')) {
                    headers.set('X-CSRF-Token', csrfToken());
                }
                opts.headers = headers;
            }
            return _origFetch.call(this, url, opts);
        };
    }
    // 3) 传统 form submit 自动注入（事件委托，兼容 SPA 动态加载的表单）
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!form || form.tagName !== 'FORM') return;
        if (form.querySelector('input[name="csrf_token"]')) return;
        var input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'csrf_token';
        input.value = csrfToken();
        form.appendChild(input);
    }, true);
})();

function applyRoleMenuPermissions() {
    var cfg = window.__SPA_CFG__ || {};
    if (cfg.isAdmin) return;
    var rules = cfg.menuRules || [];
    rules.forEach(function(rule) {
        if (!rule[1]) {
            $('#menu').find(rule[0]).closest('li').remove();
        }
    });
    $('#menu .collapse').each(function() {
        var box = $(this);
        if (box.find('li').length === 0) {
            $('a[href="#' + box.attr('id') + '"]').closest('li').remove();
        }
    });
    /* 073 扁平组收空：某组条目被上方规则删空后整组隐藏——组标题 .sc-sidebar__label
       是 h4 不是 li，级联删命中不到它，不收空会留「孤儿组标题 + 空 ul」。
       含 .collapse 的组是 D-22 回退态（两层）结构，由上一段存量级联语义处理，此处跳过。
       评估见 docs/design/073-侧栏扁平化-spa.js依赖评估-2026-11-02.md。 */
    $('#menu .sc-sidebar__group').each(function() {
        var group = $(this);
        if (group.find('.collapse').length) return;
        group.toggleClass('d-none', group.find('li').length === 0);
    });
}

// Keep sidebar menu open based on current URL
$(function(){
    applyRoleMenuPermissions();
    var path=window.location.pathname;
    function normalizeMenuPath(v) {
        var a = document.createElement('a');
        a.href = v;
        var p = a.pathname || '/';
        return p.length > 1 ? p.replace(/\/+$/, '') : p;
    }
    $('#menu .collapse').each(function(){
        var current = normalizeMenuPath(path);
        var hasActive=$(this).find('a[href]').filter(function(){return normalizeMenuPath($(this).attr('href')) === current;}).length>0;
        if(hasActive)$(this).addClass('show');
    });
    /* 016：原「Prevent parent collapse when clicking child links」直绑 stopPropagation 已删——
       它掐断冒泡致 document 上的 click.spaNav / click.tabRecord 永不触发（子链接整页跳转根因）。
       折叠触发器仅 Bootstrap document 级委托 [data-bs-toggle="collapse"]，子链接不匹配该选择器
       且不嵌于父链接内部，点子链接本就不会折叠父菜单，守卫无的放矢。 */
});

// ═══ 顶部标签栏 ═══
var TAB_STORAGE_KEY = 'app_tabs_v2';
var TAB_MAX = 8;
var TAB_PATH_TITLES = {
    '/medical-insurance': '\u533b\u4fdd\u7f34\u8d39',
    '/medical-insurance/': '\u533b\u4fdd\u7f34\u8d39'
};
var TAB_PATH_ICONS = {
    '/medical-insurance': 'bi-clipboard2-pulse',
    '/medical-insurance/': 'bi-clipboard2-pulse'
};
var TAB_ICONS = {
    '首页': 'bi-house-door',
    '居民查询': 'bi-search', '新增居民': 'bi-person-plus', '务工信息': 'bi-briefcase', '风险排查': 'bi-exclamation-triangle',
    '低保人员查询': 'bi-heart-pulse', '残疾人查询': 'bi-person-wheelchair', '关爱对象': 'bi-heart',
    '组织架构': 'bi-diagram-3', '党员管理': 'bi-flag',
    '待办提醒': 'bi-bell',
    '地力补贴': 'bi-cash-coin', '公益岗查询': 'bi-briefcase',
    '综治调解': 'bi-chat-dots',
    '证明开具': 'bi-file-text', '死亡上报': 'bi-heartbreak',
    '死亡名单对账': 'bi-clipboard-check',
    '用户管理': 'bi-people-gear', '角色管理': 'bi-shield', '界面设置': 'bi-palette',
    '字典管理': 'bi-book', '通知配置': 'bi-bell', '数据库安全': 'bi-database-gear',
    '操作日志': 'bi-journal-text',
};

function normalizeTabPath(key) {
    if (!key) return '/';
    return key.length > 1 ? key.replace(/\/+$/, '') : key;
}

function normalizeTabTitle(key, title) {
    var normalized = normalizeTabPath(key);
    return TAB_PATH_TITLES[normalized] || TAB_PATH_TITLES[normalized + '/'] || title || '\u9875\u9762';
}

function normalizeStoredTabs(tabs) {
    return (tabs || []).map(function(t) {
        t.title = normalizeTabTitle(t.key, t.title);
        return t;
    });
}

/* 032：标签按权限黑名单过滤（window.__SPA_CFG__.menuRules 唯一真源）。
   仅删除 bool=false 规则命中的标签；不匹配任何规则的路径一律放行
   （menuRules 仅显式规则，dashboard/详情页等不在其中，不得误删）。 */
function filterTabsByPermission(tabs) {
    var cfg = window.__SPA_CFG__ || {};
    var rules = cfg.menuRules || [];
    var denied = [];
    var hrefRe = /a\[href="([^"]+)"\]/;
    rules.forEach(function(rule) {
        if (rule[1]) return;  // 仅取显式 false 规则
        var m = hrefRe.exec(rule[0]);
        if (!m) return;
        var a = document.createElement('a');
        a.href = m[1];
        var p = a.pathname || '/';
        p = p.length > 1 ? p.replace(/\/+$/, '') : p;
        denied.push(p);
    });
    if (!denied.length) return tabs;
    return (tabs || []).filter(function(t) {
        return denied.indexOf(normalizeTabPath(t.key)) === -1;
    });
}

function getTabIcon(t) {
    var normalized = normalizeTabPath(t.key);
    return TAB_PATH_ICONS[normalized] || TAB_PATH_ICONS[normalized + '/'] || TAB_ICONS[t.title] || 'bi-file-earmark';
}

function getTabId(href) {
    var a = document.createElement('a'); a.href = href;
    return a.pathname || '/';
}

function getCurrentTabKey() {
    return window.location.pathname;
}

function initTabs() {
    // 032：normalizeStoredTabs 之后、saveTabs 之前过滤，被删标签回写后不再复活
    var tabs = filterTabsByPermission(normalizeStoredTabs(loadTabs()));
    var currentKey = getCurrentTabKey();
    var currentTitle = normalizeTabTitle(currentKey, $('#pageTitle').text().trim() || document.title || '\u9996\u9875');
    
    var exists = tabs.some(function(t) { return normalizeTabPath(t.key) === normalizeTabPath(currentKey); });
    if (!exists && currentKey !== '/auth/login') {
        tabs.push({ key: currentKey, title: currentTitle, time: Date.now() });
    }
    
    var seen = {};
    tabs = tabs.filter(function(t) {
        var k = normalizeTabPath(t.key);
        if (seen[k]) return false;
        seen[k] = true;
        return true;
    }).slice(-TAB_MAX);
    
    saveTabs(tabs);
    renderTabs(currentKey);
}

function loadTabs() {
    try {
        return normalizeStoredTabs(JSON.parse(sessionStorage.getItem(TAB_STORAGE_KEY)) || []);
    } catch(e) { return []; }
}

function saveTabs(tabs) {
    try { sessionStorage.setItem(TAB_STORAGE_KEY, JSON.stringify(tabs)); } catch(e) {} // 隐私模式/配额满写失败，静默降级（标签仅会话内便利，非关键）
}

var _scNavHistory = [];
function _pushNavHistory(key) {
    var norm = normalizeTabPath(key || getCurrentTabKey());
    if (!norm) return;
    if (_scNavHistory.length === 0 || _scNavHistory[_scNavHistory.length - 1] !== norm) {
        _scNavHistory.push(norm);
        if (_scNavHistory.length > 20) _scNavHistory.shift();
    }
    var prevBtn = document.getElementById('btnTopbarPrev');
    if (prevBtn) prevBtn.disabled = _scNavHistory.length < 2;
}

function renderTabs(activeKey) {
    // 032：渲染前按权限过滤并回写（黑名单式；防止登出后残留标签复活）
    // Patch 192B：撤除占行 #tabBar，统一收敛至顶栏「← 上一页 + 最近访问（最多 8 项）」下拉
    var tabs = filterTabsByPermission(normalizeStoredTabs(loadTabs()));
    if (tabs.length > TAB_MAX) tabs = tabs.slice(-TAB_MAX);
    saveTabs(tabs);
    _pushNavHistory(activeKey || getCurrentTabKey());

    $('#tabBar').addClass('d-none');
    $('#tabScroll').html('');

    var countEl = document.getElementById('topbarRecentCount');
    if (countEl) countEl.textContent = String(tabs.length);

    $('#btnTopbarPrev').off('click.prev').on('click.prev', function() {
        if (_scNavHistory.length < 2) return;
        _scNavHistory.pop();
        var prevKey = _scNavHistory[_scNavHistory.length - 1];
        if (prevKey) loadPage(prevKey);
    });

    $('#btnClearRecentTabs').off('click.clear').on('click.clear', function(e) {
        e.stopPropagation();
        var cur = normalizeTabPath(getCurrentTabKey());
        var kept = loadTabs().filter(function(t) { return normalizeTabPath(t.key) === cur; });
        saveTabs(kept);
        renderTabs(getCurrentTabKey());
    });

    var $list = $('#topbarRecentList');
    if (!$list.length) return;
    if (!tabs.length) {
        $list.html('<div class="px-2 py-2 text-muted small">暂无最近访问记录</div>');
        return;
    }

    var normActive = normalizeTabPath(activeKey || getCurrentTabKey());
    var html = '';
    tabs.slice().reverse().forEach(function(t) {
        var isAct = normalizeTabPath(t.key) === normActive;
        var icon = getTabIcon(t);
        html += '<div class="sc-recent-item' + (isAct ? ' is-active' : '') + '">' +
            '<button type="button" class="sc-recent-item__main" data-key="' + escAttr(t.key) + '">' +
              '<i class="bi ' + icon + '" aria-hidden="true"></i>' +
              '<span class="sc-recent-item__title">' + esc(t.title) + '</span>' +
            '</button>' +
            (isAct ? '' : '<button type="button" class="sc-recent-item__close" data-close-key="' + escAttr(t.key) + '" title="移除">&times;</button>') +
            '</div>';
    });
    $list.html(html);

    $list.off('click.recent').on('click.recent', '.sc-recent-item__main', function(e) {
        e.stopPropagation();
        var key = $(this).data('key');
        if (key && normalizeTabPath(key) !== normalizeTabPath(getCurrentTabKey())) {
            loadPage(key);
        }
        var btn = document.getElementById('btnTopbarRecent');
        if (btn && window.bootstrap && bootstrap.Dropdown) {
            var inst = bootstrap.Dropdown.getInstance(btn);
            if (inst) inst.hide();
        }
    }).on('click.recent', '.sc-recent-item__close', function(e) {
        e.stopPropagation();
        var k = $(this).data('close-key');
        if (k) closeTab(k);
    });
}

function closeTab(key) {
    var tabs = loadTabs();
    var idx = tabs.findIndex(function(t) { return t.key === key; });
    if (idx === -1) return;
    tabs.splice(idx, 1);
    saveTabs(tabs);
    renderTabs(getCurrentTabKey());
    
    if (key === getCurrentTabKey() && tabs.length > 0) {
        var target = tabs[Math.min(idx, tabs.length - 1)];
        loadPage(target.key);
    } else if (key === getCurrentTabKey()) {
        loadPage('/');
    }
}

// 菜单点击 → 记录标签页（仅记录实际页面，不记录折叠展开）
$(document).off('click.tabRecord', '.sidebar-menu a.nav-link[href]').on('click.tabRecord', '.sidebar-menu a.nav-link[href]', function(e) {
    var $this = $(this);
    var href = $this.attr('href');
    if (!href || href === '#' || href.indexOf('javascript:') === 0) return;
    if ($this.attr('data-bs-toggle') === 'collapse') return;
    if (href.indexOf('http') === 0) return;
    
    var key = getTabId(href);
    var title = $(this).text().trim() || '页面';
    title = title.replace(/[\n\r]/g, '').trim();
    title = normalizeTabTitle(key, title);
    
    var tabs = loadTabs();
    var exists = tabs.some(function(t) { return normalizeTabPath(t.key) === normalizeTabPath(key); });
    if (!exists) {
        tabs.push({ key: key, title: title, time: Date.now() });
        var seen = {};
        tabs = tabs.filter(function(t) {
            var k = normalizeTabPath(t.key);
            if (seen[k]) return false;
            seen[k] = true;
            return true;
        }).slice(-TAB_MAX);
        saveTabs(tabs);
    }
});

// Init on page load
$(function() {
    initTabs();
});


// ============================================================
//  菜单 SPA 导航 — AJAX 局部加载，无整页刷新
// ============================================================

var SPA_GLOBAL_SCRIPTS = [
    'jquery.min.js', 'bootstrap.bundle.min.js', 'js/app.js', 'js/crud.js', 'js/spa.js', 'js/shell.js',
    'driver.js.iife.js', 'js/tour_registry.js',
    'bootstrap.min.css', 'bootstrap-icons'
];

// GLB-02：壳层全局样式白名单。页面级 extra_css 之外的样式才由 SPA 注入；
// 这些链接在 base.html 已随整页加载，重复注入会打乱层叠顺序。
var SPA_GLOBAL_STYLES = [
    'bootstrap.min.css', 'adminlte.min.css', 'bootstrap-icons',
    'css/tokens.css', 'css/app.css', 'css/shell.css',
    'css/components.css', 'css/components/word_workbench.css',
    'css/skeleton.css', 'lib/driver.css', 'css/tour.css',
    'css/components/softtable_anchor_bar.css',
    'css/components/simple_import_modal.css'
];

function isGlobalScript(src) {
    if (!src) return false;
    return SPA_GLOBAL_SCRIPTS.some(function(s) { return src.indexOf(s) !== -1; });
}

function isGlobalStyle(href) {
    if (!href) return false;
    return SPA_GLOBAL_STYLES.some(function(s) { return href.indexOf(s) !== -1; });
}

function hasPageStyle(url) {
    var found = false;
    $('link[rel="stylesheet"]').each(function() {
        if (this.href === url) { found = true; return false; }
    });
    return found;
}

/** Patch 215：先预加载新页页面级 CSS，待全部 onload（或 300ms 超时兜底）后再由调用方同帧原子替换 DOM 并移除旧页 CSS，彻底消除双 UI 闪烁（FOUC）。 */
function preparePageStyles($parsed, onReady, isCurrentRequest) {
    var oldLinks = $('head link[data-spa-page-css="1"]');
    var keepHrefs = {};
    var newLinks = [];
    var pendingCount = 0;

    if (isCurrentRequest) {
        $('head link[data-spa-page-css="pending"]').remove();
    }

    $parsed.find('link[rel="stylesheet"][href]').each(function() {
        var raw = $(this).attr('href') || '';
        if (!raw || isGlobalStyle(raw)) return;
        var a = document.createElement('a');
        a.href = raw;
        if (!/^https?:$/.test(a.protocol)) return;
        keepHrefs[a.href] = true;
        if (hasPageStyle(a.href)) return;
        var link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = a.href;
        link.setAttribute('data-spa-page-css', 'pending');
        newLinks.push(link);
    });

    var finished = false;
    function commit() {
        if (finished) return;
        finished = true;
        if (isCurrentRequest && !isCurrentRequest()) {
            newLinks.forEach(function(link) { $(link).remove(); });
            return;
        }
        newLinks.forEach(function(link) { link.setAttribute('data-spa-page-css', '1'); });
        oldLinks.each(function() {
            if (!keepHrefs[this.href]) $(this).remove();
        });
        $('head style[data-spa-inline-style="1"]').remove();
        $parsed.find('style').each(function() {
            if ($(this).closest('#contentArea').length) return;
            var cssText = $(this).text() || '';
            if (!cssText.trim()) return;
            var st = document.createElement('style');
            if (this.id) st.id = this.id;
            st.setAttribute('data-spa-inline-style', '1');
            st.textContent = cssText;
            document.head.appendChild(st);
        });
        if (onReady) onReady();
    }

    if (!newLinks.length) {
        commit();
        return;
    }

    pendingCount = newLinks.length;
    var guardTimer = setTimeout(commit, 300);
    function oneDone() {
        pendingCount -= 1;
        if (pendingCount <= 0) {
            clearTimeout(guardTimer);
            commit();
        }
    }
    newLinks.forEach(function(link) {
        link.onload = oneDone;
        link.onerror = oneDone;
        document.head.appendChild(link);
    });
}

function injectPageStyles($parsed) {
    preparePageStyles($parsed, null);
}

/** Patch 215：顶部 2px 轻进度条替代清屏白板转圈，加载期间保留上一页画面，零白屏跳动 */
function _ensureSpaProgressBar() {
    var bar = document.getElementById('scSpaProgressBar');
    if (!bar) {
        bar = document.createElement('div');
        bar.id = 'scSpaProgressBar';
        bar.style.cssText = 'position:fixed;top:0;left:0;height:2px;width:0;background:#2563eb;z-index:9999;pointer-events:none;transition:width 0.18s ease,opacity 0.18s ease;opacity:0;';
        document.body.appendChild(bar);
    }
    return bar;
}

function showContentLoading() {
    var $area = $('#contentArea');
    $area.data('spa-scroll', window.scrollY);
    var bar = _ensureSpaProgressBar();
    bar.style.opacity = '1';
    bar.style.width = '68%';
}

function hideContentLoading() {
    var bar = document.getElementById('scSpaProgressBar');
    if (!bar) return;
    bar.style.width = '100%';
    setTimeout(function() {
        bar.style.opacity = '0';
        setTimeout(function() { bar.style.width = '0'; }, 180);
    }, 80);
}

/** 197 SPA 切页竞态守卫：模块级请求序号，仅最新一次 loadPage 的响应允许落地。
 *  无序快速点击侧栏时，先发请求的页面后返回，其响应会在新页面内容写入后
 *  继续执行页面脚本——被替换掉的 DOM 使 querySelector 返回 null，页面脚本
 *  访问 .classList 等属性即抛 TypeError。过期响应在此处直接丢弃。 */
var SPA_NAV_SEQ = 0;

/** AJAX 加载页面内容替换到 contentArea */
function loadPage(url, pushState, skipRecord) {
    if (!url || url === '#' || url.indexOf('javascript:') === 0) return;
    var seq = ++SPA_NAV_SEQ;
    var a = document.createElement('a'); a.href = url;
    var fullUrl = a.href;
    var pathname = a.pathname;
    var localUrl = pathname + (a.search || '');

    // 仅同源页面允许进入碎片加载；外链和下载类地址统一走浏览器整页导航。
    if (a.origin && window.location.origin && a.origin !== window.location.origin) {
        window.location.href = fullUrl;
        return;
    }

    // 登录退出等整页跳转
    if (pathname.indexOf('/auth/') === 0 || pathname.indexOf('/logout') >= 0) {
        window.location.href = fullUrl; return;
    }

    showContentLoading();

    $.ajax({
        url: fullUrl,
        type: 'GET',
        headers: { 'X-SPA-Fragment': '1' }
    }).done(function(html) {
        if (seq !== SPA_NAV_SEQ) return; // 197：过期响应丢弃，不写 DOM、不执行页面脚本
        var $parsed = $('<div>').html(html);
        // 提取主内容区
        var $newContent = $parsed.find('#contentArea').first();
        if (!$newContent.length) {
            $newContent = $parsed.find('.container-fluid.p-3').first();
        }
        if (!$newContent.length) {
            hideContentLoading();
            window.location.href = fullUrl; return;
        }

        var contentHtml = $newContent.html();
        var newTitle = $parsed.filter('title').text() || $parsed.find('title').text() || '';
        var newPageTitle = $parsed.find('#pageTitle').text().trim();

        // 提取页面专用脚本
        var scripts = [];
        $parsed.find('script').each(function() {
            var $s = $(this);
            var src = $s.attr('src') || '';
            var code = $s.html() || '';
            if (isGlobalScript(src)) return;
            if (!src && !code.trim()) return;
            scripts.push({ src: src, code: code });
        });

        // Patch 215：先等新页 CSS 加载就绪，再同帧原子替换 DOM，消除先画旧/裸 UI 再跳变
        preparePageStyles($parsed, function() {
            if (seq !== SPA_NAV_SEQ) {
                $('head link[data-spa-page-css="pending"]').remove();
                return;
            }
            if (newPageTitle) {
                $('#pageTitle').text(newPageTitle);
            }

            // 清理当前页面可能展开的 driver.js 引导遮罩，防止跨页残留
            if (window.ResudentTour && typeof window.ResudentTour.destroy === 'function') { window.ResudentTour.destroy(); }
            // R-06：替换内容前触发页级 teardown，清理上一页残留的定时器/轮询
            if (typeof window.__SPA_TEARDOWN__ === 'function') { try { window.__SPA_TEARDOWN__(); } catch (e) {} }
            window.__SPA_TEARDOWN__ = null;
            if (window.SC && typeof window.SC.clearPageGlobals === 'function') { window.SC.clearPageGlobals(); }

            // 原子替换内容
            $('#contentArea').html(contentHtml);
            hideContentLoading();

            // 更新标题
            if (newTitle) document.title = newTitle;
            updateNavbarTitle();

            // 执行页面脚本
            executeScripts(scripts, function() {
                // 标签栏更新
                if (!skipRecord) initTabs();
                // 恢复滚动位置
                var savedScroll = $('#contentArea').data('spa-scroll');
                if (savedScroll !== undefined) window.scrollTo(0, savedScroll);
                // 刷新本页操作指引按钮与首次进入自动提示
                if (window.ResudentTour && typeof window.ResudentTour.onRouteChange === 'function') { window.ResudentTour.onRouteChange(); }
                // 供全局组件感知 SPA 内容区已完成替换与页面脚本重放；
                // 直接整页加载时组件由 DOMContentLoaded 初始化，两条路径保持幂等。
                try {
                    document.dispatchEvent(new CustomEvent('sc:spa-content-loaded', {
                        detail: { path: localUrl }
                    }));
                } catch (e) {}
            });

            // 更新地址栏
            if (pushState !== false) {
                history.pushState({ path: localUrl }, '', localUrl);
            }

            // 重新高亮当前菜单
            highlightCurrentMenu(pathname);

            // bug1（2026-11-09）：窄视口换页即收起移动抽屉。
            if (window.innerWidth < 992 && document.body.classList.contains('sidebar-open')) {
                document.body.classList.remove('sidebar-open');
            }
        }, function() { return seq === SPA_NAV_SEQ; });
    }).fail(function() {
        if (seq !== SPA_NAV_SEQ) return; // 197：过期请求的失败不触发整页跳转，避免打断更新页面
        hideContentLoading();
        window.location.href = fullUrl;
    });
}

/** 024 IIFE 根治：外部页面脚本源码缓存 + new Function 作用域重放。
 *  原实现每次切页向 body 追加 <script src> 全局执行——页面脚本顶层声明在全局
 *  作用域二次声明即抛 SyntaxError（const/let），且 script 标签随切页无限堆积。
 *  改为按 src 缓存源码文本，每次进页在全新函数作用域重放：
 *  - pages 页面脚本已 IIFE 化并显式导出内联事件所需符号（window.xxx），重放即重置页面状态；
 *  - /lib/ 第三方库（UMD 挂 window，幂等）只重放一次，避免每次进页重跑大体积库；
 *  - 标签零追加，全局作用域零污染。 */
var SPA_SCRIPT_TEXT_CACHE = {};   // src -> 源码文本
var SPA_SCRIPT_FN_CACHE = {};     // Patch 244: src -> 已编译 Function（二次进页不再重编译）
var SPA_INLINE_FN_CACHE = {};     // Patch 244: 内联源码 -> 已编译 Function
var SPA_LIB_PLAYED = {};          // /lib/ 库只重放一次

function compileScriptText(code, url) {
    try { return new Function(code); }
    catch (e) { console.warn('SPA script:', url, e); return null; }
}

function replayScriptText(code, url) {
    var fn = SPA_SCRIPT_FN_CACHE[url];
    if (!fn) {
        fn = compileScriptText(code, url);
        if (!fn) return;
        SPA_SCRIPT_FN_CACHE[url] = fn;
    }
    try { fn(); }
    catch (e) { console.warn('SPA script:', url, e); }
}

function runInlineScript(code) {
    var fn = SPA_INLINE_FN_CACHE[code];
    if (!fn) {
        fn = compileScriptText(code, 'inline');
        if (!fn) return;
        SPA_INLINE_FN_CACHE[code] = fn;
    }
    try { fn(); }
    catch (e) { console.warn('SPA script:', e); }
}

function loadExternalScript(url, done) {
    if (Object.prototype.hasOwnProperty.call(SPA_SCRIPT_TEXT_CACHE, url)) {
        if (!(url.indexOf('/lib/') >= 0 && SPA_LIB_PLAYED[url])) {
            if (url.indexOf('/lib/') >= 0) SPA_LIB_PLAYED[url] = true;
            replayScriptText(SPA_SCRIPT_TEXT_CACHE[url], url);
        }
        done();
        return;
    }
    $.ajax({
        url: url,
        type: 'GET',
        dataType: 'text',   // 显式 text：防止 jQuery 把 .js 自动当 script 执行破坏作用域隔离
        cache: true,
        success: function (text) {
            SPA_SCRIPT_TEXT_CACHE[url] = text;
            if (url.indexOf('/lib/') >= 0) SPA_LIB_PLAYED[url] = true;
            replayScriptText(text, url);
            done();
        },
        error: function () {
            console.warn('SPA script load fail:', url);
            done();
        }
    });
}

/** 逐条执行页面脚本 */
function executeScripts(scripts, callback) {
    var idx = 0;
    function next() {
        if (idx >= scripts.length) {
            if (callback) callback(); return;
        }
        var s = scripts[idx++];
        if (s.src) {
            var url = s.src.indexOf('http') === 0 ? s.src
                : window.location.origin + (s.src.indexOf('/') === 0 ? '' : '/') + s.src;
            loadExternalScript(url, next);
        } else {
            runInlineScript(s.code);
            next();
        }
    }
    next();
}

/** 同步导航栏标题 */
function updateNavbarTitle() {
    var $pt = $('#pageTitle');
    // 尝试从 content 里找 page_title 区域
    var cardHeader = $('#contentArea .card-header').first().clone();
    cardHeader.find('.d-flex, .btn, input, select, button, a').remove();
    var txt = cardHeader.text().trim();
    if (txt && txt.length < 25) {
        $pt.text(txt);
    }
}

/** 高亮当前菜单项 */
function highlightCurrentMenu(pathname) {
    $('#menu .nav-link').removeClass('active');
    $('#menu .collapse').removeClass('show');
    function normalizeMenuPath(v) {
        var a = document.createElement('a');
        a.href = v;
        var p = a.pathname || '/';
        return p.length > 1 ? p.replace(/\/+$/, '') : p;
    }
    var current = normalizeMenuPath(pathname);
    // R-087-13：深链路径 → 侧栏归属入口别名（检查台账不在菜单树 v4，归属应急管理叶）
    var MENU_PATH_ALIAS = {
        '/safety/checks': '/safety/emergency'
    };
    current = MENU_PATH_ALIAS[current] || current;
    $('#menu a[href]').each(function() {
        var href = $(this).attr('href');
        if (href && normalizeMenuPath(href) === current) {
            $(this).addClass('active');
            $(this).closest('.collapse').addClass('show');
        }
    });
}

// Patch 216：判断链接是否适合走 SPA 碎片导航（同时覆盖侧栏菜单与 #contentArea 内的设置中心卡片/返回链接）
function _isSpaNavigableLink($a, e) {
    if (!$a || !$a.length) return false;
    if (e && typeof e.isDefaultPrevented === 'function' && e.isDefaultPrevented()) return false;
    if (e && (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey)) return false;
    if (e && typeof e.which === 'number' && e.which !== 1) return false;
    if ($a.is('.disabled, [aria-disabled="true"]')) return false;
    if ($a.is('[download]') || $a.attr('data-no-spa') !== undefined) return false;
    if ((($a.attr('rel') || '').toLowerCase().split(/\s+/)).indexOf('external') >= 0) return false;
    var target = ($a.attr('target') || '').trim().toLowerCase();
    if (target && target !== '_self') return false;
    if ($a.attr('data-bs-toggle') || $a.attr('onclick')) return false;
    var href = ($a.attr('href') || '').trim();
    if (!href || href === '#' || href.indexOf('#') === 0) return false;
    if (/^(javascript:|mailto:|tel:|blob:|data:)/i.test(href)) return false;
    var parser = document.createElement('a');
    parser.href = href;
    if (parser.origin && parser.origin !== window.location.origin) return false;
    if (parser.hash) return false;
    var p = (parser.pathname || '').toLowerCase();
    if (!p || p.indexOf('/auth/') === 0 || p.indexOf('/logout') >= 0) return false;
    if (p.indexOf('/api/') >= 0 || p.indexOf('/static/') === 0 || p.indexOf('/uploads/') === 0) return false;
    if (/\/(download|export|print)(\/|$)/i.test(p)) return false;
    var q = (parser.search || '').toLowerCase();
    if (/(?:^|[?&])(download|export|print)(?:=|&|$)/.test(q)) return false;
    if (/(?:^|[?&])(format|output)=(pdf|xlsx?|csv|zip|docx?)(?:&|$)/.test(q)) return false;
    if (/\.(pdf|xlsx?|csv|zip|docx?|exe|png|jpe?g|gif|svg|json|db|txt)$/i.test(p)) return false;
    return true;
}

// 拦截侧栏菜单及主内容区站内页面链接 → SPA 碎片加载（保留侧边栏零重绘，跳过下载/导出/新窗/外链）
$(document).off('click.spaNav').on('click.spaNav', '.sidebar-menu a.nav-link[href], #contentArea a[href]', function(e) {
    var $this = $(this);
    if (!_isSpaNavigableLink($this, e)) return;
    e.preventDefault();
    loadPage($this.attr('href'));
});

// 浏览器前进/后退
$(window).off('popstate.spaNav').on('popstate.spaNav', function(e) {
    var state = e.originalEvent.state;
    if (state && state.path) {
        _pushNavHistory(state.path);
        loadPage(state.path, false, true);
    } else {
        _pushNavHistory(window.location.pathname);
        loadPage(window.location.pathname + window.location.search, false, true);
    }
});

// 首次加载记录初始状态
$(function() {
    if (window.location.pathname !== '/auth/login') {
        history.replaceState(
            { path: window.location.pathname + window.location.search },
            '',
            window.location.href
        );
        highlightCurrentMenu(window.location.pathname);
    }
});

function showProfile(){
    $('#profileModal').modal('show');
}

// Patch 192G：全站筛选工具栏下拉框统一即选即刷（覆盖 crudTable 与自定义列表共 29 页）。
// 已有 change 处理器的页面跳过本委托，避免「页面自身刷新 + 表单 submit」双请求。
function _scHasOwnChangeHandler(el) {
    var node = el;
    while (node && node !== document) {
        var events = $._data(node, 'events');
        var handlers = events && events.change;
        if (handlers && handlers.length) {
            for (var i = 0; i < handlers.length; i++) {
                var h = handlers[i];
                var ns = h.namespace || '';
                if (ns.indexOf('scToolbarAutoFilter') >= 0) continue;
                if (!h.selector) return true;
                try {
                    if ($(el).is(h.selector)) return true;
                } catch (e) { /* 无效选择器忽略 */ }
            }
        }
        node = node.parentNode;
    }
    return false;
}

$(document).off('change.scToolbarAutoFilter').on('change.scToolbarAutoFilter', '.sc-toolbar select', function () {
    var $sel = $(this);
    if ($sel.closest('.modal').length || $sel.attr('data-no-auto-submit') === '1') return;
    var sid = $sel.attr('id') || '';
    if (sid === 'insuranceTypeInput' || sid === 'statsYear' || sid === 'searchYear' ||
        sid === 'rpStatsYear' || sid === 'projectSelect' || sid === 'addStatus' || sid === 'batchProjectSelect') {
        return;
    }
    if (_scHasOwnChangeHandler(this)) return;
    var $form = $sel.closest('form');
    if ($form.length) {
        $form.trigger('submit');
        return;
    }
    var $bar = $sel.closest('.sc-toolbar');
    var $btn = $bar.find('button[type="submit"], button:has(.bi-search)').first();
    if ($btn.length) $btn.trigger('click');
});
