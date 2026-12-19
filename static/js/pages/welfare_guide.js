/* static/js/pages/welfare_guide.js — Patch 195 民生保障 · 办事指南中心
 * 支持：默认 8 分类 + 无限自定义分类 + 历史业务页「办事指南」自动归集 + 业务页只读直达定位（?cat=&from=&back=）
 * 点击卡片原地拉起 WordWorkbench 抽屉，零跨页跳转。
 */
(function (global) {
    'use strict';

    var CUSTOM_OPTION_VALUE = '__custom__';

    var state = {
        allItems: [],
        defaultCategories: Array.isArray(global.__WG_DEFAULT_CATEGORIES) ? global.__WG_DEFAULT_CATEGORIES.slice() : [],
        customCategories: [],
        categories: [],
        activeCat: '全部',
        searchQuery: '',
        referral: null
    };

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
        }
    }

    function pickErr(resp, fallback) {
        return (resp && (resp.msg || resp.message)) || fallback;
    }

    function apiFetch(url, opts) {
        opts = opts || {};
        opts.credentials = 'same-origin';
        var method = (opts.method || 'GET').toUpperCase();
        if (method !== 'GET' && method !== 'HEAD') {
            opts.headers = Object.assign({ 'X-CSRF-Token': csrfToken() }, opts.headers || {});
        }
        return fetch(url, opts).then(function (r) {
            if (r.status === 401) {
                global.location.href = '/auth/login';
                return null;
            }
            return r.json().catch(function () { return { success: false, msg: '响应解析失败' }; });
        }, function () {
            return { success: false, msg: '网络异常，请稍后重试' };
        });
    }

    function parseReferralFromUrl() {
        try {
            var sp = new URLSearchParams(global.location.search || '');
            var cat = (sp.get('cat') || '').trim();
            var from = (sp.get('from') || '').trim();
            var back = (sp.get('back') || '').trim();
            if (cat) {
                state.activeCat = cat;
            }
            if (from || (back && back.charAt(0) === '/')) {
                state.referral = {
                    cat: cat,
                    from: from || '业务台账页',
                    back: (back && back.charAt(0) === '/' && back.indexOf('//') !== 0) ? back : ''
                };
            }
        } catch (e) {
            // ignore URLSearchParams errors on legacy browsers
        }
    }

    function renderReferralBanner() {
        var banner = document.getElementById('wgReferralBanner');
        if (!banner) return;
        if (!state.referral) {
            banner.style.display = 'none';
            return;
        }
        banner.style.display = '';
        var textEl = document.getElementById('wgReferralText');
        if (textEl) {
            textEl.textContent = '已从「' + state.referral.from + '」只读直达' +
                (state.referral.cat ? ('，自动筛选至「' + state.referral.cat + '」分类') : '');
        }
        var backBtn = document.getElementById('wgReturnSourceBtn');
        if (backBtn) {
            if (state.referral.back) {
                backBtn.href = state.referral.back;
                backBtn.textContent = '返回「' + state.referral.from + '」';
                backBtn.style.display = '';
            } else {
                backBtn.style.display = 'none';
            }
        }
    }

    function populateCatSelect(sel, selectedVal) {
        if (!sel) return;
        var html = state.categories.map(function (c) {
            return '<option value="' + esc(c) + '">' + esc(c) + '</option>';
        }).join('') + '<option value="' + CUSTOM_OPTION_VALUE + '">+ 新建自定义分类...</option>';
        sel.innerHTML = html;
        if (selectedVal && state.categories.indexOf(selectedVal) !== -1) {
            sel.value = selectedVal;
        } else if (state.categories.length) {
            sel.value = state.categories[0];
        }
    }

    function renderCategoryTabs() {
        var wrap = document.getElementById('wgCategoryTabs');
        if (!wrap) return;
        var counts = { '全部': state.allItems.length };
        state.categories.forEach(function (c) { counts[c] = 0; });
        state.allItems.forEach(function (it) {
            var c = (it.category || '').trim() || '综合办事';
            counts[c] = (counts[c] || 0) + 1;
        });

        var cats = ['全部'].concat(state.categories);
        wrap.innerHTML = cats.map(function (c) {
            var on = state.activeCat === c ? ' is-active' : '';
            var label = c === '全部' ? '全部指南' : c;
            return '<button type="button" class="adr-seg-btn' + on + '" data-wg-cat="' + esc(c) + '">' +
                esc(label) + ' <span class="adr-seg-count">' + (counts[c] || 0) + '</span>' +
                '</button>';
        }).join('');

        var totalBadge = document.getElementById('wgTotalCountBadge');
        if (totalBadge) totalBadge.textContent = '共 ' + state.allItems.length + ' 份';

        var uploadSel = document.getElementById('wgUploadCatSelect');
        var targetUploadCat = (state.activeCat !== '全部' && state.categories.indexOf(state.activeCat) !== -1)
            ? state.activeCat
            : (uploadSel && uploadSel.value && uploadSel.value !== CUSTOM_OPTION_VALUE ? uploadSel.value : state.categories[0]);
        populateCatSelect(uploadSel, targetUploadCat);
    }

    function renderCustomCatList() {
        var box = document.getElementById('wgCustomCatList');
        if (!box) return;
        if (!state.customCategories.length) {
            box.innerHTML = '<span style="font-size:12.5px;color:var(--c-muted)">暂未添加自定义分类。无对应业务模块的专项办事指南，可在此新增分类后直接归档查看。</span>';
            return;
        }
        box.innerHTML = state.customCategories.map(function (c) {
            return '<span class="sc-badge" style="display:inline-flex;align-items:center;gap:6px;padding:4px 10px;font-size:12.5px">' +
                '<span>' + esc(c) + '</span>' +
                '<button type="button" data-del-custom-cat="' + esc(c) + '" style="border:none;background:none;padding:0;color:var(--c-muted);cursor:pointer;line-height:1" title="删除自定义分类">&times;</button>' +
                '</span>';
        }).join('');
    }

    function renderGrid() {
        var grid = document.getElementById('wgGrid');
        var stat = document.getElementById('wgStat');
        if (!grid) return;
        var q = state.searchQuery.trim().toLowerCase();
        var list = state.allItems.filter(function (it) {
            var cat = (it.category || '').trim() || '综合办事';
            if (state.activeCat !== '全部' && cat !== state.activeCat) return false;
            if (!q) return true;
            return (it.title || '').toLowerCase().indexOf(q) !== -1 ||
                (it.filename || '').toLowerCase().indexOf(q) !== -1 ||
                (it.excerpt || '').toLowerCase().indexOf(q) !== -1 ||
                cat.toLowerCase().indexOf(q) !== -1;
        });

        if (stat) stat.textContent = '当前显示 ' + list.length + ' 份办事指南（全库共 ' + state.allItems.length + ' 份）';
        if (!list.length) {
            grid.innerHTML = '<div class="adr-word-empty"><i class="bi bi-file-earmark-word d-block fs-4 mb-1"></i>当前分类或搜索条件下暂无办事指南，点击右上角「上传办事指南 (.docx)」即可新增。</div>';
            return;
        }

        grid.innerHTML = list.map(function (it) {
            var catBadge = '<span class="adr-badge">' + esc(it.category || '综合办事') + '</span>';
            var migBadge = it.migrated_from
                ? '<span class="wb-kind-badge wb-kind-badge--doc">原「' + esc(it.migrated_from) + '」归集</span>'
                : '';
            var updated = (it.updated_at || '').slice(0, 16) || '—';
            var excerpt = it.excerpt || '社区民生办事流程与材料清单，支持原地 A4 查阅、改字与导出打印';
            return '<article class="adr-word-card">' +
                '<div class="adr-word-card__head">' +
                    '<div class="adr-word-card__title">' +
                        '<span class="adr-word-card__icon"><i class="bi bi-file-earmark-word"></i></span>' +
                        '<span>' + esc(it.title || it.filename || '未命名指南') + '</span>' +
                    '</div>' +
                    '<div style="display:flex;align-items:center;gap:4px;flex-shrink:0">' + migBadge + catBadge + '</div>' +
                '</div>' +
                '<div class="adr-word-card__meta" style="line-height:1.5">' + esc(excerpt) + '</div>' +
                '<div class="adr-word-card__meta">更新时间：' + esc(updated) + ' · ' + (it.paragraphs_count || 0) + ' 段</div>' +
                '<div class="adr-word-card__ops">' +
                    '<button type="button" class="sc-btn sc-btn--primary sc-btn--sm" data-open-id="' + esc(it.id) + '" data-open-title="' + esc(it.title || it.filename || '') + '" data-open-kind="' + esc(it.doc_kind || 'document') + '">原地查阅 / 打印</button>' +
                    '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-meta-id="' + esc(it.id) + '">改分类</button>' +
                    '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-export-id="' + esc(it.id) + '" data-export-title="' + esc(it.title || it.filename || '办事指南') + '">导出 .docx</button>' +
                    '<button type="button" class="sc-btn sc-btn--secondary sc-btn--sm" data-del-id="' + esc(it.id) + '">删除</button>' +
                '</div>' +
            '</article>';
        }).join('');
    }

    function loadGuides() {
        return apiFetch('/word-form/api/welfare-guides').then(function (resp) {
            if (!resp || !resp.success || !resp.data) return;
            var d = resp.data;
            state.allItems = d.items || [];
            state.defaultCategories = d.default_categories || state.defaultCategories;
            state.customCategories = d.custom_categories || [];
            state.categories = d.categories || state.defaultCategories.slice();
            if (state.activeCat !== '全部' && state.categories.indexOf(state.activeCat) === -1) {
                state.categories.push(state.activeCat);
            }
            renderReferralBanner();
            renderCategoryTabs();
            renderCustomCatList();
            renderGrid();
        });
    }

    function quickExport(tid, title) {
        fetch('/word-form/api/export-docx', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
            body: JSON.stringify({ template_id: tid, module_key: 'welfare_guide', title: title, values: {} })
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
            a.download = (title || '办事指南').replace(/\.docx$/i, '') + '.docx';
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
        }).catch(function (err) {
            notify(err.message || '导出失败', 'warning');
        });
    }

    function openBootstrapModal(id) {
        var el = document.getElementById(id);
        if (!el || !global.bootstrap) return;
        global.bootstrap.Modal.getOrCreateInstance(el).show();
    }

    function hideBootstrapModal(id) {
        var el = document.getElementById(id);
        if (!el || !global.bootstrap) return;
        var inst = global.bootstrap.Modal.getInstance(el);
        if (inst) inst.hide();
    }

    function boot() {
        if (!document.getElementById('wgMainCard')) return;
        parseReferralFromUrl();
        loadGuides();

        var searchInput = document.getElementById('wgSearchInput');
        var clearSearchBtn = document.getElementById('wgClearSearchBtn');
        if (searchInput) {
            searchInput.addEventListener('input', function () {
                state.searchQuery = this.value || '';
                if (clearSearchBtn) clearSearchBtn.style.display = state.searchQuery ? '' : 'none';
                renderGrid();
            });
        }
        if (clearSearchBtn) {
            clearSearchBtn.addEventListener('click', function () {
                state.searchQuery = '';
                if (searchInput) searchInput.value = '';
                clearSearchBtn.style.display = 'none';
                renderGrid();
            });
        }

        var clearRefBtn = document.getElementById('wgClearReferralBtn');
        if (clearRefBtn) {
            clearRefBtn.addEventListener('click', function () {
                state.referral = null;
                state.activeCat = '全部';
                renderReferralBanner();
                renderCategoryTabs();
                renderGrid();
            });
        }

        var tabsWrap = document.getElementById('wgCategoryTabs');
        if (tabsWrap) {
            tabsWrap.addEventListener('click', function (e) {
                var btn = e.target.closest('[data-wg-cat]');
                if (!btn) return;
                state.activeCat = btn.getAttribute('data-wg-cat') || '全部';
                renderCategoryTabs();
                renderGrid();
            });
        }

        var uploadCatSel = document.getElementById('wgUploadCatSelect');
        var uploadCustomInput = document.getElementById('wgUploadCustomCatInput');
        if (uploadCatSel && uploadCustomInput) {
            var syncUploadCustom = function () {
                var isCustom = uploadCatSel.value === CUSTOM_OPTION_VALUE;
                uploadCustomInput.style.display = isCustom ? '' : 'none';
                if (isCustom) uploadCustomInput.focus();
            };
            uploadCatSel.addEventListener('change', syncUploadCustom);
            if (global.jQuery) global.jQuery(uploadCatSel).on('change', syncUploadCustom);
        }

        var uploadBtn = document.getElementById('wgUploadBtn');
        var fileInput = document.getElementById('wgFileInput');
        if (uploadBtn && fileInput) {
            uploadBtn.addEventListener('click', function () {
                if (uploadCatSel && uploadCatSel.value === CUSTOM_OPTION_VALUE) {
                    var customVal = (uploadCustomInput ? uploadCustomInput.value : '').trim();
                    if (!customVal) {
                        notify('请先输入自定义分类名称，再选择 .docx 文件上传', 'warning');
                        if (uploadCustomInput) uploadCustomInput.focus();
                        return;
                    }
                }
                fileInput.value = '';
                fileInput.click();
            });
            fileInput.addEventListener('change', function () {
                var f = this.files && this.files[0];
                if (!f) return;
                var cat = uploadCatSel ? uploadCatSel.value : '综合办事';
                if (cat === CUSTOM_OPTION_VALUE) {
                    cat = (uploadCustomInput ? uploadCustomInput.value : '').trim() || '综合办事';
                }
                var fd = new FormData();
                fd.append('file', f);
                fd.append('module_key', 'welfare_guide');
                fd.append('category', cat);
                apiFetch('/word-form/api/template/upload', { method: 'POST', body: fd }).then(function (resp) {
                    if (resp && resp.success) {
                        notify('已上传至「' + cat + '」办事指南', 'success');
                        if (uploadCustomInput) {
                            uploadCustomInput.value = '';
                            uploadCustomInput.style.display = 'none';
                        }
                        state.activeCat = cat;
                        loadGuides();
                    } else {
                        notify(pickErr(resp, '上传失败'), 'warning');
                    }
                });
            });
        }

        var openCatModal = function () {
            renderCustomCatList();
            openBootstrapModal('wgCustomCatModal');
        };
        var openCustomBtn = document.getElementById('wgOpenCustomCatBtn');
        var quickAddBtn = document.getElementById('wgQuickAddCatBtn');
        if (openCustomBtn) openCustomBtn.addEventListener('click', openCatModal);
        if (quickAddBtn) quickAddBtn.addEventListener('click', openCatModal);

        var addCatForm = document.getElementById('wgAddCatForm');
        if (addCatForm) {
            addCatForm.addEventListener('submit', function (e) {
                e.preventDefault();
                var inp = document.getElementById('wgNewCatInput');
                var name = (inp ? inp.value : '').trim();
                if (!name) return;
                apiFetch('/word-form/api/welfare-guides/categories', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: name })
                }).then(function (resp) {
                    if (resp && resp.success) {
                        if (inp) inp.value = '';
                        notify(resp.msg || ('已新增分类「' + name + '」'), 'success');
                        state.activeCat = name;
                        loadGuides();
                    } else {
                        notify(pickErr(resp, '新增分类失败'), 'warning');
                    }
                });
            });
        }

        var customCatList = document.getElementById('wgCustomCatList');
        if (customCatList) {
            customCatList.addEventListener('click', function (e) {
                var delBtn = e.target.closest('[data-del-custom-cat]');
                if (!delBtn) return;
                var name = delBtn.getAttribute('data-del-custom-cat');
                if (!name || !global.confirm('确认移除自定义分类「' + name + '」？该分类下的办事指南将移至「综合办事」，不会被删除。')) return;
                apiFetch('/word-form/api/welfare-guides/categories/delete', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: name })
                }).then(function (resp) {
                    if (resp && resp.success) {
                        if (state.activeCat === name) state.activeCat = '全部';
                        notify(resp.msg || '已移除自定义分类', 'success');
                        loadGuides();
                    } else {
                        notify(pickErr(resp, '移除失败'), 'warning');
                    }
                });
            });
        }

        var metaCatSel = document.getElementById('wgMetaCatSelect');
        var metaCustomWrap = document.getElementById('wgMetaCustomCatWrap');
        if (metaCatSel && metaCustomWrap) {
            var syncMetaCustom = function () {
                metaCustomWrap.style.display = metaCatSel.value === CUSTOM_OPTION_VALUE ? '' : 'none';
            };
            metaCatSel.addEventListener('change', syncMetaCustom);
            if (global.jQuery) global.jQuery(metaCatSel).on('change', syncMetaCustom);
        }

        var metaForm = document.getElementById('wgMetaForm');
        if (metaForm) {
            metaForm.addEventListener('submit', function (e) {
                e.preventDefault();
                var tid = document.getElementById('wgMetaDocId').value;
                var title = (document.getElementById('wgMetaTitleInput').value || '').trim();
                var cat = metaCatSel ? metaCatSel.value : '';
                if (cat === CUSTOM_OPTION_VALUE) {
                    cat = (document.getElementById('wgMetaCustomCatInput').value || '').trim();
                }
                if (!tid || !title || !cat) {
                    notify('请填写完整的文档名称与分类', 'warning');
                    return;
                }
                apiFetch('/word-form/api/template/' + encodeURIComponent(tid) + '/meta', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ title: title, category: cat, module_key: 'welfare_guide' })
                }).then(function (resp) {
                    if (resp && resp.success) {
                        hideBootstrapModal('wgMetaModal');
                        notify('已更新指南分类与名称', 'success');
                        loadGuides();
                    } else {
                        notify(pickErr(resp, '更新失败'), 'warning');
                    }
                });
            });
        }

        var grid = document.getElementById('wgGrid');
        if (grid) {
            grid.addEventListener('click', function (e) {
                var openBtn = e.target.closest('[data-open-id]');
                if (openBtn) {
                    var openId = openBtn.getAttribute('data-open-id');
                    if (global.WordWorkbench && typeof global.WordWorkbench.open === 'function') {
                        global.WordWorkbench.open({
                            moduleKey: 'welfare_guide',
                            moduleLabel: '民生保障 · 办事指南',
                            tplId: openId,
                            title: openBtn.getAttribute('data-open-title') || '',
                            docKind: openBtn.getAttribute('data-open-kind') || 'document'
                        });
                    } else {
                        global.location.href = '/word-form/?tpl_id=' + encodeURIComponent(openId);
                    }
                    return;
                }
                var metaBtn = e.target.closest('[data-meta-id]');
                if (metaBtn) {
                    var mid = metaBtn.getAttribute('data-meta-id');
                    var item = state.allItems.find(function (x) { return x.id === mid; });
                    if (!item) return;
                    document.getElementById('wgMetaDocId').value = item.id;
                    document.getElementById('wgMetaTitleInput').value = item.title || item.filename || '';
                    populateCatSelect(metaCatSel, item.category || '综合办事');
                    if (metaCustomWrap) metaCustomWrap.style.display = 'none';
                    var mcInp = document.getElementById('wgMetaCustomCatInput');
                    if (mcInp) mcInp.value = '';
                    openBootstrapModal('wgMetaModal');
                    return;
                }
                var expBtn = e.target.closest('[data-export-id]');
                if (expBtn) {
                    quickExport(expBtn.getAttribute('data-export-id'), expBtn.getAttribute('data-export-title') || '');
                    return;
                }
                var delBtn = e.target.closest('[data-del-id]');
                if (delBtn) {
                    var did = delBtn.getAttribute('data-del-id');
                    if (!global.confirm('确认删除该办事指南文档？删除后中心与业务页只读入口将同步移除。')) return;
                    apiFetch('/word-form/api/template/' + encodeURIComponent(did) + '/delete', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: '{}'
                    }).then(function (resp) {
                        if (resp && resp.success) {
                            notify('已删除办事指南', 'success');
                            loadGuides();
                        } else {
                            notify(pickErr(resp, '删除失败'), 'warning');
                        }
                    });
                }
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})(window);
