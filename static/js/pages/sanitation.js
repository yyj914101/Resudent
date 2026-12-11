/* sanitation.js — 168 环卫工作双物理台账（清洁工花名册 + 垃圾桶点位）+ 指标同源 + 软表 V2 扩展。 */
(function () {
    'use strict';
    var activeTab = 'cleaners';
    var cleanerMap = {};
    var binMap = {};

    function renderActions() {
        var $h = $('#sanHeadActions');
        if (activeTab === 'cleaners') {
            $h.html(
                '<button type="button" class="sc-btn sc-btn--primary" onclick="openCleanerAdd()"><i class="bi bi-plus"></i> 新增清洁工</button>' +
                '<a class="sc-btn sc-btn--secondary" href="/sanitation/api/cleaners/template"><i class="bi bi-file-earmark-spreadsheet"></i> 下载模板</a>' +
                '<button type="button" class="sc-btn sc-btn--secondary" onclick="openSanImport(\'cleaners\')"><i class="bi bi-upload"></i> 批量导入</button>' +
                '<a class="sc-btn sc-btn--secondary" href="/sanitation/api/cleaners/export"><i class="bi bi-download"></i> 导出名册</a>' +
                '<button type="button" class="sc-btn sc-btn--secondary" style="color:var(--c-danger)" onclick="clearCleaners()"><i class="bi bi-trash3"></i> 清空重导</button>'
            );
        } else if (activeTab === 'bins') {
            $h.html(
                '<button type="button" class="sc-btn sc-btn--primary" onclick="openBinAdd()"><i class="bi bi-plus"></i> 新增点位</button>' +
                '<a class="sc-btn sc-btn--secondary" href="/sanitation/api/bins/template"><i class="bi bi-file-earmark-spreadsheet"></i> 下载模板</a>' +
                '<button type="button" class="sc-btn sc-btn--secondary" onclick="openSanImport(\'bins\')"><i class="bi bi-upload"></i> 批量导入</button>' +
                '<a class="sc-btn sc-btn--secondary" href="/sanitation/api/bins/export"><i class="bi bi-download"></i> 导出点位</a>' +
                '<button type="button" class="sc-btn sc-btn--secondary" style="color:var(--c-danger)" onclick="clearBins()"><i class="bi bi-trash3"></i> 清空重导</button>'
            );
        } else {
            $h.html('<a class="sc-btn sc-btn--primary" href="/dynatable/upload?module_key=sanitation"><i class="bi bi-cloud-arrow-up"></i> 软表 V2 极速传表</a>');
        }
    }

    function loadStats() {
        $.getJSON('/sanitation/api/stats', function (r) {
            if (!r || !r.success) return;
            var d = r.data || {};
            var head = d.headcount || {};
            var site = d.site_count || {};
            $('#sanitationHeadcount').text(head.data && head.data.sum != null ? head.data.sum : '-');
            $('#sanitationSiteCount').text(site.data && site.data.total != null ? site.data.total : '-');
            $('#sanitationSalaryTotal').text('¥' + Number(d.salary_total || 0).toFixed(2));
            $('#sanitationBinsTotal').text((d.bins_total || 0) + ' 个');
        });
    }

    function loadCleaners() {
        $.getJSON('/sanitation/api/cleaners/list', {q: $('#clQ').val(), road_leader: $('#clLeader').val()}, function (r) {
            if (!r || !r.success) return;
            var d = r.data || {}, items = d.data || [];
            $('#cntCleaners').text(d.total || 0);
            $('#cleanersStat').text('共 ' + (d.total || 0) + ' 人 · 月工资合计 ¥' + Number(d.salary_total || 0).toFixed(2));
            var curL = $('#clLeader').val(), lHtml = '<option value="">全部路段负责人</option>';
            $.each(d.leaders || [], function (_, l) { lHtml += '<option value="' + esc(l) + '">' + esc(l) + '</option>'; });
            $('#clLeader').html(lHtml).val(curL);
            cleanerMap = {};
            if (!items.length) {
                $('#cleanersBody').html('<tr><td colspan="9" class="text-center text-muted py-4">暂无清洁工数据</td></tr>');
                return;
            }
            var h = '';
            $.each(items, function (i, x) {
                cleanerMap[x.id] = x;
                h += '<tr data-id="' + x.id + '" style="cursor:pointer">' +
                    '<td class="sc-table__td--center">' + (i + 1) + '</td>' +
                    '<td><strong>' + esc(x.name) + '</strong></td>' +
                    '<td>' + esc(x.id_card || '—') + '</td>' +
                    '<td>' + scPhone.cell(x.phone) + '</td>' +
                    '<td>' + esc(x.road_section || '—') + '</td>' +
                    '<td class="sc-table__td--center">¥' + Number(x.salary_standard || 0).toFixed(2) + '</td>' +
                    '<td>' + esc(x.road_leader || '—') + '</td>' +
                    '<td>' + esc(x.remark || '—') + '</td>' +
                    '<td><button type="button" class="sc-btn sc-btn--text is-danger" title="删除" aria-label="删除" onclick="event.stopPropagation();delCleaner(' + x.id + ')"><i class="bi bi-trash"></i></button></td></tr>';
            });
            $('#cleanersBody').html(h);
            $('#cleanersBody tr[data-id]').on('click', function () { openCleanerEdit($(this).data('id')); });
        });
    }

    function loadBins() {
        $.getJSON('/sanitation/api/bins/list', {q: $('#bnQ').val(), village_group: $('#bnGroup').val()}, function (r) {
            if (!r || !r.success) return;
            var d = r.data || {}, items = d.data || [];
            $('#cntBins').text(d.total || 0);
            $('#binsStat').text('共 ' + (d.total || 0) + ' 处点位 · 约 ' + (d.bins_total || 0) + ' 个垃圾箱');
            var curG = $('#bnGroup').val(), gHtml = '<option value="">全部居民小组</option>';
            $.each(d.groups || [], function (_, g) { gHtml += '<option value="' + esc(g) + '">' + esc(g) + '</option>'; });
            $('#bnGroup').html(gHtml).val(curG);
            binMap = {};
            if (!items.length) {
                $('#binsBody').html('<tr><td colspan="8" class="text-center text-muted py-4">暂无垃圾桶点位数据</td></tr>');
                return;
            }
            var h = '';
            $.each(items, function (i, x) {
                binMap[x.id] = x;
                h += '<tr data-id="' + x.id + '" style="cursor:pointer">' +
                    '<td class="sc-table__td--center">' + (i + 1) + '</td>' +
                    '<td><span class="sc-badge sc-badge--primary">' + esc(x.village_group || '—') + '</span></td>' +
                    '<td><strong>' + esc(x.manager_name) + '</strong></td>' +
                    '<td>' + esc(x.street_bins_desc || '—') + '</td>' +
                    '<td class="sc-table__td--center"><strong>' + (x.bin_count || 0) + '</strong></td>' +
                    '<td>' + scPhone.cell(x.phone) + '</td>' +
                    '<td>' + esc(x.remark || '—') + '</td>' +
                    '<td><button type="button" class="sc-btn sc-btn--text is-danger" title="删除" aria-label="删除" onclick="event.stopPropagation();delBin(' + x.id + ')"><i class="bi bi-trash"></i></button></td></tr>';
            });
            $('#binsBody').html(h);
            $('#binsBody tr[data-id]').on('click', function () { openBinEdit($(this).data('id')); });
        });
    }

    function openCleanerAdd() {
        $('#cleanerForm')[0].reset(); $('#clFormId').val(''); $('#clFormTitle').text('新增清洁工');
        $('#cleanerFormModal').modal('show');
    }
    function openCleanerEdit(id) {
        var x = cleanerMap[id]; if (!x) return;
        $('#clFormId').val(x.id); $('#clFormTitle').text('编辑清洁工 · ' + x.name);
        $('#clName').val(x.name); $('#clIdCard').val(x.id_card); $('#clPhone').val(x.phone);
        $('#clSalary').val(x.salary_standard || 0); $('#clRoad').val(x.road_section);
        $('#clLeaderInp').val(x.road_leader); $('#clRemark').val(x.remark);
        $('#cleanerFormModal').modal('show');
    }
    function openBinAdd() {
        $('#binForm')[0].reset(); $('#bnFormId').val(''); $('#bnFormTitle').text('新增垃圾桶点位');
        $('#binFormModal').modal('show');
    }
    function openBinEdit(id) {
        var x = binMap[id]; if (!x) return;
        $('#bnFormId').val(x.id); $('#bnFormTitle').text('编辑点位 · ' + x.village_group);
        $('#bnGroupInp').val(x.village_group); $('#bnManager').val(x.manager_name);
        $('#bnDesc').val(x.street_bins_desc); $('#bnPhone').val(x.phone); $('#bnRemark').val(x.remark);
        $('#binFormModal').modal('show');
    }

    $('#cleanerForm').on('submit', function (e) {
        e.preventDefault();
        $.post('/sanitation/api/cleaners/save', $(this).serialize(), function (r) {
            if (r.success) { showToast('保存成功', 'success'); $('#cleanerFormModal').modal('hide'); loadCleaners(); loadStats(); }
            else showToast(r.msg, 'danger');
        });
    });
    $('#binForm').on('submit', function (e) {
        e.preventDefault();
        $.post('/sanitation/api/bins/save', $(this).serialize(), function (r) {
            if (r.success) { showToast('保存成功', 'success'); $('#binFormModal').modal('hide'); loadBins(); loadStats(); }
            else showToast(r.msg, 'danger');
        });
    });

    function delCleaner(id) {
        if (!confirm('确定删除该清洁工记录？')) return;
        $.post('/sanitation/api/cleaners/delete/' + id, function (r) {
            if (r.success) { showToast('删除成功', 'success'); loadCleaners(); loadStats(); }
        });
    }
    function delBin(id) {
        if (!confirm('确定删除该垃圾桶点位？')) return;
        $.post('/sanitation/api/bins/delete/' + id, function (r) {
            if (r.success) { showToast('删除成功', 'success'); loadBins(); loadStats(); }
        });
    }
    function clearCleaners() {
        if (!confirm('确定清空全部清洁工花名册以便重新导入？')) return;
        $.post('/sanitation/api/cleaners/clear', function (r) {
            if (r.success) { showToast(r.msg, 'success'); loadCleaners(); loadStats(); }
        });
    }
    function clearBins() {
        if (!confirm('确定清空全部垃圾桶点位以便重新导入？')) return;
        $.post('/sanitation/api/bins/clear', function (r) {
            if (r.success) { showToast(r.msg, 'success'); loadBins(); loadStats(); }
        });
    }

    var impTarget = 'cleaners';
    function openSanImport(target) {
        impTarget = target;
        $('#sanImpTitle').text(target === 'cleaners' ? '批量导入清洁工花名册' : '批量导入垃圾桶点位');
        $('#sanImpSub').text(target === 'cleaners' ? '适配《清洁工花名册及路段》第 2 行表头 8 列' : '适配《垃圾桶点位以及负责人》第 1 行表头 6 列');
        $('#sanImportModal').modal('show');
    }
    $('#btnSanImport').on('click', function () {
        var inp = document.getElementById('sanImportFile');
        if (!inp || !inp.files || !inp.files[0]) return;
        var fd = new FormData();
        fd.append('file', inp.files[0]);
        fd.append('mode', $('input[name="sanImpMode"]:checked').val() || 'append');
        var url = impTarget === 'cleaners' ? '/sanitation/api/cleaners/import' : '/sanitation/api/bins/import';
        $.ajax({url: url, method: 'POST', data: fd, processData: false, contentType: false})
            .done(function (r) {
                showToast(r.msg || '导入完成', r.success ? 'success' : 'danger');
                if (r.success) { $('#sanImportModal').modal('hide'); loadCleaners(); loadBins(); loadStats(); }
            })
            .always(function () { inp.value = ''; });
    });

    function resetCleaners() { $('#clQ').val(''); $('#clLeader').val(''); loadCleaners(); }
    function resetBins() { $('#bnQ').val(''); $('#bnGroup').val(''); loadBins(); }

    $(function () {
        $('.san-tab-btn').on('click', function () {
            activeTab = $(this).data('tab');
            $('.san-tab-btn').removeClass('is-active').css({background: 'transparent', color: 'var(--c-ink-3)'});
            $(this).addClass('is-active').css({background: 'var(--c-ink-2)', color: '#fff'});
            $('#paneCleaners').toggle(activeTab === 'cleaners');
            $('#paneBins').toggle(activeTab === 'bins');
            $('#paneV2').toggle(activeTab === 'v2ext');
            renderActions();
        });
        $('.san-tab-btn.is-active').css({background: 'var(--c-ink-2)', color: '#fff'});
        renderActions();
        scColToggle.init('#cleanersTable', {
            menuHost: '#cleanersColHost',
            storageKey: 'sanitation_cleaners_v2',
            fixed: [0, 1, 8],
            toggleLabel: '列设置',
            countHost: '#cleanersColCount',
            countAllVisible: true
        });
        scColToggle.init('#binsTable', {
            menuHost: '#binsColHost',
            storageKey: 'sanitation_bins_v2',
            fixed: [0, 1, 7],
            toggleLabel: '列设置',
            countHost: '#binsColCount',
            countAllVisible: true
        });
        loadStats();
        loadCleaners();
        loadBins();
        if (typeof wireImportDropzone === 'function') {
            wireImportDropzone({
                fileSel: '#sanImportFile', dropSel: '#sanImpDrop', stagedSel: '#sanImpStaged',
                stagedNameSel: '#sanImpStagedName', stagedMetaSel: '#sanImpStagedMeta',
                submitBtnSel: '#btnSanImport', reselectSel: '#sanImpReselect', removeSel: '#sanImpRemove',
                modalSel: '#sanImportModal'
            });
        }
    });

    if (window.SC && window.SC.exportPageGlobals) {
        window.SC.exportPageGlobals({
            loadCleaners: loadCleaners, loadBins: loadBins, resetCleaners: resetCleaners, resetBins: resetBins,
            openCleanerAdd: openCleanerAdd, openBinAdd: openBinAdd, delCleaner: delCleaner, delBin: delBin,
            clearCleaners: clearCleaners, clearBins: clearBins, openSanImport: openSanImport
        });
    }
})();
