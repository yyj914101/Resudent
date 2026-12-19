(function () {
var tcp=1, tps=15, ttp=0, esvcDid=null, esvcCache={}, esvcName='';
var careTheadSig = '';
var curCat = (window.CARE_INITIAL_CAT && window.CARE_INITIAL_CAT !== 'all') ? window.CARE_INITIAL_CAT : (window.CARE_INITIAL_CAT === 'all' ? '' : 'elder');

function _ex(x, k) { return (x.ext && x.ext[k] !== undefined && x.ext[k] !== null) ? x.ext[k] : ''; }
function _phCell(v) { return window.scPhone ? window.scPhone.cell(v || '') : esc(v || '—'); }
function _badgesHtml(x) {
    var out = '';
    if (x.linked_resident === false) out += ' <span class="sc-badge sc-badge--warning">待关联主档</span>';
    if (x.cross_badges && x.cross_badges.length) {
        out += ' ' + x.cross_badges.map(function (b) { return '<span class="sc-badge sc-badge--info">' + esc(b) + '</span>'; }).join(' ');
    }
    return out;
}
function _actionsHtml(x) {
    return '<span class="sc-row-actions">' +
        (x.target_type === '老人' ? '<button type="button" class="sc-btn sc-btn--text btn-svc" rid="' + x.id + '" data-name="' + escAttr(x.name) + '" title="服务事项" aria-label="服务事项"><i class="bi bi-clipboard-check"></i></button>' : '') +
        '<button type="button" class="sc-btn sc-btn--text is-danger btn-del" rid="' + x.id + '" title="删除" aria-label="删除"><i class="bi bi-trash"></i></button>' +
        '</span>';
}

var LEDGER_SCHEMAS = {
    elder: {
        title: '特殊困难老年人基础信息台账（专属视图）',
        hint: '兼容 60+ 摸排表与基础信息台账 · 身份证已脱敏保护 · 支持从特困供养一键引入 60+ 老人',
        cols: [
            { l: '姓名', r: function (x) { return '<strong>' + esc(x.name) + '</strong>' + _badgesHtml(x); } },
            { l: '性别', r: function (x) { return esc(x.gender || _ex(x, 'gender') || '—'); } },
            { l: '年龄', cls: 'text-center', r: function (x) { return x.age != null && x.age !== '' ? esc(x.age) : '—'; } },
            { l: '身份证号', r: function (x) { return esc(x.id_card || '—'); } },
            { l: '村(社区)', r: function (x) { return esc(x.village_group || '—'); } },
            { l: '对象类型', r: function (x) { return esc(_ex(x, 'obj_type') || x.elder_type || '—'); } },
            { l: '能力程度', r: function (x) { return esc(_ex(x, 'ability_level') || '—'); } },
            { l: '经济情况', r: function (x) { return esc(_ex(x, 'economy_status') || '—'); } },
            { l: '是否重点对象', r: function (x) { return esc(_ex(x, 'is_key_target') || '—'); } },
            { l: '走访次数', cls: 'text-center', r: function (x) { return esc(_ex(x, 'visit_count') || '0'); } },
            { l: '联系电话', r: function (x) { return _phCell(x.phone || _ex(x, 'contact_phone')); } },
            { l: '家庭住址', r: function (x) { return esc(_ex(x, 'residence_address') || x.grid || '—'); } },
            { l: '备注', r: function (x) { return esc(_ex(x, 'remark') || '—'); } },
            { l: '服务事项', r: function (x) { return esc(x.service_item || '—') + ((Number(x.service_count) || 0) > 1 ? ' <span class="sc-badge sc-badge--muted">' + Number(x.service_count) + ' 项</span>' : ''); } },
            { l: '操作', r: _actionsHtml }
        ]
    },
    dilemma: {
        title: '困境儿童花名册（专属视图）',
        hint: '保留身份证号、网格员与儿童主任双走访人及备注',
        cols: [
            { l: '姓名', r: function (x) { return '<strong>' + esc(x.name) + '</strong>' + _badgesHtml(x); } },
            { l: '性别', r: function (x) { return esc(x.gender || _ex(x, 'gender') || '—'); } },
            { l: '身份证号', r: function (x) { return esc(x.id_card || '—'); } },
            { l: '出生年月', r: function (x) { return esc(_ex(x, 'birth_ym') || x.birth_date || '—'); } },
            { l: '儿童类别', r: function (x) { return esc(_ex(x, 'child_cat') || x.child_type || '困境'); } },
            { l: '网格员走访(监委主任)', r: function (x) { return esc(_ex(x, 'grid_worker') || '—'); } },
            { l: '儿童主任走访', r: function (x) { return esc(_ex(x, 'child_director') || '—'); } },
            { l: '户籍地址', r: function (x) { return esc(_ex(x, 'reg_address') || x.village_group || '—'); } },
            { l: '联系电话', r: function (x) { return _phCell(x.phone || _ex(x, 'contact_phone')); } },
            { l: '备注', r: function (x) { return esc(_ex(x, 'remark') || '—'); } },
            { l: '监护同意', r: function (x) { return x.guardian_consent === '待补录' ? '<span class="sc-badge sc-badge--warning">待补录</span>' : '<span class="sc-badge sc-badge--success">已同意</span>'; } },
            { l: '操作', r: _actionsHtml }
        ]
    },
    migrant: {
        title: '流动儿童摸排信息表（41 列全量展开 · 左右冻结）',
        hint: '支持独立建档，敏感证件信息已脱敏保护',
        cols: [
            { l: '姓名', r: function (x) { return '<strong>' + esc(x.name) + '</strong>' + _badgesHtml(x); } },
            { l: '身份证号', r: function (x) { return esc(x.id_card || '—'); } },
            { l: '儿童性别', r: function (x) { return esc(x.gender || _ex(x, 'gender') || '—'); } },
            { l: '民族', r: function (x) { return esc(_ex(x, 'nation') || '—'); } },
            { l: '居住登记', r: function (x) { return esc(_ex(x, 'reg_status') || '—'); } },
            { l: '共同居住人', r: function (x) { return esc(_ex(x, 'cohabitant') || '—'); } },
            { l: '户籍地址', r: function (x) { return esc(_ex(x, 'reg_address') || '—'); } },
            { l: '现住址', r: function (x) { return esc(_ex(x, 'residence_address') || '—'); } },
            { l: '居住类型', r: function (x) { return esc(_ex(x, 'live_type') || '—'); } },
            { l: '离开户籍地日期', r: function (x) { return esc(_ex(x, 'leave_date') || '—'); } },
            { l: '搬入居住地日期', r: function (x) { return esc(_ex(x, 'move_date') || '—'); } },
            { l: '儿童现状', r: function (x) { return esc(_ex(x, 'child_status') || x.difficulty_reason || '—'); } },
            { l: '就读学校', r: function (x) { return esc(x.school || '—'); } },
            { l: '健康状况', r: function (x) { return esc(_ex(x, 'health_status') || '—'); } },
            { l: '学业状况', r: function (x) { return esc(_ex(x, 'study_status') || '—'); } },
            { l: '就学状况', r: function (x) { return esc(_ex(x, 'edu_stage') || '—'); } },
            { l: '是否寄宿', r: function (x) { return esc(_ex(x, 'is_boarding') || '—'); } },
            { l: '0-6岁健康管理', r: function (x) { return esc(_ex(x, 'health_0_6') || '—'); } },
            { l: '0-36月龄中医药', r: function (x) { return esc(_ex(x, 'tcm_0_36') || '—'); } },
            { l: '纳入医保', r: function (x) { return esc(_ex(x, 'medical_insured') || '—'); } },
            { l: '家庭生活情况', r: function (x) { return esc(_ex(x, 'family_life') || x.difficulty_reason || '—'); } },
            { l: '救助措施', r: function (x) { return esc(_ex(x, 'rescue_measure') || x.need || '—'); } },
            { l: '父亲姓名', r: function (x) { return esc(_ex(x, 'father_name') || '—'); } },
            { l: '父亲身份证号', r: function (x) { return esc(_ex(x, 'father_id_card') || '—'); } },
            { l: '父亲联系电话', r: function (x) { return _phCell(_ex(x, 'father_phone')); } },
            { l: '父亲现住址', r: function (x) { return esc(_ex(x, 'father_address') || '—'); } },
            { l: '父亲状况', r: function (x) { return esc(_ex(x, 'father_status') || '—'); } },
            { l: '父亲务工', r: function (x) { return esc(_ex(x, 'father_migrant') || '—'); } },
            { l: '母亲姓名', r: function (x) { return esc(_ex(x, 'mother_name') || '—'); } },
            { l: '母亲身份证号', r: function (x) { return esc(_ex(x, 'mother_id_card') || '—'); } },
            { l: '母亲联系电话', r: function (x) { return _phCell(_ex(x, 'mother_phone')); } },
            { l: '母亲现住址', r: function (x) { return esc(_ex(x, 'mother_address') || '—'); } },
            { l: '母亲状况', r: function (x) { return esc(_ex(x, 'mother_status') || '—'); } },
            { l: '母亲务工', r: function (x) { return esc(_ex(x, 'mother_migrant') || '—'); } },
            { l: '委托照料情况', r: function (x) { return esc(_ex(x, 'caregiver_cond') || '—'); } },
            { l: '照料人姓名', r: function (x) { return esc(_ex(x, 'caregiver_name') || x.guardian || '—'); } },
            { l: '照料人身份证号', r: function (x) { return esc(_ex(x, 'caregiver_id_card') || '—'); } },
            { l: '照料人联系电话', r: function (x) { return _phCell(_ex(x, 'caregiver_phone')); } },
            { l: '与儿童关系', r: function (x) { return esc(_ex(x, 'caregiver_relation') || '—'); } },
            { l: '照料人健康状况', r: function (x) { return esc(_ex(x, 'caregiver_health') || '—'); } },
            { l: '操作', r: _actionsHtml }
        ]
    },
    leftbehind: {
        title: '留守儿童花名册（21 列全量展开 · 左右冻结）',
        hint: '完整记录父母及监护人信息，敏感证件已脱敏保护',
        cols: [
            { l: '姓名', r: function (x) { return '<strong>' + esc(x.name) + '</strong>' + _badgesHtml(x); } },
            { l: '身份证号', r: function (x) { return esc(x.id_card || '—'); } },
            { l: '性别', r: function (x) { return esc(x.gender || _ex(x, 'gender') || '—'); } },
            { l: '户籍地址', r: function (x) { return esc(_ex(x, 'reg_address') || '—'); } },
            { l: '居住地址', r: function (x) { return esc(_ex(x, 'residence_address') || '—'); } },
            { l: '父亲姓名', r: function (x) { return esc(_ex(x, 'father_name') || '—'); } },
            { l: '父亲现状况', r: function (x) { return esc(_ex(x, 'father_status') || '—'); } },
            { l: '父亲身份证号', r: function (x) { return esc(_ex(x, 'father_id_card') || '—'); } },
            { l: '父亲联系电话', r: function (x) { return _phCell(_ex(x, 'father_phone')); } },
            { l: '父亲户籍地', r: function (x) { return esc(_ex(x, 'father_reg_address') || '—'); } },
            { l: '母亲姓名', r: function (x) { return esc(_ex(x, 'mother_name') || '—'); } },
            { l: '母亲现状况', r: function (x) { return esc(_ex(x, 'mother_status') || '—'); } },
            { l: '母亲身份证号', r: function (x) { return esc(_ex(x, 'mother_id_card') || '—'); } },
            { l: '母亲联系电话', r: function (x) { return _phCell(_ex(x, 'mother_phone')); } },
            { l: '母亲户籍地', r: function (x) { return esc(_ex(x, 'mother_reg_address') || '—'); } },
            { l: '监护人姓名', r: function (x) { return esc(_ex(x, 'guardian_name_ext') || x.guardian || '—'); } },
            { l: '监护人身份证号', r: function (x) { return esc(_ex(x, 'guardian_id_card') || '—'); } },
            { l: '监护人性别', r: function (x) { return esc(_ex(x, 'guardian_gender') || '—'); } },
            { l: '监护人联系电话', r: function (x) { return _phCell(x.phone || _ex(x, 'contact_phone')); } },
            { l: '与儿童关系', r: function (x) { return esc(_ex(x, 'guardian_relation') || '—'); } },
            { l: '监护同意', r: function (x) { return x.guardian_consent === '待补录' ? '<span class="sc-badge sc-badge--warning">待补录</span>' : '<span class="sc-badge sc-badge--success">已同意</span>'; } },
            { l: '操作', r: _actionsHtml }
        ]
    },
    all: {
        title: '一老一小全部汇总视图',
        hint: '建议切换上方 4 个独立分类页签按各自真实业务列查看',
        cols: [
            { l: '姓名', r: function (x) { return '<strong>' + esc(x.name) + '</strong>' + _badgesHtml(x); } },
            { l: '分类', r: function (x) { return esc(x.target_type); } },
            { l: '类型', r: function (x) { return esc(x.child_type || x.elder_type || '—'); } },
            { l: '动态归类', r: function (x) { return x.dynamic_class === '高龄' ? '<span class="sc-badge sc-badge--info">高龄</span>' : (x.dynamic_class === '儿童' ? '<span class="sc-badge sc-badge--muted">儿童</span>' : esc(x.dynamic_class || '—')); } },
            { l: '年龄', cls: 'text-center', r: function (x) { return x.age != null ? esc(x.age) : '—'; } },
            { l: '所在组', r: function (x) { return esc(x.village_group || '—'); } },
            { l: '网格', r: function (x) { return esc(x.grid || '—'); } },
            { l: '来源', r: function (x) { return esc(x.source || '—'); } },
            { l: '监护人同意', r: function (x) { return x.guardian_consent === '待补录' ? '<span class="sc-badge sc-badge--warning">待补录</span>' : '<span class="sc-badge sc-badge--success">已同意</span>'; } },
            { l: '服务事项', r: function (x) { return esc(x.service_item || '—') + ((Number(x.service_count) || 0) > 1 ? ' <span class="sc-badge sc-badge--muted">' + Number(x.service_count) + ' 项</span>' : ''); } },
            { l: '办理状态', r: function (x) { return esc(x.service_status || '—'); } },
            { l: '操作', r: _actionsHtml }
        ]
    }
};

function syncCategoryUi() {
    var key = curCat || 'all';
    var schema = LEDGER_SCHEMAS[key] || LEDGER_SCHEMAS.all;
    $('#careCardTitle').text(schema.title);
    $('#careCardHint').text(schema.hint);
    $('#careTopTabs a[data-care-tab]').removeClass('is-active');
    if (curCat) {
        $('#careTopTabs a[data-care-tab="' + curCat + '"]').addClass('is-active');
    }
    var isAll = !curCat;
    $('#btnCareAllView').toggleClass('d-none', isAll);
    // 213：单分类视图下隐藏冗余的「全部分类 / 全部儿童类型」下拉，并仅在老人/汇总视图显示服务事项筛选
    $('#tTargetType, #tChildType').toggleClass('d-none', !isAll);
    if (!isAll) {
        $('#tTargetType').val('');
        $('#tChildType').val('');
    }
    var showElderSvc = isAll || curCat === 'elder';
    $('#tsServiceItem, #tsServiceStatus').toggleClass('d-none', !showElderSvc);
    if (!showElderSvc) {
        $('#tsServiceItem').val('');
        $('#tsServiceStatus').val('');
    }
    // 188C：关爱 6 分类是动态表头（列数随分类 10~41 变化）。表头变了才重绘并重建列设置：
    // thead 整段重绘会丢掉 scColToggle 打的 data-sc-col-idx，必须同批重新 init；同分类翻页跳过，
    // 避免每翻一页都把列设置菜单重建一遍（菜单展开时会被关掉）。
    var theadSig = schema.cols.map(function (c) { return c.l; }).join('|');
    if (theadSig !== careTheadSig) {
        careTheadSig = theadSig;
        var theadHtml = '<tr>' + schema.cols.map(function (c) {
            return '<th class="sc-table__th' + (c.cls ? ' ' + c.cls : '') + '">' + esc(c.l) + '</th>';
        }).join('') + '</tr>';
        $('#targetTable thead').html(theadHtml);
        if (window.scColToggle && scColToggle.init) {
            scColToggle.init('#targetTable', {
                menuHost: '#careColHost',
                countHost: '#careColCount',
                countAllVisible: true,
                storageKey: 'care_target_col_' + key,
                toggleLabel: '列设置',
                fixed: [0, schema.cols.length - 1]
            });
        }
    }
    return schema;
}

function loadTarget(p){
    tcp=p;
    var schema = syncCategoryUi();
    var colCount = schema.cols.length;
    $('#tb').html('<tr><td colspan="' + colCount + '" class="text-center py-4 text-muted">加载中...</td></tr>');
    $.get('/care/api/target/list',{page:p,limit:tps,category:curCat,target_type:$('#tTargetType').val(),child_type:$('#tChildType').val(),village_group:$('#tVillage').val(),name:$('#tName').val(),
        service_item:$('#tsServiceItem').val(),service_status:$('#tsServiceStatus').val()},function(r){
        if(!r.success||!r.data) return;
        var d=r.data, items=d.data||[];
        ttp=d.pages||0;
        $('#pageStat').text('共 ' + d.total + ' 条 · 每页 ' + tps + ' 条');
        var h='';
        if(items.length===0){
            h='<tr><td colspan="' + colCount + '" class="text-center py-4 text-muted">暂无数据 —— 请先导入名单，或手工建档当前分类对象</td></tr>';
        }else{
            for(var i=0;i<items.length;i++){
                var x=items[i];
                h+='<tr rid="'+x.id+'">' + schema.cols.map(function (c) {
                    return '<td' + (c.cls ? ' class="' + c.cls + '"' : '') + '>' + c.r(x) + '</td>';
                }).join('') + '</tr>';
            }
        }
        $('#tb').html(h);
        renderPager();
        if (window.refreshCareGlobalStats) refreshCareGlobalStats(curCat);
    });
}

function renderPager(){
    // R-09：原全量渲染所有页码（长列表 DOM 爆炸）→ 全局 renderPagination（±2 窗口 + 省略号）
    renderPagination('#pg', ttp, tcp, loadTarget);
}

$('#btnTSearch').on('click',function(){loadTarget(1);});
$('#btnTAdd').on('click',function(){$('#tForm')[0].reset();$('#tFormModal').modal('show');});
$('#btnTImport').on('click',function(){$('#tImpRes').html('');$('#tImpModal').modal('show');});

$('#tForm').on('submit',function(e){
    e.preventDefault();
    $.post('/care/api/target/save',$(this).serialize(),function(r){
        if(!r.success){showToast(r.msg, 'danger');return;}
        if(r.data && r.data.conflict){
            if(confirm('检测到归类冲突：动态计算为「'+r.data.computed+'」，名单声称「'+r.data.claimed+'」（年龄'+r.data.age+'岁）。是否人工确认覆盖？')){
                // 覆盖归类需走 override 端点（需先保存建档）
                showToast('请先保存建档，再到详情/编辑中人工确认覆盖归类。', 'warning');
            }
            return;
        }
        $('#tFormModal').modal('hide');
        loadTarget(tcp);
    });
});

$('#tb').on('click','.btn-del',function(){
    var rid=$(this).attr('rid');
    if(!confirm('确认失效该关爱对象？')) return;
    $.post('/care/api/target/delete/'+rid,{},function(r){
        if(!r.success){showToast(r.msg, 'danger');return;}
        loadTarget(tcp);
    });
});

// ── 093 老人服务事项（仅 target_type='老人'；儿童行无入口） ──
$('#tb').on('click','.btn-svc',function(){
    openEsvc($(this).attr('rid'), $(this).attr('data-name'));
});

function ensureEsvcDicts(done){
    var pending=2;
    function next(){pending-=1;if(pending===0&&done)done();}
    dictSelect('老年人服务事项','#esvcItem','请选择',next);
    dictSelect('服务办理状态','#esvcStatus','请选择',next);
}

function renderEsvcList(list){
    list=list||[];esvcCache={};
    $.each(list,function(i,s){esvcCache[s.id]=s;});
    var h='';
    if(!list.length){
        h='<div class="text-muted" style="padding:6px 2px">暂无服务记录</div>';
    }else{
        h='<div class="sc-table-wrap"><table class="sc-table sc-table--dense"><thead class="sc-table__head"><tr>'+
            '<th class="sc-table__th">事项</th><th class="sc-table__th">办理状态</th><th class="sc-table__th">进度</th>'+
            '<th class="sc-table__th">责任人</th><th class="sc-table__th">服务日期</th><th class="sc-table__th">备注</th>'+
            '<th class="sc-table__th">操作</th></tr></thead><tbody>';
        $.each(list,function(i,s){
            h+='<tr><td>'+esc(s.service_item||'—')+'</td><td>'+esc(s.service_status||'—')+'</td>'+
                '<td>'+esc(s.service_progress||'—')+'</td><td>'+esc(s.service_owner||'—')+'</td>'+
                '<td>'+esc(s.service_date||'—')+'</td><td>'+esc(s.remark||'—')+'</td>'+
                '<td><span class="sc-row-actions">'+
                '<button type="button" class="sc-btn sc-btn--text" title="编辑" onclick="openEsvcEdit('+s.id+')"><i class="bi bi-pencil-square"></i></button>'+
                '<button type="button" class="sc-btn sc-btn--text is-danger" title="删除" onclick="delEsvc('+s.id+')"><i class="bi bi-trash"></i></button>'+
                '</span></td></tr>';
        });
        h+='</tbody></table></div>';
    }
    $('#esvcList').html(h);
}

function loadEsvcList(){
    if(!esvcDid) return;
    $.get('/care/api/target/services/'+esvcDid,function(r){
        if(!r.success){$('#esvcList').html('<div class="text-muted">'+esc(r.msg||'读取失败')+'</div>');return;}
        renderEsvcList(r.data||[]);
    });
}

function openEsvc(rid, name){
    if(!rid) return;
    esvcDid=rid;esvcName=name||'';
    $('#esvcForm')[0].reset();$('#esvcId').val('');
    $('#esvcTitle').html('<i class="bi bi-clipboard-check"></i> 服务事项 · '+esc(esvcName));
    $('#esvcList').html('<div class="text-muted" style="padding:6px 2px">加载中...</div>');
    ensureEsvcDicts(function(){
        $('#esvcModal').modal('show');
        loadEsvcList();
    });
}

function openEsvcEdit(sid){
    var s=esvcCache[sid];
    if(!s||!esvcDid) return;
    $('#esvcForm')[0].reset();$('#esvcId').val(s.id);
    ensureEsvcDicts(function(){
        $('#esvcItem').val(s.service_item||'');
        $('#esvcStatus').val(s.service_status||'');
        $('#esvcForm [name="service_progress"]').val(s.service_progress||'');
        $('#esvcForm [name="service_owner"]').val(s.service_owner||'');
        $('#esvcForm [name="service_date"]').val(s.service_date||'');
        $('#esvcForm [name="remark"]').val(s.remark||'');
    });
}

function delEsvc(sid){
    if(!esvcDid) return;
    if(!confirm('确定删除该服务记录？')) return;
    $.post('/care/api/target/services/'+esvcDid+'/delete/'+sid,{},function(r){
        if(!r.success){showToast(r.msg||'删除失败','danger');return;}
        showToast('删除成功','success');
        loadEsvcList();loadTarget(tcp);
    });
}

$('#esvcForm').on('submit',function(e){
    e.preventDefault();
    if(!esvcDid) return;
    $.post('/care/api/target/services/'+esvcDid+'/save',$(this).serialize(),function(r){
        if(!r.success){showToast(r.msg||'保存失败','danger');return;}
        showToast('保存成功','success');
        $('#esvcForm')[0].reset();$('#esvcId').val('');
        loadEsvcList();loadTarget(tcp);
    });
});

function exportTarget(){
    var q='target_type='+encodeURIComponent($('#tTargetType').val())+'&child_type='+encodeURIComponent($('#tChildType').val())+'&village_group='+encodeURIComponent($('#tVillage').val())+'&name='+encodeURIComponent($('#tName').val())+
        '&service_item='+encodeURIComponent($('#tsServiceItem').val())+'&service_status='+encodeURIComponent($('#tsServiceStatus').val());
    window.location='/care/api/target/export?'+q;
}

function startTargetImport(){
    var f = $('#tImpFile')[0] && $('#tImpFile')[0].files[0];
    if (!f) { $('#tImpRes').html('<span class="text-danger">请选择导入文件</span>'); return; }
    var fd=new FormData();
    fd.append('file', f);
    if (curCat && curCat !== 'all') fd.append('category', curCat);
    $.ajax({
        url:'/care/api/target/import',type:'POST',data:fd,processData:false,contentType:false,
        success:function(r){
            // 185：回执按 <br> 分行（失败明细、源表筛选隐藏行提示）——转义后只放行 <br> 换行
            $('#tImpRes').html('<span class="'+(r.success?'text-success':'text-danger')+'">'+esc(r.msg||'').replace(/&lt;br&gt;/g,'<br>')+'</span>');
            if (r.success) loadTarget(tcp);
        },
        error:function(xhr){
            var msg = (xhr && xhr.responseJSON && xhr.responseJSON.msg) ? xhr.responseJSON.msg : '导入请求失败';
            $('#tImpRes').html('<span class="text-danger">'+esc(msg)+'</span>');
            xhr.__handled = true;   // 已就地提示，跳过全局兜底 toast
        }
    });
}

$(function(){
    dictSelect('老年人服务事项', '#tsServiceItem', '全部服务事项');
    dictSelect('服务办理状态', '#tsServiceStatus', '全部办理状态');
    loadTarget(1);
});

// ── 024 IIFE 导出：SPA 每次进页在本作用域重放，仅以下符号对内联事件/外部全局可见 ──
window.exportTarget = exportTarget;
window.startTargetImport = startTargetImport;
window.openEsvcEdit = openEsvcEdit;
window.delEsvc = delEsvc;

function switchCareCategory(nextCat) {
    curCat = nextCat || '';
    try {
        var u = new URL(window.location.href);
        u.searchParams.set('cat', curCat || 'all');
        window.history.replaceState(null, '', u.toString());
    } catch (e) {}
    loadTarget(1);
}
$('#btnCareAllView').on('click', function () {
    switchCareCategory('');
});
$('#careTopTabs').on('click', 'a[data-care-tab]', function (e) {
    var k = $(this).attr('data-care-tab');
    if (k === 'elder' || k === 'dilemma' || k === 'migrant' || k === 'leftbehind') {
        e.preventDefault();
        switchCareCategory(k);
    }
});
$('#btnPullSpecialElders, #btnPullSpecialEldersBar').on('click', function () {
    if (!confirm('确认从特困供养中一键引入 60 岁以上老人至特殊困难老人台账？')) return;
    $.post('/care/api/target/pull-special-elders', {}, function (r) {
        if (!r.success) { showToast(r.msg || '引入失败', 'danger'); return; }
        showToast(r.msg || '引入成功', 'success');
        loadTarget(1);
        if (window.refreshCareGlobalStats) refreshCareGlobalStats(curCat);
    });
});
$('#btnTClear').on('click', function () {
    if (!confirm('确定清空当前分类关爱台账以重新导入？')) return;
    $.ajax({url: '/care/api/target/clear', method: 'POST', contentType: 'application/json', data: JSON.stringify({category: curCat})})
     .done(function (r) {
         if (!r.success) { showToast(r.msg || '清空失败', 'danger'); return; }
         showToast(r.msg || '已清空', 'success');
         loadTarget(1);
         refreshCareGlobalStats();
     });
});
if (window.refreshCareGlobalStats) refreshCareGlobalStats(curCat);

})();

// 2026-11-19 换壳配套：导入弹窗投放区（app.js wireImportDropzone 全局单源）。
// #tImpFile 仍是真实 file input，startTargetImport 链路不变；弹窗每次打开经 show.bs.modal 复位。
$(function () {
    wireImportDropzone({
        fileSel: '#tImpFile', dropSel: '#targetImpDrop', stagedSel: '#targetImpStaged',
        stagedNameSel: '#targetImpStagedName', stagedMetaSel: '#targetImpStagedMeta',
        submitBtnSel: '#tImpSubmit', reselectSel: '#targetImpReselect', removeSel: '#targetImpRemove',
        modalSel: '#tImpModal'
    });
});
