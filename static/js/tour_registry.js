/* tour_registry.js — 全站分页面操作指引注册表与防遮挡控制器（基于 driver.js v1.x）
 *
 * 设计原则：
 * 1. 全站覆盖：涵盖综合工作、党建工作、民生保障、社区治理、便民服务、数据管理与系统设置全部核心页面；
 *    未单独列举的子页面自动启用通用页面指引，保证任意页面点击顶栏「指引」均可用。
 * 2. 零遮挡保护：
 *    - 严格校验目标元素真实可见尺寸（getBoundingClientRect 宽高 >= 8px），杜绝 0×0 隐藏节点漂移遮挡；
 *    - 长表格优先高亮紧凑表头（thead）或操作工具条，避免高亮整屏大容器导致浮层压住内容；
 *    - 高亮前自动避开固定顶栏（.app-header）安全高度滚动并在滚动稳定后刷新浮层坐标；
 *    - 弹窗（.modal.show）打开时自动暂停或销毁指引，避免与业务对话框重叠冲突。
 * 3. 正式业务口径：全部指引文案面向社区工作人员，不使用开发术语或非正式图标。
 */
(function () {
    'use strict';

    var activeDriver = null;
    var autoTimer = null;
    var refreshTimer = null;
    var scrollBehaviorBeforeTour = null;

    function normPath(p) {
        if (!p) return '/';
        var clean = String(p).split('?')[0].split('#')[0];
        if (clean.length > 1 && clean.charAt(clean.length - 1) === '/') {
            clean = clean.slice(0, -1);
        }
        return clean || '/';
    }

    function step(element, title, description, side, align) {
        var pop = { title: title, description: description };
        if (side) pop.side = side;
        if (align) pop.align = align;
        return { element: element, popover: pop };
    }

    var TOURS = [
        /* ═══════════════ 1. 综合工作 ═══════════════ */
        {
            id: 'shell_overview',
            title: '系统首页与全局导航指引',
            match: function (p) { return p === '/' || p === '/dashboard'; },
            steps: [
                step(['.sc-topbar__burger--mobile', '#sidebarCollapseBtn', '#sidebar'], '六大业务板块导航', '使用顶栏左侧菜单按钮展开或收起导航；左侧按综合工作、党建工作、民生保障、社区治理、便民服务与数据管理分区，并按当前账号权限展示已授权菜单。', 'bottom', 'start'),
                step('#globalSearch', '全站快捷搜索（Ctrl+K）', '在任意页面按 Ctrl+K 或点击此处，输入姓名、户号或身份证号即可直达居民档案，无需逐级切换菜单。', 'bottom', 'center'),
                step('#topbarNavGroup', '上一页与最近访问', '跨模块办理业务时，可一键返回上一页，或在「最近访问」下拉列表中快速切回最近打开的 8 个页面。', 'bottom', 'center'),
                step('#statsCards', '社区基础数据总览', '首页汇总全社区在册人口、总户数、党员及各类重点服务群体人数；点击任意统计卡片可直接进入对应业务台账。', 'bottom', 'start'),
                step('#btnDashMoreActions', '快捷工作台操作', '点击此处可快速进入常用统计报表、大屏展示或数据导出等高频功能。', 'bottom', 'end'),
                step('#btnPageTour', '随时查看本页指引', '进入任意业务页面后，都可点击顶栏「指引」按钮重新查看该页面的详细操作说明。', 'bottom', 'end')
            ]
        },
        {
            id: 'todo_list',
            title: '待办提醒操作指引',
            match: function (p) { return p === '/todo'; },
            steps: [
                step(['#filterStatus', '#searchKeyword'], '按状态与关键词筛选', '可按「待办 / 已完成」状态或输入任务关键词快速过滤待办事项。', 'bottom', 'start'),
                step('#btnAddTodo', '新增待办事项', '点击录入新的日常工作提醒、截止日期与事项类型，保存后将同步展示在首页待办区。', 'left', 'start'),
                step(['.sc-table-wrap thead', '#tb'], '办理与批量勾选', '点击列表行末「完成」可销项，也可通过表头勾选框批量处理多条待办任务。', 'top', 'center')
            ]
        },

        /* ═══════════════ 2. 党建工作 ═══════════════ */
        {
            id: 'organization_list',
            title: '组织架构操作指引',
            match: function (p) { return p === '/organization'; },
            steps: [
                step('#orgSubtabs', '组织架构分类切换', '在页内标签栏可快速切换不同组织花名册，清晰查阅各机构成员组成。', 'bottom', 'start'),
                step('#btnOpenRosterImport', '批量导入机构花名册', '支持上传 Excel 花名册批量导入成员信息，系统会自动按字段核对并写入台账。', 'bottom', 'end'),
                step('#searchForm', '按姓名与在任状态检索', '输入姓名或选择在任状态、机构类型，快速定位指定工作人员记录。', 'bottom', 'start'),
                step('#orgColHost', '自定义显示列', '可根据当前查阅需要勾选或隐藏列表字段，减少横向滚动。', 'bottom', 'end'),
                step('#orgThead', '花名册列表与详情查看', '点击列表行可查看成员完整履历与联系方式，或执行编辑与离任登记。', 'bottom', 'center')
            ]
        },
        {
            id: 'organization_militia',
            title: '民兵管理操作指引',
            match: function (p) { return p === '/organization/militia'; },
            steps: [
                step('#btnMilitiaImportOpen', '批量导入民兵花名册', '支持直接导入标准民兵花名册表格，快速完成整批人员建档。', 'bottom', 'end'),
                step('#militiaSearchForm', '姓名与在编状态筛选', '按姓名或当前在编状态快速检索普通民兵人员档案。', 'bottom', 'start'),
                step('#militiaColHost', '灵活配置展示列', '按需选择需要展示的字段列，方便核对和日常办公。', 'bottom', 'end'),
                step('#militiaTable thead', '查看民兵档案详情', '点击任意人员行可打开详情抽屉，核对入队信息、专业岗位与联系方式。', 'bottom', 'center')
            ]
        },
        {
            id: 'party_list',
            title: '党员管理操作指引',
            match: function (p) { return p === '/party'; },
            steps: [
                step('#kpiAll', '党员结构分类概览', '顶部统计卡片实时汇总在册、在家、流动、未纳管及退休党员人数；点击任意卡片可快速按该分类筛选列表。', 'bottom', 'start'),
                step('#btnImportOpen', '批量导入党员花名册', '支持导入多工作表党员花名册，系统会自动合并整理并保留流动与纳管信息。', 'bottom', 'end'),
                step(['#btnSyncResidents', '#btnAdd'], '联动居民库与手工新增', '可一键从居民主档同步已登记为中共党员的人员，也可点击「新增」手工补录党员档案。', 'bottom', 'end'),
                step('.sc-table-wrap thead', '党员列表与脱敏查看', '点击列表行可查看完整党员信息；页面支持按权限切换身份证号与手机号的脱敏展示。', 'bottom', 'center')
            ]
        },
        {
            id: 'party_dues',
            title: '党费缴纳操作指引',
            match: function (p) { return p === '/party/dues'; },
            steps: [
                step('#statsBar', '年度党费汇总统计', '实时展示当前年度应缴总额、实缴总额与欠缴金额，方便核对收缴进度。', 'bottom', 'start'),
                step(['#searchYear', '#searchStatus'], '按年度与缴纳状态筛选', '切换查询年度或筛选「已缴 / 欠缴」状态，快速定位待催缴人员。', 'bottom', 'start'),
                step('#btnExport', '导出党费台账', '可将当前筛选结果一键导出为 Excel 表格用于存档与报送。', 'bottom', 'end'),
                step('#duesTable thead', '按月登记缴纳记录', '在表格中可逐月核对或登记党员缴纳情况，系统自动汇总年度金额。', 'bottom', 'center')
            ]
        },
        {
            id: 'party_activity',
            title: '党务活动工作台指引',
            match: function (p) { return p === '/party/activity'; },
            steps: [
                step(['#btnPartyActivityUploadExcel', '#btnPartyActivityUploadWord'], '双引擎快速建表与传文档', '可直接上传 Excel 自动构建软表台账，或上传 Word 文档原地填报导出。', 'bottom', 'end'),
                step('#partyActivitySoftTableSection', '党务活动软表台账', '按实际表格样式自主上传 Excel 建表，灵活适配三会一课、主题党日等各类记录。', 'bottom', 'start'),
                step('#partyActivityWordSection', 'Word 文档工作台', '集中管理活动方案、会议纪要与民主评议等 Word 文档，支持 A4 原地编辑与打印。', 'top', 'start')
            ]
        },
        {
            id: 'party_development',
            title: '党员发展管理指引',
            match: function (p) { return p === '/party/development'; },
            steps: [
                step('#partyDevViewTabs', '发展名册与文书模板切换', '在五阶段发展名册与党员发展 Word 文书模板（申请书、考察表、公示与转正通知）之间一键切换。', 'bottom', 'start'),
                step('#searchForm', '按发展阶段与支部检索', '可按入党申请人、积极分子、发展对象、预备党员等阶段快速筛选培养对象。', 'bottom', 'start'),
                step(['#addButton', '#importButton'], '新增对象与批量导入', '支持单个录入培养对象或通过表格批量导入名单。', 'bottom', 'end'),
                step('#dataTable thead', '阶段留痕与规范推进', '点击行末「推进」按钮可按组织程序逐级推进发展阶段，系统自动记录各阶段时间节点。', 'bottom', 'center')
            ]
        },
        {
            id: 'election_index',
            title: '选举管理操作指引',
            match: function (p) { return p === '/election'; },
            steps: [
                step('#elKpiFlSummary', '选举台账汇总概览', '顶部指标卡汇总代表名册、候选人、委员会、文书材料及选举轮次数量。', 'bottom', 'start'),
                step('#elExtWorkspace', '四大工作区切换', '在此切换妇联换届、居委换届、选举文书档案与选举轮次管理四个板块。', 'bottom', 'start'),
                step(['#elFlSearch', '#elWorkbenchBtn'], '筛选名册与进入选民登记', '可在各分区中按关键词筛选名册，或在轮次列表中进入具体轮次的选民登记页面。', 'bottom', 'center')
            ]
        },
        {
            id: 'election_voters',
            title: '选民登记与投票管理指引',
            match: function (p) { return /^\/election\/rounds\/\d+\/voters/.test(p); },
            steps: [
                step('#electionStepper', '选举流程阶段进度条', '清晰展示「筹备 → 选民登记 → 投票 → 结果公示 → 已完成」五个环节的当前所处阶段。', 'bottom', 'center'),
                step('#reconcileStrip', '选民人数与投票核对条', '实时统计总选民数、已登记、委托投票、外出及实投票数，便于现场即时对账。', 'bottom', 'start'),
                step(['#btnTransition', '#btnVoterMoreActions'], '导入选民与推进轮次状态', '需要批量导入时先打开「更多操作」；完成当前阶段核对后点击「推进阶段」进入下一流程。', 'bottom', 'end'),
                step('#sGroup', '按片区与登记状态筛选', '可按片区或登记状态筛选选民列表，逐一登记委托关系或投票状态。', 'bottom', 'start')
            ]
        },
        {
            id: 'civilization_index',
            title: '文明实践站操作指引',
            match: function (p) { return p === '/civilization'; },
            steps: [
                step('#civSessions', '年度实践活动统计', '顶部卡片展示年度活动场次、参与人次、服务队伍规模与阵地设施概览。', 'bottom', 'start'),
                step('#tabCntAct', '四大业务板块切换', '可切换「活动与年度计划」「实践队伍与志愿者」「实践站文书」「活动相册」四个功能区。', 'bottom', 'start'),
                step(['#openWorkbenchBtn', '#openKvModalBtn'], '台账总览与信息维护', '点击此处可进入文明实践站完整台账列表或维护站点基础简介信息。', 'bottom', 'end')
            ]
        },

        /* ═══════════════ 3. 民生保障 ═══════════════ */
        {
            id: 'medical_insurance',
            title: '社会保障（医保参保）指引',
            match: function (p) { return p === '/medical-insurance'; },
            steps: [
                step(['#medicalStats', '#statsYear'], '年度参保统计概览', '按缴费年度汇总参保总人数、已缴与未缴情况，切换年度可对比历年参保进度。', 'bottom', 'start'),
                step('#miTypeSeg', '医保与养老台账切换', '顶部页内导航与险种切换条可在城乡居民医保、养老保险及退休人员名册之间快速切换。', 'bottom', 'start'),
                step('#searchForm', '多条件组合查询', '支持按姓名、身份证号、片区、缴费状态及关联居民状态组合筛选。', 'bottom', 'start'),
                step('#btnMedMoreActions', '批量导入、导出与批量标记', '点击更多操作可下载导入模板、批量导入参保名单或导出当前筛选明细。', 'bottom', 'end')
            ]
        },
        {
            id: 'pension_ledger',
            title: '养老保险台账指引',
            match: function (p) { return p === '/pension' || p === '/pension/ledger'; },
            steps: [
                step(['#rpStatsBar', '#rpStatsYear'], '养老参保年度统计', '选择年度查看应参保、已参保及待遇领取统计情况。', 'bottom', 'start'),
                step(['#btnRpImport', '#btnRpGenerate'], '批量导入与年度台账生成', '可导入上级下发的参保表格，或基于上年度名册一键生成新年度台账。', 'bottom', 'end'),
                step('#rpSearchForm', '条件筛选与快速核对', '按姓名、证件号、认证状态与关联状态筛选人员，支持单击看详情、双击快捷编辑。', 'bottom', 'start')
            ]
        },
        {
            id: 'pension_retired',
            title: '退休人员名册指引',
            match: function (p) { return p === '/pension/retired'; },
            steps: [
                step('#rpKpiAll', '退休人员规模与关联率', '展示在册退休总人数及与居民主档的自动关联比例，便于查漏补缺。', 'bottom', 'start'),
                step(['#btnRpImport', '#btnRpRelink'], '导入名册与自动关联主档', '导入退休花名册后，点击「重新关联」可自动补全与居民库及社保库的对应关系。', 'bottom', 'end'),
                step(['#btnRpExport', '#btnRpAdd'], '导出名册与手工新增', '支持随时导出最新退休人员花名册，或手工新增单条退休登记记录。', 'bottom', 'end')
            ]
        },
        {
            id: 'dibao_list',
            title: '低保人员管理指引',
            match: function (p) { return p === '/dibao'; },
            steps: [
                step('#dibaoViewTabs', '低保台账与审批文书切换', '可在「低保台账」和「相关文书档案」之间一键切换，实现数据与材料同页管理。', 'bottom', 'start'),
                step(['#searchName', '#searchType'], '按姓名与保障类别筛选', '输入姓名、身份证号或选择低保类别、兜底类型快速检索受助对象。', 'bottom', 'start'),
                step('#btnDibaoMoreActions', '批量导入与模板下载', '点击右上角更多操作可下载标准模板、批量导入低保名册或导出台账。', 'bottom', 'end'),
                step('#dibaoTable thead', '低保明细与冻结列查阅', '表格左右两侧关键列已自动冻结，横向滑动核对家庭人口与保障金额时姓名始终可见。', 'bottom', 'center')
            ]
        },
        {
            id: 'disabled_list',
            title: '残疾人台账管理指引',
            match: function (p) { return p === '/disabled'; },
            steps: [
                step('#disabledViewTabs', '残疾人台账与文书切换', '支持在人员名册与残疾人评定/补贴文书材料之间便捷切换。', 'bottom', 'start'),
                step(['#sName', '#sType', '#sLevel'], '按残疾类别与等级筛选', '可按残疾类别、等级、持证状态及服务项目组合筛选，精准统计各类补贴对象。', 'bottom', 'start'),
                step('#btnDisabledMoreActions', '批量导入、导出与同步', '支持批量导入残联下发名册，并可导出当前筛选结果用于核对与上报。', 'bottom', 'end')
            ]
        },
        {
            id: 'care_pages',
            title: '关爱对象管理指引',
            match: function (p) { return p === '/care' || p === '/care/target' || p === '/care/special' || p === '/care/child'; },
            steps: [
                step(['#careTopTabs', '#tName'], '分类切换与对象检索', '可按留守儿童、困境儿童、特困老人、独居老人等类别切换或按姓名快速查找。', 'bottom', 'start'),
                step(['#btnPullSpecialElders', '#btnTAdd', '#btnAdd'], '同步关联对象与新增建档', '支持一键从居民库同步符合条件的特困/高龄老人，或手工新增与批量导入关爱对象。', 'bottom', 'end'),
                step(['#childTable thead', '#specialTable thead', '.sc-table-wrap thead'], '关爱对象名册查阅', '点击任意对象可查看家庭监护人、联系方式与近期走访帮扶记录。', 'bottom', 'center')
            ]
        },
        {
            id: 'elder_subsidy',
            title: '高龄津贴管理指引',
            match: function (p) { return p === '/elder-subsidy'; },
            steps: [
                step(['#esStatPeople', '#esStatTotal'], '发放人数与金额汇总', '实时统计选定月份或时间区间内的去重发放人数、实发总额与各年龄档分布。', 'bottom', 'start'),
                step('#esViewTabs', '发放台账与增减变动表', '可在月度发放明细与增减变动表之间切换，方便核对每月新增与停发人员。', 'bottom', 'start'),
                step('#btnEsMoreActions', '导入发放表与导出汇总', '点击右上角可批量导入当月发放名册或导出核对清册。', 'bottom', 'end')
            ]
        },
        {
            id: 'youshu_list',
            title: '优抚与特困供养管理指引',
            match: function (p) { return p === '/youshu'; },
            steps: [
                step(['#ysStatCount', '#ysStatAmt'], '保障人数与发放金额概览', '顶部统计栏展示在册保障人数、月度发放总额及已关联居民档案数。', 'bottom', 'start'),
                step(['#searchName', '#searchMonth'], '按月份与对象类别筛选', '支持按发放月份、对象类型、供养方式与健在状态快速核查发放名单。', 'bottom', 'start'),
                step(['#youshuTable thead th:first-child', '#youshuTable thead'], '优抚与银行账户明细', '列表完整展示保障类别与金额，银行账号等敏感信息默认加密存储并按权限脱敏。', 'bottom', 'start')
            ]
        },
        {
            id: 'welfare_job',
            title: '公益性岗位管理指引',
            match: function (p) { return p === '/welfare'; },
            steps: [
                step('#searchForm', '按片区与岗位类型筛选', '可按所属片区、岗位类别或人员姓名快速检索在岗公益性岗位人员。', 'bottom', 'start'),
                step('#btnExport', '导出公益岗花名册', '支持一键导出当前筛选结果，方便劳务报酬核算与上级抽查。', 'bottom', 'end'),
                step('#dataTable thead', '在岗明细与操作', '在表格中可查看岗位聘期、补贴标准并执行编辑或离岗维护。', 'bottom', 'center')
            ]
        },
        {
            id: 'employment_page',
            title: '就业与灵活就业补贴指引',
            match: function (p) { return p === '/welfare/employment'; },
            steps: [
                step('#employmentTabs', '就业登记与补贴申报双页签', '点击页签可在「就业登记台账」和「灵活就业社保补贴申报」两项业务间切换。', 'bottom', 'start'),
                step('#employmentSearchForm', '条件筛选与状态查询', '输入姓名或选择办理状态，快速查找待审核与已通过的申报记录。', 'bottom', 'start'),
                step(['#btnAddEmployment', '#btnExportEmployment'], '新增申报与台账导出', '点击「新增」录入申报信息，审核流转时通过行末「推进状态」规范更新进度。', 'bottom', 'end')
            ]
        },
        {
            id: 'resident_vulnerable',
            title: '弱势群体综合台账指引',
            match: function (p) { return p === '/resident/vulnerable'; },
            steps: [
                step('#vulnStats', '多类别困难群体汇总', '一屏汇总低保、残疾、特困与特殊关爱等重点群体人数，便于统筹帮扶资源。', 'bottom', 'start'),
                step(['#vCategory', '#btnVSearch'], '按群体类别筛选', '选择具体帮扶类别或输入姓名，快速定位需要重点关注的居民。', 'bottom', 'start'),
                step('#vulnTable thead', '综合台账列表', '可直观查看同一居民叠加享受的多项保障标签，避免遗漏或重复核查。', 'bottom', 'center')
            ]
        },
        {
            id: 'welfare_guide',
            title: '民生保障办事指南指引',
            match: function (p) { return p === '/word-form/welfare-guide'; },
            steps: [
                step('#wgCategoryTabs', '默认与自定义分类筛选', '顶部展示默认 8 大民生分类及自定义专项分类，点击即可按主题筛选全部办事指南。', 'bottom', 'start'),
                step(['#wgOpenCustomCatBtn', '#wgUploadBtn'], '自定义分类与上传指南', '可按社区实际需求新增自定义分类（覆盖无独立台账的专项业务），并直接上传 .docx 办事指南。', 'bottom', 'end'),
                step('#wgSearchInput', '关键词快速定位与原地查阅', '输入业务名称或所需材料关键词即可秒搜指南，点击卡片可原地 A4 查阅、改字与导出打印。', 'bottom', 'start')
            ]
        },
        {
            id: 'word_form',
            title: '报表审批（Word 表单）指引',
            match: function (p) { return p === '/word-form'; },
            steps: [
                step('#wfBtnUploadDocx', '上传 Word 审批表模板', '支持直接上传 .docx 审批表或登记表，系统自动保留原表排版并转为可在线填写的模板。', 'bottom', 'end'),
                step('#wfTplList', '选择审批表模板与历史记录', '左侧列表展示已上传的常用审批表模板及已保存的历史填报记录，点击即可打开。', 'right', 'start'),
                step('#wfModeChips', '填表、版式与回填模式切换', '日常使用「填表与打印」；需微调字号行高切至「版式调整」；配置居民自动填充切至「自动回填字段设置」。', 'bottom', 'start'),
                step('#wfFillToolbar', '检索居民一键回填与打印', '输入居民姓名并点击「一键自动填表」，核对内容无误后可直接导出 Word 或打印预览。', 'bottom', 'center')
            ]
        },
        {
            id: 'reconcile_index',
            title: '死亡名单对账指引',
            match: function (p) { return p === '/reconcile'; },
            steps: [
                step('#importForm', '上传外部比对名单', '选择数据来源并上传民政/公安/卫健下发的比对表格，系统自动与本社区台账逐条比对。', 'bottom', 'start'),
                step(['.custom-select:has(+ #quarterFilter)', '.sc-toolbar'], '按季度筛选历史任务', '切换季度可回顾历次对账任务及处置完成情况。', 'bottom', 'start'),
                step('#taskTable thead', '查看差异并逐项核销', '点击对账任务行后，下方展开「疑似未核销 / 已核销 / 仅外部存在」差异明细供逐条确认。', 'bottom', 'center')
            ]
        },
        {
            id: 'report_views',
            title: '统计报表与花名册导出指引',
            match: function (p) { return p === '/report/stats-table' || p === '/report/roster' || p === '/report/custom-query'; },
            steps: [
                step(['#condRoot', '.sc-toolbar'], '筛选与条件组合', '可按片区、年龄段、保障类别或自定义组合条件即时筛选统计口径。', 'bottom', 'start'),
                step(['#btnExportStats', '#btnExportRoster', '#btnExportPdf'], '一键导出 Excel / PDF', '确认预览数据无误后，可直接导出规范格式的 Excel 表格或 PDF 打印稿。', 'bottom', 'end'),
                step(['#rosterTable thead', '.sc-table-wrap thead'], '统计结果预览区', '表格按最新在册数据实时汇总，确保与各业务台账数据口径一致。', 'bottom', 'center')
            ]
        },

        /* ═══════════════ 4. 社区治理 ═══════════════ */
        {
            id: 'resident_list',
            title: '居民管理操作指引',
            match: function (p) { return p === '/resident'; },
            steps: [
                step('#kpiAll', '人口与户籍概览卡片', '顶部卡片实时展示在册居民总数、总户数、流入人员与历史离册人数；点击卡片可联动筛选。', 'bottom', 'start'),
                step('#groupRail', '片区 / 网格快速切换', '点击片区胶囊可快速按网格或楼栋分组查看对应片区居民。', 'bottom', 'start'),
                step(['#btnImportOpen', '#btnExport'], '批量导入与导出居民花名册', '支持导入新居民名册批量建档或更新，也可按当前筛选条件导出 Excel。', 'bottom', 'end'),
                step('.sc-table-wrap thead', '居民列表与个人全息档案', '点击任意居民行即可弹出完整个人档案，集中查看户籍家庭成员、保障标签与业务关联记录。', 'bottom', 'center')
            ]
        },
        {
            id: 'resident_add',
            title: '新增居民操作指引',
            match: function (p) { return p === '/resident/add'; },
            steps: [
                step('#addTabs', '三种录入方式自由切换', '支持「手工单人建档」「标准模板批量导入」和「自定义表格列匹配导入」三种方式。', 'bottom', 'start'),
                step(['#rHouseholdName', '#rGroup'], '填写户籍与居住信息', '手工建档时填写户主、户号、身份证号及所属片区，系统会自动计算出生日期与年龄。', 'bottom', 'start')
            ]
        },
        {
            id: 'shop_list',
            title: '店铺与沿街商户管理指引',
            match: function (p) { return p === '/shop'; },
            steps: [
                step(['#addButton', '#importButton'], '新增商户与批量导入', '支持单个登记沿街商铺信息，或通过 Excel 批量导入商户名册。', 'bottom', 'end'),
                step(['#btnShopMoreActions', '#feePivotLink', '#feeBatchButton'], '年度缴费与台账总览', '点击右上角「更多操作」，可使用商户年度费用批量登记、缴费台账上传与历年缴费透视核对。', 'bottom', 'end'),
                step('#searchForm', '按名称与缴费状态检索', '输入商铺名、负责人或筛选缴费状态，快速查找待跟进商户。', 'bottom', 'start'),
                step('#dataTable thead', '商户明细台账', '点击商户行可查看营业执照、消防安全责任人及历年缴费记录。', 'bottom', 'center')
            ]
        },
        {
            id: 'mediation_list',
            title: '矛盾纠纷化解操作指引',
            match: function (p) { return p === '/mediation'; },
            steps: [
                step('#searchForm', '纠纷案件多条件检索', '可按当事人姓名、纠纷类别、调解状态及发生时间段快速查找案件记录。', 'bottom', 'start'),
                step('.sc-page-head__actions', '新增调解记录与导出台账', '点击页头按钮录入新受理的矛盾纠纷案件，支持上传调解协议照片与导出台账。', 'bottom', 'end'),
                step('#dataTable thead', '调解进度与回访管理', '在列表中可查看每起纠纷的调解结果、责任人并补充后续回访记录。', 'bottom', 'center')
            ]
        },
        {
            id: 'governance_petition',
            title: '信访维稳管理指引',
            match: function (p) { return p === '/governance/petition'; },
            steps: [
                step('#searchForm', '按信访人、类别与状态筛选', '快速检索待受理、办理中或已办结的信访件，便于督办重点事项。', 'bottom', 'start'),
                step(['#addButton', '#exportLink'], '登记信访件与导出台账', '新登记的信访件默认进入「待受理」状态；支持一键导出信访台账汇总表。', 'bottom', 'end'),
                step('#dataTable thead', '规范流转与办结答复', '点击列表行可查看处理记录，并通过「推进」功能按流程填写答复情况并办结归档。', 'bottom', 'center')
            ]
        },
        {
            id: 'visit_pages',
            title: '走访关爱操作指引',
            match: function (p) { return p === '/visit' || p === '/visit/plans' || p === '/visit/record_entry' || p === '/visit/history'; },
            steps: [
                step(['#statCards', '#progressBadge'], '走访覆盖率与进度统计', '实时显示计划应访人数、已完成走访人数与整体覆盖率，便于统筹走访节奏。', 'bottom', 'start'),
                step(['#planSelect', '#searchForm'], '选择走访计划与筛选对象', '可按走访计划、时间范围或对象姓名筛选，进入对应计划的批量录入或历史记录。', 'bottom', 'start'),
                step(['#dataTable thead', '#candidateTable thead'], '走访计划与记录登记', '在走访记录录入页可批量勾选居民并填写走访情况、困难诉求与现场照片。', 'bottom', 'center')
            ]
        },
        {
            id: 'safety_archive',
            title: '安全工作档案与台账指引',
            match: function (p) { return p === '/safety'; },
            steps: [
                step('#safetyMainTabs', '档案目录、文书与隐患三分区', '顶部页签可在「21 类安全档案目录」「安全文书表单」和「隐患整改闭环」之间快速切换。', 'bottom', 'start'),
                step(['#btnSfQuickV2', '#btnSfQuickWord'], '快捷导入台账与新建文书', '可直接上传 Excel 导入安全专项台账，或快速打开安全工作 Word 文书模板。', 'bottom', 'end'),
                step('#btnSiderToggle', '21 类安全工作目录与视图切换', '点击「目录」展开全部安全分类，也可以切换卡片、列表、平铺与图片视图，快速查阅文书、照片和关联台账。', 'bottom', 'start')
            ]
        },
        {
            id: 'safety_emergency',
            title: '应急管理操作指引',
            match: function (p) { return p === '/safety/emergency' || p === '/safety/checks'; },
            steps: [
                step('#kpiEmTeam', '应急保障核心指标', '实时呈现应急分队人数、应急/消防物资储备及需增补项、今日值班人员与未闭环隐患数。', 'bottom', 'start'),
                step('#emTabGroup', '五大应急业务分区', '点击切换「应急分队」「物资总账」「值班排班」「综合安全检查」「应急文书」五个工作台。', 'bottom', 'start'),
                step(['#emTeamQ', '#searchForm'], '快速检索与检查闭环', '可按姓名、物资名称或检查标题快速搜索，并对发现的安全隐患跟踪整改与复核销项。', 'bottom', 'start')
            ]
        },
        {
            id: 'sanitation_index',
            title: '环卫工作管理指引',
            match: function (p) { return p === '/sanitation'; },
            steps: [
                step('#sanitationStats', '环卫力量与设施统计', '直观展示在岗保洁人数、月度薪酬汇总、垃圾收集点位与垃圾桶总数。', 'bottom', 'start'),
                step('.san-tab-btn', '队伍、点位与专项台账切换', '可切换「保洁人员花名册」「环卫设施点位」与「专项整治及扩展台账」。', 'bottom', 'start'),
                step(['#clQ', '#cleanersColHost'], '检索筛选与自定义列', '按姓名、片区长快速筛选保洁人员，并可按需勾选列表展示字段。', 'bottom', 'start'),
                step('#cleanersTable thead', '台账维护与详情', '点击行末操作可编辑人员岗位、联系方式或导出环卫花名册。', 'bottom', 'center')
            ]
        },
        {
            id: 'death_report',
            title: '死亡上报操作指引',
            match: function (p) { return p === '/death-report'; },
            steps: [
                step(['#reportYear', '#reportUnit'], '设置报送期次与单位', '先确认报送年月、填报单位与责任人信息，导出上报表格时将自动填入表头。', 'bottom', 'start'),
                step('#btnDeathMoreActions', '导入名单与导出上报件', '支持批量导入死亡登记信息，或一键导出规范格式的上报表与核销清单。', 'bottom', 'end'),
                step('#templateTable thead', '死亡登记与核销清单', '在明细表中核对居民身份与死亡时间，并可进入核销检查单逐项确认各项补贴停发。', 'bottom', 'center')
            ]
        },

        /* ═══════════════ 5. 便民服务 ═══════════════ */
        {
            id: 'veteran_list',
            title: '退役军人服务指引',
            match: function (p) { return p === '/veteran'; },
            steps: [
                step('#vtStatCount', '退役军人结构概览', '汇总全社区退役军人总数、其中党员人数及优抚对象人数。', 'bottom', 'start'),
                step('#veteranViewTabs', '档案台账与文书切换', '在退役军人花名册与优待证/走访文书档案之间一键切换。', 'bottom', 'start'),
                step('#searchForm', '多维度组合检索', '支持按姓名、服役类别、就业状态与重点群体标签精准筛选服务对象。', 'bottom', 'start'),
                step('#exportBtn', '导出花名册与批量操作', '可导出当前筛选名册，或通过页头按钮完成批量导入与手工建档。', 'bottom', 'end')
            ]
        },
        {
            id: 'certificate_issue',
            title: '证明开具全流程指引',
            match: function (p) { return p === '/certificate'; },
            steps: [
                step(['#tabIssueBtn', '#tabLedgerBtn'], '证明开具与历史台账切换', '左侧「开具证明」用于日常出证；点击「开具记录」可查询历史开具记录、补打或作废。', 'bottom', 'start'),
                step('#wordDropzone', '拖入 Word 快速创建新模板', '如有新的证明格式，直接将 .docx 文件拖入此处即可自动生成可复用模板。', 'bottom', 'start'),
                step('#tplSearchInput', '选择常用证明模板', '在左侧搜索或点选居住、亲属关系、无犯罪等常用证明模板，右侧立即加载 A4 版面。', 'right', 'start'),
                step('#residentSearchInput', '检索居民一键自动回填', '输入居民姓名并选中后，系统自动回填姓名、身份证号与住址，减少手工录错。', 'bottom', 'start'),
                step(['#btnIssueAndDownload', '#btnPrintCurrentCert', '.cert-action-footer'], '确认生成、归档与打印', '在左侧 A4 纸面可直接修改措辞；核对无误后点击主按钮归档并下载，或使用直接打印完成张贴。', 'top', 'end')
            ]
        },
        {
            id: 'demand_page',
            title: '民生诉求工作台指引',
            match: function (p) { return p === '/demand'; },
            steps: [
                step(['#btnDemandUploadExcel', '#btnDemandUploadWord'], '双引擎快速建表与传文档', '可直接上传 Excel 自动构建诉求软表台账，或上传 Word 表单原地填报导出。', 'bottom', 'end'),
                step('#demandSoftTableSection', '民生诉求软表台账', '按社区实际诉求台账格式自由上传 Excel 建表，支持在线检索、维护与导出。', 'bottom', 'start'),
                step('#demandWordSection', 'Word 文档工作台', '管理诉求登记表、办理回复单与调处记录等 Word 文档，支持一键套打与归档。', 'top', 'start')
            ]
        },
        {
            id: 'notice_list',
            title: '补贴公示管理指引',
            match: function (p) { return p === '/notice'; },
            steps: [
                step('#btnHeadNew', '新建补贴公示表', '点击此处可快速新建专项补贴公示名册，规范公开公示项目与人员名单。', 'bottom', 'end'),
                step('#btnOpenCreatePanel', '按目录分类管理公示项', '左侧目录树按补贴类别归档历次公示表，点击可随时查阅或新增分类目录。', 'right', 'start'),
                step(['#btnPrintRec', '#btnExportRec', '.notice-toolbar'], '导出打印张贴稿', '核对公示名单与金额无误后，可点击「打印公示表」或「导出 Excel」，生成带公示落款与日期的张贴稿。', 'bottom', 'end')
            ]
        },
        {
            id: 'subsidy_pages',
            title: '补贴项目与发放记录指引',
            match: function (p) { return p === '/subsidy/projects' || p === '/subsidy/records'; },
            steps: [
                step(['#searchForm', '#addForm'], '项目筛选与发放录入', '在补贴项目页可维护补贴标准与政策依据；在发放记录页可检索居民单条或批量登记发放。', 'bottom', 'start'),
                step(['#dataTable thead', '#filterForm', '#batchForm'], '台账核对与批量发放', '支持按项目与状态筛选历次发放明细，并可上传公示照片或签领表附件留档。', 'bottom', 'center')
            ]
        },

        /* ═══════════════ 6. 数据管理 ═══════════════ */
        {
            id: 'dynatable_guide',
            title: '台账建表中心指引',
            match: function (p) { return p === '/dynatable'; },
            steps: [
                step('#uploadEntry', '智能传表建账入口', '收到上级下发的新表格时，点击此处上传 Excel 或 Word 文件即可自动识别表头并建表。', 'left', 'start'),
                step('#dtIndexKpi', '已建台账总览', '实时统计全站已建立的台账组数、子表数量及累计记录条数。', 'bottom', 'start'),
                step(['#dtIndexSearch', '#dtModulePills'], '按名称搜索与业务模块筛选', '输入表名关键词或点击模块胶囊，快速定位归属在不同业务板块下的台账。', 'bottom', 'start'),
                step(['#dtGroupList .dtv2-group-head', '#dtGroupList'], '展开子表与期次结转', '点击台账组可展开组内全部子表，支持按月份/年度一键期次结转或安全删除。', 'top', 'start')
            ]
        },
        {
            id: 'dynatable_upload',
            title: '智能传表建账操作指引',
            match: function (p) { return p === '/dynatable/upload'; },
            steps: [
                step('#v2DropZone', '拖拽或点击上传表格文件', '支持 .xlsx / .xls / .csv 表格及 .docx Word 审批表，拖入此处或点击按钮选择电脑文件。', 'bottom', 'center'),
                step('#v2PickBtn', '一键自动解析表头与归属', '选定文件后，系统会自动识别表头结构、推荐台账名称与所属业务模块，确认后即可建表并打开。', 'top', 'center')
            ]
        },
        {
            id: 'dynatable_workbench',
            title: '台账双视图工作台指引',
            match: function (p) {
                return p.indexOf('/dynatable/t/') === 0 ||
                    p.indexOf('/shop/roster/') === 0 ||
                    (p.indexOf('/governance/') === 0 && p !== '/governance/petition' && p !== '/governance/word-forms');
            },
            steps: [
                step('#dtV2SwitchBar', '列表、A4 版式与版式微调切换', '日常检索与筛选用「列表查询视图」；打印或原样填报用「A4 打印版式视图」；调行高列宽字体用「版式微调」。', 'bottom', 'start'),
                step('#dtV2BtnClonePeriod', '期次结转与原样导出', '跨月或跨年填报时点击「期次结转」快速复制新期次；点击「导出原样 .xlsx」保留原表样式导出。', 'bottom', 'end'),
                step('#dtV2ListOps', '快捷增删行与列', '无需改动系统代码，可直接在台账顶部按需增行、减行或扩展新列。', 'bottom', 'end'),
                step(['#filterForm', '#dtV2ToggleAdvFilter'], '多条件查询与高级筛选', '输入关键词即时搜索，点击「高级筛选」可按字段组合过滤数据。', 'bottom', 'start'),
                step('#appendImportButton', '后续月份追加导入', '点击此处可上传后续新表格，按表头自动匹配并追加数据到当前台账中。', 'bottom', 'end'),
                step('#recordTable thead', '台账数据表与敏感脱敏', '身份证号等敏感列默认脱敏保护，有权限人员点击「查看明文」后可核对或编辑。', 'bottom', 'center')
            ]
        },
        {
            id: 'batch_import_ops',
            title: '导入批次运维指引',
            match: function (p) { return p === '/import/batches'; },
            steps: [
                step(['.custom-select:has(+ select[name="source_module"])', '#searchForm'], '按业务模块筛选批次', '居民、台账、选民、补贴、医保与民政对象的批量导入记录全部汇总在此，可按模块一键筛选。', 'bottom', 'start'),
                step(['.custom-select:has(+ select[name="status"])', '#searchForm'], '按执行状态排查异常', '大表导入在后台分批处理不卡顿；若某批次存在格式错误，可按「失败 / 已中止」快速定位。', 'bottom', 'start'),
                step('#dataTable thead', '查看导入报告与下载失败行', '点击行末「报告」查看新增与更新明细；存在错误行时点击「失败行」下载清单修正后重导。', 'bottom', 'center')
            ]
        },

        /* ═══════════════ 7. 系统设置与运维 ═══════════════ */
        {
            id: 'settings_system_update',
            title: '系统更新操作指引',
            match: function (p) { return p === '/settings/system-update'; },
            steps: [
                step('#suCheckBtn', '按需单向检查更新', '系统默认零后台外网请求，仅在管理员点击此按钮时向 Gitee 仓库查询最新版本与更新日志。', 'bottom', 'end'),
                step('#suOfflineCard', '离线升级包兜底入口', '如遇社区安全软件拦截外网下载或临时断网，可直接上传本地 .exe 安装包，走同样的安全校验与热备流程。', 'left', 'start'),
                step('#suBackupCard', '升级前自动热备记录', '每次升级前系统都会自动生成数据库明文 .db 快照，如新版本异常，管理员可按运维流程使用该快照回滚。', 'top', 'start')
            ]
        },
        {
            id: 'settings_center',
            title: '系统设置中心指引',
            match: function (p) { return p === '/settings' || p === '/settings/center'; },
            steps: [
                step('.sc-page-head', '系统设置中心', '集中管理机构品牌、提醒规则、业务联动、账号权限、字典选项、备份恢复、设备准入与数据库运维。', 'bottom', 'start'),
                step('.sc-set-grid', '按分组进入具体配置项', '仅展示当前账号有权限维护的设置卡片，点击任意卡片即可进入对应配置页。', 'top', 'start')
            ]
        },
        {
            id: 'settings_branding',
            title: '系统名称与品牌设置指引',
            match: function (p) { return p === '/settings/branding'; },
            steps: [
                step('#sysTitle', '自定义系统标题与社区名称', '修改系统名称与本社区全称后，左侧导航、登录页及导出证明落款将同步生效。', 'bottom', 'start'),
                step('#logoPreview', '上传社区机构徽标', '可上传社区专属徽标图片作为系统标识，保存后全站即时更新。', 'right', 'start')
            ]
        },
        {
            id: 'settings_notification',
            title: '提醒规则设置指引',
            match: function (p) { return p === '/settings/notification'; },
            steps: [
                step('#enableBirthday', '高龄与生日提醒开关', '开启后系统会在居民达到高龄津贴或生日关怀节点时自动生成待办提醒。', 'bottom', 'start'),
                step(['#ageSettings .sc-field', '#ageSettings'], '配置重点年龄提醒节点', '可按本地区高龄补贴政策自定义 60、70、80、90 周岁等提醒阈值并保存生效。', 'top', 'start')
            ]
        },
        {
            id: 'settings_linkage',
            title: '业务联动与政策配置指引',
            match: function (p) { return p === '/settings/linkage'; },
            steps: [
                step(['#tabPolicy', '#tabSync'], '补贴联动与同步规则切换', '在此配置各类民生补贴与居民主档的联动核查规则及自动同步策略。', 'bottom', 'start'),
                step('#softAddForm', '接入自定义补贴台账', '可将新建的专项补贴台账接入全局联动，指定身份证列与金额列即可参与自动核对。', 'top', 'start'),
                step('#btnSaveLinkage', '保存联动配置', '调整规则后务必点击「保存配置」，新规则将立即对后续数据生效。', 'bottom', 'end')
            ]
        },
        {
            id: 'settings_passphrase',
            title: '启动口令管理指引',
            match: function (p) { return p === '/settings/startup-passphrase'; },
            steps: [
                step('#slotForm', '新增管理员启动口令', '支持为多位社区负责人分别设置独立启动口令，任意一位解锁后系统即可提供服务。', 'bottom', 'start'),
                step('#slotList', '管理已启用口令槽位', '人员岗位变动时可随时停用或删除旧口令，保障敏感数据安全。', 'top', 'start')
            ]
        },
        {
            id: 'user_mgmt',
            title: '用户账号管理指引',
            match: function (p) { return p === '/user-mgmt'; },
            steps: [
                step('#searchForm', '检索工作人员账号', '按用户名、姓名或启用状态快速查找社区工作人员账号。', 'bottom', 'start'),
                step('.sc-page-head__actions', '新增账号与重置密码', '点击新增按钮为新入职人员创建账号并分配对应业务角色。', 'bottom', 'end'),
                step('.sc-table-wrap thead', '账号列表与启停管理', '离岗人员可直接停用账号以保留历史操作留痕，防止数据丢失。', 'bottom', 'center')
            ]
        },
        {
            id: 'role_mgmt',
            title: '角色与权限管理指引',
            match: function (p) { return p === '/role-mgmt'; },
            steps: [
                step('.sc-page-head__actions', '新增业务角色', '可按岗位（如民政专干、党建专干、网格员、安全员）创建独立角色。', 'bottom', 'end'),
                step('.sc-table-wrap thead', '精细化分配模块权限', '点击角色行的「配置权限」，可按模块勾选查看、新增、编辑、导入与导出权限，实现最小权限隔离。', 'bottom', 'center')
            ]
        },
        {
            id: 'dict_mgmt_guide',
            title: '字典管理操作指引',
            match: function (p) { return p === '/dict'; },
            steps: [
                step(['#categoryList .sc-list__item', '#categoryList'], '选择或新增字典分类', '左侧列出全站共用的下拉选项分类（如片区网格、民族、政治面貌、安全隐患等级等）；管理员可新增自定义分类。', 'right', 'start'),
                step('#currentCategoryName', '确认当前维护分类', '点击左侧任意分类后，此处显示当前选中的分类名称，右侧同步加载该分类下的全部选项。', 'bottom', 'start'),
                step('.sc-page-head__actions .sc-btn--primary', '新增字典条目', '选中分类后点击此处即可追加新选项，填写显示名称与排序号保存后全站即时生效。', 'left', 'start'),
                step('.sc-grid__main .sc-table-wrap thead', '维护条目排序与启停', '支持编辑选项名称、调整排序或停用不再使用的旧选项，不影响历史已录入数据。', 'bottom', 'center')
            ]
        },
        {
            id: 'backup_list',
            title: '数据备份与恢复指引',
            match: function (p) { return p === '/backup'; },
            steps: [
                step(['label[for="inputAutoBackup"]', '#settingsForm'], '配置自动定时备份', '建议开启每日自动加密备份并设置保留天数，防范误操作或硬件故障导致数据丢失。', 'bottom', 'start'),
                step(['.sc-grid__main .sc-dz-wrap', '.sc-grid__side .sc-btn--primary', '.sc-page-head__actions'], '手动备份与数据恢复', '重要数据变更前可先手动触发一次加密备份；必要时可上传历史 .wbak 备份文件恢复。', 'bottom', 'end'),
                step(['.sc-grid__main .sc-table-wrap thead', '#backupBody'], '历史备份记录列表', '列表中保留每次备份的时间、体积与来源，支持下载离线副本异地保存。', 'top', 'center')
            ]
        },
        {
            id: 'device_mgmt',
            title: '局域网设备准入指引',
            match: function (p) { return p === '/device-mgmt'; },
            steps: [
                step('#pendingBadge', '设备审批状态汇总', '实时显示待审批、已准入与已撤销的局域网办公电脑数量。', 'bottom', 'start'),
                step(['.sc-table-wrap thead', '#deviceBody'], '批准准入与撤销授权', '新办公电脑首次连接时会出现在待审批列表；批准后即可签发凭证，离职或淘汰电脑可随时撤销准入。', 'top', 'center')
            ]
        },
        {
            id: 'log_list',
            title: '操作审计日志指引',
            match: function (p) { return p === '/log'; },
            steps: [
                step('#searchForm', '按操作人、模块与时间检索', '系统自动记录关键增删改、导出、解密查看与权限变更行为，可按条件精准溯源。', 'bottom', 'start'),
                step('#exportBtn', '导出审计日志', '迎检或安全核查时可一键导出当前筛选范围内的审计记录。', 'bottom', 'end')
            ]
        },
        {
            id: 'db_admin_guide',
            title: '数据库管理面板指引',
            match: function (p) { return p === '/db-admin'; },
            steps: [
                step('.db-stat-grid', '实时库况与最近加密备份', '顶部四联卡展示数据库体积、表与总记录数、存储页占用及最近一次加密备份时间，维护前请先确认备份正常。', 'bottom', 'start'),
                step('#btnShowNotice', '分级安全护栏须知', '核心业务表默认只读防误改；所有结构维护操作执行前都会自动生成加密备份，点此可随时查阅安全说明。', 'left', 'start'),
                step('.db-tabs', '三大运维分区切换', '「数据表目录」只读查阅表结构；「建表与结构维护」执行加列、建索引与压缩整理；「系统体检与审计」执行完整性检查与审计查阅。', 'bottom', 'start'),
                step('#tableSearch', '按中文用途快速查表', '输入中文名称或配合模块筛选快速定位数据表，点击任意表行即可展开字段说明与数据概况。', 'bottom', 'start')
            ]
        }
    ];

    /* 兜底通用指引：覆盖任何动态子页或新拓展页，确保全站无指引盲区 */
    var GENERIC_TOUR = {
        id: 'generic_page_guide',
        title: '当前页面操作指引',
        match: function () { return true; },
        steps: [
            step('.sc-page-head__actions', '页面主要操作区', '页头右侧集中放置本页常用的新增、导入、导出及更多功能按钮。', 'bottom', 'end'),
            step(['#searchForm', '#filterForm', '.sc-toolbar'], '条件检索与筛选区', '输入关键词或选择筛选条件后即可快速缩小列表范围，支持重置恢复全部记录。', 'bottom', 'start'),
            step(['#dataTable thead', '#recordTable thead', '.sc-table-wrap thead'], '业务数据列表区', '列表中展示当前模块核心字段，点击行内操作按钮可查看详情、编辑或导出。', 'bottom', 'center'),
            step('#globalSearch', '全站快捷搜索（Ctrl+K）', '在任意页面按 Ctrl+K 均可快速检索居民档案并直达个人详情。', 'bottom', 'center')
        ]
    };

    function currentUserKey() {
        var name = $.trim($('.sc-usermenu__name').first().text() || '');
        return name || 'anon';
    }

    function doneStorageKey(tourId) {
        return 'resudent_tour_done:' + currentUserKey() + ':' + tourId;
    }

    function isTourDone(tourId) {
        try {
            if (Array.isArray(window.__SC_TOUR_DONE__) && window.__SC_TOUR_DONE__.indexOf(tourId) !== -1) {
                return true;
            }
        } catch (e) {}
        try { return localStorage.getItem(doneStorageKey(tourId)) === '1'; } catch (e) { return false; }
    }

    function markTourDone(tourId) {
        try { localStorage.setItem(doneStorageKey(tourId), '1'); } catch (e) {}
        try {
            if (!Array.isArray(window.__SC_TOUR_DONE__)) window.__SC_TOUR_DONE__ = [];
            if (window.__SC_TOUR_DONE__.indexOf(tourId) === -1) window.__SC_TOUR_DONE__.push(tourId);
        } catch (e) {}
        try {
            var csrfMeta = document.querySelector('meta[name="csrf-token"]');
            var headers = { 'Content-Type': 'application/json' };
            if (csrfMeta && csrfMeta.content) headers['X-CSRFToken'] = csrfMeta.content;
            if (window.fetch) {
                window.fetch('/auth/tour-done', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: headers,
                    body: JSON.stringify({ tour_id: tourId })
                }).catch(function () {});
            }
        } catch (e) {}
    }

    function findTourForPath(pathname) {
        var p = normPath(pathname || window.location.pathname || '/');
        for (var i = 0; i < TOURS.length; i++) {
            if (TOURS[i].match(p)) return TOURS[i];
        }
        return GENERIC_TOUR;
    }

    function isNodeVisible(el) {
        if (!el || !el.isConnected) return false;
        var style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
            return false;
        }
        if (el.getClientRects().length === 0) return false;
        var rect = el.getBoundingClientRect();
        return rect.width >= 8 && rect.height >= 8;
    }

    function resolveVisibleSelector(selectorOrList) {
        if (!selectorOrList) return null;
        var list = Array.isArray(selectorOrList) ? selectorOrList : [selectorOrList];
        for (var i = 0; i < list.length; i++) {
            var sel = list[i];
            if (!sel) continue;
            try {
                var el = document.querySelector(sel);
                if (isNodeVisible(el)) return sel;
            } catch (e) {
                continue;
            }
        }
        return null;
    }

    function getHeaderSafeHeight() {
        var header = document.querySelector('.app-header');
        if (!header) return 72;
        var rect = header.getBoundingClientRect();
        return Math.max(64, Math.ceil(rect.height) + 12);
    }

    function ensureElementInSafeViewport(el) {
        if (!el || el.closest('.app-header') || el.closest('.app-sidebar')) return;
        var headerH = getHeaderSafeHeight();
        var rect = el.getBoundingClientRect();
        var vh = window.innerHeight || document.documentElement.clientHeight || 800;
        if (rect.top < headerH || rect.bottom > vh - 24) {
            var targetY = window.pageYOffset + rect.top - headerH - 12;
            if (targetY < 0) targetY = 0;
            try {
                window.scrollTo(0, targetY);
            } catch (e) {}
            if (refreshTimer) clearTimeout(refreshTimer);
            refreshTimer = setTimeout(function () {
                if (activeDriver && typeof activeDriver.refresh === 'function') {
                    try { activeDriver.refresh(); } catch (e) {}
                }
                refreshTimer = null;
            }, 60);
        }
    }

    function getDriverFactory() {
        if (window.driver && window.driver.js && typeof window.driver.js.driver === 'function') {
            return window.driver.js.driver;
        }
        return null;
    }

    function destroyActive() {
        if (autoTimer) {
            clearTimeout(autoTimer);
            autoTimer = null;
        }
        if (refreshTimer) {
            clearTimeout(refreshTimer);
            refreshTimer = null;
        }
        if (activeDriver) {
            try { activeDriver.destroy(); } catch (e) {}
            activeDriver = null;
        }
        restorePageSmoothScroll();
    }

    function suppressPageSmoothScroll() {
        if (scrollBehaviorBeforeTour === null) {
            scrollBehaviorBeforeTour = document.documentElement.style.scrollBehavior;
            document.documentElement.style.scrollBehavior = 'auto';
        }
    }

    function restorePageSmoothScroll() {
        if (scrollBehaviorBeforeTour !== null) {
            document.documentElement.style.scrollBehavior = scrollBehaviorBeforeTour;
            scrollBehaviorBeforeTour = null;
        }
    }

    function buildValidSteps(tour) {
        var out = [];
        for (var i = 0; i < tour.steps.length; i++) {
            var s = tour.steps[i];
            var resolved = resolveVisibleSelector(s.element);
            if (!resolved) continue;
            out.push({
                element: resolved,
                popover: s.popover
            });
        }
        return out;
    }

    function startTour(tour, isManual) {
        if (!tour) return;
        destroyActive();
        var factory = getDriverFactory();
        if (!factory) {
            if (isManual && typeof window.showToast === 'function') {
                window.showToast('当前环境未加载操作指引组件，请刷新页面后重试', 'warning');
            }
            return;
        }
        var validSteps = buildValidSteps(tour);
        if (!validSteps.length && tour !== GENERIC_TOUR) {
            validSteps = buildValidSteps(GENERIC_TOUR);
        }
        if (!validSteps.length) {
            if (isManual && typeof window.showToast === 'function') {
                window.showToast('当前页面暂无可引导的操作节点', 'info');
            }
            return;
        }
        suppressPageSmoothScroll();
        activeDriver = factory({
            showProgress: true,
            allowClose: true,
            smoothScroll: false,
            stagePadding: 6,
            stageRadius: 8,
            popoverOffset: 14,
            popoverClass: 'resudent-tour-popover',
            nextBtnText: '下一步',
            prevBtnText: '上一步',
            doneBtnText: '完成',
            progressText: '第 {{current}} / {{total}} 步',
            steps: validSteps,
            onHighlightStarted: function (element) {
                ensureElementInSafeViewport(element);
            },
            onDestroyed: function () {
                if (refreshTimer) {
                    clearTimeout(refreshTimer);
                    refreshTimer = null;
                }
                markTourDone(tour.id);
                activeDriver = null;
                restorePageSmoothScroll();
            }
        });
        activeDriver.drive();
    }

    function syncTopbarButton(tour) {
        var btn = document.getElementById('btnPageTour');
        if (!btn) return;
        if (!tour) {
            btn.hidden = true;
            btn.removeAttribute('data-tour-id');
            return;
        }
        btn.hidden = false;
        btn.setAttribute('data-tour-id', tour.id);
        btn.setAttribute('title', '查看' + tour.title);
    }

    function onRouteChange() {
        destroyActive();
        var tour = findTourForPath(window.location.pathname);
        syncTopbarButton(tour);
        /* 仅首次访问首页时自动弹出一次轻指引，其他页面由用户随时点击顶栏「指引」触发，避免打断日常办公 */
        if (tour && tour.id === 'shell_overview' && !isTourDone(tour.id) && getDriverFactory()) {
            autoTimer = setTimeout(function () {
                if (window.__scTourSuppressAuto || document.querySelector('.modal.show')) return;
                startTour(tour, false);
            }, 600);
        }
    }

    $(function () {
        $(document).on('click.resudentTour', '#btnPageTour', function () {
            var tour = findTourForPath(window.location.pathname);
            if (tour) startTour(tour, true);
        });
        /* 任意业务弹窗打开时立即关闭指引，防止浮层与弹窗重叠遮挡 */
        $(document).on('show.bs.modal.resudentTour', function () {
            destroyActive();
        });
        onRouteChange();
    });

    window.ResudentTour = {
        destroy: destroyActive,
        onRouteChange: onRouteChange,
        startCurrent: function () { startTour(findTourForPath(window.location.pathname), true); },
        listIds: function () { return TOURS.map(function (t) { return t.id; }); },
        findForPath: function (p) { var t = findTourForPath(p); return t ? t.id : null; }
    };
})();
