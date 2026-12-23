/**
 * Patch 221：顶栏常驻全局搜索实时候选下拉 + 居民个人全景 360° 聚合弹窗（方案 A）与独立页渲染器。
 */
(function () {
    'use strict';

    var state = {
        activeId: null,
        revealSensitive: false,
        items: [],
        highlightIdx: 0,
        debounceTimer: null,
        lastQuery: '',
        indexNotice: '',
        searchSeq: 0,
        modalSeq: 0,
        standaloneSeq: 0,
        lastFocused: null,
        eventsBound: false
    };

    function esc(v) {
        return String(v == null ? '' : v)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function fmtMoney(n) {
        var num = Number(n || 0);
        if (!isFinite(num)) num = 0;
        return '¥' + num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    function buildStatusCards(d) {
        var cards = [];

        // 1. 低保
        if (!d.dibao || !d.dibao.allowed) {
            cards.push(
                '<div class="sc-p360-status-card sc-p360-status-card--locked">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">是否低保</span><span class="sc-p360-pill sc-p360-pill--neutral">无权查看</span></div>' +
                '<div class="sc-p360-status-card__val" style="color:var(--c-muted);">已按角色权限隐藏</div>' +
                '<div class="sc-p360-status-card__sub">当前角色未授予低保模块查看权限</div></div>'
            );
        } else {
            var db = d.dibao;
            cards.push(
                '<div class="sc-p360-status-card">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">是否低保</span>' +
                '<span class="sc-p360-pill ' + (db.active ? 'sc-p360-pill--amber' : 'sc-p360-pill--neutral') + '">' + (db.active ? '低保在保' : '非低保') + '</span></div>' +
                '<div class="sc-p360-status-card__val">' + esc(db.active ? (db.level || '低保户') : '未纳入低保') + '</div>' +
                '<div class="sc-p360-status-card__sub">' + (db.active ? ('月补助 ' + fmtMoney(db.monthly_amount) + (db.payment_month ? ' · ' + esc(db.payment_month) : '')) : '无有效低保记录') + '</div></div>'
            );
        }

        // 2. 党员
        if (!d.party || !d.party.allowed) {
            cards.push(
                '<div class="sc-p360-status-card sc-p360-status-card--locked">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">是否党员</span><span class="sc-p360-pill sc-p360-pill--neutral">无权查看</span></div>' +
                '<div class="sc-p360-status-card__val" style="color:var(--c-muted);">已按角色权限隐藏</div>' +
                '<div class="sc-p360-status-card__sub">当前角色未授予党建模块查看权限</div></div>'
            );
        } else {
            var pt = d.party;
            cards.push(
                '<div class="sc-p360-status-card">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">是否党员</span>' +
                '<span class="sc-p360-pill ' + (pt.active ? 'sc-p360-pill--red' : 'sc-p360-pill--neutral') + '">' + (pt.active ? '中共党员' : '非党员') + '</span></div>' +
                '<div class="sc-p360-status-card__val">' + esc(pt.active ? (pt.branch || pt.party_status || '正式党员') : (pt.party_status || '群众')) + '</div>' +
                '<div class="sc-p360-status-card__sub">' + (pt.active ? ((pt.join_date ? '入党 ' + esc(pt.join_date) : '已登记党员档案') + (pt.fee_note ? ' · ' + esc(pt.fee_note) : '')) : '政治面貌：' + esc(pt.party_status || '群众')) + '</div></div>'
            );
        }

        // 3. 医保缴费
        if (!d.medical || !d.medical.allowed) {
            cards.push(
                '<div class="sc-p360-status-card sc-p360-status-card--locked">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">医保是否缴纳</span><span class="sc-p360-pill sc-p360-pill--neutral">无权查看</span></div>' +
                '<div class="sc-p360-status-card__val" style="color:var(--c-muted);">已按角色权限隐藏</div>' +
                '<div class="sc-p360-status-card__sub">当前角色未授予医保模块查看权限</div></div>'
            );
        } else {
            var md = d.medical;
            var medPill = !md.has_record ? 'sc-p360-pill--neutral' : (md.paid ? 'sc-p360-pill--green' : 'sc-p360-pill--red');
            var medTag = !md.has_record ? '无记录' : (md.paid ? '已缴纳' : '未缴纳');
            cards.push(
                '<div class="sc-p360-status-card">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">医保缴费' + (md.year ? '（' + esc(md.year) + '）' : '') + '</span>' +
                '<span class="sc-p360-pill ' + medPill + '">' + medTag + '</span></div>' +
                '<div class="sc-p360-status-card__val">' + esc(md.is_paid_text || medTag) + '</div>' +
                '<div class="sc-p360-status-card__sub">' + esc(md.has_record ? ((md.insurance_type || '城乡居民医保') + (md.state_paid_identity ? ' · ' + md.state_paid_identity : '')) : '暂未查询到医保台账') + '</div></div>'
            );
        }

        // 4. 农保 / 居保认证
        if (!d.pension || !d.pension.allowed) {
            cards.push(
                '<div class="sc-p360-status-card sc-p360-status-card--locked">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">农保是否认证</span><span class="sc-p360-pill sc-p360-pill--neutral">无权查看</span></div>' +
                '<div class="sc-p360-status-card__val" style="color:var(--c-muted);">已按角色权限隐藏</div>' +
                '<div class="sc-p360-status-card__sub">当前角色未授予养老保险查看权限</div></div>'
            );
        } else {
            var pn = d.pension;
            var penPill = pn.certified === true ? 'sc-p360-pill--green' : (pn.certified === false ? 'sc-p360-pill--red' : 'sc-p360-pill--neutral');
            var penTag = pn.certified === true ? '已认证' : (pn.certified === false ? '待认证' : (pn.has_record ? '已参保' : '无记录'));
            cards.push(
                '<div class="sc-p360-status-card">' +
                '<div class="sc-p360-status-card__top"><span class="sc-p360-status-card__label">农保 / 居保认证</span>' +
                '<span class="sc-p360-pill ' + penPill + '">' + penTag + '</span></div>' +
                '<div class="sc-p360-status-card__val">' + esc(pn.cert_status_text || penTag) + '</div>' +
                '<div class="sc-p360-status-card__sub">' + esc(pn.retire_nature || (pn.year ? (pn.year + '年度 · ' + (pn.is_paid_text || '已登记')) : '以养老保险/退休台账为准')) + '</div></div>'
            );
        }

        return '<div class="sc-p360-status-grid">' + cards.join('') + '</div>';
    }

    function buildDetailGrid(d) {
        var sub = d.subsidies || { allowed: false, items: [], total_amount: 0, hidden_sources: 0 };
        var subHtml = '';
        if (!sub.allowed) {
            subHtml =
                '<section class="sc-p360-card">' +
                '<div class="sc-p360-card__head"><div class="sc-p360-card__title">各类补贴类型与金额汇总</div><span class="sc-p360-pill sc-p360-pill--neutral">无权查看</span></div>' +
                '<div class="sc-p360-empty">当前角色未授予补贴相关模块查看权限，已自动隐藏资金明细。</div></section>';
        } else {
            var rows = (sub.items || []).map(function (it) {
                return '<tr>' +
                    '<td style="font-weight:600;color:var(--c-ink);">' + esc(it.type) + '</td>' +
                    '<td>' + esc(it.period || '—') + '</td>' +
                    '<td><span class="sc-p360-pill sc-p360-pill--blue">' + esc(it.status || '已登记') + '</span></td>' +
                    '<td class="sc-p360-num">' + fmtMoney(it.amount) + (it.unit && it.unit !== '元' ? '<span style="font-size:11px;color:var(--c-muted);font-weight:400;"> ' + esc(it.unit) + '</span>' : '') + '</td>' +
                    '<td style="text-align:right;"><a class="sc-btn sc-btn--text sc-btn--sm" href="' + esc(it.module_url || '/subsidy/') + '" data-p360-nav="1">去处理 →</a></td>' +
                    '</tr>';
            }).join('');
            var lockedNote = Number(sub.hidden_sources || 0) > 0
                ? '<div class="sc-p360-card__sub">部分未授权来源已隐藏，仅汇总当前角色可见台账</div>'
                : '<div class="sc-p360-card__sub">自动聚合低保、专项补贴、高龄、灵活就业、公益岗、残疾与优抚台账</div>';
            subHtml =
                '<section class="sc-p360-card">' +
                '<div class="sc-p360-card__head"><div><div class="sc-p360-card__title">各类补贴类型与金额汇总</div>' + lockedNote + '</div>' +
                '<div style="text-align:right;"><div style="font-size:11px;color:var(--c-muted);">已聚合补贴合计</div><div class="sc-p360-total">' + fmtMoney(sub.total_amount) + '</div></div></div>' +
                (rows
                    ? '<div style="overflow-x:auto;"><table class="sc-p360-table"><thead><tr><th>补贴类型</th><th>周期/年度</th><th>状态</th><th style="text-align:right;">金额</th><th style="text-align:right;">操作</th></tr></thead><tbody>' + rows + '</tbody></table></div>'
                    : '<div class="sc-p360-empty">当前暂未查询到该居民的补贴发放记录</div>') +
                '</section>';
        }

        var extraRows = (d.extras || []).map(function (ex) {
            return '<div class="sc-p360-kv__row"><span class="sc-p360-kv__k">' + esc(ex.label) + '</span><span class="sc-p360-kv__v">' + esc(ex.value || '—') + '</span></div>';
        }).join('');
        var extraHtml =
            '<section class="sc-p360-card">' +
            '<div class="sc-p360-card__head"><div><div class="sc-p360-card__title">其他保障与扩展标签</div><div class="sc-p360-card__sub">住址：' + esc(d.basic.address || '未登记') + '</div></div>' +
            '<a class="sc-btn sc-btn--text sc-btn--sm" href="/resident/?name=' + encodeURIComponent(d.basic.name || '') + '" data-p360-nav="1">居民管理 →</a></div>' +
            '<div class="sc-p360-card__body"><div class="sc-p360-kv">' + (extraRows || '<div class="sc-p360-empty">暂无扩展标签</div>') + '</div></div></section>';

        return '<div class="sc-p360-detail-grid">' + subHtml + extraHtml + '</div>';
    }

    function buildHeroHtml(d) {
        var b = d.basic;
        var idText = (state.revealSensitive && b.can_view_sensitive && b.id_card_full) ? b.id_card_full : (b.id_card_masked || '未登记');
        var phoneText = (state.revealSensitive && b.can_view_sensitive && b.phone_full) ? b.phone_full : (b.phone_masked || '未登记');
        var maskBtn = b.can_view_sensitive
            ? '<button type="button" class="sc-p360-mask-btn" data-p360-action="toggle-mask">' + (state.revealSensitive ? '隐藏' : '明文') + '</button>'
            : '';
        var family = d.family_members || [];
        var familyHtml = family.length
            ? '<div class="sc-p360-family"><span class="sc-p360-family__label">同户成员（' + family.length + ' 人，点击切换）：</span>' +
              family.map(function (m) {
                  return '<button type="button" class="sc-p360-member-chip' + (m.is_current ? ' is-current' : '') + '" data-p360-switch="' + m.id + '">' +
                      '<span>' + esc(m.name) + '</span><span style="font-size:11px;opacity:.78;">' + esc(m.relationship) + '</span></button>';
              }).join('') + '</div>'
            : '';

        return '<section class="sc-p360-hero">' +
            '<div class="sc-p360-hero__top">' +
            '<div class="sc-p360-hero__person">' +
            '<div class="sc-p360-avatar-lg">' + esc((b.name || '民').slice(0, 1)) + '</div>' +
            '<div>' +
            '<div class="sc-p360-name-row">' +
            '<span class="sc-p360-name">' + esc(b.name) + '</span>' +
            '<span class="sc-p360-pill sc-p360-pill--neutral">' + esc(b.gender || '—') + (b.age !== '' ? ' · ' + b.age + '岁' : '') + (b.nation ? ' · ' + esc(b.nation) : '') + '</span>' +
            (b.household_type ? '<span class="sc-p360-pill sc-p360-pill--blue">' + esc(b.household_type) + '</span>' : '') +
            (b.household_property ? '<span class="sc-p360-pill sc-p360-pill--amber">' + esc(b.household_property) + '</span>' : '') +
            (b.status && b.status !== 'normal' && b.status !== '在册' ? '<span class="sc-p360-pill sc-p360-pill--red">' + esc(b.status) + '</span>' : '') +
            '</div>' +
            '<div class="sc-p360-meta">' +
            '<span>户号：<b>' + esc(b.household_code || '—') + '</b>' + (b.relationship ? '（' + esc(b.relationship) + '）' : '') + '</span>' +
            '<span>所在组：<b>' + esc(b.village_group || '—') + '</b></span>' +
            '<span>身份证：<b>' + esc(idText) + '</b>' + maskBtn + '</span>' +
            '<span>电话：<b>' + esc(phoneText) + '</b></span>' +
            '</div></div></div></div>' +
            familyHtml + '</section>';
    }

    function renderIntoModal(d) {
        var body = document.getElementById('scResident360ModalBody');
        var subTag = document.getElementById('scResident360SubTag');
        var link = document.getElementById('scResident360StandaloneLink');
        if (!body) return;
        if (subTag) subTag.textContent = (d.basic.household_code ? '户号 ' + d.basic.household_code : '个人全景');
        if (link) link.setAttribute('href', '/resident/profile/' + d.basic.id);
        body.innerHTML = buildHeroHtml(d) + buildStatusCards(d) + buildDetailGrid(d);
    }

    function renderIntoStandalone(container, d) {
        var b = d.basic;
        var titleEl = document.getElementById('scStandaloneTitleName');
        if (titleEl) titleEl.textContent = (b.name || '居民') + ' · 个人全景档案';
        var idText = (state.revealSensitive && b.can_view_sensitive && b.id_card_full) ? b.id_card_full : (b.id_card_masked || '未登记');
        var phoneText = (state.revealSensitive && b.can_view_sensitive && b.phone_full) ? b.phone_full : (b.phone_masked || '未登记');
        var maskBtn = b.can_view_sensitive
            ? '<button type="button" class="sc-p360-mask-btn" data-p360-action="toggle-mask">' + (state.revealSensitive ? '隐藏' : '明文') + '</button>'
            : '';
        var family = d.family_members || [];

        container.innerHTML =
            '<div class="sc-p360-standalone-grid">' +
            '<aside class="sc-p360-rail">' +
            '<section class="sc-p360-card"><div class="sc-p360-card__body">' +
            '<div style="display:flex;align-items:center;gap:12px;margin-bottom:12px;">' +
            '<div class="sc-p360-avatar-lg">' + esc((b.name || '民').slice(0, 1)) + '</div>' +
            '<div><div class="sc-p360-name">' + esc(b.name) + '</div><div style="font-size:12.5px;color:var(--c-muted);">' + esc(b.gender || '—') + (b.age !== '' ? ' · ' + b.age + '岁' : '') + (b.nation ? ' · ' + esc(b.nation) : '') + '</div></div></div>' +
            '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px;">' +
            (b.household_type ? '<span class="sc-p360-pill sc-p360-pill--blue">' + esc(b.household_type) + '</span>' : '') +
            (b.household_property ? '<span class="sc-p360-pill sc-p360-pill--amber">' + esc(b.household_property) + '</span>' : '') +
            '</div>' +
            '<div class="sc-p360-kv">' +
            '<div class="sc-p360-kv__row"><span class="sc-p360-kv__k">户号</span><span class="sc-p360-kv__v">' + esc(b.household_code || '—') + (b.relationship ? '（' + esc(b.relationship) + '）' : '') + '</span></div>' +
            '<div class="sc-p360-kv__row"><span class="sc-p360-kv__k">所在组</span><span class="sc-p360-kv__v">' + esc(b.village_group || '—') + '</span></div>' +
            '<div class="sc-p360-kv__row"><span class="sc-p360-kv__k">身份证号</span><span class="sc-p360-kv__v">' + esc(idText) + maskBtn + '</span></div>' +
            '<div class="sc-p360-kv__row"><span class="sc-p360-kv__k">联系电话</span><span class="sc-p360-kv__v">' + esc(phoneText) + '</span></div>' +
            '<div class="sc-p360-kv__row"><span class="sc-p360-kv__k">现住址</span><span class="sc-p360-kv__v">' + esc(b.address || '—') + '</span></div>' +
            '</div></div></section>' +
            (family.length ? (
                '<section class="sc-p360-card"><div class="sc-p360-card__head"><div class="sc-p360-card__title">同户家庭成员（' + family.length + '）</div></div>' +
                '<div class="sc-p360-card__body" style="padding:8px;display:flex;flex-direction:column;gap:4px;">' +
                family.map(function (m) {
                    return '<button type="button" class="sc-gsearch-item' + (m.is_current ? ' is-highlighted' : '') + '" data-p360-switch="' + m.id + '">' +
                        '<div><div class="sc-gsearch-item__title">' + esc(m.name) + ' <span class="sc-p360-pill sc-p360-pill--neutral">' + esc(m.relationship) + '</span></div>' +
                        '<div class="sc-gsearch-item__meta">' + esc(m.gender || '—') + (m.age !== '' ? ' · ' + m.age + '岁' : '') + (m.household_type ? ' · ' + esc(m.household_type) : '') + '</div></div>' +
                        (m.is_current ? '<span class="sc-p360-pill sc-p360-pill--green">当前</span>' : '<span style="font-size:12px;color:var(--c-muted);">查看 →</span>') +
                        '</button>';
                }).join('') + '</div></section>'
            ) : '') +
            '</aside>' +
            '<div style="display:flex;flex-direction:column;gap:14px;min-width:0;">' +
            buildStatusCards(d) + buildDetailGrid(d) +
            '</div></div>';
    }

    function fetchProfile(residentId, revealSensitive, onSuccess, onError) {
        var url = '/resident/api/profile-360/' + encodeURIComponent(residentId);
        if (revealSensitive) url += '?reveal=1';
        else if (revealSensitive === false) url += '?reveal=0';
        fetch(url, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin'
        })
            .then(function (r) {
                return r.json().catch(function () {
                    return { success: false, message: r.ok ? '加载失败' : '请求被拒绝' };
                }).then(function (res) {
                    if (!r.ok) {
                        return { success: false, message: (res && res.message) || '请求被拒绝' };
                    }
                    return res;
                });
            })
            .then(function (res) {
                if (res && res.success && res.data) {
                    onSuccess(res.data);
                } else {
                    onError((res && res.message) || '加载失败');
                }
            })
            .catch(function () { onError('网络异常，请稍后重试'); });
    }

    function setModalOpen(modal, isOpen) {
        if (!modal) return;
        modal.classList.toggle('is-open', isOpen);
        modal.setAttribute('aria-hidden', isOpen ? 'false' : 'true');
        document.body.classList.toggle('sc-p360-body-lock', isOpen);
    }

    function focusModal(modal) {
        if (!modal) return;
        var target = modal.querySelector('.sc-p360-modal') || modal;
        if (target && typeof target.focus === 'function') {
            try { target.focus({ preventScroll: true }); } catch (e) { target.focus(); }
        }
    }

    function openModal(residentId, options) {
        options = options || {};
        var modal = document.getElementById('scResident360Modal');
        var body = document.getElementById('scResident360ModalBody');
        if (!modal || !body) return;
        if (!modal.classList.contains('is-open')) {
            var active = document.activeElement;
            var searchInput = document.getElementById('globalSearch');
            var fromSearchDropdown = !!(dropdownEl && dropdownEl.classList.contains('is-open'));
            if (
                searchInput
                && (
                    fromSearchDropdown
                    || (
                        active
                        && (
                            active === searchInput
                            || (
                                typeof active.closest === 'function'
                                && active.closest('#scGlobalSearchDropdown, .sc-topbar__search')
                            )
                        )
                    )
                )
            ) {
                active = searchInput;
            }
            state.lastFocused = active;
        }
        var reqReveal = options.preserveReveal ? state.revealSensitive : null;
        if (!options.preserveReveal) state.revealSensitive = false;
        state.activeId = residentId;
        var seq = ++state.modalSeq;
        closeDropdown();
        setModalOpen(modal, true);
        body.innerHTML = '<div class="sc-p360-loading">正在汇聚个人全景档案…</div>';
        fetchProfile(residentId, reqReveal, function (data) {
            if (seq !== state.modalSeq || !modal.classList.contains('is-open')) return;
            state.revealSensitive = !!(data && data.basic && data.basic.can_view_sensitive && (data.basic.id_card_full || data.basic.phone_full));
            renderIntoModal(data);
            focusModal(modal);
        }, function (msg) {
            if (seq !== state.modalSeq || !modal.classList.contains('is-open')) return;
            body.innerHTML = '<div class="sc-p360-empty">' + esc(msg) + '</div>';
            focusModal(modal);
        });
    }

    function closeModal() {
        var modal = document.getElementById('scResident360Modal');
        if (!modal || !modal.classList.contains('is-open')) return;
        state.modalSeq += 1;
        setModalOpen(modal, false);
        state.revealSensitive = false;
        state.activeId = null;
        if (state.lastFocused && typeof state.lastFocused.focus === 'function') {
            try { state.lastFocused.focus({ preventScroll: true }); } catch (e) { state.lastFocused.focus(); }
        }
        state.lastFocused = null;
    }

    function renderStandalone(container, residentId, revealMode) {
        if (!container) return;
        state.activeId = residentId;
        var reqReveal = (revealMode === undefined) ? null : revealMode;
        state.revealSensitive = (reqReveal === true);
        var seq = ++state.standaloneSeq;
        container.innerHTML = '<div class="sc-p360-loading">正在汇聚个人全景档案…</div>';
        fetchProfile(residentId, reqReveal, function (data) {
            if (seq !== state.standaloneSeq || !document.body.contains(container)) return;
            state.revealSensitive = !!(data && data.basic && data.basic.can_view_sensitive && (data.basic.id_card_full || data.basic.phone_full));
            renderIntoStandalone(container, data);
        }, function (msg) {
            if (seq !== state.standaloneSeq || !document.body.contains(container)) return;
            container.innerHTML = '<div class="sc-p360-empty">' + esc(msg) + '</div>';
        });
    }

    function initStandalone() {
        var box = document.getElementById('scProfile360Standalone');
        if (!box || box.dataset.p360Initialized === '1') return;
        var residentId = Number(box.getAttribute('data-resident-id') || 0);
        if (!residentId) return;
        box.dataset.p360Initialized = '1';
        renderStandalone(box, residentId, null);
    }

    // ===== 顶栏搜索框下拉控制 =====
    var dropdownEl = null;
    function ensureDropdown(form) {
        if (dropdownEl && dropdownEl.parentNode === form) return dropdownEl;
        dropdownEl = document.createElement('div');
        dropdownEl.className = 'sc-gsearch-dropdown';
        dropdownEl.id = 'scGlobalSearchDropdown';
        dropdownEl.innerHTML =
            '<div class="sc-gsearch-head"><span id="scGsearchCount">快捷检索</span><span>↑↓ 选择 · Enter 打开全景档案</span></div>' +
            '<div class="sc-gsearch-list" id="scGsearchList"></div>' +
            '<div class="sc-gsearch-foot"><span>点击成员即刻弹出 360° 全景聚合卡</span><span>ESC 关闭</span></div>';
        form.appendChild(dropdownEl);
        dropdownEl.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-gsearch-id]');
            if (!btn) return;
            openModal(Number(btn.getAttribute('data-gsearch-id')));
        });
        return dropdownEl;
    }

    function closeDropdown() {
        if (dropdownEl) dropdownEl.classList.remove('is-open');
    }

    function renderCandidates(form, query, items, indexStatus) {
        var dd = ensureDropdown(form);
        var countEl = dd.querySelector('#scGsearchCount');
        var listEl = dd.querySelector('#scGsearchList');
        state.items = items || [];
        state.highlightIdx = 0;
        state.indexNotice = (indexStatus && indexStatus.ready === false)
            ? (indexStatus.message || '片段索引尚未就绪')
            : '';
        if (countEl) {
            countEl.textContent = state.indexNotice || ('匹配到 ' + state.items.length + ' 位居民');
        }
        if (!state.items.length) {
            listEl.innerHTML = state.indexNotice
                ? '<div class="sc-gsearch-empty">' + esc(state.indexNotice) + '</div>'
                : '<div class="sc-gsearch-empty">未找到匹配「' + esc(query) + '」的居民记录</div>';
            dd.classList.add('is-open');
            return;
        }
        listEl.innerHTML = state.items.map(function (r, idx) {
            var pills = [];
            if (r.is_dibao) pills.push('<span class="sc-p360-pill sc-p360-pill--amber">低保</span>');
            if (r.is_party_member) pills.push('<span class="sc-p360-pill sc-p360-pill--red">党员</span>');
            if (r.household_type) pills.push('<span class="sc-p360-pill sc-p360-pill--blue">' + esc(r.household_type) + '</span>');
            return '<button type="button" class="sc-gsearch-item' + (idx === 0 ? ' is-highlighted' : '') + '" data-gsearch-id="' + r.id + '">' +
                '<div class="sc-gsearch-item__main">' +
                '<span class="sc-p360-avatar-sm">' + esc((r.name || '民').slice(0, 1)) + '</span>' +
                '<div style="min-width:0;">' +
                '<div class="sc-gsearch-item__title"><span>' + esc(r.name) + '</span>' +
                (r.relationship ? '<span class="sc-p360-pill sc-p360-pill--neutral">' + esc(r.relationship) + '</span>' : '') +
                '<span style="font-size:12px;font-weight:400;color:var(--c-muted);">' + esc(r.gender || '') + (r.age !== '' ? ' · ' + r.age + '岁' : '') + '</span></div>' +
                '<div class="sc-gsearch-item__meta">户号 ' + esc(r.household_code || '—') + ' · ' + esc(r.village_group || '—') + ' · ' + esc(r.id_card_masked || '') + '</div>' +
                '</div></div>' +
                '<div class="sc-gsearch-item__pills">' + pills.join('') + '</div></button>';
        }).join('');
        dd.classList.add('is-open');
    }

    function queryQuickSearch(form, q, autoOpenSingle) {
        var kw = (q || '').trim();
        state.lastQuery = kw;
        var seq = ++state.searchSeq;
        if (!kw) {
            closeDropdown();
            return;
        }
        if (state.abortCtrl) { try { state.abortCtrl.abort(); } catch (e) {} }
        state.abortCtrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
        fetch('/resident/api/quick-search?q=' + encodeURIComponent(kw) + '&limit=12', {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin',
            signal: state.abortCtrl ? state.abortCtrl.signal : undefined
        })
            .then(function (r) {
                if (!r.ok) return { success: false, data: [] };
                return r.json();
            })
            .then(function (res) {
                if (kw !== state.lastQuery || seq !== state.searchSeq) return;
                var items = (res && res.success && Array.isArray(res.data)) ? res.data : [];
                if (autoOpenSingle && items.length === 1) {
                    openModal(items[0].id);
                } else {
                    renderCandidates(form, kw, items, res && res.index_status);
                }
            })
            .catch(function (err) {
                if (err && err.name === 'AbortError') return;
                if (kw !== state.lastQuery || seq !== state.searchSeq) return;
                closeDropdown();
            });
    }

    function bindGlobalSearch() {
        var input = document.getElementById('globalSearch');
        if (!input || input.dataset.p360Bound) return;
        input.dataset.p360Bound = '1';
        var form = input.closest('form');
        if (!form) return;

        input.addEventListener('input', function () {
            clearTimeout(state.debounceTimer);
            var kw = input.value.trim();
            if (!kw) { closeDropdown(); return; }
            state.debounceTimer = setTimeout(function () {
                queryQuickSearch(form, kw, false);
            }, 300);
        });
        input.addEventListener('blur', function () {
            setTimeout(function () {
                if (!form.contains(document.activeElement)) closeDropdown();
            }, 0);
        });

        input.addEventListener('keydown', function (e) {
            if (!dropdownEl || !dropdownEl.classList.contains('is-open')) return;
            var btns = dropdownEl.querySelectorAll('.sc-gsearch-item');
            if (e.key === 'ArrowDown' && btns.length) {
                e.preventDefault();
                state.highlightIdx = (state.highlightIdx + 1) % btns.length;
                btns.forEach(function (b, i) { b.classList.toggle('is-highlighted', i === state.highlightIdx); });
            } else if (e.key === 'ArrowUp' && btns.length) {
                e.preventDefault();
                state.highlightIdx = (state.highlightIdx - 1 + btns.length) % btns.length;
                btns.forEach(function (b, i) { b.classList.toggle('is-highlighted', i === state.highlightIdx); });
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (state.items.length) {
                    var picked = state.items[state.highlightIdx] || state.items[0];
                    openModal(picked.id);
                } else {
                    queryQuickSearch(form, input.value.trim(), true);
                }
            } else if (e.key === 'Escape') {
                closeDropdown();
                input.blur();
            }
        });

        form.addEventListener('submit', function (e) {
            e.preventDefault();
            var kw = input.value.trim();
            if (!kw) return;
            if (dropdownEl && dropdownEl.classList.contains('is-open') && state.items.length) {
                var picked = state.items[state.highlightIdx] || state.items[0];
                openModal(picked.id);
                return;
            }
            queryQuickSearch(form, kw, true);
        });

        document.addEventListener('click', function (e) {
            if (form && !form.contains(e.target)) closeDropdown();
        });
    }

    function bindModalEvents() {
        if (state.eventsBound) return;
        state.eventsBound = true;
        var modal = document.getElementById('scResident360Modal');
        var closeBtn = document.getElementById('scResident360CloseBtn');
        var standLink = document.getElementById('scResident360StandaloneLink');
        if (closeBtn) closeBtn.addEventListener('click', closeModal);
        if (modal) {
            modal.addEventListener('click', function (e) {
                if (e.target === modal) { closeModal(); return; }
                var sw = e.target.closest('[data-p360-switch]');
                if (sw) { openModal(Number(sw.getAttribute('data-p360-switch'))); return; }
                var act = e.target.closest('[data-p360-action]');
                if (act && act.getAttribute('data-p360-action') === 'toggle-mask' && state.activeId) {
                    state.revealSensitive = !state.revealSensitive;
                    openModal(state.activeId, { preserveReveal: true });
                    return;
                }
                if (e.target.closest('[data-p360-nav="1"]')) closeModal();
            });
        }
        if (standLink) {
            standLink.addEventListener('click', function (e) {
                e.preventDefault();
                var href = standLink.getAttribute('href') || '#';
                closeModal();
                if (typeof window.loadPage === 'function') {
                    window.loadPage(href, true, false);
                } else {
                    window.location.href = href;
                }
            });
        }
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                closeModal();
                closeDropdown();
                return;
            }
            if (e.key !== 'Tab' || !modal || !modal.classList.contains('is-open')) return;
            var focusable = Array.prototype.slice.call(
                modal.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])')
            ).filter(function (el) {
                return el.offsetWidth > 0 || el.offsetHeight > 0 || el === document.activeElement;
            });
            if (!focusable.length) return;
            var first = focusable[0];
            var last = focusable[focusable.length - 1];
            if (!modal.contains(document.activeElement)) {
                e.preventDefault();
                first.focus();
                return;
            }
            if (e.shiftKey && document.activeElement === first) {
                e.preventDefault();
                last.focus();
            } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault();
                first.focus();
            }
        });

        // 独立页事件委托（支持 SPA 切换后依然生效）
        document.addEventListener('click', function (e) {
            var box = document.getElementById('scProfile360Standalone');
            if (!box || !box.contains(e.target)) return;
            var sw = e.target.closest('[data-p360-switch]');
            if (sw) {
                var nextId = Number(sw.getAttribute('data-p360-switch'));
                state.revealSensitive = false;
                box.setAttribute('data-resident-id', String(nextId));
                var nextUrl = '/resident/profile/' + nextId;
                if (window.history && window.history.pushState) {
                    window.history.pushState({ path: nextUrl }, '', nextUrl);
                }
                renderStandalone(box, nextId, null);
                return;
            }
            var act = e.target.closest('[data-p360-action]');
            if (act && act.getAttribute('data-p360-action') === 'toggle-mask' && state.activeId) {
                state.revealSensitive = !state.revealSensitive;
                renderStandalone(box, state.activeId, state.revealSensitive);
            }
        });
    }

    function init() {
        bindGlobalSearch();
        bindModalEvents();
        initStandalone();
    }

    window.ScResident360 = {
        openModal: openModal,
        closeModal: closeModal,
        renderStandalone: renderStandalone,
        initStandalone: initStandalone
    };

    document.addEventListener('sc:spa-content-loaded', function () {
        closeDropdown();
        bindGlobalSearch();
        initStandalone();
    });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
