(() => {
'use strict';
const el=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let rows=[],sort='recent',filter='active',query='',pendingMode={mode:'simple',tier:'base'},targetId='';
const request=async(path,body)=>{
 const r=await fetch('/api/'+path,{keepalive:path==='appearance'&&!!body&&!body.backgroundImage,method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});
 if(!r.ok){let a={};try{a=await r.json()}catch{}throw Error(a.error||'操作失败')}
 return r.headers.get('content-type')?.includes('application/zip')?r.blob():r.json()
};
const modes=[['simple','base','普通 · 基础','基础表情、自然走路、坐下、趴睡和摔晕']];
function cover(id){return '/api/cover?id='+id}
async function refresh(){rows=await request('project-list');render()}
function render(){
 const shelf=el('shelf'),shown=rows.filter(p=>filter==='all'||(filter==='active'?!p.archived:p.archived)).filter(p=>(p.name+' '+p.stage).toLowerCase().includes(query.toLowerCase()));
 shown.sort((a,b)=>sort==='name'?a.name.localeCompare(b.name,'zh-CN'):sort==='old'?a.stamp-b.stamp:Number(b.pinned)-Number(a.pinned)||b.stamp-a.stamp);
 shelf.innerHTML='<div class="lib-shell"><div class="lib-heading"><div><div class="lib-kicker">形象工坊　/　'+esc(document.title.split(' ').at(-1))+'</div><h2>角色工程</h2><p>选一个角色继续制作，保留每个工程的进度。</p></div><button id="libNew" class="lib-primary">＋ 创建新工程</button></div><div class="lib-toolbar"><div class="lib-tabs"><button data-filter="active">进行中</button><button data-filter="archived">已归档</button><button data-filter="all">全部</button></div><input id="libSearch" type="search" placeholder="搜索工程名称" value="'+esc(query)+'"><select id="libSort"><option value="recent">最近编辑</option><option value="name">名称</option><option value="old">最早编辑</option></select><button id="libRefresh" class="lib-quiet">刷新</button></div><div class="lib-count">'+shown.length+' 个工程'+'</div><div class="lib-grid">'+(shown.length?shown.map(p=>'<article class="lib-card" data-id="'+p.id+'"><button class="lib-open" data-open="'+p.id+'" aria-label="继续 '+esc(p.name)+'"><div class="lib-cover"><img loading="lazy" src="'+cover(p.id)+'" alt=""></div><div class="lib-copy"><h3>'+esc(p.name)+'</h3><div>'+esc(p.stage)+' <span>·</span> '+esc(p.updatedAt)+'</div><div class="lib-badges">'+(p.pinned?'<b>置顶</b>':'')+'<span>'+esc((p.mode==='simple'?'普通':'专业')+' · '+(p.tier==='fine'?'精细':'基础'))+'</span></div></div></button><div class="lib-actions"><button data-open="'+p.id+'">继续</button><button data-rename="'+p.id+'">重命名</button><button data-pin="'+p.id+'">'+(p.pinned?'取消置顶':'置顶')+'</button><button data-archive="'+p.id+'">'+(p.archived?'恢复':'归档')+'</button></div></article>').join(''):'<div class="lib-empty"><div class="lib-empty-mark">✳</div><h3>'+(query?'没有匹配的工程':filter==='archived'?'暂无归档工程':'还没有角色工程')+'</h3><p>上传一张角色立绘，从基础桌宠开始。</p>'+(filter==='archived'?'':'<button class="lib-primary" id="libEmptyNew">创建第一个工程</button>')+'</div>')+'</div><div class="lib-footer"><span>工程保存在本机。重新打开仍可继续编辑。</span><button id="libAppearance" class="lib-quiet">⚙ 界面与背景设置</button></div></div>';
 shelf.querySelectorAll('[data-filter]').forEach(x=>{x.classList.toggle('active',x.dataset.filter===filter);x.onclick=()=>{filter=x.dataset.filter;render()}});
 el('libNew')?.addEventListener('click',()=>newProject());el('libEmptyNew')?.addEventListener('click',()=>newProject());
 el('libSearch').oninput=e=>{query=e.target.value;if(e.isComposing)return;const pos=e.target.selectionStart;render();el('libSearch').focus();el('libSearch').setSelectionRange(pos,pos)};
 shelf.querySelectorAll('.lib-cover img').forEach(im=>im.onerror=()=>{im.parentNode.textContent='暂无封面'});
 el('libSort').value=sort;el('libSort').onchange=e=>{sort=e.target.value;render()};
 el('libRefresh').onclick=refresh;el('libAppearance').onclick=()=>settingsApi.open('appearance');
 shelf.querySelectorAll('[data-open]').forEach(x=>x.onclick=()=>openPicker(x.dataset.open));
 shelf.querySelectorAll('[data-rename]').forEach(x=>x.onclick=async()=>{const p=rows.find(r=>r.id===x.dataset.rename);const name=prompt('工程名称',p.name);if(name?.trim()){await request('project-rename',{id:p.id,name});await refresh()}});
 shelf.querySelectorAll('[data-pin]').forEach(x=>x.onclick=async()=>{const p=rows.find(r=>r.id===x.dataset.pin);await request('project-options',{id:p.id,pinned:!p.pinned});await refresh()});
 shelf.querySelectorAll('[data-archive]').forEach(x=>x.onclick=async()=>{const p=rows.find(r=>r.id===x.dataset.archive);await request(p.archived?'project-restore':'project-archive',{id:p.id});await refresh()});
}
function showShelf(){
 el('messages').textContent='';document.body.classList.add('at-home');
 el('picker').close();clearProject();window.scrollTo(0,0);refresh().catch(e=>say(e.message))
}
function applyMode(mode,tier){
 pendingMode={mode,tier};
 document.body.dataset.mode=mode;document.body.dataset.tier=tier;
 el('switchMode').textContent=(mode==='simple'?'普通':'专业')+' · '+(tier==='fine'?'精细':'基础')+' ▾';
 el('switchMode').title='切换模式';
}
function selectMode(id,initial){
 targetId=id||'';
 let selection={mode:initial?.mode||'simple',tier:initial?.tier||'base'};
 const d=el('picker');
 d.innerHTML='<div class="pick-head"><span>'+(id?'继续编辑 · '+esc(initial?.name||'角色工程'):'新建角色工程')+'</span><button data-cancel aria-label="关闭">×</button></div><p class="pick-lead">基础版按普通基础流程制作，适合快速生成和检查常用桌宠形象。</p><div class="pick-grid">'+modes.map(([m,t,title,desc])=>'<button class="pick-option" data-mode="'+m+'" data-tier="'+t+'"><b>'+title+'</b><span>'+desc+'</span></button>').join('')+'</div><div class="pick-note">工程和素材保存在本机，可以稍后继续制作。</div><div class="pick-actions"><button data-cancel class="lib-quiet">返回</button><button data-confirm class="lib-primary">'+(id?'打开工程':'开始创建')+'</button></div>';
 function mark(){d.querySelectorAll('[data-mode]').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.mode===selection.mode&&x.dataset.tier===selection.tier)))}
 mark();
 d.querySelectorAll('[data-mode]').forEach(x=>x.onclick=()=>{selection={mode:x.dataset.mode,tier:x.dataset.tier};mark()});
 d.querySelectorAll('[data-cancel]').forEach(x=>x.onclick=()=>d.close());
 const ok=d.querySelector('[data-confirm]');
 ok.onclick=async()=>{
   ok.disabled=true;
   try{
    if(targetId){
     if(PID===targetId&&[1,2].includes(PAGE)&&!working('polish')&&!working('auto'))await post('art',artFields());
     await request('project-options',{id:targetId,...selection});
     await openProject(targetId);
    }else clearProject();
    applyMode(selection.mode,selection.tier);
    d.close();document.body.classList.remove('at-home');
    goPage(!targetId?1:selection.mode==='simple'?9:STATE.layers?.length?4:STATE.master_candidates?.length?3:2);
    await refresh()
   }catch(e){d.querySelector('.pick-note').textContent=e.message;say(e.message)}finally{ok.disabled=false}
 };
 d.showModal()
}
async function openPicker(id){
 if(!id)return newProject();
 rows=await request('project-list');
 selectMode(id,rows.find(x=>x.id===id))
}
function newProject(){selectMode('')}
async function created(id){
 await request('project-options',{id,...pendingMode});
 await window.refresh(true);
 goPage(pendingMode.mode==='simple'?9:2);
 await refresh()
}
function progress(){
 const panel=el('page-9');
 if(PAGE!==9||!PID||!STATE.id)return;
 const st=STATE,plan=st.plan||{},fine=plan.tier==='fine',job=st.jobs?.auto||{};
 const running=job.status==='running',ready=!!st.preview,complete=ready&&!plan.missing?.length&&!plan.idle&&!plan.guide&&!plan.bridges?.length;
 const checks=st.preview?.checks||[],blocked=checks.some(c=>c.level==='block');
 const tasks=[['上传立绘',true],['识别外观',!!(st.art?.character_lock||st.chosen)],['空手母版',!!st.chosen],['拆分部件',!!st.layers?.length],['表情与姿势',!plan.missing?.length],['检查预览',complete]];
 const need=plan.images?'预计生图 '+plan.images+' 张'+(plan.bridges?.length?'（含 '+plan.bridges.length+' 张过渡）':'')+(plan.vision?'，另调用看图和可选的对话模型':'')+(st.layers?.length?'':'，如检测到长裙再补 1 张换装底稿')+'。使用设置中的服务，可能产生费用。':'无需重新生图。';
 const message=running?job.message:job.status==='error'?job.error:complete?'试播几种动作，检查脚底、手臂和头发。':need;
 const name=st.options?.name||st.pack_name||'未命名工程';
 const pose=st.poseRef?'<img src="'+art(PID,'pose_ref.png')+'" alt="外观补充参考"><button id="removePose">移除</button>':'';
 const drafts=fine?(st.extra_actions||[]).filter(a=>a.path&&a.status==='preview'):[];
 panel.innerHTML='<div class="quick-shell"><div class="lib-kicker">普通模式　/　'+(fine?'精细':'基础')+'</div><h2>'+esc(name)+'</h2><div class="quick-progress">'+tasks.map(([n,done],i)=>'<div class="quick-step '+(done?'done':'')+'"><i>'+(done?'✓':i+1)+'</i>'+n+'</div>').join('')+'</div>'+
 (!st.chosen&&!running?'<div class="pose-line"><div><strong>外观补充参考 · 可选</strong><p>补充角色的服装、发饰与配色。图片里的动作和朝向会忽略，母版统一生成空手直立站姿。</p></div>'+pose+'<button id="pickPose">'+(pose?'更换':'添加参考图')+'</button></div>':'')+
 '<div class="quick-info"><h3>'+(running?'正在制作 · '+Math.round(job.progress*100)+'%':blocked?'需要修正部件':complete?'预览已就绪':job.status==='error'?'已保留制作进度':'自动制作')+'</h3><p>'+esc(message)+'</p>'+
 (running?'<progress max="1" value="'+Number(job.progress)+'"></progress>':'')+
 (!running&&job.status==='error'&&!complete?'<p>'+esc(need)+'</p>':'')+
 checks.map(c=>'<p class="quick-check">'+esc(c.message)+'</p>').join('')+
 (plan.bridges?.length&&ready&&!running?'<p class="quick-check">可补画半蹲与跪撑中缺少的 '+plan.bridges.length+' 张。当前预览也可直接试播或导出。</p>':'')+
 (st.preview?.poseNotes||[]).map(n=>'<p class="quick-check">'+esc(n)+'</p>').join('')+
 '<div class="quick-actions">'+(running?'<button id="quickStop">完成当前步骤后停止</button>':(!complete&&!blocked?'<button id="quickRun" class="lib-primary">'+(st.chosen?'继续制作':'一键开始制作')+'</button>':'')+
 (ready&&!blocked?'<button id="quickPack" class="lib-primary">检查与导出 ZIP</button>':'')+
 '<button id="quickModels">模型设置</button>')+'</div></div>'+
 (st.chosen?'<div class="quick-assets">'+[['input','角色参考'],['master_chosen','空手母版'],['sit','坐下'],['sleep','趴睡'],['dizzy','摔晕']].map(([k,n])=>{const file=st[k]||st.assets?.[k]?.[0]?.path;return file?'<button data-zoom="'+esc(file)+'"><img src="'+art(PID,file)+'">'+n+'</button>':''}).join('')+'</div>':'')+
 drafts.map(a=>'<div class="pose-line"><img src="'+art(PID,a.path)+'"><b>'+esc(a.name)+'</b><button data-use="'+a.id+'">确认加入动作包</button></div>').join('')+'</div>';
 const bind=(id,fn)=>{const b=el(id);if(b)b.onclick=async()=>{b.disabled=true;try{await fn()}finally{b.disabled=false}}};
 bind('quickRun',async()=>{await post('auto',{tier:plan.tier});await window.refresh()});
 bind('quickStop',()=>post('cancel',{kind:'auto'}).then(()=>say('已要求停止，当前请求可能仍会计费')));
 bind('quickPack',()=>goPage(6));
 bind('quickModels',()=>settingsApi.open('models'));
 bind('pickPose',()=>el('poseFile').click());
 bind('removePose',async()=>{await post('pose-ref-clear');await window.refresh(true)});
 panel.querySelectorAll('[data-zoom]').forEach(x=>x.onclick=()=>showModal(art(PID,x.dataset.zoom),x.textContent));
 panel.querySelectorAll('[data-use]').forEach(x=>{x.disabled=running;x.onclick=async()=>{await post('extra-action-approve',{action_id:x.dataset.use});await compose()}});
}
async function professional(n){
 await post('project-options',{mode:'pro',tier:pendingMode.tier});applyMode('pro',pendingMode.tier);goPage(n);await window.refresh()
}
function download(id,images=false){
 if(!id)return say('请先打开一个工程');
 const link=document.createElement('a');
 link.href='/api/diagnostics?id='+id+'&images='+(images?'1':'0');
 link.download='形象工坊-'+id+(images?'-附图':'')+'.zip';link.click()
}
let timer,lastImage='',pendingTheme,saving=false;
async function flush(){
 if(saving||!pendingTheme)return;
 saving=true;
 const theme=pendingTheme;pendingTheme=null;
 try{
   const patch={...theme};if(patch.backgroundImage===lastImage)delete patch.backgroundImage;
   await request('appearance',patch);
   lastImage=theme.backgroundImage;el('wallSaved').textContent='已保存在本机'
 }catch(e){el('wallSaved').textContent='保存失败，'+e.message}
 finally{saving=false;if(pendingTheme)flush()}
}
function saveTheme(a){pendingTheme={...a};clearTimeout(timer);timer=setTimeout(flush,220)}
window.addEventListener('pagehide',flush);
window.StudioDesk={init:async()=>{
 document.body.classList.add('at-home');
 el('studio-settings-dialog')?.addEventListener('close',()=>{flush();if(document.body.classList.contains('at-home'))refresh()});
 await refresh()
},pick:openPicker,newProject,created,progress,showShelf,download,saveTheme,restored:a=>{lastImage=a?.backgroundImage||''}};
el('goShelf').onclick=showShelf;
el('switchMode').onclick=()=>PID?openPicker(PID):newProject();
el('diag').onclick=()=>download(PID);
el('diagImages').onclick=()=>download(PID,true);
el('returnQuick').onclick=()=>goPage(9);
})();

