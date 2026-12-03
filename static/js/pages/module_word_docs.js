/* module_word_docs.js — 三模块独立调用通用 Word (.docx) 表单引擎公共组件（Patch 170 ADR-022 原型对齐）
 * 按 module_key（emergency / safety / governance）与 category 隔离查询、上传与删除，
 * 居民一键回填与 A4 导出直跳 /word-form/?tpl_id=<id>。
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

    function initModuleWordDocs(opts) {
        var root = document.getElementById(opts.containerId);
        if (!root) return null;
        var moduleKey = opts.moduleKey;
        var categories = opts.categories || [];
        var moduleLabel = opts.moduleLabel || '本模块';
        var activeCat = '全部';
        var allItems = [];

        var catControlHtml = categories.length
            ? ('<select class="sc-select" data-role="cat-input" style="width:130px" title="上传模板归属分类">' +
                categories.map(function (c) {
                    return '<option value="' + esc(c) + '">' + esc(c) + '</option>';
                }).join('') +
              '</select>')
            : '<input type="text" class="sc-input" data-role="cat-input" placeholder="分类标签（可选）" style="width:130px">';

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
                '<span style="font-size:12px;color:var(--c-muted)">仅支持 .docx（旧版 .doc 请线下另存为 .docx 后上传）</span>' +
            '</div>';

        var grid = root.querySelector('[data-role="grid"]');
        var stat = root.querySelector('[data-role="stat"]');
        var fileInp = root.querySelector('[data-role="file-input"]');
        var catInp = root.querySelector('[data-role="cat-input"]');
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
                if (activeCat === '全部') return true;
                return (it.category || '') === activeCat;
            });
            stat.textContent = '共 ' + list.length + ' 份' + moduleLabel + '模板';
            if (!list.length) {
                grid.innerHTML = '<div class="adr-word-empty"><i class="bi bi-file-earmark-word d-block fs-4 mb-1"></i>暂无已上传的 .docx 模板，点击右上角上传后即可在线居民回填并导出打印。</div>';
                return;
            }
            grid.innerHTML = list.map(function (it) {
                var catBadge = it.category ? '<span class="adr-badge">' + esc(it.category) + '</span>' : '';
                var updated = (it.updated_at || it.created_at || '').slice(0, 16) || '—';
                return '<article class="adr-word-card">' +
                    '<div class="adr-word-card__head">' +
                        '<div class="adr-word-card__title">' +
                            '<span class="adr-word-card__icon"><i class="bi bi-file-earmark-word"></i></span>' +
                            '<span>' + esc(it.title || it.filename || '未命名模板') + '</span>' +
                        '</div>' +
                        catBadge +
                    '</div>' +
                    '<div class="adr-word-card__meta">更新时间：' + esc(updated) + ' · 支持居民信息一键回填与 A4 导出</div>' +
                    '<div class="adr-word-card__ops">' +
                        '<a class="sc-btn sc-btn--primary sc-btn--sm" href="/word-form/?tpl_id=' + encodeURIComponent(it.id) + '">居民回填 / 导出</a>' +
                        '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-del-id="' + esc(it.id) + '">删除</button>' +
                    '</div>' +
                '</article>';
            }).join('');
        }

        function load() {
            $.getJSON('/word-form/api/templates?module_key=' + encodeURIComponent(moduleKey))
                .done(function (resp) {
                    if (resp && resp.success) {
                        allItems = resp.data || [];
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
            var delBtn = e.target.closest('[data-del-id]');
            if (delBtn) {
                var tid = delBtn.getAttribute('data-del-id');
                if (!window.confirm('确认删除该 Word 模板吗？')) return;
                $.ajax({
                    url: '/word-form/api/template/' + encodeURIComponent(tid) + '/delete',
                    method: 'POST',
                    headers: { 'X-CSRF-Token': csrfToken() }
                }).done(function (resp) {
                    if (resp && resp.success) load();
                    else window.alert((resp && resp.message) || '删除失败');
                });
            }
        });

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
                window.alert('仅支持 .docx 格式，旧版 .doc 请先线下另存为 .docx 后再上传。');
                return;
            }
            var fd = new FormData();
            fd.append('file', file);
            fd.append('module_key', moduleKey);
            fd.append('category', (catInp.value || '').trim());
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
                } else {
                    window.alert((resp && resp.message) || '上传失败');
                }
            }).fail(function (xhr) {
                var msg = (xhr.responseJSON && xhr.responseJSON.message) || '上传失败（请检查权限或文件格式）';
                window.alert(msg);
            });
        });

        load();
        return { reload: load, triggerUpload: triggerUpload };
    }

    global.initModuleWordDocs = initModuleWordDocs;
})(window);
