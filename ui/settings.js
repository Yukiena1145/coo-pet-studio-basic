/* Unified settings panel for the local figure studio.
 * Integration is callback based so this module never reads provider secrets,
 * project files, or application configuration directly.
 */
(() => {
  'use strict';

  const STYLE_ID = 'studio-settings-style';
  const ROOT_ID = 'studio-settings-dialog';
  const LAUNCHER_ID = 'studio-settings-launcher';
  const BACKDROP_ID = 'studio-global-backdrop';
  const DEFAULT_APPEARANCE = Object.freeze({
    accent: '#31645a', background: '#f4f7fc', backgroundImage: '',
    contrast: 100, brightness: 100, blur: 0, zoom:100,panX:0,panY:0,shade:0,tint:100,opacity:90
  });

  const STYLE = `
    html.studio-themed body{position:relative;isolation:isolate}
    html.studio-themed main{position:relative;z-index:1}
    #${BACKDROP_ID}{position:fixed;inset:-18px;z-index:0;pointer-events:none;
      background-color:var(--studio-app-background,#f4f7fc);
      background-image:var(--studio-app-background-image,none);background-size:cover;
      background-position:center;background-repeat:no-repeat;
      filter:contrast(var(--studio-app-contrast,100%)) brightness(var(--studio-app-brightness,100%))
        blur(var(--studio-app-blur,0px));transform:scale(1.025)}
    html.studio-themed,html.studio-themed body{background:transparent!important}
    html.studio-themed{background-color:var(--studio-app-background,#f4f7fc)!important}
    html.studio-themed header{background:rgba(255,255,255,.89)}
    html.studio-themed nav{background:rgba(255,255,255,.87)}
    html.studio-themed{--card:rgba(255,255,255,.89);--card2:rgba(255,255,255,.82)}
    #${LAUNCHER_ID}{position:fixed;left:10px;bottom:12px;z-index:90;min-width:176px;
      display:flex;align-items:center;justify-content:flex-start;gap:9px;padding:10px 14px;
      border:1px solid var(--line2,#d3deec);border-radius:11px;background:var(--card,#fff);
      color:var(--txt,#1e293b);box-shadow:0 3px 14px rgba(15,23,42,.15);font-family:inherit;
      font-size:13px;font-weight:600;line-height:1.3;cursor:pointer}
    #${LAUNCHER_ID}:hover{border-color:var(--blue,#31645a);color:var(--blue2,#31645a)}
    #${ROOT_ID}{width:min(920px,calc(100vw - 28px));max-width:920px;max-height:min(820px,calc(100vh - 28px));
      padding:0;border:1px solid var(--line2,#d3deec);border-radius:16px;color:var(--txt,#1e293b);
      background:var(--card,#fff);box-shadow:0 18px 70px rgba(15,23,42,.28);overflow:hidden}
    #${ROOT_ID}::backdrop{background:rgba(15,23,42,.48);backdrop-filter:blur(3px)}
    #${ROOT_ID} .ss-head{display:flex;align-items:center;gap:12px;padding:17px 20px;border-bottom:1px solid var(--line,#e3eaf4)}
    #${ROOT_ID} .ss-title{margin:0;font-size:18px;flex:1}
    #${ROOT_ID} .ss-close{border:1px solid var(--line2,#d3deec);border-radius:9px;background:transparent;color:inherit;
      width:36px;height:36px;font-size:19px;cursor:pointer}
    #${ROOT_ID} .ss-body{display:grid;grid-template-columns:170px minmax(0,1fr);min-height:0;grid-template-rows:minmax(0,1fr);height:min(680px,calc(100vh - 148px))}
    #${ROOT_ID} .ss-tabs{padding:14px 10px;border-right:1px solid var(--line,#e3eaf4);background:var(--card2,#f8fafd)}
    #${ROOT_ID} .ss-tab{display:block;width:100%;margin:0 0 5px;padding:10px 12px;text-align:left;border:1px solid transparent;
      border-radius:9px;background:transparent;color:inherit;font:inherit;cursor:pointer}
    #${ROOT_ID} .ss-tab[aria-selected="true"]{background:var(--blue-dim,#eff6ff);border-color:var(--line2,#d3deec);color:var(--blue2,#31645a);font-weight:650}
    #${ROOT_ID} .ss-content{min-width:0;padding:20px;overflow:auto}
    #${ROOT_ID} .ss-model-form .card{margin-top:14px;padding:14px;box-shadow:none}
    #${ROOT_ID} .ss-model-form h3{margin-top:18px}
    #${ROOT_ID} .ss-model-form input{min-width:0}
    #${ROOT_ID} .ss-model-form .btns{flex-wrap:wrap}
    #${ROOT_ID} .ss-row-detail{word-break:break-word}
    #${ROOT_ID} [data-status]{max-height:56px;overflow:auto}

    #${ROOT_ID} .ss-panel[hidden]{display:none}
    #${ROOT_ID} h3{margin:0 0 6px;font-size:16px}
    #${ROOT_ID} p{margin:4px 0 14px;color:var(--dim,#64748b);font-size:12.5px;line-height:1.6}
    #${ROOT_ID} .ss-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:13px}
    #${ROOT_ID} .ss-field{display:block;margin:0 0 14px;font-size:12px;color:var(--dim,#64748b)}
    #${ROOT_ID} .ss-field input[type="color"]{display:block;width:100%;height:40px;margin-top:5px;padding:3px}
    #${ROOT_ID} .ss-field input[type="range"]{display:block;width:100%;margin-top:7px}
    #${ROOT_ID} .ss-actions{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-top:12px}
    #${ROOT_ID} button.ss-action{padding:8px 12px;border:1px solid var(--line2,#d3deec);border-radius:8px;
      background:var(--card,#fff);color:inherit;font:inherit;font-size:12px;cursor:pointer}
    #${ROOT_ID} button.ss-action.primary{background:var(--blue,#31645a);border-color:var(--blue,#31645a);color:#fff}
    #${ROOT_ID} button.ss-action:disabled{opacity:.5;cursor:not-allowed}
    #${ROOT_ID} .ss-list{display:grid;gap:8px}
    #${ROOT_ID} .ss-row{display:flex;align-items:center;gap:12px;padding:11px 12px;border:1px solid var(--line,#e3eaf4);border-radius:10px;background:var(--card2,#f8fafd)}
    #${ROOT_ID} .ss-row-main{min-width:0;flex:1}
    #${ROOT_ID} .ss-row-title{font-weight:650;font-size:13px;overflow-wrap:anywhere}
    #${ROOT_ID} .ss-row-detail{font-size:11px;color:var(--dim,#64748b);overflow-wrap:anywhere}
    #${ROOT_ID} .ss-status{min-height:20px;margin-top:10px;color:var(--dim,#64748b);font-size:12px}
    #${ROOT_ID} .ss-empty{padding:16px;border:1px dashed var(--line2,#d3deec);border-radius:10px;color:var(--dim,#64748b);font-size:12px}
    #${ROOT_ID} .ss-path{width:100%;padding:9px;border:1px solid var(--line2,#d3deec);border-radius:8px;background:var(--card2,#f8fafd);color:inherit;font:inherit;font-size:12px}
    #${ROOT_ID} :focus-visible,#${LAUNCHER_ID}:focus-visible{outline:3px solid color-mix(in srgb,var(--blue,#31645a) 55%,transparent);outline-offset:2px}
    @media(max-width:660px){#${LAUNCHER_ID}{left:5px;bottom:8px;min-width:44px;padding:10px;justify-content:center}
      #${LAUNCHER_ID} .ss-launch-label{display:none}#${ROOT_ID} .ss-body{grid-template-columns:1fr;grid-template-rows:auto minmax(0,1fr)}
      #${ROOT_ID} .ss-tabs{display:flex;gap:5px;padding:8px;border-right:0;border-bottom:1px solid var(--line,#e3eaf4);overflow:auto}
      #${ROOT_ID} .ss-tab{white-space:nowrap;width:auto;margin:0;padding:8px 10px}#${ROOT_ID} .ss-content{padding:14px}
      #${ROOT_ID} .ss-grid{grid-template-columns:1fr}}
  `;

  function safeText(value, fallback = '') {
    return String(value == null ? fallback : value);
  }

  function hostOnly(value) {
    try { return new URL(String(value || '')).host || '未配置'; }
    catch (_) { return String(value || '未配置').replace(/^https?:\/\//i, '').split('/')[0] || '未配置'; }
  }

  function normalizedAppearance(value) {
    const src = value && typeof value === 'object' ? value : {};
    return {
      accent: /^#[0-9a-f]{6}$/i.test(src.accent) ? src.accent : DEFAULT_APPEARANCE.accent,
      background: /^#[0-9a-f]{6}$/i.test(src.background || src.bg) ? (src.background || src.bg) : DEFAULT_APPEARANCE.background,
      backgroundImage: /^data:image\/(?:webp|png|jpe?g|gif|avif);base64,/i.test(String(src.backgroundImage ?? src.bgImage ?? '')) ? (src.backgroundImage ?? src.bgImage) : '',
      contrast: clamp(src.contrast, 40, 180, 100),
      brightness: clamp(src.brightness, 25, 165, 100),
      blur: clamp(src.blur, 0, 30, 0),
      panX:clamp(src.panX,-100,100,0),panY:clamp(src.panY,-100,100,0),
      zoom:clamp(src.zoom,50,300,100),shade:clamp(src.shade,0,85,0),
      tint:clamp(src.tint,0,200,100),opacity:clamp(src.opacity,55,100,90)
    };
  }

  function clamp(value, min, max, fallback) {
    const n = Number(value);
    return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : fallback;
  }

  function mount(options = {}) {
    if (document.getElementById(ROOT_ID)) return document.getElementById(ROOT_ID)._studioSettingsApi;
    if (!document.getElementById(STYLE_ID)) {
      const style = document.createElement('style');
      style.id = STYLE_ID;
      style.textContent = STYLE;
      document.head.append(style);
    }

    const launcher = document.createElement('button');
    launcher.id = LAUNCHER_ID;
    launcher.type = 'button';
    launcher.setAttribute('aria-haspopup', 'dialog');
    launcher.setAttribute('aria-controls', ROOT_ID);
    launcher.innerHTML = '<span aria-hidden="true">⚙</span><span class="ss-launch-label">设置</span>';

    const dialog = document.createElement('dialog');
    dialog.id = ROOT_ID;
    dialog.setAttribute('aria-labelledby', 'studio-settings-title');
    dialog.innerHTML = `
      <div class="ss-head"><h2 class="ss-title" id="studio-settings-title">工坊设置</h2>
        <button class="ss-close" type="button" data-close aria-label="关闭设置">×</button></div>
      <div class="ss-body"><div class="ss-tabs" role="tablist" aria-label="设置分类">
        <button class="ss-tab" type="button" role="tab" id="ss-tab-appearance" aria-controls="ss-panel-appearance" aria-selected="true" data-tab="appearance">界面外观</button>
        <button class="ss-tab" type="button" role="tab" id="ss-tab-models" aria-controls="ss-panel-models" aria-selected="false" data-tab="models">模型提供商</button>
        <button class="ss-tab" type="button" role="tab" id="ss-tab-projects" aria-controls="ss-panel-projects" aria-selected="false" data-tab="projects">项目管理</button>
        <button class="ss-tab" type="button" role="tab" id="ss-tab-paths" aria-controls="ss-panel-paths" aria-selected="false" data-tab="paths">工作路径</button>
      </div><div class="ss-content">
        <section class="ss-panel" role="tabpanel" id="ss-panel-appearance" aria-labelledby="ss-tab-appearance" data-panel="appearance">
          <h3>整个界面的外观</h3><p>颜色、背景图片和图片效果会用于整个工坊界面。更改自动保存在本机工坊。拖动预览图取景，滚轮可缩放。</p>
          <div class="ss-grid">
            <label class="ss-field">界面强调色<input type="color" data-appearance="accent"></label>
            <label class="ss-field">界面底色<input type="color" data-appearance="background"></label>
          </div>
          <label class="ss-field">工坊背景图片<input type="file" accept="image/*" data-background-file></label>
          <div id="wallPreview"><div></div></div>
          <div class="ss-actions"><button type="button" class="ss-action" data-center>取景居中</button><span id="wallSaved" aria-live="polite"></span></div>
          <div class="ss-grid wallSettings">
            <label class="ss-field">缩放<output data-value="zoom"></output><input type="range" min="50" max="300" data-appearance="zoom"></label>
            <label class="ss-field">面板不透明度<output data-value="opacity"></output><input type="range" min="55" max="100" data-appearance="opacity"></label>
            <label class="ss-field">水平位置<output data-value="panX"></output><input type="range" min="-100" max="100" data-appearance="panX"></label>
            <label class="ss-field">垂直位置<output data-value="panY"></output><input type="range" min="-100" max="100" data-appearance="panY"></label>
            <label class="ss-field">模糊度<output data-value="blur"></output><input type="range" min="0" max="30" data-appearance="blur"></label>
            <label class="ss-field">压暗<output data-value="shade"></output><input type="range" min="0" max="85" data-appearance="shade"></label>
            <label class="ss-field">对比度<output data-value="contrast"></output><input type="range" min="40" max="180" data-appearance="contrast"></label>
            <label class="ss-field">亮度<output data-value="brightness"></output><input type="range" min="25" max="165" data-appearance="brightness"></label>
            <label class="ss-field">饱和度<output data-value="tint"></output><input type="range" min="0" max="200" data-appearance="tint"></label>
          </div>
          <div class="ss-actions"><button class="ss-action" type="button" data-clear-background>清除背景图片</button><button class="ss-action" type="button" data-reset-appearance>恢复默认外观</button></div>
        </section>
        <section class="ss-panel" role="tabpanel" id="ss-panel-models" aria-labelledby="ss-tab-models" data-panel="models" hidden>
          <h3>模型提供商</h3><p>点「编辑」定位到对应设置。原密钥不会显示。同一地址留空可保留密钥，换到新地址请重新填写。</p>
          <div class="ss-list" data-provider-list><div class="ss-empty">读取模型配置中</div></div>
          <div class="ss-model-form" data-model-form aria-label="模型详细设置"></div>
        </section>
        <section class="ss-panel" role="tabpanel" id="ss-panel-projects" aria-labelledby="ss-tab-projects" data-panel="projects" hidden>
          <h3>已有项目</h3><p>选择项目后继续制作。项目删除、重命名等管理操作由主程序提供，避免面板直接改动项目文件。</p>
          <div class="ss-list" data-project-list><div class="ss-empty">读取项目列表中</div></div>
          <div class="ss-actions"><button class="ss-action" type="button" data-refresh-projects>刷新列表</button><button class="ss-action primary" type="button" data-new-project>新建形象项目</button></div>
        </section>
        <section class="ss-panel" role="tabpanel" id="ss-panel-paths" aria-labelledby="ss-tab-paths" data-panel="paths" hidden>
          <h3>工作路径</h3><p>这里只展示当前工作区和安装位置。修改路径需由桌面主程序打开目录选择器并验证权限。</p>
          <label class="ss-field">工作区路径<input class="ss-path" type="text" readonly data-path="workspace" placeholder="主程序尚未提供工作区路径"></label>
          <label class="ss-field">角色项目数据目录<input class="ss-path" type="text" readonly data-path="project" placeholder="主程序尚未提供项目数据目录"></label>
          <label class="ss-field">桌宠安装目录<input class="ss-path" type="text" readonly data-path="install" placeholder="主程序尚未提供安装目录"></label>
          <label class="ss-field">拆层结果输出目录<input class="ss-path" type="text" readonly data-path="split_output" placeholder="主程序尚未提供拆层输出目录"></label>
          <div class="ss-actions"><button class="ss-action" type="button" data-choose-path="install">选择桌宠安装目录</button><button class="ss-action" type="button" data-choose-path="split_output">选择拆层输出目录</button><button class="ss-action primary" type="button" data-save-paths>保存路径</button></div>
          <div class="ss-status" data-path-status aria-live="polite"></div>
        </section>
      </div></div>
      <div class="ss-status" data-status role="status" aria-live="polite" style="padding:0 20px 14px"></div>`;

    document.body.append(launcher, dialog);
    const backdrop = ensureBackdrop();
    const status = dialog.querySelector('[data-status]');
    const appearance = normalizedAppearance(typeof options.getAppearance === 'function' ? options.getAppearance() : null);
    let pendingPaths = {};
    let modelsMounted = false;
    let lastFocus = null;

    function setStatus(message, error = false) {
      status.textContent = safeText(message);
      status.style.color = error ? 'var(--bad,#ef4444)' : 'var(--dim,#64748b)';
    }

    function applyGlobalAppearance() {
      document.documentElement.classList.add('studio-themed');
      document.documentElement.style.setProperty('--blue', appearance.accent);
      document.documentElement.style.setProperty('--blue2', appearance.accent);
      document.documentElement.style.setProperty('--studio-app-background', appearance.background);
      document.documentElement.style.setProperty('--studio-app-background-image', appearance.backgroundImage ? `url("${appearance.backgroundImage.replace(/["\\]/g, '\\$&')}")` : 'none');
      document.documentElement.style.setProperty('--studio-app-contrast', `${appearance.contrast}%`);
      document.documentElement.style.setProperty('--studio-app-brightness', `${appearance.brightness}%`);
      document.documentElement.style.setProperty('--studio-app-blur', `${appearance.blur}px`);
      backdrop.style.backgroundColor = appearance.background;
      backdrop.style.backgroundImage = appearance.backgroundImage ? `url("${appearance.backgroundImage.replace(/["\\]/g, '\\$&')}")` : 'none';
      document.body.classList.toggle('has-wall',!!appearance.backgroundImage);
      const root=document.documentElement.style;
      for(const k of ['panX','panY','tint','shade','opacity','zoom'])root.setProperty('--wall-'+k,appearance[k]+'%');
      root.setProperty('--wall-scale',appearance.zoom/100);
      root.setProperty('--wall-dark',1-appearance.shade/100);
      const p=dialog.querySelector('#wallPreview');
      p.style.aspectRatio=innerWidth+'/'+innerHeight;
      p.firstChild.style.filter='contrast('+appearance.contrast+'%) brightness('+appearance.brightness+'%) saturate('+appearance.tint+'%) brightness(var(--wall-dark)) blur('+(appearance.blur*(p.clientWidth||410)/innerWidth)+'px)';
      for (const key of Object.keys(DEFAULT_APPEARANCE)) {
        const output=dialog.querySelector('[data-value="'+key+'"]');
        if(output)output.textContent=appearance[key]+(key==='blur'?'px':'%');
        const input = dialog.querySelector(`[data-appearance="${key}"]`);
        if (input) input.value = appearance[key];
      }
      dialog.querySelector('[data-value="contrast"]').textContent = `${appearance.contrast}%`;
      dialog.querySelector('[data-value="brightness"]').textContent = `${appearance.brightness}%`;
      dialog.querySelector('[data-value="blur"]').textContent = `${appearance.blur}px`;
      if (typeof options.onAppearanceChange === 'function') {
        try { options.onAppearanceChange({ ...appearance }); }
        catch (error) { setStatus(safeText(error?.message, '保存界面外观失败'), true); }
      }
    }

    function setTab(tab) {
      dialog.querySelectorAll('[data-tab]').forEach(button => {
        const selected = button.dataset.tab === tab;
        button.setAttribute('aria-selected', String(selected));
        button.tabIndex = selected ? 0 : -1;
      });
      dialog.querySelectorAll('[data-panel]').forEach(panel => { panel.hidden = panel.dataset.panel !== tab; });
      if (tab === 'models') { refreshProviders(); mountModels(); }
      if (tab === 'projects') refreshProjects();
      if (tab === 'paths') refreshPaths();
      dialog.querySelector('.ss-content').scrollTop = 0;
      setStatus('');
    }

    function mountModels() {
      if (modelsMounted || typeof options.onMountModels !== 'function') return;
      modelsMounted = true;
      const container = dialog.querySelector('[data-model-form]');
      try {
        const result = options.onMountModels(container);
        if (result && typeof result.catch === 'function') result.catch(error => setStatus(safeText(error?.message, '加载模型设置失败'), true));
      } catch (error) { setStatus(safeText(error?.message, '加载模型设置失败'), true); }
    }

    function close() {
      pendingPaths = {};
      if (dialog.open) dialog.close();
      if (lastFocus?.isConnected) lastFocus.focus();
    }

    async function refreshProviders() {
      const list = dialog.querySelector('[data-provider-list]');
      list.replaceChildren();
      let rows = [];
      try { rows = typeof options.getProviders === 'function' ? await options.getProviders() : []; }
      catch (_) { rows = []; }
      if (!Array.isArray(rows) || !rows.length) {
        list.append(emptyRow('还没有可显示的模型配置。可以打开模型设置页进行配置。'));
        return;
      }
      for (const provider of rows) {
        const row = document.createElement('div'); row.className = 'ss-row';
        const main = document.createElement('div'); main.className = 'ss-row-main';
        const title = document.createElement('div'); title.className = 'ss-row-title';
        title.textContent = `${safeText(provider.label, safeText(provider.role, '模型'))}${provider.ready ? ' · 已配置' : ''}`;
        const detail = document.createElement('div'); detail.className = 'ss-row-detail';
        detail.textContent = `${hostOnly(provider.base_url || provider.host)} · ${safeText(provider.model, '未选择模型')}`;
        main.append(title, detail); row.append(main);
        const edit = document.createElement('button');
        edit.className = 'ss-action'; edit.type = 'button'; edit.textContent = '编辑';
        edit.addEventListener('click', () => {
          if (typeof options.onEditProvider === 'function') options.onEditProvider(provider.role);
          else setStatus('请打开模型配置页修改供应商', true);
        });
        row.append(edit); list.append(row);
      }
    }

    function emptyRow(message) {
      const node = document.createElement('div'); node.className = 'ss-empty'; node.textContent = message; return node;
    }

    async function refreshProjects() {
      const list = dialog.querySelector('[data-project-list]');
      list.replaceChildren();
      let projects = [];
      try { projects = typeof options.listProjects === 'function' ? await options.listProjects() : []; }
      catch (_) { list.append(emptyRow('项目列表读取失败，请稍后刷新。')); return; }
      if (!Array.isArray(projects) || !projects.length) {
        list.append(emptyRow('还没有已创建的项目。')); return;
      }
      for (const item of projects) {
        const project = typeof item === 'string' ? { id: item, label: item } : (item || {});
        const id = safeText(project.id);
        if (!id) continue;
        const row = document.createElement('div'); row.className = 'ss-row';
        const main = document.createElement('div'); main.className = 'ss-row-main';
        const title = document.createElement('div'); title.className = 'ss-row-title';
        title.textContent = safeText(project.name || project.label || id);
        const detail = document.createElement('div'); detail.className = 'ss-row-detail';
        const active = id === safeText(typeof options.getActiveProjectId === 'function' ? options.getActiveProjectId() : '');
        const archived = !!project.archived;
        detail.textContent = [active ? '当前项目' : '', archived ? '已归档' : '', project.stage || '', project.updatedAt || ''].filter(Boolean).join(' · ') || id;
        const open = document.createElement('button'); open.type = 'button'; open.className = 'ss-action'; open.textContent = active ? '当前项目' : '打开'; open.disabled = active || archived;
        open.addEventListener('click', async () => {
          if (typeof options.onOpenProject !== 'function') return setStatus('主程序尚未接入打开项目操作', true);
          try { await options.onOpenProject(id); close(); }
          catch (error) { setStatus(safeText(error?.message, '打开项目失败'), true); }
        });
        main.append(title, detail); row.append(main, open);
        if (typeof options.onRenameProject === 'function') {
          const rename = document.createElement('button'); rename.type = 'button'; rename.className = 'ss-action'; rename.textContent = '重命名';
          rename.addEventListener('click', async () => {
            const name = window.prompt('输入项目的新名称', safeText(project.name || project.label || id));
            if (name == null || !name.trim()) return;
            try { await options.onRenameProject(id, name.trim()); await refreshProjects(); setStatus('项目名称已更新'); }
            catch (error) { setStatus(safeText(error?.message, '重命名失败'), true); }
          }); row.append(rename);
        }
        if (archived && typeof options.onRestoreProject === 'function') {
          const restore = document.createElement('button'); restore.type = 'button'; restore.className = 'ss-action'; restore.textContent = '恢复';
          restore.addEventListener('click', async () => {
            try { await options.onRestoreProject(id); await refreshProjects(); setStatus('项目已恢复'); }
            catch (error) { setStatus(safeText(error?.message, '恢复失败'), true); }
          }); row.append(restore);
        } else if (typeof options.onArchiveProject === 'function') {
          const archive = document.createElement('button'); archive.type = 'button'; archive.className = 'ss-action'; archive.textContent = '归档';
          archive.addEventListener('click', async () => {
            if (!window.confirm(`归档项目“${safeText(project.name || project.label || id)}”？`)) return;
            try { await options.onArchiveProject(id); await refreshProjects(); setStatus('项目已归档'); }
            catch (error) { setStatus(safeText(error?.message, '归档失败'), true); }
          }); row.append(archive);
        }
        list.append(row);
      }
    }

    async function refreshPaths() {
      let paths = {};
      try { paths = typeof options.getPaths === 'function' ? await options.getPaths() : {}; }
      catch (_) { paths = {}; }
      paths = { ...paths, ...pendingPaths };
      for (const key of ['workspace', 'install']) {
        const input = dialog.querySelector(`[data-path="${key}"]`);
        if (input) input.value = safeText(paths?.[key]);
      }
      const projectPath = dialog.querySelector('[data-path="project"]');
      if (projectPath) projectPath.value = safeText(paths?.project);
      const splitOutputPath = dialog.querySelector('[data-path="split_output"]');
      if (splitOutputPath) splitOutputPath.value = safeText(paths?.split_output);
      for (const key of ['install', 'split_output']) dialog.querySelector(`[data-choose-path="${key}"]`).disabled = typeof options.onChoosePath !== 'function';
      dialog.querySelector('[data-save-paths]').disabled = typeof options.onSavePaths !== 'function';
      if (typeof options.onChoosePath !== 'function') {
        dialog.querySelector('[data-path-status]').textContent = '桌面主程序尚未接入目录选择器，当前只能查看路径。';
      } else dialog.querySelector('[data-path-status]').textContent = '';
    }

    function open(tab = 'appearance') {
      lastFocus = document.activeElement;
      const availableTabs = new Set(['appearance', 'models', 'projects', 'paths']);
      const selectedTab = availableTabs.has(tab) ? tab : 'appearance';
      if (typeof options.onOpen === 'function') options.onOpen(selectedTab);
      setTab(selectedTab);
      if (!dialog.open) dialog.showModal();
      if(selectedTab==='appearance')applyGlobalAppearance();
      dialog.querySelector(`[data-tab="${selectedTab}"]`).focus();
    }
    launcher.addEventListener('click', () => open());
    dialog.querySelector('[data-close]').addEventListener('click', close);
    dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
    dialog.addEventListener('click', event => {
      if (event.target === dialog) close();
    });
    dialog.querySelectorAll('[data-tab]').forEach(button => button.addEventListener('click', () => setTab(button.dataset.tab)));
    dialog.querySelector('[data-refresh-projects]').addEventListener('click', refreshProjects);
    dialog.querySelector('[data-new-project]').addEventListener('click', async () => {
      if (typeof options.onNewProject !== 'function') return setStatus('请使用形象工坊的“上传立绘”步骤创建项目。');
      try { await options.onNewProject(); close(); }
      catch (error) { setStatus(safeText(error?.message, '新建项目失败'), true); }
    });
    dialog.querySelectorAll('[data-appearance]').forEach(input => input.addEventListener('input', () => {
      const key = input.dataset.appearance;
      appearance[key] = key === 'accent' || key === 'background' ? input.value : Number(input.value);
      applyGlobalAppearance();
    }));
    const wall=dialog.querySelector('#wallPreview');
    let drag=null;
    wall.onpointerdown=e=>{wall.setPointerCapture(e.pointerId);drag=[e.clientX,e.clientY,appearance.panX,appearance.panY]};
    wall.onpointermove=e=>{
      if(!drag)return;
      appearance.panX=clamp(Math.round(drag[2]+100*(e.clientX-drag[0])/wall.clientWidth),-100,100,0);
      appearance.panY=clamp(Math.round(drag[3]+100*(e.clientY-drag[1])/wall.clientHeight),-100,100,0);
      applyGlobalAppearance()
    };
    wall.onlostpointercapture=wall.onpointercancel=wall.onpointerup=()=>{drag=null};
    wall.addEventListener('wheel',e=>{e.preventDefault();appearance.zoom=clamp(appearance.zoom-5*Math.sign(e.deltaY),50,300,100);applyGlobalAppearance()},{passive:false});
    dialog.querySelector('[data-center]').onclick=()=>{Object.assign(appearance,{zoom:100,panX:0,panY:0});applyGlobalAppearance()};
    dialog.querySelector('[data-background-file]').addEventListener('change', event => {
      const file = event.target.files?.[0];
      if (!file) return;
      if (!file.type.startsWith('image/')) { setStatus('请选择图片文件', true); event.target.value = ''; return; }
      const reader = new FileReader();
      reader.onerror = () => setStatus('读取图片失败', true);
      reader.onload = () => {
        const image = new Image();
        image.onerror = () => setStatus('无法打开这张图片', true);
        image.onload = () => {
          const ratio = Math.min(1, 3840 / Math.max(image.width, image.height));
          const canvas = document.createElement('canvas');
          canvas.width = Math.max(1, Math.round(image.width * ratio));
          canvas.height = Math.max(1, Math.round(image.height * ratio));
          const context = canvas.getContext('2d');
          if (!context) return setStatus('浏览器无法处理这张图片', true);
          context.drawImage(image, 0, 0, canvas.width, canvas.height);
          Object.assign(appearance,{zoom:100,panX:0,panY:0,backgroundImage:canvas.toDataURL('image/webp', .93)});event.target.value='';
          applyGlobalAppearance(); setStatus('工坊背景已更新');
        };
        image.src = String(reader.result || '');
      };
      reader.readAsDataURL(file);
    });
    dialog.querySelector('[data-clear-background]').addEventListener('click', () => {
      appearance.backgroundImage = '';
      dialog.querySelector('[data-background-file]').value = '';
      applyGlobalAppearance(); setStatus('已清除背景图片');
    });
    dialog.querySelector('[data-reset-appearance]').addEventListener('click', () => {
      Object.assign(appearance, DEFAULT_APPEARANCE);
      dialog.querySelector('[data-background-file]').value = '';
      applyGlobalAppearance(); setStatus('已恢复默认外观');
    });
    dialog.querySelectorAll('[data-choose-path]').forEach(button => button.addEventListener('click', async () => {
      const key = button.dataset.choosePath;
      try {
        if (button.disabled) return;
        button.disabled=true;
        const input=dialog.querySelector(`[data-path="${key}"]`);
        const value = await options.onChoosePath(key, input.value || '');
        if (value) { pendingPaths[key] = String(value); dialog.querySelector(`[data-path="${key}"]`).value = String(value); }
      } catch (error) { dialog.querySelector('[data-path-status]').textContent = safeText(error?.message, '选择目录失败'); }
      finally { button.disabled=false; }
    }));
    dialog.querySelector('[data-save-paths]').addEventListener('click', async () => {
      if (typeof options.onSavePaths !== 'function') return;
      try { await options.onSavePaths({ install:dialog.querySelector('[data-path=install]').value, split_output:dialog.querySelector('[data-path=split_output]').value }); pendingPaths = {}; await refreshPaths(); dialog.querySelector('[data-path-status]').textContent = '路径已保存'; }
      catch (error) { dialog.querySelector('[data-path-status]').textContent = safeText(error?.message, '保存路径失败'); }
    });
    dialog.addEventListener('keydown', event => {
      if (event.key !== 'Tab') return;
      const focusable = [...dialog.querySelectorAll('button:not(:disabled),input:not(:disabled),[tabindex="0"]')].filter(item => !item.closest('[hidden]'));
      if (!focusable.length) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    });

    const api = {
      open, close, refreshProviders, setStatus,
      refresh: async () => { await Promise.all([refreshProviders(), refreshProjects(), refreshPaths()]); },
      getAppearance: () => ({ ...appearance }),
      destroy: () => { dialog.remove(); launcher.remove(); document.documentElement.classList.remove('studio-themed'); document.getElementById(STYLE_ID)?.remove(); backdrop.remove(); }
    };
    dialog._studioSettingsApi = api;
    applyGlobalAppearance();
    return api;
  }

  function ensureBackdrop() {
    let backdrop = document.getElementById(BACKDROP_ID);
    if (!backdrop) {
      backdrop = document.createElement('div');
      backdrop.id = BACKDROP_ID;
      backdrop.setAttribute('aria-hidden', 'true');
      document.body.prepend(backdrop);
    }
    return backdrop;
  }

  window.StudioSettings = Object.freeze({ mount });
})();
