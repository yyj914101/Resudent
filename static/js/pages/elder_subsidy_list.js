/* elder_subsidy_list.js — 高龄补贴物理表（167：按月联合唯一 + 默认最新月份 + 历月流水详情 + 按月清空重导）。 */
(function () {
var cp = 1, ps = 20;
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
                    '<td>' + esc(row.phone || '—') + '</td>' +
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
        var histRows = [];
        $.each(d.history || [], function (_, h) {
            histRows.push([
                {label: '补贴月份', html: d2ValMedium(h.subsidy_month || '—')},
                {label: '标准 / 补发', html: d2ValMedium('¥' + Number(h.standard_amount || 0).toFixed(2) + ' / +¥' + Number(h.reissue_amount || 0).toFixed(2))},
                {label: '补贴总额', html: '<span class="d2-mono d2-val--strong">¥' + Number(h.total_amount || 0).toFixed(2) + '</span>'},
                {label: '发放状态', html: d2ValMedium(h.issue_status || '正常发放')}
            ]);
        });
        d2Render({
            modal: '#esDetailModal', body: '#esDetailBody', footerSel: '#esDetailModal',
            name: d.name || '高龄补贴详情',
            tags: [d.age != null ? {t: d.age + '岁', tone: 'blue'} : null,
                   d.resident_linked ? {t: '主档已关联', tone: 'blue'} : null].filter(Boolean),
            subtitle: '<span>高龄补贴明细</span><span class="d2-subtitle__sep">|</span><span>补贴月份：' + esc(d.subsidy_month || '—') + '</span>',
            kpis: [
                {label: '本月总额', html: '<span class="d2-mono d2-val--strong">¥' + Number(d.total_amount || 0).toFixed(2) + '</span>'},
                {label: '历月累计', html: '<span class="d2-mono d2-val--strong">¥' + Number(d.history_total_amount || 0).toFixed(2) + '</span>'},
                {label: '发放状态', html: '<span class="d2-chip d2-chip--slate">' + esc(d.issue_status || '正常发放') + '</span>'}
            ],
            risk: null,
            sections: [
                {title: '13 真实字段明细', rows: [
                    [{label: '姓名', html: d2ValStrong(d.name || '—')},
                     {label: '身份证号', html: idCell},
                     {label: '性别 / 年龄', html: d2ValMedium((d.gender || '—') + ' / ' + (d.age != null ? d.age + '岁' : '—'))},
                     {label: '联系电话', html: d2ValMedium(d.phone || '—')}],
                    [{label: '区划编码', html: d2ValMedium(d.region_code || '—')},
                     {label: '户籍地址', html: d2ValMedium(d.registered_address || '—')},
                     {label: '户籍详细地址', html: d2ValMedium(d.registered_detail_address || '—')},
                     {label: '备注', html: d2ValMedium(d.remark || '—')}]
                ]},
                {title: '该老人历月发放流水（共 ' + (d.history ? d.history.length : 0) + ' 期）', rows: histRows}
            ],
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
