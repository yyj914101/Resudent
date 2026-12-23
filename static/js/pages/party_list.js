/**
 * 党员管理页逻辑（176 ADR-022 交互重构 + 6 列扩展字段闭环）
 * 依赖：jQuery、Bootstrap、utils.js
 */
(function () {
    'use strict';

    var cp = 1;
    var ps = 15;
    var tp = 1;
    var state = {
        keyword: '',
        branch: '',
        mobility: '',
        employment: '',
        identity: '',
        partyStatus: '',
        managed: '',
        activeKpi: 'all',
        masked: true,
        detailData: null,
        detailTab: 'base',
        importFile: null
    };

    function esc(v) {
        if (v === null || v === undefined) return '';
        return String(v)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function maskId(v) {
        var s = String(v || '');
        if (!s) return '-';
        return (state.masked && s.length >= 14) ? (s.slice(0, 6) + '********' + s.slice(-4)) : s;
    }

    function maskPhone(v) {
        var s = String(v || '').trim();
        if (!s) return '-';
        return state.masked ? (window.scPhone ? window.scPhone.mask(s) : s) : s;
    }

    function notify(msg, level) {
        if (typeof window.showToast === 'function') {
            window.showToast(msg, level || 'success');
        }
    }

    // ─── KPI 与支部分段轨道 ────────────────────────────────────────────

    function loadSummary() {
        $.get('/party/api/summary', function (res) {
            if (!res || !res.success || !res.data) return;
            var d = res.data;
            $('#summaryTotal').text((d.on_roll || 0) + ' 人');
            $('#summaryFormalSub').text('正式 ' + (d.formal || 0) + ' · 预备 ' + (d.probation || 0));
            $('#summaryHome').text((d.home || 0) + ' 人');
            $('#summaryFloating').text((d.floating || 0) + ' 人');
            $('#summaryUnmanaged').text((d.unmanaged_floating || 0) + ' 人');
            $('#summaryRetired').text((d.retired || 0) + ' 人');
            $('#summaryEmployedSub').text('在职 ' + (d.employed || 0) + ' 人');
            $('#summaryTransferred').text((d.transferred || 0) + ' 人');
            $('#summaryAutoSub').text('自动关联 ' + (d.auto || 0) + ' 人');
            renderBranchRail(d.branch_stats || [], (d.on_roll || 0) + (d.transferred || 0));
        });
    }

    function renderBranchRail(branchStats, totalCount) {
        var html = '<button type="button" class="pm-seg-btn' + (!state.branch ? ' is-active' : '') + '" data-branch="">全部支部 (' + totalCount + ')</button>';
        branchStats.forEach(function (item) {
            if (!item.branch || item.branch === '未分配党支部') return;
            var active = state.branch === item.branch ? ' is-active' : '';
            html += '<button type="button" class="pm-seg-btn' + active + '" data-branch="' + esc(item.branch) + '">' + esc(item.branch) + ' (' + (item.count || 0) + ')</button>';
        });
        $('#branchRail').html(html);
    }

    function syncKpiSelection() {
        $('.pm-kpi-card').removeClass('is-selected');
        $('.pm-kpi-card[data-kpi="' + state.activeKpi + '"]').addClass('is-selected');
    }

    // ─── 筛选芯片条 ────────────────────────────────────────────────────

    function renderActiveChips() {
        var chips = [];
        if (state.keyword) chips.push({ label: '关键词: ' + state.keyword, clear: function () { state.keyword = ''; $('#searchKeyword').val(''); } });
        if (state.branch) chips.push({ label: '支部: ' + state.branch, clear: function () { state.branch = ''; } });
        if (state.mobility) chips.push({ label: '流动状态: ' + state.mobility, clear: function () { state.mobility = ''; } });
        if (state.employment) chips.push({ label: '在职状态: ' + state.employment, clear: function () { state.employment = ''; } });
        if (state.identity) chips.push({ label: '身份: ' + state.identity, clear: function () { state.identity = ''; $('#sType').val(''); } });
        if (state.partyStatus) chips.push({ label: '在册状态: ' + state.partyStatus, clear: function () { state.partyStatus = ''; $('#sPartyStatus').val(''); } });
        if (state.managed) chips.push({ label: '流入地纳管: ' + state.managed, clear: function () { state.managed = ''; $('#sInflowMgmt').val(''); } });

        var $bar = $('#activeChips');
        if (!chips.length) {
            $bar.removeClass('is-show').empty();
            return;
        }
        var html = '<span style="color:var(--pm-muted)">已选筛选：</span>';
        chips.forEach(function (c, i) {
            html += '<span class="pm-filter-chip">' + esc(c.label) + '<button type="button" data-ci="' + i + '" aria-label="移除筛选">&times;</button></span>';
        });
        html += '<button type="button" class="pm-action-btn" id="btnClearChips">清空全部</button>';
        $bar.html(html).addClass('is-show');
        $bar.find('button[data-ci]').on('click', function () {
            var idx = parseInt($(this).attr('data-ci'), 10);
            if (chips[idx]) chips[idx].clear();
            state.activeKpi = 'all';
            load(1);
        });
        $('#btnClearChips').on('click', resetFilters);
    }

    // ─── 列表加载与 9 列渲染 ───────────────────────────────────────────

    function buildQueryParams(page) {
        var params = { page: page, limit: ps };
        if (state.keyword) params.keyword = state.keyword;
        if (state.branch) params.branch = state.branch;
        if (state.mobility) params.member_mobility = state.mobility;
        if (state.employment) params.employment_status = state.employment;
        if (state.identity) params.member_identity = state.identity;
        if (state.partyStatus) params.party_status = state.partyStatus;
        if (state.managed) params.managed_by_inflow_org = state.managed;
        return params;
    }

    function load(page) {
        cp = page || 1;
        syncKpiSelection();
        renderActiveChips();
        $('#tb').html('<tr><td colspan="9" class="text-center py-4 text-muted">加载中...</td></tr>');

        $.get('/party/api/list', buildQueryParams(cp), function (res) {
            if (!res || !res.success || !res.data) return;
            var d = res.data;
            var items = d.data || [];
            tp = d.pages || 1;
            var total = d.total || 0;
            $('#fi').text('共 ' + total + ' 条');
            $('#pageStat').text('共 ' + total + ' 条 · 第 ' + cp + ' / ' + tp + ' 页');
            renderRows(items);
            renderPager();
        });
    }

    function renderRows(items) {
        if (!items.length) {
            $('#tb').html('<tr><td colspan="16" class="text-center py-4 text-muted">当前筛选条件下暂无党员档案</td></tr>');
            return;
        }
        var html = items.map(function (x, i) {
            var isAuto = x.source === 'auto';
            var isFloat = x.member_mobility === '流动';

            var badges = '';
            if (isAuto) {
                badges = '<span class="adr-badge adr-badge--info">居民自动识别</span>';
            } else {
                if (x.member_identity === '正式党员') badges += '<span class="adr-badge adr-badge--dark">正式</span>';
                else if (x.member_identity === '预备党员') badges += '<span class="adr-badge adr-badge--info">预备</span>';
                if (isFloat) badges += '<span class="adr-badge adr-badge--warn">流动</span>';
                else if (x.member_mobility) badges += '<span class="adr-badge adr-badge--ok">' + esc(x.member_mobility) + '</span>';
                if (x.employment_status) badges += '<span class="adr-badge">' + esc(x.employment_status) + '</span>';
                if (x.party_status === '已转出') badges += '<span class="adr-badge adr-badge--danger">已转出</span>';
            }

            var flowHtml = '-';
            if (isFloat) {
                var mgmtBadge = x.managed_by_inflow_org === '否'
                    ? ' <span class="adr-badge adr-badge--danger">未纳管</span>'
                    : (x.managed_by_inflow_org === '是' ? ' <span class="adr-badge adr-badge--ok">已纳管</span>' : '');
                flowHtml = esc(x.outflow_destination || '-') + mgmtBadge;
            }

            var actionHtml = isAuto
                ? '<button type="button" class="pm-action-btn btn-auto" data-resid="' + x.resident_id + '">一键建档</button>'
                : '<button type="button" class="pm-action-btn btn-view" data-id="' + x.id + '">详情</button>'
                  + '<button type="button" class="pm-action-btn btn-edit" data-id="' + x.id + '">编辑</button>'
                  + '<button type="button" class="pm-action-btn pm-action-btn--danger btn-del" data-id="' + x.id + '">删除</button>';

            return '<tr class="pm-row' + (isFloat ? ' is-floating' : '') + '" data-id="' + x.id + '" data-resid="' + (x.resident_id || 0) + '">'
                + '<td class="col-index pm-mono">' + ((cp - 1) * ps + i + 1) + '</td>'
                + '<td class="col-name"><span class="pm-cell-name">' + esc(x.name) + '</span></td>'
                + '<td class="col-gender">' + esc(x.gender || '-') + '</td>'
                + '<td class="col-age pm-mono">' + (x.age ? (x.age + '岁') : '-') + '</td>'
                + '<td class="col-id-card pm-mono">' + esc(maskId(x.id_card)) + '</td>'
                + '<td class="col-phone pm-mono">' + scPhone.cell(x.phone, { mask: state.masked, empty: '-' }) + '</td>'
                + '<td class="col-date pm-mono">' + esc(x.join_date || '-') + '</td>'
                + '<td class="col-confirm pm-mono">' + esc(x.confirm_date || '-') + '</td>'
                + '<td class="col-party-age pm-mono">' + (x.party_age ? (x.party_age + '年') : '-') + '</td>'
                + '<td class="col-branch">' + (x.branch ? '<span class="adr-badge">' + esc(x.branch) + '</span>' : '-') + '</td>'
                + '<td class="col-type"><div class="pm-badge-row">' + badges + '</div></td>'
                + '<td class="col-flow">' + flowHtml + '</td>'
                + '<td class="col-address">' + esc(x.current_address || '-') + '</td>'
                + '<td class="col-fee">' + esc(x.fee_note || '-') + '</td>'
                + '<td class="col-remark">' + esc(x.remark || '-') + '</td>'
                + '<td class="col-action pm-actions-cell">' + actionHtml + '</td>'
                + '</tr>';
        }).join('');
        $('#tb').html(html);
    }

    function renderPager() {
        var $pg = $('#pg').empty();
        if (tp <= 1) return;
        function addBtn(label, page, disabled, active) {
            var cls = 'sc-pagination__item' + (active ? ' is-active' : '') + (disabled ? ' is-disabled' : '');
            $pg.append('<li class="' + cls + '"><button type="button" class="sc-pagination__btn" data-page="' + page + '"' + (disabled ? ' disabled' : '') + '>' + label + '</button></li>');
        }
        addBtn('&laquo;', cp - 1, cp <= 1, false);
        var start = Math.max(1, cp - 2);
        var end = Math.min(tp, start + 4);
        start = Math.max(1, end - 4);
        for (var p = start; p <= end; p++) {
            addBtn(String(p), p, false, p === cp);
        }
        addBtn('&raquo;', cp + 1, cp >= tp, false);
    }

    function resetFilters() {
        state.keyword = '';
        state.branch = '';
        state.mobility = '';
        state.employment = '';
        state.identity = '';
        state.partyStatus = '';
        state.managed = '';
        state.activeKpi = 'all';
        $('#searchKeyword').val('');
        $('#sType').val('');
        $('#sPartyStatus').val('');
        $('#sInflowMgmt').val('');
        $('#quickRail .pm-seg-btn').removeClass('is-active').first().addClass('is-active');
        loadSummary();
        load(1);
    }

    // ─── 详情弹窗（3 页签） ────────────────────────────────────────────

    function openDetail(pid) {
        if (!pid) return;
        $('#dtContent').html('<div class="text-center py-4 text-muted">加载中...</div>');
        var el = document.getElementById('dtModal');
        if (el && window.bootstrap && bootstrap.Modal) {
            bootstrap.Modal.getOrCreateInstance(el).show();
        }
        $.get('/party/api/detail/' + pid, function (res) {
            if (!res || !res.success || !res.data) {
                $('#dtContent').html('<div class="text-center py-4 text-muted">加载失败</div>');
                return;
            }
            state.detailData = res.data;
            state.detailTab = res.data.member_mobility === '流动' ? 'mobility' : 'base';
            $('#dtTitle').text((res.data.name || '') + (res.data.branch ? (' · ' + res.data.branch) : ''));
            $('#dtSub').text([res.data.member_identity, res.data.member_mobility, res.data.employment_status, res.data.party_status].filter(Boolean).join(' · '));
            renderDetailBadges(res.data);
            renderDetailTab();
        });
    }

    function renderDetailBadges(d) {
        var $strip = $('#dtBadgeStrip');
        if (!$strip.length || !d) return;
        var chips = [];
        if (d.member_identity === '正式党员') chips.push('<span class="adr-badge adr-badge--dark">正式党员</span>');
        else if (d.member_identity) chips.push('<span class="adr-badge adr-badge--info">' + esc(d.member_identity) + '</span>');
        if (d.member_mobility === '流动') chips.push('<span class="adr-badge adr-badge--warn">流动党员</span>');
        else if (d.member_mobility) chips.push('<span class="adr-badge adr-badge--ok">' + esc(d.member_mobility) + '</span>');
        if (d.employment_status) chips.push('<span class="adr-badge">' + esc(d.employment_status) + '</span>');
        if (d.party_status === '已转出') chips.push('<span class="adr-badge adr-badge--danger">已转出</span>');
        else if (d.party_status) chips.push('<span class="adr-badge adr-badge--ok">' + esc(d.party_status) + '</span>');
        if (d.member_mobility === '流动') {
            if (d.managed_by_inflow_org === '是') chips.push('<span class="adr-badge adr-badge--ok">流入地已纳管</span>');
            else if (d.managed_by_inflow_org === '否') chips.push('<span class="adr-badge adr-badge--danger">流入地未纳管</span>');
        }
        var linkHtml = d.resident_id
            ? '<a class="sc-btn sc-btn--secondary pm-detail-resident-link" href="/resident/?keyword=' + encodeURIComponent(d.name || '') + '"><i class="bi bi-person-vcard"></i> 查看关联居民主档</a>'
            : '<span class="adr-badge">未关联居民主档</span>';
        $strip.html('<div class="pm-detail-badges__list">' + chips.join('') + '</div><div class="pm-detail-badges__act">' + linkHtml + '</div>');
    }

    function renderDetailTab() {
        var d = state.detailData;
        if (!d) return;
        $('#dtTabs .pm-modal-tab').removeClass('is-active')
            .filter('[data-dtab="' + state.detailTab + '"]').addClass('is-active');
        var html = '';
        if (state.detailTab === 'base') {
            html = '<div class="pm-detail-grid">'
                + '<div><div class="pm-detail-k">姓名 / 性别 / 民族</div><div class="pm-detail-v">' + esc([d.name, d.gender, d.nation].filter(Boolean).join(' · ')) + '</div></div>'
                + '<div><div class="pm-detail-k">出生日期 / 年龄</div><div class="pm-detail-v">' + esc(d.birth_date || '-') + (d.age ? ('（' + d.age + '岁）') : '') + '</div></div>'
                + '<div><div class="pm-detail-k">学历</div><div class="pm-detail-v">' + esc(d.education || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">身份证号</div><div class="pm-detail-v pm-mono">' + esc(maskId(d.id_card)) + '</div></div>'
                + '<div><div class="pm-detail-k">联系电话</div><div class="pm-detail-v pm-mono">' + scPhone.pills(d.phone, { mask: state.masked, empty: '-' }) + '</div></div>'
                + '<div><div class="pm-detail-k">所在支部</div><div class="pm-detail-v">' + esc(d.branch || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">入党时间</div><div class="pm-detail-v pm-mono">' + esc(d.join_date || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">转正时间 / 党龄</div><div class="pm-detail-v">' + esc(d.confirm_date || '-') + '（党龄 ' + (d.party_age || 0) + ' 年）</div></div>'
                + '<div><div class="pm-detail-k">家庭地址</div><div class="pm-detail-v">' + esc(d.current_address || '-') + '</div></div>'
                + '</div>';
        } else if (state.detailTab === 'mobility') {
            html = '<div class="pm-detail-grid">'
                + '<div><div class="pm-detail-k">党员流动状态</div><div class="pm-detail-v">' + esc(d.member_mobility || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">流出时间</div><div class="pm-detail-v">' + esc(d.outflow_date || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">流动原因</div><div class="pm-detail-v">' + esc(d.mobility_reason || '-') + '</div></div>'
                + '<div style="grid-column:span 2"><div class="pm-detail-k">流入地</div><div class="pm-detail-v">' + esc(d.outflow_destination || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">是否纳入流入地党组织管理</div><div class="pm-detail-v">' + esc(d.managed_by_inflow_org || '-') + '</div></div>'
                + '</div>';
        } else {
            html = '<div class="pm-detail-grid">'
                + '<div><div class="pm-detail-k">党费缴纳情况</div><div class="pm-detail-v">' + esc(d.fee_note || '-') + '</div></div>'
                + '<div style="grid-column:span 2"><div class="pm-detail-k">备注</div><div class="pm-detail-v">' + esc(d.remark || '-') + '</div></div>'
                + '<div><div class="pm-detail-k">组织关系转接记录</div><div class="pm-detail-v">' + ((d.transfers && d.transfers.length) || 0) + ' 条</div></div>'
                + '<div><div class="pm-detail-k">党内任职记录</div><div class="pm-detail-v">' + ((d.positions && d.positions.length) || 0) + ' 条</div></div>'
                + '<div><div class="pm-detail-k">最近更新时间</div><div class="pm-detail-v pm-mono">' + esc(d.updated_at || '-') + '</div></div>'
                + '</div>';
        }
        $('#dtContent').html(html);
    }

    // ─── 新增 / 编辑弹窗 ───────────────────────────────────────────────

    function syncMobilityHighlight() {
        var isFloat = $('#fmMemberMobility').val() === '流动';
        $('#mobilityBox').toggleClass('is-highlight', isFloat);
    }

    function fillEditForm(d) {
        $('#fid').val(d ? d.id : '');
        $('#fmTitle').text(d ? ('编辑党员 · ' + (d.name || '')) : '新增党员');
        $('#fmName').val(d ? (d.name || '') : '');
        $('#fmIdCard').val(d ? (d.id_card || '') : '');
        $('#fmPhone').val(d ? (d.phone || '') : '');
        $('#fmGender').val(d ? (d.gender || '') : '');
        $('#fmBirth').val(d ? (d.birth_date || '') : '');
        $('#fmNation').val(d ? (d.nation || '汉族') : '汉族');
        $('#fmEducation').val(d ? (d.education || '') : '');
        $('#fmJoinDate').val(d ? (d.join_date || '') : '');
        $('#fmConfirmDate').val(d ? (d.confirm_date || '') : '');
        $('#fmBranch').val(d ? (d.branch || '') : '');
        $('#fmMemberIdentity').val(d ? (d.member_identity || '正式党员') : '正式党员');
        $('#fmMemberMobility').val(d ? (d.member_mobility || '在家') : '在家');
        $('#fmEmploymentStatus').val(d ? (d.employment_status || '') : '');
        $('#fmPartyStatus').val(d ? (d.party_status || '在册') : '在册');
        $('#fmAddress').val(d ? (d.current_address || '') : '');
        $('#fmOutflowDest').val(d ? (d.outflow_destination || '') : '');
        $('#fmMobilityReason').val(d ? (d.mobility_reason || '') : '');
        $('#fmOutflowDate').val(d ? (d.outflow_date || '') : '');
        $('#fmManagedInflow').val(d ? (d.managed_by_inflow_org || '') : '');
        $('#fmFeeNote').val(d ? (d.fee_note || '') : '');
        $('#fmRemark').val(d ? (d.remark || '') : '');
        syncMobilityHighlight();
        var el = document.getElementById('fmModal');
        if (el && window.bootstrap && bootstrap.Modal) {
            bootstrap.Modal.getOrCreateInstance(el).show();
        }
    }

    function openEditById(pid) {
        if (!pid) {
            fillEditForm(null);
            return;
        }
        $.get('/party/api/detail/' + pid, function (res) {
            if (res && res.success && res.data) {
                fillEditForm(res.data);
            }
        });
    }

    function saveForm() {
        var nm = $.trim($('#fmName').val());
        if (!nm) {
            notify('请填写姓名', 'danger');
            return;
        }
        $.post('/party/api/save', $('#fm').serialize(), function (res) {
            if (res && res.success) {
                notify(res.message || '保存成功');
                var el = document.getElementById('fmModal');
                if (el && window.bootstrap && bootstrap.Modal) {
                    bootstrap.Modal.getOrCreateInstance(el).hide();
                }
                loadSummary();
                load(cp);
            } else {
                notify((res && res.message) || '保存失败', 'danger');
            }
        });
    }

    // ─── 页内批量导入（File Drop Zone） ────────────────────────────────

    function setImportFile(file) {
        state.importFile = file || null;
        if (state.importFile) {
            $('#impDropTitle').text('已选择：' + state.importFile.name);
            $('#impStaged').removeClass('d-none').text('待导入文件：' + state.importFile.name);
            $('#impSubmit').prop('disabled', false);
        } else {
            $('#impDropTitle').text('点击选择或拖拽党员花名册 Excel 文件到此处');
            $('#impStaged').addClass('d-none').empty();
            $('#impSubmit').prop('disabled', true);
        }
        $('#impRes').empty();
    }

    function doImport() {
        if (!state.importFile) return;
        var fd = new FormData();
        fd.append('file', state.importFile);
        fd.append('mode', $('input[name="impMode"]:checked').val() || 'append');
        $('#impSubmit').prop('disabled', true).text('导入中...');
        $.ajax({
            url: '/party/api/import',
            type: 'POST',
            data: fd,
            processData: false,
            contentType: false,
            success: function (res) {
                $('#impSubmit').prop('disabled', false).text('开始导入');
                $('#impRes').html((res && (res.msg || res.message)) || '导入完成');
                if (res && res.success) {
                    loadSummary();
                    load(1);
                }
            },
            error: function () {
                $('#impSubmit').prop('disabled', false).text('开始导入');
                $('#impRes').text('导入请求失败，请重试');
            }
        });
    }

    // ─── 事件绑定 ──────────────────────────────────────────────────────

    function bindEvents() {
        $('#searchForm').on('submit', function (e) {
            e.preventDefault();
            state.keyword = $.trim($('#searchKeyword').val());
            load(1);
        });
        $('#sType').on('change', function () { state.identity = $(this).val(); load(1); });
        $('#sPartyStatus').on('change', function () { state.partyStatus = $(this).val(); load(1); });
        $('#sInflowMgmt').on('change', function () { state.managed = $(this).val(); load(1); });
        $('#btnReset').on('click', resetFilters);
        $('#pwPrivacySwitch').on('change', function () {
            state.masked = $(this).is(':checked');
            $(this).attr('aria-checked', state.masked ? 'true' : 'false');
            load(cp);
        });

        $('.pm-kpi-card').on('click', function () {
            var k = $(this).data('kpi');
            state.activeKpi = k;
            state.mobility = '';
            state.employment = '';
            state.partyStatus = '';
            state.managed = '';
            if (k === 'all') { state.partyStatus = '在册'; }
            else if (k === 'home') { state.partyStatus = '在册'; state.mobility = '在家'; }
            else if (k === 'floating') { state.partyStatus = '在册'; state.mobility = '流动'; }
            else if (k === 'unmanaged') { state.partyStatus = '在册'; state.mobility = '流动'; state.managed = '否'; }
            else if (k === 'retired') { state.partyStatus = '在册'; state.employment = '退休'; }
            else if (k === 'transferred') { state.partyStatus = '已转出'; }
            $('#sPartyStatus').val(state.partyStatus);
            $('#sInflowMgmt').val(state.managed);
            load(1);
        });

        $('#branchRail').on('click', '.pm-seg-btn', function () {
            state.branch = $(this).attr('data-branch') || '';
            $('#branchRail .pm-seg-btn').removeClass('is-active');
            $(this).addClass('is-active');
            load(1);
        });

        $('#quickRail').on('click', '.pm-seg-btn', function () {
            $('#quickRail .pm-seg-btn').removeClass('is-active');
            $(this).addClass('is-active');
            var q = $(this).attr('data-quick') || '';
            state.mobility = '';
            state.employment = '';
            if (q.indexOf('mob:') === 0) state.mobility = q.slice(4);
            if (q.indexOf('emp:') === 0) state.employment = q.slice(4);
            load(1);
        });

        $('#tb').on('click', 'tr.pm-row', function () {
            var pid = parseInt($(this).attr('data-id'), 10);
            if (pid > 0) openDetail(pid);
        });
        $('#tb').on('click', '.btn-view', function (e) {
            e.stopPropagation();
            openDetail(parseInt($(this).attr('data-id'), 10));
        });
        $('#tb').on('click', '.btn-edit', function (e) {
            e.stopPropagation();
            openEditById(parseInt($(this).attr('data-id'), 10));
        });
        $('#tb').on('click', '.btn-del', function (e) {
            e.stopPropagation();
            var pid = parseInt($(this).attr('data-id'), 10);
            if (!pid || !confirm('确定删除该党员档案？')) return;
            $.post('/party/api/delete/' + pid, function (res) {
                if (res && res.success) {
                    notify('删除成功');
                    loadSummary();
                    load(cp);
                } else {
                    notify((res && res.message) || '删除失败', 'danger');
                }
            });
        });
        $('#tb').on('click', '.btn-auto', function (e) {
            e.stopPropagation();
            var resid = parseInt($(this).attr('data-resid'), 10);
            if (!resid || !confirm('确认将该居民转为正式党员建档？')) return;
            $.post('/party/api/auto-create', { resident_id: resid }, function (res) {
                if (res && res.success) {
                    notify('已转为正式党员');
                    loadSummary();
                    load(cp);
                } else {
                    notify((res && res.message) || '操作失败', 'danger');
                }
            });
        });

        $('#pg').on('click', 'button[data-page]', function () {
            var p = parseInt($(this).attr('data-page'), 10);
            if (p >= 1 && p <= tp && p !== cp) load(p);
        });

        $('#dtTabs').on('click', '.pm-modal-tab', function () {
            state.detailTab = $(this).attr('data-dtab');
            renderDetailTab();
        });
        $('#btnSwitchEdit').on('click', function () {
            var el = document.getElementById('dtModal');
            if (el && window.bootstrap && bootstrap.Modal) {
                bootstrap.Modal.getOrCreateInstance(el).hide();
            }
            if (state.detailData) fillEditForm(state.detailData);
        });

        $('#btnAdd').on('click', function () { fillEditForm(null); });
        $('#fmMemberMobility').on('change', syncMobilityHighlight);
        $('#btnSaveParty').on('click', saveForm);

        $('#btnSyncResidents').on('click', function () {
            $.post('/party/api/sync-residents', function (res) {
                notify((res && res.message) || '同步完成', (res && res.success) ? 'success' : 'danger');
                loadSummary();
                load(cp);
            });
        });

        $('#btnImportOpen').on('click', function () {
            setImportFile(null);
            $('#impFile').val('');
            var el = document.getElementById('impModal');
            if (el && window.bootstrap && bootstrap.Modal) {
                bootstrap.Modal.getOrCreateInstance(el).show();
            }
        });
        $('#impDrop').on('click', function (e) {
            // 文件 input 嵌套在投放区内：忽略它自身冒泡上来的 click，避免触发循环递归
            if (e.target && e.target.id === 'impFile') return;
            $('#impFile').trigger('click');
        }).on('keydown', function (e) {
            if (e.target !== this) return;
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                $('#impFile').trigger('click');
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
        $('#impFile').on('change', function () {
            if (this.files && this.files[0]) setImportFile(this.files[0]);
        });
        $('#impSubmit').on('click', doImport);
    }

    window.load = load;
    window.doImport = doImport;

    $(function () {
        scColToggle.init('#partyTable', {
            menuHost: '#partyColHost',
            storageKey: 'party_col_v2',
            fixed: [0, 1, 15],
            toggleLabel: '列设置',
            countHost: '#partyColCount',
            countAllVisible: true
        });
        bindEvents();
        loadSummary();
        load(1);
    });
})();
