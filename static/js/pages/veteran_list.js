/* veteran_list.js — 退役军人服务（166 升级：默认 13 建档立卡核心列 + 冻结列 + d2 详情 + 4卡统计条 + 仅2项必填）。 */
(function () {
var cp = 1, ps = 15, tp = 0;

function setSelectVal(sel, val) {
    var $s = $(sel), v = (val == null ? '' : String(val)).trim();
    if (v && $s.find('option').filter(function () { return $(this).val() === v; }).length === 0) {
        $s.append('<option value="' + escAttr(v) + '">' + esc(v) + '</option>');
    }
    $s.val(v);
}

function updateSummary(sum) {
    if (!sum) return;
    $('#vtStatCount').text(sum.total_count != null ? sum.total_count : 0);
    $('#vtStatParty').text(sum.party_count != null ? sum.party_count : 0);
    $('#vtStatYoushu').text((sum.linked_youshu_count || 0) + ' / ' + (sum.total_count || 0));

    var $fi = $('#filterIdentity'), curI = $fi.val();
    var iHtml = '<option value="">身份类别</option>';
    $.each(sum.identity_categories || [], function (_, c) { iHtml += '<option value="' + escAttr(c) + '">' + esc(c) + '</option>'; });
    $fi.html(iHtml);
    if (curI) setSelectVal($fi, curI);

    var $fw = $('#filterWork'), curW = $fw.val();
    var wHtml = '<option value="">工作情况</option>';
    $.each(sum.work_statuses || [], function (_, w) { wHtml += '<option value="' + escAttr(w) + '">' + esc(w) + '</option>'; });
    $fw.html(wHtml);
    if (curW) setSelectVal($fw, curW);
}

// ─── Load List ────────────────────────────────────────────────────────
function load(p) {
    cp = p;
    $('#tableBody').html('<tr><td colspan="30" class="text-center py-4" style="color:var(--c-muted)">加载中...</td></tr>');
    var q = $('#searchForm').serializeArray();
    q.push({name:'page',value:p},{name:'limit',value:ps});
    $.get('/veteran/api/list', q, function(r) {
        if (!r.success || !r.data) return;
        var d = r.data, items = d.data || [];
        updateSummary(d.summary);
        tp = d.pages || 0;
        var h = '';
        if (!items.length) {
            h = '<tr><td colspan="30" class="text-center py-4" style="color:var(--c-muted)">暂无数据</td></tr>';
        } else {
            for (var i = 0; i < items.length; i++) {
                var x = items[i];
                var ysBadge = x.has_youshu
                    ? '<span class="sc-badge sc-badge--warning">已享优抚</span>'
                    : '<span class="sc-badge sc-badge--muted">未享优抚</span>';
                h += '<tr data-id="' + x.id + '" style="cursor:pointer">' +
                    '<td class="vt-fl-0">' + (x.serial_no || '') + '</td>' +
                    '<td class="vt-fl-1"><strong>' + esc(x.name) + '</strong></td>' +
                    '<td class="vt-fl-2">' + esc(x.id_card) + '</td>' +
                    '<td>' + esc(x.gender) + '</td>' +
                    '<td>' + esc(x.nation) + '</td>' +
                    '<td>' + esc(x.birth_date || '') + '</td>' +
                    '<td>' + esc(x.politics_status) + '</td>' +
                    '<td>' + scPhone.cell(x.phone) + '</td>' +
                    '<td>' + esc(x.work_status || '') + '</td>' +
                    '<td>' + esc(x.identity_category || '') + '</td>' +
                    '<td>' + esc(x.registered_residence) + '</td>' +
                    '<td>' + esc(x.grid) + '</td>' +
                    '<td>' + esc(x.home_address) + '</td>' +
                    '<td>' + esc(x.education) + '</td>' +
                    '<td>' + esc(x.relative_name) + '</td>' +
                    '<td>' + scPhone.cell(x.relative_phone) + '</td>' +
                    '<td>' + esc(x.enlist_date) + '</td>' +
                    '<td>' + esc(x.discharge_date) + '</td>' +
                    '<td>' + (x.service_years != null ? x.service_years : '') + '</td>' +
                    '<td>' + esc(x.service_unit) + '</td>' +
                    '<td>' + esc(x.service_branch) + '</td>' +
                    '<td>' + esc(x.service_rank) + '</td>' +
                    '<td>' + esc(x.discharge_cert_no) + '</td>' +
                    '<td>' + esc(x.household_reg_type) + '</td>' +
                    '<td>' + esc(x.placement_status) + '</td>' +
                    '<td>' + esc(x.retire_category || '') + '</td>' +
                    '<td>' + (x.key_group_category ? esc(x.key_group_category) : '') + '</td>' +
                    '<td>' + esc(x.remark) + '</td>' +
                    '<td class="sc-table__td--center">' + ysBadge + '</td>' +
                    '<td><div class="sc-row-actions">' +
                    '<button type="button" class="sc-btn sc-btn--text is-danger btn-del" data-id="' + x.id + '" data-name="' + escAttr(x.name) + '" title="删除"><i class="bi bi-trash"></i></button>' +
                    '</div></td></tr>';
            }
        }
        $('#tableBody').html(h);
        $('#tableBody tr[data-id]').on('click', function () { showDetail($(this).data('id')); });
        $('.btn-del').on('click', function(e) {
            e.stopPropagation();
            var id = $(this).data('id'), name = $(this).data('name');
            if (!confirm('确定要删除退伍军人【' + name + '】的档案吗？\n此操作不可恢复！')) return;
            $.post('/veteran/api/delete/' + id, function(r2) {
                if (r2.success) { showToast(r2.msg, 'success'); load(cp); }
                else showToast(r2.msg, 'danger');
            });
        });
        renderPagination('#pagination', tp, cp, load);
        $('#pageStat').text('共 ' + (d.total || 0) + ' 条 · 每页 ' + ps + ' 条');
    });
}

// ─── Resident Auto-fill ──────────────────────────────────────────────
var nameTimer = null;
$('#fName').on('input', function() {
    clearTimeout(nameTimer);
    var val = $(this).val().trim();
    if (val.length < 1) { $('#nameSuggest').hide(); return; }
    nameTimer = setTimeout(function() {
        $.get('/veteran/api/lookup', {name: val}, function(r) {
            if (!r.success || !r.data || !r.data.length) { $('#nameSuggest').hide(); return; }
            var html = '';
            $.each(r.data, function(i, item) {
                html += '<button type="button" class="list-group-item list-group-item-action py-1 small" ' +
                    'data-name="' + escAttr(item.name) + '" data-id-card="' + escAttr(item.id_card) + '" ' +
                    'data-gender="' + escAttr(item.gender) + '" data-nation="' + escAttr(item.nation) + '" ' +
                    'data-phone="' + escAttr(item.phone) + '" data-address="' + escAttr(item.address) + '" ' +
                    'data-grid="' + escAttr(item.grid || '') + '">' +
                    esc(item.name) + ' ' + esc(item.id_card) + ' ' + esc(item.gender) + ' ' + esc(item.nation) +
                    '</button>';
            });
            $('#nameSuggest').html(html).show();
            $('#nameSuggest button').on('click', function() {
                $('#fName').val($(this).data('name'));
                fillFromResident($(this).data());
                $('#nameSuggest').hide();
            });
        });
    }, 300);
});
$(document).off('click.vetDoc').on('click.vetDoc', function(e) {
    if (!$(e.target).closest('#fName, #nameSuggest').length) $('#nameSuggest').hide();
});

function fillFromResident(data) {
    if (data.idCard && String(data.idCard).indexOf('*') < 0) {
        $('#fIdCard').val(data.idCard);
        autoFillIdCard(data.idCard);
    }
    if (data.gender) setSelectVal('#fGender', data.gender);
    if (data.nation) setSelectVal('#fNation', data.nation);
    if (data.phone && String(data.phone).indexOf('*') < 0) $('#fPhone').val(data.phone);
    if (data.grid) setSelectVal('#fGrid', data.grid);
    if (data.address) {
        $('#fRegisteredResidence').val(data.address);
        $('#fHomeAddress').val(data.address);
    }
    $('#saveForm select.cs-native').trigger('refresh.cs');
}

$('#fIdCard').on('input', function() { autoFillIdCard($(this).val()); });
function autoFillIdCard(val) {
    val = (val || '').trim();
    if (val.length === 18) {
        var genderDigit = parseInt(val.charAt(16), 10);
        if (!isNaN(genderDigit)) $('#fGender').val(genderDigit % 2 === 1 ? '男' : '女');
        if (!$('#fBirthDate').val() && /^\d{8}$/.test(val.slice(6, 14))) {
            $('#fBirthDate').val(val.slice(6, 10) + '-' + val.slice(10, 12) + '-' + val.slice(12, 14));
        }
    }
}

function calcServiceYears() {
    var enlist = $('#fEnlistDate').val();
    var disch = $('#fDischargeDate').val();
    if (enlist && disch) {
        var e = new Date(enlist + '-01');
        var d = new Date(disch + '-01');
        var years = d.getFullYear() - e.getFullYear();
        if (d.getMonth() < e.getMonth()) years--;
        if (years < 0) years = 0;
        $('#fServiceYears').val(years).prop('readonly', true);
    } else {
        $('#fServiceYears').val('');
    }
}
$('#fEnlistDate, #fDischargeDate').on('change', calcServiceYears);

function toggleVetExt() {
    var $g = $('#vetExtGrid');
    var show = $g.is(':hidden');
    $g.toggle(show);
    $('#btnToggleVetExt').text(show ? '收起扩展项' : '展开扩展项');
}

// ─── Show Add / Edit ─────────────────────────────────────────────────
function showAdd() {
    $('#saveForm')[0].reset();
    $('#editId').val('');
    $('#formModalTitle').text('新增退伍军人');
    $('#btnSave').html('<i class="bi bi-check-lg"></i> 保存');
    setSelectVal('#fNation', '汉族');
    $('#fServiceYears').prop('readonly', true);
    $('#vetExtGrid').hide();
    $('#btnToggleVetExt').text('展开扩展项');
    $('#saveForm select.cs-native').trigger('refresh.cs');
    $('#formModal').modal('show');
}

function showEdit(id) {
    $.get('/veteran/api/detail/' + id, function(r) {
        if (!r.success) { showToast('加载失败', 'danger'); return; }
        var d = r.data;
        $('#saveForm')[0].reset();
        $('#editId').val(d.id);
        $('#formModalTitle').text('编辑退伍军人');
        $('#btnSave').html('<i class="bi bi-check-lg"></i> 更新');
        $('#fName').val(d.name);
        $('#fIdCard').val(d.id_card);
        setSelectVal('#fGender', d.gender);
        setSelectVal('#fNation', d.nation || '汉族');
        $('#fBirthDate').val(d.birth_date || '');
        setSelectVal('#fPolitics', d.politics_status);
        $('#fPhone').val(d.phone);
        $('#fWorkStatus').val(d.work_status || '');
        $('#fIdentityCategory').val(d.identity_category || '');
        $('#fRegisteredResidence').val(d.registered_residence);
        setSelectVal('#fGrid', d.grid);
        $('#fHomeAddress').val(d.home_address);
        setSelectVal('#fEducation', d.education);
        $('#fRelativeName').val(d.relative_name);
        $('#fRelativePhone').val(d.relative_phone);
        $('#fEnlistDate').val(d.enlist_date);
        $('#fDischargeDate').val(d.discharge_date);
        $('#fServiceYears').val(d.service_years).prop('readonly', true);
        setSelectVal('#fServiceUnit', d.service_unit);
        setSelectVal('#fServiceBranch', d.service_branch);
        setSelectVal('#fServiceRank', d.service_rank);
        $('#fDischargeCertNo').val(d.discharge_cert_no);
        setSelectVal('#fHouseholdReg', d.household_reg_type);
        setSelectVal('select[name="placement_status"]', d.placement_status);
        setSelectVal('#fRetireCategory', d.retire_category || '');
        setSelectVal('#fKeyGroup', d.key_group_category);
        $('textarea[name="remark"]').val(d.remark);
        $('#vetExtGrid').hide();
        $('#btnToggleVetExt').text('展开扩展项');
        $('#saveForm select.cs-native').trigger('refresh.cs');
        $('#formModal').modal('show');
    });
}

$('#saveForm').submit(function(e) {
    e.preventDefault();
    var idCard = $('#fIdCard').val().trim().toUpperCase();
    if (!/^\d{17}[\dX]$/.test(idCard)) { showToast('身份证号码必须为18位', 'danger'); return; }
    var btn = $('#btnSave');
    btn.prop('disabled', true).html('<span class="spinner-border spinner-border-sm"></span> 保存中...');
    $.post('/veteran/api/save', $(this).serialize(), function(r) {
        if (r.success) {
            showToast('保存成功', 'success');
            $('#formModal').modal('hide');
            load(cp);
        } else { showToast(r.msg, 'danger'); }
    }).always(function() {
        btn.prop('disabled', false).html('<i class="bi bi-check-lg"></i> 保存');
    });
});

// ─── Detail (d2-shell 统一只读视图) ───────────────────────────────────
function showDetail(id) {
    $.get('/veteran/api/detail/' + id, function(r) {
        if (!r.success) { showToast('加载失败', 'danger'); return; }
        var d = r.data;
        var idCell = d.id_card
            ? '<span class="d2-mono d2-val--medium" id="d2s-vet-id">' + esc(d.id_card) + '</span>' + d2CopyBtn(d.id_card, '身份证号')
            : '<span class="d2-mute">—</span>';
        d2Render({
            modal: '#detailModal', body: '#detailModalBody', footerSel: '#detailModal',
            name: d.name || '人员档案详情',
            tags: [d.identity_category ? {t: d.identity_category, tone: 'blue'} : null,
                   d.has_youshu ? {t: '已享优抚', tone: 'amber'} : null].filter(Boolean),
            subtitle: '<span>退役军人服务</span><span class="d2-subtitle__sep">|</span><span>村居：' + esc(d.grid || '—') + '</span>',
            kpis: [
                {label: '政治面貌', html: d2ValMedium(d.politics_status || '—')},
                {label: '工作情况', html: d2ValMedium(d.work_status || '—')},
                {label: '跨账优抚', html: d2ValMedium(d.has_youshu ? '已享优抚' : '未享优抚')}
            ],
            risk: null,
            sections: [
                {title: '建档立卡核心 13 字段', rows: [
                    [{label: '姓名', html: d2ValStrong(d.name || '—')},
                     {label: '身份证号码', html: idCell},
                     {label: '性别 / 民族', html: d2ValMedium([d.gender, d.nation].filter(Boolean).join(' / ') || '—')},
                     {label: '出生日期', html: d2ValMedium(d.birth_date || '—')}],
                    [{label: '政治面貌', html: d2ValMedium(d.politics_status || '—')},
                     {label: '联系电话', html: d2ValPhone(d.phone)},
                     {label: '工作情况', html: d2ValMedium(d.work_status || '—')},
                     {label: '身份类别', html: d2ValMedium(d.identity_category || '—')}],
                    [{label: '户籍地', html: d2ValMedium(d.registered_residence || '—')},
                     {label: '村居 / 所在组', html: d2ValMedium(d.grid || '—')},
                     {label: '户籍地详细地址', html: d2ValMedium(d.home_address || '—')},
                     {label: '文化程度', html: d2ValMedium(d.education || '—')}]
                ]},
                {title: '扩展服役与亲属档案', rows: [
                    [{label: '退役类别', html: d2ValMedium(d.retire_category || '—')},
                     {label: '安置情况', html: d2ValMedium(d.placement_status || '—')},
                     {label: '入伍 / 退役年月', html: d2ValMedium([d.enlist_date, d.discharge_date].filter(Boolean).join(' ~ ') || '—')},
                     {label: '服役年限', html: d2ValMedium(d.service_years != null ? d.service_years + '年' : '—')}],
                    [{label: '原服役部队', html: d2ValMedium(d.service_unit || '—')},
                     {label: '原服役兵种', html: d2ValMedium(d.service_branch || '—')},
                     {label: '职务 / 军衔', html: d2ValMedium(d.service_rank || '—')},
                     {label: '退伍证件编号', html: d2ValMedium(d.discharge_cert_no || '—')}],
                    [{label: '主要亲属', html: d2ValMedium([d.relative_name, d.relative_phone].filter(Boolean).join(' / ') || '—')},
                     {label: '户籍性质', html: d2ValMedium(d.household_reg_type || '—')},
                     {label: '重点群体类别', html: d2ValMedium(d.key_group_category || '—')},
                     {label: '备注', html: d2ValMedium(d.remark || '—')}]
                ]}
            ],
            sensitive: d.id_card ? [{id: 'd2s-vet-id', raw: d.id_card, masked: d2MaskIdCard(d.id_card)}] : []
        });
        $('#vetDetailBtns').html(
            '<button type="button" class="d2-btn d2-btn--primary" onclick="$(\'#detailModal\').modal(\'hide\');showEdit(' + d.id + ')"><i class="bi bi-pencil"></i> 编辑资料</button>' +
            '<button type="button" class="d2-btn d2-btn--danger" id="vetDetailDelBtn"><i class="bi bi-trash"></i> 删除</button>' +
            '<button type="button" class="d2-btn d2-btn--ghost" data-bs-dismiss="modal">关闭</button>');
        $('#vetDetailDelBtn').off('click').on('click', function () {
            if (!confirm('确定删除【' + d.name + '】的档案吗？\n此操作不可恢复！')) return;
            $.post('/veteran/api/delete/' + d.id, function (r2) {
                if (r2.success) { showToast(r2.msg, 'success'); $('#detailModal').modal('hide'); load(cp); }
                else showToast(r2.msg, 'danger');
            });
        });
        $('#detailModal').modal('show');
    });
}

// ─── Import & Clear ───────────────────────────────────────────────────
function showImport() { $('#importModal').modal('show'); }

function clearVeteranAll() {
    if (!confirm('确定清空全部退役军人档案以便重新导入？此操作不可撤销！')) return;
    $.post('/veteran/api/clear', function (r) {
        if (r.success) { showToast(r.msg || '已清空', 'success'); load(1); }
        else showToast((r && r.msg) || '清空失败', 'danger');
    });
}

$('#btnImport').on('click', function() {
    var file = $('#importFile')[0].files[0];
    if (!file) { showToast('请选择文件', 'warning'); return; }
    var btn = $(this);
    btn.prop('disabled', true).html('<span class="spinner-border spinner-border-sm"></span> 导入中...');
    var fd = new FormData();
    fd.append('file', file);
    fd.append('mode', $('input[name="importMode"]:checked').val() || 'append');
    $('#veteranImpResult').empty();
    $.ajax({
        url: '/veteran/api/import',
        type: 'POST',
        data: fd,
        processData: false,
        contentType: false,
        success: function(r) {
            var hasErr = !r.success || (r.data && r.data.errors && r.data.errors.length > 0);
            // 185：源表带筛选隐藏行时后端回 data.notes，弹窗停留展示提示（否则一成功就关，经办人看不到）
            var notes = (r.data && r.data.notes) || [];
            showToast(String(r.msg || (r.success ? '导入成功' : '导入失败')).replace(/<br\s*\/?>/gi, ' '),
                      r.success ? 'success' : 'danger');
            if (hasErr || notes.length) {
                // 回执按 <br> 分行后逐行转义再拼：文件里的姓名等内容不得当 HTML 执行
                var lines = String(r.msg || '导入存在失败行，请核对表头后重试').split(/<br\s*\/?>/i)
                    .map(function (s) { return $('<div>').text(s).html(); });
                $('#veteranImpResult').html('<div class="alert alert-' + (hasErr ? 'danger' : 'warning') + ' py-2 px-3 mb-0">' + lines.join('<br>') + '</div>');
                load(1);
            } else {
                $('#importModal').modal('hide');
                load(1);
            }
        },
        error: function(xhr) {
            var msg = (xhr && xhr.responseJSON && xhr.responseJSON.msg) ? xhr.responseJSON.msg : '导入请求失败';
            $('#veteranImpResult').html('<div class="alert alert-danger py-2 px-3 mb-0">' + $('<div>').text(msg).html() + '</div>');
            xhr.__handled = true;   // 已就地提示，跳过全局兜底 toast（避免再弹「请检查网络」）
            showToast(msg, 'danger');
        }
    }).always(function() {
        btn.prop('disabled', false).html('<i class="bi bi-upload"></i> 开始导入');
    });
});

// ─── Search & Export ──────────────────────────────────────────────────
$('#searchForm').on('submit', function(e) { e.preventDefault(); updateExportLink(); load(1); });
var qTimer = null;
$('#q').on('input', function() {
    clearTimeout(qTimer);
    qTimer = setTimeout(function() { updateExportLink(); load(1); }, 300);
});
$('#filterIdentity, #filterWork, #filterKeyGroup, #vRetireCategory').on('change', function() {
    updateExportLink();
    load(1);
});

function updateExportLink() {
    var params = $('#searchForm').serialize();
    $('#exportBtn').attr('href', '/veteran/api/export?' + params);
}
function resetSearch() {
    $('#searchForm')[0].reset();
    updateExportLink();
    load(1);
}

// ─── Init ─────────────────────────────────────────────────────────────
$(function() {
    loadDict('原服役兵种', 'select[name="service_branch"]', false);
    loadDict('安置情况', 'select[name="placement_status"]', false);
    loadDict('退役重点群体', '#fKeyGroup', true);
    loadDict('退役重点群体', '#filterKeyGroup', true);
    loadDict('户籍性质', 'select[name="household_reg_type"]', false);
    loadDict('所在组', '#fGrid', false);
    loadVeteranServiceDicts();
    dictSelect('退役类别', '#fRetireCategory', '请选择');
    dictSelect('退役类别', '#vRetireCategory', '退役类别');
    updateExportLink();
    // 166：默认展示建档立卡 13 核心列 + 跨账身份 + 操作，15 个历史扩展列默认折叠在列选择器
    scColToggle.init('#dataTable', {
        menuHost: '#veteranColHost',
        storageKey: 'veteran_col_hidden_v2',
        fixed: [0, 1, 2, 28, 29],
        toggleLabel: '列选择',
        countHost: '#veteranColCount',
        countSuffix: ' · 横向滚动查看全部',
        countAllVisible: true,
        defaultHidden: [13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27]
    });
    load(1);
});

function loadVeteranServiceDicts() {
    loadDict('\u539f\u670d\u5f79\u90e8\u961f', '#fServiceUnit', false);
    loadDict('\u539f\u670d\u5f79\u804c\u52a1/\u519b\u8854', '#fServiceRank', false);
}

function loadDict(dictName, selector, keepFirst) {
    dictStore.ready(function() {
        var sel = $(selector);
        if (keepFirst) {
            var firstVal = sel.find('option:first').val();
            var firstText = sel.find('option:first').text();
            sel.empty().append('<option value="' + firstVal + '">' + firstText + '</option>');
        } else {
            sel.empty();
        }
        $.each(dictStore.items(dictName), function(i, item) {
            sel.append('<option value="' + escAttr(item.value) + '">' + esc(item.label) + '</option>');
        });
    });
}

if (window.SC && window.SC.exportPageGlobals) {
    window.SC.exportPageGlobals({ showImport: showImport, showAdd: showAdd, resetSearch: resetSearch, showDetail: showDetail, showEdit: showEdit, load: load, clearVeteranAll: clearVeteranAll, toggleVetExt: toggleVetExt });
}
})();

$(function () {
    wireImportDropzone({
        fileSel: '#importFile', dropSel: '#veteranImpDrop', stagedSel: '#veteranImpStaged',
        stagedNameSel: '#veteranImpStagedName', stagedMetaSel: '#veteranImpStagedMeta',
        submitBtnSel: '#btnImport', reselectSel: '#veteranImpReselect', removeSel: '#veteranImpRemove',
        modalSel: '#importModal'
    });
});
