/**
 * 居民查询页逻辑（173 ADR-022 交互重构）
 * 依赖：jQuery、Bootstrap、utils.js、resident_detail_modal.js
 */
(function () {
    'use strict';

    var currentPage = 1;
    var pageSize= 15;
    var totalPages = 1;
    var queryMode = 'detail'; // 'detail' | 'household'
    var selectedGroup = '';
    var inactiveOnly = false;
    var idCardInvalidOnly = false;
    var expandedHouseholds = {};
    var selectedImportFile = null;

    function esc(v) {
        if (v === null || v === undefined) return '';
        return String(v)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function fmtNum(n) {
        return Number(n || 0).toLocaleString('zh-CN');
    }

    // ─── 初始化下拉字典 + 首屏直出 KPI 与第 1 页 ──────────────────────

    function syncDynamicSelect(selector, placeholder, items) {
        var $sel = $(selector);
        if (!$sel.length) return;
        var cur = $sel.val() || '';
        var html = '<option value="">' + esc(placeholder) + '</option>';
        (Array.isArray(items) ? items : []).forEach(function (val) {
            if (val) html += '<option value="' + esc(val) + '">' + esc(val) + '</option>';
        });
        $sel.html(html);
        if (cur && $sel.find('option').filter(function () { return this.value === cur; }).length) {
            $sel.val(cur);
        }
        $sel.trigger('refresh.cs');
    }

    function initSelects() {
        // 175：筛选项改由 /resident/api/stats 的 filter_options 按真实业务数据动态填充，
        // 不再请求不存在的 /api/dicts/ 接口（消除进页双红 toast）。
    }

    function loadStats() {
        $.get('/resident/api/stats', function (res) {
            if (!res || !res.success || !res.data) return;
            var d = res.data;
            $('#kpiActiveVal').text(fmtNum(d.active_count) + ' 人');
            $('#kpiActiveSub').text('全库 ' + fmtNum(d.total_all) + ' 人（含已死亡/迁出）');
            $('#kpiHhVal').text(fmtNum(d.household_count) + ' 户');
            $('#kpiInflowVal').text(fmtNum(d.inflow_count) + ' 人');
            $('#kpiInactiveVal').text(fmtNum(d.inactive_count) + ' 人');
            $('#kpiInactiveSub').text('已死亡 ' + fmtNum(d.deceased_count) + ' 人 · 迁出 ' + fmtNum(d.moved_out_count) + ' 人');
            $('#kpiIdErrorVal').text(fmtNum(d.id_card_error_count) + ' 人');
            var fo = d.filter_options || {};
            syncDynamicSelect('#searchVillageGroup', '全部', fo.village_groups);
            syncDynamicSelect('#searchPoliticsStatus', '全部', fo.politics_statuses);
            syncDynamicSelect('#searchHouseholdType', '全部', fo.household_types);
            syncDynamicSelect('#searchHouseholdProp', '全部标签/户属性', fo.household_props);
            renderGroupRail(d);
        });
    }

    function renderGroupRail(d) {
        var groups = Array.isArray(d.groups) ? d.groups : [];
        var flowVal = $('#searchFlowStatus').val();
        var html = '<button type="button" class="rq-seg-btn' + (!selectedGroup && flowVal !== '流入' ? ' is-active' : '') + '" data-group="">全部 (' + fmtNum(d.total_all) + ')</button>';
        groups.forEach(function (g) {
            var active = selectedGroup === g.name ? ' is-active' : '';
            html += '<button type="button" class="rq-seg-btn' + active + '" data-group="' + esc(g.name) + '">' + esc(g.name) + ' (' + fmtNum(g.count) + ')</button>';
        });
        html += '<button type="button" class="rq-seg-btn' + (flowVal === '流入' && !selectedGroup ? ' is-active' : '') + '" data-inflow="1">流入（党员户籍不在 ' + fmtNum(d.inflow_count) + '）</button>';
        $('#groupRail').html(html);
    }

    function syncKpiHighlight() {
        $('.rq-kpi-card').removeClass('is-selected');
        if (queryMode === 'household') {
            $('#kpiHousehold').addClass('is-selected');
        } else if (idCardInvalidOnly) {
            $('#kpiIdError').addClass('is-selected');
        } else if (inactiveOnly) {
            $('#kpiInactive').addClass('is-selected');
        } else if ($('#searchFlowStatus').val() === '流入') {
            $('#kpiInflow').addClass('is-selected');
        } else {
            $('#kpiAll').addClass('is-selected');
        }
    }

    // ─── 参数组装与筛选芯片 ────────────────────────────────────────────

    function getSearchParams() {
        var params = {};
        var kw = $.trim($('#searchKeyword').val());
        var status = $('#searchStatus').val();
        var flowStatus = $('#searchFlowStatus').val();
        var hhProp = $('#searchHouseholdProp').val();
        var gender = $('#searchGender').val();
        var ageMin = $.trim($('#searchAgeMin').val());
        var ageMax = $.trim($('#searchAgeMax').val());
        var politics = $('#searchPoliticsStatus').val();
        var hhType = $('#searchHouseholdType').val();
        var vgroup = selectedGroup || $('#searchVillageGroup').val();
        var address = $.trim($('#searchAddress').val());
        var hhCode = $.trim($('#searchHouseholdCode').val());
        var phone = $.trim($('#searchPhone').val());

        if (kw) params.keyword = kw;
        if (status) params.status = status;
        if (flowStatus) params.flow_status = flowStatus;
        if (hhProp) params.household_property = hhProp;
        if (gender) params.gender = gender;
        if (ageMin) params.age_min = ageMin;
        if (ageMax) params.age_max = ageMax;
        if (politics) params.politics_status = politics;
        if (hhType) params.household_type = hhType;
        if (vgroup) params.village_group = vgroup;
        if (address) params.address = address;
        if (hhCode) params.household_code = hhCode;
        if (phone) params.phone = phone;
        if (inactiveOnly) params.inactive_only = '1';
        if (idCardInvalidOnly) params.id_card_invalid = '1';
        return params;
    }

    function renderActiveChips() {
        var chips = [];
        var advActive = 0;

        function pushChip(label, clearFn, isAdv) {
            chips.push({ label: label, clear: clearFn });
            if (isAdv) advActive++;
        }

        var kw = $.trim($('#searchKeyword').val());
        if (kw) pushChip('关键词: ' + kw, function () { $('#searchKeyword').val(''); }, false);
        var st = $('#searchStatus').val();
        if (st) {
            var stMap = { normal: '正常', deceased: '已死亡', moved_out: '迁出' };
            pushChip('状态: ' + (stMap[st] || st), function () { $('#searchStatus').val(''); }, false);
        }
        var fl = $('#searchFlowStatus').val();
        if (fl) pushChip('流动: ' + fl, function () { $('#searchFlowStatus').val(''); }, false);
        var hp = $('#searchHouseholdProp').val();
        if (hp) pushChip('户属性: ' + hp, function () { $('#searchHouseholdProp').val(''); }, false);
        if (inactiveOnly) pushChip('历史留档: 已死亡/迁出', function () { inactiveOnly = false; }, false);
        if (idCardInvalidOnly) pushChip('身份证错误', function () { idCardInvalidOnly = false; }, false);
        if (selectedGroup) pushChip('所在组: ' + selectedGroup, function () { selectedGroup = ''; $('#searchVillageGroup').val(''); }, false);

        var gd = $('#searchGender').val();
        if (gd) pushChip('性别: ' + gd, function () { $('#searchGender').val(''); }, true);
        var amin = $.trim($('#searchAgeMin').val());
        var amax = $.trim($('#searchAgeMax').val());
        if (amin || amax) pushChip('年龄: ' + (amin || '0') + '~' + (amax || '∞'), function () { $('#searchAgeMin').val(''); $('#searchAgeMax').val(''); }, true);
        var pol = $('#searchPoliticsStatus').val();
        if (pol) pushChip('政治面貌: ' + pol, function () { $('#searchPoliticsStatus').val(''); }, true);
        var ht = $('#searchHouseholdType').val();
        if (ht) pushChip('户口类型: ' + ht, function () { $('#searchHouseholdType').val(''); }, true);
        var vgSel = $('#searchVillageGroup').val();
        if (vgSel && !selectedGroup) pushChip('所在组: ' + vgSel, function () { $('#searchVillageGroup').val(''); }, true);
        var addr = $.trim($('#searchAddress').val());
        if (addr) pushChip('住址: ' + addr, function () { $('#searchAddress').val(''); }, true);
        var hc = $.trim($('#searchHouseholdCode').val());
        if (hc) pushChip('户号: ' + hc, function () { $('#searchHouseholdCode').val(''); }, true);
        var ph = $.trim($('#searchPhone').val());
        if (ph) pushChip('电话: ' + ph, function () { $('#searchPhone').val(''); }, true);

        if (advActive > 0) {
            $('#advCount').text(advActive).show();
        } else {
            $('#advCount').hide();
        }

        var $bar = $('#activeChips');
        if (!chips.length) {
            $bar.removeClass('is-show').empty();
            return;
        }
        var html = '<span style="color:var(--rq-muted)">已选筛选：</span>';
        chips.forEach(function (c, idx) {
            html += '<span class="rq-filter-chip">' + esc(c.label) + '<button type="button" data-chip-idx="' + idx + '" aria-label="移除筛选">&times;</button></span>';
        });
        html += '<button type="button" class="rq-action-link" id="btnClearAllChips">清空全部</button>';
        $bar.html(html).addClass('is-show');
        $bar.find('button[data-chip-idx]').on('click', function () {
            var idx = parseInt($(this).attr('data-chip-idx'), 10);
            if (chips[idx]) chips[idx].clear();
            currentPage = 1;
            loadData();
        });
        $('#btnClearAllChips').on('click', function () {
            resetFilters();
        });
    }

    // ─── 状态/流动徽章渲染（纯 ADR-022 语义类，零裸色值） ──────────────

    function renderStatusBadge(r) {
        if (r.status === 'deceased') {
            var tip = r.status_date ? ' (' + esc(r.status_date) + ')' : '';
            return '<span class="adr-badge adr-badge--danger">已死亡' + tip + '</span>';
        }
        if (r.status === 'moved_out') {
            return '<span class="adr-badge adr-badge--warn">迁出</span>';
        }
        return '<span class="adr-badge adr-badge--ok">正常</span>';
    }

    function renderFlowBadge(flow) {
        if (flow === '流入') return '<span class="adr-badge adr-badge--info">流入</span>';
        if (flow === '流出') return '<span class="adr-badge adr-badge--warn">流出</span>';
        return '<span class="adr-badge">常住</span>';
    }

    // ─── 数据加载与渲染 ────────────────────────────────────────────────

    function loadData() {
        syncKpiHighlight();
        renderActiveChips();
        if (queryMode === 'household') {
            loadHouseholdSummary();
        } else {
            loadResidentList();
        }
    }

    function initTableColToggle(mode) {
        if (typeof scColToggle === 'undefined' || !scColToggle.init) return;
        if (mode === 'household') {
            scColToggle.init('#residentTable', {
                headRow: '#householdHead',
                toggleLabel: '列选择',
                fixed: [0, 1, 7],
                storageKey: 'resident_hh_col_v1'
            });
        } else {
            scColToggle.init('#residentTable', {
                headRow: '#detailHead',
                toggleLabel: '列选择',
                fixed: [0, 1, 21],
                storageKey: 'resident_detail_col_v3',
                defaultVisibleLabels: ['#', '姓名', '性别', '年龄', '身份证号（脱敏）', '联系电话', '所在组', '户号', '家庭住址', '与户主关系', '户属性', '标签', '状态', '流动', '备注', '操作']
            });
        }
    }

    function loadResidentList() {
        var params = getSearchParams();
        params.page = currentPage;
        params.limit = pageSize;
        $('#detailHead').show();
        $('#householdHead').hide();
        initTableColToggle('detail');
        $('#exportLabel').text('导出明细');
        $('#residentTbody').html('<tr><td colspan="22" class="text-center text-muted py-4">正在查询居民档案...</td></tr>');

        $.get('/resident/api/list', params, function (res) {
            if (!res || !res.success) {
                $('#residentTbody').html('<tr><td colspan="22" class="text-center text-muted py-4">' + esc((res && res.msg) || '查询失败') + '</td></tr>');
                return;
            }
            var d = res.data || {};
            var items = d.data || [];
            totalPages = d.pages || 1;
            var total = d.total || 0;
            $('#totalCount').text(total);
            $('#pageInfo').text(' · 第 ' + currentPage + ' / ' + totalPages + ' 页');
            $('#footerInfo').text('每页 ' + pageSize + ' 条');
            $('#statsText').text('查询结果：' + fmtNum(total) + ' 人');
            renderDetailRows(items);
            renderPagination();
        }).fail(function () {
            $('#residentTbody').html('<tr><td colspan="22" class="text-center text-muted py-4">网络请求失败，请重试</td></tr>');
        });
    }

    function renderDetailRows(items) {
        if (!items.length) {
            $('#residentTbody').html('<tr><td colspan="22" class="text-center text-muted py-4">当前筛选条件下暂无居民记录</td></tr>');
            return;
        }
        var startIdx = (currentPage - 1) * pageSize;
        var html = items.map(function (r, idx) {
            var inactiveCls = r.status && r.status !== 'normal' ? ' is-inactive' : '';
            var ageTxt = (r.age !== '' && r.age !== null && r.age !== undefined) ? (r.age + '岁') : '-';
            var groupHtml = r.village_group ? '<span class="adr-badge">' + esc(r.village_group) + '</span>' : '-';
            var polHtml = r.politics_status === '中共党员'
                ? '<span class="adr-badge adr-badge--dark">中共党员</span>'
                : esc(r.politics_status || '-');
            var tags = Array.isArray(r.tags) ? r.tags : [];
            var tagsHtml = tags.length
                ? tags.map(function (t) { return '<span class="adr-badge adr-badge--warn">' + esc(t) + '</span>'; }).join(' ')
                : '-';
            var addrTxt = r.address || '-';
            var detailTxt = r.identity_detail || '-';
            var remarkTxt = r.remark || '-';
            var localHtml = r.is_local
                ? '<span class="adr-badge' + (r.is_local === '否' ? ' adr-badge--warn' : '') + '">' + esc(r.is_local) + '</span>'
                : '-';
            return '<tr class="rq-table-row' + inactiveCls + '" data-id="' + r.id + '">'
                + '<td class="rq-mono">' + (startIdx + idx + 1) + '</td>'
                + '<td class="rq-cell-name">' + esc(r.name || '-') + '</td>'
                + '<td>' + esc(r.gender || '-') + '</td>'
                + '<td class="rq-mono">' + esc(ageTxt) + '</td>'
                + '<td>' + esc(r.nation || '-') + '</td>'
                + '<td class="rq-mono">' + esc(r.id_card || '-')
                + (r.id_card_invalid ? ' <span class="adr-badge adr-badge--danger" title="' + escAttr(r.id_card_issue || '身份证校验异常') + '">有误</span>' : '')
                + '</td>'
                + '<td class="rq-mono">' + esc(r.phone || '-') + '</td>'
                + '<td>' + groupHtml + '</td>'
                + '<td class="rq-mono">' + esc(r.household_code || '-') + '</td>'
                + '<td class="rq-td-clip" title="' + escAttr(addrTxt) + '">' + esc(addrTxt) + '</td>'
                + '<td>' + polHtml + '</td>'
                + '<td>' + esc(r.household_type || '-') + '</td>'
                + '<td>' + localHtml + '</td>'
                + '<td>' + esc(r.relationship || '-') + '</td>'
                + '<td>' + esc(r.household_property || '-') + '</td>'
                + '<td class="rq-td-clip" title="' + escAttr(detailTxt) + '">' + esc(detailTxt) + '</td>'
                + '<td>' + tagsHtml + '</td>'
                + '<td>' + renderStatusBadge(r) + '</td>'
                + '<td class="rq-mono">' + esc(r.death_time || r.status_date || '-') + '</td>'
                + '<td>' + (renderFlowBadge(r.flow_status) || '-') + '</td>'
                + '<td class="rq-td-clip" title="' + escAttr(remarkTxt) + '">' + esc(remarkTxt) + '</td>'
                + '<td class="rq-actions-cell">'
                + '<button type="button" class="rq-action-link btn-view" data-id="' + r.id + '">详情</button>'
                + '<button type="button" class="rq-action-link btn-family" data-id="' + r.id + '">同户</button>'
                + '<button type="button" class="rq-action-link btn-edit" data-id="' + r.id + '">编辑</button>'
                + '</td>'
                + '</tr>';
        }).join('');
        $('#residentTbody').html(html);
    }

    function loadHouseholdSummary() {
        var params = getSearchParams();
        params.page = currentPage;
        params.limit = pageSize;
        $('#detailHead').hide();
        $('#householdHead').show();
        initTableColToggle('household');
        $('#exportLabel').text('导出按户');
        $('#residentTbody').html('<tr><td colspan="8" class="text-center text-muted py-4">正在加载按户汇总...</td></tr>');

        $.get('/resident/api/household-summary', params, function (res) {
            if (!res || !res.success) {
                $('#residentTbody').html('<tr><td colspan="8" class="text-center text-muted py-4">' + esc((res && res.msg) || '查询失败') + '</td></tr>');
                return;
            }
            var d = res.data || {};
            var items = d.data || [];
            totalPages = d.pages || 1;
            var totalHh = d.total_households || 0;
            var totalP = d.total_persons || 0;
            $('#totalCount').text(totalHh);
            $('#pageInfo').text(' · 第 ' + currentPage + ' / ' + totalPages + ' 页');
            $('#footerInfo').text('每页 ' + pageSize + ' 户');
            $('#statsText').text('查询结果：' + fmtNum(totalHh) + ' 户 · ' + fmtNum(totalP) + ' 人');
            renderHouseholdRows(items);
            renderPagination();
        }).fail(function () {
            $('#residentTbody').html('<tr><td colspan="8" class="text-center text-muted py-4">网络请求失败，请重试</td></tr>');
        });
    }

    function renderHouseholdRows(items) {
        if (!items.length) {
            $('#residentTbody').html('<tr><td colspan="8" class="text-center text-muted py-4">当前筛选条件下暂无户籍汇总记录</td></tr>');
            return;
        }
        var startIdx = (currentPage - 1) * pageSize;
        var html = items.map(function (hh, idx) {
            var hhKey = hh.household_code || ('head_' + hh.head_id);
            var isExp = !!expandedHouseholds[hhKey];
            var warnTag = hh.has_deceased
                ? '<span class="adr-badge adr-badge--danger">含已死亡</span>'
                : (hh.has_moved ? '<span class="adr-badge adr-badge--warn">含迁出</span>' : '<span class="adr-badge adr-badge--ok">全户正常</span>');
            var propTag = hh.household_property
                ? '<span class="adr-badge adr-badge--warn">' + esc(hh.household_property) + '</span> '
                : '';
            var groupHtml = hh.village_group ? '<span class="adr-badge">' + esc(hh.village_group) + '</span> ' : '';
            var row = '<tr class="rq-table-row" data-id="' + hh.head_id + '">'
                + '<td class="rq-mono">' + (startIdx + idx + 1) + '</td>'
                + '<td><div class="rq-cell-name">' + esc(hh.head_name || hh.household_name) + '</div><div class="rq-cell-sub rq-mono">' + esc(hh.household_code || '无户号') + '</div></td>'
                + '<td>' + groupHtml + esc(hh.address || '-') + '</td>'
                + '<td class="rq-mono">' + esc(hh.head_id_card || '-') + '</td>'
                + '<td class="rq-mono">' + esc(hh.head_phone || '-') + '</td>'
                + '<td><span class="adr-badge adr-badge--dark">' + (hh.member_count || 0) + ' 人</span></td>'
                + '<td>' + propTag + warnTag + '</td>'
                + '<td class="rq-actions-cell">'
                + '<button type="button" class="rq-action-link btn-expand-hh" data-hh-key="' + esc(hhKey) + '">' + (isExp ? '收起成员' : '展开成员') + '</button>'
                + '<button type="button" class="rq-action-link btn-view" data-id="' + hh.head_id + '">全户档案</button>'
                + '</td>'
                + '</tr>';
            if (isExp) {
                var members = Array.isArray(hh.members) ? hh.members : [];
                var cards = members.map(function (m) {
                    var mSub = [m.relationship || '成员', m.gender, m.age !== '' && m.age !== null && m.age !== undefined ? (m.age + '岁') : ''].filter(Boolean).join(' · ');
                    return '<span class="rq-member-mini-card" data-member-id="' + m.id + '">'
                        + '<strong>' + esc(m.name) + '</strong>'
                        + '<span style="color:var(--rq-muted)">' + esc(mSub) + '</span>'
                        + renderStatusBadge(m)
                        + '</span>';
                }).join('');
                row += '<tr class="rq-expand-row"><td colspan="8"><div class="rq-member-mini-list">' + (cards || '<span class="text-muted">暂无成员信息</span>') + '</div></td></tr>';
            }
            return row;
        }).join('');
        $('#residentTbody').html(html);
    }

    function renderPagination() {
        var $ul = $('#pagination').empty();
        if (totalPages <= 1) return;
        function addBtn(label, page, disabled, active) {
            var cls = 'sc-pagination__item' + (active ? ' is-active' : '') + (disabled ? ' is-disabled' : '');
            $ul.append('<li class="' + cls + '"><button type="button" class="sc-pagination__btn" data-page="' + page + '"' + (disabled ? ' disabled' : '') + '>' + label + '</button></li>');
        }
        addBtn('&laquo;', currentPage - 1, currentPage <= 1, false);
        var start = Math.max(1, currentPage - 2);
        var end = Math.min(totalPages, start + 4);
        start = Math.max(1, end - 4);
        for (var p = start; p <= end; p++) {
            addBtn(String(p), p, false, p === currentPage);
        }
        addBtn('&raquo;', currentPage + 1, currentPage >= totalPages, false);
    }

    function resetFilters() {
        $('#searchKeyword').val('');
        $('#searchStatus').val('');
        $('#searchFlowStatus').val('');
        $('#searchHouseholdProp').val('');
        $('#searchGender').val('');
        $('#searchAgeMin').val('');
        $('#searchAgeMax').val('');
        $('#searchPoliticsStatus').val('');
        $('#searchHouseholdType').val('');
        $('#searchVillageGroup').val('');
        $('#searchAddress').val('');
        $('#searchHouseholdCode').val('');
        $('#searchPhone').val('');
        selectedGroup = '';
        inactiveOnly = false;
        currentPage = 1;
        loadStats();
        loadData();
    }

    // ─── 详情弹窗入口（复用 resident_detail_modal.js） ────────────────

    function openDetailModal(residentId) {
        if (!residentId) return;
        $('#detailModalBody').html('<div class="text-center py-4 text-muted">正在加载居民档案...</div>');
        var modalEl = document.getElementById('detailModal');
        if (modalEl && window.bootstrap && bootstrap.Modal) {
            bootstrap.Modal.getOrCreateInstance(modalEl).show();
        }
        $.get('/resident/api/detail/' + residentId, function (res) {
            if (res && res.success && typeof window.renderDetailModal === 'function') {
                var payload = res.data || {};
                if (payload.detail) {
                    window.renderDetailModal(payload.detail, payload.members || []);
                } else {
                    window.renderDetailModal(payload, []);
                }
            } else {
                $('#detailModalBody').html('<div class="text-center py-4 text-muted">' + esc((res && res.msg) || '加载失败') + '</div>');
            }
        });
    }

    // ─── 页内批量导入（File Drop Zone -> /resident/api/import） ───────

    function setImportFile(file) {
        selectedImportFile = file || null;
        if (selectedImportFile) {
            $('#importDropTitle').text('已选择：' + selectedImportFile.name + ' (' + Math.max(1, Math.round(selectedImportFile.size / 1024)) + ' KB)');
        } else {
            $('#importDropTitle').text('点击选择或拖拽居民台账 Excel 文件到此处');
        }
        $('#importResultBox').removeClass('is-show rq-import-res--ok rq-import-res--err').empty();
    }

    function submitInPageImport() {
        if (!selectedImportFile) {
            $('#importResultBox')
                .removeClass('rq-import-res--ok')
                .addClass('is-show rq-import-res--err')
                .text('请先选择或拖拽一个 .xlsx 居民台账文件');
            return;
        }
        var fd = new FormData();
        fd.append('file', selectedImportFile);
        fd.append('mode', $('input[name="importMode"]:checked').val() || 'append');
        var $btn = $('#btnImportSubmit').prop('disabled', true).text('导入中...');
        $.ajax({
            url: '/resident/api/import',
            type: 'POST',
            data: fd,
            processData: false,
            contentType: false,
            success: function (res) {
                $btn.prop('disabled', false).text('开始导入');
                if (res && res.success) {
                    $('#importResultBox')
                        .removeClass('rq-import-res--err')
                        .addClass('is-show rq-import-res--ok')
                        .text(res.msg || '导入完成');
                    loadStats();
                    loadData();
                } else {
                    $('#importResultBox')
                        .removeClass('rq-import-res--ok')
                        .addClass('is-show rq-import-res--err')
                        .text((res && res.msg) || '导入失败，请检查表头或改用高级自定义映射');
                }
            },
            error: function () {
                $btn.prop('disabled', false).text('开始导入');
                $('#importResultBox')
                    .removeClass('rq-import-res--ok')
                    .addClass('is-show rq-import-res--err')
                    .text('网络请求失败，请稍后重试');
            }
        });
    }

    // ─── 事件绑定 ──────────────────────────────────────────────────────

    function bindEvents() {
        // 表单提交（回车 / 点查询）触发检索，杜绝键入实时检索风暴
        $('#searchForm').on('submit', function (e) {
            e.preventDefault();
            currentPage = 1;
            loadData();
        });

        $('#btnReset').on('click', resetFilters);

        $('#btnToggleAdv').on('click', function () {
            $('#advancedSearch').slideToggle(150);
        });

        // 高级筛选内下拉变更不打断输入，点击查询或切换快捷下拉立即生效
        $('#searchStatus, #searchFlowStatus, #searchHouseholdProp').on('change', function () {
            if ($(this).attr('id') === 'searchFlowStatus' && $(this).val() === '流入') {
                selectedGroup = '';
                $('#searchVillageGroup').val('');
            }
            inactiveOnly = false;
            currentPage = 1;
            loadData();
        });

        $('#searchVillageGroup').on('change', function () {
            selectedGroup = $(this).val() || '';
            currentPage = 1;
            loadData();
        });

        // 5 卡 KPI 联动
        $('.rq-kpi-card').on('click', function () {
            var kind = $(this).data('kpi');
            if (kind === 'all') {
                queryMode = 'detail';
                inactiveOnly = false;
                idCardInvalidOnly = false;
                $('#searchStatus').val('');
                $('#searchFlowStatus').val('');
                selectedGroup = '';
                $('#searchVillageGroup').val('');
            } else if (kind === 'household') {
                queryMode = 'household';
                idCardInvalidOnly = false;
            } else if (kind === 'inflow') {
                queryMode = 'detail';
                inactiveOnly = false;
                idCardInvalidOnly = false;
                $('#searchStatus').val('');
                $('#searchFlowStatus').val('流入');
                selectedGroup = '';
                $('#searchVillageGroup').val('');
            } else if (kind === 'inactive') {
                queryMode = 'detail';
                inactiveOnly = true;
                idCardInvalidOnly = false;
                $('#searchStatus').val('');
                $('#searchFlowStatus').val('');
            } else if (kind === 'id_card_error') {
                queryMode = 'detail';
                inactiveOnly = false;
                idCardInvalidOnly = true;
                $('#searchStatus').val('');
                $('#searchFlowStatus').val('');
                selectedGroup = '';
                $('#searchVillageGroup').val('');
            }
            $('#modeToggle .mode-btn').removeClass('is-active')
                .filter('[data-mode="' + queryMode + '"]').addClass('is-active');
            currentPage = 1;
            loadData();
        });

        // 所在组快筛药丸
        $('#groupRail').on('click', '.rq-seg-btn', function () {
            var $b = $(this);
            $('#groupRail .rq-seg-btn').removeClass('is-active');
            $b.addClass('is-active');
            if ($b.data('inflow')) {
                selectedGroup = '';
                $('#searchVillageGroup').val('');
                $('#searchFlowStatus').val('流入');
                inactiveOnly = false;
            } else {
                selectedGroup = $b.attr('data-group') || '';
                $('#searchVillageGroup').val(selectedGroup);
                if ($('#searchFlowStatus').val() === '流入') {
                    $('#searchFlowStatus').val('');
                }
            }
            currentPage = 1;
            loadData();
        });

        // 居民明细 / 按户汇总 模式切换
        $('#modeToggle').on('click', '.mode-btn', function () {
            var m = $(this).data('mode');
            if (m === queryMode) return;
            queryMode = m;
            $('#modeToggle .mode-btn').removeClass('is-active');
            $(this).addClass('is-active');
            currentPage = 1;
            loadData();
        });

        // 表格行与按钮交互
        $('#residentTbody').on('click', 'tr.rq-table-row', function () {
            openDetailModal($(this).data('id'));
        });
        $('#residentTbody').on('click', '.btn-view, .btn-family, .btn-edit', function (e) {
            e.stopPropagation();
            openDetailModal($(this).data('id'));
        });
        $('#residentTbody').on('click', '.btn-expand-hh', function (e) {
            e.stopPropagation();
            var key = $(this).attr('data-hh-key');
            if (expandedHouseholds[key]) {
                delete expandedHouseholds[key];
            } else {
                expandedHouseholds[key] = true;
            }
            loadHouseholdSummary();
        });
        $('#residentTbody').on('click', '.rq-member-mini-card', function (e) {
            e.stopPropagation();
            openDetailModal($(this).data('member-id'));
        });

        // 分页与每页条数
        $('#pagination').on('click', 'button[data-page]', function () {
            var p = parseInt($(this).attr('data-page'), 10);
            if (p >= 1 && p <= totalPages && p !== currentPage) {
                currentPage = p;
                loadData();
            }
        });
        $('#btnJumpPage').on('click', function () {
            var p = parseInt($('#jumpPage').val(), 10);
            if (p >= 1 && p <= totalPages) {
                currentPage = p;
                loadData();
            }
        });
        $('#pageSizeSelect').on('change', function () {
            pageSize = parseInt($(this).val(), 10) || 15;
            currentPage = 1;
            loadData();
        });

        // 导出
        $('#btnExport').on('click', function () {
            var qs = $.param(getSearchParams());
            var url = queryMode === 'household'
                ? '/resident/api/export?mode=household&' + qs
                : '/resident/api/export?' + qs;
            window.location.href = url;
        });

        // 页内批量导入弹窗
        $('#btnImportOpen').on('click', function () {
            setImportFile(null);
            $('#importFileInput').val('');
            var modalEl = document.getElementById('importModal');
            if (modalEl && window.bootstrap && bootstrap.Modal) {
                bootstrap.Modal.getOrCreateInstance(modalEl).show();
            }
        });
        $('#importDropZone').on('click', function (e) {
            if (e.target && e.target.id === 'importFileInput') return;
            $('#importFileInput').trigger('click');
        }).on('keydown', function (e) {
            if (e.target !== this) return;
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                $('#importFileInput').trigger('click');
            }
        }).on('dragover', function (e) {
            e.preventDefault();
            $(this).addClass('is-dragover');
        }).on('dragleave drop', function (e) {
            e.preventDefault();
            $(this).removeClass('is-dragover');
            if (e.type === 'drop' && e.originalEvent.dataTransfer && e.originalEvent.dataTransfer.files.length) {
                setImportFile(e.originalEvent.dataTransfer.files[0]);
            }
        });
        $('#importFileInput').on('change', function () {
            if (this.files && this.files[0]) {
                setImportFile(this.files[0]);
            }
        });
        $('#btnImportSubmit').on('click', submitInPageImport);
    }

    // ─── 全局契约导出（修复旧版详情弹窗保存后强刷明细破坏按户视图的 Bug） ─

    window.openDetailModal = openDetailModal;
    window.loadResidentList = function () {
        loadStats();
        loadData();
    };

    $(function () {
        initSelects();
        bindEvents();
        loadStats();
        var init = window.__RESIDENT_INIT__ || {};
        if (init.name) {
            $('#searchKeyword').val(init.name);
        }
        initTableColToggle(queryMode);
        loadData();
    });
})();
