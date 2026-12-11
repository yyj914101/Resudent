/* civil_pages.js — 民政对象 10 页公共交互（059）
 * 只做两件事：
 *   1) 宽表列选择器：按表头生成下拉复选，显隐列并写 localStorage
 *   2) 渲染后保持显隐（tbody 由页面 JS 异步填充，用 MutationObserver 追平）
 * 列选择器默认列在模板上是 data-default-cols（用 | 分隔，空 = 全部显示）。
 * 依赖 jQuery；不依赖 Bootstrap JS 之外任何库。
 */
(function () {
    var LS_PREFIX = 'civil-cols:';

    function splitCols(s) {
        return String(s || '').split('|').map(function (x) { return x.trim(); }).filter(Boolean);
    }

    function initPicker($picker) {
        if ($picker.data('cp-init')) return;
        var $table = $picker.closest('.sc-card').find('table').first();
        if (!$table.length) return;
        $picker.data('cp-init', true);

        var key = String($picker.attr('data-col-picker-key') || 'civil');
        if (!$table.attr('id')) {
            $table.attr('id', 'civilTbl_' + key.replace(/[^a-zA-Z0-9_-]/g, '_'));
        }
        var defaults = splitCols($picker.attr('data-default-cols'));
        var $count = $picker.closest('.sc-table-toolbar').find('[data-col-count]');

        // Patch 188A: 收口至全站唯一 scColToggle（三行分组 + 即时生效 + 拖拽排序 + 按列名与表头签名持久化）
        if (typeof scColToggle !== 'undefined' && scColToggle.init) {
            scColToggle.init('#' + $table.attr('id'), {
                menuHost: $picker,
                countHost: $count,
                countAllVisible: true,
                storageKey: 'civil_col_' + key,
                toggleLabel: '列设置',
                defaultVisibleLabels: defaults
            });
        }
    }

    // ── 074 RC-07：工具条「重置」+ 右侧「共 N 人」────────────────────────
    // 重置不各页实现：清空工具条内 input/select 后点一次既有的查询入口（主按钮 / form submit），
    // 这样新增页面零改动即可复用。
    function initToolbarExtras() {
        $('[data-toolbar-reset]').each(function () {
            var $btn = $(this);
            if ($btn.data('tr-init')) return;
            $btn.data('tr-init', true);
            $btn.on('click', function () {
                var $tb = $btn.closest('.sc-toolbar');
                $tb.find('input.sc-input').val('');
                $tb.find('select.sc-select').prop('selectedIndex', 0);
                $tb.find('.sc-btn--primary').first().trigger('click');
            });
        });

        // 计数从分页统计「共 N 条 · 每页 M 条」抽 N —— 低保/残疾/特困列表一行即一人，口径一致
        var $count = $('[data-toolbar-count]').first();
        var $stat = $('#pageStat').first();
        if (!$count.length || !$stat.length) return;
        function syncCount() {
            var m = /共\s*([\d,]+)\s*条/.exec($stat.text() || '');
            $count.text(m ? '共 ' + m[1] + ' 人' : '');
        }
        syncCount();
        if (window.MutationObserver) {
            new MutationObserver(syncCount).observe($stat[0], { childList: true, characterData: true, subtree: true });
        }
    }

    $(function () {
        $('[data-col-picker-key]').each(function () { initPicker($(this)); });
        initToolbarExtras();
    });
})();


// 182：关爱对象 6 分类全局去重统计条与顶层胶囊计数公共刷新器
window.refreshCareGlobalStats = function (activeCat) {
    if (!$('#careGlobalStatsStrip').length && !$('#careTopTabs').length) return;
    $.get('/care/api/global-stats', function (r) {
        if (!r || !r.success || !r.data) return;
        var d = r.data, c = d.counts || {};
        $('#cgUnique').text((d.unique_persons || 0) + ' 人');
        $('#cgOverlap').text((d.overlap_count || 0) + ' 人次');
        $('#cgOverlapSub').text('各台账合计 ' + (d.raw_records || 0) + ' 条 · 交叉身份自动亮徽章');
        var fundTotal = (c.special || 0) + (c.child || 0);
        $('#cgFund').text(fundTotal + ' 条');
        $('#cgFundSub').text('特困供养 ' + (c.special || 0) + ' · 事实无人抚养 ' + (c.child || 0));
        var targetTotal = (c.elder || 0) + (c.dilemma || 0) + (c.migrant || 0) + (c.leftbehind || 0);
        $('#cgTarget').text(targetTotal + ' 条');
        ['special', 'child', 'elder', 'dilemma', 'migrant', 'leftbehind'].forEach(function (k) {
            $('#cnt-care-' + k).text(c[k] || 0);
        });
        var $sync = $('#elderSyncBar');
        if ($sync.length) {
            var cnt = Number(d.pending_special_elders_count || 0);
            if (activeCat === 'elder' && cnt > 0) {
                $('#elderSyncDesc').text('待引入 ' + cnt + ' 人：' + (d.pending_special_elders_preview || '') + '。引入后全局去重人数保持 ' + (d.unique_persons || 0) + ' 人不变。');
                $sync.removeClass('d-none');
            } else {
                $sync.addClass('d-none');
            }
        }
    });
};
