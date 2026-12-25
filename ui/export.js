/* Both the desktop WebView and the browser use the same reviewed render. */
'use strict';
function packPreviewCurrent() {
  const p=STATE.preview, f=packFields();
  return p && p.studioVersion===STUDIO_VERSION && p.pack_id===f.pack_id &&
    (!f.name || f.name===p.name) && p.density===f.density;
}

function outfitPreviewCurrent() {
  const p=OUTFIT_STATE?.preview, motion=p?.motion;
  return p && p.studioVersion===STUDIO_VERSION && !outfitJobsRunning(OUTFIT_STATE) &&
    p.pack_id===val('outfitPackId').trim() && p.name===val('outfitPackName').trim() &&
    p.density===num('outfitDensity') && motion?.length===val('outfitHem') &&
    motion.stride===num('outfitStride') && motion.wind===num('outfitWind') &&
    (motion.follow??100)===num('outfitFollow') && (motion.breeze!==false)===el('outfitBreeze').checked &&
    (motion.poseEyes!==false)===el('outfitPoseEyes').checked &&
    (motion.transitions!==false)===el('outfitTransitions').checked;
}

function requestOutfitPreview() {
  outfitStep('rig');
  say('请等绑骨完成，并确认当前造型与预览一致。修改设置后需重新生成预览。');
}

function renderExportReview(preview,outfit) {
  const box=el(outfit?'outfitZipPoses':'zipPoses');
  const key=preview?.key||'';
  if (box.dataset.key===key) return;
  box.dataset.key=key;
  box.replaceChildren();
  el(outfit?'outfitZipStatus':'zipStatus').textContent='';
  box.hidden=!preview;
  if (!preview) return;
  const base=outfit?'/outfit-preview/'+PID+'/'+OUTFIT_RUN+'/':'/preview/'+PID+'/';
  const root=base+key+'/';
  const summary=document.createElement('summary');
  const poses=[['sit','坐下'],['sleep','趴睡'],['dizzy','摔晕']];
  const missing=poses.filter(([k])=>!preview.poseTextures?.[k]).map(([,label])=>label);
  summary.textContent='核对站姿与动作'+(missing.length?' · '+missing.join('、')+'使用骨骼动画':' · 3 张整图姿势');
  const row=document.createElement('div');
  row.className='zip-gallery';
  const tile=(url,label)=>{
    const b=document.createElement('button');
    b.type='button';b.className='ghost sm';
    const im=new Image();im.loading='lazy';im.alt=label;im.src=url;
    b.append(im,label);b.onclick=()=>showModal(url,label);row.append(b);
  };
  const ref=outfit?OUTFIT_STATE.chosen?.path:STATE.master_chosen;
  if (ref) tile(art(PID,ref),outfit?'新造型':'母版');
  tile(root+'_preview.png','站姿');
  for (const [name,label] of poses) {
    const tex=preview.poseTextures?.[name];
    if (tex) tile(root+'tex/'+tex+'.png',label);
  }
  const note=document.createElement('p');
  note.className='hint';
  note.textContent='点图放大，对照发饰、遮眼方向和衣服花纹。'+(preview.poseNotes||[]).join(' ');
  box.append(summary,row,note);
  box.open=!!preview.poseNotes?.length;
}

async function saveFigureZip(outfit,data,packId) {
  const filename='figure-'+packId+'.zip';
  let handle;
  // A native file picker needs the original user gesture, before any network wait.
  if (window.chrome?.webview && typeof window.showSaveFilePicker==='function') {
    try {
      handle=await window.showSaveFilePicker({
        suggestedName:filename,startIn:'downloads',
        types:[{description:'Coopanion 角色压缩包',accept:{'application/zip':['.zip']}}]
      });
    } catch(e) {
      if (e.name!=='SecurityError' && e.name!=='NotSupportedError') throw e;
    }
  }
  const response=await fetch(outfit?'/api/outfit-export':'/api/pack-export',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
  });
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('application/zip')) {
    const detail=await response.json().catch(()=>({}));
    throw Error(detail.error||'未能生成角色 ZIP，请重新检查预览');
  }
  const blob=await response.blob();
  if (!blob.size) throw Error('角色压缩包为空，请重新合成');
  if (handle) {
    const stream=await handle.createWritable();
    await blob.stream().pipeTo(stream);
    return '已保存 '+handle.name;
  }
  const link=document.createElement('a'),url=URL.createObjectURL(blob);
  link.href=url;link.download=filename;
  document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
  return '已请求下载 '+filename+'，请在下载记录中查看';
}

async function exportFigure(outfit) {
  const status=el(outfit?'outfitZipStatus':'zipStatus');
  const button=el(outfit?'outfitExportZip':'btnExportZip');
  const preview=(outfit?OUTFIT_STATE:STATE)?.preview;
  const data={id:PID,key:preview?.key};
  if (outfit) data.run_id=OUTFIT_RUN;
  const report=message=>{
    if (PID===data.id && (!outfit || OUTFIT_RUN===data.run_id) &&
        (outfit?OUTFIT_STATE:STATE)?.preview?.key===data.key) status.textContent=message;
    say(message);
  };
  try {
    if (outfit && !outfitPreviewCurrent()) return requestOutfitPreview();
    if (!outfit && !packPreviewCurrent()) {
      await compose();say('已更新预览，请核对后再导出');return;
    }
    data.reviewed=reviewedFor(preview,outfit);
    if (!data.reviewed) return;
    button.dataset.saving='1';
    status.textContent='正在准备 ZIP…';
    report(await saveFigureZip(outfit,data,preview.pack_id));
  } catch (e) {
    report(e.name==='AbortError'?'已取消保存':e.message||'导出失败，请重试');
  } finally {
    delete button.dataset.saving;
  }
}
