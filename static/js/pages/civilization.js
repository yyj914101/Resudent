/* static/js/pages/civilization.js — 089 + 155 文明实践站工作台（1:1 复刻前端重构原型）
 * 涵盖：
 * - 4 页签工作区切换 + 顶部 4 指标卡实时联动
 * - Tab 1：内联「活动记录台账 / 年度计划清单」子切换 + 搜索/来源类型筛选 + 点击行编辑 + 手工登记 + KV 批量抽取
 * - Tab 2：内联「实践队伍花名册 / 志愿者报名登记表」子切换 + 动态队伍胶囊筛选 + R12 脱敏表
 * - Tab 3：Word 公文摘要卡片 + 上传 + 直达 A4 编辑导出
 * - Tab 4：居民公约 .docx 上传换版 + 按活动名称建文件夹相册（关联活动台账 datalist）+ 092 附件区
 */
(function () {
    'use strict';

    var API = {
        stats: '/civilization/api/stats',
        overview: '/civilization/api/overview',
        actRows: '/civilization/api/activities/rows',
        actSave: '/civilization/api/activities/save',
        actDeleteBase: '/civilization/api/activities/',
        actClear: '/civilization/api/activities/clear',
        planRows: '/civilization/api/plans/rows',
        planImport: '/civilization/api/plans/import',
        planClear: '/civilization/api/plans/clear',
        teamRows: '/civilization/api/teams/rows',
        teamImport: '/civilization/api/teams/import',
        teamClear: '/civilization/api/teams/clear',
        wordDeleteBase: '/word-form/api/template/',
        list: '/civilization/api/conventions',
        save: '/civilization/api/conventions',
        edit: '/civilization/api/conventions/',
        remove: '/civilization/api/conventions/',
        convUploadDocx: '/civilization/api/conventions/upload-docx',
        kvPreview: '/civilization/api/activities/kv-preview',
        kvImport: '/civilization/api/activities/kv-import',
        wordList: '/word-form/api/templates?module_key=civilization',
        wordUpload: '/word-form/api/template/upload',
        albumFolders: '/civilization/api/albums/folders',
        albumPhotoBase: '/civilization/api/albums/photos/'
    };

    var _actSub = 'log';        // 'log' | 'plan'
    var _teamSub = 'roster';    // 'roster' | 'volunteers'
    var _selectedTeam = '全部';
    var CIV_PER_PAGE = 15;
    var _actPage = 1;
    var _planPage = 1;
    var _teamPage = 1;
    var _activities = [];
    var _plans = [];
    var _teamCounts = [];
    var _teamMembers = [];
    var _volunteers = [];
    var _kvPayload = null;
    var _albumFolders = [];
    var _conventionCount = 0;
    var _selectedFolderId = '';

    function request(url, opts) {
        return fetch(url, opts || {}).then(function (resp) {
            if (resp.status === 401) { window.location.href = '/auth/login'; return null; }
            return resp.text().then(function (text) {
                var body = null;
                try { body = text ? JSON.parse(text) : null; } catch (e) { body = null; }
                if (!body || typeof body !== 'object') {
                    body = { success: false, msg: '返回内容解析失败（HTTP ' + resp.status + '）' };
                }
                body.__status = resp.status;
                return body;
            });
        }, function () {
            return { success: false, msg: '网络异常，请检查连接后重试', __status: 0 };
        });
    }

    function post(url, payload) {
        return request(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload || {})
        });
    }

    function report(body, okText) {
        if (!body) return;
        if (body.success) { showToast(okText || body.msg || '操作成功', 'success'); return; }
        var tone = (body.__status === 400 || body.__status === 409) ? 'warning' : 'danger';
        showToast(body.msg || ('操作失败（HTTP ' + (body.__status || 0) + '）'), tone);
    }

    function d(v) { return v === null || v === undefined || v === '' ? '—' : v; }

    /* ── 1. 指标卡与概览 ── */
    function loadStats() {
        var year = new Date().getFullYear();
        var statYear = document.getElementById('civStatYear');
        if (statYear) statYear.textContent = year;
        request(API.stats + '?year=' + year).then(function (body) {
            if (!body || !body.success) return;
            var s = (body.data.sessions && body.data.sessions.data) || {};
            var p = (body.data.person_visits && body.data.person_visits.data) || {};
            document.getElementById('civSessions').textContent = s.sessions != null ? s.sessions : 0;
            document.getElementById('civPersonVisits').textContent = p.person_visits != null ? p.person_visits : 0;
        });
    }

    function loadOverview() {
        request(API.overview).then(function (body) {
            if (!body || !body.success || !body.data) return;
            var d0 = body.data;
            var sumEl = document.getElementById('civAssetsSummary');
            var subEl = document.getElementById('civAssetsSub');
            if (sumEl) sumEl.textContent = (d0.word_docs_count || 0) + ' 份';
            if (subEl) subEl.textContent = '活动照片 ' + (d0.album_photos_count || 0) + ' 张 · ' + (d0.album_folders_count || 0) + ' 个文件夹';
        });
    }

    /* ── 2. Tab 1：活动记录台账 & 年度计划清单（内联表格） ── */
    function renderActFilterOptions() {
        var sel = document.getElementById('actFilterSelect');
        if (!sel) return;
        var prev = sel.value;
        var uniq = [];
        var list = _actSub === 'log' ? _activities : _plans;
        var field = _actSub === 'log' ? 'source' : 'type';
        for (var i = 0; i < list.length; i++) {
            var v = (list[i][field] || '').trim();
            if (v && uniq.indexOf(v) === -1) uniq.push(v);
        }
        var label0 = _actSub === 'log' ? '全部数据来源' : '全部活动类型';
        sel.innerHTML = '<option value="">' + label0 + '</option>' +
            uniq.map(function (v) { return '<option value="' + escAttr(v) + '">' + esc(v) + '</option>'; }).join('');
        if (uniq.indexOf(prev) !== -1) sel.value = prev;
    }

    function renderActivitiesAndPlans() {
        var q = (document.getElementById('actSearch').value || '').trim().toLowerCase();
        var f = document.getElementById('actFilterSelect').value || '';
        document.getElementById('subBtnActLog').textContent = '活动记录台账（' + _activities.length + '）';
        document.getElementById('subBtnPlan').textContent = '年度计划清单（' + _plans.length + '）';
        document.getElementById('tabCntAct').textContent = String(_activities.length);

        var planSub = document.getElementById('civPlanProgressSub');
        if (planSub) {
            if (_plans.length) {
                var pct = Math.min(100, Math.round((_activities.length / _plans.length) * 100));
                planSub.textContent = '年度计划 ' + _activities.length + ' / ' + _plans.length + '（' + pct + '%）';
            } else {
                planSub.textContent = '尚未导入年度计划清单';
            }
        }

        // 更新新建文件夹 datalist（把所有真实活动主题填进候选）
        var dl = document.getElementById('civActivityNameDatalist');
        if (dl) {
            dl.innerHTML = _activities
                .filter(function (a) { return a.theme; })
                .map(function (a) { return '<option value="' + escAttr(a.theme) + '"></option>'; })
                .join('');
        }

        var logOps = document.getElementById('actLogToolbarOps');
        var planOps = document.getElementById('planToolbarOps');
        if (logOps) logOps.style.display = _actSub === 'log' ? 'flex' : 'none';
        if (planOps) planOps.style.display = _actSub === 'plan' ? 'flex' : 'none';

        if (_actSub === 'log') {
            document.getElementById('viewActLog').style.display = '';
            document.getElementById('viewPlanList').style.display = 'none';
            var rows = _activities.filter(function (a) {
                if (f && a.source !== f) return false;
                if (q && (a.theme + a.place + a.people + a.content + a.date).toLowerCase().indexOf(q) === -1) return false;
                return true;
            });
            var actTotal = rows.length;
            var actPages = Math.max(1, Math.ceil(actTotal / CIV_PER_PAGE));
            if (_actPage > actPages) _actPage = actPages;
            if (_actPage < 1) _actPage = 1;
            var actStat = document.getElementById('civActPageStat');
            if (actStat) actStat.textContent = '共 ' + actTotal + ' 条 · 每页 ' + CIV_PER_PAGE + ' 条 · 第 ' + _actPage + ' / ' + actPages + ' 页';
            if (typeof window.renderPagination === 'function' && document.getElementById('civActPagination')) {
                window.renderPagination('#civActPagination', actPages, _actPage, function (p) {
                    _actPage = p;
                    renderActivitiesAndPlans();
                });
            }
            var tbody = document.getElementById('actTableBody');
            if (!actTotal) {
                tbody.innerHTML = '<tr><td colspan="8" class="cv-empty-cell"><span class="cv-empty__text">暂无活动记录，可点击右上角「批量抽取 KV 单页表」或「+ 手工登记」。</span></td></tr>';
                return;
            }
            var actStart = (_actPage - 1) * CIV_PER_PAGE;
            tbody.innerHTML = rows.slice(actStart, actStart + CIV_PER_PAGE).map(function (a, idx) {
                var summary = a.content ? (a.content.length > 75 ? (a.content.slice(0, 75) + '…') : a.content) : '-';
                var badgeCls = (a.source && a.source.indexOf('.xlsx') !== -1) ? 'sc-badge--primary' : 'sc-badge--muted';
                var badgeTxt = (a.source && a.source.indexOf('.xlsx') !== -1) ? 'KV 单页抽取' : (a.source || '台账记录');
                return '<tr class="is-clickable" data-act-id="' + a.id + '">' +
                    '<td>' + (actStart + idx + 1) + '</td>' +
                    '<td><strong>' + esc(d(a.date)) + '</strong></td>' +
                    '<td class="cv-td-clip" title="' + escAttr(d(a.theme)) + '"><strong>' + esc(d(a.theme)) + '</strong></td>' +
                    '<td class="cv-td-clip" title="' + escAttr(a.content || '') + '">' + esc(summary) + '</td>' +
                    '<td class="cv-td-clip" title="' + escAttr(d(a.place)) + '">' + esc(d(a.place)) + '</td>' +
                    '<td class="cv-td-clip" title="' + escAttr(d(a.people)) + '">' + esc(d(a.people)) + '</td>' +
                    '<td><span class="sc-badge ' + badgeCls + '">' + esc(badgeTxt) + '</span></td>' +
                    '<td class="cv-table__op"><button type="button" class="sc-btn sc-btn--secondary" data-del-act="' + a.id + '">删除</button></td>' +
                    '</tr>';
            }).join('');
        } else {
            document.getElementById('viewActLog').style.display = 'none';
            document.getElementById('viewPlanList').style.display = '';
            var prows = _plans.filter(function (p) {
                if (f && p.type !== f) return false;
                if (q && (p.month + p.place + p.content + p.type + p.date).toLowerCase().indexOf(q) === -1) return false;
                return true;
            });
            var planTotal = prows.length;
            var planPages = Math.max(1, Math.ceil(planTotal / CIV_PER_PAGE));
            if (_planPage > planPages) _planPage = planPages;
            if (_planPage < 1) _planPage = 1;
            var planStat = document.getElementById('civActPageStat');
            if (planStat) planStat.textContent = '共 ' + planTotal + ' 条 · 每页 ' + CIV_PER_PAGE + ' 条 · 第 ' + _planPage + ' / ' + planPages + ' 页';
            if (typeof window.renderPagination === 'function' && document.getElementById('civActPagination')) {
                window.renderPagination('#civActPagination', planPages, _planPage, function (p) {
                    _planPage = p;
                    renderActivitiesAndPlans();
                });
            }
            var pbody = document.getElementById('planTableBody');
            if (!planTotal) {
                pbody.innerHTML = '<tr><td colspan="5" class="cv-empty-cell"><span class="cv-empty__text">暂无匹配的年度计划条目，可通过 Excel V2 上传《2026年文明实践活动计划清单.xlsx》。</span></td></tr>';
                return;
            }
            var planStart = (_planPage - 1) * CIV_PER_PAGE;
            pbody.innerHTML = prows.slice(planStart, planStart + CIV_PER_PAGE).map(function (p) {
                return '<tr>' +
                    '<td><span class="sc-badge sc-badge--muted">' + esc(d(p.month)) + '</span></td>' +
                    '<td>' + esc(d(p.date)) + '</td>' +
                    '<td>' + esc(d(p.place)) + '</td>' +
                    '<td>' + esc(d(p.content)) + '</td>' +
                    '<td><span class="sc-badge sc-badge--primary">' + esc(d(p.type)) + '</span></td>' +
                    '</tr>';
            }).join('');
        }
    }

    function loadActivitiesAndPlans() {
        Promise.all([request(API.actRows), request(API.planRows)]).then(function (arr) {
            if (arr[0] && arr[0].success && arr[0].data) _activities = arr[0].data.rows || [];
            if (arr[1] && arr[1].success && arr[1].data) _plans = arr[1].data.rows || [];
            renderActFilterOptions();
            renderActivitiesAndPlans();
        });
    }

    function openActivityModal(row) {
        document.getElementById('f_act_id').value = row ? row.id : '';
        document.getElementById('activityModalTitle').textContent = row ? '编辑活动记录' : '手工登记活动记录';
        document.getElementById('f_act_date').value = row ? (row.date || '') : new Date().toISOString().slice(0, 10);
        document.getElementById('f_act_place').value = row ? (row.place || '') : '';
        document.getElementById('f_act_theme').value = row ? (row.theme || '') : '';
        document.getElementById('f_act_people').value = row ? (row.people || '') : '';
        document.getElementById('f_act_content').value = row ? (row.content || '') : '';
        var ef = document.getElementById('f_act_effect');
        if (ef) ef.value = row ? (row.effect || '') : '';
        document.getElementById('actModalSourceHint').textContent = row ? ('来源：' + (row.source || '台账记录')) : '写入软表 civilization_activity';
        getModal('activityModal').show();
    }

    function saveActivityForm(evt) {
        evt.preventDefault();
        var payload = {
            id: document.getElementById('f_act_id').value || null,
            date: document.getElementById('f_act_date').value.trim(),
            place: document.getElementById('f_act_place').value.trim(),
            theme: document.getElementById('f_act_theme').value.trim(),
            people: document.getElementById('f_act_people').value.trim(),
            content: document.getElementById('f_act_content').value.trim(),
            effect: (document.getElementById('f_act_effect') ? document.getElementById('f_act_effect').value.trim() : '')
        };
        post(API.actSave, payload).then(function (body) {
            report(body, '活动记录已保存');
            if (body && body.success) {
                getModal('activityModal').hide();
                loadStats();
                loadActivitiesAndPlans();
            }
        });
    }

    /* ── 3. Tab 2：队伍与志愿者（胶囊筛选 + R12 脱敏表） ── */
    function renderTeams() {
        document.getElementById('subBtnTeamRoster').textContent = '实践队伍花名册（' + _teamMembers.length + '）';
        document.getElementById('subBtnVolunteers').textContent = '志愿者报名登记表（' + _volunteers.length + '）';
        document.getElementById('tabCntTeams').textContent = String(_teamMembers.length + _volunteers.length);
        var tSum = document.getElementById('civTeamSummary');
        if (tSum) tSum.textContent = _teamMembers.length + ' / ' + _volunteers.length;
        var tSub = document.getElementById('civTeamSub');
        if (tSub) tSub.textContent = _teamCounts.length ? (_teamCounts.length + ' 支同构队伍 · Excel 多 Sheet') : 'Excel 多 Sheet 同构软表';

        var tUp = document.getElementById('teamUploadLabel');
        var vUp = document.getElementById('volUploadLabel');
        if (tUp) tUp.style.display = _teamSub === 'roster' ? '' : 'none';
        if (vUp) vUp.style.display = _teamSub === 'volunteers' ? '' : 'none';

        var pills = document.getElementById('teamPills');
        if (_teamSub === 'roster' && _teamCounts.length) {
            pills.style.display = 'flex';
            var allBtns = [{ name: '全部', count: _teamMembers.length }].concat(_teamCounts);
            pills.innerHTML = allBtns.map(function (t) {
                var on = _selectedTeam === t.name ? ' is-active' : '';
                return '<button type="button" class="cv-pill' + on + '" data-team="' + escAttr(t.name) + '">' +
                    esc(t.name) + ' · ' + t.count + '</button>';
            }).join('');
        } else {
            pills.style.display = 'none';
        }

        var q = (document.getElementById('teamSearch').value || '').trim().toLowerCase();
        var src = _teamSub === 'roster' ? _teamMembers : _volunteers;
        var rows = src.filter(function (m) {
            if (_teamSub === 'roster' && _selectedTeam !== '全部' && m.team !== _selectedTeam) return false;
            if (q && (m.name + m.addr + m.skill + m.job + m.team).toLowerCase().indexOf(q) === -1) return false;
            return true;
        });

        var teamTotal = rows.length;
        var teamPages = Math.max(1, Math.ceil(teamTotal / CIV_PER_PAGE));
        if (_teamPage > teamPages) _teamPage = teamPages;
        if (_teamPage < 1) _teamPage = 1;
        var teamStat = document.getElementById('civTeamPageStat');
        if (teamStat) teamStat.textContent = '共 ' + teamTotal + ' 条 · 每页 ' + CIV_PER_PAGE + ' 条 · 第 ' + _teamPage + ' / ' + teamPages + ' 页';
        if (typeof window.renderPagination === 'function' && document.getElementById('civTeamPagination')) {
            window.renderPagination('#civTeamPagination', teamPages, _teamPage, function (p) {
                _teamPage = p;
                renderTeams();
            });
        }
        var tbody = document.getElementById('teamTableBody');
        if (!teamTotal) {
            tbody.innerHTML = '<tr><td colspan="11" class="cv-empty-cell"><span class="cv-empty__text">暂无匹配的成员记录，可点击右上角「增量导入花名册」通过 Excel V2 挂载。</span></td></tr>';
            return;
        }
        var teamStart = (_teamPage - 1) * CIV_PER_PAGE;
        tbody.innerHTML = rows.slice(teamStart, teamStart + CIV_PER_PAGE).map(function (m) {
            var ageTxt = m.age ? (m.age + '岁') : '-';
            return '<tr>' +
                '<td><span class="sc-badge sc-badge--muted">' + esc(d(m.team)) + '</span></td>' +
                '<td><strong>' + esc(d(m.name)) + '</strong></td>' +
                '<td>' + esc(d(m.gender)) + '</td>' +
                '<td>' + esc(ageTxt) + '</td>' +
                '<td>' + esc(d(m.edu)) + '</td>' +
                '<td>' + esc(d(m.id_card)) + '</td>' +
                '<td>' + scPhone.cell(m.phone, { empty: '-' }) + '</td>' +
                '<td class="cv-td-clip" title="' + escAttr(d(m.addr)) + '">' + esc(d(m.addr)) + '</td>' +
                '<td>' + esc(d(m.politics)) + '</td>' +
                '<td class="cv-td-clip" title="' + escAttr(d(m.job)) + '">' + esc(d(m.job)) + '</td>' +
                '<td class="cv-td-clip" title="' + escAttr(d(m.skill)) + '">' + esc(d(m.skill)) + '</td>' +
                '</tr>';
        }).join('');
    }

    function loadTeams() {
        request(API.teamRows).then(function (body) {
            if (!body || !body.success || !body.data) return;
            _teamCounts = body.data.team_counts || [];
            _teamMembers = body.data.team_members || [];
            _volunteers = body.data.volunteers || [];
            renderTeams();
        });
    }

    /* ── 4. Tab 3：Word 公文卡片网格 ── */
    function loadWordDocs() {
        request(API.wordList).then(function (body) {
            if (!body || !body.success) return;
            var items = (body.data || []).filter(function (x) { return x.category !== 'convention'; });
            var cnt = document.getElementById('tabCntWordDocs');
            if (cnt) cnt.textContent = String(items.length);
            var grid = document.getElementById('civWordDocsGrid');
            if (!grid) return;
            if (!items.length) {
                grid.innerHTML = '<p class="cv-placeholder">暂无上传的 Word 公文，点击右上角「上传 .docx 公文」即可添加。</p>';
                return;
            }
            grid.innerHTML = items.map(function (doc) {
                var meta = (doc.paragraphs_count || 0) + ' 段' + (doc.updated_at ? (' · ' + doc.updated_at.slice(0, 10)) : '');
                return '<div class="cv-doc-card">' +
                    '<div>' +
                    '<div class="cv-doc-card__head">' +
                    '<div class="cv-doc-card__title">' + esc(doc.filename || doc.title) + '</div>' +
                    '<span class="sc-badge sc-badge--muted">Word 公文</span>' +
                    '</div>' +
                    '<div class="cv-doc-card__excerpt">' + esc(doc.excerpt || '纯段落公文，支持在线 A4 改字与原位导出 .docx') + '</div>' +
                    '</div>' +
                    '<div class="cv-doc-card__foot">' +
                    '<span>' + esc(meta) + '</span>' +
                    '<div class="cv-card__actions">' +
                    '<button type="button" class="sc-btn sc-btn--secondary cv-btn" data-del-word="' + escAttr(doc.id) + '">删除</button>' +
                    '<a class="sc-btn sc-btn--secondary cv-btn" href="/word-form/?tpl_id=' + encodeURIComponent(doc.id) + '">在线编辑 / A4 预览</a>' +
                    '</div></div></div>';
            }).join('');
        });
    }

    function uploadWordDoc(file) {
        var fd = new FormData();
        fd.append('file', file);
        fd.append('module_key', 'civilization');
        fd.append('category', 'doc');
        request(API.wordUpload, { method: 'POST', body: fd }).then(function (body) {
            report(body, '已上传公文，可直接打开编辑或导出打印');
            if (body && body.success) {
                loadWordDocs();
                loadOverview();
            }
        });
    }

    /* ── 5. Tab 4：居民公约（Word 文件）+ 活动图片相册 ── */
    function clauseLines(text) {
        return String(text || '').split(/\r?\n/).map(function (line) {
            return line.trim().replace(
                /^(?:[一二三四五六七八九十百]+[、.．]|\d+[、.．)）]|[（(]\d+[)）])\s*/, ''
            ).trim();
        }).filter(function (s) { return s.length > 0; });
    }

    function renderCurrent(row) {
        var box = document.getElementById('currentConvention');
        var editBtn = document.getElementById('editConventionBtn');
        if (!row) {
            box.innerHTML = '<p class="cv-placeholder">尚未发布居民公约：点击「上传新版 .docx（换版）」或「手工新增版本」发布第一版。</p>';
            editBtn.style.display = 'none';
            return;
        }
        editBtn.style.display = '';
        editBtn.dataset.id = row.id;
        var wordLink = row.word_template_id
            ? '<a class="sc-btn sc-btn--secondary cv-btn" href="/word-form/?tpl_id=' + encodeURIComponent(row.word_template_id) + '">' +
              '<i class="bi bi-file-earmark-word"></i> Word 在线编辑 / 原位导出</a>'
            : '';
        var html = '<div class="cv-convention">' +
            '<div class="cv-convention__meta"><span>现行版本：<strong>' + esc(row.title) + '</strong>' +
            '（更新于 <span class="cv-convention__num">' + esc(d(row.updated_at)) + '</span>' +
            (row.created_by ? ' · 登记人 ' + esc(row.created_by) : '') + '）</span>' + wordLink + '</div>';
        var lines = clauseLines(row.content);
        if (lines.length) {
            html += '<ol class="cv-convention__list">';
            for (var i = 0; i < lines.length; i++) {
                html += '<li>' + esc(lines[i]) + '</li>';
            }
            html += '</ol>';
        } else {
            html += '<p class="cv-placeholder">本版本未填写正文，可点击「编辑现行版本」补充。</p>';
        }
        if (row.attachment_path && !row.word_template_id) {
            html += '<div class="cv-convention__attachment"><span class="sc-badge sc-badge--muted">' +
                '<i class="bi bi-paperclip"></i> 附件：' + escAttr(row.attachment_path) + '</span></div>';
        }
        html += '</div>';
        box.innerHTML = html;
    }

    function renderHistory(rows) {
        var fold = document.getElementById('conventionHistoryFold');
        var wrap = document.getElementById('conventionHistoryWrap');
        var tbody = document.getElementById('conventionHistoryBody');
        var count = document.getElementById('conventionHistoryCount');
        var hasRows = !!(rows && rows.length);
        if (count) count.textContent = hasRows ? rows.length : 0;
        if (fold) fold.hidden = !hasRows;
        if (!hasRows) { wrap.style.display = 'none'; tbody.innerHTML = ''; return; }
        var html = '';
        for (var i = 0; i < rows.length; i++) {
            var r = rows[i];
            var viewDoc = r.word_template_id
                ? '<a class="sc-btn sc-btn--secondary" href="/word-form/?tpl_id=' + encodeURIComponent(r.word_template_id) + '">查看 Word</a> '
                : '';
            html += '<tr>' +
                '<td>' + esc(d(r.title)) + '</td>' +
                '<td><span class="sc-badge sc-badge--muted">历史只读</span></td>' +
                '<td>' + esc(d(r.created_at)) + '</td>' +
                '<td>' + esc(d(r.created_by)) + '</td>' +
                '<td class="cv-table__op">' + viewDoc + '<button type="button" class="sc-btn sc-btn--secondary" data-del-id="' + r.id + '">删除</button></td>' +
                '</tr>';
        }
        tbody.innerHTML = html;
        wrap.style.display = '';
    }

    function syncTab4Count() {
        var totalPhotos = 0;
        for (var i = 0; i < _albumFolders.length; i++) {
            totalPhotos += (_albumFolders[i].photos || []).length;
        }
        var tabCnt = document.getElementById('tabCntAlbumPhotos');
        if (tabCnt) tabCnt.textContent = String(totalPhotos + _conventionCount);
    }

    function loadConventions() {
        request(API.list).then(function (body) {
            if (!body || !body.success) return;
            var cur = body.data.current;
            var hist = body.data.history || [];
            _conventionCount = (cur ? 1 : 0) + hist.length;
            syncTab4Count();
            renderCurrent(cur);
            renderHistory(hist);
        });
    }

    function openForm(row) {
        var isEdit = !!row;
        document.getElementById('conventionId').value = isEdit ? row.id : 0;
        document.getElementById('conventionModalTitle').textContent = isEdit ? '编辑现行公约' : '新增公约版本';
        document.getElementById('f_title').value = isEdit ? (row.title || '') : '';
        document.getElementById('f_content').value = isEdit ? (row.content || '') : '';
        document.getElementById('f_attachment_path').value = isEdit ? (row.attachment_path || '') : '';
        getModal('conventionModal').show();
    }

    function saveForm(evt) {
        evt.preventDefault();
        var id = parseInt(document.getElementById('conventionId').value, 10) || 0;
        var payload = {
            title: document.getElementById('f_title').value.trim(),
            content: document.getElementById('f_content').value.trim(),
            attachment_path: document.getElementById('f_attachment_path').value.trim()
        };
        var url = id > 0 ? (API.edit + id) : API.save;
        post(url, payload).then(function (body) {
            report(body, id > 0 ? '已保存' : '已发布，本版本为现行');
            if (body && body.success) {
                getModal('conventionModal').hide();
                loadConventions();
            }
        });
    }

    function deleteHistory(id) {
        post(API.remove + id + '/delete', {}).then(function (body) {
            report(body, '已删除');
            if (body && body.success) loadConventions();
        });
    }

    /* ── 6. Excel KV 批量抽取弹窗 ── */
    function handleKvFiles(files) {
        if (!files || !files.length) return;
        var fd = new FormData();
        for (var i = 0; i < files.length; i++) fd.append('files', files[i]);
        var st = document.getElementById('kvPreviewStatus');
        st.style.display = 'block';
        st.textContent = '正在解析上传的 KV 单页表...';
        request(API.kvPreview, { method: 'POST', body: fd }).then(function (body) {
            if (!body || !body.success) {
                st.textContent = (body && body.msg) || '解析失败';
                _kvPayload = null;
                document.getElementById('kvCommitBtn').disabled = true;
                return;
            }
            var data = body.data || {};
            _kvPayload = { headers: data.headers || [], rows: data.rows || [], skipped: data.skipped || [] };
            var skipNote = (data.skipped && data.skipped.length)
                ? ('；已自动跳过 ' + data.skipped.length + ' 份（如空白模板表）')
                : '';
            st.textContent = '共扫描 ' + (data.total_files || 0) + ' 份文件，成功抽取 ' + (data.matched_count || 0) + ' 条有效活动记录' + skipNote + '。';
            var wrap = document.getElementById('kvPreviewWrap');
            if (_kvPayload.rows.length) {
                var showCols = _kvPayload.headers.slice(0, 5);
                document.getElementById('kvPreviewHead').innerHTML = '<tr>' +
                    showCols.map(function (h) { return '<th class="sc-table__th">' + esc(h) + '</th>'; }).join('') + '</tr>';
                document.getElementById('kvPreviewBody').innerHTML = _kvPayload.rows.map(function (row) {
                    return '<tr>' + showCols.map(function (_, idx) {
                        var v = String(row[idx] || '');
                        return '<td>' + esc(v.length > 40 ? (v.slice(0, 40) + '…') : v) + '</td>';
                    }).join('') + '</tr>';
                }).join('');
                wrap.style.display = 'block';
                document.getElementById('kvCommitBtn').disabled = false;
            } else {
                wrap.style.display = 'none';
                document.getElementById('kvCommitBtn').disabled = true;
            }
        });
    }

    function commitKvImport() {
        if (!_kvPayload || !_kvPayload.rows.length) return;
        var btn = document.getElementById('kvCommitBtn');
        btn.disabled = true;
        post(API.kvImport, _kvPayload).then(function (body) {
            report(body, '已批量写入活动记录台账');
            if (body && body.success) {
                _kvPayload = null;
                getModal('kvImportModal').hide();
                loadStats();
                loadActivitiesAndPlans();
                loadOverview();
            } else {
                btn.disabled = false;
            }
        });
    }

    /* ── 7. 活动图片相册（左侧活动文件夹 + 右侧网格） ── */
    function renderAlbum() {
        var totalPhotos = 0;
        for (var i = 0; i < _albumFolders.length; i++) {
            totalPhotos += (_albumFolders[i].photos || []).length;
        }
        syncTab4Count();
        var fCnt = document.getElementById('albumFolderCount');
        if (fCnt) fCnt.textContent = _albumFolders.length + ' 个';

        var listEl = document.getElementById('albumFolderList');
        if (!_albumFolders.length) {
            _selectedFolderId = '';
            listEl.innerHTML = '<p class="cv-placeholder cv-folder-empty">暂无文件夹，请先新建</p>';
            document.getElementById('curAlbumFolderTitle').textContent = '请先新建或选择活动文件夹';
            document.getElementById('curAlbumFolderOps').style.display = 'none';
            document.getElementById('albumPhotoGrid').innerHTML = '';
            return;
        }
        if (!_albumFolders.some(function (f) { return f.id === _selectedFolderId; })) {
            _selectedFolderId = _albumFolders[0].id;
        }
        listEl.innerHTML = _albumFolders.map(function (f) {
            var active = f.id === _selectedFolderId ? ' is-active' : '';
            var cnt = (f.photos || []).length;
            return '<button type="button" class="cv-folder-item' + active + '" data-folder-id="' + escAttr(f.id) + '">' +
                '<span class="cv-folder-item__name" title="' + escAttr(f.name) + '"><i class="bi bi-folder2"></i> ' + esc(f.name) + '</span>' +
                '<span class="sc-badge sc-badge--muted">' + cnt + '</span>' +
                '</button>';
        }).join('');

        var cur = _albumFolders.filter(function (f) { return f.id === _selectedFolderId; })[0];
        if (!cur) return;
        document.getElementById('curAlbumFolderTitle').textContent = cur.name + (cur.activity_date ? (' · ' + cur.activity_date) : '') + '（共 ' + (cur.photos || []).length + ' 张）';
        document.getElementById('curAlbumFolderOps').style.display = 'flex';
        document.getElementById('albumDropTitle').textContent = '点击选择多张照片上传至「' + cur.name + '」';

        var grid = document.getElementById('albumPhotoGrid');
        var photos = cur.photos || [];
        if (!photos.length) {
            grid.innerHTML = '<p class="cv-placeholder">当前活动文件夹暂无照片，点击上方虚线框即可批量上传。</p>';
            return;
        }
        grid.innerHTML = photos.map(function (p) {
            var imgUrl = API.albumPhotoBase + encodeURIComponent(p.id) + '/download';
            return '<div class="cv-photo-card">' +
                '<a href="' + imgUrl + '" target="_blank" rel="noopener">' +
                '<img class="cv-photo-card__img" src="' + imgUrl + '" alt="' + escAttr(p.original_name) + '" loading="lazy">' +
                '</a>' +
                '<div class="cv-photo-card__body">' +
                '<div class="cv-photo-card__name" title="' + escAttr(p.original_name) + '">' + esc(p.original_name) + '</div>' +
                '<div class="cv-photo-card__foot">' +
                '<span>' + esc(p.created_at || '') + '</span>' +
                '<button type="button" class="sc-btn sc-btn--secondary" data-del-photo="' + escAttr(p.id) + '">删除</button>' +
                '</div></div></div>';
        }).join('');
    }

    function loadAlbumFolders() {
        request(API.albumFolders).then(function (body) {
            if (!body || !body.success || !body.data) return;
            _albumFolders = body.data.folders || [];
            renderAlbum();
        });
    }

    function openFolderModal(folder) {
        document.getElementById('albumFolderId').value = folder ? folder.id : '';
        document.getElementById('albumFolderModalTitle').textContent = folder ? '重命名活动文件夹' : '新建活动文件夹';
        document.getElementById('f_folder_name').value = folder ? folder.name : '';
        document.getElementById('f_folder_date').value = folder ? (folder.activity_date || '') : '';
        getModal('albumFolderModal').show();
    }

    function saveAlbumFolder(evt) {
        evt.preventDefault();
        var fid = document.getElementById('albumFolderId').value.trim();
        var payload = {
            name: document.getElementById('f_folder_name').value.trim(),
            activity_date: document.getElementById('f_folder_date').value.trim()
        };
        var url = fid ? (API.albumFolders + '/' + encodeURIComponent(fid) + '/rename') : API.albumFolders;
        post(url, payload).then(function (body) {
            report(body, fid ? '已更新文件夹名称' : '已创建活动文件夹');
            if (body && body.success) {
                if (body.data && body.data.id) _selectedFolderId = body.data.id;
                getModal('albumFolderModal').hide();
                loadAlbumFolders();
                loadOverview();
            }
        });
    }

    /* ── 8. 启动入口（兼容直接加载与 SPA 伪导航） ── */
    function boot() {
        loadStats();
        loadOverview();
        loadActivitiesAndPlans();
        loadTeams();
        loadWordDocs();
        loadConventions();
        loadAlbumFolders();

        /* 四页签切换 */
        document.querySelectorAll('[data-cv-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var key = this.getAttribute('data-cv-tab');
                document.querySelectorAll('[data-cv-tab]').forEach(function (b) {
                    var on = b.getAttribute('data-cv-tab') === key;
                    b.classList.toggle('is-active', on);
                    b.setAttribute('aria-selected', on ? 'true' : 'false');
                });
                document.querySelectorAll('[data-cv-panel]').forEach(function (p) {
                    p.classList.toggle('is-active', p.getAttribute('data-cv-panel') === key);
                });
            });
        });

        /* Tab 1 子切换、搜索、筛选、行点击编辑与手工登记 */
        document.getElementById('subBtnActLog').addEventListener('click', function () {
            _actSub = 'log';
            this.classList.add('is-active');
            document.getElementById('subBtnPlan').classList.remove('is-active');
            renderActFilterOptions();
            renderActivitiesAndPlans();
        });
        document.getElementById('subBtnPlan').addEventListener('click', function () {
            _actSub = 'plan';
            this.classList.add('is-active');
            document.getElementById('subBtnActLog').classList.remove('is-active');
            renderActFilterOptions();
            renderActivitiesAndPlans();
        });
        document.getElementById('actSearch').addEventListener('input', function () { _actPage = 1; _planPage = 1; renderActivitiesAndPlans(); });
        document.getElementById('actFilterSelect').addEventListener('change', function () { _actPage = 1; _planPage = 1; renderActivitiesAndPlans(); });
        document.getElementById('addActivityBtn').addEventListener('click', function () { openActivityModal(null); });
        document.getElementById('activityForm').addEventListener('submit', saveActivityForm);
        document.getElementById('actTableBody').addEventListener('click', function (evt) {
            var delBtn = evt.target.closest('[data-del-act]');
            if (delBtn) {
                evt.stopPropagation();
                if (!window.confirm('确认删除该条活动记录？')) return;
                post(API.actDeleteBase + encodeURIComponent(delBtn.getAttribute('data-del-act')) + '/delete', {}).then(function (body) {
                    report(body, '已删除活动记录');
                    if (body && body.success) { loadStats(); loadActivitiesAndPlans(); }
                });
                return;
            }
            var tr = evt.target.closest('tr[data-act-id]');
            if (!tr) return;
            var id = Number(tr.getAttribute('data-act-id'));
            var row = _activities.filter(function (a) { return Number(a.id) === id; })[0];
            if (row) openActivityModal(row);
        });

        /* 清空活动记录 / 直导与清空计划清单 */
        document.getElementById('clearActBtn').addEventListener('click', function () {
            if (!window.confirm('确认清空当前全部活动记录以便重新导入？此操作不可恢复。')) return;
            post(API.actClear, {}).then(function (body) {
                report(body, '已清空活动记录台账');
                if (body && body.success) { loadStats(); loadActivitiesAndPlans(); }
            });
        });
        document.getElementById('civPlanUploadInput').addEventListener('change', function () {
            if (!this.files || !this.files[0]) return;
            var fd = new FormData();
            fd.append('file', this.files[0]);
            this.value = '';
            request(API.planImport, { method: 'POST', body: fd }).then(function (body) {
                report(body, '年度计划清单导入成功');
                if (body && body.success) loadActivitiesAndPlans();
            });
        });
        document.getElementById('clearPlanBtn').addEventListener('click', function () {
            if (!window.confirm('确认清空当前年度计划清单？')) return;
            post(API.planClear, {}).then(function (body) {
                report(body, '已清空年度计划清单');
                if (body && body.success) loadActivitiesAndPlans();
            });
        });

        /* 直导与清空队伍花名册 / 志愿者报名表 */
        function uploadRoster(file, kind) {
            var fd = new FormData();
            fd.append('file', file);
            fd.append('kind', kind);
            request(API.teamImport, { method: 'POST', body: fd }).then(function (body) {
                report(body, '名册导入成功');
                if (body && body.success) { loadTeams(); loadOverview(); }
            });
        }
        document.getElementById('civTeamUploadInput').addEventListener('change', function () {
            if (this.files && this.files[0]) { uploadRoster(this.files[0], 'team'); this.value = ''; }
        });
        document.getElementById('civVolUploadInput').addEventListener('change', function () {
            if (this.files && this.files[0]) { uploadRoster(this.files[0], 'volunteer'); this.value = ''; }
        });
        document.getElementById('clearTeamBtn').addEventListener('click', function () {
            var kind = _teamSub === 'volunteers' ? 'volunteer' : 'team';
            var label = kind === 'volunteer' ? '志愿者报名登记表' : '实践队伍花名册';
            if (!window.confirm('确认清空「' + label + '」（含此前误导的残留软表）以便重新导入？')) return;
            post(API.teamClear, { kind: kind }).then(function (body) {
                report(body, '已清空' + label);
                if (body && body.success) { loadTeams(); loadOverview(); }
            });
        });

        /* Tab 3：Word 公文卡片删除 */
        document.getElementById('civWordDocsGrid').addEventListener('click', function (evt) {
            var btn = evt.target.closest('[data-del-word]');
            if (!btn || !window.confirm('确认删除该 Word 公文？删除后可重新上传。')) return;
            post(API.wordDeleteBase + encodeURIComponent(btn.getAttribute('data-del-word')) + '/delete', {}).then(function (body) {
                report(body, '已删除 Word 公文');
                if (body && body.success) { loadWordDocs(); loadOverview(); }
            });
        });

        /* Tab 2 子切换、搜索、队伍胶囊筛选 */
        document.getElementById('subBtnTeamRoster').addEventListener('click', function () {
            _teamSub = 'roster';
            _teamPage = 1;
            this.classList.add('is-active');
            document.getElementById('subBtnVolunteers').classList.remove('is-active');
            renderTeams();
        });
        document.getElementById('subBtnVolunteers').addEventListener('click', function () {
            _teamSub = 'volunteers';
            _teamPage = 1;
            this.classList.add('is-active');
            document.getElementById('subBtnTeamRoster').classList.remove('is-active');
            renderTeams();
        });
        document.getElementById('teamSearch').addEventListener('input', function () { _teamPage = 1; renderTeams(); });
        document.getElementById('teamPills').addEventListener('click', function (evt) {
            var btn = evt.target.closest('[data-team]');
            if (!btn) return;
            _selectedTeam = btn.getAttribute('data-team');
            _teamPage = 1;
            renderTeams();
        });

        /* 092 附件区 change 触发上传（契约保留） */
        var attFile = document.getElementById('attFile');
        if (attFile) {
            attFile.addEventListener('change', function () {
                if (this.files && this.files.length && typeof window.onAttachmentUpload === 'function') {
                    window.onAttachmentUpload();
                }
            });
        }

        /* Word 公文上传（顶部按钮 + Tab 3 按钮共用） */
        ['civWordDocInput'].forEach(function (id) {
            var el = document.getElementById(id);
            if (!el) return;
            el.addEventListener('change', function () {
                if (this.files && this.files[0]) {
                    uploadWordDoc(this.files[0]);
                    this.value = '';
                }
            });
        });

        /* 居民公约 .docx 上传换版 + 手工新增/编辑/历史删除 */
        var convDocx = document.getElementById('conventionDocxInput');
        if (convDocx) {
            convDocx.addEventListener('change', function () {
                if (!this.files || !this.files[0]) return;
                var fd = new FormData();
                fd.append('file', this.files[0]);
                this.value = '';
                request(API.convUploadDocx, { method: 'POST', body: fd }).then(function (body) {
                    report(body, '已上传新版居民公约 .docx 并设为现行');
                    if (body && body.success) {
                        loadConventions();
                        loadOverview();
                    }
                });
            });
        }
        document.getElementById('addConventionBtn').addEventListener('click', function () { openForm(null); });
        document.getElementById('editConventionBtn').addEventListener('click', function () {
            var id = parseInt(this.dataset.id, 10) || 0;
            if (!id) return;
            request(API.list).then(function (body) {
                if (body && body.success && body.data.current) openForm(body.data.current);
            });
        });
        document.getElementById('conventionForm').addEventListener('submit', saveForm);
        document.getElementById('conventionHistoryBody').addEventListener('click', function (evt) {
            var btn = evt.target.closest('[data-del-id]');
            if (btn && window.confirm('确认删除该历史版本？此操作不可恢复。')) {
                deleteHistory(parseInt(btn.dataset.delId, 10));
            }
        });

        /* KV 单页表批量抽取 */
        function openKv() {
            _kvPayload = null;
            document.getElementById('kvFilesInput').value = '';
            document.getElementById('kvPreviewStatus').style.display = 'none';
            document.getElementById('kvPreviewWrap').style.display = 'none';
            document.getElementById('kvCommitBtn').disabled = true;
            getModal('kvImportModal').show();
        }
        document.getElementById('openKvModalBtn').addEventListener('click', openKv);
        document.getElementById('openKvModalBtn2').addEventListener('click', openKv);
        document.getElementById('kvFilesInput').addEventListener('change', function () { handleKvFiles(this.files); });
        document.getElementById('kvCommitBtn').addEventListener('click', commitKvImport);

        /* 活动图片相册交互 */
        document.getElementById('newAlbumFolderBtn').addEventListener('click', function () { openFolderModal(null); });
        document.getElementById('renameAlbumFolderBtn').addEventListener('click', function () {
            var cur = _albumFolders.filter(function (f) { return f.id === _selectedFolderId; })[0];
            if (cur) openFolderModal(cur);
        });
        document.getElementById('deleteAlbumFolderBtn').addEventListener('click', function () {
            if (!_selectedFolderId || !window.confirm('确认删除该活动文件夹及其中的全部照片？')) return;
            post(API.albumFolders + '/' + encodeURIComponent(_selectedFolderId) + '/delete', {}).then(function (body) {
                report(body, '已删除活动文件夹');
                if (body && body.success) {
                    _selectedFolderId = '';
                    loadAlbumFolders();
                    loadOverview();
                }
            });
        });
        document.getElementById('albumFolderForm').addEventListener('submit', saveAlbumFolder);
        document.getElementById('albumFolderList').addEventListener('click', function (evt) {
            var btn = evt.target.closest('[data-folder-id]');
            if (!btn) return;
            _selectedFolderId = btn.getAttribute('data-folder-id');
            renderAlbum();
        });
        document.getElementById('albumPhotoInput').addEventListener('change', function () {
            if (!_selectedFolderId) { showToast('请先新建或选择一个活动文件夹', 'warning'); this.value = ''; return; }
            if (!this.files || !this.files.length) return;
            var fd = new FormData();
            for (var i = 0; i < this.files.length; i++) fd.append('files', this.files[i]);
            this.value = '';
            request(API.albumFolders + '/' + encodeURIComponent(_selectedFolderId) + '/upload', {
                method: 'POST', body: fd
            }).then(function (body) {
                report(body, '照片上传成功');
                if (body && body.success) {
                    loadAlbumFolders();
                    loadOverview();
                }
            });
        });
        document.getElementById('albumPhotoGrid').addEventListener('click', function (evt) {
            var btn = evt.target.closest('[data-del-photo]');
            if (!btn || !window.confirm('确认删除该活动照片？')) return;
            post(API.albumPhotoBase + encodeURIComponent(btn.getAttribute('data-del-photo')) + '/delete', {}).then(function (body) {
                report(body, '照片已删除');
                if (body && body.success) {
                    loadAlbumFolders();
                    loadOverview();
                }
            });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
