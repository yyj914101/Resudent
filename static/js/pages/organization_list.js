(function () {
// ── 148/151/154 回归补回（180 重写遗失）：动态选项/datalist 填充 helper ──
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

function _fillDictDatalist(category, selector) {
    if (typeof dictStore === 'undefined' || !dictStore.ready) return;
    dictStore.ready(function() {
        var items = (dictStore.items(category) || []).map(function(it) { return it.value || it.label || ''; }).filter(Boolean);
        _fillDatalist($(selector), items);
    });
}

var SUBTAB_DEFS = [
    { key: 'ALL', label: '全部机构', group: '5表合一', hint: '统一物理列视图' },
    { key: '党委成员', label: '党委成员', group: 'A组', hint: '含入党时间、职位、分工', sheet: '党委成员花名册' },
    { key: '居委成员', label: '居委成员', group: 'A组', hint: '含序号、职位、分工', sheet: '居委成员花名册' },
    { key: '居务监督委员会', label: '居务监督委员会', group: 'B组', hint: '含所在小组、政治面貌、职务', sheet: '石垭社区居务监督委员会成员花名册' },
    { key: '居民小组长', label: '居民小组长', group: 'B组', hint: '含所在小组、政治面貌', sheet: '居民小组长花名册' },
    { key: '居民代表', label: '居民代表', group: 'B组', hint: '含所在小组、政治面貌、备注', sheet: '居民代表花名册' }
];

var activeOrgType = 'ALL';
var orgCounts = window.__ORG_INIT_COUNTS__ || {};
var currentRows = [];
var currentPage = 1;
var currentDetailId = null;
var detailShowPlain = false;
var pendingRosterFile = null;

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
    if (!s || s === '-' || s === '暂无') {
        showToast('当前字段为空，无可复制内容', 'warning');
        return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(s).catch(function () {});
    }
    showToast('已复制' + label + '：' + s, 'success');
}

function getColumnsForType(type) {
    if (type === '党委成员') {
        return [
            ['姓名', 'name', false], ['性别', 'gender', false], ['年龄', 'age', false],
            ['文化', 'education', false], ['入党时间', 'join_party_date', true],
            ['职位', 'position', false], ['分工', 'division', false],
            ['身份证号码', 'id_card', true, true], ['电话号码', 'phone', true, true]
        ];
    }
    if (type === '居委成员') {
        return [
            ['序号', 'serial_no', true], ['姓名', 'name', false], ['性别', 'gender', false],
            ['年龄', 'age', false], ['文化', 'education', false], ['职位', 'position', false],
            ['分工', 'division', false], ['身份证号码', 'id_card', true, true], ['电话号码', 'phone', true, true]
        ];
    }
    if (type === '居务监督委员会') {
        return [
            ['序号', 'serial_no', true], ['姓名', 'name', false], ['所在小组', 'village_group', false],
            ['性别', 'gender', false], ['年龄', 'age', false], ['文化程度', 'education', false],
            ['政治面貌', 'politics_status', false], ['职务', 'position', false],
            ['身份证号码', 'id_card', true, true], ['联系电话', 'phone', true, true]
        ];
    }
    if (type === '居民小组长') {
        return [
            ['序号', 'serial_no', true], ['姓名', 'name', false], ['所在小组', 'village_group', false],
            ['性别', 'gender', false], ['年龄', 'age', false], ['文化程度', 'education', false],
            ['政治面貌', 'politics_status', false], ['身份证号码', 'id_card', true, true], ['联系电话', 'phone', true, true]
        ];
    }
    if (type === '居民代表') {
        return [
            ['序号', 'serial_no', true], ['姓名', 'name', false], ['所在小组', 'village_group', false],
            ['性别', 'gender', false], ['年龄', 'age', false], ['文化程度', 'education', false],
            ['政治面貌', 'politics_status', false], ['身份证号码', 'id_card', true, true],
            ['联系电话', 'phone', true, true], ['备注', 'remark', false]
        ];
    }
    return [
        ['机构分类', 'org_type', false], ['姓名', 'name', false], ['性别', 'gender', false],
        ['年龄', 'age', false], ['文化程度', 'education', false], ['职务/职位', 'position', false],
        ['所在小组', 'village_group', false], ['政治面貌', 'politics_status', false],
        ['分工', 'division', false], ['身份证号码', 'id_card', true, true], ['联系电话', 'phone', true, true]
    ];
}

function renderSubtabs() {
    var html = SUBTAB_DEFS.map(function (c) {
        var cnt = (c.key === 'ALL') ? (orgCounts.ALL || 0) : (orgCounts[c.key] || 0);
        return '<button type="button" class="org-subtab ' + (activeOrgType === c.key ? 'is-active' : '') + '" data-org="' + escAttr(c.key) + '">'
            + '<div class="org-subtab__top">'
            + '<span class="org-subtab__label">' + esc(c.label) + '</span>'
            + '<span class="org-subtab__group">' + esc(c.group) + '</span>'
            + '</div>'
            + '<div class="org-subtab__num">' + cnt + '<span class="org-subtab__unit">人</span></div>'
            + '<div class="org-subtab__hint">' + esc(c.hint) + '</div>'
            + '</button>';
    }).join('');
    $('#orgSubtabs').html(html);
    $('#orgSubtabs .org-subtab').on('click', function () {
        activeOrgType = $(this).data('org');
        $('#search_org_type').val(activeOrgType === 'ALL' ? '' : activeOrgType);
        renderSubtabs();
        searchData(1);
    });
}

function renderTable(rows, total, page, pages) {
    currentRows = rows || [];
    var cols = getColumnsForType(activeOrgType);
    var tipMap = {
        ALL: '当前视图：全部机构统一物理列；切换上方机构分栏卡自动切换 A / B 组专属业务列，点击任意行查看详情。',
        '党委成员': 'A 组专属列：按《党委成员花名册》原样展示（含入党时间、职位、分工，自动隐藏所在小组空列）。',
        '居委成员': 'A 组专属列：按《居委成员花名册》原样展示（含序号、职位、分工，自动隐藏入党时间/所在小组空列）。',
        '居务监督委员会': 'B 组专属列：按《石垭社区居务监督委员会成员花名册》原样展示（含所在小组、政治面貌、职务）。',
        '居民小组长': 'B 组专属列：按《居民小组长花名册》原样展示（含所在小组、政治面貌）。',
        '居民代表': 'B 组专属列：按《居民代表花名册》原样展示（含所在小组、政治面貌、备注）。'
    };
    $('#orgSchemaTip').html('<span>' + esc(tipMap[activeOrgType] || tipMap.ALL) + '</span>');

    var theadHtml = '<tr>' + cols.map(function (c) {
        return '<th class="sc-table__th">' + esc(c[0]) + '</th>';
    }).join('') + '<th class="sc-table__th" style="width:72px">状态</th><th class="sc-table__th" style="width:104px">操作</th></tr>';
    $('#orgThead').html(theadHtml);
    initOrgColToggle();

    if (!currentRows.length) {
        $('#tableBody').html('<tr><td colspan="' + (cols.length + 2) + '" class="text-center text-muted" style="padding:32px">当前分类暂无记录，可点击「批量导入三委花名册」或「新增成员」</td></tr>');
    } else {
        var tbodyHtml = currentRows.map(function (r) {
            var tds = cols.map(function (c) {
                var key = c[1], isMono = c[2], isMask = c[3];
                var val = r[key] || '';
                if (key === 'org_type') {
                    return '<td><span class="sc-badge sc-badge--info">' + esc(val) + '</span></td>';
                }
                if (isMask) {
                    var plainDisplay = !!(document.body && document.body.getAttribute('data-plain-display') === '1');
                    if (key === 'phone' && window.scPhone) {
                        return '<td class="' + (isMono ? 'org-mono' : '') + '">' + window.scPhone.cell(val, { mask: !plainDisplay, empty: '-' }) + '</td>';
                    }
                    if (!plainDisplay) {
                        val = (key === 'id_card') ? maskId(val) : maskPhone(val);
                    }
                }
                if (key === 'name') {
                    return '<td><strong>' + esc(val || '-') + '</strong></td>';
                }
                if (key === 'division') {
                    return '<td class="org-col-division" title="' + escAttr(val || '') + '">' + esc(val || '-') + '</td>';
                }
                return '<td class="' + (isMono ? 'org-mono' : '') + '">' + esc(val || '-') + '</td>';
            }).join('');
            var stBadge = r.is_current
                ? '<span class="sc-badge sc-badge--success">现任</span>'
                : '<span class="sc-badge sc-badge--muted">离任</span>';
            return '<tr data-id="' + r.id + '" style="cursor:pointer">' + tds
                + '<td>' + stBadge + '</td>'
                + '<td><div class="sc-row-actions">'
                + '<button type="button" class="sc-btn sc-btn--text" data-edit="' + r.id + '">编辑</button>'
                + '<button type="button" class="sc-btn sc-btn--text is-danger" data-del="' + r.id + '">删除</button>'
                + '</div></td></tr>';
        }).join('');
        $('#tableBody').html(tbodyHtml);

        $('#tableBody tr[data-id]').on('click', function () {
            openDetail(Number($(this).data('id')));
        });
        $('#tableBody [data-edit]').on('click', function (e) {
            e.stopPropagation();
            editData(Number($(this).data('edit')));
        });
        $('#tableBody [data-del]').on('click', function (e) {
            e.stopPropagation();
            deleteData(Number($(this).data('del')));
        });
    }

    $('#pageStat').text('共 ' + (total || 0) + ' 条 · 第 ' + (page || 1) + ' / ' + Math.max(1, pages || 1) + ' 页');
    renderPager('#pagination', page || 1, pages || 1, function (p) { searchData(p); });
}

// Patch 188A：组织架构表头由 JS 动态渲染（#orgThead 空骨架），切换机构分栏后列 schema 变化，
// 需按「当前表头签名」重新 init，才能让列设置的分组/显隐/排序随表头迭代自动失效重算。
var orgColSig = '';
function initOrgColToggle() {
    if (typeof scColToggle === 'undefined' || !scColToggle.init) return;
    var $ths = $('#dataTable').find('thead tr').last().find('th');
    if (!$ths.length) return;
    var sig = activeOrgType + '|' + $ths.map(function () { return $(this).text().trim(); }).get().join('|');
    if (sig === orgColSig) return;
    orgColSig = sig;
    var fixed = [0, 1];
    $ths.each(function (i) {
        var label = $(this).text().trim();
        if (label === '状态' || label === '操作') fixed.push(i);
    });
    scColToggle.init('#dataTable', {
        menuHost: '#orgColHost',
        storageKey: 'org_col_' + activeOrgType.replace(/[^a-zA-Z0-9]/g, '_'),
        fixed: fixed,
        toggleLabel: '列设置',
        countHost: '#orgColCount',
        countAllVisible: true
    });
}

function renderPager(sel, page, pages, onPick) {
    if (pages <= 1) { $(sel).html(''); return; }
    var html = '';
    html += '<li><button type="button" class="sc-btn sc-btn--secondary" ' + (page <= 1 ? 'disabled' : '') + ' data-pg="' + (page - 1) + '">上一页</button></li>';
    for (var i = 1; i <= pages; i++) {
        if (i === 1 || i === pages || Math.abs(i - page) <= 2) {
            html += '<li><button type="button" class="sc-btn ' + (i === page ? 'sc-btn--primary' : 'sc-btn--secondary') + '" data-pg="' + i + '">' + i + '</button></li>';
        }
    }
    html += '<li><button type="button" class="sc-btn sc-btn--secondary" ' + (page >= pages ? 'disabled' : '') + ' data-pg="' + (page + 1) + '">下一页</button></li>';
    $(sel).html(html);
    $(sel + ' [data-pg]').on('click', function () {
        var p = Number($(this).data('pg'));
        if (p >= 1 && p <= pages && p !== page) onPick(p);
    });
}

function searchData(page) {
    currentPage = page || 1;
    var params = {
        scope: 'org',
        page: currentPage,
        limit: 15,
        org_type: activeOrgType === 'ALL' ? '' : activeOrgType,
        is_current: $('#search_is_current').val() || '',
        name: $('#search_name').val().trim()
    };
    $.getJSON('/organization/api/list', params, function (res) {
        if (!res || !res.success) return;
        if (res.counts) {
            orgCounts = res.counts;
            renderSubtabs();
            $('#orgHeadMeta').text('共 ' + (orgCounts.ALL || 0) + ' 人（独立台账 · 与民兵台账分开维护）');
        }
        renderTable(res.data || [], res.total || 0, res.page || 1, res.pages || 1);
    });
}

/* ── 180 重做：d2-shell 宽幅分段式数据行详情页 ── */
function renderDetailContent() {
    var item = currentRows.find(function (x) { return x.id === currentDetailId; });
    if (!item) return;

    var def = SUBTAB_DEFS.find(function (s) { return s.key === item.org_type; });
    var isGroupA = (item.org_type === '党委成员' || item.org_type === '居委成员');
    var displayId = detailShowPlain ? (item.id_card || '-') : maskId(item.id_card);
    var displayPhone = detailShowPlain ? (item.phone || '-') : maskPhone(item.phone);

    var avatarCls = item.org_type === '党委成员' ? 'd2-avatar--party'
        : (item.org_type === '居委成员' ? 'd2-avatar--committee' : 'd2-avatar--groupb');
    $('#d2Avatar').attr('class', 'd2-avatar ' + avatarCls).text((item.name || '?').slice(0, 1));
    $('#d2Name').text(item.name || '-');
    if (item.serial_no) {
        $('#d2Serial').text('#' + item.serial_no).show();
    } else {
        $('#d2Serial').hide();
    }
    $('#d2OrgBadge').text(item.org_type || '组织成员');
    $('#d2GroupBadge').text(def ? (def.group + ' · 专属字段') : '专属台账');
    $('#d2StatusBadge')
        .attr('class', 'sc-badge ' + (item.is_current ? 'sc-badge--success' : 'sc-badge--muted'))
        .text(item.is_current ? '现任' : '离任');
    var roleText = item.position || item.village_group || '成员';
    var sheetLabel = item.source_table_code || (def && def.sheet) || '手工维护';
    $('#d2SubRow').text(roleText + ' · 来源工作表：' + sheetLabel);
    $('#d2BtnToggleMask').text(detailShowPlain ? '恢复脱敏' : '显示明文');

    function fieldCard(k, v, opts) {
        opts = opts || {};
        var cls = ['d2-field', opts.span2 ? 'd2-field--span2' : '', opts.full ? 'd2-field--full' : ''].filter(Boolean).join(' ');
        var rawCopy = opts.copyRaw !== undefined ? opts.copyRaw : v;
        var copyBtn = opts.copy ? '<button type="button" class="d2-copy-btn" data-copy-val="' + escAttr(rawCopy || '') + '" data-copy-lbl="' + escAttr(k) + '">复制</button>' : '';
        var isEmpty = !v || v === '-';
        var vCls = ['d2-v', opts.mono ? 'org-mono' : '', isEmpty ? 'd2-v--muted' : '', opts.highlight ? 'd2-v--highlight' : ''].filter(Boolean).join(' ');
        return '<div class="' + cls + '"><div class="d2-k"><span>' + esc(k) + '</span>' + copyBtn + '</div><div class="' + vCls + '">' + esc(isEmpty ? '暂无' : v) + '</div></div>';
    }

    var orgFields = [fieldCard('机构分类', item.org_type)];
    if (item.org_type === '党委成员') {
        orgFields.push(fieldCard('职位', item.position));
        orgFields.push(fieldCard('入党时间', item.join_party_date, { mono: true }));
        orgFields.push(fieldCard('当前状态', item.is_current ? '现任' : '离任'));
    } else if (item.org_type === '居委成员') {
        orgFields.push(fieldCard('原表序号', item.serial_no, { mono: true }));
        orgFields.push(fieldCard('职位', item.position));
        orgFields.push(fieldCard('当前状态', item.is_current ? '现任' : '离任'));
    } else if (item.org_type === '居务监督委员会') {
        orgFields.push(fieldCard('原表序号', item.serial_no, { mono: true }));
        orgFields.push(fieldCard('职务', item.position));
        orgFields.push(fieldCard('所在小组', item.village_group));
        orgFields.push(fieldCard('政治面貌', item.politics_status));
        orgFields.push(fieldCard('当前状态', item.is_current ? '现任' : '离任'));
    } else {
        orgFields.push(fieldCard('原表序号', item.serial_no, { mono: true }));
        orgFields.push(fieldCard('所在小组', item.village_group));
        orgFields.push(fieldCard('政治面貌', item.politics_status));
        orgFields.push(fieldCard('当前状态', item.is_current ? '现任' : '离任'));
    }
    if (isGroupA) {
        orgFields.push(fieldCard('工作分工', item.division || '暂未填写分工', { full: true, highlight: !!item.division }));
    }

    var bodyHtml = ''
        + '<div class="d2-section">'
        +   '<div class="d2-sechead"><span class="d2-sectitle">基础身份与联系方式</span><span class="d2-sechint">敏感信息加密存储 · ' + (detailShowPlain ? '当前已展开明文' : '默认脱敏展示') + '</span></div>'
        +   '<div class="d2-grid">'
        +     fieldCard('姓名', item.name)
        +     fieldCard('性别', item.gender)
        +     fieldCard('年龄', item.age ? (item.age + ' 岁') : '')
        +     fieldCard('文化程度', item.education)
        +     fieldCard('身份证号码', displayId, { span2: true, mono: true, copy: true, copyRaw: detailShowPlain ? item.id_card : displayId })
        +     fieldCard('联系电话', displayPhone, { span2: true, mono: true, copy: true, copyRaw: detailShowPlain ? item.phone : displayPhone })
        +   '</div>'
        + '</div>'
        + '<div class="d2-section">'
        +   '<div class="d2-sechead"><span class="d2-sectitle">任职与组织归属</span><span class="d2-sechint">' + (isGroupA ? 'A组（领导班子）专属字段视图，自动隐藏无关空字段' : 'B组（监督/小组长/代表）专属字段视图，自动隐藏无关空字段') + '</span></div>'
        +   '<div class="d2-grid">' + orgFields.join('') + '</div>'
        + '</div>'
        + '<div class="d2-section">'
        +   '<div class="d2-sechead"><span class="d2-sectitle">台账来源与备注</span><span class="d2-sechint">本页台账</span></div>'
        +   '<div class="d2-grid">'
        +     fieldCard('对应原表工作表', sheetLabel, { span2: true })
        +     fieldCard('备注说明', item.remark || '暂无备注', { span2: true })
        +   '</div>'
        + '</div>';

    $('#orgDetailBody').html(bodyHtml);
    $('#orgDetailBody [data-copy-val]').on('click', function () {
        copyText($(this).data('copy-val'), $(this).data('copy-lbl'));
    });

    var idx = currentRows.findIndex(function (x) { return x.id === currentDetailId; });
    $('#d2NavPos').text('第 ' + (idx + 1) + ' / ' + currentRows.length + ' 条');
    $('#d2BtnPrev').prop('disabled', idx <= 0);
    $('#d2BtnNext').prop('disabled', idx < 0 || idx >= currentRows.length - 1);
}

function openDetail(id) {
    currentDetailId = id;
    detailShowPlain = false;
    renderDetailContent();
    $('#orgDetailModal').modal('show');
}

function syncFormGroupVisibility() {
    var t = $('#f_org_type').val();
    var isGroupA = (t === '党委成员' || t === '居委成员');
    $('#wrapJoinParty').toggle(t === '党委成员');
    $('#wrapDivision').toggle(isGroupA);
    $('#wrapGroup').toggle(!isGroupA);
    $('#wrapPolitics').toggle(!isGroupA);
}

function openAddModal() {
    $('#modalTitle').text('新增组织成员');
    $('#editId').val('');
    $('#dataForm')[0].reset();
    $('#f_is_current').prop('checked', true);
    if (activeOrgType !== 'ALL') $('#f_org_type').val(activeOrgType);
    syncFormGroupVisibility();
    $('#formModal').modal('show');
}

function editData(id) {
    var item = currentRows.find(function (x) { return x.id === id; });
    if (!item) return;
    $('#modalTitle').text('编辑组织成员');
    $('#editId').val(item.id);
    $('#f_org_type').val(item.org_type || '党委成员');
    $('#f_name').val(item.name || '');
    $('#f_serial_no').val(item.serial_no || '');
    $('#f_gender').val(item.gender || '');
    $('#f_age').val(item.age || '');
    $('#f_education').val(item.education || '');
    $('#f_position').val(item.position || '');
    $('#f_join_party_date').val(item.join_party_date || '');
    $('#f_village_group').val(item.village_group || '');
    $('#f_politics_status').val(item.politics_status || '');
    $('#f_id_card').val(item.id_card || '');
    $('#f_phone').val(item.phone || '');
    $('#f_division').val(item.division || '');
    $('#f_remark').val(item.remark || '');
    $('#f_is_current').prop('checked', !!item.is_current);
    syncFormGroupVisibility();

    var $detail = $('#orgDetailModal');
    if ($detail.hasClass('show')) {
        $detail.one('hidden.bs.modal', function () { $('#formModal').modal('show'); });
        $detail.modal('hide');
    } else {
        $('#formModal').modal('show');
    }
}

function deleteData(id) {
    if (!confirm('确认删除该组织成员记录吗？')) return;
    $.post('/organization/api/delete/' + id, function (res) {
        if (res && res.success) {
            showToast('删除成功', 'success');
            if ($('#orgDetailModal').hasClass('show')) $('#orgDetailModal').modal('hide');
            searchData(currentPage);
        } else {
            showToast((res && res.msg) || '删除失败', 'danger');
        }
    });
}

function clearCurrentOrgScope() {
    var targetType = activeOrgType === 'ALL' ? '__ORG_ALL__' : activeOrgType;
    var label = activeOrgType === 'ALL' ? '全部组织架构成员（不含民兵）' : ('「' + activeOrgType + '」');
    if (!confirm('确认清空 ' + label + ' 吗？民兵管理台账不受影响。')) return;
    fetch('/organization/api/clear-by-type', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ org_type: targetType })
    }).then(function (r) { return r.json(); }).then(function (res) {
        showToast((res && res.msg) || '已清空', (res && res.success) ? 'success' : 'warning');
        if (res && res.success) searchData(1);
    }).catch(function () { showToast('网络异常，清空失败', 'danger'); });
}

function exportData() {
    var params = $.param({
        scope: 'org',
        org_type: activeOrgType === 'ALL' ? '' : activeOrgType,
        is_current: $('#search_is_current').val() || ''
    });
    window.location.href = '/organization/api/export?' + params;
}

function openRosterImportModal() {
    pendingRosterFile = null;
    $('#rosterFileInput').val('');
    $('#rosterFileName').text('').prop('hidden', true);
    $('#rosterSheetWrap').html('<div class="text-muted small">选好 Excel 后会自动列出可导入的工作表</div>');
    $('#btnRunRosterImport').prop('disabled', true);
    $('#rosterImportModal').modal('show');
}

$(function () {
    renderSubtabs();
    syncFormGroupVisibility();
    searchData(1);

    $('#f_org_type').on('change', syncFormGroupVisibility);
    $('#search_is_current').on('change', function () { searchData(1); });
    $('#search_name').on('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); searchData(1); } });

    $('#dataForm').on('submit', function (e) {
        e.preventDefault();
        $.post('/organization/api/save', $(this).serialize(), function (res) {
            if (res && res.success) {
                $('#formModal').modal('hide');
                showToast('保存成功', 'success');
                searchData(currentPage);
            } else {
                showToast((res && res.msg) || '保存失败', 'danger');
            }
        });
    });

    $('#d2BtnToggleMask').on('click', function () {
        detailShowPlain = !detailShowPlain;
        renderDetailContent();
    });
    $('#d2BtnCopySummary').on('click', function () {
        var item = currentRows.find(function (x) { return x.id === currentDetailId; });
        if (!item) return;
        var ph = detailShowPlain ? (item.phone || '-') : maskPhone(item.phone);
        var txt = [item.name, item.org_type, item.position || item.village_group || '-', item.division || item.politics_status || '-', '电话：' + ph].join('｜');
        copyText(txt, '成员摘要');
    });
    $('#d2BtnPrev').on('click', function () {
        var idx = currentRows.findIndex(function (x) { return x.id === currentDetailId; });
        if (idx > 0) { currentDetailId = currentRows[idx - 1].id; renderDetailContent(); }
    });
    $('#d2BtnNext').on('click', function () {
        var idx = currentRows.findIndex(function (x) { return x.id === currentDetailId; });
        if (idx >= 0 && idx < currentRows.length - 1) { currentDetailId = currentRows[idx + 1].id; renderDetailContent(); }
    });
    $('#d2BtnDelete').on('click', function () { if (currentDetailId) deleteData(currentDetailId); });
    $('#d2BtnEdit').on('click', function () { if (currentDetailId) editData(currentDetailId); });

    $(document).off('keydown.orgd2').on('keydown.orgd2', function (e) {
        if (!$('#orgDetailModal').hasClass('show')) return;
        if (e.key === 'ArrowLeft') $('#d2BtnPrev').trigger('click');
        if (e.key === 'ArrowRight') $('#d2BtnNext').trigger('click');
    });

    $('#rosterDropZone').on('click', function (e) {
        if (e.target && e.target.id === 'rosterFileInput') return;
        $('#rosterFileInput').trigger('click');
    }).on('dragover', function (e) {
        e.preventDefault(); $(this).addClass('is-dragover');
    }).on('dragleave', function () {
        $(this).removeClass('is-dragover');
    }).on('drop', function (e) {
        e.preventDefault(); $(this).removeClass('is-dragover');
        var dt = e.originalEvent && e.originalEvent.dataTransfer;
        if (dt && dt.files && dt.files[0]) {
            var inp = document.getElementById('rosterFileInput');
            if (inp) { inp.files = dt.files; $(inp).trigger('change'); }
        }
    });

    $('#rosterFileInput').on('change', function () {
        var f = this.files && this.files[0];
        if (!f) return;
        pendingRosterFile = f;
        $('#rosterFileName').text('已选择：' + f.name).prop('hidden', false);
        var fd = new FormData();
        fd.append('file', f);
        $('#rosterSheetWrap').html('<div class="text-muted small">正在解析工作表…</div>');
        $('#btnRunRosterImport').prop('disabled', true);
        fetch('/organization/api/import-roster/sheets', { method: 'POST', body: fd })
            .then(function (r) { return r.json(); })
            .then(function (res) {
                if (!res || !res.success || !res.data || !res.data.sheets) {
                    $('#rosterSheetWrap').html('<div class="text-danger small">' + esc((res && res.msg) || '解析失败') + '</div>');
                    return;
                }
                var html = res.data.sheets.map(function (s, idx) {
                    var checked = s.row_count > 0 ? 'checked' : '';
                    return '<label class="org-sheet-row">'
                        + '<span class="org-sheet-row__l">'
                        + '<input type="checkbox" class="roster-sheet-cb" value="' + escAttr(s.sheet_name) + '" ' + checked + '>'
                        + '<strong>' + (idx + 1) + '. ' + esc(s.sheet_name) + '</strong>'
                        + '</span>'
                        + '<span class="org-sheet-row__r">'
                        + '<span class="sc-badge sc-badge--info">' + esc(s.org_type) + '</span>'
                        + '<span class="sc-badge sc-badge--muted">' + esc(s.group) + '</span>'
                        + '<span class="sc-badge sc-badge--success">' + s.row_count + ' 行</span>'
                        + '</span></label>';
                }).join('');
                $('#rosterSheetWrap').html(html);
                $('#btnRunRosterImport').prop('disabled', false);
            })
            .catch(function () {
                $('#rosterSheetWrap').html('<div class="text-danger small">解析请求失败，请检查文件格式</div>');
            });
    });

    $('#btnRunRosterImport').on('click', function () {
        if (!pendingRosterFile) return;
        var picked = [];
        $('.roster-sheet-cb:checked').each(function () { picked.push($(this).val()); });
        if (!picked.length) { showToast('请至少勾选 1 个工作表', 'warning'); return; }
        var $btn = $(this).prop('disabled', true).text('正在导入...');
        var fd = new FormData();
        fd.append('file', pendingRosterFile);
        fd.append('sheet_names', JSON.stringify(picked));
        fetch('/organization/api/import-roster', { method: 'POST', body: fd })
            .then(function (r) { return r.json(); })
            .then(function (res) {
                if (res && res.success) {
                    $('#rosterImportModal').modal('hide');
                    showToast(res.msg || '导入成功', 'success');
                    searchData(1);
                } else {
                    showToast((res && res.msg) || '导入失败', 'danger');
                }
            })
            .catch(function () { showToast('网络异常，导入失败', 'danger'); })
            .finally(function () { $btn.prop('disabled', false).text('确认导入勾选工作表'); });
    });
});

// 职务/政治面貌 datalist 字典候选项（148/151 契约：已同步值不再被旧下拉失配）
_fillDictDatalist('组织职务', '#orgPositionDatalist');
_fillDictDatalist('政治面貌', '#orgPoliticsDatalist');

window.searchData = searchData;
window.openAddModal = openAddModal;
window.editData = editData;
window.deleteData = deleteData;
window.exportData = exportData;
window.clearCurrentOrgScope = clearCurrentOrgScope;
window.openRosterImportModal = openRosterImportModal;
})();
