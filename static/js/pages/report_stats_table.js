(function () {
$(function() {
    $('#btnExportStats').on('click', function() {
        var btn = $(this).prop('disabled', true);
        var grid = $('select[name="grid"]').val() || '';
        $.ajax({
            url: '/report/export-excel',
            method: 'POST',
            contentType: 'application/json',
            data: JSON.stringify({ type: 'stats', grid: grid }),
            success: function(resp) {
                if (resp.success) {
                    window.location.href = resp.data.download_url;
                } else {
                    if (typeof showToast === 'function') { showToast(resp.msg || '导出失败', 'danger'); }
                    else if (window.console && console.warn) { console.warn('[report_stats_table]', resp.msg || '导出失败'); }
                }
            },
            error: function(xhr) {
                var msg = '导出失败';
                try { msg = JSON.parse(xhr.responseText).msg || msg; } catch(e) {} // responseText 非 JSON（如 500 HTML）时兜底默认 msg
                xhr.__handled = true;   // 已就地提示，跳过全局 ajaxError 兜底（否则弹两条）
                if (typeof showToast === 'function') { showToast(msg, 'danger'); }
                else if (window.console && console.warn) { console.warn('[report_stats_table]', msg); }
            },
            complete: function() { btn.prop('disabled', false); }
        });
    });
});
})();
