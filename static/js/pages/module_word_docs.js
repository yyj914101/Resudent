/* module_word_docs.js — 各业务模块独立调用通用 Word (.docx) 表单引擎公共组件（Patch 170/183）
 * 按 module_key 与 category 隔离查询、上传与删除；
 * 点击卡片原地拉起 WordWorkbench 全屏抽屉（零跨模块跳页），并修复后端 resp.msg 报错读取与类型徽标。
 */
(function (global) {
    'use strict';

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function notify(msg, type) {
        if (typeof global.showToast === 'function') {
            global.showToast(msg, type || 'warning');
        } else if (typeof console !== 'undefined' && console.warn) {
            console.warn('[module_word_docs]', msg);
        }
    }

    function pickErr(resp, fallback) {
        return (resp && (resp.msg || resp.message)) || fallback;
    }

    function initModuleWordDocs(opts) {
        var root = document.getElementById(opts.containerId);
        if (!root) return null;
        var moduleKey = opts.moduleKey;
        var categories = opts.categories || [];
        var excludeCategories = opts.excludeCategories || [];
        var moduleLabel = opts.moduleLabel || '本模块';
        var compact = !!opts.compact;
        var activeCat = '全部';
        var activeKind = 'all';
        var allItems = [];

        var catControlHtml = categories.length
            ? ('<select class="sc-select" data-role="cat-input" style="width:130px" title="上传模板归属分类">' +
                categories.map(function (c) {
                    return '<option value="' + esc(c) + '">' + esc(c) + '</option>';
                }).join('') +
              '</select>')
            : '<input type="text" class="sc-input" data-role="cat-input" placeholder="分类标签（可选）" style="width:130px">';

        if (compact) {
            var scopeHint = opts.scopeHint || '可在线填报与居民信息自动回填';
            var cardTitle = opts.cardTitle || (moduleLabel + ' · 常用可回填 Word 表单');
            root.innerHTML =
                '<div class="sc-card__header sf-word-card__head">' +
                    '<div class="sf-word-card__title-wrap">' +
                        '<strong>' + esc(cardTitle) + '</strong>' +
                        '<span class="sf-word-scope-pill">' + esc(scopeHint) + '</span>' +
                    '</div>' +
                    '<div class="sf-word-card__actions">' +
                        catControlHtml +
                        '<input type="file" accept=".docx" class="d-none" data-role="file-input">' +
                        '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" data-role="upload-btn">+ 上传模板</button>' +
                    '</div>' +
                '</div>' +
                '<div class="sc-card__body sf-word-card__body">' +
                    '<div class="adr-word-grid sf-word-grid-2col" data-role="grid"></div>' +
                '</div>';
        } else {
            root.innerHTML =
                '<div class="sc-toolbar" style="justify-content:space-between;flex-wrap:wrap;gap:8px">' +
                    '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
                        (categories.length
                            ? '<div class="adr-seg-group" data-role="cat-tabs" role="tablist">' +
                                ['全部'].concat(categories).map(function (c, idx) {
                                    return '<button type="button" class="adr-seg-btn' + (idx === 0 ? ' is-active' : '') + '" data-cat="' + esc(c) + '">' +
                                        esc(c === '全部' ? '全部模板' : c) +
                                        ' <span class="adr-seg-count" data-cat-cnt="' + esc(c) + '">0</span>' +
                                        '</button>';
                                }).join('') +
                              '</div>'
                            : '<span style="font-size:12.5px;color:var(--c-muted)">独立管理' + esc(moduleLabel) + '常用 .docx 模板，与其他模块互不串台</span>') +
                        '<select class="sc-select" data-role="kind-filter" style="width:128px" title="按文档类型筛选">' +
                            '<option value="all">全部类型</option>' +
                            '<option value="form">可填报表单</option>' +
                            '<option value="document">纯文档归档</option>' +
                        '</select>' +
                    '</div>' +
                    '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
                        catControlHtml +
                        '<input type="file" accept=".docx" class="d-none" data-role="file-input">' +
                        '<button type="button" class="sc-btn sc-btn--primary" data-role="upload-btn"><i class="bi bi-file-earmark-word"></i> 上传 .docx 模板</button>' +
                    '</div>' +
                '</div>' +
                '<div class="adr-word-grid" data-role="grid"></div>' +
                '<div class="sc-pagination" style="justify-content:space-between">' +
                    '<span class="sc-pagination__stat" data-role="stat">共 0 份模板</span>' +
                    '<span style="font-size:12px;color:var(--c-muted)">仅支持 .docx（旧版 .doc 请线下另存为 .docx 后上传；点击原地打开工作台）</span>' +
                '</div>';

    }

        var grid = root.querySelector('[data-role="grid"]');
        var stat = root.querySelector('[data-role="stat"]');
        var fileInp = root.querySelector('[data-role="file-input"]');
        var catInp = root.querySelector('[data-role="cat-input"]');
        var kindSel = root.querySelector('[data-role="kind-filter"]');
        var uploadBtn = root.querySelector('[data-role="upload-btn"]');

        function syncCounts() {
            var allCntEl = root.querySelector('[data-cat-cnt="全部"]');
            if (allCntEl) allCntEl.textContent = String(allItems.length);
            categories.forEach(function (c) {
                var el = root.querySelector('[data-cat-cnt="' + c.replace(/"/g, '\\"') + '"]');
                if (el) {
                    var cnt = allItems.filter(function (it) { return (it.category || '') === c; }).length;
                    el.textContent = String(cnt);
                }
            });
        }

        function render() {
            syncCounts();
            var list = allItems.filter(function (it) {
                if (activeCat !== '全部' && (it.category || '') !== activeCat) return false;
                if (activeKind !== 'all') {
                    var dk = it.doc_kind || 'form';
                    if (dk !== activeKind) return false;
                }
                return true;
            });
            if (stat) stat.textContent = '共 ' + list.length + ' 份' + moduleLabel + '模板';
            if (!list.length) {
                grid.innerHTML = compact
                    ? '<div class="adr-word-empty"><i class="bi bi-file-earmark-word d-block fs-4 mb-1"></i>暂无' + esc(moduleLabel) + '可回填 Word 表单模板 — 点击右上角「+ 上传模板」上传 .docx 后即可在线回填与预览。</div>'
                    : '<div class="adr-word-empty"><i class="bi bi-file-earmark-word d-block fs-4 mb-1"></i>暂无已上传的 .docx 模板，点击右上角上传后即可原地在线查阅、回填并导出打印。</div>';
                return;
            }
            grid.innerHTML = list.map(function (it) {
                var isDoc = (it.doc_kind || 'form') === 'document';
                if (compact) {
                    var cBadge = it.category ? '<span class="adr-badge">' + esc(it.category) + '</span>' : '';
                    var rawFields = it.fields || it.field_labels || it.placeholders || [];
                    var fieldNames = Array.isArray(rawFields)
                        ? rawFields.map(function (f) { return typeof f === 'string' ? f : (f.label || f.display_name || f.name || f.key || ''); }).filter(Boolean)
                        : [];
                    var fieldSummary = fieldNames.length
                        ? ('自动识别可回填字段：' + fieldNames.slice(0, 6).join(' / ') + (fieldNames.length > 6 ? ' 等 ' + fieldNames.length + ' 项' : ''))
                        : '自动识别可回填字段：点击「居民回填预览」实时解析文档占位与表格字段';
                    var updDate = (it.updated_at || it.created_at || '').slice(0, 10) || '—';
                    return '<article class="adr-word-card sf-word-item">' +
                        '<div class="adr-word-card__head">' +
                            '<div class="adr-word-card__title">' +
                                '<span class="adr-word-card__icon"><i class="bi bi-file-earmark-word"></i></span>' +
                                '<span>' + esc(it.title || it.filename || '未命名模板') + '</span>' +
                            '</div>' +
                            cBadge +
                        '</div>' +
                        '<div class="adr-word-card__meta sf-word-item__fields">' + esc(fieldSummary) + '</div>' +
                        '<div class="sf-word-item__foot">' +
                            '<span class="sf-word-item__date">更新：' + esc(updDate) + '</span>' +
                            '<div class="sf-word-item__ops">' +
                                '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" data-open-id="' + esc(it.id) + '" data-open-title="' + esc(it.title || it.filename || '') + '" data-open-kind="' + esc(it.doc_kind || 'form') + '">居民回填预览</button>' +
                                '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm sf-btn-danger-soft" data-del-id="' + esc(it.id) + '">删除</button>' +
                            '</div>' +
                        '</div>' +
                    '</article>';
                }
                var kindBadge = isDoc
                    ? '<span class="wb-kind-badge wb-kind-badge--doc">纯文档</span>'
                    : '<span class="wb-kind-badge wb-kind-badge--form">可填报</span>';
                var catBadge = it.category ? '<span class="adr-badge">' + esc(it.category) + '</span>' : '';
                var updated = (it.updated_at || it.created_at || '').slice(0, 16) || '—';
                var openLabel = isDoc ? '原地查阅 / 改字' : '原地填报 / 回填';
                return '<article class="adr-word-card">' +
                    '<div class="adr-word-card__head">' +
                        '<div class="adr-word-card__title">' +
                            '<span class="adr-word-card__icon"><i class="bi bi-file-earmark-word"></i></span>' +
                            '<span>' + esc(it.title || it.filename || '未命名模板') + '</span>' +
                        '</div>' +
                        '<div style="display:flex;align-items:center;gap:4px;flex-shrink:0">' + kindBadge + catBadge + '</div>' +
                    '</div>' +
                    '<div class="adr-word-card__meta">更新时间：' + esc(updated) + ' · 原地抽屉工作台打开，不跳转其他模块</div>' +
                    '<div class="adr-word-card__ops">' +
                        '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" data-open-id="' + esc(it.id) + '" data-open-title="' + esc(it.title || it.filename || '') + '" data-open-kind="' + esc(it.doc_kind || 'form') + '">' + openLabel + '</button>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-export-id="' + esc(it.id) + '" data-export-title="' + esc(it.title || it.filename || '表单导出') + '">导出 .docx</button>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-del-id="' + esc(it.id) + '">删除</button>' +
                    '</div>' +
                '</article>';
            }).join('');
        }

        function load() {
            $.getJSON('/word-form/api/templates?module_key=' + encodeURIComponent(moduleKey))
                .done(function (resp) {
                    if (resp && resp.success) {
                        var rawList = resp.data || [];
                        allItems = excludeCategories.length
                            ? rawList.filter(function (it) { return excludeCategories.indexOf((it.category || '').trim()) === -1; })
                            : rawList;
                        if (opts.onCount) opts.onCount(allItems.length);
                        render();
                    }
                });
        }

        function triggerUpload() {
            if (activeCat !== '全部' && catInp && catInp.tagName === 'SELECT') {
                catInp.value = activeCat;
            }
            fileInp.value = '';
            fileInp.click();
        }

        function quickExport(tid, title) {
            fetch('/word-form/api/export-docx', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
                body: JSON.stringify({ template_id: tid, module_key: moduleKey, title: title, values: {} })
            }).then(function (res) {
                if (!res.ok) {
                    return res.json().catch(function () { return {}; }).then(function (d) {
                        throw new Error(pickErr(d, '导出 .docx 失败'));
                    });
                }
                return res.blob();
            }).then(function (blob) {
                var a = document.createElement('a');
                var url = URL.createObjectURL(blob);
                a.href = url;
                a.download = (title || '表单导出').replace(/\.docx$/i, '') + '.docx';
                document.body.appendChild(a);
                a.click();
                a.remove();
                setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
            }).catch(function (err) {
                notify(err.message || '导出失败', 'warning');
            });
        }

        root.addEventListener('click', function (e) {
            var catBtn = e.target.closest('[data-cat]');
            if (catBtn) {
                activeCat = catBtn.getAttribute('data-cat');
                root.querySelectorAll('[data-cat]').forEach(function (b) {
                    b.classList.toggle('is-active', b === catBtn);
                });
                if (activeCat !== '全部' && catInp && catInp.tagName === 'SELECT') {
                    catInp.value = activeCat;
                }
                render();
                return;
            }
            var openBtn = e.target.closest('[data-open-id]');
            if (openBtn) {
                var openId = openBtn.getAttribute('data-open-id');
                if (global.WordWorkbench && typeof global.WordWorkbench.open === 'function') {
                    global.WordWorkbench.open({
                        moduleKey: moduleKey,
                        moduleLabel: moduleLabel,
                        tplId: openId,
                        title: openBtn.getAttribute('data-open-title') || '',
                        docKind: openBtn.getAttribute('data-open-kind') || 'form'
                    });
                } else {
                    window.location.href = '/word-form/?tpl_id=' + encodeURIComponent(openId);
                }
                return;
            }
            var expBtn = e.target.closest('[data-export-id]');
            if (expBtn) {
                quickExport(expBtn.getAttribute('data-export-id'), expBtn.getAttribute('data-export-title') || '');
                return;
            }
            var delBtn = e.target.closest('[data-del-id]');
            if (delBtn) {
                var tid = delBtn.getAttribute('data-del-id');
                if (!window.confirm('确认删除该 Word 模板吗？（将同步清理关联填报记录）')) return;
                $.ajax({
                    url: '/word-form/api/template/' + encodeURIComponent(tid) + '/delete',
                    method: 'POST',
                    headers: { 'X-CSRF-Token': csrfToken() }
                }).done(function (resp) {
                    if (resp && resp.success) load();
                    else notify(pickErr(resp, '删除失败'), 'warning');
                }).fail(function (xhr) {
                    notify(pickErr(xhr.responseJSON, '删除失败（请检查权限）'), 'warning');
                });
            }
        });

        if (kindSel) {
            // 183：全站 customSelect 以 jQuery trigger('change') 派发，须 jQuery 绑定（原生监听收不到=筛选死控件）
            $(kindSel).on('change', function () {
                activeKind = this.value || 'all';
                render();
            });
        }

        uploadBtn.addEventListener('click', triggerUpload);

        if (opts.uploadTriggerSelector) {
            document.querySelectorAll(opts.uploadTriggerSelector).forEach(function (btn) {
                btn.addEventListener('click', triggerUpload);
            });
        }

        fileInp.addEventListener('change', function () {
            var file = fileInp.files && fileInp.files[0];
            if (!file) return;
            if (!/\.docx$/i.test(file.name)) {
                notify('仅支持 .docx 格式，旧版 .doc 请先线下另存为 .docx 后再上传。', 'warning');
                return;
            }
            var fd = new FormData();
            fd.append('file', file);
            fd.append('module_key', moduleKey);
            fd.append('category', (catInp ? (catInp.value || '').trim() : (categories[0] || '')));
            $.ajax({
                url: '/word-form/api/template/upload',
                method: 'POST',
                data: fd,
                processData: false,
                contentType: false,
                headers: { 'X-CSRF-Token': csrfToken() }
            }).done(function (resp) {
                if (resp && resp.success) {
                    load();
                    notify(pickErr(resp, '模板上传成功'), 'success');
                } else {
                    notify(pickErr(resp, '上传失败'), 'warning');
                }
            }).fail(function (xhr) {
                notify(pickErr(xhr.responseJSON, '上传失败（请检查权限或文件格式）'), 'warning');
            });
        });

        load();
        return { reload: load, triggerUpload: triggerUpload };
    }

    global.initModuleWordDocs = initModuleWordDocs;
})(window);
