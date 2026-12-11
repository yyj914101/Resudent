/* youshu_list.js — 优抚对象台账（166 升级：12 真实业务列 + 4卡统计条 + 冻结列 + ADR-022 导入弹窗 + 清空重导）。 */
(function () {
var cp = 1, ps = 15;
var rowMap = {};
var listReqId = 0;

function ensureSelectOption($sel, val) {
    var v = (val == null ? '' : String(val)).trim();
    if (v && $sel.find('option').filter(function () { return $(this).val() === v; }).length === 0) {
        $sel.append('<option value="' + esc(v) + '">' + esc(v) + '</option>');
    }
    $sel.val(v);
}

function updateSummary(sum) {
    if (!sum) return;
    $('#ysStatCount').text(sum.total_valid != null ? sum.total_valid : 0);
    $('#ysStatAmt').text('¥' + Number(sum.filtered_amount || 0).toFixed(2));
    $('#ysStatLinked').text((sum.linked_veteran_count || 0) + ' / ' + (sum.total_valid || 0));
    $('#ysStatMonth').text(sum.latest_month || '—');

    var $m = $('#searchMonth'), curM = $m.val();
    var mOpts = '<option value="">全部应付年月</option>';
    $.each(sum.months || [], function (_, m) { mOpts += '<option value="' + esc(m) + '">' + esc(m) + '</option>'; });
    $m.html(mOpts);
    if (curM) ensureSelectOption($m, curM);

    var $t = $('#searchType'), curT = $t.val();
    $.each(sum.categories || [], function (_, c) {
        if (c && $t.find('option').filter(function () { return $(this).val() === c; }).length === 0) {
            $t.append('<option value="' + esc(c) + '">' + esc(c) + '</option>');
        }
    });
    if (curT) $t.val(curT);
}

function loadList(p) {
    cp = p;
    var pms = {page: p, limit: ps};
    var n = $('#searchName').val(), ic = $('#searchIdCard').val(),
        pm = $('#searchMonth').val(), t = $('#searchType').val(),
        ss = $('#searchSupport').val(), dc = $('#searchDeceased').val();
    if (n) pms.q = n;
    if (ic) pms.id_card = ic;
    if (pm) pms.pay_month = pm;
    if (t) pms.care_category = t;
    if (ss) pms.support_status = ss;
    if (dc) pms.is_deceased = dc;
    var myId = ++listReqId;
    $('#youshuBody').html('<tr><td colspan="16" class="text-center py-4"><div class="spinner-border spinner-border-sm text-primary"></div> 加载中...</td></tr>');
    $.get('/youshu/api/list', pms, function (r) {
        if (myId !== listReqId) return;
        if (!r.success) return;
        var d = r.data, items = d.data || [];
        updateSummary(d.summary);
        $('#pageStat').text('共 ' + d.total + ' 条 · 每页 ' + ps + ' 条');
        rowMap = {};
        var h = '';
        if (!items.length) {
            h = '<tr><td colspan="16" class="text-center text-muted py-4">暂无数据</td></tr>';
        } else {
            $.each(items, function (i, r) {
                rowMap[r.id] = r;
                var ssBadge = r.support_status === '复审中' ? 'sc-badge--warning'
                    : (r.support_status === '待核实' ? 'sc-badge--muted' : 'sc-badge--success');
                var deceased = r.is_deceased === '是'
                    ? '<span class="sc-badge sc-badge--danger">是</span>' : '<span class="sc-badge sc-badge--muted">否</span>';
                var vetBadge = r.has_veteran
                    ? '<span class="sc-badge sc-badge--info">已建档立卡</span>'
                    : '<span class="sc-badge sc-badge--muted">未关联</span>';
                h += '<tr data-id="' + r.id + '" style="cursor:pointer">' +
                    '<td class="ys-fl-0"><strong>' + esc(r.name) + '</strong></td>' +
                    '<td class="ys-fl-1">' + esc(r.id_card) + '</td>' +
                    '<td>' + esc(r.care_category) + '</td>' +
                    '<td>' + esc(r.service_item || '—') + '</td>' +
                    '<td class="sc-table__td--center">' + esc(r.pay_month || '—') + '</td>' +
                    '<td class="sc-table__td--center">' + Number(r.amount || 0).toFixed(2) + '</td>' +
                    '<td>' + esc(r.pay_batch || '—') + '</td>' +
                    '<td>' + esc(r.pay_bank || '—') + '</td>' +
                    '<td>' + esc(r.bank_account || '—') + '</td>' +
                    '<td>' + scPhone.cell(r.phone) + '</td>' +
                    '<td>' + esc(r.township || '—') + '</td>' +
                    '<td>' + esc(r.village || '—') + '</td>' +
                    '<td class="sc-table__td--center">' + vetBadge + '</td>' +
                    '<td class="sc-table__td--center">' + deceased + '</td>' +
                    '<td class="sc-table__td--center"><span class="sc-badge ' + ssBadge + '">' + esc(r.support_status || '已认定') + '</span></td>' +
                    '<td><span class="sc-row-actions">' +
                    '<button class="sc-btn sc-btn--text is-danger" onclick="event.stopPropagation();del(' + r.id + ')" title="删除"><i class="bi bi-trash"></i></button>' +
                    '</span></td></tr>';
            });
        }
        $('#youshuBody').html(h);
        $('#youshuBody tr[data-id]').on('click', function () { openDetail($(this).data('id')); });
        renderPagination('#pagination', d.pages, d.page, loadList);
    });
}

function openAdd() {
    $('#youshuForm')[0].reset();
    $('#yFormId').val('');
    $('#yFormTitle').text('新增优抚对象');
    $('#yFormMsg').text('');
    loadYoushuDictOptions(function () { $('#yCategory').val(''); });
    $('#youshuFormModal').modal('show');
}

function openDetail(id) {
    var d = rowMap[id];
    if (!d) { showToast('数据已刷新，请重试', 'danger'); return; }
    var idCell = d.id_card
        ? '<span class="d2-mono d2-val--medium" id="d2s-id-main">' + esc(d.id_card) + '</span>' + d2CopyBtn(d.id_card, '身份证号')
        : '<span class="d2-mute">—</span>';
    var ssBadge = d.support_status === '复审中' ? '复审中'
        : (d.support_status === '待核实' ? '待核实' : '已认定');
    d2Render({
        modal: '#youshuDetailModal', body: '#youshuDetailBody', footerSel: '#youshuDetailModal',
        name: d.name || '优抚对象详情',
        tags: [d.care_category ? {t: d.care_category, tone: 'blue'} : null,
               d.has_veteran ? {t: '已建档立卡', tone: 'blue'} : null,
               d.is_deceased === '是' ? {t: '死亡', tone: 'red', ping: true} : null].filter(Boolean),
        subtitle: '<span>优抚对象详情</span><span class="d2-subtitle__sep">|</span><span>' + esc(d.service_item || '因伤病残涉核退役军人优待补贴') + '</span>',
        kpis: [
            {label: '申报金额', html: '<span class="d2-mono d2-val--strong">' + esc('¥' + Number(d.amount || 0).toFixed(2)) + '</span>'},
            {label: '应付年月', html: d2ValMedium(d.pay_month || '—')},
            {label: '保障状态', html: '<span class="d2-chip d2-chip--slate">' + esc(ssBadge) + '</span>'}
        ],
        risk: null,
        sections: [
            {title: '个人与属地信息', rows: [
                [{label: '姓名', html: d2ValStrong(d.name || '—')},
                 {label: '身份证号', html: idCell},
                 {label: '联系方式', html: d2ValPhone(d.phone)},
                 {label: '人员/救助类别', html: d2ValMedium(d.care_category || '—')}],
                [{label: '乡镇', html: d2ValMedium(d.township || '—')},
                 {label: '村', html: d2ValMedium(d.village || '—')},
                 {label: '是否死亡', html: d.is_deceased === '是' ? '<span class="d2-chip d2-chip--red">是</span>' : '<span class="d2-chip d2-chip--slate">否</span>'},
                 {label: '跨账状态', html: d2ValMedium(d.has_veteran ? '已建档立卡（退役军人服务）' : '未关联')}]
            ]},
            {title: '发放与银行账户（R12 加密）', rows: [
                [{label: '服务事项', html: d2ValMedium(d.service_item || '—')},
                 {label: '应付年月', html: d2ValMedium(d.pay_month || '—')},
                 {label: '发放批次', html: d2ValMedium(d.pay_batch || '—')},
                 {label: '申报金额（元）', html: '<span class="d2-mono d2-val--strong">' + esc(Number(d.amount || 0).toFixed(2)) + '</span>'}],
                [{label: '发放银行', html: d2ValMedium(d.pay_bank || '—')},
                 {label: '银行账号', html: d2ValMedium(d.bank_account || '—')},
                 {label: '保障状态', html: '<span class="d2-chip d2-chip--slate">' + esc(ssBadge) + '</span>'},
                 {label: '备注', html: d2ValMedium(d.remark || '—')}]
            ]}
        ],
        sensitive: d.id_card ? [{id: 'd2s-id-main', raw: d.id_card, masked: d2MaskIdCard(d.id_card)}] : []
    });
    $('#youshuDetailBtns').html(
        '<button type="button" class="d2-btn d2-btn--primary" onclick="$(\'#youshuDetailModal\').modal(\'hide\');openEdit(' + d.id + ')"><i class="bi bi-pencil"></i> 编辑资料</button>'
        + '<button type="button" class="d2-btn d2-btn--danger" onclick="del(' + d.id + ')"><i class="bi bi-trash"></i> 删除</button>'
        + '<button type="button" class="d2-btn d2-btn--ghost" data-bs-dismiss="modal">关闭</button>');
    $('#youshuDetailModal').modal('show');
}

function openEdit(id) {
    var d = rowMap[id];
    if (!d) { showToast('数据已刷新，请重试', 'danger'); return; }
    $('#youshuForm')[0].reset();
    $('#yFormId').val(d.id);
    $('#yFormTitle').text('编辑优抚对象');
    $('#yFormMsg').text('');
    $('#yName').val(d.name || '');
    $('#yIdCard').val(d.id_card || '');
    $('#yPhone').val(d.phone || '');
    $('#yTownship').val(d.township || '');
    $('#yVillage').val(d.village || '');
    $('#yServiceItem').val(d.service_item || '');
    $('#yPayMonth').val(d.pay_month || '');
    $('#yPayBatch').val(d.pay_batch || '');
    $('#yPayBank').val(d.pay_bank || '');
    $('#yBankAccount').val(d.bank_account || '');
    $('#yAmount').val(d.amount || 0);
    $('#yDeceased').val(d.is_deceased === '是' ? '是' : '否');
    $('#ySupport').val(d.support_status || '已认定');
    $('#yRemark').val(d.remark || '');
    loadYoushuDictOptions(function () { ensureSelectOption($('#yCategory'), d.care_category || ''); });
    $('#youshuFormModal').modal('show');
}

$('#youshuForm').submit(function (e) {
    e.preventDefault();
    $.post('/youshu/api/save', $(this).serialize(), function (r) {
        if (r.success) {
            showToast('保存成功', 'success');
            $('#youshuFormModal').modal('hide');
            loadList(cp);
        } else { showToast(r.msg, 'danger'); }
    }).fail(function (xhr) {
        showToast((xhr.responseJSON && xhr.responseJSON.msg) || '保存失败', 'danger');
    });
});

function del(id) {
    if (!confirm('确定删除该优抚对象记录？')) return;
    $.post('/youshu/api/delete/' + id, function (r) {
        if (r.success) { showToast('删除成功', 'success'); $('#youshuDetailModal').modal('hide'); loadList(cp); }
        else showToast(r.msg, 'danger');
    });
}

function clearYoushuAll() {
    if (!confirm('确定清空全部优抚对象台账以便重新导入？此操作不可撤销！')) return;
    $.post('/youshu/api/clear', function (r) {
        if (r.success) { showToast(r.msg || '已清空', 'success'); loadList(1); }
        else showToast((r && r.msg) || '清空失败', 'danger');
    });
}

function exportData() {
    var pms = {};
    var n = $('#searchName').val(), ic = $('#searchIdCard').val(),
        pm = $('#searchMonth').val(), t = $('#searchType').val(),
        ss = $('#searchSupport').val(), dc = $('#searchDeceased').val();
    if (n) pms.q = n;
    if (ic) pms.id_card = ic;
    if (pm) pms.pay_month = pm;
    if (t) pms.care_category = t;
    if (ss) pms.support_status = ss;
    if (dc) pms.is_deceased = dc;
    var qs = $.param(pms);
    window.location.href = '/youshu/api/export' + (qs ? '?' + qs : '');
}

$('#btnYoushuImport').on('click', function () {
    var inp = document.getElementById('youshuImportFile');
    if (!inp || !inp.files || !inp.files[0]) { showToast('请选择导入文件', 'warning'); return; }
    var btn = $(this);
    btn.prop('disabled', true).text('导入中...');
    var fd = new FormData();
    fd.append('file', inp.files[0]);
    fd.append('mode', $('input[name="ysImportMode"]:checked').val() || 'append');
    $.ajax({ url: '/youshu/api/import', method: 'POST', data: fd, processData: false, contentType: false })
        .done(function (res) {
            // 185：回执含 <br> 分行的源表筛选隐藏行提示——toast 单行显示，换行标签折叠为空格
            showToast(String((res && res.msg) || '导入完成').replace(/<br\s*\/?>/gi, ' '), res && res.success ? 'success' : 'danger');
            if (res && res.success) { $('#youshuImportModal').modal('hide'); loadList(1); }
        })
        .fail(function (xhr) {
            showToast((xhr.responseJSON && xhr.responseJSON.msg) || '导入失败', 'danger');
        })
        .always(function () {
            btn.prop('disabled', false).text('开始导入');
            inp.value = '';
        });
});

function loadYoushuDictOptions(done) {
    dictSelect('优抚对象救助类别', 'select[name="care_category"]', '请选择', done);
}
function loadYoushuSearchDict() {
    dictSelect('优抚对象救助类别', '#searchType', '全部救助类别');
}

$(function () {
    loadYoushuSearchDict();
    loadList(1);
    if (typeof wireImportDropzone === 'function') {
        wireImportDropzone({
            fileSel: '#youshuImportFile', dropSel: '#ysImpDrop', stagedSel: '#ysImpStaged',
            stagedNameSel: '#ysImpStagedName', stagedMetaSel: '#ysImpStagedMeta',
            submitBtnSel: '#btnYoushuImport', reselectSel: '#ysImpReselect', removeSel: '#ysImpRemove',
            modalSel: '#youshuImportModal'
        });
    }
});

if (window.SC && window.SC.exportPageGlobals) {
    window.SC.exportPageGlobals({ del: del, exportData: exportData, loadList: loadList, openAdd: openAdd, openEdit: openEdit, openDetail: openDetail, clearYoushuAll: clearYoushuAll });
}
})();
