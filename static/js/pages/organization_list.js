(function () {
var crud = crudTable({
    endpoint: '/organization/api/list',
    emptyColspan: 11,
    limit: 20,
    columns: [
        {field: '__index'},
        {field: 'org_type', esc: true},
        {field: 'name', esc: true},
        {field: 'position', esc: true},
        {field: 'id_card', esc: true},
        {field: 'phone', esc: true},
        {field: 'politics_status', esc: true},
        {field: 'start_date'},
        {field: 'end_date'},
        {render: function(item) {
            // 062 徽章映射（组件-handoff §2.4）：bg-success→sc-badge--success、bg-secondary→sc-badge--muted
            return item.is_current
                ? '<span class="sc-badge sc-badge--success">现任</span>'
                : '<span class="sc-badge sc-badge--muted">离任</span>';
        }},
        {render: function(item) {
            // 2026-11-17 Master–Detail：行点击开详情后操作列只保留危险动作
            return '<div class="sc-row-actions">'
                 + '<button type="button" class="sc-btn sc-btn--text is-danger" onclick="deleteData(' + item.id + ')">删除</button>'
                 + '</div>';
        }}
    ],
    // 2026-11-17：行点击 → 只读详情弹窗（Master–Detail 全站统一）
    onRowClick: function(item) { openDetail(item.id); },
    onLoaded: function(resp) {
        $('#pageStat').text('共 ' + (resp.total || 0) + ' 条 · 每页 20 条');
        // 151：三重保障之二——api_list 响应顺带回传 org_types，任一时机都能刷新分类
        if (resp && Array.isArray(resp.org_types)) {
            _applyOrgTypes(resp.org_types);
        }
    }
});

function searchData(page) { crud.reload(page); }

function openAddModal() {
    $('#modalTitle').text('新增组织成员');
    $('#editId').val('');
    $('#dataForm')[0].reset();
    $('#f_is_current').prop('checked', true);
    $('#formModal').modal('show');
}

function editData(id) {
    $.getJSON('/organization/api/list', {page: 1, limit: 10000}, function(res) {
        const item = (res.data || []).find(function(d) { return d.id === id; });
        if (!item) return;
        $('#modalTitle').text('编辑组织成员');
        $('#editId').val(item.id);
        $('#f_org_type').val(item.org_type || '');
        $('#f_name').val(item.name || '');
        $('#f_position').val(item.position || '');
        $('#f_id_card').val(item.id_card || '');
        $('#f_phone').val(item.phone || '');
        $('#f_politics_status').val(item.politics_status || '');
        $('#f_start_date').val(item.start_date || '');
        $('#f_end_date').val(item.end_date || '');
        $('#f_is_current').prop('checked', !!item.is_current);
        // 151：详情弹窗在场时先关闭再开编辑弹窗（避免双弹窗叠压）
        var $detail = $('#orgDetailModal');
        if ($detail.hasClass('show')) {
            $detail.one('hidden.bs.modal', function() {
                $('#formModal').modal('show');
            });
            $detail.modal('hide');
        } else {
            $('#formModal').modal('show');
        }
    });
}

// 2026-11-17 Master–Detail：行点击 → 只读详情弹窗（列表响应内含行数据，无需二次请求）
function openDetail(id) {
    $.getJSON('/organization/api/list', {page: 1, limit: 10000}, function(res) {
        const item = res.data.find(function(d) { return d.id === id; });
        if (!item) { showToast('记录不存在', 'danger'); return; }
        const rows = [
            ['组织类型', item.org_type], ['姓名', item.name], ['职务', item.position],
            ['身份证号', item.id_card], ['联系电话', item.phone], ['政治面貌', item.politics_status],
            ['任职开始', item.start_date], ['任职结束', item.end_date],
            ['是否现任', item.is_current ? '现任' : '离任']
        ];
        let html = window.SC.renderDetailCards(rows);
        if (item.extra_info && Object.keys(item.extra_info).length) {
            // 151：扩展信息改为独立 02 卡片（sc-d3 体系，不再复用 01 基本信息卡头重复标题）
            var extraKeys = Object.keys(item.extra_info);
            var extraGrid = '<div class="sc-d3-grid4">';
            extraKeys.forEach(function(k) {
                var v = item.extra_info[k];
                var empty = v === null || v === undefined || v === '';
                extraGrid += '<div class="sc-d3-field"><span class="sc-d3-label">' + esc(k) + '</span>'
                           + '<span class="sc-d3-val' + (empty ? ' sc-d3-val--empty' : '') + '">' + esc(empty ? '未填写' : v) + '</span></div>';
            });
            extraGrid += '</div>';
            html += '<div class="sc-d3-wrap" style="margin-top:12px"><section class="sc-d3-card">'
                  + '<div class="sc-d3-card__head"><div class="sc-d3-card__title">'
                  + '<span class="sc-d3-bar sc-d3-bar--2"></span><span class="sc-d3-idx sc-d3-idx--2">02</span>'
                  + '<h4 class="sc-d3-card__name">扩展信息（来自花名册原表）</h4></div>'
                  + '<span class="sc-d3-card__count">共 ' + extraKeys.length + ' 项字段</span></div>'
                  + extraGrid + '</section></div>';
        }
        $('#orgDetailBody').html(html);
        $('#orgDetailTitle').text((item.name || '组织成员') + ' · 详情');
        var srcBtn = item.source_table_code
            ? '<a class="sc-btn sc-btn--secondary" href="/dynatable/t/' + encodeURIComponent(item.source_table_code) + '"><i class="bi bi-table"></i> 查看原花名册</a>'
            : '';
        $('#orgDetailBtns').html(
            '<button type="button" class="sc-btn sc-btn--secondary" data-bs-dismiss="modal">关闭</button>' +
            srcBtn +
            '<button type="button" class="sc-btn sc-btn--primary" onclick="editData(' + item.id + ')"><i class="bi bi-pencil"></i> 编辑</button>');
        $('#orgDetailModal').modal('show');
    });
}

function deleteData(id) {
    if (!confirm('确认删除该记录吗？')) return;
    $.post('/organization/api/delete/' + id, function(res) {
        if (res.success) {
            showToast('删除成功', 'success');
            searchData();
        } else {
            showToast(res.msg, 'danger');
        }
    });
}

$('#dataForm').submit(function(e) {
    e.preventDefault();
    $.post('/organization/api/save', $(this).serialize(), function(res) {
        if (res.success) {
            $('#formModal').modal('hide');
            showToast('保存成功', 'success');
            searchData();
        } else {
            showToast(res.msg, 'danger');
        }
    });
});

function exportData() {
    const params = $.param({
        org_type: $('[name="org_type"]').val(),
        is_current: $('[name="is_current"]').val(),
    });
    window.location.href = '/organization/api/export?' + params;
}

function syncFromSofttables() {
    var $btn = $('#btnSyncFromSofttables');
    if ($btn.prop('disabled')) return;
    $btn.prop('disabled', true);
    $.post('/organization/api/sync-from-softtables', function(res) {
        if (res && res.success) {
            showToast(res.msg || '同步完成', 'success');
            if (res.data && typeof res.data.total === 'number') {
                $('#orgHeadMeta').text('共 ' + res.data.total + ' 人 · 现任 ' + (res.data.current || 0) + ' 人');
            }
            searchData(1);
        } else {
            showToast((res && res.msg) || '同步失败', 'danger');
        }
    }).fail(function(xhr) {
        var msg = (xhr.responseJSON && xhr.responseJSON.msg) || '同步请求失败';
        showToast(msg, 'danger');
    }).always(function() {
        $btn.prop('disabled', false);
    });
}

// ─── 148/154：机构分类纯动态（筛选下拉 + datalist 可点选可手填），零静态「机构类型」字典依赖 ───
function _fillSelectOptions($sel, placeholder, items) {
    if (!$sel || !$sel.length) return;
    var oldVal = $sel.val() || '';
    var html = '<option value="">' + esc(placeholder) + '</option>';
    $.each(items || [], function(_, val) {
        html += '<option value="' + escAttr(val) + '">' + esc(val) + '</option>';
    });
    $sel.html(html);
    if (oldVal && (items || []).indexOf(oldVal) >= 0) {
        $sel.val(oldVal);
    } else {
        $sel.val('');
    }
    $sel.trigger('refresh.cs');
}

function _fillDatalist($dl, items) {
    var html = '';
    $.each(items || [], function(_, val) {
        html += '<option value="' + escAttr(val) + '"></option>';
    });
    $dl.html(html);
}

// 151：三重保障之三——SSR(api)/api_list/接口刷新三路归一去抖，失败不清空已有选项
var _lastOrgTypesKey = null;
function _applyOrgTypes(types) {
    var list = Array.isArray(types) ? types : [];
    var key = list.join('\u0001');
    if (key === _lastOrgTypesKey && $('#search_org_type option').length > 1) return;
    _lastOrgTypesKey = key;
    _fillSelectOptions($('#search_org_type'), '全部机构', list);
    _fillDatalist($('#orgTypeDatalist'), list);
}

function loadOrgTypes(cb) {
    $.ajax({ url: '/organization/api/org-types', type: 'GET', cache: false })
        .done(function(res) {
            if (res && res.success && res.data && Array.isArray(res.data.types)) {
                _applyOrgTypes(res.data.types);
            }
            if (cb) cb();
        })
        .fail(function() {
            if (cb) cb();
        });
}

// 151：职务/政治面貌改 datalist 组合框——已同步值（如 2组居民代表、党员）不再被旧下拉失配
function _fillDictDatalist(category, selector) {
    if (typeof dictStore === 'undefined' || !dictStore.ready) return;
    dictStore.ready(function() {
        var items = (dictStore.items(category) || []).map(function(it) { return it.value || it.label || ''; }).filter(Boolean);
        _fillDatalist($(selector), items);
    });
}

$(function() {
    // Load dictionary & dynamic org-type options
    loadOrgTypes();
    _fillDictDatalist('组织职务', '#orgPositionDatalist');
    _fillDictDatalist('\u653f\u6cbb\u9762\u8c8c', '#orgPoliticsDatalist');
    // 151：选完即筛（054-C 自研下拉 change 后自动 reload，log_list/import_batches 先例），
    // 免去「选完分类还需手点查询」——主理人报「点击筛选没有筛出来」的体验缺口一并补齐。
    $('#searchForm select, #searchForm input').on('change', function () { searchData(1); });
    $('#orgMilitiaUpload').on('change', function () {
        var f = this.files && this.files[0];
        if (!f) return;
        var fd = new FormData();
        fd.append('file', f);
        fd.append('org_type', '普通民兵');
        this.value = '';
        fetch('/organization/api/import-militia', { method: 'POST', body: fd })
            .then(function (r) { return r.json(); })
            .then(function (res) {
                showToast((res && res.msg) || (res && res.success ? '导入成功' : '导入失败'),
                    (res && res.success) ? 'success' : 'warning');
                if (res && res.success) {
                    loadOrgTypes(function () {
                        $('#search_org_type').val('普通民兵');
                        searchData(1);
                    });
                }
            })
            .catch(function () { showToast('网络异常，导入失败', 'danger'); });
    });
    searchData();
});

function clearMilitiaMembers() {
    if (!window.confirm('确认清空「普通民兵」分类下的全部成员以便重新导入？')) return;
    fetch('/organization/api/clear-by-type', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ org_type: '普通民兵' })
    }).then(function (r) { return r.json(); }).then(function (res) {
        showToast((res && res.msg) || '已清空普通民兵', (res && res.success) ? 'success' : 'warning');
        if (res && res.success) { loadOrgTypes(); searchData(1); }
    }).catch(function () { showToast('网络异常，清空失败', 'danger'); });
}

// ── 024 IIFE 导出：SPA 每次进页在本作用域重放，仅以下符号对内联事件/外部全局可见 ──
window.clearMilitiaMembers = clearMilitiaMembers;
window.deleteData = deleteData;
window.syncFromSofttables = syncFromSofttables;
window.editData = editData;
window.exportData = exportData;
window.openAddModal = openAddModal;
window.searchData = searchData;
})();
