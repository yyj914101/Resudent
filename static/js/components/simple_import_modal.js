/* Patch 191A + 191D：全站统一极简防呆导入弹窗增强器（SimpleImportModal）
 *
 * 自动渐进增强全站所有 .pw-modal 导入弹窗（覆盖 21 个业务台账页）：
 *   1) 拖拽区置顶，打开即见「把 Excel 拖进来」；
 *   2) 展示 1 行大白话安全提示（默认智能新增/更新，不删旧账）；
 *   3) 模板下载条收至弹窗底部左下角，正文零干扰；
 *   4) 导入模式单选卡（append/overwrite）、技术规则标签与次要字段自动折叠进「高级选项（一般不用点）▾」；
 *      标注 data-sim-keep="1" 的核心必选字段（如医保「参保险种」）保留在主区可见；
 *   5) 切换至覆盖（overwrite/replace）模式时，自动启用二次输入「确认清空」防误删护栏。
 *
 * 严格保留原有全部 DOM id、name 与各页既有提交事件，零回归破坏。
 */
(function (global) {
    'use strict';

    var GUARD_WORDS = ['确认清空', '确认覆盖'];

    // 各页真实主提交按钮（多数页是 type=button + 自绑 click，不能靠类型/类名猜；
    // 党员页的 .sc-btn--primary 实际是「关闭」，按类名猜会锁错按钮）。
    var SUBMIT_IDS = [
        'impSubmit', 'tImpSubmit', 'miImportSubmit', 'btnRpDoImport', 'shopImportSubmit',
        'btnImport', 'btnImportSubmit', 'btnYoushuImport', 'btnEsImport', 'btnSanImport',
        'btnVoterImportSubmit', 'btnRunRosterImport', 'btnMilitiaImportSubmit',
        'btnEmImportSubmit', 'devImportSubmit'
    ];

    // 除文件外的必填项（如医保「参保险种」、农保「导入批次」）不能折进高级选项，
    // 否则用户会看不见必填项而卡在提交。
    var KEEP_VISIBLE_FIELD_IDS = ['importType', 'importBatchInput', 'rpImportBatch'];

    var BODY_SELECTOR = '.sc-modal__body, .rp-modal__body';
    var FOOTER_SELECTOR = '.sc-modal__footer, .rp-modal__footer';
    var DROP_SELECTOR = '.pw-drop, .rq-drop-zone, .rp-drop-zone, [data-sim-drop]';
    var TPL_SELECTOR = '.pw-tplbar, .rp-tpl-bar';

    var SAFE_HTML = '<span aria-hidden="true">🔒</span><span>默认方式：<strong>按身份证号智能新增或更新</strong>（安全，不会删除已有台账记录）</span>';
    var DANGER_HTML = '<span aria-hidden="true">⚠️</span><span>当前已切至：<strong>覆盖更新模式</strong>（高风险，请谨慎确认）</span>';

    function isOverwriteRadio(radio) {
        if (!radio) return false;
        var v = String(radio.value || '').toLowerCase();
        return v === 'overwrite' || v === 'replace' || v === 'clear';
    }

    function findPrimarySubmit(modalRoot) {
        var foot = modalRoot.querySelector(FOOTER_SELECTOR);
        if (!foot) return null;
        for (var i = 0; i < SUBMIT_IDS.length; i++) {
            var el = foot.querySelector('#' + SUBMIT_IDS[i]);
            if (el) return el;
        }
        var byType = foot.querySelector('button[type="submit"]');
        if (byType) return byType;
        var primary = foot.querySelector('.sc-btn--primary:not([data-bs-dismiss])');
        if (primary && !/关闭|取消|完成/.test(String(primary.textContent || ''))) return primary;
        return null;
    }

    // 是否已选中待导入文件。三种既有实现都要认：
    //   ① input.files 有值（未走暂存的页面）；
    //   ② 共享 wireImportDropzone：暂存后清空 input，文件名落在 .pw-staged；
    //   ③ 党员 / 民兵 / 应急 / 退休页自管 state：只有「已选择：xxx」标题文本，input 可能为空。
    function hasPickedFile(modalRoot, fileInput) {
        if (fileInput && fileInput.files && fileInput.files.length > 0) return true;
        var staged = modalRoot.querySelector('.pw-staged');
        if (staged && !staged.classList.contains('d-none') &&
            staged.style.display !== 'none' &&
            String(staged.textContent || '').trim() !== '') {
            return true;
        }
        var titles = modalRoot.querySelectorAll(
            '.pw-drop__title, .pm-drop-zone__title, .rq-drop-zone__title, .rp-drop-zone__title, ' +
            '[id$="FileName"], [id$="Filename"]'
        );
        for (var i = 0; i < titles.length; i++) {
            if (String(titles[i].textContent || '').indexOf('已选择') !== -1) return true;
        }
        return false;
    }

    function hasKeepMarker(el) {
        if (!el || !el.getAttribute) return false;
        if (el.getAttribute('data-sim-keep') === '1') return true;
        return !!(el.querySelector && el.querySelector('[data-sim-keep="1"]'));
    }

    function containsKeepField(el) {
        for (var i = 0; i < KEEP_VISIBLE_FIELD_IDS.length; i++) {
            var id = KEEP_VISIBLE_FIELD_IDS[i];
            if (el.id === id || (el.querySelector && el.querySelector('#' + id))) return true;
        }
        return false;
    }

    function elementHidden(el) {
        if (!el) return true;
        if (el.classList.contains('d-none')) return true;
        if (el.hidden) return true;
        return !!(el.style && el.style.display === 'none');
    }

    function enhanceModal(pwModal) {
        if (!pwModal || pwModal.dataset.simEnhanced === '1') return;
        var body = pwModal.querySelector(BODY_SELECTOR);
        if (!body) return;
        var fileInput = body.querySelector('input[type="file"]');
        var dropZone = body.querySelector(DROP_SELECTOR);
        if (!fileInput && !dropZone) return;

        pwModal.dataset.simEnhanced = '1';
        pwModal.classList.add('sim-enhanced');

        var outerModal = pwModal.closest('.modal, .rp-modal-backdrop') || pwModal;
        var footer = pwModal.querySelector(FOOTER_SELECTOR);
        var submitBtn = findPrimarySubmit(pwModal);

        var directChildren = Array.prototype.slice.call(body.children);
        var fileBlock = null;
        var inputBlock = null;
        var stagedCandidates = [];
        var tplBar = null;
        var footTplBar = null;
        var advBlocks = [];

        // 党员页把模板下载放在页脚（<a class="pw-tplbar">），不在 body 内。
        if (footer) {
            var ft = footer.querySelector(TPL_SELECTOR);
            if (ft && (ft.matches('a[href]') || ft.querySelector('a[href]'))) footTplBar = ft;
        }

        directChildren.forEach(function (child) {
            if (child.classList.contains('pw-tplbar') || child.classList.contains('rp-tpl-bar')) {
                tplBar = child;
                return;
            }
            // 投放块以「可见拖拽区」为准：环卫页把隐藏 file input 直接挂在 body 下，
            // 按 contains(fileInput) 判断会把空 div 当成投放块置顶，拖拽区反而不动。
            if (dropZone && child.contains(dropZone)) {
                if (!fileBlock) fileBlock = child;
                return;
            }
            var cid = String(child.id || '').toLowerCase();
            if (cid.indexOf('result') !== -1 || cid.indexOf('progress') !== -1 ||
                cid.indexOf('report') !== -1 || child.classList.contains('alert')) {
                return;
            }
            // 暂存卡（.pw-staged）若与投放区平级，就紧跟投放区，避免选完文件后
            // 文件名沉到高级选项下面（嵌在投放块内的保持原位）。
            if (child.classList.contains('pw-staged') || cid.indexOf('staged') !== -1) {
                stagedCandidates.push(child);
                return;
            }
            if (hasKeepMarker(child) || containsKeepField(child)) return;
            if (fileInput && child.contains(fileInput)) {
                if (!inputBlock) inputBlock = child;
                return;
            }
            var hasRadios = !!child.querySelector('.pw-radios, input[type="radio"]');
            var isRuleChips = String(child.className || '').indexOf('rule-chips') !== -1;
            var isSheetBox = cid.indexOf('sheet') !== -1 ||
                String(child.className || '').indexOf('sheet') !== -1;
            var isSecField = child.classList.contains('sc-field') || isRuleChips;
            if (hasRadios || isSheetBox || isSecField) advBlocks.push(child);
        });

        // 只有隐藏 input、没有拖拽区时退化为原逻辑
        if (!fileBlock && inputBlock) fileBlock = inputBlock;
        var stagedBlock = null;
        for (var si = 0; si < stagedCandidates.length; si++) {
            if (!fileBlock || !fileBlock.contains(stagedCandidates[si])) {
                stagedBlock = stagedCandidates[si];
                break;
            }
        }

        // 1. 投放区置顶
        if (fileBlock && body.firstElementChild !== fileBlock) {
            body.insertBefore(fileBlock, body.firstElementChild);
        }
        if (stagedBlock) {
            body.insertBefore(stagedBlock, fileBlock ? fileBlock.nextSibling : body.firstElementChild);
        }

        // 2. 模板下载收至弹窗左下角（代理点击原 <a>，保留各页动态改 href 的契约）
        if (!tplBar && footTplBar) {
            var footLink = footTplBar.matches('a[href]') ? footTplBar : footTplBar.querySelector('a[href]');
            if (footLink) {
                footTplBar.classList.add('sim-tpl-orig');
                var quietBtn = document.createElement('a');
                quietBtn.className = 'sim-tpl-foot-btn';
                quietBtn.href = footLink.getAttribute('href') || '#';
                quietBtn.innerHTML = '<i class="bi bi-download" aria-hidden="true"></i><span>下载标准空白模板</span>';
                quietBtn.addEventListener('click', function (e) {
                    e.preventDefault();
                    footLink.click();
                });
                footer.insertBefore(quietBtn, footer.firstElementChild);
            }
        }
        if (tplBar && footer) {
            var origLink = tplBar.querySelector('a[href]');
            if (origLink) {
                tplBar.classList.add('d-none');
                var footBtn = document.createElement('button');
                footBtn.type = 'button';
                footBtn.className = 'sim-tpl-foot-btn';
                footBtn.innerHTML = '<i class="bi bi-download" aria-hidden="true"></i><span>下载标准空白模板</span>';
                footBtn.addEventListener('click', function () { origLink.click(); });
                footer.insertBefore(footBtn, footer.firstElementChild);
            }
        }

        // 3. 默认安全提示条
        var safeStrip = document.createElement('div');
        safeStrip.className = 'sim-safe-strip';
        safeStrip.innerHTML = SAFE_HTML;
        var afterDrop = stagedBlock ? stagedBlock.nextSibling : (fileBlock ? fileBlock.nextSibling : null);
        if (afterDrop) body.insertBefore(safeStrip, afterDrop);
        else if (fileBlock) body.appendChild(safeStrip);
        else body.insertBefore(safeStrip, body.firstElementChild);

        var advPanel = null;
        var advBtn = null;
        var advArrow = null;
        var dangerBox = null;
        var guardInput = null;
        var lockedByUs = false;

        // 4. 高级选项折叠（默认收起）
        if (advBlocks.length > 0) {
            var advWrap = document.createElement('div');
            advWrap.className = 'sim-adv-wrap';

            advBtn = document.createElement('button');
            advBtn.type = 'button';
            advBtn.className = 'sim-adv-toggle';
            advBtn.setAttribute('aria-expanded', 'false');
            advBtn.innerHTML = '<span>高级选项（一般不用点）</span><span class="sim-adv-arrow">▾</span>';
            advArrow = advBtn.querySelector('.sim-adv-arrow');

            advPanel = document.createElement('div');
            advPanel.className = 'sim-adv-panel d-none';
            advBlocks.forEach(function (blk) { advPanel.appendChild(blk); });

            // 折叠后原默认选中卡片的说明会消失，把「仅新增」说明提升为正文一行，
            // 用户仍能一眼看懂默认行为（环卫等页的原说明写在卡片里）。
            var appendCard = advPanel.querySelector('input[type="radio"][value="append"]');
            var hint = null;
            if (appendCard) {
                var cardLabel = appendCard.closest('.pw-radio-card');
                var desc = cardLabel && cardLabel.querySelector('.pw-radio-card__desc');
                var descText = desc ? String(desc.textContent || '').trim() : '';
                if (descText) {
                    hint = document.createElement('div');
                    hint.className = 'sim-safe-hint';
                    hint.textContent = '默认模式（仅新增）：' + descText;
                    body.insertBefore(hint, safeStrip.nextSibling);
                }
            }

            var radios = Array.prototype.slice.call(advPanel.querySelectorAll('input[type="radio"]'));
            if (radios.some(isOverwriteRadio)) {
                dangerBox = document.createElement('div');
                dangerBox.className = 'sim-danger-box d-none';
                dangerBox.innerHTML =
                    '<div>⚠️ 高风险操作：覆盖模式将改写或替换已有台账记录。请输入 <strong>确认清空</strong> 后方可继续：</div>' +
                    '<input type="text" class="sim-guard-input" placeholder="请输入：确认清空" autocomplete="off">';
                guardInput = dangerBox.querySelector('.sim-guard-input');
                advPanel.appendChild(dangerBox);
            }

            advWrap.appendChild(advBtn);
            advWrap.appendChild(advPanel);
            var advAnchor = hint ? hint.nextSibling : safeStrip.nextSibling;
            if (advAnchor) body.insertBefore(advWrap, advAnchor);
            else body.appendChild(advWrap);

            advBtn.addEventListener('click', function () {
                toggleAdvanced(advPanel.classList.contains('d-none'));
            });

            // 多工作表 / 工作表选择块在选完文件后才由页面解除 d-none；
            // 若它被折进高级选项，必须自动展开，否则用户看不到 Sheet 勾选而卡住。
            function sheetVisible() {
                var sheetBlock = advPanel.querySelector('[id*="heet"], [class*="sheet"]');
                return !!(sheetBlock && !elementHidden(sheetBlock));
            }
            var sheetWasVisible = sheetVisible();
            if (global.MutationObserver) {
                var sheetObserver = new MutationObserver(function () {
                    var nowVisible = sheetVisible();
                    if (nowVisible && !sheetWasVisible && advPanel.classList.contains('d-none')) {
                        toggleAdvanced(true);
                    }
                    sheetWasVisible = nowVisible;
                });
                sheetObserver.observe(advPanel, { attributes: true, attributeFilter: ['class', 'style', 'hidden'], subtree: true });
            }
        }

        function toggleAdvanced(open) {
            if (!advPanel) return;
            advPanel.classList.toggle('d-none', !open);
            if (advBtn) advBtn.setAttribute('aria-expanded', String(!!open));
            if (advArrow) advArrow.textContent = open ? '▴' : '▾';
        }

        function currentOverwriteSelected() {
            if (!advPanel) return false;
            return isOverwriteRadio(advPanel.querySelector('input[type="radio"]:checked'));
        }

        var syncing = false;

        function syncGuardState() {
            if (syncing) return;
            syncing = true;
            if (currentOverwriteSelected()) {
                safeStrip.classList.add('is-danger');
                safeStrip.innerHTML = DANGER_HTML;
                if (dangerBox) dangerBox.classList.remove('d-none');
                if (submitBtn) {
                    submitBtn.classList.add('sim-btn-danger');
                    var typed = guardInput ? String(guardInput.value || '').trim() : '';
                    var wantDisabled = !(hasPickedFile(pwModal, fileInput) &&
                        GUARD_WORDS.indexOf(typed) !== -1);
                    if (submitBtn.disabled !== wantDisabled) submitBtn.disabled = wantDisabled;
                    lockedByUs = true;
                }
            } else {
                safeStrip.classList.remove('is-danger');
                safeStrip.innerHTML = SAFE_HTML;
                if (dangerBox) dangerBox.classList.add('d-none');
                if (submitBtn) {
                    submitBtn.classList.remove('sim-btn-danger');
                    // 安全模式交还页面自身按钮态：只有当我们曾为口令门槛锁过按钮时才解锁，
                    // 绝不能把页面刚解禁的「开始导入」重新按回初始 disabled。
                    if (lockedByUs) {
                        if (pwModal.getAttribute('data-sim-manual-submit') !== '1') {
                            submitBtn.disabled = !hasPickedFile(pwModal, fileInput);
                        }
                        lockedByUs = false;
                    }
                }
            }
            syncing = false;
        }

        if (advPanel) {
            advPanel.addEventListener('change', function (e) {
                if (e.target && e.target.type === 'radio') syncGuardState();
            });
        }
        if (guardInput) guardInput.addEventListener('input', syncGuardState);
        if (fileInput) {
            fileInput.addEventListener('change', function () { setTimeout(syncGuardState, 0); });
        }
        if (dropZone) {
            dropZone.addEventListener('drop', function () { setTimeout(syncGuardState, 30); });
        }
        if (submitBtn && global.MutationObserver) {
            // 页面在选完文件后才解禁按钮；覆盖模式下要据此重算口令门槛。
            // 只监听 disabled 变化，避免与 syncGuardState 自身的写操作互相触发。
            var mo = new MutationObserver(function () {
                if (!currentOverwriteSelected()) return;
                var typed = guardInput ? String(guardInput.value || '').trim() : '';
                var wantDisabled = !(hasPickedFile(pwModal, fileInput) &&
                    GUARD_WORDS.indexOf(typed) !== -1);
                if (submitBtn.disabled !== wantDisabled) syncGuardState();
            });
            mo.observe(submitBtn, { attributes: true, attributeFilter: ['disabled'] });
        }

        // 5. 每次打开自动复位：收起高级选项、切回安全默认模式、清空口令
        function resetOnOpen() {
            if (advPanel) {
                toggleAdvanced(false);
                var allRadios = Array.prototype.slice.call(advPanel.querySelectorAll('input[type="radio"]'));
                var safeRadio = null;
                for (var ri = 0; ri < allRadios.length; ri++) {
                    if (String(allRadios[ri].value || '').toLowerCase() === 'append') {
                        safeRadio = allRadios[ri];
                        break;
                    }
                }
                if (!safeRadio) {
                    for (var rj = 0; rj < allRadios.length; rj++) {
                        if (!isOverwriteRadio(allRadios[rj])) { safeRadio = allRadios[rj]; break; }
                    }
                }
                if (safeRadio && !safeRadio.checked) safeRadio.checked = true;
            }
            if (guardInput) guardInput.value = '';
            lockedByUs = false;
            setTimeout(syncGuardState, 0);
        }

        if (global.jQuery) {
            global.jQuery(outerModal).on('show.bs.modal.sim191a', resetOnOpen);
        } else {
            outerModal.addEventListener('show.bs.modal', resetOnOpen);
        }

        // 退休人员等页面用自定义 .rp-modal-backdrop.is-open 打开，不触发 Bootstrap 事件；
        // 监听打开类跃迁，保证重新打开时同样复位。
        if (global.MutationObserver) {
            function modalIsOpen() {
                return outerModal.classList.contains('show') ||
                    outerModal.classList.contains('is-open') ||
                    outerModal.classList.contains('open') ||
                    outerModal.classList.contains('active');
            }
            var wasOpen = modalIsOpen();
            var openObserver = new MutationObserver(function () {
                var nowOpen = modalIsOpen();
                if (nowOpen && !wasOpen) resetOnOpen();
                wasOpen = nowOpen;
            });
            openObserver.observe(outerModal, { attributes: true, attributeFilter: ['class', 'style', 'aria-hidden'] });
        }
    }

    function enhanceAll(scope) {
        var root = scope || document;
        if (root.nodeType === 1 && root.matches && root.matches('.pw-modal')) enhanceModal(root);
        var list = root.querySelectorAll ? root.querySelectorAll('.pw-modal') : [];
        for (var i = 0; i < list.length; i++) enhanceModal(list[i]);
    }

    global.SimpleImportModal = { enhance: enhanceModal, enhanceAll: enhanceAll };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { enhanceAll(document); });
    } else {
        enhanceAll(document);
    }

    // 兼容 SPA 动态切换：任意 .modal 打开前巡检增强（幂等，已增强的跳过）
    if (global.jQuery) {
        global.jQuery(document).on('show.bs.modal.simAuto', '.modal', function () { enhanceAll(this); });
    }
    // SPA 异步注入的新弹窗（退休人员等自定义 backdrop）也要增强
    if (global.MutationObserver && document.body) {
        var scanTimer = null;
        var bodyObserver = new MutationObserver(function (mutations) {
            var found = false;
            for (var mi = 0; mi < mutations.length && !found; mi++) {
                var added = mutations[mi].addedNodes;
                for (var ni = 0; ni < added.length; ni++) {
                    var node = added[ni];
                    if (node.nodeType === 1 &&
                        ((node.matches && node.matches('.pw-modal')) ||
                         (node.querySelector && node.querySelector('.pw-modal')))) {
                        found = true;
                        break;
                    }
                }
            }
            if (found && !scanTimer) {
                scanTimer = setTimeout(function () {
                    scanTimer = null;
                    enhanceAll(document);
                }, 0);
            }
        });
        bodyObserver.observe(document.body, { childList: true, subtree: true });
    }
})(window);
