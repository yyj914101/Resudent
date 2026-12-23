/* ==========================================================================
 * safety_archive.js — 安全工作模块档案目录树（030 一期 + 031 二期体验增强）
 *
 * 024 规范：IIFE 封装顶层作用域；事件命名空间 .safety + document 委托绑定，
 * 「off('.safety').on(...)」幂等（spa.js 伪导航脚本重放不重复绑定）。016 教训：
 * 委托不做 stopPropagation，不阻断冒泡（caret/行选中互斥用事件目标守卫实现）。
 * 复用单源（不重造）：esc / escAttr / renderPagination / showToast / getModal（app.js）。
 *
 * 030（一期）：懒加载树（首屏 1 请求 / 展开 1 请求 / 二次展开 0 请求；单层 >50 加载更多）、
 *   15/页列表、上传/下载/预览、新建/删除（二次确认）、300ms 防抖全树搜索、位置记忆 sessionStorage。
 * 031（二期）：
 *   - 三视图切换：目录 / 平铺（子树拉平 /api/flat，路径列 + 定位）/ 图片网格（缩略图 loading=lazy，
 *     一律走 preview 端点，禁止 uploads 直链）+ 灯箱（BS5 modal 手写、Esc/左右键翻看，零新库）；
 *   - 重命名 / 移动（单条与批量）：目标目录选择器复用一期树资产（children 懒加载 + 内存 cache）；
 *   - 批量：跨页多选 Set + 底部批量条；批量删除红字二次确认、批量移动、勾选集打包下载；
 *     服务端对齐 028 惯例（ids[] + batch_done 留痕）；批量删除端点命名含 delete 自动归类 delete 权限；
 *   - 深链？node=：导航 replaceState 写入、刷新/直达读取；spa.js 零改动（标签重开由 sessionStorage 兜底）；
 *   - 打包下载当前目录：/api/zip?node_id=。
 * ========================================================================== */
(function () {
    var ROOT_NAME = '安全工作';
    var RIGHT = '<i class="bi bi-caret-right-fill"></i>';
    var DOWN = '<i class="bi bi-caret-down-fill"></i>';
    var INLINE_EXT = { jpg: 1, jpeg: 1, png: 1, gif: 1, bmp: 1, webp: 1, pdf: 1 };
    var IMAGE_EXT = { jpg: 1, jpeg: 1, png: 1, gif: 1, bmp: 1, webp: 1 };

    var cache = {};        // nodeKey(0=根) -> {items:[], total:0} 已取子节点内存缓存
    var expanded = {};     // 已展开节点 id 集合（重建树后恢复展开态）
    var current = { id: 0, name: ROOT_NAME };
    var pathChain = [];    // 当前路径父链（祖先在前；面包屑专用）
    var deleteTarget = null;
    var renameTarget = null;   // {id, type, name}
    var moveTarget = null;     // null | {ids:[], type:'single'|'batch', names:[]}
    var movePickedId = null;   // 目标目录选择器当前选中
    var highlightRowId = null;
    var searchTimer = null;
    var listReq = 0;
    var viewMode = 'card';     // tree | flat | grid
    var selected = {};         // 跨页多选：id -> {id,name,type}
    var gridImages = [];       // 网格/灯箱图片集合 [{id,name,path}]
    var lightboxIdx = 0;
    var currentTables = [];
    var currentGroups = {};
    var activePreviewSheets = [];
    var R12_KEYWORDS = ['身份证', '驾驶证', '电话', '手机', '联系方式', '住址', '居住地址', '家庭地址', '证件号'];
    var previewReq = 0;

    // ---------------- 工具 ----------------
    function fmtSize(bytes) {
        if (bytes == null) return '-';
        if (bytes < 1024) return bytes + ' B';
        if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
        if (bytes < 1024 * 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + ' MB';
        return (bytes / 1024 / 1024 / 1024).toFixed(2) + ' GB';
    }

    function iconFor(n) {
        if (n.node_type === 'folder') return '<i class="bi bi-folder2 text-primary"></i>';
        if (n.node_type === 'table') return '<i class="bi bi-table text-primary"></i>';
        var e = (n.ext || '').toLowerCase();
        if (INLINE_EXT[e]) return '<i class="bi bi-file-earmark-image text-success"></i>';
        if (e === 'xls' || e === 'xlsx' || e === 'csv' || e === 'et')
            return '<i class="bi bi-file-earmark-spreadsheet text-warning"></i>';
        return '<i class="bi bi-file-earmark-text text-secondary"></i>';
    }

    function skeletonRows(n) {
        n = n || 3;
        var h = '<div class="safety-skeleton">';
        for (var i = 0; i < n; i++) h += '<div class="sk-row"></div>';
        return h + '</div>';
    }

    // ---------------- 树渲染（与 030 一致） ----------------
    function buildTreeItem(n) {
        var $li = $('<li class="tree-li">').attr('data-node-id', n.id).attr('data-node-type', n.node_type);
        var caret = n.node_type === 'folder'
            ? '<span class="caret closed">' + RIGHT + '</span>'
            : '<span class="caret leaf"></span>';
        var count = n.node_type === 'folder'
            ? '<span class="node-count">' + (n.child_count || 0) + '</span>' : '';
        $li.append('<div class="tree-row">' + caret +
            '<span class="node-icon">' + iconFor(n) + '</span>' +
            '<span class="node-name" title="' + escAttr(n.name) + '">' + esc(n.name) + '</span>' +
            count + '</div>');
        $li.append('<ul class="node-children" style="display:none"></ul>');
        $li.data('node', n);
        return $li;
    }

    function renderInto($ul, parentId) {
        var data = cache[parentId];
        if (!data) { $ul.html(''); return; }
        $ul.html('');
        data.items.forEach(function (n) { $ul.append(buildTreeItem(n)); });
        if (data.total > data.items.length) {
            $ul.append(
                '<li class="tree-more" data-parent="' + parentId + '">' +
                '<a href="#" class="tree-more-link">加载更多（剩余 ' +
                (data.total - data.items.length) + ' 项）</a></li>');
        }
    }

    function fetchChildren(parentId, append, cb) {
        var offset = append && cache[parentId] ? cache[parentId].items.length : 0;
        $.get('/safety/api/children', { parent_id: parentId, offset: offset }, function (r) {
            if (!r.success) { showToast(r.msg || '加载失败', 'danger'); cb && cb(false); return; }
            var c = cache[parentId];
            if (append && c) {
                c.items = c.items.concat(r.data.items);
                c.total = r.data.total;
            } else {
                cache[parentId] = { items: r.data.items, total: r.data.total };
            }
            cb && cb(true);
        });
    }

    function findTreeLi(id, $scope) {
        return ($scope || $('#safetyTree')).find('.tree-li[data-node-id="' + id + '"]');
    }

    // forceState: true=展开 / false=收起 / undefined=按当前可见性取反
    function toggleNode($li, forceState) {
        var id = parseInt($li.data('node-id'), 10);
        var $ul = $li.children('.node-children');
        var $caret = $li.children('.tree-row').find('.caret');
        if (forceState === undefined) forceState = !$ul.is(':visible');
        if (forceState) {
            $caret.removeClass('closed').addClass('open').html(DOWN);
            if (cache[id]) { renderInto($ul, id); $ul.show(); }
            else {
                $ul.show().html(skeletonRows(3));
                fetchChildren(id, false, function (ok) {
                    if (ok) { renderInto($ul, id); reflectExpanded($ul); }
                    else { $ul.hide(); }
                });
            }
            expanded[id] = 1;
        } else {
            $caret.removeClass('open').addClass('closed').html(RIGHT);
            $ul.hide();
            delete expanded[id];
        }
    }

    function reflectExpanded($root) {
        ($root || $('#safetyTree')).find('.tree-li[data-node-id]').each(function () {
            var id = parseInt($(this).data('node-id'), 10);
            if (!expanded[id]) return;
            var $li = $(this);
            $li.children('.tree-row').find('.caret').removeClass('closed').addClass('open').html(DOWN);
            var $ul = $li.children('.node-children');
            if (cache[id]) renderInto($ul, id);
            $ul.show();
        });
    }

    // 重建后恢复展开态（P3-2 修复）：重命名/移动/删除/上传重建树后，不再把
    // 用户在树上已展开的节点（含当前节点子树）折叠回初始态。按 expanded 集合
    // 深度优先恢复；cache 已随重建清空，逐层懒加载补齐 children。
    function restoreExpanded() {
        function walk($ul) {
            var pending = [];
            $ul.children('.tree-li').each(function () {
                var $li = $(this);
                var id = parseInt($li.data('node-id'), 10);
                if (!expanded[id]) return;
                var $ci = $li.children('.node-children');
                if (cache[id]) renderInto($ci, id);
                pending.push([$li, $ci]);
            });
            var i = 0;
            function next() {
                if (i >= pending.length) return;
                var pair = pending[i++];
                var $li = pair[0], $ci = pair[1];
                var id = parseInt($li.data('node-id'), 10);
                function show() {
                    $ci.show();
                    $li.children('.tree-row').find('.caret')
                        .removeClass('closed').addClass('open').html(DOWN);
                    walk($ci);
                }
                if (cache[id]) { show(); return; }
                fetchChildren(id, false, function (ok) {
                    if (ok) { renderInto($ci, id); show(); }
                    else { $ci.hide(); }
                });
            }
            next();
        }
        walk($('#safetyTree'));
    }

    // 反向展开定位：逐级展开到目标节点后选中（搜索直达 / 位置记忆 / 深链 / 列表下钻共用）
    function expandPathTo(targetId, done) {
        $.get('/safety/api/path', { id: targetId }, function (r) {
            if (!r.success) { showToast(r.msg || '定位失败', 'danger'); done && done(false); return; }
            var chain = r.data.items || [];
            if (!chain.length) { done && done(false); return; }
            var i = 0;
            function step() {
                if (i >= chain.length) { done && done(true); return; }
                var item = chain[i];
                var isLast = i === chain.length - 1;
                if (isLast) {
                    pathChain = chain;
                    setCurrentNode(item);
                    done && done(true);
                    return;
                }
                if (item.node_type !== 'folder') { i++; step(); return; }
                var $li = findTreeLi(item.id, $('#safetyTree'));
                if (!$li.length) { done && done(false); return; }
                if (!cache[item.id]) {
                    fetchChildren(item.id, false, function (ok) {
                        if (!ok) { done && done(false); return; }
                        renderInto($li.children('.node-children'), item.id);
                        toggleNode($li, true);
                        i++; step();
                    });
                    return;
                }
                renderInto($li.children('.node-children'), item.id);
                toggleNode($li, true);
                i++; step();
            }
            step();
        });
    }

    // ---------------- 当前位置 / 面包屑 / 深链 ----------------
    function setDeepLink(id) {
        if (!window.history || !history.replaceState) return;
        try {
            var q = id > 0 ? '?node=' + id : '';
            history.replaceState({ path: location.pathname }, '', location.pathname + q);
        } catch (e) { /* 隐私模式等场景忽略 */ }
    }

    function setCurrentNode(node) {
        highlightRowId = null;
        if (node.node_type === 'file') {
            var parent = pathChain.length > 1 ? pathChain[pathChain.length - 2] : null;
            current = parent ? { id: parent.id, name: parent.name } : { id: 0, name: ROOT_NAME };
            highlightRowId = node.id;
        } else {
            current = { id: node.id, name: node.name };
        }
        $('#safetyTree .tree-row, #treeMobile .tree-row').removeClass('active');
        findTreeLi(node.id, $('#safetyTree')).children('.tree-row').addClass('active');
        findTreeLi(node.id, $('#treeMobile')).children('.tree-row').addClass('active');
        $('#sfInlinePreviewCard').hide();
        activePreviewSheets = [];
        renderBreadcrumb();
        refreshView(1);
        saveLast();
        setDeepLink(node.id);
        $('#mobileCrumb').text(highlightRowId ? (ROOT_NAME + ' › ' + node.name) : current.name);
        // P3-1 修复：根目录（current.id=0）无法打包，禁用按钮并给出提示标题
        $('#btnZipDir').prop('disabled', !current.id)
            .attr('title', current.id ? '打包下载当前目录' : '请先进入具体目录后再打包');
    }

    function renderBreadcrumb() {
        var h = '<li class="breadcrumb-item"><a href="#" class="crumb-link" data-nav-id="0">' +
            esc(ROOT_NAME) + '</a></li>';
        var lastIdx = highlightRowId && viewMode !== 'flat' ? pathChain.length - 2 : pathChain.length - 1;
        if (viewMode === 'flat' || viewMode === 'grid') lastIdx = pathChain.length - 1;
        for (var i = 0; i <= lastIdx && i < pathChain.length; i++) {
            var c = pathChain[i];
            if (i === lastIdx) {
                h += '<li class="breadcrumb-item active" aria-current="page">' + esc(c.name) + '</li>';
            } else {
                h += '<li class="breadcrumb-item"><a href="#" class="crumb-link" data-nav-id="' +
                    c.id + '">' + esc(c.name) + '</a></li>';
            }
        }
        $('#breadcrumb').html(h);
    }

    // 树行点击选中
    function selectFromTree($li) {
        var id = parseInt($li.data('node-id'), 10);
        var node = $li.data('node');
        var idx = -1;
        for (var i = 0; i < pathChain.length; i++) if (pathChain[i].id === id) idx = i;
        if (idx >= 0) {
            pathChain = pathChain.slice(0, idx + 1);
            setCurrentNode(node);
            return;
        }
        $.get('/safety/api/path', { id: id }, function (r) {
            if (r.success && r.data) { pathChain = r.data.items || []; }
            setCurrentNode(node);
        });
    }

    // ---------------- 视图渲染（目录 / 平铺 / 网格） ----------------
    function refreshView(page) {
        if (viewMode === 'flat') loadFlat(page || 1);
        else loadList(page || 1);
    }

    function switchView(mode) {
        viewMode = mode;
        $('#cardWrap').toggleClass('d-none', mode !== 'card');
        $('#tableWrap').toggleClass('d-none', mode === 'card');
        $('.flat-col').toggleClass('d-none', mode !== 'flat');
        $('#sfViewToggleLabel').text(mode === 'card' ? '切换列表管理视图' : '切换卡片展示视图');
        if (mode === 'card') {
            $('#pagerBar').addClass('d-none');
            clearSelection();
        }
        renderBreadcrumb();
        refreshView(1);
    }

    function loadList(page) {
        page = page || 1;
        var myId = ++listReq;
        var perPage = (viewMode === 'card') ? 200 : 15;
        $('#safetyTbody').html(
            '<tr><td colspan="6" class="text-center py-4 text-muted">加载中…</td></tr>');
        $.get('/safety/api/list', { node_id: current.id, page: page, per_page: perPage }, function (r) {
            if (myId !== listReq) return;
            if (!r.success) {
                $('#safetyTbody').html(
                    '<tr><td colspan="6" class="text-center py-4 text-muted">' +
                    esc(r.msg || '加载失败') + '</td></tr>');
                $('#sfNodeGrid').html('<div class="adr-word-empty">' + esc(r.msg || '加载失败') + '</div>');
                return;
            }
            var d = r.data;
            renderList(d);
            $('#pageStat').text('共 ' + d.total + ' 项 · 每页 ' + perPage + ' 条');
            $('#pagerBar').toggleClass('d-none', viewMode === 'card' || (d.pages || 1) <= 1);
            renderPagination('#pagination', d.pages, d.page, loadList);
        });
    }

    function opButtons(n) {
        var ops = '';
        if (n.node_type === 'folder') {
            ops += '<button type="button" class="sc-btn sc-btn--text btn-open" data-id="' + n.id +
                '" title="打开"><i class="bi bi-folder2-open"></i></button>';
        } else if (n.node_type === 'table') {
            var rurl = n.roster_url || ('/safety/roster/' + encodeURIComponent(n.table_code || '') + '/');
            ops += '<a class="sc-btn sc-btn--text" href="' + escAttr(rurl) +
                '" title="进入台账"><i class="bi bi-box-arrow-up-right"></i></a>';
            ops += '<a class="sc-btn sc-btn--text" href="/safety/roster/' + encodeURIComponent(n.table_code || '') +
                '/api/export" title="导出 Excel"><i class="bi bi-download"></i></a>';
        } else if ((n.ext || '').toLowerCase() in INLINE_EXT) {
            ops += '<a class="sc-btn sc-btn--text" href="/safety/file/' + n.id +
                '/preview" target="_blank" title="预览"><i class="bi bi-eye"></i></a>';
            ops += '<a class="sc-btn sc-btn--text" href="/safety/file/' + n.id +
                '/download" title="下载"><i class="bi bi-download"></i></a>';
        } else {
            ops += '<a class="sc-btn sc-btn--text" href="/safety/file/' + n.id +
                '/download" title="下载"><i class="bi bi-download"></i></a>';
        }
        ops = '<span class="sc-row-actions sc-row-actions--tight">' + ops +
            '<button type="button" class="sc-btn sc-btn--text btn-rename" data-id="' + n.id +
            '" data-type="' + n.node_type + '" data-name="' + escAttr(n.name) +
            '" title="重命名"><i class="bi bi-pencil-square"></i></button>' +
            '<button type="button" class="sc-btn sc-btn--text btn-move" data-id="' + n.id +
            '" data-type="' + n.node_type + '" data-name="' + escAttr(n.name) +
            '" title="移动"><i class="bi bi-arrows-move"></i></button>' +
            '<button type="button" class="sc-btn sc-btn--text is-danger btn-del" title="删除">' +
            '<i class="bi bi-trash"></i></button></span>';
        return ops;
    }

    function rowHtml(n) {
        var checked = selected[n.id] ? ' checked' : '';
        var name = iconFor(n) + ' ' + esc(n.name);
        var sizeText = '-';
        if (n.node_type === 'file') {
            sizeText = fmtSize(n.size);
        } else if (n.node_type === 'table') {
            var rurl = n.roster_url || ('/safety/roster/' + encodeURIComponent(n.table_code || '') + '/');
            name = '<a href="' + escAttr(rurl) + '">' + iconFor(n) + ' ' + esc(n.name) + '</a> ' +
                '<span class="sc-badge">台账</span>';
            sizeText = (n.record_count || 0) + ' 条';
        }
        return '<tr data-row-id="' + n.id + '" data-node-type="' + n.node_type + '">' +
            '<td><input type="checkbox" class="form-check-input row-check"' + checked + '></td>' +
            '<td>' + name + '</td>' +
            '<td class="flat-col' + (viewMode === 'flat' ? '' : ' d-none') + '">-</td>' +
            '<td>' + esc(n.updated_at || n.created_at || '-') + '</td>' +
            '<td>' + sizeText + '</td>' +
            '<td class="text-end">' + opButtons(n) + '</td></tr>';
    }

    function groupNodesForCards(items) {
        var out = [];
        var groupMap = {};
        (items || []).forEach(function (n) {
            if (n && n.node_type === 'table' && n.table_code && n.name && n.name.indexOf(' - ') > 0) {
                var sepIdx = n.name.indexOf(' - ');
                var baseName = n.name.slice(0, sepIdx).trim();
                var sheetName = n.name.slice(sepIdx + 3).trim() || n.name;
                if (baseName) {
                    if (!groupMap[baseName]) {
                        groupMap[baseName] = {
                            _isGroupCandidate: true,
                            base_name: baseName,
                            items: []
                        };
                        out.push(groupMap[baseName]);
                    }
                    groupMap[baseName].items.push({
                        node: n,
                        sheet_name: sheetName
                    });
                    return;
                }
            }
            out.push({ _isGroupCandidate: false, node: n });
        });

        var result = [];
        currentGroups = {};
        out.forEach(function (entry) {
            if (entry._isGroupCandidate && entry.items.length >= 2) {
                var key = 'grp_' + entry.base_name;
                var sheets = entry.items.map(function (x) {
                    return {
                        id: x.node.id,
                        table_code: x.node.table_code,
                        name: x.node.name,
                        sheet_name: x.sheet_name,
                        field_count: x.node.field_count || 0,
                        record_count: x.node.record_count || 0,
                        roster_url: x.node.roster_url || ('/safety/roster/' + encodeURIComponent(x.node.table_code) + '/')
                    };
                });
                currentGroups[key] = {
                    base_name: entry.base_name,
                    sheets: sheets
                };
                result.push({
                    is_group: true,
                    group_key: key,
                    base_name: entry.base_name,
                    sheets: sheets,
                    primary: entry.items[0].node
                });
            } else if (entry._isGroupCandidate) {
                result.push({ is_group: false, node: entry.items[0].node });
            } else {
                result.push({ is_group: false, node: entry.node });
            }
        });
        return result;
    }

    function cardHtml(entry) {
        if (entry.is_group) {
            var p = entry.primary;
            var sheetCnt = entry.sheets.length;
            var totalRec = entry.sheets.reduce(function (acc, s) { return acc + (s.record_count || 0); }, 0);
            var colPreview = entry.sheets.slice(0, 2).map(function (s) {
                return s.sheet_name + (s.field_count ? (s.field_count + '列') : '');
            }).join(' + ');
            var allIds = entry.sheets.map(function (s) { return s.id; }).join(',');
            var rurl = p.roster_url || ('/safety/roster/' + encodeURIComponent(p.table_code || '') + '/');
            var titleHtml = '<a href="' + escAttr(rurl) + '" class="adr-node-card__title" title="点击进入完整台账">' +
                '<i class="bi bi-table me-1"></i>' + esc(entry.base_name) + '（共 ' + sheetCnt + ' 张表）</a>';
            var meta = '共 ' + sheetCnt + ' 张工作表' +
                (colPreview ? ('（' + colPreview + (sheetCnt > 2 ? ' 等' : '') + '）') : '') +
                ' · 累计 ' + totalRec + ' 条记录';
            var ops = '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm js-sf-inline-preview" ' +
                'data-group-key="' + escAttr(entry.group_key) + '" ' +
                'data-code="' + escAttr(p.table_code || '') + '" ' +
                'data-name="' + escAttr(entry.base_name) + '">数据预览</button>' +
                '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm sf-btn-danger-soft js-card-delete" ' +
                'data-ids="' + escAttr(allIds) + '" data-type="table" data-name="' + escAttr(entry.base_name) + '" title="删除整组台账">删除</button>';
            return '<article class="adr-node-card" data-row-id="' + p.id + '" data-node-type="table" data-group-key="' + escAttr(entry.group_key) + '">' +
                '<div class="adr-node-card__top">' + titleHtml + '<span class="adr-badge adr-badge--dark">多表台账</span></div>' +
                '<div class="adr-node-card__meta">' + esc(meta) + '</div>' +
                '<div class="adr-node-card__ops">' + ops + '</div>' +
            '</article>';
        }
        var n = entry.node;
        var isDir = n.node_type === 'folder';
        var isTbl = n.node_type === 'table';
        var badge = isTbl
            ? '<span class="adr-badge adr-badge--dark">数据台账</span>'
            : (isDir ? '<span class="adr-badge">子目录</span>' : '<span class="adr-badge">归档文件</span>');
        var meta = isTbl
            ? ((n.field_count || 0) + ' 列 · ' + (n.record_count || 0) + ' 条记录')
            : (isDir
                ? ('下含 ' + (n.child_count || 0) + ' 项 · 更新：' + esc((n.updated_at || n.created_at || '-').slice(0, 10)))
                : ('大小：' + fmtSize(n.size) + ' · 更新：' + esc((n.updated_at || n.created_at || '-').slice(0, 10))));
        var titleHtml = isDir
            ? ('<a href="#" class="adr-node-card__title btn-open" data-id="' + n.id + '">' + iconFor(n) + ' ' + esc(n.name) + '</a>')
            : (isTbl
                ? ('<a href="' + escAttr(n.roster_url || ('/safety/roster/' + encodeURIComponent(n.table_code || '') + '/')) + '" class="adr-node-card__title" title="点击进入完整台账">' + iconFor(n) + ' ' + esc(n.name) + '</a>')
                : ('<span class="adr-node-card__title">' + iconFor(n) + ' ' + esc(n.name) + '</span>'));
        var ops = '';
        if (isDir) {
            ops = '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm btn-open" data-id="' + n.id + '">进入子目录</button>';
        } else if (isTbl) {
            ops = '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm js-sf-inline-preview" ' +
                'data-code="' + escAttr(n.table_code || '') + '" ' +
                'data-name="' + escAttr(n.name || '') + '">数据预览</button>';
        } else {
            if ((n.ext || '').toLowerCase() in INLINE_EXT) {
                ops += '<a class="sc-btn sc-btn--secondary sc-btn--sm" href="/safety/file/' + n.id + '/preview" target="_blank">预览</a>';
            }
            ops += '<a class="sc-btn sc-btn--secondary sc-btn--sm" href="/safety/file/' + n.id + '/download">下载</a>';
        }
        ops += '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm sf-btn-danger-soft js-card-delete" ' +
            'data-ids="' + n.id + '" data-type="' + escAttr(n.node_type || 'file') + '" data-name="' + escAttr(n.name || '') + '">删除</button>';
        return '<article class="adr-node-card" data-row-id="' + n.id + '" data-node-type="' + escAttr(n.node_type || 'file') + '">' +
            '<div class="adr-node-card__top">' + titleHtml + badge + '</div>' +
            '<div class="adr-node-card__meta">' + esc(meta) + '</div>' +
            '<div class="adr-node-card__ops">' + ops + '</div>' +
        '</article>';
    }

    function renderList(d) {
        var $tb = $('#safetyTbody');
        var $grid = $('#sfNodeGrid');
        var items = d.items || [];
        var grouped = groupNodesForCards(items);
        $('#sfCard1Meta').text('共 ' + grouped.length + ' 项资料');
        if (!items.length) {
            $tb.html('<tr><td colspan="6"><div class="text-center py-4 text-muted">' +
                '<i class="bi bi-inbox fs-3 d-block mb-1"></i>当前目录暂无资料 — 点击右上角「导入 Excel 台账」或「上传归档文件」' +
                '</div></td></tr>');
            if ($grid.length) {
                $grid.html('<div class="adr-word-empty"><i class="bi bi-inbox d-block fs-4 mb-1"></i>当前目录暂无资料 — 可点击右上角「导入 Excel 台账」或「上传归档文件」</div>');
            }
            currentTables = [];
            return;
        }
        currentTables = items.filter(function (x) { return x && x.node_type === 'table' && x.table_code; });
        $tb.html(items.map(rowHtml).join(''));
        if ($grid.length) {
            $grid.html(grouped.map(cardHtml).join(''));
        }
        if (highlightRowId) {
            $tb.find('tr[data-row-id="' + highlightRowId + '"]').addClass('table-primary');
        }
        syncCheckAll();
    }

    // 平铺：子树全部文件 + 完整路径列 + 定位锚点
    function loadFlat(page) {
        page = page || 1;
        var myId = ++listReq;
        $('#safetyTbody').html(
            '<tr><td colspan="6" class="text-center py-4 text-muted">加载中…</td></tr>');
        $.get('/safety/api/flat', { node_id: current.id, page: page }, function (r) {
            if (myId !== listReq) return;
            if (!r.success) {
                $('#safetyTbody').html(
                    '<tr><td colspan="6" class="text-center py-4 text-muted">' +
                    esc(r.msg || '加载失败') + '</td></tr>');
                return;
            }
            var d = r.data;
            var h = d.items.map(function (n) {
                var checked = selected[n.id] ? ' checked' : '';
                var isTbl = n.node_type === 'table';
                var nameCell = isTbl
                    ? ('<a href="' + escAttr(n.roster_url || ('/safety/roster/' + encodeURIComponent(n.table_code || '') + '/')) + '">' +
                       iconFor(n) + ' ' + esc(n.name) + '</a> <span class="sc-badge">台账</span>')
                    : (iconFor(n) + ' ' + esc(n.name));
                return '<tr data-row-id="' + n.id + '" data-node-type="' + escAttr(n.node_type || 'file') + '">' +
                    '<td><input type="checkbox" class="form-check-input row-check"' + checked + '></td>' +
                    '<td>' + nameCell + '</td>' +
                    '<td class="flat-col"><a href="#" class="flat-locate" data-id="' + n.id + '">' +
                    esc(n.path) + '</a></td>' +
                    '<td>' + esc(n.updated_at || '-') + '</td>' +
                    '<td>' + (isTbl ? ((n.record_count || 0) + ' 条') : fmtSize(n.size)) + '</td>' +
                    '<td class="text-end">' + opButtons(n) + '</td></tr>';
            }).join('');
            $('#safetyTbody').html(h || '<tr><td colspan="6" class="text-center py-4 text-muted">' +
                '当前子树无文件</td></tr>');
            $('#pageStat').text('共 ' + d.total + ' 个文件 · 每页 15 条');
            renderPagination('#pagination', d.pages, d.page, loadFlat);
            syncCheckAll();
        });
    }

    // 网格：子树图片（走 preview 端点 + loading=lazy，禁止 uploads 直链）
    function syncBatchBar() {
        var n = Object.keys(selected).length;
        $('#batchCount').text(n);
        $('#batchBar').toggleClass('d-none', !n).removeClass('d-flex');
        if (n) $('#batchBar').addClass('d-flex');
    }

    function syncCheckAll() {
        var $rows = $('#safetyTbody tr[data-row-id]');
        var count = $rows.length && $rows.find('.row-check:checked').length === $rows.length && $rows.length > 0;
        $('#checkAll').prop('checked', count);
    }

    function toggleSelect(id, name, type, checked) {
        if (checked) selected[id] = { id: id, name: name, type: type };
        else delete selected[id];
        syncBatchBar();
    }

    function onRowCheck(id) {
        var $tr = $('#safetyTbody tr[data-row-id="' + id + '"]');
        var name = $tr.find('td:eq(1)').text().trim();
        var type = $tr.data('node-type');
        toggleSelect(id, name, type, $tr.find('.row-check').prop('checked'));
    }

    function clearSelection() {
        selected = {};
        syncBatchBar();
        syncCheckAll();
    }

    // ---------------- 重命名 / 移动 ----------------
    function openRename(id, type, name) {
        renameTarget = { id: id, type: type, name: name };
        $('#renameName').val(name);
        getModal('renameModal').show();
        setTimeout(function () {
            $('#renameName').trigger('focus').select();
        }, 200);
    }

    function openMove(ids, names) {  // ids: [single] 或批量数组
        moveTarget = { ids: ids, names: names };
        movePickedId = null;
        $('#moveTargetLabel').text('未选择');
        $('#btnMoveConfirm').prop('disabled', true);
        $('#moveTree').html(skeletonRows(3));
        fetchChildren(0, false, function (ok) {
            if (ok) renderInto($('#moveTree'), 0);
        });
        getModal('moveModal').show();
    }

    function pickMoveTarget(id, name) {
        movePickedId = id;
        $('#moveTargetLabel').text(name);
        $('#moveTree .tree-row').removeClass('active');
        findTreeLi(id, $('#moveTree')).children('.tree-row').addClass('active');
        $('#btnMoveConfirm').prop('disabled', false);
    }

    function doMove() {
        if (!moveTarget || !movePickedId) return;
        var url = '/safety/api/file/batch_move';
        var ids = moveTarget.ids.slice();
        $.post(url, { ids: ids, target_id: movePickedId }, function (r) {
            if (!r.success) { showToast(r.msg || '移动失败', 'danger'); return; }
            showToast(r.msg, 'success');
            if (r.data && r.data.failed && r.data.failed.length) {
                r.data.failed.forEach(function (f) {
                    showToast(f.name + '：' + f.msg, 'warning');
                });
            }
            getModal('moveModal').hide();
            clearSelection();
            ids.forEach(function (i) { delete cache[i]; });
            resetTree();
        });
    }

    // ---------------- 删除（单条 / 多表组 / 批量共用确认弹窗） ----------------
    function syncTableDeleteHint() {
        if (!deleteTarget || deleteTarget.type !== 'table') return;
        var purge = $('#delPurgeTable').is(':checked');
        var cnt = (deleteTarget.ids || []).length;
        var suffix = cnt > 1 ? ('（共 ' + cnt + ' 张工作表）') : '';
        $('#delTargetHint').text(purge
            ? ('将彻底删除该台账及全部记录' + suffix + '，删除后不可恢复。')
            : ('仅从当前目录移出' + suffix + '，台账数据保留在「台账建表」中，可随时重新关联。'));
    }

    function openDelete(idOrIds, type, name) {
        var ids = Array.isArray(idOrIds) ? idOrIds.map(Number).filter(Boolean) : [parseInt(idOrIds, 10)];
        deleteTarget = { kind: 'single', ids: ids, type: type, name: name };
        var groupNote = (type === 'table' && ids.length > 1) ? ('（含 ' + ids.length + ' 张工作表）') : '';
        $('#delTargetDesc').html('确定删除「<span class="fw-bold" id="delTargetName">' + esc(name) + '</span>」' + esc(groupNote) + '吗？');
        if (type === 'table') {
            $('#delPurgeWrap').removeClass('d-none');
            $('#delPurgeTable').prop('checked', true);
            syncTableDeleteHint();
        } else {
            $('#delPurgeWrap').addClass('d-none');
            $('#delTargetHint').text(type === 'folder'
                ? '该目录必须为空才能删除。'
                : '删除后不可恢复，文件将从磁盘移除。');
        }
        getModal('confirmDeleteModal').show();
    }

    function openBatchDelete() {
        var keys = Object.keys(selected);
        if (!keys.length) return;
        var names = keys.slice(0, 3).map(function (k) { return selected[k].name; }).join('、');
        if (keys.length > 3) names += ' 等';
        deleteTarget = { kind: 'batch', ids: keys.map(Number), type: null, name: names };
        $('#delPurgeWrap').addClass('d-none');
        $('#delTargetDesc').html('确定删除选中的 <span class="fw-bold text-danger">' +
            keys.length + '</span> 项（' + esc(names) + '）吗？');
        $('#delTargetHint').text('空目录允许删除；非空目录将被跳过并计入失败回执。');
        getModal('confirmDeleteModal').show();
    }

    function doDelete() {
        if (!deleteTarget) return;
        var isBatch = deleteTarget.kind === 'batch';
        var url = isBatch ? '/safety/api/file/batch_delete' : (
            deleteTarget.type === 'folder' ? '/safety/api/folder'
            : (deleteTarget.type === 'table' ? '/safety/api/table' : '/safety/api/file'));
        var data;
        if (isBatch) {
            data = { ids: deleteTarget.ids };
        } else if (deleteTarget.type === 'table') {
            var purge = $('#delPurgeTable').is(':checked');
            data = { action: purge ? 'purge' : 'unlink', ids: deleteTarget.ids.join(','), id: deleteTarget.ids[0] };
        } else {
            data = { action: 'delete', id: deleteTarget.ids[0] };
        }
        $.post(url, data, function (r) {
            if (r.success) {
                showToast(r.msg || '已删除', 'success');
                if (r.data && r.data.failed && r.data.failed.length) {
                    r.data.failed.forEach(function (f) {
                        showToast(f.name + '：' + f.msg, 'warning');
                    });
                }
                getModal('confirmDeleteModal').hide();
                if (deleteTarget && deleteTarget.type === 'table') {
                    $('#sfInlinePreviewCard').hide();
                }
                clearSelection();
                resetTree();
            } else {
                showToast(r.msg || '删除失败', 'danger');
                getModal('confirmDeleteModal').hide();
            }
        });
    }

    // ---------------- 位置记忆 / 深链 ----------------
    function saveLast() {
        try { sessionStorage.setItem('safety_last_node', JSON.stringify({ id: current.id })); } catch (e) { }
    }

    function restoreLast() {
        var raw = null;
        try { raw = sessionStorage.getItem('safety_last_node'); } catch (e) { }
        if (!raw) return 0;
        try {
            var d = JSON.parse(raw);
            return d && parseInt(d.id, 10) > 0 ? parseInt(d.id, 10) : 0;
        } catch (e) { return 0; }
    }

    function deepLinkNode() {
        var m = (location.search || '').match(/[?&]node=(\d+)/) || (location.hash || '').match(/node=(\d+)/);
        return m ? parseInt(m[1], 10) : 0;
    }

    // ---------------- 搜索（300ms 防抖 · 全树） ----------------
    function doSearch(q, $box) {
        var $res = $box.find('.search-results');
        if (!q) { $res.addClass('d-none').html(''); return; }
        $.get('/safety/api/search', { q: q }, function (r) {
            if (!r.success || !r.data || !r.data.items.length) {
                $res.html('<div class="sr-empty">未找到匹配项</div>').removeClass('d-none');
                return;
            }
            var h = r.data.items.map(function (it) {
                return '<a href="#" class="sr-item" data-search-id="' + it.id + '">' +
                    '<div class="sr-name text-truncate">' + iconFor(it) + ' ' + esc(it.name) + '</div>' +
                    '<div class="sr-path text-truncate">' + esc(it.path) + '</div></a>';
            }).join('');
            $res.html(h).removeClass('d-none');
        });
    }

    function closeSearchPanels() {
        $('.search-results').addClass('d-none').html('');
        $('#treeSearch, #treeSearchMobile').val('');
    }

    // ---------------- 上传 ----------------
    function uploadFiles(files) {
        if (!files || !files.length) return;
        var fd = new FormData();
        var skipped = [], added = 0;
        fd.append('node_id', current.id);
        for (var i = 0; i < files.length; i++) {
            if (files[i].size > 50 * 1024 * 1024) { skipped.push(files[i].name); continue; }
            fd.append('files', files[i]);
            added++;
        }
        if (!added) {
            showToast(skipped.length ? '所选文件均超过 50MB，已全部跳过' : '未选择文件', 'warning');
            return;
        }
        $.ajax({
            url: '/safety/api/file/upload', type: 'POST',
            data: fd, processData: false, contentType: false,
            success: function (r) {
                if (!r.success) {
                    showToast(r.msg || '上传失败', 'danger');
                    if (r.data && r.data.results) {
                        r.data.results.filter(function (x) { return !x.ok; })
                            .forEach(function (x) { showToast(x.name + '：' + x.msg, 'danger'); });
                    }
                    return;
                }
                var results = r.data.results || [];
                var ok = 0, dup = 0, fail = 0;
                results.forEach(function (x) { x.ok ? (ok++, x.duplicate && dup++) : fail++; });
                showToast('上传完成：成功 ' + ok + ' 个' +
                    (dup ? '（含同名 ' + dup + ' 个）' : '') +
                    (fail ? '，失败 ' + fail + ' 个' : '') +
                    (skipped.length ? '，超限跳过 ' + skipped.length + ' 个' : ''),
                    fail || skipped.length ? 'warning' : 'success');
                results.filter(function (x) { return !x.ok; })
                    .forEach(function (x) { showToast(x.name + '：' + x.msg, 'danger'); });
                resetTree();
            },
            error: function (xhr) {
                xhr.__handled = true;
                showToast('上传失败：' + (xhr.responseJSON && xhr.responseJSON.msg || '网络错误'), 'danger');
            }
        });
    }

    // ---------------- 结构变更后整树重建 ----------------
    function resetTree() {
        cache = {};
        $('#safetyTree').html(skeletonRows(3));
        fetchChildren(0, false, function (ok) {
            if (!ok) return;
            renderInto($('#safetyTree'), 0);
            if (current.id > 0) expandPathTo(current.id, restoreExpanded);
            else { refreshView(1); restoreExpanded(); }
        });
    }

    // ---------------- 灯箱 ----------------
    function openLightbox(idx) {
        lightboxIdx = idx;
        showLightbox();
        getModal('lightboxModal').show();
    }

    function showLightbox() {
        var it = gridImages[lightboxIdx];
        if (!it) return;
        $('#lightboxImg').attr('src', '/safety/file/' + it.id + '/preview');
        $('#lightboxName').text(it.name);
        $('#lightboxIndex').text((lightboxIdx + 1) + ' / ' + gridImages.length);
    }

    function lightboxStep(delta) {
        if (!gridImages.length) return;
        lightboxIdx = (lightboxIdx + delta + gridImages.length) % gridImages.length;
        showLightbox();
    }

    // ---------------- 事件注册（.safety 命名空间 · document 委托） ----------------
    function registerEvents() {
        $(document).off('.safety');

        // 树：caret 展开/收起（行选中处理器用事件目标守卫互斥，双方均不 stopPropagation）
        $(document).on('click.safety', '.safety-tree .caret:not(.leaf)', function (e) {
            e.preventDefault();
            toggleNode($(this).closest('.tree-li'));
        });
        // 树：行选中
        $(document).on('click.safety', '.safety-tree .tree-row', function (e) {
            if ($(e.target).closest('.caret').length) return;
            var $li = $(this).closest('.tree-li');
            if (!$li.data('node')) return;
            var inMoveTree = !!$(this).closest('#moveTree').length;
            if (inMoveTree) {
                var n = $li.data('node');
                if (n.node_type === 'folder') pickMoveTarget(n.id, n.name);
                else showToast('请选择目录节点', 'warning');
                return;
            }
            selectFromTree($li);
            var $oc = document.getElementById('treeOffcanvas');
            if ($oc && bootstrap.Offcanvas.getInstance($oc)) bootstrap.Offcanvas.getInstance($oc).hide();
        });
        // 树：加载更多
        $(document).on('click.safety', '.tree-more-link', function (e) {
            e.preventDefault();
            var pid = parseInt($(this).closest('.tree-more').data('parent'), 10);
            var $ul = $(this).closest('.node-children, .safety-tree');
            fetchChildren(pid, true, function (ok) { if (ok) renderInto($ul, pid); });
        });
        // 面包屑回跳
        $(document).on('click.safety', '.crumb-link', function (e) {
            e.preventDefault();
            var id = parseInt($(this).data('nav-id'), 10);
            if (id > 0) expandPathTo(id);
            else { pathChain = []; setCurrentNode({ id: 0, name: ROOT_NAME }); }
        });

        $('#sfNodeGrid').on('click.safety', '.btn-open', function (e) {
            e.preventDefault();
            var id = parseInt($(this).data('id'), 10);
            if (id) expandPathTo(id);
        });
        $('#btnToggleListView').on('click.safety', function () {
            switchView(viewMode === 'card' ? 'tree' : 'card');
        });
        $('#btnToggleQuickSearch').on('click.safety', function () {
            $('#searchBox').removeClass('d-none');
            $('#treeSearch').trigger('focus');
        });
        $('#btnCloseQuickSearch').on('click.safety', function () {
            $('#searchBox').addClass('d-none');
            $('#treeSearch').val('');
            closeSearchPanels();
        });
        // 打包下载当前目录
        $('#btnZipDir').on('click.safety', function () {
            window.location.href = '/safety/api/zip?node_id=' + current.id;
        });
        // 搜索输入（桌面 + 移动抽屉）
        function bindSearchInput($input) {
            $input.on('input.safety', function () {
                clearTimeout(searchTimer);
                var q = $(this).val().trim();
                var $box = $(this).closest('.position-relative');
                searchTimer = setTimeout(function () { doSearch(q, $box); }, 300);
            });
        }
        bindSearchInput($('#treeSearch'));
        bindSearchInput($('#treeSearchMobile'));
        $(document).on('click.safety', '.sr-item', function (e) {
            e.preventDefault();
            var id = parseInt($(this).data('search-id'), 10);
            closeSearchPanels();
            var $oc = document.getElementById('treeOffcanvas');
            if ($oc && bootstrap.Offcanvas.getInstance($oc)) bootstrap.Offcanvas.getInstance($oc).hide();
            if (viewMode !== 'tree') switchView('tree');
            expandPathTo(id);
        });
        $(document).on('click.safety', function (e) {
            if (!$(e.target).closest('.position-relative, .search-results').length) closeSearchPanels();
        });
        // 移动端抽屉
        $('#btnTreeDrawer').on('click.safety', function () {
            var $mobUl = $('<ul class="safety-tree sf-flat-tree"></ul>');
            renderInto($mobUl, 0);
            if (current && current.id) {
                findTreeLi(current.id, $mobUl).children('.tree-row').addClass('active');
            }
            $('#treeMobile').empty().append($mobUl);
            bootstrap.Offcanvas.getOrCreateInstance(document.getElementById('treeOffcanvas')).show();
        });
        // 列表：打开目录 / 双击行下钻
        $(document).on('click.safety', '#safetyTbody .btn-open', function () {
            if (viewMode !== 'tree') switchView('tree');
            expandPathTo(parseInt($(this).data('id'), 10));
        });
        $(document).on('dblclick.safety', '#safetyTbody tr[data-node-type="folder"]', function () {
            if (viewMode !== 'tree') switchView('tree');
            expandPathTo(parseInt($(this).data('row-id'), 10));
        });
        // 平铺定位锚点
        $(document).on('click.safety', '.flat-locate', function (e) {
            e.preventDefault();
            if (viewMode !== 'tree') switchView('tree');
            expandPathTo(parseInt($(this).data('id'), 10));
        });
        // 多选框（行 / 全选）
        $(document).on('change.safety', '#checkAll', function () {
            var on = $(this).prop('checked');
            $('#safetyTbody tr[data-row-id]').each(function () {
                $(this).find('.row-check').prop('checked', on);
                toggleSelect(parseInt($(this).data('row-id'), 10),
                    $(this).find('td:eq(1)').text().trim(),
                    $(this).data('node-type'), on);
            });
        });
        $(document).on('change.safety', '.row-check', function () {
            onRowCheck(parseInt($(this).closest('tr').data('row-id'), 10));
        });
        // 单条重命名 / 移动
        $(document).on('click.safety', '.btn-rename', function () {
            var $b = $(this);
            openRename(parseInt($b.data('id'), 10), $b.data('type'), $b.data('name'));
        });
        $(document).on('click.safety', '.btn-move', function () {
            var $b = $(this);
            openMove([parseInt($b.data('id'), 10)], [$b.data('name')]);
        });
        // 单条 / 卡片就地删除
        $(document).on('click.safety', '#safetyTbody .btn-del', function () {
            var $tr = $(this).closest('tr');
            openDelete(parseInt($tr.data('row-id'), 10), $tr.data('node-type'),
                $tr.find('td:eq(1)').text().trim());
        });
        $(document).on('click.safety', '.js-card-delete', function () {
            var $b = $(this);
            var rawIds = String($b.attr('data-ids') || '').split(',').map(function (x) {
                return parseInt(x, 10);
            }).filter(function (x) { return x > 0; });
            if (!rawIds.length) return;
            openDelete(rawIds, $b.attr('data-type') || 'file', $b.attr('data-name') || '');
        });
        $('#delPurgeTable').on('change.safety', syncTableDeleteHint);
        $('#btnConfirmDelete').on('click.safety', doDelete);
        // 批量条
        $('#btnBatchMove').on('click.safety', function () {
            var keys = Object.keys(selected);
            openMove(keys.map(Number), keys.map(function (k) { return selected[k].name; }));
        });
        $('#btnBatchDelete').on('click.safety', openBatchDelete);
        $('#btnBatchZip').on('click.safety', function () {
            var keys = Object.keys(selected);
            if (!keys.length) return;
            var q = keys.map(function (k) { return 'ids=' + k; }).join('&');
            window.location.href = '/safety/api/zip?' + q;
        });
        // 重命名提交
        $('#renameForm').on('submit.safety', function (e) {
            e.preventDefault();
            if (!renameTarget) return;
            var name = $('#renameName').val().trim();
            if (!name) return;
            var url = renameTarget.type === 'folder' ? '/safety/api/folder'
                : (renameTarget.type === 'table' ? '/safety/api/table' : '/safety/api/file');
            $.post(url, { action: 'rename', id: renameTarget.id, name: name }, function (r) {
                if (r.success) {
                    showToast('已重命名', 'success');
                    getModal('renameModal').hide();
                    if (viewMode === 'tree') resetTree();
                    else refreshView();
                } else {
                    showToast(r.msg || '重命名失败', 'danger');
                }
            });
        });
        // 移动确认
        $('#btnMoveConfirm').on('click.safety', doMove);
        // 新建目录
        $('#btnNewFolder').on('click.safety', function () {
            $('#newFolderName').val('');
            $('#newFolderParent').text(current.name + (viewMode === 'tree' ? '' : '（当前子树根）'));
            getModal('newFolderModal').show();
            setTimeout(function () { $('#newFolderName').trigger('focus'); }, 200);
        });
        $('#newFolderForm').on('submit.safety', function (e) {
            e.preventDefault();
            var name = $('#newFolderName').val().trim();
            if (!name) return;
            $.post('/safety/api/folder', { action: 'new', parent_id: current.id, name: name }, function (r) {
                if (r.success) {
                    showToast('新建成功', 'success');
                    getModal('newFolderModal').hide();
                    resetTree();
                } else {
                    showToast(r.msg || '新建失败', 'danger');
                }
            });
        });
        // 添加台账（新建单表 / 多工作表批量建表 / 关联已有）
        var sfState = { token: '', suggestions: [], sheets: [], isMulti: false };
        function sfShowTab(mode) {
            var isCreate = mode === 'create';
            $('#sfTabCreate').toggleClass('sc-btn--primary', isCreate).toggleClass('sc-btn--secondary', !isCreate);
            $('#sfTabLink').toggleClass('sc-btn--primary', !isCreate).toggleClass('sc-btn--secondary', isCreate);
            $('#sfPaneCreate').prop('hidden', !isCreate);
            $('#sfPaneLink').prop('hidden', isCreate);
            $('#sfBtnCreateSubmit').prop('hidden', !isCreate || !sfState.token || sfState.isMulti);
            $('#sfBtnCreateMultiSubmit').prop('hidden', !isCreate || !sfState.token || !sfState.isMulti);
            $('#sfBtnLinkSubmit').prop('hidden', isCreate);
            if (!isCreate) {
                $('#sfUnlinkedSelect').html('<option value="">加载中…</option>');
                $.get('/safety/api/table/unlinked', function (r) {
                    var items = (r && r.data && r.data.items) || [];
                    if (!items.length) {
                        $('#sfUnlinkedSelect').html('<option value="">暂无未归入目录的安全工作台账</option>');
                        $('#sfBtnLinkSubmit').prop('disabled', true);
                        return;
                    }
                    var opts = items.map(function (it) {
                        return '<option value="' + escAttr(it.code) + '">' + esc(it.name) +
                            '（' + esc(it.code) + ' · ' + (it.record_count || 0) + ' 条）</option>';
                    }).join('');
                    $('#sfUnlinkedSelect').html(opts);
                    $('#sfBtnLinkSubmit').prop('disabled', false);
                });
            }
        }
        function sfResetCreate() {
            sfState = { token: '', suggestions: [], sheets: [], isMulti: false };
            $('#sfTableFile').val('');
            $('#sfUploadHint').text('');
            $('#sfCreateStepUpload').prop('hidden', false);
            $('#sfCreateStepConfirm').prop('hidden', true);
            $('#sfMultiSheetWrap').prop('hidden', true);
            $('#sfMultiSheetList').empty();
            $('#sfSingleFieldsWrap').prop('hidden', false);
            $('#sfTableCodeField').prop('hidden', false);
            $('#sfBtnCreateSubmit').prop('hidden', true).prop('disabled', false);
            $('#sfBtnCreateMultiSubmit').prop('hidden', true).prop('disabled', false);
        }
        $('#btnAddTable').on('click.safety', function () {
            sfResetCreate();
            sfShowTab('create');
            getModal('safetyTableModal').show();
        });
        $('#sfTabCreate').on('click.safety', function () { sfShowTab('create'); });
        $('#sfTabLink').on('click.safety', function () { sfShowTab('link'); });
        $('#sfMultiCheckAll').on('change.safety', function () {
            var checked = $(this).is(':checked');
            $('#sfMultiSheetList .js-sf-sheet-chk').prop('checked', checked);
        });
        $(document).on('change.safety', '#sfMultiSheetList .js-sf-sheet-chk', function () {
            var $all = $('#sfMultiSheetList .js-sf-sheet-chk');
            var allChecked = $all.length > 0 && $all.filter(':checked').length === $all.length;
            $('#sfMultiCheckAll').prop('checked', allChecked);
        });
        $('#sfTableFile').on('change.safety', function () {
            var f = this.files && this.files[0];
            if (!f) return;
            var fd = new FormData();
            fd.append('file', f);
            $('#sfUploadHint').text('正在解析文件…');
            $.ajax({ url: '/safety/api/table/upload', type: 'POST', data: fd, processData: false, contentType: false })
                .done(function (r) {
                    if (!r.success) { $('#sfUploadHint').text(r.msg || '解析失败'); showToast(r.msg || '解析失败', 'danger'); return; }
                    var d = r.data || {};
                    sfState.token = d.token || '';
                    sfState.suggestions = d.suggestions || [];
                    var previews = Array.isArray(d.sheets_preview) ? d.sheets_preview : [];
                    var sheetMap = {};
                    var uniqueSheets = [];
                    previews.forEach(function (sp) {
                        var sn = (sp && sp.sheet_name) ? String(sp.sheet_name).trim() : '';
                        if (!sn) return;
                        if (!sheetMap[sn]) {
                            sheetMap[sn] = {
                                sheet_name: sn,
                                field_count: sp.field_count || 0,
                                row_count: sp.row_count || 0,
                                headers: sp.headers || []
                            };
                            uniqueSheets.push(sheetMap[sn]);
                        } else {
                            sheetMap[sn].row_count += (sp.row_count || 0);
                            if ((sp.field_count || 0) > sheetMap[sn].field_count) {
                                sheetMap[sn].field_count = sp.field_count || 0;
                            }
                        }
                    });
                    sfState.sheets = uniqueSheets;
                    sfState.isMulti = uniqueSheets.length > 1;
                    $('#sfTableName').val(d.default_name || '');
                    $('#sfTableCode').val(d.default_code || '');

                    if (sfState.isMulti) {
                        $('#sfTableCodeField').prop('hidden', true);
                        $('#sfSingleFieldsWrap').prop('hidden', true);
                        $('#sfMultiSheetWrap').prop('hidden', false);
                        $('#sfMultiCheckAll').prop('checked', true);
                        var totalRows = uniqueSheets.reduce(function (acc, s) { return acc + (s.row_count || 0); }, 0);
                        $('#sfMultiSummary').text('检测到 ' + uniqueSheets.length + ' 个工作表（共 ' + totalRows + ' 行），勾选需要导入的工作表：');
                        var listHtml = uniqueSheets.map(function (sh) {
                            var hdrPreview = (sh.headers || []).slice(0, 5).join(' / ');
                            if ((sh.headers || []).length > 5) hdrPreview += ' 等';
                            return '<label class="sf-multi-item">' +
                                '<input type="checkbox" class="form-check-input js-sf-sheet-chk" value="' + escAttr(sh.sheet_name) + '" checked>' +
                                '<span class="sf-multi-item__main">' +
                                    '<span class="sf-multi-item__name">' + esc(sh.sheet_name) + '</span>' +
                                    '<span class="sf-multi-item__meta">' + (sh.field_count || 0) + ' 列 · ' + (sh.row_count || 0) + ' 行' +
                                        (hdrPreview ? (' · ' + esc(hdrPreview)) : '') + '</span>' +
                                '</span></label>';
                        }).join('');
                        $('#sfMultiSheetList').html(listHtml);
                        $('#sfConfirmMeta').text('导入后将在当前目录自动归组为一张多表台账卡片，点击「数据预览」即可切换各工作表。');
                        $('#sfCreateStepUpload').prop('hidden', true);
                        $('#sfCreateStepConfirm').prop('hidden', false);
                        $('#sfBtnCreateSubmit').prop('hidden', true);
                        $('#sfBtnCreateMultiSubmit').prop('hidden', false).prop('disabled', false);
                        return;
                    }

                    $('#sfTableCodeField').prop('hidden', false);
                    $('#sfSingleFieldsWrap').prop('hidden', false);
                    $('#sfMultiSheetWrap').prop('hidden', true);
                    var rowsHtml = sfState.suggestions.map(function (s, idx) {
                        return '<tr data-idx="' + idx + '">' +
                            '<td><input type="text" class="sc-input js-sf-disp" value="' + escAttr(s.display_name || '') + '"></td>' +
                            '<td><select class="sc-select js-sf-dtype">' +
                            '<option value="text"' + (s.data_type === 'text' ? ' selected' : '') + '>文本</option>' +
                            '<option value="number"' + (s.data_type === 'number' ? ' selected' : '') + '>数字</option>' +
                            '<option value="date"' + (s.data_type === 'date' ? ' selected' : '') + '>日期</option></select></td>' +
                            '<td class="text-center"><input type="checkbox" class="form-check-input js-sf-req"' + (s.is_required ? ' checked' : '') + '></td></tr>';
                    }).join('');
                    $('#sfFieldBody').html(rowsHtml);
                    $('#sfConfirmMeta').text('共解析 ' + (d.row_count || 0) + ' 行' + (d.will_async ? '（超过 2000 行，将后台分批导入）' : ''));
                    $('#sfCreateStepUpload').prop('hidden', true);
                    $('#sfCreateStepConfirm').prop('hidden', false);
                    $('#sfBtnCreateMultiSubmit').prop('hidden', true);
                    $('#sfBtnCreateSubmit').prop('hidden', false).prop('disabled', false);
                }).fail(function (xhr) {
                    var msg = (xhr.responseJSON && xhr.responseJSON.msg) || '上传失败';
                    $('#sfUploadHint').text(msg);
                    showToast(msg, 'danger');
                });
        });
        $('#sfBtnCreateMultiSubmit').on('click.safety', function () {
            var sheetNames = [];
            $('#sfMultiSheetList .js-sf-sheet-chk:checked').each(function () {
                var v = $(this).val();
                if (v) sheetNames.push(v);
            });
            if (!sheetNames.length) {
                showToast('请至少选择一个工作表', 'warning');
                return;
            }
            var baseName = $.trim($('#sfTableName').val());
            var $btn = $(this).prop('disabled', true);
            $.ajax({
                url: '/safety/api/table/create-multi', type: 'POST', contentType: 'application/json',
                data: JSON.stringify({
                    parent_id: current.id || 0,
                    token: sfState.token,
                    base_name: baseName,
                    sheet_names: sheetNames
                })
            }).done(function (r) {
                if (!r.success) { showToast(r.msg || '导入失败', 'danger'); $btn.prop('disabled', false); return; }
                showToast(r.msg || ('已成功导入 ' + sheetNames.length + ' 个工作表'), 'success');
                getModal('safetyTableModal').hide();
                resetTree();
            }).fail(function (xhr) {
                showToast((xhr.responseJSON && xhr.responseJSON.msg) || '导入失败', 'danger');
                $btn.prop('disabled', false);
            });
        });
        $('#sfBtnCreateSubmit').on('click.safety', function () {
            var fields = [];
            $('#sfFieldBody tr').each(function (i) {
                var s = sfState.suggestions[i] || {};
                fields.push({
                    code: s.code || ('f' + (i < 10 ? '0' + i : i)),
                    display_name: $.trim($(this).find('.js-sf-disp').val()),
                    data_type: $(this).find('.js-sf-dtype').val() || 'text',
                    sensitivity: s.sensitivity || 'none',
                    is_required: $(this).find('.js-sf-req').is(':checked')
                });
            });
            var $btn = $(this).prop('disabled', true);
            $.ajax({
                url: '/safety/api/table/create', type: 'POST', contentType: 'application/json',
                data: JSON.stringify({
                    parent_id: current.id || 0, token: sfState.token,
                    name: $.trim($('#sfTableName').val()), code: $.trim($('#sfTableCode').val()),
                    fields: fields, skip_error_rows: $('#sfSkipErrors').is(':checked')
                })
            }).done(function (r) {
                if (!r.success) { showToast(r.msg || '建表失败', 'danger'); $btn.prop('disabled', false); return; }
                showToast(r.msg || '台账已导入', 'success');
                getModal('safetyTableModal').hide();
                resetTree();
            }).fail(function (xhr) {
                showToast((xhr.responseJSON && xhr.responseJSON.msg) || '建表失败', 'danger');
                $btn.prop('disabled', false);
            });
        });
        $('#sfBtnLinkSubmit').on('click.safety', function () {
            var code = $('#sfUnlinkedSelect').val();
            if (!code) { showToast('请选择要关联的台账', 'warning'); return; }
            $.post('/safety/api/table/link', { parent_id: current.id || 0, table_code: code }, function (r) {
                if (!r.success) { showToast(r.msg || '关联失败', 'danger'); return; }
                showToast('关联成功', 'success');
                getModal('safetyTableModal').hide();
                resetTree();
            });
        });
        // 上传（按钮 + 拖拽）
        $('#btnUpload').on('click.safety', function () {
            $('#uploadInput').val('').trigger('click');
        });
        $('#uploadInput').on('change.safety', function () {
            uploadFiles(this.files);
        });
        var dragDepth = 0;
        $(document).on('dragenter.safety', function (e) {
            var dt = e.originalEvent && e.originalEvent.dataTransfer;
            if (!dt || !dt.types || dt.types.indexOf('Files') < 0) return;
            dragDepth++;
            $('#dropzone').removeClass('d-none').addClass('dropzone-active');
        }).on('dragover.safety', function (e) {
            e.preventDefault();
        }).on('dragleave.safety', function () {
            if (--dragDepth <= 0) {
                dragDepth = 0;
                $('#dropzone').addClass('d-none').removeClass('dropzone-active');
            }
        }).on('drop.safety', function (e) {
            e.preventDefault();
            dragDepth = 0;
            $('#dropzone').addClass('d-none').removeClass('dropzone-active');
            var dt = e.originalEvent && e.originalEvent.dataTransfer;
            if (dt && dt.files && dt.files.length) uploadFiles(dt.files);
        });
        // 网格卡片 → 灯箱
        $(document).on('click.safety', '.grid-card', function () {
            openLightbox(parseInt($(this).data('idx'), 10));
        });
        $('#lightboxPrev').on('click.safety', function () { lightboxStep(-1); });
        $('#lightboxNext').on('click.safety', function () { lightboxStep(1); });
        // 左右翻看 + Esc 关闭（Esc 不依赖 modal 焦点，验收要求键盘可关闭）
        $(document).on('keydown.safety', function (e) {
            var $lb = $('#lightboxModal');
            if (!$lb.hasClass('show')) return;
            if (e.key === 'Escape') { getModal('lightboxModal').hide(); return; }
            if (e.key === 'ArrowLeft') lightboxStep(-1);
            if (e.key === 'ArrowRight') lightboxStep(1);
        });

        // 225/226：安全工作卡 2 — 数据台账行内多工作表预览（按台账组自动归组，单表隐藏胶囊，敏感列标提示）
        function isR12Field(f) {
            if (!f) return false;
            if (f.sensitivity && f.sensitivity !== 'none' && f.sensitivity !== 'normal') return true;
            var dn = String(f.display_name || f.code || '');
            return R12_KEYWORDS.some(function (k) { return dn.indexOf(k) !== -1; });
        }
        function renderPreviewSheets(activeCode, sheets) {
            var $bar = $('#sfPreviewSheets');
            var $badge = $('#sfPreviewSheetBadge');
            if (!$bar.length) return;
            var list = Array.isArray(sheets) ? sheets : [];
            if (list.length <= 1) {
                $bar.hide().empty();
                $badge.hide().text('');
                return;
            }
            $badge.text('共 ' + list.length + ' 张工作表').show();
            var html = list.map(function (s) {
                var active = (s.table_code === activeCode) ? ' is-active' : '';
                var colTxt = s.field_count ? (' (' + s.field_count + '列)') : '';
                return '<button type="button" class="sf-preview-sheet-btn' + active + '" ' +
                    'role="tab" aria-selected="' + (active ? 'true' : 'false') + '" ' +
                    'data-code="' + escAttr(s.table_code) + '" ' +
                    'data-name="' + escAttr(s.sheet_name || s.name) + '">' +
                    esc(s.sheet_name || s.name) + esc(colTxt) + '</button>';
            }).join('');
            $bar.html(html).show();
        }
        function openInlinePreview(code, displayTitle, sheetsList, activeSheetLabel) {
            if (!code) return;
            var myReq = ++previewReq;
            var $card = $('#sfInlinePreviewCard');
            var $body = $('#sfPreviewBody');
            var list = (Array.isArray(sheetsList) && sheetsList.length)
                ? sheetsList
                : [{ table_code: code, name: displayTitle || code, sheet_name: displayTitle || code }];
            activePreviewSheets = list;
            var titleText = list.length > 1
                ? ((displayTitle || code) + '（共 ' + list.length + ' 张表）')
                : (displayTitle || code);
            var curSheetObj = list.filter(function (s) { return s.table_code === code; })[0] || list[0];
            var sheetLabel = activeSheetLabel || (curSheetObj && (curSheetObj.sheet_name || curSheetObj.name)) || displayTitle || code;
            $('#sfPreviewTitle').text(titleText).data('base-title', displayTitle || code);
            $('#sfPreviewMeta').text('加载中…');
            $('#sfPreviewFullLink').attr('href', '/safety/roster/' + encodeURIComponent(code) + '/');
            renderPreviewSheets(code, list);
            $('#sfPreviewFootInfo').text('当前工作表：' + sheetLabel + ' · 敏感信息按右上角权限自动隐藏或显示');
            $body.html('<div class="text-center text-muted small py-4">正在加载台账数据…</div>');
            $card.show();
            $.when(
                $.getJSON('/dynatable/api/t/' + encodeURIComponent(code) + '/fields'),
                $.getJSON('/dynatable/api/t/' + encodeURIComponent(code) + '/records', { page: 1, limit: 10 })
            ).done(function (fRes, rRes) {
                if (myReq !== previewReq) return;
                var fields = (fRes[0] && fRes[0].data) || [];
                var rows = (rRes[0] && rRes[0].data) || [];
                var total = (rRes[0] && (rRes[0].total != null ? rRes[0].total : rows.length)) || 0;
                $('#sfPreviewMeta').text('共 ' + total + ' 条 · ' + fields.length + ' 列（预览前 ' + rows.length + ' 条）');
                $('#sfPreviewFootInfo').text(
                    '当前工作表：' + sheetLabel + '（' + fields.length + '列）· 敏感信息按右上角权限自动隐藏或显示'
                );
                if (!fields.length) {
                    $body.html('<div class="text-center text-muted small py-4">该台账暂无字段定义</div>');
                    return;
                }
                var th = '<tr><th class="sc-table__th" style="width:44px">#</th>' +
                    fields.map(function (f) {
                        var r12 = isR12Field(f) ? '<span class="sf-r12-tag">(敏感)</span>' : '';
                        return '<th class="sc-table__th">' + esc(f.display_name || f.code) + r12 + '</th>';
                    }).join('') + '</tr>';
                var tb = rows.length ? rows.map(function (row, idx) {
                    return '<tr><td>' + (idx + 1) + '</td>' + fields.map(function (f) {
                        var v = row[f.code];
                        return '<td>' + esc(v == null || v === '' ? '—' : String(v)) + '</td>';
                    }).join('') + '</tr>';
                }).join('') : ('<tr><td colspan="' + (fields.length + 1) + '" class="text-center text-muted py-4">暂无数据记录</td></tr>');
                $body.html('<div class="sf-preview-table-wrap"><table class="sc-table"><thead class="sc-table__head">' + th + '</thead><tbody>' + tb + '</tbody></table></div>');
            }).fail(function () {
                if (myReq !== previewReq) return;
                $('#sfPreviewMeta').text('加载失败');
                $body.html('<div class="text-center text-danger small py-4">台账数据预览加载失败，请点击右下角「进入完整台账」查看。</div>');
            });
        }
        $(document).on('click.safety', '.js-sf-inline-preview', function () {
            var $btn = $(this);
            var gkey = $btn.data('group-key');
            if (gkey && currentGroups[gkey]) {
                var grp = currentGroups[gkey];
                var first = grp.sheets[0];
                openInlinePreview(first.table_code, grp.base_name, grp.sheets, first.sheet_name);
            } else {
                var code = $btn.data('code');
                var name = $btn.data('name');
                openInlinePreview(code, name, [{ table_code: code, name: name, sheet_name: name }], name);
            }
        });
        $(document).on('click.safety', '.sf-preview-sheet-btn', function () {
            var $btn = $(this);
            var code = $btn.data('code');
            var sheetName = $btn.data('name');
            var baseTitle = $('#sfPreviewTitle').data('base-title') || sheetName;
            openInlinePreview(code, baseTitle, activePreviewSheets, sheetName);
        });
        $('#btnSfClosePreview').on('click.safety', function () {
            $('#sfInlinePreviewCard').hide();
        });
    }

    // ---------------- 启动 ----------------
    registerEvents();
    var lastId = deepLinkNode() || restoreLast();
    if (lastId) setDeepLink(lastId);
    fetchChildren(0, false, function (ok) {
        if (!ok) {
            $('#safetyTree').html('<div class="text-muted small p-2">加载失败，请刷新重试</div>');
            return;
        }
        renderInto($('#safetyTree'), 0);
        var rootItems = (cache[0] && cache[0].items) || [];
        var folderItems = rootItems.filter(function (x) { return x && x.node_type === 'folder'; });
        $('#sfDirCountBadge').text(folderItems.length + ' 类');
        function selectDefaultDir() {
            var pick = folderItems.filter(function (x) { return (x.child_count || 0) > 0; })[0] || folderItems[0];
            if (pick) {
                pathChain = [{ id: pick.id, name: pick.name }];
                setCurrentNode(pick);
            } else {
                pathChain = [];
                setCurrentNode({ id: 0, name: ROOT_NAME });
            }
        }
        if (lastId > 0) {
            expandPathTo(lastId, function (succ) {
                if (!succ) selectDefaultDir();
            });
        } else {
            selectDefaultDir();
        }
    });
})();
