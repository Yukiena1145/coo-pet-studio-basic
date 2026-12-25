/* Shared preview checks. Review confirmations belong to one render, never to a project. */
'use strict';
const checkSessions = [{}, {}];
function initReview() {
  for(const k of ['drop','poseDrop'])el(k).onkeydown=e=>{
    if(e.key==='Enter'||e.key===' '){e.preventDefault();el(k).click()}
  };
  el('localAction').onclick=()=>{
    requirePid();
    if(!val('extraActionName').trim())return say('先填写动作名称');
    el('actionFile').click();
  };
  el('actionFile').onchange=async e=>{
    const file=e.target.files[0];e.target.value='';
    if(!file)return;
    const id=PID;
    const info={name:val('extraActionName'),prompt:val('extraPrompt'),trigger:val('extraActionTrigger'),chance:num('extraActionChance')};
    const reader=new FileReader();
    reader.onerror=()=>say('动作图片读取失败');
    reader.onload=async()=>{
      if(PID!==id)return;
      await post('extra-action-import',{...info,data:reader.result});
      if(PID===id){await refresh();say('已导入本地图片，请检查后加入动作包')}
    };
    reader.readAsDataURL(file);
  };
  for (const id of ['legSide','exprLegSide']) {
    el(id).add(new Option('保留原双腿 · 左右分别配鞋','both'),1);
  }
  for (const [key,name] of Object.entries({face:'脸部',bottomwear:'下装 / 连衣裙',footwear:'鞋子',nose:'鼻子', 'handwear-l':'手臂 · handwear-l','handwear-r':'手臂 · handwear-r'}))
    el('newPart').add(new Option(name,key));
  el('runTour').onclick=runTour;
  el('extraActionTrigger').onchange=()=>el('extraActionChance').closest('.range-row').hidden=val('extraActionTrigger')==='manual';
  el('extraActionTrigger').onchange();
}
function editActionTrigger(card,action){
  const old=card.querySelector('.trigger-options');
  if(old){old.remove();return}
  const group=document.createElement('div');group.className='trigger-options';
  const type=el('extraActionTrigger').cloneNode(true);type.removeAttribute('id');
  type.setAttribute('aria-label','修改触发方式');type.value=action.trigger||'manual';
  const chance=document.createElement('input');chance.type='number';chance.min=1;chance.max=100;chance.value=action.chance||18;
  const label=document.createElement('label');label.textContent='出现概率（%）';label.append(chance);
  type.onchange=()=>label.hidden=type.value==='manual';type.onchange();
  const save=btn('保存触发设置',async()=>{
    if(type.value!=='manual'&&(!chance.value||!chance.reportValidity()))return;
    await post('extra-action-trigger',{action_id:action.id,trigger:type.value,chance:Number(chance.value)});
    group.remove();await refresh();say('触发设置已保存，重新合成后生效');
  });
  group.append(type,label,save);card.append(group);
}
function addBinding(card,name,part,preview,apply) {
  card.dataset.part=name;
  if(name==='animalears'&&part.visible!==false){
    const faceZ=Number(preview?.faceZ??50);
    const behind=Number(part.z??55)<faceZ;
    card.append(btn(behind?'移至脸前':'移至脸后',()=>apply({z:faceZ+(behind?5:-.5)})));
  }
  if(!['handwear-l','handwear-r'].includes(name)||part.visible===false)return;
  const arm=preview?.armReview?.[name];
  const label=document.createElement('label');
  label.className='binding';
  label.textContent=arm?(arm.resolved==='arm'?'已绑定手臂':arm.binding==='auto'?'衣物 · 待核对':'已固定在身体'):'手臂绑定';
  const select=document.createElement('select');
  select.setAttribute('aria-label',name+' 绑定');
  for(const [k,v] of Object.entries({auto:'自动判断',cloth:'作为衣物',arm:'作为手臂'}))select.add(new Option(v,k));
  select.value=part.binding||'auto';
  label.append(select);
  if(arm?.reason){
    const reason=document.createElement('small');reason.textContent=arm.reason;label.append(reason);
  }
  select.onchange=async()=>{
    select.disabled=true;
    try{await apply({binding:select.value})}finally{select.disabled=false}
  };
  card.append(label);
}
function locateCheck(issue,outfit) {
  if(outfit)outfitStep('split');else goPage(4);
  const cards=el(outfit?'outfitParts':'partGrid').querySelectorAll('.part');
  const card=Array.from(cards).find(c=>c.dataset.part===issue.target);
  let target=card;
  if(!outfit){
    if(['shoes','skirt-cut'].includes(issue.code))target=el('legSources');
    if(issue.code==='torso'&&(!card||!card.classList.contains('hidden'))){
      el('maskDetails').open=true;el('newPart').value='topwear';target=el('maskDetails');
    }
  }
  target ||= el(outfit?'outfitParts':'partGrid');
  requestAnimationFrame(()=>{
    target.scrollIntoView({block:'center'});
    target.animate([{outline:'3px solid #d98920'},{outline:'3px solid transparent'}],{duration:2600});
  });
}
function renderReview(prev,outfit) {
  const ids=outfit?['outfitReview','outfitPackReview']:['partsReview','packReview'];
  const idx=Number(outfit);
  const state=outfit?OUTFIT_STATE:STATE;
  const session=checkSessions[idx];
  if(session.key!==prev?.key||!session.seen){
    session.key=prev?.key;session.seen=new Set();
  }
  const issues=prev?.checks||[];
  const blocking=issues.some(x=>x.level==='block');
  const pending=issues.filter(x=>x.level==='review'&&!session.seen.has(x.code));
  const needs=blocking||pending.length>0;
  const disabled=needs||!prev;
  renderExportReview(prev,outfit);
  for(const id of outfit?['outfitPackOnly','outfitExportZip','outfitInstall']:['btnBuild','btnPack','btnExportZip']){
    el(id).disabled=disabled||el(id).dataset.saving==='1';
    el(id).dataset.checkDisabled=disabled?'1':'0';
    el(id).title=!prev?'请先合成预览':needs?'请先处理部件检查项':'';
  }
  for(const id of ids){
    const box=el(id);box.replaceChildren();box.hidden=!state?.layers?.length;
    if(box.hidden)continue;
    box.dataset.tone=!prev?'wait':blocking?'error':needs?'review':'ok';
    const h=document.createElement('strong');
    h.textContent=!prev?'待合成检查':blocking?'需要修复 · 已保留草稿':needs?'请核对 '+pending.length+' 项':'部件检查通过';
    const sub=document.createElement('span');
    sub.textContent=!prev?'合成后可查看部件和绑定状态':state.layers.length+' 个源图层 · '+Object.keys(prev.arms||{}).length+' 条可动手臂';
    const top=document.createElement('div');top.className='review-title';top.append(h,sub);box.append(top);
    for(const issue of issues){
      const line=document.createElement('div');line.className='review-row';
      const label=document.createElement('label');
      if(issue.level==='review'){
        const c=document.createElement('input');c.type='checkbox';c.checked=session.seen.has(issue.code);
        c.onchange=()=>{
          if(c.checked)session.seen.add(issue.code);else session.seen.delete(issue.code);
          renderReview(prev,outfit);
        };
        label.append(c);
      }
      label.append(document.createTextNode(issue.message));
      line.append(label,btn(issue.code==='torso'?'修复躯干':'定位',()=>locateCheck(issue,outfit)));
      box.append(line);
    }
    if(outfit&&prev?.legReview?.cutImage){
      const url=art(PID,prev.legReview.cutImage);
      box.append(btn('查看截去的裙摆',()=>showModal(url,'腿层截取区域')));
    }
  }
}
function reviewedFor(prev,outfit){
  const session=checkSessions[Number(outfit)];
  if(!prev||session.key!==prev.key||(prev.checks||[]).some(x=>x.level==='block'||!session.seen?.has(x.code))){
    say('请按部件检查提示修复或逐项确认，再导出或安装。');return null;
  }
  return Array.from(session.seen);
}
function renderComparison(prev) {
  const before=el('beforeRig');
  before.hidden=!prev?.before;
  el('beforeHint').hidden=!before.hidden;
  el('beforeHint').textContent=prev?'原始图层不可用':'合成后对照';
  el('standHint').hidden=!!prev;
  el('legSource').textContent='';
  el('notes').hidden=!prev?.warnings?.length;
  if(prev?.before){
    before.src=art(PID,prev.before);before.onclick=()=>showModal(before.src,'原始拆层 · 未应用编辑和骨骼');
  }else before.removeAttribute('src');
}
function showLegSources(prev) {
  const review=prev.legReview||{};
  const source={'0':'复制画面左腿','1':'复制画面右腿',both:'保留原双腿',custom:'使用手绘单腿'};
  const shoes=(review.shoeSides||[]).map(i=>i?'右':'左').join('、');
  el('legSource').textContent=(source[review.selected]||'请核对腿部')+(shoes?' · 已配对独立鞋层（画面'+shoes+'侧）':' · 请核对脚底与鞋袜');
  if(review.underSkirt)el('legSource').textContent='长裙只露出鞋袜 · '+(review.selected==='both'?'左右分别绑定':source[review.selected]||'请核对')+'，请试走检查衔接';
  const tile=(path,label)=>{
    const figure=document.createElement('figure'),caption=document.createElement('figcaption'),img=new Image();
    img.src=art(PID,path);img.alt=caption.textContent=label;
    img.onclick=()=>showModal(img.src,label);figure.append(img,caption);el('sideImages').append(figure);
  };
  for(const path of prev.sides||[])tile(path,path.endsWith('side0.png')?'画面左侧':'画面右侧');
  if(review.cutImage)tile(review.cutImage,'已截去的裙摆');
}
const motionTour=[
  ['stand','站立 · 核对躯干',1300],['walk','走路 · 看脚底',2600],
  ['run','跑步 · 看鞋袜',2300],['wave','挥手 · 看袖口',2200],
  ['talk','说话 · 看口型',2400],['sleep','睡觉 · 看姿势',4100]
];
let tour=null;
function tourHint(stage){
  return stage?.body.customActions?.some(a=>a.sips)
    ? '走跑 → 喝果汁 → 阵风 → 坐下 → 摔晕 → 趴睡'
    : '站立 → 走跑 → 挥手 → 说话 → 睡觉';
}
function stopTour(stand){
  if(live){live.afterWake=null;live.talkUntil=0}
  if(!tour)return;
  const stage=tour.stage;tour=null;
  el('slow').disabled=false;
  stage.talkUntil=0;
  if(stand&&live===stage)stage.body.do('stand');
  el('runTour').textContent='连续试动作';
  el('tourStatus').textContent=tourHint(stage);
}
function runTour(){
  if(tour)return stopTour(true);
  if(!live)return say('请先合成预览');
  stopTour(false);
  const stage=live, task=tour={stage,until:0,index:0};
  const drinks=(stage.body.customActions||[]).filter(a=>a.sips);
  const sequence=(drinks.length||viewedPreview()?.transitions?.mode==='rig')?[...motionTour.slice(0,-1),
    ...drinks.map(a=>[a.id,a.name,Math.ceil(a.seconds*1000)+250]),
    ['wind','起一阵风',2100],['sit','抱膝坐下',1900],['stand','起身',2100],
    ['dizzy','摔晕与回神',3550],motionTour.at(-1)]:motionTour;
  el('slow').disabled=true;
  el('runTour').textContent='停止试播';
  el('liveBtns').querySelectorAll('.on').forEach(b=>b.classList.remove('on'));
  function next(){
    if(tour!==task||live!==stage)return;
    if(task.index===sequence.length){
      stopTour(true);el('tourStatus').textContent='试播结束 · 请核对动作效果';return;
    }
    const [id,label,duration]=sequence[task.index++];
    el('tourStatus').textContent=task.index+' / '+sequence.length+'  '+label;
    if(id==='talk'){stage.body.do('stand');stage.talkUntil=stage.elapsed+duration}
    else stage.body.do(id);
    // A slow renderer or a hidden window must not skip a sip or cut off recovery.
    task.until=stage.elapsed+duration+(['walk','run'].includes(id)?0:200);
  }
  task.next=next;
  next();
}
