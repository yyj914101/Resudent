/* safety_emergency.js — 应急管理 4 卡 KPI + 5 页签（三物理表 + 页内检查闭环 + 应急 Word）交互逻辑（Patch 170 ADR-022 原型对齐） */
(function () {
    'use strict';

    var currentTab = 'teams';
    var currentImportTarget = 'teams';
    var expandedChecks = {};
    var EM_PAGE_SIZE = 15;
    var emListCache = { teams: [], supplies: [], duty: [] };
    var emCurrentPage = { teams: 1, supplies: 1, duty: 1 };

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
        var text = String(msg || '');
        var level = type || 'info';
        if (typeof window.showToast === 'function') {
            window.showToast(text, level);
            return;
        }
        var $bar = $('#emInlineToast');
        if (!$bar.length) {
            $bar = $('<div id="emInlineToast" class="alert py-2 px-3 small position-fixed top-0 end-0 m-3 shadow" style="z-index:1090;max-width:420px;"></div>').appendTo('body');
        }
        var cls = level === 'danger' ? 'alert-danger' : (level === 'warning' ? 'alert-warning' : 'alert-success');
        $bar.removeClass('alert-danger alert-warning alert-success alert-info').addClass(cls).text(text).stop(true, true).fadeIn(120);
        clearTimeout($bar.data('tid'));
        $bar.data('tid', setTimeout(function () { $bar.fadeOut(240); }, 4200));
    }

    function respMsg(resp, fallback) {
        if (!resp) return fallback;
        return resp.msg || resp.message || fallback;
    }

    function syncEmSelect(selector, placeholder, values, labelFn) {
        var $sel = $(selector);
        if (!$sel.length) return;
        var cur = $sel.val() || '';
        var html = '<option value="">' + esc(placeholder) + '</option>';
        var list = Array.isArray(values) ? values : [];
        list.forEach(function (v) {
            var lbl = labelFn ? labelFn(v) : v;
            html += '<option value="' + esc(v) + '">' + esc(lbl) + '</option>';
        });
        if (cur && list.indexOf(cur) === -1) {
            html += '<option value="' + esc(cur) + '">' + esc(labelFn ? labelFn(cur) : cur) + '</option>';
        }
        $sel.html(html).val(cur).trigger('refresh.cs');
    }

    function loadSummary() {
        $.getJSON('/safety/api/emergency/summary').done(function (resp) {
            if (!resp || !resp.success) return;
            var d = resp.data || {};
            $('#emCheckCount').text('检查 ' + (d.total_checks || 0) + ' 次');
            $('#cntEmChecks').text(d.total_checks || 0);
            $('#emOpenHazards').text(d.open_hazards || 0);
            $('#emClosedHazards').text(d.closed_hazards || 0);
            $('#kpiEmTeam').text((d.team_count || 0) + ' 人');
            $('#kpiEmSupply').text((d.supply_total_qty || 0) + ' 件');
            $('#kpiEmWarnBadge').text((d.supply_warn_count || 0) + ' 项需增补');
            $('#kpiEmHazard').text((d.open_hazards || 0) + ' 条');
            if (d.today_duty) {
                $('#kpiEmDuty').text(d.today_duty.staff_name + '（' + d.today_duty.duty_date + '）');
                $('#kpiEmDutyPhone').text('值班电话：' + (d.today_duty.phone || '—'));
            } else {
                $('#kpiEmDuty').text('暂未排班');
                $('#kpiEmDutyPhone').text('支持导入 2025/2026 双年值班表');
            }
        });
    }

    function emClampPage(key, total) {
        var pages = Math.max(1, Math.ceil(total / EM_PAGE_SIZE));
        if (emCurrentPage[key] > pages) emCurrentPage[key] = pages;
        if (emCurrentPage[key] < 1) emCurrentPage[key] = 1;
        return emCurrentPage[key];
    }

    function renderEmPager(key, pagerSel, total, rerender) {
        var pages = Math.max(1, Math.ceil(total / EM_PAGE_SIZE));
        if (typeof renderPagination === 'function') {
            renderPagination(pagerSel, pages, emCurrentPage[key], function (p) {
                emCurrentPage[key] = p;
                rerender();
            });
        }
    }

    function renderTeamsPage() {
        var items = emListCache.teams;
        var page = emClampPage('teams', items.length);
        var start = (page - 1) * EM_PAGE_SIZE;
        var rows = items.slice(start, start + EM_PAGE_SIZE);
        $('#emTeamsStat').text('共 ' + items.length + ' 条 · 每页 ' + EM_PAGE_SIZE + ' 条');
        var tb = $('#emTeamsBody');
        if (!items.length) {
            tb.html('<tr><td colspan="10" style="text-align:center;color:var(--c-muted);padding:20px">暂无应急分队队员，可点击新增或批量导入</td></tr>');
        } else {
            tb.html(rows.map(function (r, idx) {
                return '<tr>' +
                    '<td style="text-align:center">' + esc(r.seq_no || (start + idx + 1)) + '</td>' +
                    '<td><strong>' + esc(r.name) + '</strong></td>' +
                    '<td>' + esc(r.gender) + '</td>' +
                    '<td><span class="adr-badge">' + esc(r.team_role || '队员') + '</span></td>' +
                    '<td>' + esc((r.town || '') + (r.village ? ' / ' + r.village : '')) + '</td>' +
                    '<td><code>' + esc(r.phone || '—') + '</code></td>' +
                    '<td>' + esc(r.unit_role) + '</td>' +
                    '<td>' + esc(r.address) + '</td>' +
                    '<td><span class="adr-badge adr-badge--ok">' + esc(r.rescue_skill || '—') + '</span></td>' +
                    '<td><button type="button" class="sc-btn sc-btn--text" data-del-team="' + r.id + '">删除</button></td>' +
                    '</tr>';
            }).join(''));
        }
        renderEmPager('teams', '#emTeamsPager', items.length, renderTeamsPage);
    }

    function loadTeams() {
        var q = ($('#emTeamQ').val() || '').trim();
        var skill = $('#emTeamSkill').val() || '';
        $.getJSON('/safety/api/emergency/teams', { q: q, skill: skill }).done(function (resp) {
            if (!resp || !resp.success) return;
            var data = resp.data || {};
            var items = data.items || [];
            emListCache.teams = items;
            $('#cntEmTeams').text(data.total != null ? data.total : items.length);
            if (data.skills) syncEmSelect('#emTeamSkill', '全部救援特长', data.skills);
            renderTeamsPage();
        });
    }

    function renderSuppliesPage() {
        var items = emListCache.supplies;
        var page = emClampPage('supplies', items.length);
        var start = (page - 1) * EM_PAGE_SIZE;
        var rows = items.slice(start, start + EM_PAGE_SIZE);
        $('#emSuppliesStat').text('共 ' + items.length + ' 条 · 每页 ' + EM_PAGE_SIZE + ' 条');
        var tb = $('#emSuppliesBody');
        if (!items.length) {
            tb.html('<tr><td colspan="9" style="text-align:center;color:var(--c-muted);padding:20px">暂无应急/消防物资记录</td></tr>');
        } else {
            tb.html(rows.map(function (r, idx) {
                var bad = (r.is_normal !== '是' || r.need_refill === '是');
                return '<tr>' +
                    '<td style="text-align:center">' + esc(r.seq_no || (start + idx + 1)) + '</td>' +
                    '<td><span class="adr-badge">' + esc(r.category) + '</span></td>' +
                    '<td><strong>' + esc(r.name) + '</strong></td>' +
                    '<td>' + esc(r.quantity) + '</td>' +
                    '<td><span class="adr-badge ' + (r.is_normal === '是' ? 'adr-badge--ok' : 'adr-badge--danger') + '">' + esc(r.is_normal) + '</span></td>' +
                    '<td><span class="adr-badge ' + (r.need_refill === '是' ? 'adr-badge--warn' : '') + '">' + esc(r.need_refill) + '</span></td>' +
                    '<td>' + esc(r.storage_location) + '</td>' +
                    '<td>' + esc(r.remark) + '</td>' +
                    '<td>' +
                        '<button type="button" class="sc-btn sc-btn--text" data-toggle-sup="' + r.id + '">' + (bad ? '标为正常' : '标为需增补') + '</button> ' +
                        '<button type="button" class="sc-btn sc-btn--text" data-del-sup="' + r.id + '">删除</button>' +
                    '</td>' +
                    '</tr>';
            }).join(''));
        }
        renderEmPager('supplies', '#emSuppliesPager', items.length, renderSuppliesPage);
    }

    function loadSupplies() {
        var q = ($('#emSupQ').val() || '').trim();
        var cat = $('#emSupCat').val() || '';
        var st = $('#emSupStatus').val() || '';
        $.getJSON('/safety/api/emergency/supplies', { q: q, category: cat, status: st }).done(function (resp) {
            if (!resp || !resp.success) return;
            var data = resp.data || {};
            var items = data.items || [];
            emListCache.supplies = items;
            if (data.categories) syncEmSelect('#emSupCat', '全部物资类别', data.categories);
            $('#cntEmSupplies').text(items.length);
            renderSuppliesPage();
        });
    }

    function renderDutyPage() {
        var items = emListCache.duty;
        var page = emClampPage('duty', items.length);
        var start = (page - 1) * EM_PAGE_SIZE;
        var rows = items.slice(start, start + EM_PAGE_SIZE);
        $('#emDutyStat').text('共 ' + items.length + ' 条 · 每页 ' + EM_PAGE_SIZE + ' 条');
        var tb = $('#emDutyBody');
        if (!items.length) {
            tb.html('<tr><td colspan="6" style="text-align:center;color:var(--c-muted);padding:20px">暂无值班排班记录</td></tr>');
        } else {
            tb.html(rows.map(function (r) {
                return '<tr' + (r.is_today ? ' style="background:#FFFBEB"' : '') + '>' +
                    '<td><strong>' + esc(r.duty_date) + '</strong></td>' +
                    '<td>' + esc(r.week_label) + '</td>' +
                    '<td><span class="adr-badge">' + esc(r.duty_type) + '</span></td>' +
                    '<td>' + esc(r.staff_name) + (r.is_today ? ' <span class="adr-badge adr-badge--warn">今日当班</span>' : '') + '</td>' +
                    '<td><code>' + esc(r.phone || '—') + '</code></td>' +
                    '<td><button type="button" class="sc-btn sc-btn--text" data-del-duty="' + r.id + '">删除</button></td>' +
                    '</tr>';
            }).join(''));
        }
        renderEmPager('duty', '#emDutyPager', items.length, renderDutyPage);
    }

    function loadDuty() {
        var dtype = $('#emDutyType').val() || '';
        var dyear = $('#emDutyYear').val() || '';
        $.getJSON('/safety/api/emergency/duty', { duty_type: dtype, duty_year: dyear }).done(function (resp) {
            if (!resp || !resp.success) return;
            var data = resp.data || {};
            var items = data.items || [];
            emListCache.duty = items;
            if (data.duty_types) syncEmSelect('#emDutyType', '全部值班类型', data.duty_types);
            if (data.years) syncEmSelect('#emDutyYear', '全部年度', data.years, function (y) { return y + ' 年'; });
            $('#cntEmDuty').text(items.length);
            renderDutyPage();
        });
    }

    /* ── Tab 4：页内综合安全检查 + 隐患状态机 ── */
    function statusBadgeClass(st) {
        if (st === '已闭环' || st === '无隐患') return 'adr-badge--ok';
        if (st === '待复核') return 'adr-badge--dark';
        return 'adr-badge--warn';
    }

    function renderHazardsHtml(checkId, hazards) {
        if (!hazards || !hazards.length) {
            return '<div class="adr-hazard-box"><div style="font-size:12.5px;color:var(--c-muted)">本次检查未登记安全隐患。</div></div>';
        }
        return '<div class="adr-hazard-box">' + hazards.map(function (h) {
            var ops = '';
            if (h.status === '待整改') {
                ops = '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" data-hz-rectify="' + h.id + '" data-check-id="' + checkId + '">上报整改</button>';
            } else if (h.status === '待复核') {
                ops = '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" data-hz-review="' + h.id + '" data-decision="pass" data-check-id="' + checkId + '">复核通过</button>' +
                      '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-hz-review="' + h.id + '" data-decision="reject" data-check-id="' + checkId + '">驳回重改</button>';
            } else {
                ops = '<span class="adr-badge adr-badge--ok">已闭环</span>';
            }
            return '<div class="adr-hazard-row">' +
                '<div class="adr-hazard-main">' +
                    '<div class="adr-hazard-desc">' + esc(h.description || '未填描述') +
                        ' <span class="adr-badge ' + (h.level === '重大' ? 'adr-badge--danger' : '') + '">' + esc(h.level || '一般') + '</span>' +
                        ' <span class="adr-badge ' + statusBadgeClass(h.status) + '">' + esc(h.status) + '</span>' +
                    '</div>' +
                    '<div class="adr-hazard-meta">责任人：' + esc(h.owner || '—') +
                        ' · 限期：' + esc(h.deadline || '—') +
                        (h.rectify_note ? ' · 整改说明：' + esc(h.rectify_note) : '') +
                        (h.review_note ? ' · 复核意见：' + esc(h.review_note) : '') +
                    '</div>' +
                '</div>' +
                '<div class="adr-hazard-ops">' + ops + '</div>' +
            '</div>';
        }).join('') + '</div>';
    }

    function loadCheckDetail(checkId) {
        var host = $('#emCheckHazards-' + checkId);
        if (!host.length) return;
        host.html('<div class="adr-hazard-box" style="color:var(--c-muted);font-size:12.5px">加载隐患明细…</div>');
        $.getJSON('/safety/api/checks/' + checkId).done(function (resp) {
            if (!resp || !resp.success) return;
            var hazards = (resp.data && resp.data.hazards) || [];
            host.html(renderHazardsHtml(checkId, hazards));
        });
    }

    function loadChecksInline() {
        var listHost = $('#emChecksList');
        if (!listHost.length) return;
        $.getJSON('/safety/api/checks', { page: 1, page_size: 15 }).done(function (resp) {
            if (!resp || !resp.success) return;
            var rows = resp.data || [];
            $('#cntEmChecks').text(resp.total || rows.length || 0);
            if (!rows.length) {
                listHost.html('<div style="padding:26px;text-align:center;color:var(--c-muted);font-size:13px">暂无综合安全检查记录，可点击右上角「新增检查 / 完整台账」登记。</div>');
                return;
            }
            listHost.html(rows.map(function (c) {
                var stText = c.status_display || c.status || '无隐患';
                var isOpen = !!expandedChecks[c.id];
                return '<div class="adr-check-item">' +
                    '<div class="adr-check-head">' +
                        '<div>' +
                            '<div class="adr-check-title">' + esc(c.title) +
                                ' <span class="adr-badge">' + esc(c.category || '常规检查') + '</span>' +
                                ' <span class="adr-badge ' + statusBadgeClass(stText) + '">' + esc(stText) + '</span>' +
                            '</div>' +
                            '<div class="adr-check-sub">检查日期：' + esc(c.check_date || '—') +
                                ' · 地点：' + esc(c.location || '—') +
                                ' · 隐患总数：' + esc(c.hazard_total || 0) + '（未闭环 ' + esc(c.hazard_open || 0) + '）' +
                            '</div>' +
                        '</div>' +
                        '<div style="display:flex;gap:6px;align-items:center">' +
                            '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-toggle-check="' + c.id + '">' +
                                (isOpen ? '收起隐患' : '展开隐患 (' + (c.hazard_total || 0) + ')') +
                            '</button>' +
                        '</div>' +
                    '</div>' +
                    '<div id="emCheckHazards-' + c.id + '"' + (isOpen ? '' : ' style="display:none"') + '></div>' +
                '</div>';
            }).join(''));
            Object.keys(expandedChecks).forEach(function (cid) {
                if (expandedChecks[cid]) loadCheckDetail(cid);
            });
        });
    }

    function switchTab(tab) {
        currentTab = tab;
        $('.em-tab-btn').each(function () {
            var active = $(this).data('tab') === tab;
            $(this).toggleClass('is-active', active);
        });
        $('.em-pane').hide();
        $('#emPane-' + tab).show();
        if (tab === 'checks') loadChecksInline();
    }

    function mountTableHosts() {
        $('#emTeamsTableHost').html(
            '<div class="sc-table-wrap"><table class="sc-table"><thead class="sc-table__head"><tr>' +
            '<th class="sc-table__th sc-table__th--center" style="width:54px">序号</th>' +
            '<th class="sc-table__th">姓名</th><th class="sc-table__th">性别</th><th class="sc-table__th">队内职务</th>' +
            '<th class="sc-table__th">乡镇/社区</th><th class="sc-table__th">联系电话</th>' +
            '<th class="sc-table__th">单位职务</th><th class="sc-table__th">家庭住址</th>' +
            '<th class="sc-table__th">救援特长</th><th class="sc-table__th">操作</th>' +
            '</tr></thead><tbody id="emTeamsBody"></tbody></table></div>'
        );
        $('#emSuppliesTableHost').html(
            '<div class="sc-table-wrap"><table class="sc-table"><thead class="sc-table__head"><tr>' +
            '<th class="sc-table__th sc-table__th--center" style="width:54px">序号</th>' +
            '<th class="sc-table__th">物资类别</th><th class="sc-table__th">名称</th><th class="sc-table__th">数量</th>' +
            '<th class="sc-table__th">是否正常</th><th class="sc-table__th">是否增补</th>' +
            '<th class="sc-table__th">存放地点</th><th class="sc-table__th">备注</th><th class="sc-table__th">操作</th>' +
            '</tr></thead><tbody id="emSuppliesBody"></tbody></table></div>'
        );
        $('#emDutyTableHost').html(
            '<div class="sc-table-wrap"><table class="sc-table"><thead class="sc-table__head"><tr>' +
            '<th class="sc-table__th">日期</th><th class="sc-table__th">周数</th><th class="sc-table__th">值班类型</th>' +
            '<th class="sc-table__th">值班人员</th><th class="sc-table__th">值班电话</th><th class="sc-table__th">操作</th>' +
            '</tr></thead><tbody id="emDutyBody"></tbody></table></div>'
        );
    }

    $(function () {
        mountTableHosts();
        $('.em-tab-btn').on('click', function () {
            switchTab($(this).data('tab'));
        });

        $('#emTeamQ').on('input', function () { emCurrentPage.teams = 1; loadTeams(); });
        $('#emTeamSkill').on('change', function () { emCurrentPage.teams = 1; loadTeams(); });
        $('#emSupQ').on('input', function () { emCurrentPage.supplies = 1; loadSupplies(); });
        $('#emSupCat, #emSupStatus').on('change', function () { emCurrentPage.supplies = 1; loadSupplies(); });
        $('#emDutyType, #emDutyYear').on('change', function () { emCurrentPage.duty = 1; loadDuty(); });

        $('#emTeamForm').on('submit', function (e) {
            e.preventDefault();
            var payload = {};
            $(this).serializeArray().forEach(function (f) { payload[f.name] = f.value; });
            $.ajax({
                url: '/safety/api/emergency/teams',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(payload),
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    bootstrap.Modal.getInstance(document.getElementById('emTeamModal')).hide();
                    $('#emTeamForm')[0].reset();
                    loadTeams();
                    loadSummary();
                } else {
                    notify(respMsg(resp, '保存失败'), 'danger');
                }
            });
        });

        $('#emSupplyForm').on('submit', function (e) {
            e.preventDefault();
            var payload = {};
            $(this).serializeArray().forEach(function (f) { payload[f.name] = f.value; });
            $.ajax({
                url: '/safety/api/emergency/supplies',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(payload),
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    bootstrap.Modal.getInstance(document.getElementById('emSupplyModal')).hide();
                    $('#emSupplyForm')[0].reset();
                    loadSupplies();
                    loadSummary();
                } else {
                    notify(respMsg(resp, '保存失败'), 'danger');
                }
            });
        });

        $('#emDutyForm').on('submit', function (e) {
            e.preventDefault();
            var payload = {};
            $(this).serializeArray().forEach(function (f) { payload[f.name] = f.value; });
            $.ajax({
                url: '/safety/api/emergency/duty',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(payload),
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    bootstrap.Modal.getInstance(document.getElementById('emDutyModal')).hide();
                    $('#emDutyForm')[0].reset();
                    loadDuty();
                    loadSummary();
                } else {
                    notify(respMsg(resp, '保存失败'), 'danger');
                }
            });
        });

        $(document).on('click', '[data-del-team]', function () {
            var id = $(this).data('del-team');
            if (!window.confirm('确认删除该队员吗？')) return;
            $.ajax({
                url: '/safety/api/emergency/teams/' + id,
                method: 'DELETE',
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function () { loadTeams(); loadSummary(); });
        });

        $(document).on('click', '[data-toggle-sup]', function () {
            var id = $(this).data('toggle-sup');
            $.ajax({
                url: '/safety/api/emergency/supplies/' + id + '/toggle',
                method: 'POST',
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function () { loadSupplies(); loadSummary(); });
        });

        $(document).on('click', '[data-del-sup]', function () {
            var id = $(this).data('del-sup');
            if (!window.confirm('确认删除该物资记录吗？')) return;
            $.ajax({
                url: '/safety/api/emergency/supplies/' + id,
                method: 'DELETE',
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function () { loadSupplies(); loadSummary(); });
        });

        $(document).on('click', '[data-del-duty]', function () {
            var id = $(this).data('del-duty');
            if (!window.confirm('确认删除该条排班记录吗？')) return;
            $.ajax({
                url: '/safety/api/emergency/duty/' + id,
                method: 'DELETE',
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function () { loadDuty(); loadSummary(); });
        });

        $(document).on('click', '[data-toggle-check]', function () {
            var cid = $(this).data('toggle-check');
            var host = $('#emCheckHazards-' + cid);
            if (expandedChecks[cid]) {
                expandedChecks[cid] = false;
                host.hide();
                loadChecksInline();
            } else {
                expandedChecks[cid] = true;
                host.show();
                loadCheckDetail(cid);
                $(this).text('收起隐患');
            }
        });

        $(document).on('click', '[data-hz-rectify]', function () {
            var hid = $(this).data('hz-rectify');
            var cid = $(this).data('check-id');
            var note = window.prompt('请输入整改落实情况说明：', '已完成现场整改');
            if (note === null) return;
            $.ajax({
                url: '/safety/api/hazards/' + hid + '/rectify',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ rectify_note: note }),
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    expandedChecks[cid] = true;
                    loadChecksInline();
                    loadSummary();
                } else {
                    notify(respMsg(resp, '上报整改失败'), 'danger');
                }
            });
        });

        $(document).on('click', '[data-hz-review]', function () {
            var hid = $(this).data('hz-review');
            var cid = $(this).data('check-id');
            var decision = $(this).data('decision');
            var note = '';
            if (decision === 'reject') {
                note = window.prompt('请输入驳回原因：', '整改佐证不充分，请补充');
                if (note === null) return;
            }
            $.ajax({
                url: '/safety/api/hazards/' + hid + '/review',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ decision: decision, review_note: note }),
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    expandedChecks[cid] = true;
                    loadChecksInline();
                    loadSummary();
                } else {
                    notify(respMsg(resp, '复核操作失败'), 'danger');
                }
            });
        });

        var pendingEmImportFile = null;
        var emTitleMap = {
            teams: '批量导入应急队伍',
            supplies: '批量导入三类物资清单',
            duty: '导入应急值班表'
        };
        $(document).on('click', '[data-em-import]', function () {
            currentImportTarget = $(this).data('em-import');
            pendingEmImportFile = null;
            $('#emImportModalTitle').text(emTitleMap[currentImportTarget] || '批量导入应急台账');
            $('#emImportSupCatWrap').toggle(currentImportTarget === 'supplies');
            $('#emImportDutyTypeWrap').toggle(currentImportTarget === 'duty');
            $('#emImportSupCat').val('');
            $('#emImportDutyType').val('');
            $('#emImportMode').val('append');
            $('#emImportFileInput').val('');
            $('#emImportFileName').text('').prop('hidden', true);
            $('#btnEmImportSubmit').prop('disabled', true);
            $('#emImportModal').modal('show');
        });

        $('#emImportDropZone').on('click', function (e) {
            if (e.target && e.target.id === 'emImportFileInput') return;
            $('#emImportFileInput').trigger('click');
        }).on('dragover', function (e) {
            e.preventDefault(); $(this).addClass('is-dragover');
        }).on('dragleave', function () {
            $(this).removeClass('is-dragover');
        }).on('drop', function (e) {
            e.preventDefault(); $(this).removeClass('is-dragover');
            var dt = e.originalEvent && e.originalEvent.dataTransfer;
            if (dt && dt.files && dt.files[0]) {
                var inp = document.getElementById('emImportFileInput');
                if (inp) { inp.files = dt.files; $(inp).trigger('change'); }
            }
        });

        $('#emImportFileInput').on('change', function () {
            var file = this.files && this.files[0];
            if (!file) {
                pendingEmImportFile = null;
                $('#emImportFileName').text('').prop('hidden', true);
                $('#btnEmImportSubmit').prop('disabled', true);
                return;
            }
            if (/\.et$/i.test(file.name)) {
                notify('暂不支持旧版 .et 格式，请先在 WPS 中另存为 .xlsx 后再导入。', 'warning');
                this.value = '';
                pendingEmImportFile = null;
                $('#btnEmImportSubmit').prop('disabled', true);
                return;
            }
            pendingEmImportFile = file;
            $('#emImportFileName').text('已选择：' + file.name).prop('hidden', false);
            $('#btnEmImportSubmit').prop('disabled', false);
        });

        $('#btnEmImportSubmit').on('click', function () {
            var file = pendingEmImportFile;
            if (!file) return;
            var $btn = $(this).prop('disabled', true).text('导入中...');
            var fd = new FormData();
            fd.append('file', file);
            fd.append('mode', $('#emImportMode').val() || 'append');
            if (currentImportTarget === 'supplies') {
                var cat = $('#emImportSupCat').val() || '';
                if (cat) fd.append('category', cat);
            } else if (currentImportTarget === 'duty') {
                var dt = $('#emImportDutyType').val() || '';
                if (dt) fd.append('duty_type', dt);
            }
            var urlMap = {
                teams: '/safety/api/emergency/teams/import',
                supplies: '/safety/api/emergency/supplies/import',
                duty: '/safety/api/emergency/duty/import'
            };
            $.ajax({
                url: urlMap[currentImportTarget],
                method: 'POST',
                data: fd,
                processData: false,
                contentType: false,
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    $('#emImportModal').modal('hide');
                    notify(respMsg(resp, '导入成功'), 'success');
                    // 213：导入成功后复位类别/年度筛选，确保刚导入的新类别立即全部可见
                    if (currentImportTarget === 'supplies') {
                        $('#emSupCat').val('');
                        $('#emSupStatus').val('');
                    } else if (currentImportTarget === 'duty') {
                        $('#emDutyType').val('');
                        $('#emDutyYear').val('');
                    }
                    emCurrentPage[currentImportTarget] = 1;
                    loadTeams();
                    loadSupplies();
                    loadDuty();
                    loadSummary();
                } else {
                    notify(respMsg(resp, '导入失败'), 'danger');
                }
            }).fail(function (xhr) {
                var body = xhr && xhr.responseJSON;
                notify(respMsg(body, '导入失败'), 'danger');
                xhr.__handled = true;   // 185b：已就地提示（含 423 密钥未解锁指引），跳过全局 ajaxError 兜底防重复弹两条
            }).always(function () {
                $btn.prop('disabled', false).text('开始导入');
            });
        });

        if (window.initModuleWordDocs) {
            window.initModuleWordDocs({
                containerId: 'emWordDocsMount',
                moduleKey: 'emergency',
                moduleLabel: '应急',
                categories: ['应急方案', '排查统计', '应急演练'],
                onCount: function (n) { $('#cntEmWord').text(n); }
            });
        }

        loadSummary();
        loadTeams();
        loadSupplies();
        loadDuty();
    });
})();
