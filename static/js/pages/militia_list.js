(function () {
var currentRows = [];
var currentPage = 1;
var currentDetailId = null;
var detailShowPlain = false;

function maskId(v) {
    var s = String(v || '').trim();
    if (s.length >= 15) return s.slice(0, 6) + '********' + s.slice(-4);
    return s || '-';
}
function maskPhone(v) {
    if (!v || !String(v).trim()) return '-';
    return window.scPhone ? window.scPhone.mask(v) : String(v);
}
function copyText(val, label) {
    var s = String(val || '').trim();
    if (!s || s === '-' || s === '暂无') { showToast('当前字段为空', 'warning'); return; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(s).catch(function () {});
    }
    showToast('已复制' + label + '：' + s, 'success');
}

function loadMilitia(page) {
    currentPage = page || 1;
    $.getJSON('/organization/api/list', {
        scope: 'militia',
        page: currentPage,
        limit: 15,
        name: $('#militia_search_name').val().trim(),
        is_current: $('#militia_search_status').val() || ''
    }, function (res) {
        if (!res || !res.success) return;
        currentRows = res.data || [];
        var activeCnt = currentRows.filter(function (x) { return x.is_current; }).length;
        $('#militiaHeadMeta').text('普通民兵花名册 · 共 ' + (res.total || 0) + ' 人 · 当前页在编 ' + activeCnt + ' 人');
        if (!currentRows.length) {
            $('#militiaTbody').html('<tr><td colspan="11" class="text-center text-muted" style="padding:32px">暂无民兵记录，可点击「导入民兵花名册」或「新增民兵」</td></tr>');
        } else {
            var html = currentRows.map(function (r, i) {
                var ex = r.extra_info || {};
                var vet = ex['是否为退役军人'] || '-';
                var unit = ex['工作单位及职务'] || '-';
                var tw = ex['是否为“两委”成员'] || ex['是否为"两委"成员'] || '-';
                var rowSeq = String((currentPage - 1) * 15 + i + 1);
                var rawTip = r.serial_no ? (' title="原表序号：' + esc(r.serial_no) + '"') : '';
                return '<tr data-mid="' + r.id + '" style="cursor:pointer">'
                    + '<td class="org-mono"' + rawTip + '>' + rowSeq + '</td>'
                    + '<td><strong>' + esc(r.name) + '</strong></td>'
                    + '<td>' + esc(r.position || '-') + '</td>'
                    + '<td>' + esc(r.politics_status || '-') + '</td>'
                    + '<td class="org-mono">' + esc((document.body && document.body.getAttribute('data-plain-display') === '1') ? (r.id_card || '-') : maskId(r.id_card)) + '</td>'
                    + '<td class="org-mono">' + scPhone.cell(r.phone, { mask: !(document.body && document.body.getAttribute('data-plain-display') === '1'), empty: '-' }) + '</td>'
                    + '<td>' + esc(vet) + '</td>'
                    + '<td>' + esc(unit) + '</td>'
                    + '<td><span class="sc-badge ' + (tw === '是' ? 'sc-badge--info' : 'sc-badge--muted') + '">' + esc(tw) + '</span></td>'
                    + '<td><span class="sc-badge ' + (r.is_current ? 'sc-badge--success' : 'sc-badge--muted') + '">' + (r.is_current ? '在编' : '离编') + '</span></td>'
                    + '<td><div class="sc-row-actions">'
                    + '<button type="button" class="sc-btn sc-btn--text" data-medit="' + r.id + '">编辑</button>'
                    + '<button type="button" class="sc-btn sc-btn--text is-danger" data-mdel="' + r.id + '">删除</button>'
                    + '</div></td></tr>';
            }).join('');
            $('#militiaTbody').html(html);
            $('#militiaTbody tr[data-mid]').on('click', function () {
                openMilitiaDetail(Number($(this).data('mid')));
            });
            $('#militiaTbody [data-medit]').on('click', function (e) {
                e.stopPropagation();
                editMilitia(Number($(this).data('medit')));
            });
            $('#militiaTbody [data-mdel]').on('click', function (e) {
                e.stopPropagation();
                deleteMilitia(Number($(this).data('mdel')));
            });
        }
        var total = Number(res.total || 0);
        var totalPages = Math.max(1, Number(res.pages || Math.ceil(total / 15) || 1));
        $('#militiaPageStat').text('共 ' + total + ' 条，第 ' + currentPage + '/' + totalPages + ' 页');
        if (typeof renderPagination === 'function') {
            renderPagination('#militiaPagination', totalPages, currentPage, loadMilitia);
        }
    });
}

function renderMilitiaDetail() {
    var item = currentRows.find(function (x) { return x.id === currentDetailId; });
    if (!item) return;
    var ex = item.extra_info || {};
    var vet = ex['是否为退役军人'] || '-';
    var unit = ex['工作单位及职务'] || '-';
    var tw = ex['是否为“两委”成员'] || ex['是否为"两委"成员'] || '-';
    var displayId = detailShowPlain ? (item.id_card || '-') : maskId(item.id_card);
    var displayPhone = detailShowPlain ? (item.phone || '-') : maskPhone(item.phone);

    $('#md2Avatar').text((item.name || '?').slice(0, 1));
    $('#md2Name').text(item.name || '-');
    if (item.serial_no) { $('#md2Serial').text('#' + item.serial_no).show(); } else { $('#md2Serial').hide(); }
    $('#md2StatusBadge')
        .attr('class', 'sc-badge ' + (item.is_current ? 'sc-badge--success' : 'sc-badge--muted'))
        .text(item.is_current ? '在编' : '离编');
    $('#md2SubRow').text((item.position || '普通民兵') + ' · ' + unit);
    $('#md2BtnToggleMask').text(detailShowPlain ? '恢复脱敏' : '显示明文');

    function fc(k, v, opts) {
        opts = opts || {};
        var cls = ['d2-field', opts.span2 ? 'd2-field--span2' : ''].filter(Boolean).join(' ');
        var rawCopy = opts.copyRaw !== undefined ? opts.copyRaw : v;
        var cb = opts.copy ? '<button type="button" class="d2-copy-btn" data-copy-val="' + escAttr(rawCopy || '') + '" data-copy-lbl="' + escAttr(k) + '">复制</button>' : '';
        var isEmpty = !v || v === '-';
        return '<div class="' + cls + '"><div class="d2-k"><span>' + esc(k) + '</span>' + cb + '</div><div class="d2-v ' + (opts.mono ? 'org-mono ' : '') + (isEmpty ? 'd2-v--muted' : '') + '">' + esc(isEmpty ? '暂无' : v) + '</div></div>';
    }

    var html = ''
        + '<div class="d2-section">'
        +   '<div class="d2-sechead"><span class="d2-sectitle">基础身份与联系方式</span><span class="d2-sechint">敏感信息加密存储 · ' + (detailShowPlain ? '当前已展开明文' : '默认脱敏展示') + '</span></div>'
        +   '<div class="d2-grid">'
        +     fc('姓名', item.name)
        +     fc('政治面貌', item.politics_status)
        +     fc('是否退役军人', vet)
        +     fc('是否两委成员', tw)
        +     fc('身份证号码', displayId, { span2: true, mono: true, copy: true, copyRaw: detailShowPlain ? item.id_card : displayId })
        +     fc('联系电话', displayPhone, { span2: true, mono: true, copy: true, copyRaw: detailShowPlain ? item.phone : displayPhone })
        +   '</div>'
        + '</div>'
        + '<div class="d2-section">'
        +   '<div class="d2-sechead"><span class="d2-sectitle">编组与任职信息</span><span class="d2-sechint">独立作用域 scope = militia（与三委花名册完全隔离）</span></div>'
        +   '<div class="d2-grid">'
        +     fc('序号', item.serial_no, { mono: true })
        +     fc('民兵职务', item.position)
        +     fc('工作单位及职务', unit, { span2: true })
        +   '</div>'
        + '</div>';

    $('#militiaDetailBody').html(html);
    $('#militiaDetailBody [data-copy-val]').on('click', function () {
        copyText($(this).data('copy-val'), $(this).data('copy-lbl'));
    });

    var idx = currentRows.findIndex(function (x) { return x.id === currentDetailId; });
    $('#md2NavPos').text('第 ' + (idx + 1) + ' / ' + currentRows.length + ' 条');
    $('#md2BtnPrev').prop('disabled', idx <= 0);
    $('#md2BtnNext').prop('disabled', idx < 0 || idx >= currentRows.length - 1);
}

function openMilitiaDetail(id) {
    currentDetailId = id;
    detailShowPlain = false;
    renderMilitiaDetail();
    $('#militiaDetailModal').modal('show');
}

function openAddMilitia() {
    $('#militiaModalTitle').text('新增民兵');
    $('#mf_id').val('');
    $('#militiaForm')[0].reset();
    $('#mf_is_current').prop('checked', true);
    $('#militiaFormModal').modal('show');
}

function editMilitia(id) {
    var item = currentRows.find(function (x) { return x.id === id; });
    if (!item) return;
    var ex = item.extra_info || {};
    $('#militiaModalTitle').text('编辑民兵');
    $('#mf_id').val(item.id);
    $('#mf_serial_no').val(item.serial_no || '');
    $('#mf_name').val(item.name || '');
    $('#mf_position').val(item.position || '');
    $('#mf_politics_status').val(item.politics_status || '');
    $('#mf_id_card').val(item.id_card || '');
    $('#mf_phone').val(item.phone || '');
    $('#mf_is_veteran').val(ex['是否为退役军人'] || '否');
    $('#mf_is_two_committee').val(ex['是否为“两委”成员'] || ex['是否为"两委"成员'] || '否');
    $('#mf_work_unit').val(ex['工作单位及职务'] || '');
    $('#mf_is_current').prop('checked', !!item.is_current);
    var $d = $('#militiaDetailModal');
    if ($d.hasClass('show')) {
        $d.one('hidden.bs.modal', function () { $('#militiaFormModal').modal('show'); });
        $d.modal('hide');
    } else {
        $('#militiaFormModal').modal('show');
    }
}

function deleteMilitia(id) {
    if (!confirm('确认删除该民兵记录吗？')) return;
    $.post('/organization/api/delete/' + id, function (res) {
        if (res && res.success) {
            showToast('删除成功', 'success');
            if ($('#militiaDetailModal').hasClass('show')) $('#militiaDetailModal').modal('hide');
            loadMilitia(currentPage);
        } else {
            showToast((res && res.msg) || '删除失败', 'danger');
        }
    });
}

function clearMilitiaAll() {
    if (!confirm('确认清空「普通民兵」全部记录以便重新导入？组织架构三委成员不受影响。')) return;
    fetch('/organization/api/clear-by-type', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ org_type: '普通民兵' })
    }).then(function (r) { return r.json(); }).then(function (res) {
        showToast((res && res.msg) || '已清空普通民兵', (res && res.success) ? 'success' : 'warning');
        if (res && res.success) loadMilitia(1);
    });
}

function exportMilitia() {
    window.location.href = '/organization/api/export?scope=militia&is_current=' + encodeURIComponent($('#militia_search_status').val() || '');
}

$(function () {
    scColToggle.init('#militiaTable', {
        menuHost: '#militiaColHost',
        storageKey: 'militia_col_v2',
        fixed: [0, 1, 9, 10],
        toggleLabel: '列设置',
        countHost: '#militiaColCount',
        countAllVisible: true
    });
    loadMilitia(1);
    $('#militia_search_status').on('change', function () { loadMilitia(1); });
    $('#militia_search_name').on('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); loadMilitia(1); } });

    $('#militiaForm').on('submit', function (e) {
        e.preventDefault();
        $.post('/organization/api/save', $(this).serialize(), function (res) {
            if (res && res.success) {
                $('#militiaFormModal').modal('hide');
                showToast('保存成功', 'success');
                loadMilitia(currentPage);
            } else {
                showToast((res && res.msg) || '保存失败', 'danger');
            }
        });
    });

    var pendingMilitiaFile = null;
    $('#btnMilitiaImportOpen').on('click', function () {
        pendingMilitiaFile = null;
        $('#militiaFileUpload').val('');
        $('#militiaFileName').text('').prop('hidden', true);
        $('#militiaImportResult').hide().text('');
        $('#btnMilitiaImportSubmit').prop('disabled', true);
        $('#militiaImportModal').modal('show');
    });
    $('#militiaDropZone').on('click', function (e) {
        if (e.target && e.target.id === 'militiaFileUpload') return;
        $('#militiaFileUpload').trigger('click');
    }).on('dragover', function (e) {
        e.preventDefault(); $(this).addClass('is-dragover');
    }).on('dragleave', function () {
        $(this).removeClass('is-dragover');
    }).on('drop', function (e) {
        e.preventDefault(); $(this).removeClass('is-dragover');
        var dt = e.originalEvent && e.originalEvent.dataTransfer;
        if (dt && dt.files && dt.files[0]) {
            var inp = document.getElementById('militiaFileUpload');
            if (inp) { inp.files = dt.files; $(inp).trigger('change'); }
        }
    });
    $('#militiaFileUpload').on('change', function () {
        var f = this.files && this.files[0];
        pendingMilitiaFile = f || null;
        if (f) {
            $('#militiaFileName').text('已选择：' + f.name).prop('hidden', false);
            $('#btnMilitiaImportSubmit').prop('disabled', false);
        } else {
            $('#militiaFileName').text('').prop('hidden', true);
            $('#btnMilitiaImportSubmit').prop('disabled', true);
        }
    });
    $('#btnMilitiaImportSubmit').on('click', function () {
        if (!pendingMilitiaFile) return;
        var $btn = $(this).prop('disabled', true).text('导入中...');
        var fd = new FormData();
        fd.append('file', pendingMilitiaFile);
        var curOrgType = ($('#militiaOrgType').val() || '').trim();
        if (curOrgType) fd.append('org_type', curOrgType);
        fetch('/organization/api/import-militia', { method: 'POST', body: fd })
            .then(function (r) { return r.json(); })
            .then(function (res) {
                $btn.prop('disabled', false).text('开始导入');
                showToast((res && res.msg) || '导入完成', (res && res.success) ? 'success' : 'warning');
                if (res && res.success) {
                    $('#militiaImportModal').modal('hide');
                    loadMilitia(1);
                } else {
                    $('#militiaImportResult').show().text((res && res.msg) || '导入失败');
                }
            })
            .catch(function () {
                $btn.prop('disabled', false).text('开始导入');
                showToast('网络异常，导入失败', 'danger');
            });
    });

    $('#md2BtnToggleMask').on('click', function () { detailShowPlain = !detailShowPlain; renderMilitiaDetail(); });
    $('#md2BtnCopySummary').on('click', function () {
        var item = currentRows.find(function (x) { return x.id === currentDetailId; });
        if (!item) return;
        var ph = detailShowPlain ? (item.phone || '-') : maskPhone(item.phone);
        copyText([item.name, '普通民兵', item.position || '-', '电话：' + ph].join('｜'), '民兵摘要');
    });
    $('#md2BtnPrev').on('click', function () {
        var idx = currentRows.findIndex(function (x) { return x.id === currentDetailId; });
        if (idx > 0) { currentDetailId = currentRows[idx - 1].id; renderMilitiaDetail(); }
    });
    $('#md2BtnNext').on('click', function () {
        var idx = currentRows.findIndex(function (x) { return x.id === currentDetailId; });
        if (idx >= 0 && idx < currentRows.length - 1) { currentDetailId = currentRows[idx + 1].id; renderMilitiaDetail(); }
    });
    $('#md2BtnDelete').on('click', function () { if (currentDetailId) deleteMilitia(currentDetailId); });
    $('#md2BtnEdit').on('click', function () { if (currentDetailId) editMilitia(currentDetailId); });
});

window.loadMilitia = loadMilitia;
window.openAddMilitia = openAddMilitia;
window.clearMilitiaAll = clearMilitiaAll;
window.exportMilitia = exportMilitia;
})();
