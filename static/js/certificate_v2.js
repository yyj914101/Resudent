/* Patch 190B：证明开具 1:1 交互原型前端逻辑（双模融合：HTML + DOCX 共存） */
(function () {
  'use strict';

  const root = document.getElementById('certAppRoot');
  if (!root) return;

  const DEFAULT_UNIT = root.dataset.defaultUnit || '石垭农村社区居民委员会';
  const DEFAULT_ISSUER = root.dataset.issuer || '';
  const $ = id => document.getElementById(id);

  // 全局状态
  const state = {
    mode: 'template',        // 'template' | 'adhoc' | 'cloned' | 'design'
    templates: [],
    activeTplId: null,
    activeTplDetail: null,   // 完整模板详情（含 template_content 或 word_schema）
    editingTplId: null,      // 设计模式下编辑已有模板时的 ID
    adhocWordTplId: '',
    adhocFilename: '',
    adhocSchema: null,
    clonedIssue: null,       // 照着再开一份的源记录
    activeResident: null,    // { id, name, id_card, ... }
    autofill: null,          // /api/resident/<id>/autofill 返回值
    canvasDirty: false,
    ledgerPage: 1,
    ledgerItems: [],
    voidTargetId: null,
    snapshotTargetId: null,
  };

  // 工具函数
  function csrfToken() {
    const m = document.querySelector('meta[name="csrf-token"]');
    return m ? (m.getAttribute('content') || '') : '';
  }

  function toast(msg, type) {
    if (typeof window.showToast === 'function') {
      window.showToast(msg, type || 'info');
      return;
    }
    let el = document.getElementById('certFallbackToast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'certFallbackToast';
      el.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:2000;background:#171717;color:#fff;padding:10px 16px;border-radius:8px;font-size:13px;box-shadow:0 8px 24px rgba(0,0,0,.22);max-width:380px;';
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.style.display = 'block';
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.style.display = 'none'; }, 3200);
  }

  function escHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function todayCn() {
    const d = new Date();
    return `${d.getFullYear()}年${String(d.getMonth() + 1).padStart(2, '0')}月${String(d.getDate()).padStart(2, '0')}日`;
  }

  function maskIdCard(val) {
    const s = String(val || '').trim();
    if (s.length >= 15) return s.slice(0, 6) + '********' + s.slice(-4);
    return s || '—';
  }

  async function apiJson(url, opts) {
    const options = Object.assign({ credentials: 'same-origin' }, opts || {});
    options.headers = Object.assign({}, options.headers || {});
    const token = csrfToken();
    if (token && (options.method || 'GET').toUpperCase() !== 'GET') {
      options.headers['X-CSRFToken'] = token;
    }
    if (options.json !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(options.json);
      delete options.json;
    }
    const resp = await fetch(url, options);
    let data = null;
    try { data = await resp.json(); } catch (e) { data = { success: false, msg: '服务端响应格式异常' }; }
    if (!resp.ok && data && data.success !== false) {
      data.success = false;
      data.msg = data.msg || `请求失败 (${resp.status})`;
    }
    return data;
  }

  function triggerDownload(url) {
    const a = document.createElement('a');
    a.href = url;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    setTimeout(() => a.remove(), 800);
  }

  function fontCssFromName(name) {
    const map = {
      '仿宋_GB2312': "FangSong, '仿宋_GB2312', 'STFangsong', serif",
      '宋体': "SimSun, '宋体', serif",
      '黑体': "SimHei, '黑体', sans-serif",
      '楷体_GB2312': "KaiTi, '楷体_GB2312', serif",
    };
    return map[name] || map['仿宋_GB2312'];
  }

  // 页面设置读写与画布联动
  function readPageSettings() {
    return {
      orientation: $('psOrientation').value || 'portrait',
      font_name: $('psFontFamily').value || '仿宋_GB2312',
      font_size: parseFloat($('psFontSize').value) || 16,
      line_height: parseFloat($('psLineHeight').value) || 1.75,
      margin_top: parseFloat($('psMarginTop').value) || 37,
      margin_bottom: parseFloat($('psMarginBottom').value) || 35,
      margin_left: parseFloat($('psMarginLeft').value) || 28,
      margin_right: parseFloat($('psMarginRight').value) || 26,
    };
  }

  function writePageSettings(ps) {
    const s = ps || {};
    $('psOrientation').value = s.orientation === 'landscape' ? 'landscape' : 'portrait';
    const fname = s.font_name || '仿宋_GB2312';
    if ([...$('psFontFamily').options].some(o => o.value === fname)) {
      $('psFontFamily').value = fname;
      $('rtFontSel').value = fname;
    }
    $('psFontSize').value = String(s.font_size || 16);
    $('psLineHeight').value = String(s.line_height || 1.75);
    $('psMarginTop').value = String(s.margin_top || 37);
    $('psMarginBottom').value = String(s.margin_bottom || 35);
    $('psMarginLeft').value = String(s.margin_left || 28);
    $('psMarginRight').value = String(s.margin_right || 26);
    applyPageSettings();
  }

  function applyPageSettings() {
    const sheet = $('a4Sheet');
    const s = readPageSettings();
    sheet.classList.toggle('is-landscape', s.orientation === 'landscape');
    sheet.style.fontFamily = fontCssFromName(s.font_name);
    sheet.style.setProperty('--doc-font-size', s.font_size + 'pt');
    sheet.style.setProperty('--doc-line-height', String(s.line_height));
    sheet.style.padding = `${Math.round(s.margin_top * 1.25)}px ${Math.round(s.margin_right * 1.6)}px ${Math.round(s.margin_bottom * 1.25)}px ${Math.round(s.margin_left * 1.6)}px`;
  }

  function resetOfficialDefault() {
    writePageSettings({
      orientation: 'portrait',
      font_name: '仿宋_GB2312',
      font_size: 16,
      line_height: 1.75,
      margin_top: 37,
      margin_bottom: 35,
      margin_left: 28,
      margin_right: 26,
    });
    toast('已恢复公文默认页面设置（A4纵向 · 仿宋_GB2312 · 16磅 · 1.75倍行距）', 'success');
  }

  // 模式切换：设计模式（自动展开排版工具条与页面设置）
  function setDesignMode(on) {
    $('varBar').classList.toggle('hidden', !on);
    $('btnSaveDesignedTpl').classList.toggle('hidden', !on);
    $('btnIssueAndDownload').classList.toggle('hidden', on);
    if (on) {
      $('formatBar').classList.remove('hidden');
      $('btnToggleFormat').textContent = '收起排版 ▴';
      $('pageSettingsPanel').classList.remove('hidden');
      $('btnTogglePageSet').textContent = '收起设置 ▴';
    }
  }

  // 左侧常用证明列表渲染（HTML 与 DOCX 统一呈现，零技术术语）
  function renderTplList() {
    const q = ($('tplSearchInput').value || '').trim().toLowerCase();
    const list = state.templates.filter(t => {
      if (!q) return true;
      return (t.name || '').toLowerCase().includes(q) || (t.cert_type || '').toLowerCase().includes(q);
    });
    $('tplTotalLabel').textContent = `${state.templates.length} 份`;
    const el = $('tplList');
    if (!list.length) {
      el.innerHTML = '<div style="text-align:center;color:var(--c-muted);padding:18px 0;font-size:12.5px">没有匹配的常用证明</div>';
      return;
    }
    el.innerHTML = list.map(t => {
      const active = state.mode === 'template' && Number(state.activeTplId) === Number(t.id) ? ' is-active' : '';
      const tag = t.engine_type === 'docx' ? 'Word原版' : (t.usage_count > 0 ? '高频' : '常用');
      const desc = t.cert_type ? `${t.cert_type}${t.usage_count ? ' · 已开 ' + t.usage_count + ' 次' : ''}` : '点击直接使用';
      const editBtn = t.engine_type !== 'docx'
        ? `<button type="button" class="cert-tpl-edit-btn" data-edit-tpl="${t.id}" title="编辑此模板">编辑</button>`
        : '';
      return `<div class="cert-tpl-item${active}" data-tpl-id="${t.id}" role="button" tabindex="0">
        <div class="cert-tpl-item__row">
          <span class="cert-tpl-item__name">${escHtml(t.name)}</span>
          <span class="cert-tpl-item__actions">
            ${editBtn}
            <span class="cert-tpl-item__tag">${tag}</span>
          </span>
        </div>
        <div class="cert-tpl-item__desc">${escHtml(desc)}</div>
      </div>`;
    }).join('');
  }

  // HTML 模板占位符替换
  function renderHtmlTemplateContent(rawHtml) {
    const afHtml = (state.autofill && state.autofill.html_values) ? state.autofill.html_values : {};
    const purpose = ($('purposeInput').value || '').trim();
    const copies = $('copiesSelect').value || '1';
    const map = Object.assign({
      '开具日期': todayCn(),
      '开具单位': DEFAULT_UNIT,
      '开具人': DEFAULT_ISSUER,
      '申请用途': purpose || '【申请用途】',
      '份数': copies,
    }, afHtml);
    return String(rawHtml || '').replace(/\{\{\s*([^{}]+?)\s*\}\}/g, (_, key) => {
      const k = key.trim();
      const v = map[k];
      return v ? escHtml(v) : `【${escHtml(k)}】`;
    });
  }

  // 将 WordFormStore 的 word_schema 渲染为可直接在 A4 纸上点击修改的段落与表格
  function renderDocxSchemaToHtml(schema, existingValues) {
    const blocks = (schema && schema.blocks) || [];
    const afDocx = (state.autofill && state.autofill.docx_values) ? state.autofill.docx_values : {};
    const afHtml = (state.autofill && state.autofill.html_values) ? state.autofill.html_values : {};
    const purpose = ($('purposeInput').value || '').trim();
    const savedVals = existingValues || {};

    function applyInlineTokens(text) {
      let s = String(text || '');
      const tokMap = Object.assign({
        '申请用途': purpose || '{{申请用途}}',
        '开具日期': todayCn(),
        '开具单位': DEFAULT_UNIT,
        '开具人': DEFAULT_ISSUER,
      }, afHtml);
      Object.keys(tokMap).forEach(k => {
        if (tokMap[k]) s = s.replace(new RegExp('\\{\\{\\s*' + k + '\\s*\\}\\}', 'g'), tokMap[k]);
      });
      return s;
    }

    const parts = [];
    blocks.forEach((blk, bi) => {
      if (!blk || typeof blk !== 'object') return;
      if (blk.type === 'paragraph') {
        const pKey = blk.id || `p_${bi}`;
        const rawText = savedVals[pKey] !== undefined ? savedVals[pKey] : (blk.text || '');
        const text = applyInlineTokens(rawText);
        const align = blk.align ? `text-align:${escHtml(blk.align)};` : '';
        const bold = blk.bold ? 'font-weight:700;' : '';
        parts.push(`<p class="cert-a4-editable" contenteditable="true" data-block-key="${escHtml(pKey)}" style="${align}${bold}">${escHtml(text)}</p>`);
      } else if (blk.type === 'table') {
        const rows = blk.rows || [];
        const trs = rows.map(row => {
          const cells = Array.isArray(row) ? row : (row && row.cells) || [];
          const tds = cells.map(cell => {
            if (!cell || typeof cell !== 'object' || cell.merged_skip) return '';
            const cid = cell.id || '';
            const bind = cell.bind || '';
            const isEditable = cell.editable !== false && !cell.is_label;
            let val = savedVals[cid] !== undefined ? savedVals[cid] : (cell.text || '');
            if (isEditable && bind && afDocx[bind]) {
              val = afDocx[bind];
            } else if (isEditable && bind === 'purpose' && purpose) {
              val = purpose;
            } else {
              val = applyInlineTokens(val);
            }
            const cs = cell.colspan > 1 ? ` colspan="${cell.colspan}"` : '';
            const rs = cell.rowspan > 1 ? ` rowspan="${cell.rowspan}"` : '';
            const tag = cell.is_label ? 'th' : 'td';
            const editAttr = isEditable
              ? ` contenteditable="true" data-cell-id="${escHtml(cid)}" data-bind="${escHtml(bind)}"`
              : ` data-cell-id="${escHtml(cid)}"`;
            return `<${tag}${cs}${rs}${editAttr}>${escHtml(val)}</${tag}>`;
          }).join('');
          return `<tr>${tds}</tr>`;
        }).join('');
        parts.push(`<table class="cert-a4-table">${trs}</table>`);
      }
    });
    return parts.join('') || '<p class="cert-a4-editable" contenteditable="true">（Word 文档无可编辑正文，请直接输入）</p>';
  }

  // 从当前 DOCX 画布采集用户修改后的 values 字典
  function collectDocxValuesFromCanvas() {
    const values = {};
    const body = $('docBody');
    body.querySelectorAll('[data-block-key]').forEach(el => {
      const k = el.getAttribute('data-block-key');
      if (k) values[k] = (el.innerText || '').trim();
    });
    body.querySelectorAll('[data-cell-id][contenteditable="true"]').forEach(el => {
      const cid = el.getAttribute('data-cell-id');
      if (cid) values[cid] = (el.innerText || '').trim();
    });
    return values;
  }

  function isCurrentDocxMode() {
    if (state.mode === 'adhoc') return true;
    if (state.mode === 'template' && state.activeTplDetail && state.activeTplDetail.engine_type === 'docx') return true;
    if (state.mode === 'cloned' && state.clonedIssue && state.clonedIssue.engine_type === 'docx' && state.clonedIssue.word_schema) return true;
    return false;
  }

  function flashCanvas() {
    const el = $('docBody');
    el.classList.remove('cert-flash-fill');
    void el.offsetWidth;
    el.classList.add('cert-flash-fill');
  }

  function renderCanvas(flash, existingDocxVals) {
    const body = $('docBody');

    if (state.mode === 'template') {
      const tpl = state.activeTplDetail;
      $('adhocBanner').classList.add('hidden');
      $('saveTplWrap').classList.add('hidden');
      if (!tpl) {
        body.innerHTML = '<p style="color:#737373;text-align:center;margin-top:80px;">请在左侧选择常用证明，或直接拖入 Word 文件</p>';
        return;
      }
      if (tpl.page_settings) writePageSettings(tpl.page_settings);
      if (tpl.engine_type === 'docx' && tpl.word_schema) {
        body.setAttribute('contenteditable', 'false');
        body.innerHTML = renderDocxSchemaToHtml(tpl.word_schema, existingDocxVals);
      } else {
        body.setAttribute('contenteditable', 'true');
        body.innerHTML = renderHtmlTemplateContent(tpl.template_content || '');
      }
    } else if (state.mode === 'adhoc') {
      $('adhocBannerText').textContent = `当前为临时拖入的 Word 证明（${state.adhocFilename}）：直接点纸上改字即可出号下载，默认不污染常用列表。`;
      $('adhocBanner').classList.remove('hidden');
      $('saveTplWrap').classList.remove('hidden');
      body.setAttribute('contenteditable', 'false');
      body.innerHTML = renderDocxSchemaToHtml(state.adhocSchema, existingDocxVals);
    } else if (state.mode === 'cloned' && state.clonedIssue) {
      const src = state.clonedIssue;
      $('adhocBannerText').textContent = `正在「照着再开一份」（复用「${src.template_name || '历史证明'}」的格式与措辞）：搜个新居民即可直接开具。`;
      $('adhocBanner').classList.remove('hidden');
      $('saveTplWrap').classList.add('hidden');
      if (src.page_settings) writePageSettings(src.page_settings);
      if (src.engine_type === 'docx' && src.word_schema) {
        body.setAttribute('contenteditable', 'false');
        const baseVals = (src.form_data && src.form_data.values) ? src.form_data.values : {};
        body.innerHTML = renderDocxSchemaToHtml(src.word_schema, existingDocxVals || baseVals);
      } else {
        body.setAttribute('contenteditable', 'true');
        let html = src.rendered_content || '';
        if (state.activeResident && src.subject_name) {
          html = html.split(src.subject_name).join(escHtml(state.activeResident.name));
        }
        if (state.autofill && state.autofill.id_card && src.subject_id_card) {
          html = html.split(src.subject_id_card).join(escHtml(state.autofill.id_card));
        }
        body.innerHTML = html;
      }
    }
    state.canvasDirty = false;
    if (flash) flashCanvas();
  }

  // 加载常用模板列表与详情
  async function loadTemplates(selectId) {
    const resp = await apiJson('/certificate/api/templates');
    if (!resp.success) {
      toast(resp.msg || '加载证明模板失败', 'danger');
      return;
    }
    state.templates = resp.data || [];
    const targetId = selectId || state.activeTplId || (state.templates[0] && state.templates[0].id);
    renderTplList();
    if (targetId && state.mode === 'template') {
      await selectTemplate(targetId, false);
    }
  }

  async function selectTemplate(tplId, flash) {
    state.mode = 'template';
    state.editingTplId = null;
    state.clonedIssue = null;
    setDesignMode(false);
    state.activeTplId = Number(tplId);
    renderTplList();
    const resp = await apiJson(`/certificate/api/template/${tplId}`);
    if (!resp.success) {
      toast(resp.msg || '加载模板内容失败', 'danger');
      return;
    }
    state.activeTplDetail = resp.data;
    renderCanvas(flash !== false);
  }

  // 上传临时 .docx 文件
  async function handleDocxFile(file) {
    if (!file) return;
    if (!/\.docx$/i.test(file.name)) {
      toast('仅支持 .docx 格式的 Word 文件（请先另存为 .docx）', 'warning');
      return;
    }
    const fd = new FormData();
    fd.append('file', file);
    fd.append('save_as_template', '0');
    toast(`正在解析「${file.name}」…`, 'info');
    const resp = await apiJson('/certificate/api/template/upload-docx', {
      method: 'POST',
      body: fd,
    });
    if (!resp.success) {
      toast(resp.msg || '解析 Word 文件失败', 'danger');
      return;
    }
    const d = resp.data || {};
    state.mode = 'adhoc';
    state.editingTplId = null;
    state.clonedIssue = null;
    state.adhocWordTplId = d.word_tpl_id;
    state.adhocFilename = d.filename || file.name;
    state.adhocSchema = d.word_schema;
    setDesignMode(false);
    $('chkSaveAsTpl').checked = false;
    $('newTplNameInput').classList.add('hidden');
    $('newTplNameInput').value = state.adhocFilename.replace(/\.docx$/i, '');
    renderTplList();
    renderCanvas(true);
    toast(`已载入「${state.adhocFilename}」，搜居民自动填或直接点纸上改字`, 'success');
  }

  // 居民搜索与自动回填
  let residentTimer = null;
  async function searchResidents(kw) {
    const q = (kw || '').trim();
    const dd = $('residentDropdown');
    if (!q) {
      dd.classList.add('hidden');
      return;
    }
    const resp = await apiJson(`/certificate/api/residents?keyword=${encodeURIComponent(q)}`);
    const rows = (resp && resp.success && Array.isArray(resp.data)) ? resp.data : [];
    if (!rows.length) {
      dd.innerHTML = '<div class="cert-res-opt" style="color:var(--c-muted)">无匹配居民（可直接在纸上手填）</div>';
    } else {
      dd.innerHTML = rows.map(r => `
        <div class="cert-res-opt" data-rid="${r.id}" data-name="${escHtml(r.name)}" data-group="${escHtml(r.village_group || '')}" data-idcard="${escHtml(r.id_card || '')}">
          <span><strong>${escHtml(r.name)}</strong>${r.gender ? ' · ' + escHtml(r.gender) : ''}${r.village_group ? ' · ' + escHtml(r.village_group) : ''}</span>
          <span class="cert-res-opt__meta">${escHtml(maskIdCard(r.id_card))}</span>
        </div>`).join('');
    }
    dd.classList.remove('hidden');
  }

  async function pickResident(rid, name, group, idCard) {
    $('residentDropdown').classList.add('hidden');
    $('residentSearchInput').value = `${name}${group ? '（' + group + ' · ' + maskIdCard(idCard) + '）' : ''}`;
    const resp = await apiJson(`/certificate/api/resident/${rid}/autofill`);
    if (!resp.success) {
      toast(resp.msg || '读取居民自动回填信息失败', 'danger');
      return;
    }
    state.activeResident = { id: Number(rid), name, group, id_card: resp.data.id_card || idCard };
    state.autofill = resp.data;
    if (state.mode !== 'design') {
      renderCanvas(true);
    }
    toast(`已自动填入 ${name} 的居民信息`, 'success');
  }

  // 一步开具并下载 Word
  async function issueAndDownload() {
    const btn = $('btnIssueAndDownload');
    const purpose = ($('purposeInput').value || '').trim();
    const copies = parseInt($('copiesSelect').value, 10) || 1;
    const isDocx = isCurrentDocxMode();

    btn.disabled = true;
    btn.textContent = '正在生成编号并归档…';
    try {
      let resp;
      if (isDocx) {
        const wordTplId = state.mode === 'adhoc'
          ? state.adhocWordTplId
          : (state.mode === 'cloned' ? state.clonedIssue.word_tpl_id : state.activeTplDetail.word_tpl_id);
        const tplId = state.mode === 'template' && state.activeTplDetail ? state.activeTplDetail.id : null;
        const values = collectDocxValuesFromCanvas();
        const saveAsTpl = state.mode === 'adhoc' && $('chkSaveAsTpl').checked;
        const newTplName = ($('newTplNameInput').value || '').trim();
        resp = await apiJson('/certificate/api/issue/create-docx', {
          method: 'POST',
          json: {
            word_tpl_id: wordTplId,
            template_id: tplId,
            resident_id: state.activeResident ? state.activeResident.id : null,
            subject_name: state.activeResident ? state.activeResident.name : '',
            subject_id_card: (state.autofill && state.autofill.id_card) || '',
            values,
            purpose,
            copies,
            issue_unit: DEFAULT_UNIT,
            save_as_template: saveAsTpl,
            new_template_name: newTplName,
            template_name: state.mode === 'adhoc' ? state.adhocFilename.replace(/\.docx$/i, '') : undefined,
          },
        });
      } else {
        const tplId = state.mode === 'cloned'
          ? (state.clonedIssue && state.clonedIssue.template_id)
          : (state.activeTplDetail && state.activeTplDetail.id);
        if (!tplId) {
          toast('请先选择一份常用证明或拖入 Word 文件', 'warning');
          return;
        }
        const htmlVals = Object.assign({}, (state.autofill && state.autofill.html_values) || {});
        if (!htmlVals['姓名'] && state.activeResident) htmlVals['姓名'] = state.activeResident.name;
        const renderedOverride = $('docBody').innerHTML;
        resp = await apiJson('/certificate/api/issue/create', {
          method: 'POST',
          json: {
            template_id: tplId,
            resident_id: state.activeResident ? state.activeResident.id : null,
            values: htmlVals,
            purpose,
            copies,
            issue_unit: DEFAULT_UNIT,
            rendered_override: renderedOverride,
          },
        });
      }

      if (!resp.success) {
        toast(resp.msg || '开具失败', 'danger');
        return;
      }
      const d = resp.data || {};
      toast('已开具并固化存档，正在下载 Word', 'success');
      if (d.id) {
        triggerDownload(`/certificate/api/issue/word/${d.id}`);
      }
      if (d.saved_template) {
        await loadTemplates(d.saved_template.id);
      }
      await loadLedger(1);
    } finally {
      btn.disabled = false;
      btn.innerHTML = '<span>3</span> 开具并下载 Word';
    }
  }

  // 新建 / 编辑 HTML 模板保存
  async function openDesignMode(existingTplId) {
    state.mode = 'design';
    state.editingTplId = existingTplId ? Number(existingTplId) : null;
    setDesignMode(true);
    $('saveTplWrap').classList.add('hidden');
    $('adhocBanner').classList.remove('hidden');
    $('docBody').setAttribute('contenteditable', 'true');

    if (state.editingTplId) {
      const resp = await apiJson(`/certificate/api/template/${state.editingTplId}`);
      if (!resp.success) {
        toast(resp.msg || '读取模板失败', 'danger');
        return;
      }
      const t = resp.data;
      $('adhocBannerText').textContent = `编辑证明模板「${t.name}」：保留完整富文本排版、变量插入与右侧公文页面设置。`;
      $('designTplName').value = t.name || '';
      $('designCertType').value = t.cert_type || '自定义证明';
      $('docBody').innerHTML = t.template_content || '';
      writePageSettings(t.page_settings);
    } else {
      $('adhocBannerText').textContent = '新建证明模板模式：保留完整富文本排版、变量插入与右侧公文页面设置，保存后即出现在左侧常用列表。';
      $('designTplName').value = '';
      $('designCertType').value = '自定义证明';
      $('docBody').innerHTML = `
        <h2 style="text-align:center;">证 明</h2>
        <p style="text-indent:2em;">兹证明我社区居民 <strong>{{姓名}}</strong>，性别 <strong>{{性别}}</strong>，身份证号 <strong>{{身份证号}}</strong>，现居住于 <strong>{{现住址}}</strong>，情况属实。</p>
        <p style="text-indent:2em;">本证明仅用于 <strong>{{申请用途}}</strong>，特此证明。</p>
        <p style="text-align:right;margin-top:32px;">{{开具单位}}<br>{{开具日期}}</p>`;
    }
    renderTplList();
    $('designTplName').focus();
  }

  async function saveDesignedTemplate() {
    const name = ($('designTplName').value || '').trim();
    const certType = ($('designCertType').value || '').trim() || '自定义证明';
    const content = ($('docBody').innerHTML || '').trim();
    if (!name) {
      toast('请填写模板名称', 'warning');
      $('designTplName').focus();
      return;
    }
    const url = state.editingTplId
      ? `/certificate/api/template/update/${state.editingTplId}`
      : '/certificate/api/template/create';
    const resp = await apiJson(url, {
      method: 'POST',
      json: {
        name,
        cert_type: certType,
        template_content: content,
        page_settings: readPageSettings(),
        is_active: true,
      },
    });
    if (!resp.success) {
      toast(resp.msg || '保存模板失败', 'danger');
      return;
    }
    const saved = resp.data || {};
    state.mode = 'template';
    state.editingTplId = null;
    setDesignMode(false);
    await loadTemplates(saved.id);
    toast(`已保存模板「${saved.name || name}」并切换到开具模式`, 'success');
  }

  // 开具台账加载与渲染
  async function loadLedger(page) {
    state.ledgerPage = page || 1;
    const kw = ($('ledgerSearch').value || '').trim();
    const st = $('ledgerStatusFilter').value || '';
    const qs = new URLSearchParams({
      page: String(state.ledgerPage),
      limit: '15',
      keyword: kw,
      status: st,
    });
    const resp = await apiJson(`/certificate/api/issues?${qs.toString()}`);
    if (!resp.success) {
      toast(resp.msg || '加载开具台账失败', 'danger');
      return;
    }
    const d = resp.data || {};
    const items = d.items || [];
    const total = Number(d.total || items.length || 0);
    state.ledgerItems = items;
    $('ledgerCount').textContent = String(total);
    $('ledgerSummary').textContent = `共 ${total} 条记录 · 第 ${state.ledgerPage} 页`;

    const tbody = $('ledgerTbody');
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;padding:28px;color:var(--c-muted)">暂无匹配的证明开具记录</td></tr>';
    } else {
      tbody.innerHTML = items.map(item => {
        const isVoid = item.status === 'void';
        const badge = isVoid
          ? `<span class="cert-badge cert-badge--void" title="${escHtml(item.void_reason || '')}">已作废</span>`
          : '<span class="cert-badge cert-badge--ok">已开具</span>';
        return `<tr>
          <td><strong>${escHtml(item.template_name)}</strong></td>
          <td>${escHtml(item.subject_name || '—')}</td>
          <td class="cert-mono">${escHtml(maskIdCard(item.subject_id_card))}</td>
          <td>${escHtml(item.purpose || '—')}</td>
          <td class="cert-mono">${escHtml((item.issued_at || '').slice(0, 16))}</td>
          <td>${badge}</td>
          <td style="text-align:right">
            <button type="button" class="cert-btn cert-btn--secondary cert-btn--sm" data-act="clone" data-id="${item.id}">照着再开一份</button>
            <button type="button" class="cert-btn cert-btn--ghost cert-btn--sm" data-act="snapshot" data-id="${item.id}">重下原件</button>
            ${!isVoid ? `<button type="button" class="cert-btn cert-btn--danger-text" data-act="void" data-id="${item.id}">作废</button>` : ''}
          </td>
        </tr>`;
      }).join('');
    }

    // 分页按钮
    const pages = Math.max(1, Math.ceil(total / 15));
    const pag = $('ledgerPagination');
    pag.innerHTML = '';
    if (pages > 1) {
      const prev = document.createElement('button');
      prev.type = 'button';
      prev.className = 'cert-btn cert-btn--secondary cert-btn--sm';
      prev.textContent = '上一页';
      prev.disabled = state.ledgerPage <= 1;
      prev.addEventListener('click', () => loadLedger(state.ledgerPage - 1));
      const next = document.createElement('button');
      next.type = 'button';
      next.className = 'cert-btn cert-btn--secondary cert-btn--sm';
      next.textContent = '下一页';
      next.disabled = state.ledgerPage >= pages;
      next.addEventListener('click', () => loadLedger(state.ledgerPage + 1));
      pag.appendChild(prev);
      pag.appendChild(next);
    }
  }

  // 视图切换
  function switchView(view) {
    const isIssue = view === 'issue';
    $('viewIssue').classList.toggle('hidden', !isIssue);
    $('viewLedger').classList.toggle('hidden', isIssue);
    $('tabIssueBtn').classList.toggle('is-active', isIssue);
    $('tabLedgerBtn').classList.toggle('is-active', !isIssue);
    $('tabIssueBtn').setAttribute('aria-selected', String(isIssue));
    $('tabLedgerBtn').setAttribute('aria-selected', String(!isIssue));
    if (!isIssue) loadLedger(state.ledgerPage);
  }

  // 事件绑定
  $('tabIssueBtn').addEventListener('click', () => switchView('issue'));
  $('tabLedgerBtn').addEventListener('click', () => switchView('ledger'));

  $('tplSearchInput').addEventListener('input', renderTplList);
  $('tplList').addEventListener('click', e => {
    const editBtn = e.target.closest('[data-edit-tpl]');
    if (editBtn) {
      e.stopPropagation();
      openDesignMode(editBtn.getAttribute('data-edit-tpl'));
      return;
    }
    const item = e.target.closest('.cert-tpl-item[data-tpl-id]');
    if (item) selectTemplate(item.getAttribute('data-tpl-id'), true);
  });

  // 拖入 / 选择 .docx
  $('btnPickDocx').addEventListener('click', e => { e.stopPropagation(); $('docxFileInput').click(); });
  $('wordDropzone').addEventListener('click', e => {
    if (e.target === $('docxFileInput')) return;
    $('docxFileInput').click();
  });
  $('docxFileInput').addEventListener('change', e => {
    const f = e.target.files && e.target.files[0];
    if (f) handleDocxFile(f);
    e.target.value = '';
  });
  $('wordDropzone').addEventListener('dragover', e => {
    e.preventDefault();
    $('wordDropzone').classList.add('is-dragover');
  });
  $('wordDropzone').addEventListener('dragleave', () => $('wordDropzone').classList.remove('is-dragover'));
  $('wordDropzone').addEventListener('drop', e => {
    e.preventDefault();
    $('wordDropzone').classList.remove('is-dragover');
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) handleDocxFile(f);
  });

  $('btnExitAdhoc').addEventListener('click', () => {
    state.mode = 'template';
    state.editingTplId = null;
    state.clonedIssue = null;
    setDesignMode(false);
    renderTplList();
    renderCanvas(false);
  });

  // 居民搜索
  $('residentSearchInput').addEventListener('input', () => {
    clearTimeout(residentTimer);
    residentTimer = setTimeout(() => searchResidents($('residentSearchInput').value), 220);
  });
  $('residentSearchInput').addEventListener('focus', () => {
    if ($('residentSearchInput').value.trim()) searchResidents($('residentSearchInput').value);
  });
  $('residentDropdown').addEventListener('click', e => {
    const row = e.target.closest('.cert-res-opt[data-rid]');
    if (!row) return;
    pickResident(
      row.getAttribute('data-rid'),
      row.getAttribute('data-name') || '',
      row.getAttribute('data-group') || '',
      row.getAttribute('data-idcard') || ''
    );
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('.cert-resident-picker')) $('residentDropdown').classList.add('hidden');
  });

  // 用途即时联动（未手动大幅改写时刷新）
  $('purposeInput').addEventListener('input', () => {
    if (state.mode !== 'design' && !state.canvasDirty) renderCanvas(false);
  });
  $('docBody').addEventListener('input', () => { state.canvasDirty = true; });

  // 排版工具条 & 页面设置折叠切换
  $('btnToggleFormat').addEventListener('click', () => {
    const hidden = $('formatBar').classList.toggle('hidden');
    $('btnToggleFormat').textContent = hidden ? '排版工具 ▾' : '收起排版 ▴';
  });
  $('btnTogglePageSet').addEventListener('click', () => {
    const hidden = $('pageSettingsPanel').classList.toggle('hidden');
    $('btnTogglePageSet').textContent = hidden ? '页面设置 ▾' : '收起设置 ▴';
  });

  // 富文本指令
  document.querySelectorAll('#formatBar .cert-rt-btn[data-command]').forEach(btn => {
    btn.addEventListener('mousedown', e => e.preventDefault());
    btn.addEventListener('click', () => {
      try { document.execCommand(btn.getAttribute('data-command'), false, null); } catch (e) {}
    });
  });
  $('rtBlockSel').addEventListener('change', () => {
    try { document.execCommand('formatBlock', false, $('rtBlockSel').value); } catch (e) {}
  });
  $('rtFontSel').addEventListener('change', () => {
    $('psFontFamily').value = $('rtFontSel').value;
    applyPageSettings();
  });
  $('rtSizeSel').addEventListener('change', () => {
    $('psFontSize').value = $('rtSizeSel').value;
    applyPageSettings();
  });
  $('rtColorInput').addEventListener('input', () => {
    try { document.execCommand('foreColor', false, $('rtColorInput').value); } catch (e) {}
  });

  // 页面设置输入联动
  ['psOrientation', 'psFontFamily', 'psFontSize', 'psLineHeight', 'psMarginTop', 'psMarginBottom', 'psMarginLeft', 'psMarginRight'].forEach(id => {
    $(id).addEventListener('input', applyPageSettings);
    $(id).addEventListener('change', applyPageSettings);
  });
  $('btnOfficialDefault').addEventListener('click', resetOfficialDefault);

  // 新建模板 & 变量快捷插入（Patch 198：记录编辑区最后光标 Range，确保点击变量按钮稳定插入）
  let savedEditorRange = null;
  function captureEditorRange() {
    const body = $('docBody');
    const sel = window.getSelection();
    if (!body || !sel || !sel.rangeCount) return;
    const range = sel.getRangeAt(0);
    if (body.contains(range.commonAncestorContainer)) {
      savedEditorRange = range.cloneRange();
    }
  }
  ['keyup', 'mouseup', 'input', 'focus'].forEach(evt => {
    $('docBody').addEventListener(evt, captureEditorRange);
  });

  $('btnNewTemplate').addEventListener('click', () => openDesignMode(null));
  document.querySelectorAll('#varBar .cert-var-chip').forEach(btn => {
    btn.addEventListener('mousedown', e => {
      captureEditorRange();
      e.preventDefault();
    });
    btn.addEventListener('click', () => {
      const token = (btn.getAttribute('data-var') || '').trim();
      if (!token) return;
      const body = $('docBody');
      body.focus();
      const sel = window.getSelection();
      let range = null;
      if (sel && sel.rangeCount && body.contains(sel.anchorNode)) {
        range = sel.getRangeAt(0);
      } else if (savedEditorRange && body.contains(savedEditorRange.commonAncestorContainer)) {
        range = savedEditorRange.cloneRange();
        sel.removeAllRanges();
        sel.addRange(range);
      }
      if (range) {
        let inserted = false;
        try { inserted = !!document.execCommand('insertText', false, token); } catch (e) { inserted = false; }
        if (!inserted) {
          range.deleteContents();
          const textNode = document.createTextNode(token);
          range.insertNode(textNode);
          range.setStartAfter(textNode);
          range.collapse(true);
          sel.removeAllRanges();
          sel.addRange(range);
        }
        captureEditorRange();
        return;
      }
      const paragraphs = body.querySelectorAll('p');
      const pEl = paragraphs.length ? paragraphs[paragraphs.length - 1] : body;
      pEl.appendChild(document.createTextNode(token));
    });
  });
  $('btnSaveDesignedTpl').addEventListener('click', saveDesignedTemplate);

  // 顺便存为常用模板勾选
  $('chkSaveAsTpl').addEventListener('change', () => {
    const checked = $('chkSaveAsTpl').checked;
    $('newTplNameInput').classList.toggle('hidden', !checked);
    if (checked) $('newTplNameInput').focus();
  });

  $('btnResetCanvas').addEventListener('click', () => {
    if (state.mode === 'design') {
      openDesignMode(state.editingTplId);
    } else {
      renderCanvas(true);
    }
    toast('已恢复当前证明的默认文案', 'info');
  });

  $('btnIssueAndDownload').addEventListener('click', issueAndDownload);

  function triggerCertPrint(mode) {
    document.body.classList.remove('cert-print-current', 'cert-print-snapshot');
    document.body.classList.add(mode === 'snapshot' ? 'cert-print-snapshot' : 'cert-print-current');
    const cleanup = () => {
      document.body.classList.remove('cert-print-current', 'cert-print-snapshot');
      window.removeEventListener('afterprint', cleanup);
    };
    window.addEventListener('afterprint', cleanup);
    window.print();
    setTimeout(cleanup, 1500);
  }
  if ($('btnPrintCurrentCert')) {
    $('btnPrintCurrentCert').addEventListener('click', () => triggerCertPrint('current'));
  }

  // 台账筛选与操作
  let ledgerTimer = null;
  $('ledgerSearch').addEventListener('input', () => {
    clearTimeout(ledgerTimer);
    ledgerTimer = setTimeout(() => loadLedger(1), 260);
  });
  $('ledgerStatusFilter').addEventListener('change', () => loadLedger(1));

  $('ledgerTbody').addEventListener('click', async e => {
    const btn = e.target.closest('button[data-act]');
    if (!btn) return;
    const act = btn.getAttribute('data-act');
    const id = Number(btn.getAttribute('data-id'));
    if (!id) return;

    if (act === 'clone') {
      const resp = await apiJson(`/certificate/api/issue/${id}`);
      if (!resp.success) { toast(resp.msg || '读取历史记录失败', 'danger'); return; }
      state.mode = 'cloned';
      state.editingTplId = null;
      state.clonedIssue = resp.data;
      state.activeResident = null;
      state.autofill = null;
      $('residentSearchInput').value = '';
      $('purposeInput').value = resp.data.purpose || '';
      setDesignMode(false);
      switchView('issue');
      renderTplList();
      renderCanvas(true);
      toast('已载入原版格式，搜个新居民即可直接出件', 'success');
    } else if (act === 'snapshot') {
      const resp = await apiJson(`/certificate/api/issue/${id}`);
      if (!resp.success) { toast(resp.msg || '读取定稿原件失败', 'danger'); return; }
      const d = resp.data;
      state.snapshotTargetId = id;
      $('snapshotModalTitle').textContent = `历史定稿原件 · ${d.template_name || '证明'}（已锁定不可篡改）`;
      $('snapshotPaper').innerHTML = `
        <div class="cert-a4-body">${d.rendered_content || '<p>（该记录为 Word 原件归档，请点击下方按钮直接下载定稿原件）</p>'}</div>`;
      $('snapshotModal').classList.remove('hidden');
    } else if (act === 'void') {
      const row = state.ledgerItems.find(x => Number(x.id) === id);
      state.voidTargetId = id;
      $('voidSerialLabel').textContent = row ? `${row.template_name || '证明'}${row.subject_name ? '（' + row.subject_name + '）' : ''}` : '该证明';
      $('voidReasonInput').value = '';
      $('voidModal').classList.remove('hidden');
      $('voidReasonInput').focus();
    }
  });

  // 弹窗关闭与确认
  $('btnCloseVoid').addEventListener('click', () => $('voidModal').classList.add('hidden'));
  $('btnCancelVoid').addEventListener('click', () => $('voidModal').classList.add('hidden'));
  $('btnConfirmVoid').addEventListener('click', async () => {
    const reason = ($('voidReasonInput').value || '').trim();
    if (!reason) { toast('请填写作废原因', 'warning'); return; }
    const resp = await apiJson(`/certificate/api/issue/void/${state.voidTargetId}`, {
      method: 'POST',
      json: { reason },
    });
    if (!resp.success) { toast(resp.msg || '作废失败', 'danger'); return; }
    $('voidModal').classList.add('hidden');
    toast(resp.msg || '已作废并记录审计留痕', 'success');
    await loadLedger(state.ledgerPage);
  });

  $('btnCloseSnapshot').addEventListener('click', () => $('snapshotModal').classList.add('hidden'));
  $('btnCloseSnapshot2').addEventListener('click', () => $('snapshotModal').classList.add('hidden'));
  $('btnDownloadSnapshot').addEventListener('click', () => {
    if (!state.snapshotTargetId) return;
    triggerDownload(`/certificate/api/issue/word/${state.snapshotTargetId}`);
    toast('正在下载历史定稿原件 Word', 'success');
  });
  if ($('btnPrintSnapshotCert')) {
    $('btnPrintSnapshotCert').addEventListener('click', () => triggerCertPrint('snapshot'));
  }

  // 初始化
  applyPageSettings();
  loadTemplates();
  loadLedger(1);
})();
