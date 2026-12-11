/* elder_subsidy_list.js — 高龄补贴物理表（167：按月联合唯一 + 默认最新月份 + 历月流水详情 + 按月清空重导）。 */
(function () {
var cp = 1, ps = 15;
var currentMonth = '';
var rowMap = {};
var listReqId = 0;

function ensureOption($sel, val) {
    var v = (val == null ? '' : String(val)).trim();
    if (v && $sel.find('option').filter(function () { return $(this).val() === v; }).length === 0) {
        $sel.append('<option value="' + esc(v) + '">' + esc(v) + '</option>');
    }
    $sel.val(v);
}

function updateSummary(d) {
    var sum = d.summary || {};
    var resolved = d.resolved_month || 'ALL';
    currentMonth = resolved;
    var months = d.months || [];

    var $m = $('#searchMonth');
    var opts = '';
    $.each(months, function (i, m) {
        opts += '<option value="' + esc(m) + '">' + esc(m) + (i === 0 ? '（最新）' : '') + '</option>';
    });
    opts += '<option value="ALL">全部月份（年度累计）</option>';
    $m.html(opts);
    $m.val(resolved);

    $('#esLblHeadcount').text(resolved === 'ALL' ? '区间去重人数（防重复计数）' : '当月发放人数（去重）');
    $('#esStatPeople').text((sum.distinct_people || 0) + ' 人');
    $('#esStatRowsSub').text('共 ' + (sum.total_rows || 0) + ' 条月度发放明细');
    $('#esStatTotal').text('¥' + Number(sum.total_amount || 0).toFixed(2));
    $('#esStatReissueSub').text('其中补发金额 ¥' + Number(sum.reissue_amount || 0).toFixed(2));
    $('#esStatBands').text((sum.band_80_89 || 0) + ' / ' + (sum.band_90_99 || 0) + ' / ' + (sum.band_100_plus || 0));
    $('#esStatMonth').text(resolved === 'ALL' ? '全部月份' : resolved);
}

function loadList(p) {
    cp = p;
    var pms = {page: p, limit: ps};
    var m = $('#searchMonth').val();
    if (m) pms.subsidy_month = m;
    var q = $('#searchQ').val(), band = $('#searchAgeBand').val(), st = $('#searchStatus').val();
    if (q) pms.q = q;
    if (band) pms.age_band = band;
    if (st) pms.issue_status = st;

    var myId = ++listReqId;
    $('#esBody').html('<tr><td colspan="15" class="text-center py-4"><div class="spinner-border spinner-border-sm text-primary"></div> 加载中...</td></tr>');
    $.get('/elder-subsidy/api/list', pms, function (r) {
        if (myId !== listReqId) return;
        if (!r.success) return;
        var d = r.data, items = d.data || [];
        updateSummary(d);
        $('#pageStat').text('共 ' + d.total + ' 条 · 每页 ' + ps + ' 条');
        rowMap = {};
        var h = '';
        if (!items.length) {
            h = '<tr><td colspan="15" class="text-center text-muted py-4">暂无高龄补贴数据</td></tr>';
        } else {
            $.each(items, function (_, row) {
                rowMap[row.id] = row;
                var stCls = row.issue_status === '停发' ? 'sc-badge--danger'
                    : (row.issue_status === '待发放' ? 'sc-badge--warning' : 'sc-badge--success');
                var linkBadge = row.resident_linked
                    ? '<span class="sc-badge sc-badge--info">已关联</span>'
                    : '<span class="sc-badge sc-badge--muted">未建主档</span>';
                h += '<tr data-id="' + row.id + '" style="cursor:pointer">' +
                    '<td class="es-fl-0"><strong>' + esc(row.name) + '</strong></td>' +
                    '<td class="es-fl-1">' + esc(row.id_card) + '</td>' +
                    '<td class="sc-table__td--center">' + esc(row.gender || '—') + '</td>' +
                    '<td class="sc-table__td--center"><strong>' + (row.age != null ? row.age : '—') + '</strong></td>' +
                    '<td class="sc-table__td--center">' + esc(row.subsidy_month || '—') + '</td>' +
                    '<td class="sc-table__td--center">' + Number(row.standard_amount || 0).toFixed(2) + '</td>' +
                    '<td class="sc-table__td--center">' + Number(row.reissue_amount || 0).toFixed(2) + '</td>' +
                    '<td>' + scPhone.cell(row.phone) + '</td>' +
                    '<td>' + esc(row.region_code || '—') + '</td>' +
                    '<td>' + esc(row.registered_address || '—') + '</td>' +
                    '<td>' + esc(row.registered_detail_address || '—') + '</td>' +
                    '<td class="sc-table__td--center">' + linkBadge + '</td>' +
                    '<td class="sc-table__td--center"><strong>¥' + Number(row.total_amount || 0).toFixed(2) + '</strong></td>' +
                    '<td class="sc-table__td--center"><span class="sc-badge ' + stCls + '">' + esc(row.issue_status || '正常发放') + '</span></td>' +
                    '<td><span class="sc-row-actions">' +
                    '<button class="sc-btn sc-btn--text is-danger" onclick="event.stopPropagation();del(' + row.id + ')" title="删除"><i class="bi bi-trash"></i></button>' +
                    '</span></td></tr>';
            });
        }
        $('#esBody').html(h);
        $('#esBody tr[data-id]').on('click', function () { openDetail($(this).data('id')); });
        renderPagination('#pagination', d.pages, d.page, loadList);
    });
}

function openAdd() {
    $('#esForm')[0].reset();
    $('#esFormId').val('');
    $('#esFormTitle').text('新增高龄补贴记录');
    if (currentMonth && currentMonth !== 'ALL') $('#esMonth').val(currentMonth);
    $('#esFormModal').modal('show');
}

function openEdit(id) {
    $.get('/elder-subsidy/api/detail/' + id, function (r) {
        if (!r.success) { showToast('加载失败', 'danger'); return; }
        var d = r.data;
        $('#esForm')[0].reset();
        $('#esFormId').val(d.id);
        $('#esFormTitle').text('编辑高龄补贴 · ' + (d.name || ''));
        $('#esName').val(d.name || '');
        $('#esIdCard').val(d.id_card || '');
        ensureOption($('#esGender'), d.gender || '');
        $('#esAge').val(d.age != null ? d.age : '');
        $('#esPhone').val(d.phone || '');
        $('#esRegionCode').val(d.region_code || '');
        $('#esRegAddr').val(d.registered_address || '');
        $('#esRegDetail').val(d.registered_detail_address || '');
        $('#esMonth').val(d.subsidy_month || '');
        $('#esStd').val(d.standard_amount || 0);
        $('#esReissue').val(d.reissue_amount || 0);
        $('#esTotal').val(d.total_amount || 0);
        ensureOption($('#esStatus'), d.issue_status || '正常发放');
        $('#esRemark').val(d.remark || '');
        $('#esFormModal').modal('show');
    });
}

function openDetail(id) {
    $.get('/elder-subsidy/api/detail/' + id, function (r) {
        if (!r.success) { showToast('加载失败', 'danger'); return; }
        var d = r.data;
        var idCell = d.id_card
            ? '<span class="d2-mono d2-val--medium" id="d2s-es-id">' + esc(d.id_card) + '</span>' + d2CopyBtn(d.id_card, '身份证号')
            : '<span class="d2-mute">—</span>';
        var histList = d.history || [];
        var histTableHtml = '<section class="d2-section">' +
            '<div class="d2-sechead"><span class="d2-sechead__bar"></span><h4 class="d2-sechead__title">该老人历月发放流水（' + histList.length + ' 期）</h4><span class="d2-sechead__line"></span></div>' +
            '<div class="d2-hist-table-wrap"><table class="d2-hist-table"><thead><tr>' +
            '<th>补贴月份</th><th>补贴标准</th><th>补发金额</th><th>补贴总额</th><th>发放状态</th><th>备注</th>' +
            '</tr></thead><tbody>' +
            (histList.length ? histList.map(function (h) {
                return '<tr>' +
                    '<td class="d2-mono">' + esc(h.subsidy_month || '—') + '</td>' +
                    '<td class="d2-mono">¥' + Number(h.standard_amount || 0).toFixed(2) + '</td>' +
                    '<td class="d2-mono">¥' + Number(h.reissue_amount || 0).toFixed(2) + '</td>' +
                    '<td class="d2-mono d2-val--strong">¥' + Number(h.total_amount || 0).toFixed(2) + '</td>' +
                    '<td>' + esc(h.issue_status || '正常发放') + '</td>' +
                    '<td>' + esc(h.remark || '—') + '</td>' +
                    '</tr>';
            }).join('') : '<tr><td colspan="6" style="text-align:center;color:var(--c-muted)">暂无历月流水</td></tr>') +
            '</tbody></table></div></section>';
        d2Render({
            modal: '#esDetailModal', body: '#esDetailBody', footerSel: '#esDetailModal',
            name: d.name || '高龄补贴详情',
            tags: [d.age != null ? {t: d.age + '岁', tone: 'blue'} : null,
                   d.resident_linked ? {t: '主档已关联', tone: 'blue'} : null].filter(Boolean),
            subtitle: '<span>民政对象管理 · 高龄补贴明细</span><span class="d2-subtitle__sep">·</span><span>补贴月份 ' + esc(d.subsidy_month || '—') + '</span>',
            kpis: [
                {label: '本月总额', html: '<span class="d2-mono d2-val--strong">¥' + Number(d.total_amount || 0).toFixed(2) + '</span>'},
                {label: '历月累计', html: '<span class="d2-mono d2-val--strong">¥' + Number(d.history_total_amount || 0).toFixed(2) + '</span>'},
                {label: '发放状态', html: '<span class="d2-val--strong">' + esc(d.issue_status || '正常发放') + '</span>'}
            ],
            risk: null,
            sections: [
                {title: '13 真实字段明细', card: true, rows: [
                    [{label: '姓名', html: d2ValStrong(d.name || '—')},
                     {label: '身份证号', html: idCell},
                     {label: '性别 / 年龄', html: d2ValMedium((d.gender || '—') + ' / ' + (d.age != null ? d.age + '岁' : '—'))},
                     {label: '联系电话', html: d2ValPhone(d.phone)}],
                    [{label: '区划编码', html: d2ValMedium(d.region_code || '—')},
                     {label: '户籍地址', html: d2ValMedium(d.registered_address || '—')},
                     {label: '户籍详细地址', html: d2ValMedium(d.registered_detail_address || '—')},
                     {label: '补贴月份', html: '<span class="d2-mono d2-val--medium">' + esc(d.subsidy_month || '—') + '</span>'}]
                ]}
            ],
            extraHtml: histTableHtml,
            sensitive: d.id_card ? [{id: 'd2s-es-id', raw: d.id_card, masked: d2MaskIdCard(d.id_card)}] : []
        });
        $('#esDetailBtns').html(
            '<button type="button" class="d2-btn d2-btn--primary" onclick="$(\'#esDetailModal\').modal(\'hide\');openEdit(' + d.id + ')"><i class="bi bi-pencil"></i> 编辑本月记录</button>' +
            '<button type="button" class="d2-btn d2-btn--danger" onclick="del(' + d.id + ')"><i class="bi bi-trash"></i> 删除</button>' +
            '<button type="button" class="d2-btn d2-btn--ghost" data-bs-dismiss="modal">关闭</button>');
        $('#esDetailModal').modal('show');
    });
}

$('#esStd, #esReissue').on('input', function () {
    var s = parseFloat($('#esStd').val() || '0') || 0;
    var r = parseFloat($('#esReissue').val() || '0') || 0;
    $('#esTotal').val((s + r).toFixed(2));
});

$('#esForm').on('submit', function (e) {
    e.preventDefault();
    $.post('/elder-subsidy/api/save', $(this).serialize(), function (r) {
        if (r.success) {
            showToast('保存成功', 'success');
            $('#esFormModal').modal('hide');
            loadList(cp);
        } else { showToast(r.msg, 'danger'); }
    });
});

function del(id) {
    if (!confirm('确定删除该条高龄补贴记录？')) return;
    $.post('/elder-subsidy/api/delete/' + id, function (r) {
        if (r.success) { showToast('删除成功', 'success'); $('#esDetailModal').modal('hide'); loadList(cp); }
        else showToast(r.msg, 'danger');
    });
}

function openClearModal() {
    $('#esClearMonthLbl').text(currentMonth && currentMonth !== 'ALL' ? ('仅清空当前月份：' + currentMonth) : '仅清空当前选中月份（请先选择具体月份）');
    $('#esClearModal').modal('show');
}

$('#btnEsClearConfirm').on('click', function () {
    var scope = $('input[name="esClearScope"]:checked').val() || 'month';
    if (scope === 'month' && (!currentMonth || currentMonth === 'ALL')) {
        showToast('当前为全部月份视图，请先选择具体月份或改选「清空全部月份」', 'warning');
        return;
    }
    $.post('/elder-subsidy/api/clear', {scope: scope, subsidy_month: currentMonth}, function (r) {
        if (r.success) {
            showToast(r.msg || '清空成功', 'success');
            $('#esClearModal').modal('hide');
            $('#searchMonth').val('');
            loadList(1);
        } else { showToast((r && r.msg) || '清空失败', 'danger'); }
    });
});

function exportData() {
    var pms = {};
    if ($('#searchMonth').val()) pms.subsidy_month = $('#searchMonth').val();
    if ($('#searchQ').val()) pms.q = $('#searchQ').val();
    if ($('#searchAgeBand').val()) pms.age_band = $('#searchAgeBand').val();
    if ($('#searchStatus').val()) pms.issue_status = $('#searchStatus').val();
    var qs = $.param(pms);
    window.location.href = '/elder-subsidy/api/export' + (qs ? '?' + qs : '');
}

$('#btnEsImport').on('click', function () {
    var inp = document.getElementById('esImportFile');
    if (!inp || !inp.files || !inp.files[0]) { showToast('请选择导入文件', 'warning'); return; }
    var btn = $(this);
    btn.prop('disabled', true).text('导入中...');
    var fd = new FormData();
    fd.append('file', inp.files[0]);
    fd.append('mode', $('input[name="esImportMode"]:checked').val() || 'append');
    $.ajax({ url: '/elder-subsidy/api/import', method: 'POST', data: fd, processData: false, contentType: false })
        .done(function (res) {
            showToast((res && res.msg) || '导入完成', res && res.success ? 'success' : 'danger');
            if (res && res.success) { $('#esImportModal').modal('hide'); $('#searchMonth').val(''); loadList(1); }
        })
        .fail(function (xhr) {
            showToast((xhr.responseJSON && xhr.responseJSON.msg) || '导入失败', 'danger');
        })
        .always(function () {
            btn.prop('disabled', false).text('开始导入');
            inp.value = '';
        });
});

$('#searchMonth, #searchAgeBand, #searchStatus').on('change', function () { loadList(1); });

$(function () {
    loadList(1);
    if (typeof wireImportDropzone === 'function') {
        wireImportDropzone({
            fileSel: '#esImportFile', dropSel: '#esImpDrop', stagedSel: '#esImpStaged',
            stagedNameSel: '#esImpStagedName', stagedMetaSel: '#esImpStagedMeta',
            submitBtnSel: '#btnEsImport', reselectSel: '#esImpReselect', removeSel: '#esImpRemove',
            modalSel: '#esImportModal'
        });
    }
});

if (window.SC && window.SC.exportPageGlobals) {
    window.SC.exportPageGlobals({ loadList: loadList, openAdd: openAdd, openEdit: openEdit, openDetail: openDetail, del: del, exportData: exportData, openClearModal: openClearModal });
}
})();
(function(){
    var changeCode = '';
    var changePanels = [];
    var changeLoaded = false;

    function escH(s) {
        return typeof esc === 'function' ? esc(s) : String(s == null ? '' : s).replace(/[&<>"']/g, function(c){
            return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
        });
    }

    function renderSidePanel(panel) {
        var fields = (panel.fields || []).slice(0, 8);
        var rows = panel.records || [];
        var title = panel.panel_title || panel.name || '增减变动明细';
        var roleTag = panel.panel_role === 'decrease' ? '减少侧' : (panel.panel_role === 'increase' ? '增员侧' : '变动明细');
        var roleCls = panel.panel_role === 'decrease' ? 'sc-badge--warning' : 'sc-badge--success';
        var th = fields.map(function(f){ return '<th class="sc-table__th">' + escH(f.display_name || f.name || f.code) + '</th>'; }).join('');
        var tb = '';
        if (!rows.length) {
            tb = '<tr><td colspan="' + Math.max(1, fields.length) + '" class="text-center text-muted py-3">暂无记录，可使用上方「从高龄库一键回填」新增</td></tr>';
        } else {
            tb = rows.slice(0, 30).map(function(rec){
                var tds = fields.map(function(f){
                    var k = f.code || f.col_key || f.key || f.name;
                    return '<td>' + escH(rec[k] != null ? rec[k] : '') + '</td>';
                }).join('');
                return '<tr>' + tds + '</tr>';
            }).join('');
        }
        return '<div class="es-sbs-panel">' +
            '<div class="es-sbs-panel__head">' +
            '<div style="display:flex;align-items:center;gap:8px"><span class="sc-badge ' + roleCls + '">' + escH(roleTag) + '</span>' +
            '<strong>' + escH(title) + '</strong></div>' +
            '<span class="small text-muted">共 ' + rows.length + ' 条</span></div>' +
            '<div class="sc-table-wrap"><table class="sc-table sc-table--dense"><thead class="sc-table__head"><tr>' + th + '</tr></thead><tbody>' + tb + '</tbody></table></div></div>';
    }

    function loadChangeSofttable() {
        var $grid = $('#esChangeSideGrid');
        if (!changeCode) {
            $grid.html('<div class="text-center text-muted py-4" style="grid-column:1/-1">尚未导入《高龄津贴增减变动表》软表，请点击右上角「导入变动表」上传。</div>');
            return;
        }
        $grid.html('<div class="text-center text-muted py-4" style="grid-column:1/-1">正在加载增减变动表数据...</div>');
        $.get('/dynatable/api/t/' + encodeURIComponent(changeCode) + '/a4-data', function(r){
            if (!r || !r.success || !r.data) {
                $grid.html('<div class="text-center text-muted py-4" style="grid-column:1/-1">加载增减变动表失败</div>');
                return;
            }
            var d = r.data;
            var sibs = (d.siblings || []).filter(function(s){ return Array.isArray(s.fields); });
            if (sibs.length >= 2) {
                changePanels = sibs;
            } else {
                changePanels = [{
                    code: d.table.code,
                    name: d.table.name,
                    panel_title: (d.layout && d.layout.panel_title) || d.table.name,
                    panel_role: (d.layout && d.layout.panel_role) || 'decrease',
                    fields: d.fields || [],
                    records: d.records || []
                }];
            }
            var totalCnt = 0;
            var opts = '';
            $.each(changePanels, function(_, p){
                totalCnt += (p.records || []).length;
                opts += '<option value="' + escH(p.code) + '">' + escH(p.panel_title || p.name) + '</option>';
            });
            $('#cntEsChangeTab').text(totalCnt);
            $('#esAutofillTarget').html(opts);
            // 默认优先选中减少侧
            var dec = changePanels.find(function(p){ return p.panel_role === 'decrease' || (p.panel_title || p.name || '').indexOf('减少') !== -1; });
            if (dec) $('#esAutofillTarget').val(dec.code);
            $grid.toggleClass('es-sbs-grid--single', changePanels.length === 1);
            $grid.html(changePanels.map(renderSidePanel).join(''));
            changeLoaded = true;
        });
    }

    function searchAutofill() {
        var q = ($('#esAutofillInput').val() || '').trim();
        var $box = $('#esAutofillResults');
        if (!q) { $box.addClass('d-none').empty(); return; }
        $('#esAutofillStatus').text('搜索中...');
        $.get('/dynatable/api/elder-subsidy/search', { q: q, scope: 'elder_subsidy' }, function(r){
            $('#esAutofillStatus').text('');
            var list = (r && r.success && r.data) ? (r.data.items || r.data.data || r.data || []) : [];
            if (!Array.isArray(list) || !list.length) {
                $box.removeClass('d-none').html('<div class="small text-muted p-2">未在高龄补贴物理库找到匹配老人</div>');
                return;
            }
            var html = list.slice(0, 8).map(function(it){
                var eid = it.elder_subsidy_id || it.id;
                return '<div class="es-autofill-row">' +
                    '<span><strong>' + escH(it.name) + '</strong> · ' + escH(it.id_card || '') + ' · ' + escH(it.age ? (it.age + '岁') : '') + ' · ' + escH(it.subsidy_month || '') + '</span>' +
                    '<button type="button" class="sc-btn sc-btn--secondary btn-es-do-autofill" data-eid="' + escH(eid) + '" style="height:26px;padding:0 10px;font-size:12px"><i class="bi bi-plus-circle"></i> 一键回填至变动表</button></div>';
            }).join('');
            $box.removeClass('d-none').html(html);
        });
    }

    $(function(){
        var $btn = $('#esChangeOpenBtn');
        // 页签切换：高龄补贴台账 <-> 增减变动表同页联动
        $('#esViewTabs').on('click', '[data-es-tab]', function(){
            var k = $(this).data('es-tab');
            $('#esViewTabs [data-es-tab]').each(function(){
                var on = $(this).data('es-tab') === k;
                $(this).toggleClass('sc-btn--primary', on).toggleClass('sc-btn--secondary', !on);
            });
            $('#esLedgerSection').toggle(k === 'ledger');
            $('#esChangeSection').toggle(k === 'change');
            if (k === 'change' && !changeLoaded) loadChangeSofttable();
        });
        $('#btnEsChangeRefresh').on('click', loadChangeSofttable);
        $('#btnEsAutofillSearch').on('click', searchAutofill);
        $('#esAutofillInput').on('keydown', function(e){ if (e.key === 'Enter') { e.preventDefault(); searchAutofill(); } });
        $('#esAutofillResults').on('click', '.btn-es-do-autofill', function(){
            var targetCode = $('#esAutofillTarget').val() || changeCode;
            var eid = $(this).data('eid');
            if (!targetCode || !eid) return;
            var $b = $(this).prop('disabled', true).text('回填中...');
            $.ajax({
                url: '/dynatable/api/t/' + encodeURIComponent(targetCode) + '/record/create',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ elder_subsidy_id: eid })
            }).done(function(res){
                if (res && res.success) {
                    showToast('已从高龄补贴库一键回填至增减变动表', 'success');
                    $('#esAutofillResults').addClass('d-none').empty();
                    $('#esAutofillInput').val('');
                    loadChangeSofttable();
                } else {
                    showToast((res && res.msg) || '回填失败', 'danger');
                    $b.prop('disabled', false).text('一键回填至变动表');
                }
            }).fail(function(){
                showToast('回填请求失败', 'danger');
                $b.prop('disabled', false).text('一键回填至变动表');
            });
        });

        if (!$btn.length) return;
        $.get('/dynatable/api/list', { module_key: 'civil' }, function(r){
            if (!r || !r.success) return;
            var items = (r.data && r.data.data) || r.data || [];
            var hit = items.find(function(t){ return (t.title || t.name || '').indexOf('高龄津贴增减变动') !== -1; });
            if (hit && hit.code) {
                changeCode = hit.code;
                // 188C：软表工作台真实路由是 /dynatable/t/<code>（历史写死的 v2 前缀无此路由，点了 404）
                $btn.attr('href', '/dynatable/t/' + encodeURIComponent(hit.code));
                $('#esChangeLinkHint').text('已关联「' + (hit.title || hit.name) + '」，支持同页 side_by_side 预览与一键回填');
                if (hit.record_count != null) $('#cntEsChangeTab').text(hit.record_count);
                // 用户可能先点了「增减变动表」页签、列表还没回来：补一次首屏加载，避免停在「尚未导入」
                if (!changeLoaded && $('#esChangeSection').is(':visible')) loadChangeSofttable();
            }
        });
    });
})();
