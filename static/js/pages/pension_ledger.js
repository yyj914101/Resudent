/* pension_ledger.js — 养老保险（农保）大表台账前端控制器
 * 与 medical_insurance.js 同构：crudTable（脱敏/多选/批量已缴/单击行看详情/双击编辑）+
 * mi2 四层规范编辑弹窗（三段四列栅格 + 联动锁定 + 逻辑摘要 + 居民库自动反查）+
 * ADR-022 pw-modal 拖拽投放区 + A1 异步分批导入。
 */
(function () {
    'use strict';

    var rpOptions = {};
    var rpList = null;
    var rpRestore = null;
    var rpDetailId = 0;

    var RP_DEFAULT_CERT_YEARS = ['2018', '2019', '2020', '2021', '2022'];

    var RP2_SECTIONS = [
        {title: '个人与户籍信息（农保整合表口径）', rows: [
            ['name', 'id_card', 'gender', 'contact_phone'],
            ['village_group', 'person_type', 'is_local_hukou', 'health_status'],
            [{k: 'hukou_address', span: 2}, {k: 'address', span: 2}],
            [{k: 'remark', span: 4}]
        ]},
        {title: '参保与待遇认证', note: '农保口径独立展示待遇认证状态及历年认证轨迹', rows: [
            ['payment_year', 'benefit_cert_status', 'insurance_status', 'verify_status'],
            ['link_status', {certHistory: true, span: 3}]
        ]}
    ];

    var RP2_META = [
        {key: 'data_source', label: '数据来源', dot: 'slate'},
        {key: 'import_batch', label: '导入批次', dot: 'slate', mono: true},
        {key: 'exception_note', label: '异常说明', dot: 'auto'}
    ];
    var RP2_META_KEYS = ['seq_no', 'data_source', 'import_batch', 'exception_note'];
    var RP2_LABELS = {
        village_group: '所在组',
        contact_phone: '联系电话',
        person_type: '人员类型',
        is_local_hukou: '是否本地户籍',
        hukou_address: '户籍住址',
        address: '住址',
        health_status: '健康状况',
        benefit_cert_status: '待遇认证状态',
        insurance_status: '参保状态',
        remark: '备注'
    };
    var RP2_REQUIRED = {
        name: 1, id_card: 1, payment_year: 1, benefit_cert_status: 1
    };
    var RP2_PLACEHOLDER = {
        id_card: '请输入18位身份证号',
        contact_phone: '请输入联系电话',
        person_type: '如：农保待遇领取人、参保人',
        health_status: '如：健康、慢性病、残疾等',
        hukou_address: '请输入户籍住址',
        address: '请输入现住址',
        remark: '可填写补充说明（选填）'
    };

    function rpFormatCertHistoryPills(hist) {
        if (!hist || typeof hist !== 'object') return '—';
        var yrs = Object.keys(hist).sort();
        if (!yrs.length) return '—';
        return '<div class="mi-hist-pills">' + yrs.map(function (y) {
            var v = String(hist[y] || '').trim();
            if (!v) return '';
            var cls = (v.indexOf('未') >= 0 || v.indexOf('停') >= 0) ? ' mi-hist-pill--warn' : ' mi-hist-pill--ok';
            return '<span class="mi-hist-pill' + cls + '">' + esc(y + ':' + v) + '</span>';
        }).filter(Boolean).join('') + '</div>';
    }

    function rpCertYearsFor(d) {
        var set = {};
        $.each(RP_DEFAULT_CERT_YEARS, function (_, y) { set[y] = true; });
        var hist = d && d.cert_history && typeof d.cert_history === 'object' ? d.cert_history : {};
        Object.keys(hist).forEach(function (y) { if (/^\d{4}$/.test(y)) set[y] = true; });
        return Object.keys(set).sort();
    }

    function fillOptSelect(sel, arr, blank) {
        var h = blank ? '<option value="">' + esc(blank) + '</option>' : '';
        $.each(arr || [], function (_, v) {
            h += '<option value="' + escAttr(v) + '">' + esc(v) + '</option>';
        });
        $(sel).html(h);
    }

    function rpCatalogFields() {
        var cat = rpOptions.field_catalog || {};
        return (cat.fields && cat.fields.rural_pension) || [];
    }

    function rpLoadOptions(cb) {
        $.getJSON('/pension/api/options', function (r) {
            if (!r || !r.success) return;
            rpOptions = r.data || {};
            fillOptSelect('#rpStatsYear', rpOptions.years, '全部年度');
            fillOptSelect('#rpSearchGroup', rpOptions.groups, '所在组');
            fillOptSelect('#rpSearchLink', rpOptions.link_statuses, '关联状态');
            fillOptSelect('#rpSearchVerify', rpOptions.verify_statuses, '核对状态');
            fillOptSelect('#rpSearchCert', rpOptions.benefit_cert_statuses, '待遇认证状态');
            var curY = new Date().getFullYear();
            var yrs = rpOptions.years || [];
            $('#rpStatsYear').val('');
            $('#rpSearchYear').val('');
            if (typeof cb === 'function') cb();
        });
    }

    function rpLoadStats() {
        var y = $('#rpStatsYear').val() || $('#rpSearchYear').val() || '';
        $.getJSON('/pension/api/ledger-stats', { payment_year: y }, function (r) {
            if (!r || !r.success) return;
            var d = r.data || {};
            var total = d.total || 0;
            var cert = d.certified || 0;
            var uncert = Math.max(0, total - cert);
            var html =
                '<div class="sc-stat-col"><div class="mini-stat"><div class="num text-primary">' + total + '</div><div>农保参保总数</div></div></div>' +
                '<div class="sc-stat-col"><div class="mini-stat"><div class="num text-success">' + cert + '（' + (d.cert_rate || 0) + '%）</div><div>待遇已认证 / 认证率</div></div></div>' +
                '<div class="sc-stat-col"><div class="mini-stat"><div class="num text-warning">' + uncert + '</div><div>待认证人数</div></div></div>' +
                '<div class="sc-stat-col"><div class="mini-stat"><div class="num text-info">' + (d.linked || d.paid || 0) + '</div><div>已关联居民数</div></div></div>';
            $('#rpStatsBar').html(html);
        });
    }

    function rpListColumns() {
        var cols = [{field: '__index', title: '#'}];
        var fields = rpCatalogFields();
        function decorate(c, key) {
            var f = null;
            $.each(fields, function (_, x) { if (x.key === key) f = x; });
            if (key === 'id_card') { c.mask = true; return c; }
            if (f && f.options && f.options.length) {
                var m = {};
                $.each(f.options, function (__, o) { m[o] = o; });
                c.dict = m;
                if (key === 'is_paid') { c.tag = true; c.tagMap = {'是': 'success', '否': 'danger'}; }
            } else if (f && f.dict) {
                c.dict = f.dict;
            } else {
                c.esc = true;
            }
            return c;
        }
        [
            ['village_group', '所在组'], ['name', '姓名'], ['id_card', '身份证号'], ['gender', '性别'],
            ['contact_phone', '联系电话'], ['person_type', '人员类型'], ['benefit_cert_status', '待遇认证状态'],
            ['is_local_hukou', '是否本地户籍'], ['hukou_address', '户籍住址'], ['address', '住址'],
            ['health_status', '健康状况'], ['cert_history', '历年认证轨迹'],
            ['link_status', '关联状态'], ['remark', '备注']
        ].forEach(function (p) {
            var col = decorate({field: p[0], title: p[1]}, p[0]);
            if (p[0] === 'contact_phone') {
                col.render = function (item) {
                    var ph = item.contact_phone || item.mobile_phone || '';
                    return ph ? esc(ph) : '—';
                };
            }
            if (p[0] === 'benefit_cert_status') {
                col.tag = true;
                col.tagMap = {'已认证': 'success', '未认证': 'warning', '待认证': 'warning', '免认证': 'info'};
            }
            if (p[0] === 'is_local_hukou') {
                col.tag = true;
                col.tagMap = {'是': 'success', '否': 'warning'};
            }
            if (p[0] === 'cert_history') {
                col.render = function (item) { return rpFormatCertHistoryPills(item.cert_history); };
            }
            if (col.field === 'link_status') col.colormap = { '已关联居民': '#0F7B3F', '已关联': '#0F7B3F', '未关联居民': '#B26A00', '未关联': '#B26A00' };
            if (col.field === 'verify_status') col.colormap = { '已核对': '#0F7B3F', '未核对': '#B26A00', '待核对': '#B26A00' };
            cols.push(col);
        });
        return cols;
    }

    function rpBuildList() {
        $('#batchHost').empty();
        var cols = rpListColumns();
        var th = '';
        $.each(cols, function (_, c) { if (c.title) th += '<th class="sc-table__th">' + esc(c.title) + '</th>'; });
        th += '<th class="sc-table__th">操作</th>';
        $('#rpTableHead').html(th);

        return crudTable({
            endpoint: '/pension/api/list',
            searchForm: '#rpSearchForm',
            tableBody: '#rpTableBody',
            pagination: '#rpPagination',
            batchBar: '#batchHost',
            emptyColspan: cols.length + 2,
            emptyText: '暂无农保参保记录，可使用上方「批量导入」或「居民库补充」',
            selection: true,
            dblclickEdit: true,
            columnToggle: { fixed: [0, 1, 2, 3] },
            defaultVisibleLabels: ['#', '所在组', '姓名', '身份证号', '性别', '联系电话', '人员类型', '待遇认证状态', '是否本地户籍', '历年认证轨迹', '健康状况', '操作'],
            onRowClick: function (item) {
                if (item && item.id) rpOpenDetail(item.id);
            },
            batchActions: [
                {
                    label: '批量标记已认证',
                    url: '/pension/api/batch-cert',
                    confirm: '确定将勾选记录批量标记为待遇已认证吗？',
                    cls: 'btn-dark'
                },
                {
                    label: '批量删除',
                    url: '/pension/api/batch-delete',
                    confirm: '确定批量删除已勾选的农保记录？',
                    cls: 'btn-outline-danger'
                }
            ],
            pagesOf: function (r) { return r.pages || 1; },
            onLoaded: function (r) {
                rpLoadStats();
                $('#rpPageStat').text('共 ' + (r.total || 0).toLocaleString('zh-CN') + ' 人 · 每页 15 条');
            },
            columns: cols,
            rowActions: [
                {name: 'view', label: '详情', onClick: function (x) { rpOpenDetail(x.id); }},
                {name: 'edit', onClick: function (x) { rpOpenEdit(x.id); }},
                {name: 'delete', confirm: '确定删除这条养老保险参保记录吗？', url: function (x) { return '/pension/api/delete/' + x.id; }}
            ]
        });
    }

    function rpReload(p) {
        if (rpList) rpList.reload(p);
    }

    // ── 只读详情弹窗（单击数据行打开） ──
    function rpRenderHeader(pillsSel, metaSel, d) {
        var pills = [];
        if (d && d.name) pills.push('<span class="mi2-pill mi2-pill--primary">' + esc(d.name) + '</span>');
        pills.push('<span class="mi2-pill">城乡居民养老</span>');
        var y = (d && d.payment_year) ? d.payment_year : ($('#rpSearchYear').val() || new Date().getFullYear());
        pills.push('<span class="mi2-pill">' + esc(String(y)) + ' 年度</span>');
        $(pillsSel).html(pills.join(''));

        var items = $.map(RP2_META, function (m) {
            var v = d ? (d[m.key] || '') : '';
            var dot = 'mi2-metadot--slate';
            if (m.dot === 'auto') dot = (v && v !== '无') ? 'mi2-metadot--amber' : 'mi2-metadot--emerald';
            var valHtml = '<strong class="mi2-meta__val' + (m.mono ? ' mi2-meta__val--mono' : '') + '">' + esc(v || '—') + '</strong>';
            return '<div class="mi2-meta__item"><span class="mi2-metadot ' + dot + '"></span><span>' + esc(m.label) + '：</span>' + valHtml + '</div>';
        });
        $(metaSel).html('<div class="mi2-meta__list">' + items.join('') + '</div>' +
            (metaSel === '#rpFormMetaBar' ? '<div class="mi2-meta__legend">带 <span class="mi2-star">*</span> 号为必填业务字段</div>' : ''));
    }

    function rpCertHistoryDetailHtml(d) {
        var hist = (d && d.cert_history && typeof d.cert_history === 'object') ? d.cert_history : {};
        var yrs = rpCertYearsFor(d);
        var items = yrs.map(function (y) {
            var v = hist[y] || '—';
            return '<div class="rp-cert-item"><span class="rp-cert-item__yr">认证' + esc(y) + '</span>' +
                '<div class="sc-input" style="display:flex;align-items:center;background:var(--c-surface-2,#f8fafc);color:var(--c-ink-1);cursor:default;min-height:34px">' +
                esc(v) + '</div></div>';
        }).join('');
        return '<div class="sc-field mi2-field mi2-span3"><label class="sc-field__label"><span>历年认证轨迹</span></label>' +
            '<div class="rp-cert-grid">' + items + '</div></div>';
    }

    function rpCertHistoryFormHtml(d) {
        var hist = (d && d.cert_history && typeof d.cert_history === 'object') ? d.cert_history : {};
        var yrs = rpCertYearsFor(d);
        var items = yrs.map(function (y) {
            var v = hist[y] || '';
            return '<div class="rp-cert-item"><span class="rp-cert-item__yr">认证' + esc(y) + '</span>' +
                '<input class="sc-input" name="cert_year_' + escAttr(y) + '" value="' + escAttr(v) + '" placeholder="如：认/微认"></div>';
        }).join('');
        return '<div class="sc-field mi2-field mi2-span3"><label class="sc-field__label"><span>历年认证轨迹（2018–2022 及扩展年份）</span></label>' +
            '<div class="rp-cert-grid">' + items + '</div></div>';
    }

    function rpOpenDetail(id) {
        $.getJSON('/pension/api/detail/' + id, function (r) {
            if (!r || !r.success) {
                showToast((r && r.msg) || '读取详情失败', 'danger');
                return;
            }
            var d = r.data || {};
            rpDetailId = d.id || 0;
            $('#rpDetailTitle').text('养老保险参保详情');
            rpRenderHeader('#rpDetailPills', '#rpDetailMetaBar', d);

            var byKey = {};
            $.each(rpCatalogFields(), function (_, f) { byKey[f.key] = f; });
            var html = '';
            $.each(RP2_SECTIONS, function (_, s) {
                var cells = '';
                $.each(s.rows, function (_, row) {
                    $.each(row, function (_, cell) {
                        if (cell.certHistory) {
                            cells += rpCertHistoryDetailHtml(d);
                            return;
                        }
                        var key = cell.k || cell;
                        var span = cell.span || 0;
                        var f = byKey[key];
                        if (!f) return;
                        var val = d[key];
                        var display = (val === null || val === undefined || val === '') ? '—' : String(val);
                        cells += '<div class="sc-field mi2-field' + (span ? ' mi2-span' + span : '') + '">' +
                            '<label class="sc-field__label"><span>' + esc(RP2_LABELS[key] || f.label) + '</span></label>' +
                            '<div class="sc-input" style="display:flex;align-items:center;background:var(--c-surface-2,#f8fafc);color:var(--c-ink-1);cursor:default">' +
                            esc(display) + '</div></div>';
                    });
                });
                html += '<section class="mi2-section"><div class="mi2-sechead">' +
                    '<span class="mi2-sechead__bar"></span><h4 class="mi2-sechead__title">' + esc(s.title) + '</h4>' +
                    '<span class="mi2-sechead__line"></span></div><div class="mi2-grid">' + cells + '</div></section>';
            });
            $('#rpDetailBody').html(html);
            getModal('rpDetailModal').show();
        });
    }

    // ── 四列三段式编辑弹窗（对齐医保 mi2 规范） ──
    function rp2Field(f, span) {
        var attrs = 'name="' + escAttr(f.key) + '"';
        var req = (f.required || RP2_REQUIRED[f.key]) ? '<span class="sc-field__required">*</span>' : '';
        if (RP2_REQUIRED[f.key]) attrs += ' required';
        if (RP2_PLACEHOLDER[f.key]) attrs += ' placeholder="' + escAttr(RP2_PLACEHOLDER[f.key]) + '"';
        var control;
        if (f.options && f.options.length) {
            control = '<select class="sc-select" ' + attrs + '>';
            $.each(f.options, function (__, o) {
                control += '<option value="' + escAttr(o) + '"' + (o === f['default'] ? ' selected' : '') + '>' + esc(o) + '</option>';
            });
            control += '</select>';
        } else if (f.key === 'payment_year' && (rpOptions.years || []).length) {
            control = '<select class="sc-select" ' + attrs + '>';
            $.each(rpOptions.years.slice().sort(function (a, b) { return b - a; }), function (__, y) {
                control += '<option value="' + escAttr(y) + '">' + esc(y) + '</option>';
            });
            control += '</select>';
        } else if (f.dict) {
            control = '<select class="sc-select form-dict" ' + attrs + ' data-dict="' + escAttr(f.dict) + '"><option value=""></option></select>';
        } else if (f.type === 'text' && f.key !== 'remark') {
            control = '<textarea class="sc-textarea" ' + attrs + ' rows="2"></textarea>';
        } else {
            var num = (f.type === 'int' || f.type === 'float');
            control = '<input class="sc-input" ' + attrs + ' type="' + (num ? 'number' : 'text') + '"' +
                (f.type === 'float' ? ' step="0.01"' : '') + '>';
        }
        return '<div class="sc-field mi2-field' + (span ? ' mi2-span' + span : '') + '">' +
            '<label class="sc-field__label"><span>' + esc(RP2_LABELS[f.key] || f.label) + req + '</span>' + '</label>' +
            control + '</div>';
    }

    function rpRenderFormV2(after, record) {
        var byKey = {};
        $.each(rpCatalogFields(), function (_, f) { byKey[f.key] = f; });
        var html = '';
        $.each(RP2_SECTIONS, function (_, s) {
            var cells = '';
            $.each(s.rows, function (_, row) {
                $.each(row, function (_, cell) {
                    if (cell.certHistory) {
                        cells += rpCertHistoryFormHtml(record);
                        return;
                    }
                    var key = cell.k || cell;
                    var span = cell.span || 0;
                    var f = byKey[key];
                    if (!f) return;
                    cells += rp2Field(f, span);
                });
            });
            html += '<section class="mi2-section"><div class="mi2-sechead">' +
                '<span class="mi2-sechead__bar"></span><h4 class="mi2-sechead__title">' + esc(s.title) + '</h4>' +
                (s.note ? '<span class="mi2-sechead__note">' + esc(s.note) + '</span>' : '<span class="mi2-sechead__line"></span>') +
                '</div><div class="mi2-grid">' + cells + '</div></section>';
        });
        $.each(RP2_META_KEYS, function (_, k) {
            html += '<input type="hidden" name="' + escAttr(k) + '">';
        });
        $('#rpFormFields').addClass('mi2-body').html(html);

        var pending = 0, fired = false;
        function finish() { if (!fired && pending === 0) { fired = true; if (after) after(); } }
        $('#rpFormFields .form-dict').each(function () {
            pending++;
            dictSelect($(this).data('dict'), $(this), undefined, function () { pending--; finish(); });
        });
        finish();
    }

    function rpSetVal(key, v) {
        var $f = $('#rpSaveForm [name="' + key + '"]');
        if (!$f.length) return;
        var valStr = (v === null || v === undefined) ? '' : String(v);
        // 161：若下拉中暂缺该记录值（如所在组），自动补齐选项，保证列表与编辑页一致
        if ($f.is('select') && valStr !== '') {
            var matched = $f.find('option').filter(function () { return $(this).val() === valStr; });
            if (!matched.length) {
                $f.append('<option value="' + escAttr(valStr) + '">' + esc(valStr) + '</option>');
            }
        }
        $f.val(valStr);
        if ($f.hasClass('cs-native')) $f.trigger('refresh.cs');
    }

    function rpLookupResident() {
        var name = $.trim($('#rpSaveForm [name="name"]').val() || '');
        var id = $.trim($('#rpSaveForm [name="id_card"]').val() || '');
        if (!name && !id) return;
        $.getJSON('/resident/api/lookup', { name: name, id_card: id }, function (r) {
            if (!r || !r.success || !r.data || !r.data.length) return;
            var d = r.data[0];
            $.each({
                name: 'name', id_card: 'id_card', gender: 'gender', village_group: 'village_group',
                address: 'address', contact_phone: 'phone', mobile_phone: 'phone',
                household_name: 'household_name', household_property: 'household_property'
            }, function (k, src) {
                if (d[src]) rpSetVal(k, d[src]);
            });
            showToast('已自动关联居民信息', 'success');
        });
    }

    function rpInitNewForm() {
        $('#rpSaveForm')[0].reset();
        rpSetVal('payment_year', $('#rpSearchYear').val() || new Date().getFullYear());
        rpSetVal('data_source', '手工新增');
        rpSetVal('insurance_status', '正常参保');
        rpSetVal('benefit_cert_status', '未认证');
        rpRenderHeader('#rpFormPills', '#rpFormMetaBar', null);
    }

    function rpOpenAdd() {
        $('#rpEditId').val(0);
        $('#rpFormTitle').text('新增参保人');
        rpRenderFormV2(function () {
            rpInitNewForm();
            rpRestore = rpInitNewForm;
        });
        getModal('rpFormModal').show();
    }

    function rpOpenEdit(id) {
        $.getJSON('/pension/api/detail/' + id, function (r) {
            if (!r || !r.success) {
                showToast((r && r.msg) || '读取失败', 'danger');
                return;
            }
            var d = r.data || {};
            $('#rpEditId').val(d.id || 0);
            $('#rpFormTitle').text('编辑养老保险');
            function fill() {
                $('#rpSaveForm')[0].reset();
                Object.keys(d).forEach(function (k) { if (k !== 'cert_history') rpSetVal(k, d[k]); });
                var ch = d.cert_history && typeof d.cert_history === 'object' ? d.cert_history : {};
                Object.keys(ch).forEach(function (yr) { rpSetVal('cert_year_' + yr, ch[yr]); });
                rpRenderHeader('#rpFormPills', '#rpFormMetaBar', d);
            }
            rpRenderFormV2(function () {
                fill();
                rpRestore = fill;
            }, d);
            getModal('rpFormModal').show();
        });
    }

    function rpValidateRequired() {
        $('#rpFormFields .mi-error').removeClass('mi-error').find('.mi-err-text').remove();
        var bad = [];
        $('#rpFormFields [required]').each(function () {
            if (!$(this).prop('disabled') && !String($(this).val() || '').trim()) bad.push(this);
        });
        $.each(bad, function (_, el) {
            var $f = $(el).closest('.sc-field');
            $f.addClass('mi-error');
            $f.append('<span class="mi-err-text">该项为必填项</span>');
        });
        if (bad.length) { bad[0].focus(); return false; }
        return true;
    }

    // ── 导入弹窗拖拽与暂存区（对齐医保 pw-modal） ──
    function initImportDropZone() {
        var $inp = $('#rpImportFile');
        var $drop = $('#rpImpDrop');
        var $staged = $('#rpImpStaged');
        var $submit = $('#btnRpDoImport');
        if (!$drop.length) return;
        function fmtSize(b) {
            if (b < 1024) return b + ' B';
            if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
            return (b / (1024 * 1024)).toFixed(2) + ' MB';
        }
        function stage(f) {
            $('#rpImpStagedName').text(f.name);
            $('#rpImpStagedMeta').text(fmtSize(f.size) + ' ·');
            $drop.addClass('d-none');
            $staged.removeClass('d-none');
            $submit.prop('disabled', false);
        }
        function resetStaged() {
            $inp.val('');
            $staged.addClass('d-none');
            $drop.removeClass('d-none');
            $submit.prop('disabled', true).text('开始导入');
        }
        $drop.on('click', function (e) {
            if (e.target === $inp[0]) return;
            if ($(e.target).closest('button, a, input, select, textarea, label').length) return;
            $inp.trigger('click');
        })
            .on('keydown', function (e) {
                if (e.target !== this) return;
                if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $inp.trigger('click'); }
            })
            .on('dragover', function (e) { e.preventDefault(); $(this).addClass('is-drag'); })
            .on('dragleave drop', function () { $(this).removeClass('is-drag'); })
            .on('drop', function (e) {
                e.preventDefault();
                var dt = e.originalEvent && e.originalEvent.dataTransfer;
                if (dt && dt.files && dt.files.length) {
                    $inp[0].files = dt.files;
                    stage(dt.files[0]);
                }
            });
        $inp.on('change', function () { if (this.files && this.files[0]) stage(this.files[0]); });
        $('#rpImpReselect').on('click', function () { $inp.trigger('click'); });
        $('#rpImpRemove').on('click', resetStaged);
        window.__rpImpReset = resetStaged;
    }

    $(function () {
        initImportDropZone();

        rpLoadOptions(function () {
            rpList = rpBuildList();
            rpList.reload(1);
        });

        $('#rpStatsYear').on('change', function () {
            $('#rpSearchYear').val($(this).val());
            rpReload(1);
        });

        $('#rpSearchForm').on('submit', function (e) {
            e.preventDefault();
            rpReload(1);
        });

        $('#btnRpReset').on('click', function () {
            $('#rpKeyword').val('');
            $('#rpSearchForm select').val('');
            $('#rpSearchYear').val($('#rpStatsYear').val() || new Date().getFullYear());
            rpReload(1);
        });

        $('#btnRpStatsToggle').on('click', function () {
            var $bar = $('#rpStatsBar');
            $bar.toggle();
            $(this).html($bar.is(':visible')
                ? '<i class="bi bi-bar-chart"></i> 收起年度看板'
                : '<i class="bi bi-bar-chart"></i> 查看年度看板');
        });

        $('#btnRpAdd').on('click', rpOpenAdd);
        $('#btnRpDetailEdit').on('click', function () {
            getModal('rpDetailModal').hide();
            if (rpDetailId) rpOpenEdit(rpDetailId);
        });

        $('#btnRpExport').on('click', function () {
            $('#rpSearchYear').val($('#rpStatsYear').val() || '');
            window.location.href = '/pension/api/export?' + $('#rpSearchForm').serialize();
        });

        $('#btnRpClear').on('click', function () {
            var y = $('#rpStatsYear').val() || '';
            var scope = y ? (y + ' 年度') : '全部年度';
            if (!confirm('确定清空' + scope + '农保台账以便重新导入？（不影响医保记录）')) return;
            $.post('/pension/api/clear', { payment_year: y }, function (r) {
                if (r && r.success) { showToast(r.msg, 'success'); rpLoadOptions(function () { rpReload(1); }); }
                else { showToast((r && r.msg) || '清空失败', 'warning'); }
            });
        });

        $('#btnRpGenerate').on('click', function () {
            var y = $('#rpStatsYear').val() || new Date().getFullYear();
            if (!confirm('确定从居民库补充生成 ' + y + ' 年度未建档的农保参保记录吗？')) return;
            $.post('/pension/api/generate-from-residents', {
                payment_year: y,
                village_group: $('#rpSearchGroup').val() || ''
            }, function (r) {
                if (r && r.success) {
                    showToast(r.msg || '补充完成', 'success');
                    rpLoadOptions(function () { rpReload(1); });
                } else {
                    showToast((r && r.msg) || '补充失败', 'danger');
                }
            });
        });

        $('#btnRpImport').on('click', function () {
            var y = $('#rpStatsYear').val() || new Date().getFullYear();
            $('#rpImportBatch').val(y + '年农保部门下发名单');
            if (window.__rpImpReset) window.__rpImpReset();
            getModal('rpImportModal').show();
        });

        $('#rpImportForm').on('submit', function (e) {
            e.preventDefault();
            var fileEl = document.getElementById('rpImportFile');
            var file = fileEl && fileEl.files && fileEl.files[0];
            if (!file) { showToast('请先选择要导入的表格文件', 'warning'); return; }
            var batchName = ($('#rpImportBatch').val() || '').trim();
            var $btn = $('#btnRpDoImport').prop('disabled', true);
            if (window.runDomainBatchImport) {
                window.runDomainBatchImport({
                    prefix: '/pension',
                    file: file,
                    uploadFormFields: {},
                    extraPayload: { import_batch: batchName },
                    onProgress: function (pct) {
                        $btn.text('导入中 ' + pct + '%');
                    },
                    onDone: function (rep) {
                        $btn.prop('disabled', false).text('开始导入');
                        getModal('rpImportModal').hide();
                        showToast('农保导入完成：新增 ' + (rep.inserted_rows || 0) + '，更新 ' + (rep.updated_rows || 0) +
                            '，跳过 ' + (rep.skip_rows || 0) + '，失败 ' + (rep.fail_rows || 0), 'success');
                        rpLoadOptions(function () { rpReload(1); });
                    },
                    onError: function (msg) {
                        $btn.prop('disabled', false).text('开始导入');
                        showToast(msg || '导入失败', 'danger');
                    }
                });
            }
        });

        $('#rpFormFields').on('input change', '.sc-input, .sc-select, .sc-textarea', function () {
            $(this).closest('.sc-field').removeClass('mi-error').find('.mi-err-text').remove();
        });
        $('#rpSaveForm').on('blur', '[name="name"],[name="id_card"]', rpLookupResident)
            .on('keydown', '[name="name"],[name="id_card"]', function (e) {
                if (e.key === 'Enter') { e.preventDefault(); rpLookupResident(); }
            });

        $('#rpResetBtn').on('click', function () {
            if (typeof rpRestore === 'function') {
                rpRestore();
                showToast('已恢复初始状态', 'success');
            }
        });

        $('#rpSaveForm').on('submit', function (e) {
            e.preventDefault();
            if (!rpValidateRequired()) return;
            $.post('/pension/api/save', $(this).serialize(), function (r) {
                if (r && r.success) {
                    getModal('rpFormModal').hide();
                    showToast(r.msg || '保存成功', 'success');
                    rpReload();
                } else {
                    showToast((r && r.msg) || '保存失败', 'danger');
                }
            });
        });
    });
})();
