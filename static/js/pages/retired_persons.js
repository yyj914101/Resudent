/* retired_persons.js — 社会保障第 4 胶囊「退休人员」前端交互（Patch 171） */
(function () {
  'use strict';

  var UNIT_LIST = ['全部', '失地农民', '企业', '教育系统', '机关事业单位', '农业系统', '农保', '个体经营', '医疗卫生', '其他'];

  var state = {
    page: 1,
    limit: 15,
    unit_type: '全部',
    keyword: '',
    village_group: '',
    link_status: '',
    verify_status: '',
    kpi_filter: 'all',
    selectedIds: new Set(),
    bannerDismissed: false,
    detailId: null,
    pendingDeleteIds: [],
    selectedFile: null,
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function toast(msg) {
    var box = document.getElementById('rpToastBox');
    if (!box) return;
    var el = document.createElement('div');
    el.className = 'rp-toast';
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(function () { el.remove(); }, 3400);
  }

  function openModal(id) {
    var el = document.getElementById(id);
    if (el) el.classList.add('is-open');
  }

  function closeModal(id) {
    var el = document.getElementById(id);
    if (el) el.classList.remove('is-open');
  }

  function queryParams(includePaging) {
    var p = new URLSearchParams();
    if (includePaging) {
      p.set('page', String(state.page));
      p.set('limit', String(state.limit));
    }
    if (state.unit_type && state.unit_type !== '全部') p.set('unit_type', state.unit_type);
    if (state.keyword) p.set('keyword', state.keyword);
    if (state.village_group) p.set('village_group', state.village_group);
    if (state.link_status) p.set('link_status', state.link_status);
    if (state.verify_status) p.set('verify_status', state.verify_status);
    if (state.kpi_filter && state.kpi_filter !== 'all') p.set('kpi_filter', state.kpi_filter);
    return p.toString();
  }

  function loadStats() {
    return fetch('/pension/retired/api/stats')
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res.success) return;
        var d = res.data || {};
        document.getElementById('rpKpiTotalVal').textContent = (d.total || 0) + ' 人';
        document.getElementById('rpKpiLinkedVal').textContent = (d.linked || 0) + ' 人';
        document.getElementById('rpKpiLinkRate').textContent = (d.link_rate || 0) + '%';
        document.getElementById('rpKpiLinkedSub').textContent = '未关联 ' + (d.unlinked || 0) + ' 人（点击筛选未关联）';
        document.getElementById('rpKpiMedVal').textContent = (d.medical_active || 0) + ' 人';
        document.getElementById('rpKpiAnomVal').textContent = (d.anomaly || 0) + ' 条';

        var banner = document.getElementById('rpRelinkBanner');
        var showBanner = Boolean(d.need_relink_hint) && !state.bannerDismissed;
        banner.classList.toggle('is-hidden', !showBanner);
        if (showBanner) {
          document.getElementById('rpRelinkBannerText').textContent =
            '检测到居民主档 / 医保库已有数据，当前有 ' + (d.unlinked || 0) + ' 条记录处于「未关联居民」状态，建议执行一次同步关联（只读提示，不静默写库）。';
        }

        var grpSel = document.getElementById('rpGroup');
        if (grpSel) {
          var prevGrp = grpSel.value || state.village_group || '';
          var groups = Array.isArray(d.village_groups) ? d.village_groups : [];
          var opts = '<option value="">全部所在组</option>';
          groups.forEach(function (g) {
            opts += '<option value="' + esc(g) + '">' + esc(g) + '</option>';
          });
          if (d.has_empty_group) {
            opts += '<option value="__empty__">未填组别（非户籍）</option>';
          }
          if (prevGrp && prevGrp !== '__empty__' && groups.indexOf(prevGrp) === -1) {
            opts += '<option value="' + esc(prevGrp) + '">' + esc(prevGrp) + '</option>';
          }
          grpSel.innerHTML = opts;
          grpSel.value = prevGrp;
          if (window.$) window.$(grpSel).trigger('refresh.cs');
        }
        var fGrpSel = document.getElementById('rpFGroup');
        if (fGrpSel) {
          var prevFGrp = fGrpSel.value || '';
          var fGroups = Array.isArray(d.village_groups) ? d.village_groups : [];
          var fOpts = '<option value="">未填（非本社区户籍）</option>';
          fGroups.forEach(function (g) {
            fOpts += '<option value="' + esc(g) + '">' + esc(g) + '</option>';
          });
          if (prevFGrp && fGroups.indexOf(prevFGrp) === -1) {
            fOpts += '<option value="' + esc(prevFGrp) + '">' + esc(prevFGrp) + '</option>';
          }
          fGrpSel.innerHTML = fOpts;
          fGrpSel.value = prevFGrp;
          if (window.$) window.$(fGrpSel).trigger('refresh.cs');
        }

        var counts = d.unit_counts || {};
        var dynamicUnits = ['全部'];
        UNIT_LIST.forEach(function (u) {
          if (u !== '全部' && ((counts[u] || 0) > 0 || state.unit_type === u)) dynamicUnits.push(u);
        });
        Object.keys(counts).forEach(function (u) {
          if (u && u !== '全部' && dynamicUnits.indexOf(u) === -1 && (counts[u] || 0) > 0) dynamicUnits.push(u);
        });
        var rail = document.getElementById('rpUnitRail');
        rail.innerHTML = dynamicUnits.map(function (u) {
          var c = counts[u] || 0;
          var cls = 'rp-seg-btn' + (state.unit_type === u ? ' is-active' : '');
          return '<button type="button" class="' + cls + '" data-unit="' + esc(u) + '">' + esc(u) + '（' + c + '）</button>';
        }).join('');
        rail.querySelectorAll('.rp-seg-btn').forEach(function (btn) {
          btn.addEventListener('click', function () {
            state.unit_type = btn.dataset.unit;
            state.page = 1;
            refreshAll();
          });
        });

        document.querySelectorAll('.rp-kpi-card').forEach(function (card) {
          card.classList.toggle('is-selected', card.dataset.kpi === state.kpi_filter);
        });
      });
  }

  function renderLinkCell(r) {
    var cls = 'rp-badge';
    if (r.link_status === '已关联居民') cls += ' rp-badge--ok';
    else if (r.link_status === '姓名不一致') cls += ' rp-badge--warn';
    var diff = r.snap_in_resident === '是' && r.link_status === '未关联居民';
    var snap = r.snap_in_resident ? ('原表期初：' + esc(r.snap_in_resident)) : '原表期初：-';
    return '<span class="' + cls + '">' + esc(r.link_status) + '</span>' +
      '<span class="rp-snap-note' + (diff ? ' rp-snap-diff' : '') + '">' + snap + '</span>';
  }

  function renderMedCell(r) {
    var cls = 'rp-badge';
    if (r.in_medical_insurance === '在保') cls += ' rp-badge--ok';
    else if (r.in_medical_insurance === '未核验') cls += ' rp-badge--warn';
    var snap = r.snap_in_medical ? ('原表期初：' + esc(r.snap_in_medical)) : '原表期初：-';
    return '<span class="' + cls + '">' + esc(r.in_medical_insurance) + '</span>' +
      '<span class="rp-snap-note">' + snap + '</span>';
  }

  function loadList() {
    return fetch('/pension/retired/api/list?' + queryParams(true))
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res.success) return;
        var rows = res.data || [];
        var tbody = document.getElementById('rpTableBody');
        if (!rows.length) {
          tbody.innerHTML = '<tr><td colspan="14" style="text-align:center;padding:36px 12px;color:var(--c-muted)">暂无符合条件的退休人员记录，可点击右上角「新增」或「批量导入」</td></tr>';
        } else {
          var startIdx = (state.page - 1) * state.limit;
          tbody.innerHTML = rows.map(function (r, idx) {
            var checked = state.selectedIds.has(r.id) ? 'checked' : '';
            var idWarn = (r.id_card_len && r.id_card_len !== 18)
              ? '<span class="rp-badge rp-badge--danger" style="margin-left:4px">' + r.id_card_len + '位</span>'
              : '';
            var verifyHtml = r.verify_status === '身份证异常'
              ? '<span class="rp-badge rp-badge--danger">身份证异常</span>'
              : '<span class="rp-badge rp-badge--ok">正常</span>';
            var groupHtml = r.village_group
              ? '<span class="rp-badge">' + esc(r.village_group) + '</span>'
              : '<span style="color:var(--c-faint)">-</span>';
            return '<tr data-id="' + r.id + '">' +
              '<td onclick="event.stopPropagation()"><input type="checkbox" class="rp-row-check" data-id="' + r.id + '" ' + checked + '></td>' +
              '<td class="rp-mono">' + (startIdx + idx + 1) + '</td>' +
              '<td><span class="rp-cell-name">' + esc(r.name) + '</span></td>' +
              '<td>' + esc(r.gender || '-') + '</td>' +
              '<td>' + esc(r.household_type || '非户籍') + '</td>' +
              '<td class="rp-mono">' + esc(r.id_card || '-') + idWarn + '</td>' +
              '<td class="rp-mono">' + scPhone.cell(r.phone, { empty: '-' }) + '</td>' +
              '<td><span class="rp-badge">' + esc(r.unit_type || '未分类') + '</span></td>' +
              '<td>' + esc(r.retire_nature || '-') + '</td>' +
              '<td>' + groupHtml + '</td>' +
              '<td>' + renderLinkCell(r) + '</td>' +
              '<td>' + renderMedCell(r) + '</td>' +
              '<td>' + verifyHtml + '</td>' +
              '<td class="rp-actions-cell" onclick="event.stopPropagation()">' +
                '<button type="button" class="sc-btn sc-btn--ghost rp-btn-view" data-id="' + r.id + '">详情</button>' +
                '<button type="button" class="sc-btn sc-btn--ghost rp-btn-edit" data-id="' + r.id + '">编辑</button>' +
                '<button type="button" class="sc-btn rp-btn-danger-ghost rp-btn-del" data-id="' + r.id + '" data-name="' + esc(r.name) + '">删除</button>' +
              '</td>' +
            '</tr>';
          }).join('');
        }

        document.getElementById('rpPageStat').textContent =
          '共 ' + (res.total || 0) + ' 条记录 · 第 ' + (res.page || 1) + ' / ' + Math.max(res.pages || 1, 1) + ' 页';
        renderPager(res.page || 1, res.pages || 1);
        updateBatchBar(rows);

        tbody.querySelectorAll('tr[data-id]').forEach(function (tr) {
          tr.addEventListener('click', function () { openDetail(Number(tr.dataset.id)); });
        });
        tbody.querySelectorAll('.rp-row-check').forEach(function (cb) {
          cb.addEventListener('change', function () {
            var id = Number(cb.dataset.id);
            if (cb.checked) state.selectedIds.add(id);
            else state.selectedIds.delete(id);
            updateBatchBar(rows);
          });
        });
        tbody.querySelectorAll('.rp-btn-view').forEach(function (b) {
          b.addEventListener('click', function () { openDetail(Number(b.dataset.id)); });
        });
        tbody.querySelectorAll('.rp-btn-edit').forEach(function (b) {
          b.addEventListener('click', function () { openEdit(Number(b.dataset.id)); });
        });
        tbody.querySelectorAll('.rp-btn-del').forEach(function (b) {
          b.addEventListener('click', function () { askDelete([Number(b.dataset.id)], b.dataset.name); });
        });
      });
  }

  function updateBatchBar(rows) {
    var visibleSelected = (rows || []).filter(function (r) { return state.selectedIds.has(r.id); }).length;
    var checkAll = document.getElementById('rpCheckAll');
    if (checkAll) checkAll.checked = rows.length > 0 && visibleSelected === rows.length;
    document.getElementById('rpSelectedCount').textContent = String(state.selectedIds.size);
    document.getElementById('rpBatchBar').classList.toggle('is-show', state.selectedIds.size > 0);
  }

  function renderPager(page, pages) {
    var ul = document.getElementById('rpPagination');
    if (!ul) return;
    if (pages <= 1) {
      ul.innerHTML = '<li class="active"><a href="javascript:void(0)">1</a></li>';
      return;
    }
    var html = '';
    var start = Math.max(1, page - 2);
    var end = Math.min(pages, start + 4);
    for (var i = start; i <= end; i++) {
      html += '<li class="' + (i === page ? 'active' : '') + '"><a href="javascript:void(0)" data-p="' + i + '">' + i + '</a></li>';
    }
    ul.innerHTML = html;
    ul.querySelectorAll('a[data-p]').forEach(function (a) {
      a.addEventListener('click', function () {
        state.page = Number(a.dataset.p);
        loadList();
      });
    });
  }

  function refreshAll() {
    loadStats();
    loadList();
  }

  function openDetail(id) {
    fetch('/pension/retired/api/detail/' + id)
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res.success) { toast(res.message || '加载失败'); return; }
        var r = res.data;
        state.detailId = r.id;
        document.getElementById('rpDetailTitle').textContent = r.name + ' · 退休人员详情';
        document.getElementById('rpDetailBody').innerHTML =
          '<div class="rp-detail-section"><div class="rp-detail-title">基础身份信息</div><div class="rp-detail-grid">' +
            '<div><div class="rp-detail-k">姓名 / 性别</div><div class="rp-detail-v">' + esc(r.name) + '（' + esc(r.gender || '-') + '）</div></div>' +
            '<div><div class="rp-detail-k">身份证号</div><div class="rp-detail-v rp-mono">' + esc(r.id_card || '-') + '（' + (r.id_card_len || 0) + '位）</div></div>' +
            '<div><div class="rp-detail-k">联系电话</div><div class="rp-detail-v rp-mono">' + scPhone.pills(r.phone, { empty: '-' }) + '</div></div>' +
            '<div><div class="rp-detail-k">单位类型</div><div class="rp-detail-v">' + esc(r.unit_type || '-') + '</div></div>' +
            '<div><div class="rp-detail-k">退休性质</div><div class="rp-detail-v">' + esc(r.retire_nature || '-') + '</div></div>' +
            '<div><div class="rp-detail-k">核查状态</div><div class="rp-detail-v">' + esc(r.verify_status || '-') + '</div></div>' +
          '</div></div>' +
          '<div class="rp-detail-section"><div class="rp-detail-title">户籍与居住信息</div><div class="rp-detail-grid">' +
            '<div><div class="rp-detail-k">所在组</div><div class="rp-detail-v">' + esc(r.village_group || '未填（非户籍）') + '</div></div>' +
            '<div><div class="rp-detail-k">户口类型</div><div class="rp-detail-v">' + esc(r.household_type || '-') + '</div></div>' +
            '<div><div class="rp-detail-k">家庭住址</div><div class="rp-detail-v">' + esc(r.home_address || '-') + '</div></div>' +
            '<div style="grid-column:span 2"><div class="rp-detail-k">户籍地址</div><div class="rp-detail-v">' + esc(r.hukou_address || '-') + '</div></div>' +
            '<div><div class="rp-detail-k">备注</div><div class="rp-detail-v">' + esc(r.remark || '-') + '</div></div>' +
          '</div></div>' +
          '<div class="rp-detail-section"><div class="rp-detail-title">双库实时关联 vs. 原表期初标记</div><div class="rp-detail-grid">' +
            '<div><div class="rp-detail-k">系统实时居民关联</div><div class="rp-detail-v">' + esc(r.link_status) + '</div></div>' +
            '<div><div class="rp-detail-k">原表期初·是否在户籍表</div><div class="rp-detail-v">' + esc(r.snap_in_resident || '-') + '</div></div>' +
            '<div><div class="rp-detail-k">系统实时医保状态</div><div class="rp-detail-v">' + esc(r.in_medical_insurance) + '（原表期初：' + esc(r.snap_in_medical || '-') + '）</div></div>' +
          '</div></div>';
        openModal('rpDetailModal');
      });
  }

  function updateIdHint() {
    var v = (document.getElementById('rpFIdCard').value || '').trim();
    var hint = document.getElementById('rpFormIdHint');
    if (!v) hint.textContent = '18位身份证保存后状态为「正常」';
    else if (v.length === 18) hint.textContent = '18位合法长度：保存后自动重算哈希并标记为「正常」';
    else hint.textContent = '当前 ' + v.length + ' 位：允许容错保存，但将标记「身份证异常」供人工复核';
  }

  function fillForm(r) {
    document.getElementById('rpFormTitle').textContent = r ? ('编辑退休人员 · ' + r.name) : '新增退休人员';
    document.getElementById('rpEditId').value = r ? String(r.id) : '';
    document.getElementById('rpFName').value = r ? (r.name || '') : '';
    document.getElementById('rpFGender').value = r ? (r.gender || '') : '';
    document.getElementById('rpFIdCard').value = r ? (r.id_card_plain || r.id_card || '') : '';
    document.getElementById('rpFPhone').value = r ? (r.phone_plain || r.phone || '') : '';
    document.getElementById('rpFUnitType').value = r ? (r.unit_type || '失地农民') : '失地农民';
    document.getElementById('rpFNature').value = r ? (r.retire_nature || '') : '';
    document.getElementById('rpFGroup').value = r ? (r.village_group || '') : '';
    document.getElementById('rpFHukouType').value = r ? (r.household_type || '') : '';
    document.getElementById('rpFHomeAddr').value = r ? (r.home_address || '') : '';
    document.getElementById('rpFHukouAddr').value = r ? (r.hukou_address || '') : '';
    document.getElementById('rpFRemark').value = r ? (r.remark || '') : '';
    updateIdHint();
    openModal('rpFormModal');
  }

  function openEdit(id) {
    if (!id) { fillForm(null); return; }
    fetch('/pension/retired/api/detail/' + id)
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res.success) { toast(res.message || '加载失败'); return; }
        fillForm(res.data);
      });
  }

  function runRelink() {
    fetch('/pension/retired/api/relink', { method: 'POST' })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        toast(res.message || (res.success ? '同步关联完成' : '同步失败'));
        if (res.success) {
          state.bannerDismissed = true;
          refreshAll();
        }
      });
  }

  function askDelete(ids, singleName) {
    state.pendingDeleteIds = ids;
    document.getElementById('rpConfirmBody').textContent =
      ids.length === 1
        ? ('确定删除「' + (singleName || '该人员') + '」的退休人员台账记录吗？')
        : ('确定批量删除已勾选的 ' + ids.length + ' 条退休人员记录吗？');
    openModal('rpConfirmModal');
  }

  // 绑定交互事件
  document.addEventListener('DOMContentLoaded', function () {
    document.getElementById('btnRpRelink').addEventListener('click', runRelink);
    document.getElementById('btnRpBannerRelink').addEventListener('click', runRelink);
    document.getElementById('btnRpBannerDismiss').addEventListener('click', function () {
      state.bannerDismissed = true;
      document.getElementById('rpRelinkBanner').classList.add('is-hidden');
    });
    document.getElementById('btnRpAdd').addEventListener('click', function () { openEdit(null); });
    document.getElementById('btnRpDetailEdit').addEventListener('click', function () {
      closeModal('rpDetailModal');
      openEdit(state.detailId);
    });
    document.getElementById('btnRpExport').addEventListener('click', function () {
      window.location.href = '/pension/retired/api/export?' + queryParams(false);
    });

    document.querySelectorAll('.rp-kpi-card').forEach(function (card) {
      card.addEventListener('click', function () {
        var k = card.dataset.kpi;
        state.kpi_filter = (state.kpi_filter === k) ? 'all' : k;
        state.page = 1;
        refreshAll();
      });
    });

    document.getElementById('rpSearchForm').addEventListener('submit', function (e) {
      e.preventDefault();
      state.keyword = document.getElementById('rpKeyword').value.trim();
      state.village_group = document.getElementById('rpGroup').value;
      state.link_status = document.getElementById('rpLinkStatus').value;
      state.verify_status = document.getElementById('rpVerifyStatus').value;
      state.page = 1;
      loadList();
    });

    document.getElementById('btnRpReset').addEventListener('click', function () {
      document.getElementById('rpKeyword').value = '';
      document.getElementById('rpGroup').value = '';
      document.getElementById('rpLinkStatus').value = '';
      document.getElementById('rpVerifyStatus').value = '';
      state.unit_type = '全部';
      state.keyword = '';
      state.village_group = '';
      state.link_status = '';
      state.verify_status = '';
      state.kpi_filter = 'all';
      state.page = 1;
      refreshAll();
    });

    document.getElementById('rpCheckAll').addEventListener('change', function (e) {
      document.querySelectorAll('.rp-row-check').forEach(function (cb) {
        cb.checked = e.target.checked;
        var id = Number(cb.dataset.id);
        if (e.target.checked) state.selectedIds.add(id);
        else state.selectedIds.delete(id);
      });
      document.getElementById('rpSelectedCount').textContent = String(state.selectedIds.size);
      document.getElementById('rpBatchBar').classList.toggle('is-show', state.selectedIds.size > 0);
    });

    document.getElementById('btnRpBatchDelete').addEventListener('click', function () {
      if (state.selectedIds.size) askDelete(Array.from(state.selectedIds), '');
    });

    document.getElementById('btnRpConfirmOk').addEventListener('click', function () {
      var ids = state.pendingDeleteIds || [];
      if (!ids.length) return;
      var req = ids.length === 1
        ? fetch('/pension/retired/api/delete/' + ids[0], { method: 'POST' })
        : fetch('/pension/retired/api/batch-delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids: ids }),
          });
      req.then(function (r) { return r.json(); }).then(function (res) {
        closeModal('rpConfirmModal');
        toast(res.message || (res.success ? '已删除' : '删除失败'));
        if (res.success) {
          ids.forEach(function (id) { state.selectedIds.delete(id); });
          refreshAll();
        }
      });
    });

    document.getElementById('rpFIdCard').addEventListener('input', updateIdHint);
    document.getElementById('rpSaveForm').addEventListener('submit', function (e) {
      e.preventDefault();
      var fd = new FormData(e.target);
      fetch('/pension/retired/api/save', { method: 'POST', body: fd })
        .then(function (r) { return r.json(); })
        .then(function (res) {
          toast(res.message || (res.success ? '保存成功' : '保存失败'));
          if (res.success) {
            closeModal('rpFormModal');
            refreshAll();
          }
        });
    });

    // 批量导入拖拽区
    var dropZone = document.getElementById('rpDropZone');
    var fileInput = document.getElementById('rpFileInput');
    document.getElementById('btnRpImport').addEventListener('click', function () {
      state.selectedFile = null;
      fileInput.value = '';
      document.getElementById('rpDropTitle').textContent = '点击选择或拖拽 .xlsx 文件到此处';
      var resEl = document.getElementById('rpImportResult');
      resEl.classList.remove('is-show', 'is-error');
      openModal('rpImportModal');
    });
    dropZone.addEventListener('click', function (e) {
      if (e.target === fileInput) return;
      fileInput.click();
    });
    dropZone.addEventListener('keydown', function (e) {
      if (e.target !== dropZone) return;
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); }
    });
    dropZone.addEventListener('dragover', function (e) { e.preventDefault(); dropZone.classList.add('is-dragover'); });
    dropZone.addEventListener('dragleave', function () { dropZone.classList.remove('is-dragover'); });
    dropZone.addEventListener('drop', function (e) {
      e.preventDefault();
      dropZone.classList.remove('is-dragover');
      if (e.dataTransfer.files && e.dataTransfer.files[0]) {
        state.selectedFile = e.dataTransfer.files[0];
        document.getElementById('rpDropTitle').textContent = '已选择：' + state.selectedFile.name;
      }
    });
    fileInput.addEventListener('change', function () {
      if (fileInput.files && fileInput.files[0]) {
        state.selectedFile = fileInput.files[0];
        document.getElementById('rpDropTitle').textContent = '已选择：' + state.selectedFile.name;
      }
    });
    document.getElementById('rpImportForm').addEventListener('submit', function (e) {
      e.preventDefault();
      var file = state.selectedFile || (fileInput.files && fileInput.files[0]);
      var resEl = document.getElementById('rpImportResult');
      if (!file) {
        resEl.textContent = '请先选择需要导入的 .xlsx 文件';
        resEl.classList.add('is-show', 'is-error');
        return;
      }
      var fd = new FormData();
      fd.append('file', file);
      fetch('/pension/retired/api/import', { method: 'POST', body: fd })
        .then(function (r) { return r.json(); })
        .then(function (res) {
          // 185：回执字段是 msg（此前读 message 永远落空，失败只剩笼统的「导入失败」）——保留 message 兼容
          resEl.textContent = res.msg || res.message || (res.success ? '导入成功' : '导入失败');
          resEl.classList.toggle('is-error', !res.success);
          resEl.classList.add('is-show');
          if (res.success) refreshAll();
        });
    });

    document.querySelectorAll('[data-rp-close]').forEach(function (btn) {
      btn.addEventListener('click', function () { closeModal(btn.dataset.rpClose); });
    });
    document.querySelectorAll('.rp-modal-backdrop').forEach(function (bg) {
      bg.addEventListener('click', function (e) {
        if (e.target === bg) bg.classList.remove('is-open');
      });
    });

    refreshAll();
  });
})();
