(function () {
$(function() {
    loadBackups();
    loadSettings();

    $('#settingsForm').on('submit', function(e) {
        e.preventDefault();
        var data = $(this).serialize();
        if (!$('#inputAutoBackup').is(':checked')) {
            data = data.replace('enable_auto=1', 'enable_auto=0');
            if (data.indexOf('enable_auto') === -1) data += '&enable_auto=0';
        }
        $.post('/backup/api/settings', data, function(resp) {
            if (resp.success) showToast(resp.msg, 'success');
            else showToast(resp.msg, 'danger');
        });
    });
});

function loadBackups() {
    $.getJSON('/backup/api/list', function(resp) {
        if (!resp.success) return;
        var html = '';
        var bytes = 0;
        $.each(resp.data, function(i, item) {
            bytes += (item.size || 0);
            var isLegacy = item.format === 'legacy' || (item.filename && item.filename.toLowerCase().endsWith('.db'));
            var fmtBadge = isLegacy
                ? '<span class="sc-badge sc-badge--muted" title="旧版明文 .db 仅支持下载与删除，不支持直接恢复">旧版 .db（仅下载）</span>'
                : '<span class="sc-badge sc-badge--success">加密包 (.wbak)</span>';
            var restoreBtn = isLegacy
                ? ''
                : '<button type="button" class="sc-btn sc-btn--text" onclick="restoreBackup(\'' + item.filename + '\')">还原</button>';
            html += '<tr>' +
                '<td>' + item.filename + '</td>' +
                '<td>' + fmtBadge + '</td>' +
                '<td>' + item.size_str + '</td>' +
                '<td>' + item.created_at + '</td>' +
                '<td>' +
                '<div class="sc-row-actions">' +
                '<a class="sc-btn sc-btn--text" href="/backup/api/download/' + item.filename + '">下载</a>' +
                restoreBtn +
                '<button type="button" class="sc-btn sc-btn--text is-danger" onclick="deleteBackup(\'' + item.filename + '\')">删除</button>' +
                '</div>' +
                '</td></tr>';
        });
        $('#backupBody').html(html || '<tr><td colspan="5" class="text-center text-muted">暂无备份文件</td></tr>');
        var count = resp.data ? resp.data.length : 0;
        $('#backupMeta').text('共 ' + count + ' 个 · 占用 ' + (bytes / 1048576).toFixed(1) + ' MB');
    });
}

function loadSettings() {
    $.getJSON('/backup/api/settings', function(resp) {
        if (!resp || !resp.success || !resp.data) return;
        var d = resp.data;
        $('#inputAutoBackup').prop('checked', String(d.enable_auto) === '1');
        $('#inputBackupTime').val(d.backup_time || '02:00');
        $('#inputRetentionDays').val(d.retention_days || '30');
    }).fail(function() {
        $('#inputBackupTime').val('02:00');
        $('#inputRetentionDays').val('30');
    });
}

function createBackup() {
    $.post('/backup/api/backup', function(resp) {
        if (resp.success) { loadBackups(); showToast(resp.msg, 'success'); }
        else { showToast(resp.msg, 'danger'); }
    });
}

function uploadAndRestore() {
    var file = $('#restoreFile')[0].files[0];
    if (!file) { showToast('请选择 .wbak 加密备份包', 'warning'); return; }
    if (!file.name.toLowerCase().endsWith('.wbak')) { showToast('仅支持 .wbak 加密备份包（旧版明文 .db 已废弃）', 'warning'); return; }
    var srcPwd = $('#restoreSourcePassword').val() || '';
    var localPwd = $('#restoreLocalPassword').val() || '';
    var preserveAccounts = $('#restorePreserveAccounts').is(':checked');
    var keyMetaEl = $('#restoreKeyMetaFile')[0];
    var keyMetaFile = keyMetaEl && keyMetaEl.files ? keyMetaEl.files[0] : null;
    if (keyMetaFile && !keyMetaFile.name.toLowerCase().endsWith('.json')) {
        showToast('附加的密钥元信息文件须为 key_meta.json', 'warning');
        return;
    }
    var accountNotice = preserveAccounts
        ? '将保留本机登录账号与角色'
        : '将用备份包覆盖本机登录账号与角色';
    var pwdNotice = localPwd ? '，并尝试保留本机原启动口令' : '';
    var confirmText = '确定要从上传的 .wbak 恢复吗？\n'
        + accountNotice + pwdNotice
        + '，其他业务数据将被覆盖，此操作不可撤销！';
    if (!confirm(confirmText)) return;
    var fd = new FormData();
    fd.append('file', file);
    fd.append('preserve_local_accounts', preserveAccounts ? '1' : '0');
    if (srcPwd) fd.append('source_password', srcPwd);
    if (localPwd) fd.append('local_password', localPwd);
    if (keyMetaFile) fd.append('key_meta_file', keyMetaFile);
    $.ajax({
        url: '/backup/api/restore-upload',
        type: 'POST',
        data: fd,
        processData: false,
        contentType: false,
        success: function(resp) {
            if (resp.success) {
                $('#restoreSourcePassword').val('');
                $('#restoreLocalPassword').val('');
                showToast(resp.msg, 'success');
                setTimeout(function() { location.href = '/auth/logout'; }, 2500);
            } else {
                showToast(resp.msg, 'danger');
                var code = resp.data && resp.data.error_code;
                if (code === 'NEED_SOURCE_PASSPHRASE' || code === 'WRONG_SOURCE_PASSPHRASE') {
                    $('#restoreSourcePassword').trigger('focus').trigger('select');
                } else if (code === 'WRONG_LOCAL_PASSPHRASE') {
                    $('#restoreLocalPassword').trigger('focus').trigger('select');
                } else if (code === 'LEGACY_NEED_KEY_META' || code === 'INVALID_KEY_META') {
                    $('#legacyKeyMetaDetails').prop('open', true);
                    $('#restoreKeyMetaFile').trigger('focus');
                }
            }
        },
        error: function() {
            showToast('上传恢复请求失败', 'danger');
        }
    });
}

function restoreBackup(filename) {
    if (!confirm('确定要从 ' + filename + ' 恢复数据库吗？\n当前数据将被覆盖，此操作不可撤销！')) return;
    $.post('/backup/api/restore/' + filename, function(resp) {
        if (resp.success) {
            showToast(resp.msg, 'success');
            setTimeout(function() { location.href = '/auth/logout'; }, 2000);
        } else {
            showToast(resp.msg, 'danger');
        }
    });
}

function deleteBackup(filename) {
    if (!confirm('确定要删除备份文件 ' + filename + ' 吗？')) return;
    $.post('/backup/api/delete/' + filename, function(resp) {
        if (resp.success) { loadBackups(); showToast(resp.msg, 'success'); }
        else { showToast(resp.msg, 'danger'); }
    });
}

function openClearDbModal() {
    $('#clearDbPassword').val('');
    $('#clearDbModal').modal('show');
}
$('#btnClearDbConfirm').on('click', function() {
    var pwd = $('#clearDbPassword').val();
    if (!pwd) { showToast('请输入登录密码确认', 'warning'); return; }
    if (!confirm('确认要清空所有业务数据吗？此操作不可恢复！')) return;
    $('#btnClearDbConfirm').prop('disabled', true).html('<span class="spinner-border spinner-border-sm"></span> 处理中...');
    $.post('/backup/api/clear-db', {password: pwd}, function(resp) {
        $('#clearDbModal').modal('hide');
        if (resp.success) {
            showToast(resp.msg, 'success');
            if (typeof loadBackups === 'function') loadBackups();
        } else {
            showToast(resp.msg, 'danger');
        }
    }).always(function() {
        $('#btnClearDbConfirm').prop('disabled', false).html('<i class="bi bi-check-lg"></i> 确认清空');
        $('#clearDbPassword').val('');
    });
});
$('#clearDbModal').on('hidden.bs.modal', function() {
    $('#clearDbPassword').val('');
});

// ── 024 IIFE 导出：SPA 每次进页在本作用域重放，仅以下符号对内联事件/外部全局可见 ──
window.createBackup = createBackup;
window.deleteBackup = deleteBackup;
window.openClearDbModal = openClearDbModal;
window.restoreBackup = restoreBackup;
window.uploadAndRestore = uploadAndRestore;
})();
