/* domain_batch_import.js — 通用域 A1 异步批量导入前端辅助（医保/民政共用）
 * window.runDomainBatchImport({
 *   prefix, file, extraPayload, onProgress, onDone, onError
 * })
 */
(function () {
    'use strict';

    function _renderUnknownWarning(opts, headers) {
        var host = null;
        if (opts.warningHost) {
            host = document.querySelector(opts.warningHost);
        }
        if (!host) { host = document.getElementById('importUnknownWarn'); }
        if (!host) {
            var input = opts.file;
            var modal = input && input.closest ? input.closest('.modal, .sc-modal, .pw-modal') : null;
            host = modal && modal.querySelector('.modal-body, .sc-modal__body, .pw-modal__body');
        }
        if (!host) { return; }
        var box = host.querySelector('.sim-unknown-warn');
        if (!headers || !headers.length) {
            if (box) { box.remove(); }
            return;
        }
        if (!box) {
            box = document.createElement('div');
            box.className = 'sim-unknown-warn';
            host.insertBefore(box, host.firstChild);
        }
        box.textContent = '';
        var icon = document.createElement('i');
        icon.className = 'bi bi-exclamation-triangle';
        var lead = document.createElement('span');
        lead.textContent = ' 以下列未在本系统中找到对应字段，导入时将被忽略：';
        var names = document.createElement('strong');
        names.textContent = headers.slice(0, 12).join('、') +
            (headers.length > 12 ? ' 等 ' + headers.length + ' 列' : '');
        box.appendChild(icon);
        box.appendChild(lead);
        box.appendChild(names);
    }

    window.runDomainBatchImport = function (opts) {
        if (!opts || !opts.prefix || !opts.file) { return; }
        var prefix = opts.prefix.replace(/\/+$/, '');
        var fd = new FormData();
        fd.append('file', opts.file);
        if (opts.uploadFormFields) {
            $.each(opts.uploadFormFields, function (k, v) { fd.append(k, v); });
        }
        if (typeof opts.onProgress === 'function') {
            opts.onProgress(5, '正在上传并解析文件…');
        }
        $.ajax({
            url: prefix + '/api/import-upload',
            type: 'POST',
            data: fd,
            processData: false,
            contentType: false
        }).done(function (up) {
            if (!up || !up.success) {
                if (typeof opts.onError === 'function') { opts.onError((up && up.msg) || '解析失败'); }
                return;
            }
            var ud = up.data || {};
            var _uh = Array.isArray(ud.unknown_headers) ? ud.unknown_headers : [];
            _renderUnknownWarning(opts, _uh);
            if (_uh.length && typeof window.showToast === 'function') {
                var _uhText = _uh.slice(0, 8).join('、') + (_uh.length > 8 ? (' 等' + _uh.length + '列') : '');
                window.showToast('注意：以下表头未识别，导入时将被忽略：' + _uhText, 'warning');
            }
            var payload = Object.assign({ token: ud.token }, opts.extraPayload || {});
            if (typeof opts.onProgress === 'function') {
                opts.onProgress(10, '已解析 ' + (ud.row_count || 0) + ' 行，正在提交后台导入…');
            }
            $.ajax({
                url: prefix + '/api/import-execute',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(payload)
            }).done(function (ex) {
                if (!ex || !ex.success) {
                    if (typeof opts.onError === 'function') { opts.onError((ex && ex.msg) || '提交导入失败'); }
                    return;
                }
                var ed = ex.data || {};
                var taskId = ed.task_id;
                var batchId = ed.batch_id;
                if (!taskId) {
                    if (typeof opts.onDone === 'function') { opts.onDone(ed, null); }
                    return;
                }
                (function poll() {
                    $.getJSON(prefix + '/api/import-status/' + encodeURIComponent(taskId), function (st) {
                        var sd = (st && st.data) || {};
                        var pct = Math.max(10, Math.min(100, sd.progress || 10));
                        if (typeof opts.onProgress === 'function') {
                            opts.onProgress(pct, sd.result_summary || ('后台导入中（' + pct + '%）'));
                        }
                        if (sd.status === 'done' || sd.status === 'failed') {
                            $.getJSON(prefix + '/api/import-report/' + encodeURIComponent(batchId), function (rep) {
                                var rd = (rep && rep.data) || {};
                                var failedUrl = rd.fail_rows > 0
                                    ? (prefix + '/api/import-export-failed/' + encodeURIComponent(batchId))
                                    : '';
                                if (sd.status === 'failed' && typeof opts.onError === 'function') {
                                    opts.onError(sd.result_summary || '导入失败', rd, failedUrl);
                                } else if (typeof opts.onDone === 'function') {
                                    opts.onDone(rd, failedUrl);
                                }
                            });
                            return;
                        }
                        setTimeout(poll, 800);
                    }).fail(function () { setTimeout(poll, 1500); });
                })();
            }).fail(function (xhr) {
                var msg = (xhr.responseJSON && xhr.responseJSON.msg) || ('提交失败（' + xhr.status + '）');
                if (typeof opts.onError === 'function') {
                    xhr.__handled = true;   // 185：onError 已提示服务端原因（如 423 解锁指引），跳过全局 ajaxError 兜底防重复
                    opts.onError(msg);
                }
            });
        }).fail(function (xhr) {
            var msg = (xhr.responseJSON && xhr.responseJSON.msg) || ('上传失败（' + xhr.status + '）');
            if (typeof opts.onError === 'function') {
                xhr.__handled = true;   // 185：同上
                opts.onError(msg);
            }
        });
    };
})();
