/* static/js/pages/system_update.js — Patch 196 系统更新前端交互
 * 默认零后台外网请求；管理员点击「检查更新」才请求 Gitee，升级后每 3 秒自动轮询新版本重连。
 */
(function (global) {
    'use strict';

    var latestInfo = null;
    var currentVersion = '';
    var deployRole = 'standalone';
    var initialBootId = '';
    var pollTimer = null;
    var MAX_POLL_ATTEMPTS = 100;
    var POLL_INTERVAL_MS = 3000;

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

    function makeAttemptId() {
        var rnd = Math.random().toString(36).slice(2, 10) +
            Math.random().toString(36).slice(2, 8);
        return 'p216-' + Date.now().toString(36) + '-' + rnd;
    }

    function buildInstallDiagnostic(lastRes) {
        if (!lastRes || typeof lastRes !== 'object') return '';
        var parts = [];
        if (lastRes.succeeded === false || lastRes.status === 'failed') {
            parts.push('安装流程未完成');
        } else if (lastRes.succeeded === true || lastRes.status === 'succeeded') {
            parts.push('安装流程已结束');
        }
        if (lastRes.exit_code !== undefined && lastRes.exit_code !== null) {
            parts.push('安装退出码：' + lastRes.exit_code);
        }
        if (lastRes.log_path) parts.push('日志：' + lastRes.log_path);
        if (lastRes.log_tail && lastRes.log_tail.length) {
            parts.push('日志摘要：' + lastRes.log_tail.slice(-4).join('；'));
        }
        return parts.length ? '（' + parts.join('；') + '）' : '';
    }

    function fmtSize(bytes) {
        var n = Number(bytes || 0);
        if (!n) return '—';
        if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(2) + ' MB';
        return (n / 1024).toFixed(1) + ' KB';
    }

    function apiFetch(url, opts) {
        opts = opts || {};
        opts.credentials = 'same-origin';
        var method = (opts.method || 'GET').toUpperCase();
        if (method !== 'GET' && method !== 'HEAD') {
            opts.headers = Object.assign({ 'X-CSRF-Token': csrfToken() }, opts.headers || {});
        }
        return fetch(url, opts).then(function (r) {
            return r.json().catch(function () { return { success: false, msg: '响应解析失败（HTTP ' + r.status + '）' }; });
        }, function () {
            return { success: false, network_error: true, msg: '网络异常，请检查服务端运行状态' };
        });
    }

    function renderBackups(items) {
        var box = document.getElementById('suBackupList');
        if (!box) return;
        if (!items || !items.length) {
            box.innerHTML = '<span style="color:var(--c-muted)">暂无升级前自动热备记录；首次执行系统更新时将自动生成。</span>';
            return;
        }
        box.innerHTML = '<div style="display:flex;flex-direction:column;gap:8px">' +
            items.map(function (b) {
                return '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 12px;border-radius:6px;background:var(--c-rail,#f8fafc);border:1px solid var(--c-line-2)">' +
                    '<span style="font-family:monospace;font-size:12.5px;color:var(--c-ink)">' + esc(b.filename) + '</span>' +
                    '<span style="font-size:12px;color:var(--c-muted)">' + esc(fmtSize(b.size_bytes)) + ' · ' + esc(b.created_at) + '</span>' +
                '</div>';
            }).join('') + '</div>';
    }

    function loadStatus() {
        apiFetch('/settings/api/update/status').then(function (resp) {
            if (!resp || !resp.success || !resp.data) return;
            var d = resp.data;
            currentVersion = d.current_version || '';
            initialBootId = d.boot_id || '';
            deployRole = d.deploy_role || 'standalone';
            renderBackups(d.backups || []);
        });
    }

    function showProgressModal(stepText) {
        var el = document.getElementById('suProgressModal');
        if (!el || !global.bootstrap) return;
        document.getElementById('suProgressDetail').textContent = stepText || '正在准备升级环境...';
        document.getElementById('suProgressFooter').style.display = 'none';
        global.bootstrap.Modal.getOrCreateInstance(el).show();
    }

    function hideProgressModal() {
        var el = document.getElementById('suProgressModal');
        if (!el || !global.bootstrap) return;
        var inst = global.bootstrap.Modal.getInstance(el);
        if (inst) inst.hide();
    }

    function finishPolling(ok, detail) {
        if (pollTimer) {
            clearTimeout(pollTimer);
            pollTimer = null;
        }
        document.getElementById('suStep1').style.color = 'var(--c-muted)';
        document.getElementById('suStep2').style.color = 'var(--c-muted)';
        document.getElementById('suStep3').style.color = ok ? 'var(--c-ink)' : '#b45309';
        document.getElementById('suStep3').style.fontWeight = '600';
        document.getElementById('suProgressTitle').textContent = ok ? '系统更新已完成' : '系统更新未完成';
        document.getElementById('suProgressDetail').textContent = detail;
        document.getElementById('suProgressFooter').style.display = 'flex';
        document.getElementById('suReloadBtn').textContent = ok ? '刷新进入新版本' : '刷新页面后重试';
    }

    function startReconnectPolling(targetVersion, attemptId) {
        if (pollTimer) {
            clearTimeout(pollTimer);
            pollTimer = null;
        }
        var attempts = 0;
        document.getElementById('suStep1').style.color = 'var(--c-muted)';
        document.getElementById('suStep2').style.color = 'var(--c-muted)';
        document.getElementById('suStep3').style.color = 'var(--c-ink)';
        document.getElementById('suStep3').style.fontWeight = '600';

        function schedule() {
            pollTimer = setTimeout(pollOnce, POLL_INTERVAL_MS);
        }

        function nextAttempt() {
            if (attempts >= MAX_POLL_ATTEMPTS) {
                finishPolling(false, '等待 5 分钟仍未检测到新版本服务上线。可能安装被取消、失败，或新服务端口未启动；请检查 Windows 服务状态与安装日志后重试。');
                return;
            }
            document.getElementById('suProgressDetail').textContent =
                '服务端正在重启覆盖文件，自动重连中（第 ' + attempts + ' 次检测）...';
            schedule();
        }

        function pollOnce() {
            pollTimer = null;
            attempts += 1;
            var verUrl = '/settings/api/update/version' +
                (attemptId ? ('?attempt_id=' + encodeURIComponent(attemptId)) : '');
            fetch(verUrl, {
                credentials: 'same-origin',
                cache: 'no-store'
            })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (resp) {
                    if (!resp || !resp.success || !resp.data) {
                        nextAttempt();
                        return;
                    }
                    var v = resp.data.version || '';
                    var bootId = resp.data.boot_id || '';
                    var lastRes = resp.data.last_install_result || null;
                    var matchedResult = Boolean(
                        attemptId &&
                        lastRes &&
                        String(lastRes.attempt_id || '') === String(attemptId)
                    );
                    var diag = matchedResult ? buildInstallDiagnostic(lastRes) : '';
                    if (matchedResult && lastRes.succeeded === false) {
                        finishPolling(false, '服务已恢复，但本次安装程序未成功完成，当前仍为 v' +
                            (v || '未知') + '。' + diag);
                        return;
                    }
                    var targetReached = Boolean(targetVersion) && v === targetVersion;
                    var versionChanged = Boolean(v && currentVersion && v !== currentVersion);
                    var restarted = Boolean(bootId && initialBootId && bootId !== initialBootId);
                    var offlineResultOk = Boolean(
                        !targetVersion && matchedResult && lastRes.succeeded === true
                    );
                    if (targetReached || offlineResultOk ||
                        (!targetVersion && !matchedResult && (versionChanged || restarted))) {
                        var extra = deployRole === 'primary'
                            ? '本机为主用服务器，请到备用服务器同样执行一次系统更新，保持双机版本一致。'
                            : '';
                        finishPolling(true, '服务端已重新上线，当前版本：v' + (v || '未知') + '。' + extra);
                        return;
                    }
                    if (targetVersion && restarted && v && v !== targetVersion) {
                        finishPolling(false, '服务已重新启动，但当前版本仍为 v' + v + '，未达到目标版本 v' + targetVersion + '。可能安装失败或已回滚。' + diag);
                        return;
                    }
                    nextAttempt();
                })
                .catch(function () {
                    nextAttempt();
                });
        }

        document.getElementById('suProgressDetail').textContent = '正在确认服务端重启状态...';
        schedule();
    }

    function boot() {
        if (!document.getElementById('suOnlineCard')) return;
        loadStatus();

        var checkBtn = document.getElementById('suCheckBtn');
        if (checkBtn) {
            checkBtn.addEventListener('click', function () {
                checkBtn.disabled = true;
                checkBtn.textContent = '正在检查...';
                apiFetch('/settings/api/update/check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
                    .then(function (resp) {
                        checkBtn.disabled = false;
                        checkBtn.textContent = '检查更新';
                        if (!resp || !resp.success || !resp.data) {
                            notify((resp && resp.msg) || '检查更新失败，请改用右侧离线升级包', 'warning');
                            return;
                        }
                        var d = resp.data;
                        latestInfo = d;
                        currentVersion = d.current_version || currentVersion;
                        initialBootId = d.boot_id || initialBootId;
                        deployRole = d.deploy_role || deployRole;
                        document.getElementById('suCheckHint').style.display = 'none';
                        document.getElementById('suCheckResult').style.display = '';
                        var channelMismatch = d.channel_match === false;
                        var securityBlocked = d.has_update && !d.security_ready;
                        var titleText = '';
                        var badgeText = '';
                        if (channelMismatch) {
                            titleText = '当前 ' + (d.requested_channel || 'stable') + ' 通道暂无可用更新（仓库最新为 ' +
                                (d.channel || '其他') + ' 通道 v' + d.latest_version + '）';
                            badgeText = '通道不匹配';
                        } else if (securityBlocked) {
                            titleText = '发现新版本 v' + d.latest_version + '，但更新清单未通过安全校验';
                            badgeText = '清单异常';
                        } else if (d.has_update) {
                            titleText = '发现新版本 v' + d.latest_version + '（' + (d.release_name || '') + '）';
                            badgeText = '可更新';
                        } else {
                            titleText = '当前已是最新版本（v' + d.current_version + '）';
                            badgeText = '已是最新';
                        }
                        document.getElementById('suResultTitle').textContent = titleText;
                        document.getElementById('suResultBadge').textContent = badgeText;
                        document.getElementById('suResultMeta').textContent =
                            '通道：' + (d.channel || '—') +
                            ' · 发布时间：' + (d.published_at || '—') +
                            ' · 体积：' + fmtSize(d.size_bytes) +
                            (d.sha256 ? (' · SHA256：' + d.sha256.slice(0, 12) + '…') : '');
                        var listEl = document.getElementById('suChangelogList');
                        var notes = d.changelog && d.changelog.length ? d.changelog : ['包含最新功能优化与稳定性修复'];
                        listEl.innerHTML = notes.map(function (ln) { return '<li>' + esc(ln) + '</li>'; }).join('');

                        var warnings = [];
                        if (channelMismatch) {
                            warnings.push('仓库最新发布不属于当前配置的 ' + (d.requested_channel || 'stable') + ' 通道，系统不会执行跨通道升级。');
                        }
                        if (d.manifest_error) warnings.push(d.manifest_error);
                        if (securityBlocked) warnings.push(d.security_error || '更新清单缺少必需的校验字段。');
                        var warningEl = document.getElementById('suManifestWarning');
                        if (warningEl) {
                            warningEl.textContent = warnings.join(' ');
                            warningEl.style.display = warnings.length ? '' : 'none';
                        }

                        var actionsEl = document.getElementById('suOnlineActions');
                        var manualLink = document.getElementById('suManualDownloadLink');
                        if (manualLink) manualLink.href = d.download_url || d.html_url || '#';
                        var applyBtn = document.getElementById('suApplyOnlineBtn');
                        if (applyBtn) applyBtn.style.display = d.has_update && d.security_ready ? '' : 'none';
                        if (actionsEl) actionsEl.style.display = d.has_update && (d.download_url || d.html_url) ? 'flex' : 'none';
                    });
            });
        }

        function hasDesktopRelaunchBridge() {
            return Boolean(
                global.pywebview &&
                global.pywebview.api &&
                typeof global.pywebview.api.arm_upgrade_relaunch === 'function'
            );
        }

        function armDesktopUpgradeRelaunch(targetVer, attemptId, launchData) {
            if (!hasDesktopRelaunchBridge()) return Promise.resolve({ ok: true, armed: false });
            var d = launchData || {};
            try {
                return Promise.resolve(
                    global.pywebview.api.arm_upgrade_relaunch(
                        targetVer || '',
                        attemptId || '',
                        d.progress_path || '',
                        d.result_path || '',
                        d.log_path || ''
                    )
                ).catch(function () {
                    return { ok: false, armed: false, reason: 'bridge-failed' };
                });
            } catch (err) {
                return Promise.resolve({ ok: false, armed: false, reason: 'bridge-failed' });
            }
        }

        function reportUpgradeWindowLaunch(armPromise) {
            return Promise.resolve(armPromise).then(function (armRes) {
                var detailEl = document.getElementById('suProgressDetail');
                if (!detailEl) return armRes;
                if (armRes && armRes.armed) {
                    detailEl.textContent = '独立更新进度窗已打开，本窗口即将关闭，请在进度窗中查看升级状态...';
                } else if (hasDesktopRelaunchBridge()) {
                    var reason = (armRes && armRes.reason) ? armRes.reason : 'unknown';
                    var errLog = (armRes && armRes.err_log) ? armRes.err_log : '';
                    detailEl.textContent = '未能拉起独立进度窗（' + reason + '）' +
                        (errLog ? ('，启动日志：' + errLog) : '') +
                        '，后台仍在静默升级并继续在此轮询状态...';
                }
                return armRes;
            }).catch(function () {
                var detailEl = document.getElementById('suProgressDetail');
                if (detailEl) {
                    detailEl.textContent = '未能拉起独立进度窗（bridge-failed），后台仍在静默升级并继续在此轮询状态...';
                }
                return { ok: false, armed: false, reason: 'bridge-failed' };
            });
        }

        var applyOnlineBtn = document.getElementById('suApplyOnlineBtn');
        if (applyOnlineBtn) {
            applyOnlineBtn.addEventListener('click', function () {
                if (!latestInfo || !latestInfo.download_url || !latestInfo.security_ready) return;
                var confirmMsg = hasDesktopRelaunchBridge()
                    ? '确认立即执行热备并升级至 v' + latestInfo.latest_version + '？下载校验完成后，软件将短暂关闭并弹出独立更新进度窗，升级完成后会询问您是否重新打开系统。'
                    : '确认立即执行热备并升级至 v' + latestInfo.latest_version + '？升级期间服务将短暂重启约 15–30 秒。';
                if (!global.confirm(confirmMsg)) return;
                var attemptId = makeAttemptId();
                applyOnlineBtn.disabled = true;
                showProgressModal('正在从 Gitee 下载安装包并校验文件头与 SHA256...');
                apiFetch('/settings/api/update/apply-online', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        target_version: latestInfo.latest_version,
                        attempt_id: attemptId
                    })
                }).then(function (resp) {
                    if (resp && resp.network_error) {
                        document.getElementById('suProgressDetail').textContent =
                            '连接已中断，升级进程可能已经启动，正在切换到独立升级进度窗...';
                        reportUpgradeWindowLaunch(
                            armDesktopUpgradeRelaunch(latestInfo.latest_version, attemptId, null)
                        );
                        startReconnectPolling(latestInfo.latest_version, attemptId);
                        return;
                    }
                    if (!resp || !resp.success) {
                        applyOnlineBtn.disabled = false;
                        hideProgressModal();
                        notify((resp && resp.msg) || '在线升级失败，请改用离线升级包', 'warning');
                        return;
                    }
                    if (resp.data && resp.data.launched === false) {
                        applyOnlineBtn.disabled = false;
                        hideProgressModal();
                        notify('服务端未成功拉起安装程序，请改用离线升级包或查看服务端日志', 'warning');
                        return;
                    }
                    var pollAttemptId = (resp.data && resp.data.attempt_id) || attemptId;
                    currentVersion = (resp.data && resp.data.current_version) || currentVersion;
                    initialBootId = (resp.data && resp.data.boot_id) || initialBootId;
                    document.getElementById('suProgressDetail').textContent =
                        '已完成校验与数据库热备（' + (resp.data && resp.data.backup_filename || '') + '），正在拉起独立更新进度窗...';
                    // Patch 217/218：仅在后端确认安装已拉起后弹出进度窗，并回显拉起结果。
                    reportUpgradeWindowLaunch(
                        armDesktopUpgradeRelaunch(latestInfo.latest_version, pollAttemptId, resp.data)
                    );
                    startReconnectPolling(latestInfo.latest_version, pollAttemptId);
                });
            });
        }

        var offlineForm = document.getElementById('suOfflineForm');
        if (offlineForm) {
            offlineForm.addEventListener('submit', function (e) {
                e.preventDefault();
                var fileInp = document.getElementById('suOfflineFile');
                var shaInp = document.getElementById('suOfflineSha256');
                if (!fileInp || !fileInp.files || !fileInp.files[0]) {
                    notify('请先选择 .exe 服务端安装包', 'warning');
                    return;
                }
                var shaValue = shaInp ? shaInp.value.trim() : '';
                if (!/^[0-9a-fA-F]{64}$/.test(shaValue)) {
                    notify('请填写与发布清单一致的 64 位 SHA256 校验值', 'warning');
                    if (shaInp) shaInp.focus();
                    return;
                }
                var offlineConfirmMsg = hasDesktopRelaunchBridge()
                    ? '确认校验该离线安装包、热备数据库并执行覆盖升级？校验完成后，软件将短暂关闭并弹出独立更新进度窗，升级完成后会询问您是否重新打开系统。'
                    : '确认校验该离线安装包、热备数据库并执行覆盖升级？';
                if (!global.confirm(offlineConfirmMsg)) return;
                var offlineAttemptId = makeAttemptId();
                var fd = new FormData();
                fd.append('file', fileInp.files[0]);
                fd.append('sha256', shaValue);
                fd.append('attempt_id', offlineAttemptId);
                var submitBtn = document.getElementById('suApplyOfflineBtn');
                if (submitBtn) submitBtn.disabled = true;
                showProgressModal('正在上传离线安装包并执行 MZ 头校验、SHA256 校验与 SQLite 热备...');
                apiFetch('/settings/api/update/status')
                    .then(function (statusResp) {
                        if (statusResp && statusResp.success && statusResp.data) {
                            currentVersion = statusResp.data.current_version || currentVersion;
                            initialBootId = statusResp.data.boot_id || initialBootId;
                        }
                        return apiFetch('/settings/api/update/apply-offline', { method: 'POST', body: fd });
                    })
                    .then(function (resp) {
                        if (resp && resp.network_error) {
                            document.getElementById('suProgressDetail').textContent =
                                '连接已中断，离线安装可能已经开始，正在切换到独立升级进度窗...';
                            reportUpgradeWindowLaunch(
                                armDesktopUpgradeRelaunch('offline', offlineAttemptId, null)
                            );
                            startReconnectPolling('', offlineAttemptId);
                            return;
                        }
                        if (!resp || !resp.success) {
                            if (submitBtn) submitBtn.disabled = false;
                            hideProgressModal();
                            notify((resp && resp.msg) || '离线安装校验失败', 'warning');
                            return;
                        }
                        if (resp.data && resp.data.launched === false) {
                            if (submitBtn) submitBtn.disabled = false;
                            hideProgressModal();
                            notify('服务端未成功拉起离线安装程序，请查看服务端日志后重试', 'warning');
                            return;
                        }
                        var offlinePollAttemptId = (resp.data && resp.data.attempt_id) || offlineAttemptId;
                        currentVersion = (resp.data && resp.data.current_version) || currentVersion;
                        initialBootId = (resp.data && resp.data.boot_id) || initialBootId;
                        document.getElementById('suProgressDetail').textContent =
                            '离线包校验通过并完成数据库热备（' + (resp.data && resp.data.backup_filename || '') + '），正在拉起独立更新进度窗...';
                        reportUpgradeWindowLaunch(
                            armDesktopUpgradeRelaunch('offline', offlinePollAttemptId, resp.data)
                        );
                        startReconnectPolling('', offlinePollAttemptId);
                    });
            });
        }

        var reloadBtn = document.getElementById('suReloadBtn');
        if (reloadBtn) {
            reloadBtn.addEventListener('click', function () {
                global.location.reload();
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})(window);
