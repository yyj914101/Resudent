(function () {
var permissionModules = {
    'resident': '居民管理', 'medical_insurance': '医保缴费',
    'dibao': '低保管理', 'disabled': '残疾管理',
    'care': '关爱对象', 'organization': '组织管理', 'party': '党员管理',
    'veteran': '退伍军人管理', 'subsidy': '补贴发放',
    'welfare': '公益岗', 'mediation': '综治管理',
    'todo': '待办提醒', 'certificate': '证明材料',
    'notice': '补贴公示', 'shop': '店铺信息',
    'death_report': '死亡上报', 'dict': '字典管理', 'dynatable': '台账建表',
    'report': '报表统计', 'reconcile': '名单对账', 'safety': '安全工作',
    'visit': '走访管理', 'warn': '到期预警',
    'pension': '养老保险',
    'election': '公共事务·选举',
    'demand': '民生诉求',
    'sanitation': '环卫工作',
    'civilization': '文明实践'
};
var permissionActions = {'view': '查看', 'add': '新增', 'edit': '编辑', 'delete': '删除', 'export': '导出'};
var actionKeys = ['view', 'add', 'edit', 'delete', 'export'];

var permissionGroups = [
    { id: 'general', name: '综合工作', modules: ['todo', 'certificate', 'notice', 'report', 'reconcile', 'dict', 'dynatable'] },
    { id: 'party', name: '党建工作', modules: ['organization', 'party', 'election', 'civilization'] },
    { id: 'livelihood', name: '民生保障', modules: ['medical_insurance', 'pension', 'dibao', 'disabled', 'care', 'veteran', 'subsidy', 'welfare', 'death_report', 'demand'] },
    { id: 'governance', name: '社区治理', modules: ['resident', 'mediation', 'safety', 'visit', 'warn', 'shop', 'sanitation'] }
];
var allModuleKeys = Object.keys(permissionModules);

var currentPerms = {};
var currentSpecial = {};
var showFineActions = false;

function esc(s) {
    return String(s == null ? '' : s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function isModFull(modKey) {
    for (var i = 0; i < actionKeys.length; i++) {
        if (!currentPerms[modKey + '.' + actionKeys[i]]) return false;
    }
    return true;
}

function isModAny(modKey) {
    for (var i = 0; i < actionKeys.length; i++) {
        if (currentPerms[modKey + '.' + actionKeys[i]]) return true;
    }
    return false;
}

function isGroupFull(grp) {
    for (var i = 0; i < grp.modules.length; i++) {
        if (!isModFull(grp.modules[i])) return false;
    }
    return true;
}

function isGroupAny(grp) {
    for (var i = 0; i < grp.modules.length; i++) {
        if (isModAny(grp.modules[i])) return true;
    }
    return false;
}

function buildPresetPerms(preset) {
    var p = {};
    if (preset === 'cadre') {
        allModuleKeys.forEach(function (m) {
            ['view', 'add', 'edit', 'export'].forEach(function (a) { p[m + '.' + a] = true; });
        });
    } else if (preset === 'readonly') {
        allModuleKeys.forEach(function (m) {
            p[m + '.view'] = true;
            p[m + '.export'] = true;
        });
    } else if (preset === 'livelihood') {
        permissionGroups[2].modules.forEach(function (m) {
            ['view', 'add', 'edit', 'export'].forEach(function (a) { p[m + '.' + a] = true; });
        });
        ['resident', 'todo', 'certificate'].forEach(function (m) { p[m + '.view'] = true; });
    } else if (preset === 'party') {
        permissionGroups[1].modules.forEach(function (m) {
            ['view', 'add', 'edit', 'export'].forEach(function (a) { p[m + '.' + a] = true; });
        });
        permissionGroups[0].modules.forEach(function (m) {
            p[m + '.view'] = true;
            p[m + '.export'] = true;
        });
    }
    return p;
}

var list = crudTable({
    endpoint: '/role-mgmt/api/list',
    columns: [
        {render: function(item) { return '<strong>' + esc(item.name) + '</strong>'; }},
        {field: 'description'},
        {field: 'user_count'},
        {render: function(item) {
            return item.is_system ? '<span class="sc-badge sc-badge--info">是</span>' : '<span class="sc-badge sc-badge--muted">否</span>';
        }},
        {field: 'created_at'},
        {render: function(item) {
            return '<div class="sc-row-actions">' +
                '<button class="sc-btn sc-btn--text" onclick="showEdit(' + item.id + ')">配置权限</button>' +
                '<button class="sc-btn sc-btn--text" onclick="showCopy(' + item.id + ')">复制</button>' +
                '<button class="sc-btn sc-btn--text is-danger" onclick="deleteRole(' + item.id + ')">删除</button>' +
                '</div>';
        }}
    ],
    pagesOf: function(resp) { return Math.ceil(resp.total / 15) || 1; },
    onLoaded: function(resp) { $('#pageStat').text('共 ' + (resp.total || 0) + ' 条 · 每页 15 条'); }
});

$(function() {
    list.reload();
    $('#searchForm').on('submit', function(e) { e.preventDefault(); list.reload(1); });
    $('#saveForm').on('submit', function(e) { e.preventDefault(); saveData(); });
    $('#copyForm').on('submit', function(e) { e.preventDefault(); copyRole(); });
    $(document).off('click.rolePermBatch').on('click.rolePermBatch', '[data-perm-batch]', handlePermissionBatch);
    $(document).off('click.rolePermAction').on('click.rolePermAction', '[data-perm-action]', handlePermissionAction);
    $(document).off('click.rolePreset').on('click.rolePreset', '[data-role-preset]', handleRolePreset);
    $(document).off('change.roleGrantAll').on('change.roleGrantAll', '#chkGrantAllPerms', handleGrantAllToggle);
    $(document).off('change.roleFineToggle').on('change.roleFineToggle', '#toggleFinePerms', handleFineToggle);
    $(document).off('input.roleModSearch').on('input.roleModSearch', '#roleModSearch', renderPermissions);
});

function showAdd() {
    $('#editId').val('');
    $('#saveForm')[0].reset();
    $('#roleModSearch').val('');
    showFineActions = false;
    $('#toggleFinePerms').prop('checked', false);
    $('#roleFineColBar').attr('hidden', true);
    $('#formTitle').text('新增角色');
    buildPermissions({});
    $('#formModal').modal('show');
}

function showEdit(id) {
    $.getJSON('/role-mgmt/api/list?page=1&limit=100', function(resp) {
        if (!resp.success) return;
        var item = resp.data.find(function(v) { return v.id === id; });
        if (!item) return;
        $('#saveForm [name="id"]').val(item.id);
        $('#saveForm [name="name"]').val(item.name);
        $('#saveForm [name="description"]').val(item.description);
        $('#roleModSearch').val('');
        showFineActions = false;
        $('#toggleFinePerms').prop('checked', false);
        $('#roleFineColBar').attr('hidden', true);
        buildPermissions(item.permissions || {});
        $('#formTitle').text('编辑角色');
        $('#formModal').modal('show');
    });
}

function buildPermissions(perms) {
    currentPerms = {};
    currentSpecial = {};
    if (perms && typeof perms === 'object') {
        if (perms.special && typeof perms.special === 'object' && !Array.isArray(perms.special)) {
            Object.keys(perms.special).forEach(function (sk) {
                currentSpecial[sk] = !!perms.special[sk];
            });
        }
        Object.keys(perms).forEach(function (k) {
            if (k === 'special' || k === '__schema_version__') return;
            if ((k === '*' || k.indexOf('.') > 0) && perms[k]) {
                currentPerms[k] = true;
            }
        });
    }
    renderPermissions();
}

function renderPermissions() {
    var kw = ($('#roleModSearch').val() || '').trim().toLowerCase();
    var html = '';

    permissionGroups.forEach(function (grp) {
        var visibleMods = grp.modules.filter(function (mk) {
            var label = permissionModules[mk] || mk;
            return !kw || label.toLowerCase().indexOf(kw) >= 0 || grp.name.toLowerCase().indexOf(kw) >= 0;
        });
        if (!visibleMods.length) return;

        var grpFull = isGroupFull(grp);
        var checkedMods = grp.modules.filter(isModAny).length;

        html += '<div class="sc-role-group">' +
            '<div class="sc-role-group__head">' +
                '<label class="sc-role-group__label">' +
                    '<input type="checkbox" class="sc-checkbox grp-master-cb" data-grp="' + grp.id + '"' + (grpFull ? ' checked' : '') + '>' +
                    '<span>' + esc(grp.name) + '</span>' +
                    '<span class="sc-role-group__hint">（勾选整组即赋予该板块全部权限）</span>' +
                '</label>' +
                '<span class="sc-badge ' + (grpFull ? 'sc-badge--info' : 'sc-badge--muted') + '">' + checkedMods + '/' + grp.modules.length + ' 模块已配</span>' +
            '</div>';

        if (!showFineActions) {
            html += '<div class="sc-role-mod-grid">';
            visibleMods.forEach(function (mk) {
                var full = isModFull(mk);
                var any = isModAny(mk);
                var cls = full ? ' is-full' : (any ? ' is-partial' : '');
                html += '<label class="sc-role-mod-card' + cls + '">' +
                    '<input type="checkbox" class="sc-checkbox mod-master-cb" data-mod="' + mk + '"' + (any ? ' checked' : '') + '>' +
                    '<span>' + esc(permissionModules[mk] || mk) + '</span>' +
                    (any && !full ? '<span class="sc-role-mod-card__tag">部分</span>' : '') +
                '</label>';
            });
            html += '</div></div>';
        } else {
            html += '<table class="sc-table sc-table--dense sc-perm-table"><thead><tr>' +
                '<th class="sc-table__th">勾选模块（即全权）</th>';
            actionKeys.forEach(function (ak) {
                html += '<th class="sc-table__th" style="width:58px;text-align:center">' + permissionActions[ak] + '</th>';
            });
            html += '</tr></thead><tbody>';
            visibleMods.forEach(function (mk) {
                var any = isModAny(mk);
                html += '<tr><td><label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;margin:0;font-weight:500">' +
                    '<input type="checkbox" class="sc-checkbox mod-master-cb" data-mod="' + mk + '"' + (any ? ' checked' : '') + '>' +
                    '<span>' + esc(permissionModules[mk] || mk) + '</span></label></td>';
                actionKeys.forEach(function (ak) {
                    var pk = mk + '.' + ak;
                    html += '<td style="text-align:center"><input type="checkbox" class="sc-checkbox perm-check" data-mod="' + mk + '" data-act="' + ak + '"' + (currentPerms[pk] ? ' checked' : '') + '></td>';
                });
                html += '</tr>';
            });
            html += '</tbody></table></div>';
        }
    });

    $('#permissionsContainer').html(html || '<div class="text-center text-muted py-4 small">没有匹配的业务模块</div>');

    // 设置半选状态
    permissionGroups.forEach(function (grp) {
        var el = $('#permissionsContainer .grp-master-cb[data-grp="' + grp.id + '"]')[0];
        if (el) el.indeterminate = !isGroupFull(grp) && isGroupAny(grp);
    });
    allModuleKeys.forEach(function (mk) {
        var el = $('#permissionsContainer .mod-master-cb[data-mod="' + mk + '"]')[0];
        if (el) el.indeterminate = !isModFull(mk) && isModAny(mk);
    });

    $('#permissionsContainer .grp-master-cb').on('change', function () {
        var gid = $(this).data('grp');
        var checked = $(this).prop('checked');
        var grp = permissionGroups.find(function (g) { return g.id === gid; });
        if (!grp) return;
        grp.modules.forEach(function (mk) {
            actionKeys.forEach(function (ak) {
                if (checked) currentPerms[mk + '.' + ak] = true;
                else delete currentPerms[mk + '.' + ak];
            });
        });
        renderPermissions();
    });

    $('#permissionsContainer .mod-master-cb').on('change', function () {
        var mk = $(this).data('mod');
        var checked = $(this).prop('checked');
        actionKeys.forEach(function (ak) {
            if (checked) currentPerms[mk + '.' + ak] = true;
            else delete currentPerms[mk + '.' + ak];
        });
        renderPermissions();
    });

    $('#permissionsContainer .perm-check').on('change', function () {
        var pk = $(this).data('mod') + '.' + $(this).data('act');
        if ($(this).prop('checked')) currentPerms[pk] = true;
        else delete currentPerms[pk];
        renderPermissions();
    });

    updatePermissionsInput();
}

function handleGrantAllToggle() {
    var checked = $(this).prop('checked');
    allModuleKeys.forEach(function (mk) {
        actionKeys.forEach(function (ak) {
            if (checked) currentPerms[mk + '.' + ak] = true;
            else delete currentPerms[mk + '.' + ak];
        });
    });
    renderPermissions();
}

function handleRolePreset() {
    var preset = $(this).data('role-preset');
    currentPerms = buildPresetPerms(preset);
    renderPermissions();
    showToast('已套用【' + $(this).text().trim() + '】权限模板', 'success');
}

function handleFineToggle() {
    showFineActions = $(this).prop('checked');
    if (showFineActions) $('#roleFineColBar').removeAttr('hidden');
    else $('#roleFineColBar').attr('hidden', true);
    renderPermissions();
}

function handlePermissionBatch() {
    var type = $(this).data('perm-batch');
    if (type === 'all') {
        allModuleKeys.forEach(function (mk) {
            actionKeys.forEach(function (ak) { currentPerms[mk + '.' + ak] = true; });
        });
    } else if (type === 'clear') {
        currentPerms = {};
    } else if (type === 'view-only') {
        currentPerms = {};
        allModuleKeys.forEach(function (mk) { currentPerms[mk + '.view'] = true; });
    }
    renderPermissions();
}

function handlePermissionAction() {
    var act = $(this).data('perm-action');
    var allOn = allModuleKeys.every(function (mk) { return !!currentPerms[mk + '.' + act]; });
    allModuleKeys.forEach(function (mk) {
        if (allOn) delete currentPerms[mk + '.' + act];
        else currentPerms[mk + '.' + act] = true;
    });
    renderPermissions();
}

function updatePermissionsInput() {
    var clean = {};
    var permCount = 0;
    Object.keys(currentPerms).forEach(function (k) {
        if (k === 'special' || k === '__schema_version__') return;
        if ((k === '*' || k.indexOf('.') > 0) && currentPerms[k]) {
            clean[k] = true;
            permCount++;
        }
    });
    clean.special = $.extend({}, currentSpecial);
    $('#permissionsInput').val(JSON.stringify(clean));

    var modCount = allModuleKeys.filter(isModAny).length;
    var totalPerms = allModuleKeys.length * actionKeys.length;
    $('#rolePermCounter').text('已选 ' + modCount + '/' + allModuleKeys.length + ' 模块 · ' + permCount + ' 项权限');

    var master = $('#chkGrantAllPerms')[0];
    if (master) {
        master.checked = (permCount === totalPerms);
        master.indeterminate = (permCount > 0 && permCount < totalPerms);
    }
}

function saveData() {
    updatePermissionsInput();
    $.post('/role-mgmt/api/save', $('#saveForm').serialize(), function(resp) {
        if (resp.success) {
            $('#formModal').modal('hide');
            list.reload();
            showToast(resp.msg, 'success');
        } else {
            showToast(resp.msg, 'danger');
        }
    });
}

function showCopy(id) {
    $('#copySourceId').val(id);
    $('#copyForm')[0].reset();
    $('#copyModal').modal('show');
}

function copyRole() {
    var id = $('#copySourceId').val();
    $.post('/role-mgmt/api/copy/' + id, $('#copyForm').serialize(), function(resp) {
        if (resp.success) {
            $('#copyModal').modal('hide');
            list.reload();
            showToast(resp.msg, 'success');
        } else {
            showToast(resp.msg, 'danger');
        }
    });
}

function deleteRole(id) {
    if (!confirm('确定要删除此角色吗？')) return;
    $.post('/role-mgmt/api/delete/' + id, function(resp) {
        if (resp.success) { list.reload(); showToast(resp.msg, 'success'); }
        else { showToast(resp.msg, 'danger'); }
    });
}

// ── 024 IIFE 导出：SPA 每次进页在本作用域重放，仅以下符号对内联事件/外部全局可见 ──
if (window.SC && window.SC.exportPageGlobals) { window.SC.exportPageGlobals({ deleteRole: deleteRole, showAdd: showAdd, showCopy: showCopy, showEdit: showEdit }); }
})();
