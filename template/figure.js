/**
 * A chibi girl as a figure for the kit (web/kit/body.js): a sprite rig drawn with the kit's createRig.
 *
 * Every layer was cut from one master drawing, so at rest the parts line up pixel for pixel: the geometry in
 * model.json (units, pivots, part boxes) was solved from that drawing, not authored by hand. She stands
 * three-quarters on facing right; the kit mirrors the whole group when she turns.
 *
 * The kit runs the body (walking, jumping, dragging, faces); this file turns each frame it hands over into
 * rig parameters, runs springs for hair, skirt and the bow, and draws the rig into a canvas.
 */
const SVGNS = 'http://www.w3.org/2000/svg';
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, k) => a + (b - a) * k;
const ease = (rate, dt) => 1 - Math.exp(-rate * dt);

function spring(k, c, lim = Infinity) {
  return {
    x: 0, v: 0,
    step(target, dt) {
      if (!Number.isFinite(target) || !Number.isFinite(dt)) return this.x;
      // Keep the stiff lip and gaze springs stable after a missed frame.
      const steps = Math.max(1, Math.ceil(dt * 100)), h = dt / steps;
      for (let i=0; i<steps; ++i) {
        this.v += ((target - this.x) * k - this.v * c) * h;
        this.x += this.v * h;
        if (Math.abs(this.x) > lim) { this.x = Math.sign(this.x) * lim; this.v = 0; }
      }
      return this.x;
    },
  };
}

function loadImage(url) {
  return new Promise((ok, bad) => { const im = new Image(); im.onload = () => ok(im); im.onerror = bad; im.src = url; });
}

export async function createCharmingFigure(base = new URL('./', import.meta.url), opts = {}) {
  const createRig = opts.kit?.createRig ?? (await import('../kit/rig.js')).createRig;
  const model = opts.model || await (await fetch(new URL('model.json', base))).json();
  // Only advertise words that have a corresponding complete, normally hidden pose.
  const poseIds = new Set(model.parts.filter(p => p.hiddenByDefault).map(p => p.id));
  const customActions = (Array.isArray(model.customActions) ? model.customActions : [])
    .filter(a => typeof a?.id === 'string' && a.id.startsWith('action_') && poseIds.has(a.id + '_pose'));
  const customActionById = new Map(customActions.map(a => [a.id, a]));
  const asset = opts.asset || (p => new URL(p, base));
  const load = opts.loadImage || loadImage;
  const PV = model.pivots;
  // 拆层可能少给关节（手被裙摆挡住、眼睛没分出来）：按相邻关节补齐，
  // 免得 undefined 一路传进 rig 算位置时报 "reading '0'"
  PV.body = PV.body || [128, 256];
  PV.waist = PV.waist || PV.body;
  PV.neck = PV.neck || PV.waist;
  PV.head = PV.head || PV.neck;
  PV.legFront = PV.legFront || [PV.waist[0] + 14, PV.waist[1]];
  PV.legBack = PV.legBack || [PV.waist[0] - 14, PV.waist[1]];
  PV.armNear = PV.armNear || [PV.waist[0] - 26, PV.waist[1] - 12];
  PV.armFar = PV.armFar || [PV.waist[0] + 26, PV.waist[1] - 12];
  PV.eyeL = PV.eyeL || [PV.head[0] + 10, PV.head[1]];
  PV.eyeR = PV.eyeR || [PV.head[0] - 10, PV.head[1]];
  PV.bow = PV.bow || [PV.head[0], PV.head[1] - 24];
  const boxOf = id => (model.parts.find(p => p.id === id) || {}).box;
  const rectOf = id => { const b = boxOf(id); return b ? [b[0], b[1], b[0] + b[2], b[1] + b[3]] : null; };
  // 有的图集把裙子并进上衣、也没有独立的蝴蝶结：缺部件时退回头部矩形 / 头顶，别让变形器拿到 null
  const rectOr = (id, fallback) => rectOf(id) || fallback;
  // 嘴的支点：有 mouth 层就用它的中心，没有就取头部中线偏下
  const mouthPivot = () => {
    if(model.lipAnchor)return model.lipAnchor;
    const b = boxOf('mouth');
    if (b) {
      const face=boxOf('face');
      if(face&&b[2]>face[2]*.38) return [(PV.eyeL[0]+PV.eyeR[0])/2,face[1]+face[3]*.86];
      return [b[0]+b[2]/2,b[1]+b[3]/2];
    }
    return [PV.head[0], PV.head[1] + 18];
  };
  const HEAD = model.headRect;
  const groupRect = id => {
    const boxes=(model.parts||[]).filter(p=>p.id===id||p.id.startsWith(id+'__part'))
      .map(p=>p.box).filter(b=>Array.isArray(b)&&b.length>=4);
    if(!boxes.length)return null;
    return [Math.min(...boxes.map(b=>b[0])),Math.min(...boxes.map(b=>b[1])),
      Math.max(...boxes.map(b=>b[0]+b[2])),Math.max(...boxes.map(b=>b[1]+b[3]))];
  };
  const groupRectOr = (id, fallback) => groupRect(id) || fallback;

  /* ---------- the deformer tree ---------- */
  // rot: turn/scale about a pivot. warp: a displacement field over a rect (rect clamp, like kit/rig.js).
  const deformers = {
    body: { kind: 'rot', pivot: PV.body },
    pose: { kind:'rot', pivot:PV.body },
    tail: { kind:'rot', parent:'body', pivot:PV.tail||PV.waist },
    tailBend: { kind:'warp', parent:'tail', rect:rectOr('tail',HEAD) },
    wings: { kind:'rot', parent:'waist', pivot:PV.neck },
    cape: { kind:'rot', parent:'waist', pivot:PV.neck },
    earSway: { kind:'rot', parent:'headMid',pivot:PV.animalears||PV.head },
    waist: { kind: 'rot', parent: 'body', pivot: PV.waist },
    neck: { kind: 'rot', parent: 'waist', pivot: PV.neck },
    // the head's four shells share a rect and differ only in how far they follow a glance (parallax)
    headBack: { kind: 'warp', parent: 'neck', rect: HEAD, follow: 0.55 },
    headMid: { kind: 'warp', parent: 'neck', rect: HEAD, follow: 0.8 },
    headFront: { kind: 'warp', parent: 'neck', rect: HEAD, follow: 1.0 },
    headFeat: { kind: 'warp', parent: 'neck', rect: HEAD, follow: 1.15 },
    hairSway: { kind: 'warp', parent: 'headBack', rect: groupRectOr('hair_back', HEAD) },
    bangsSway: { kind: 'warp', parent: 'headFront', rect: groupRectOr('bangs', HEAD) },
    bowSway: { kind: 'rot', parent: 'headMid', pivot: PV.bow || PV.head },
    skirt: { kind: 'warp', parent: 'body', rect: rectOr('skirt', rectOr('torso_up', HEAD)) },
    legBack: { kind: 'rot', parent: 'body', pivot: PV.legBack },
    legFront: { kind: 'rot', parent: 'body', pivot: PV.legFront },
    armNear: { kind: 'rot', parent: 'waist', pivot: PV.armNear },
    armFar: { kind: 'rot', parent: 'waist', pivot: PV.armFar },
    armNearCloth: { kind: 'rot', parent: 'armNear', pivot: PV.armNear },
    armFarCloth: { kind: 'rot', parent: 'armFar', pivot: PV.armFar },
    topwearSway: { kind: 'warp', parent: 'waist', rect: rectOr('torso_up', HEAD) },
    // Loose neck pieces follow the torso with a small independent lag during
    // a breeze.  Keeping them on their own deformer prevents the body from
    // tilting when only a scarf or collar should move.
    neckwearSway: { kind: 'rot', parent: 'waist', pivot: PV.neck },
    // one per eye, about the eye's own centre: a blink is a vertical squash, a glance a small move
    eyeL: { kind: 'rot', parent: 'headFeat', pivot: PV.eyeL },
    eyeR: { kind: 'rot', parent: 'headFeat', pivot: PV.eyeR },
    // 说话时张嘴：以嘴的中心为轴，纵向放大
    mouthSway: { kind: 'rot', parent: 'headFeat', pivot: mouthPivot() },
    // 晕眩的螺旋：绕眼睛中心自转，平时不显示
    spiralL: { kind: 'rot', parent: 'eyeL', pivot: PV.eyeL },
    spiralR: { kind: 'rot', parent: 'eyeR', pivot: PV.eyeR },
  };
  // Older splitters used `ears`, `ears-l` and `ears-r` interchangeably.  Keep
  // one canonical layer per side so a pack cannot accidentally draw a second
  // right ear when it contains both an alias and an explicit layer.
  const canonicalPartId = id => id === 'ears' ? 'ear_r'
    : id === 'ears-l' ? 'ear_l'
    : id === 'ears-r' ? 'ear_r' : id;
  const rawParts = model.parts || [];
  const explicitEarIds = new Set(rawParts.filter(p => /^ear_[lr]$/.test(p.id)).map(p => p.id));
  const selectedParts = new Map();
  for (const p of rawParts) {
    const id = canonicalPartId(p.id);
    // An explicit side wins over the matching legacy alias.  Do not discard a
    // generic right ear just because an explicit left ear also exists.
    if (/^ear_[lr]$/.test(id) && explicitEarIds.has(id) && p.id !== id) continue;
    if (!selectedParts.has(id)) selectedParts.set(id, p);
  }
  const parts = [...selectedParts.values()].map(p => {
    const id = canonicalPartId(p.id);
    return {
      ...p,
      id,
      parent: id === 'eyeL' ? 'eyeL' : id === 'eyeR' ? 'eyeR'
        : id === 'spiral_l' ? 'spiralL'
        : id === 'spiral_r' ? 'spiralR'
        : id.split('@')[0] === 'torso_up' ? 'topwearSway'
        : id === 'arm_l' || id === 'arm_r' ? (p.parent === 'armNear' ? 'armNearCloth' : p.parent === 'armFar' ? 'armFarCloth' : p.parent)
        : id.split('@')[0] === 'mouth' ? 'mouthSway'
        : id.split('@')[0] === 'neckwear' ? 'neckwearSway'
        : p.parent === 'headFeat' ? 'headFeat' : p.parent,
    };
  });

  for(const p of parts){
    if(p.id.startsWith('tear_stream_')){
      deformers[p.id]={kind:'rot',parent:'headFeat',pivot:[p.box[0]+p.box[2]/2,p.box[1]]};
      p.parent=p.id;
    }
    if(model.poseEyes && /^dizzy_eye_[01]$/.test(p.id) && p.spinPivot){
      deformers[p.id]={kind:'rot',parent:'pose',pivot:p.spinPivot};
      p.parent=p.id;
    }
  }

  for(const p of parts){
    if(!p.id.startsWith('acting_'))continue;
    p.parent=p.id;
    deformers[p.id]=['acting_ends','acting_seated','acting_kneel','acting_lower','acting_bend'].includes(p.id)
      ? {kind:'warp',rect:rectOf(p.id)} : {kind:'rot',pivot:p.pivot,parent:'body'};
  }
  // Bind a bend to the actual elbow inside the waving sleeve. Shoulder depth
  // and gesture direction are independent. The host mirrors both on turns.
  const waveSpec = model.wave || {};
  const waveId = canonicalPartId(waveSpec.id || model.wavePart || '');
  const waving = parts.find(p => p.id === waveId);
  const waveParent=waving?.parent?.replace(/Cloth$/,'');
  let raiseAngle=0, bendAngle=0;
  if(waving){
    const joint=PV[waveParent], elbow=waveSpec.elbow, wrist=waveSpec.wrist;
    // A generated model may omit elbow/wrist landmarks.  Fall back to the
    // arm box so waving still uses the correct semantic side instead of
    // silently rotating the opposite arm.
    if (!joint || !elbow || !wrist) {
      deformers.waveBend = { kind:'warp', parent:waveParent, rect:rectOf(waving.id) };
    }
    const safeJoint = joint || PV.armNear || PV.waist;
    const safeElbow = elbow || [safeJoint[0], safeJoint[1] + Math.max(8, (waving.box?.[3] || 30) * .45)];
    const safeWrist = wrist || [safeElbow[0], safeElbow[1] + Math.max(8, (waving.box?.[3] || 30) * .35)];
    const tilt=(a,b)=>Math.atan2(b[0]-a[0],Math.max(1,b[1]-a[1]))*180/Math.PI;
    const upperTilt=clamp(tilt(safeJoint,safeElbow),-28,28);
    const lowerTilt=clamp(tilt(safeElbow,safeWrist),-32,32);
    raiseAngle=upperTilt-82;
    bendAngle=clamp(lowerTilt-150-raiseAngle,-86,-42);
    deformers.waveBend={kind:'warp',parent:waveParent,rect:rectOf(waving.id)};
    waving.parent='waveBend';
  }
  function bendForearm(degrees){
    const elbow = waveSpec.elbow || [PV[waveParent]?.[0] || PV.waist[0], (PV[waveParent]?.[1] || PV.waist[1]) + 16];
    const wrist = waveSpec.wrist || [elbow[0], elbow[1] + 12];
    const [ex,ey]=elbow;
    const length=Math.max(2,wrist[1]-ey);
    const half=length*.48;
    const radians=degrees*Math.PI/180;
    return {fn:(u,v,x,y)=>{
      const t=clamp((y-ey+half)/(2*half),0,1);
      if(!t)return [0,0];
      const a=radians*t*t*(3-2*t), c=Math.cos(a)-1,s=Math.sin(a);
      return [(x-ex)*c-(y-ey)*s,(x-ex)*s+(y-ey)*c];
    }};
  }

  /* ---------- textures ---------- */
  const tex = {};
  await Promise.all(model.parts.map(async p => {
    tex[p.tex] = await load(asset(p.src || `tex/${p.tex}.png`));
  }));
  // 张嘴贴图：有就用 rig 的 <tex>@mix 机制和闭口那张交叉淡化，没有就保持闭口
  if(model.talkMix) try {
    tex['mouth@mix'] = await load(asset('tex/mouth@mix.png'));
  } catch (e) { /* 还没做张嘴素材 */ }

  const smooth = x => { x=clamp(x,0,1); return x*x*(3-2*x); };
  const legsBySide=['leg_l','leg_r'].map(id=>parts.find(p=>p.id===id));
  for(const [i,p] of legsBySide.entries()){
    if(!p)continue;
    const key=i?'legFront':'legBack';
    deformers[key]={kind:'warp',parent:'body',rect:rectOf(p.id)};
    p.grid=[5,28];
  }

  // Follow the host's actual foot targets, including acceleration, stopping
  // and pauses. Solve a forward knee and a rigid shoe in a separate plane.
  const motion=model.motion||{};
  const longHem=motion.resolved==='long';
  const strideGain=clamp((motion.stride??100)/100,.55,1.25)*(longHem?.40:1);
  const windGain=clamp((motion.wind??100)/100,0,1.6);
  const acting=clamp((motion.acting??100)/100,0,1.5);
  const follow=clamp((motion.follow??100)/100,0,1.5);
  // Reconstruct the phase from the host's opposing ankle targets. Using the
  // feet, not a wall clock, keeps the animation in step during short trips.
  let travel=0, runMix=0;
  function gait(fr,low,sit,held,dt) {
    const legs=fr.legs||rest, running=fr.mode==='run';
    const span=Math.abs(PV.legFront[0]-PV.legBack[0]);
    const stride=[],feet=[];
    const move=fr.mode==='walk'||running;
    const [left,right]=legs;
    const lead=(left[2]-rest[0][2]-right[2]+rest[1][2])*.5;
    const height=(rest[0][3]-left[3])-(rest[1][3]-right[3]);
    const scale=running?17:10;
    const reachX=lead/scale,reachY=height/(running?15:8);
    const amplitude=clamp(Math.hypot(reachX,reachY),0,1);
    const phase=Math.atan2(reachX,reachY);
    // Press down just after contact, rise on passing. During a run both
    // feet release before the next landing. Body height and foot clearance
    // are solved separately, so the torso cannot drag the soles underground.
    travel=lerp(travel,move?1:0,ease(move?12:17,dt));
    runMix=lerp(runMix,running?1:0,ease(14,dt));
    const effort=travel*amplitude;
    const air=runMix*effort*smooth((Math.abs(Math.sin(phase))-.76)/.24);
    const heightCycle=-Math.cos(phase*2-.92);
    const bob=effort*lerp(heightCycle*1.64+.43,1.1-2.2*heightCycle,runMix)-2.55*air;
    const drop=move||(!sit&&travel>.02&&!held&&fr.mode==='idle')?bob:low*.55;
    for(const [i,l] of legs.entries()){
      const box=legsBySide[i]?.box||[0,0,18,70];
      const h=box[3],w=box[2],cx=box[0]+w/2;
      const reach=clamp((l[2]-rest[i][2]-26*sit)/10,-1.8,1.8)*(1-sit);
      const lift=held?0:clamp((rest[i][3]-l[3])/8,0,2)*(1-sit);
      const inwards=i?reach<0:reach>0;
      const ph=phase+i*Math.PI, forward=Math.sin(ph), passing=Math.cos(ph);
      const room=Math.max(0,(span-w*.59)*.5);
      // A planted foot travels back nearly linearly, with a rounded toe-off.
      const arc=passing<0 ? .27*forward+.73*Math.asin(.992*forward)/1.444 : forward;
      const distance=lerp(9.5,13.8,runMix)*clamp(h/75,.48,1.12)*strideGain;
      const drive=effort*arc;
      const step=move?drive*distance:clamp(reach*h*.119*strideGain,-h*.216,h*.216);
      const inside=room+w*(.13+.09*runMix);
      const dx=(inwards?Math.sign(step)*Math.min(Math.abs(step),inside+Math.min(1,lift)*w*.08):step)+sit*h*.15;
      const swingHeight=Math.max(0,passing)*(1-.28*forward);
      const rise=move && amplitude>.03
        ? clamp(effort*swingHeight*h*lerp(.098,.18,runMix)*(longHem?.42:1)+air*4.05,0,h*.255)
        : clamp(lift*h*.092*(longHem?.60:1),0,h*.19);
      const ankle=.78,fold=rise+drop;
      const pitch=held?0:clamp((rise/Math.max(1,h))*(running?2.5:1.65)*clamp(.58-reach*.5,0,1),0,.38);
      const c=Math.cos(pitch),s=Math.sin(pitch);
      const knee=Math.min(h*.185,Math.sqrt(Math.max(0,fold*h*.30-dx*dx*.28))*.65
          +effort*Math.max(0,passing)*h*.04);
      stride[i]=move?-effort*Math.sin(ph+.13*runMix)*lerp(9,16,runMix)*strideGain:0;
      feet.push({fn:(u,v,x,y)=>{
        const k=clamp(v/ankle,0,1);
        const bend=Math.sin(Math.PI*k);
        const shoe=smooth((v-.66)/.14);
        const px=x-cx,py=(v-ankle)*h;
        // The sole translates as one piece. At contact its bottom is exactly
        // the original floor line, independent of the bob of the pelvis.
        return [dx*k + knee*bend + shoe*((c-1)*px-s*py),
                -fold*k + shoe*(s*px+(c-1)*py)];
      }});
    }
    return {feet,stride,drop,effort,air};
  }


  const VIEW = model.view;
  // Draw small accents once, then let the same mesh rig move them with the
  // actual landmarks. This also gives older packs a face without an AI sheet.
  const eyeUnits=['l','r'].map(side=>parts.find(p=>p.id==='iris_'+side));
  const unit=clamp(Math.abs(PV.eyeL[0]-PV.eyeR[0])/25,.65,1.6);
  const blushGain=clamp((motion.blush??100)/100,0,1.5);
  const lipGain=clamp((motion.lip??100)/100,.55,1.5);
  const ink='#583740';
  const sprite=(id,parent,cx,cy,w,h,z,paint)=>{
    const c=document.createElement('canvas');c.width=c.height=128;
    const ctx=c.getContext('2d');ctx.scale(1.28,1.28);
    ctx.lineJoin=ctx.lineCap='round';
    const path=(d,fill,stroke,width=6)=>{
      const p=new Path2D(d);
      if(fill){ctx.fillStyle=fill;ctx.fill(p)}
      if(stroke){ctx.strokeStyle=stroke;ctx.lineWidth=width;ctx.stroke(p)}
    };
    paint(path,ctx);
    tex[id]=c;
    deformers[id]={kind:'rot',parent,pivot:[cx,cy]};
    parts.push({id,tex:id,parent:id,grid:[2,2],box:[cx-w/2,cy-h/2,w,h],z,hiddenByDefault:true});
  };
  const heart='M50 90C39 79 6 57 6 32C6 6 34 4 50 24C66 4 94 6 94 32C94 57 61 79 50 90Z';
  const drop=p=>{
    p('M50 5 Q83 46 83 63 A33 32 0 1 1 17 63 Q17 46 50 5Z','#8bd6fb','#4787bd',5);
    p('M32 62Q33 56 38 50',null,'white',10);
  };
  const sides=['l','r'];
  sides.forEach((side,i)=>{
    const n=i?'eyeR':'eyeL',[x,y]=PV[n],dir=Math.sign(x-PV.head[0])||1;
    const brow=boxOf('brow_'+side);
    if(brow){
      const name='browMotion'+i;
      deformers[name]={kind:'rot',parent:'headFeat',pivot:[brow[0]+brow[2]/2,brow[1]+brow[3]/2]};
      parts.find(p=>p.id==='brow_'+side).parent=name;
      // Replacement brows already have an angle. Only apply the vertical lift.
      deformers[name+'Alt']={kind:'rot',parent:'headFeat',pivot:deformers[name].pivot};
      for(const p of parts)if(p.id.startsWith('brow_'+side+'@'))p.parent=name+'Alt';
    }
    const eye=eyeUnits[i];
    if(!eye)return;
    // Love eyes keep the original eye and add a small, pale heart inside the
    // pupil.  A large heart hides the iris and makes the face look pasted on.
    const [, ,w,h]=eye.box, size=Math.min(w,h)*.36;
    const rim=clamp((boxOf('eyewhite_'+side)?.[2]||w)*1.05,8*unit,19*unit);
    sprite('sugar'+i,n,x,y,size,size,eye.z+.5,p=>{
      p(heart,'#ffb6cf','#ffe5f0',5);p('M21 32Q22 23 32 24',null,'white',8);
    });
    sprite('shine'+i,n,x,y,size,size,eye.z+.5,p=>p('M50 0Q56 45 98 50Q56 55 50 100Q43 55 2 50Q43 45 50 0','#fff5af','#fff',4));
    sprite('lid'+i,'headFeat',x,y+1*unit,rim,rim*.46,65,p=>{
      if(model.softFace)p('M1 28 Q48 75 99 31 Q56 96 1 28Z','#4d2e3c');
      else p('M3 31 Q48 77 97 32 Q52 97 3 31Z','#462a37');
    });
    sprite('closed'+i,'headFeat',x,y,rim,rim*.54,65,p=>{
      if(model.softFace)p('M2 71 Q43 5 98 66 Q47 29 2 71Z','#4d2e3c');
      else p('M4 68 Q45 7 96 65 Q48 28 4 68Z','#462a37');
    });
    const diameter=clamp(h*.87,(boxOf('face')?.[2]||50)*.16,(boxOf('face')?.[2]||50)*.244);
    sprite('sob'+i,'headFeat',x,y,diameter,diameter,65,p=>{
      p('M50 5 C80 5 95 24 95 52 C95 80 75 95 50 95 C22 95 5 77 5 51 C5 23 23 5 50 5Z','#fff','#281d28',9);
    });
    sprite('tear'+i,'headFeat',x+dir*w*.25,y+4*unit,2.8*unit,3.7*unit,74,drop);
    const cheekX=x+dir*rim*.22,cheekY=y+h*.55+1.25*unit;
    sprite('flush'+i,'headFeat',cheekX,cheekY,rim*.85,5.8*unit,58,(_,ctx)=>{
      const g=ctx.createRadialGradient(50,50,0,50,50,49);
      g.addColorStop(0,'#f28a9678');g.addColorStop(1,'#f58da700');ctx.fillStyle=g;ctx.fillRect(0,0,100,100);
    });
    sprite('cheek'+i,'headFeat',cheekX,cheekY,rim*.54,2.5*unit,59,p=>{
      p('M10 73L24 33 M35 88L57 16 M67 72L82 31',null,'#d8807a',6);
    });
  });
  if(motion.nose==='dot' && eyeUnits.every(Boolean)){
    const [mx,my]=mouthPivot(),ey=(PV.eyeL[1]+PV.eyeR[1])*.5;
    sprite('noseDot','headFeat',mx-.55*unit,ey+.645*(my-ey),.82*unit,1.04*unit,58,p=>{
      p('M30 90L65 13',null,'#91544a',30);
    });
  }
  const faceRect=rectOf('face')||HEAD;
  sprite('sweat','headFeat',faceRect[2]-unit,PV.eyeL[1]-5*unit,4.4*unit,5.6*unit,98,drop);
  const top=Math.min(...parts.filter(p=>!p.hiddenByDefault).map(p=>p.box[1]));
  const mx=PV.head[0],qx=mx+Math.min(32*unit,VIEW[2]-mx-18);
  for(let i=0;i<2;i++){
    const w=i?11:16;
    sprite('ask'+i,'body',qx+i*14,Math.max(VIEW[1]+16,top-12)+i*8,w,w*1.42,110,p=>{
      const d='M16 28C14 -1 86 1 81 28C80 43 49 43 49 62M49 84L49 85';
      p(d,null,'#fff8ed',24);p(d,null,i?'#995885':'#684688',13);
    });
  }
  for(let i=0;i<4;i++){
    sprite('gust'+i,'body',128,[96,167,64,207][i],i%2?56:47,13,i%2?106:8,p=>{
      const d=i%2?'M3 62 C26 69 56 10 82 37 C105 65 75 90 78 60':'M3 57 C26 77 48 10 97 42';
      p(d,null,'#8a8abd',13);p(d,null,'#f4fcff',8);
    });
  }
  let lastLip='mouth',oldLip=null,lipAge=1;
  function animateLips(st,hidden,f,dt){
    if(!has('mouth'))return;
    const id=has('mouth@'+f)?'mouth@'+f:'mouth';
    if(id!==lastLip){oldLip=lastLip;lastLip=id;lipAge=0}
    lipAge+=dt;
    const u=smooth(lipAge/(f==='sad'?.24:.14));
    hidden.mouth=true;hidden[id]=false;
    if(oldLip&&u<1){
      hidden[oldLip]=false;
      st.alpha[oldLip]=1-u;st.alpha[id]=u;
    }
  }
  const browAngles={angry:19,determined:11,sad:-14,cry:-21,scared:-14,worried:-13,flustered:-8};
  let prevFace='',age=0,previousBlink=0;
  // The kit gives a half sine, not a clock. Recover the phase so closing is
  // quick, the shut cel reads clearly, and reopening has a half-open beat.
  function blinkAt(raw){
    const level=clamp(raw||0,0,1);
    const half=Math.asin(level)/Math.PI;
    const phase=level<previousBlink?1-half:half;
    previousBlink=level;
    return smooth(phase/.27)*(1-smooth((phase-.50)/.50));
  }
  const brows=[{a:0,ty:0},{a:0,ty:0}];
  let cheekHeat=0;
  function expression(st,hidden,f,fr,dt,drink){
    const show=(id,transform={},alpha=1)=>{
      if(!index.has(id))return;
      hidden[id]=false;st[id]=transform;st.alpha[id]=alpha;
    };
    const pulse=Math.sin(age*8);
    const yawn=f==='sleepy' ? .5-.5*Math.cos(age*3.55) : 0;
    const blink=st.blink;
    const calm=['neutral','content','waking','listening'].includes(f);
    const tone={shy:.88,flustered:.73,happy:.58,love:.74,excited:.55,wink:.5,pout:.37};
    const heat=(tone[f]??(calm&&model.softFace ? .19:0))+(drink?.pleased||0)*.19;
    cheekHeat=lerp(cheekHeat,heat*blushGain,ease(heat>cheekHeat?5.2:3.8,dt));
    if(has('nose') && (['off','dot'].includes(motion.nose)||
       ((!motion.nose||motion.nose==='auto')&&boxOf('nose')[2]>unit*2.35)))hidden.nose=true;
    if(motion.nose==='dot')show('noseDot',{},.62);
    st.mouthSway.sx*=lipGain;
    st.mouthSway.sy*=Math.sqrt(lipGain);
    if(drink?.sad>0){
      st.mouthSway.sx*=1+.11*drink.sad;
      st.mouthSway.sy*=1+.16*drink.sad;
    }
    // Always keep the real pupils for animated eye details, including old
    // full red hearts. AI brows and mouths can still be used independently.
    const ownEyes=['love','cry','sleepy','wink','happy'].includes(f);
    for(const p of twins){
      const [base,emotion]=p.id.split('@');
      if(emotion!==f||base==='mouth'||base.startsWith('iris_')&&ownEyes)continue;
      if(base==='face'&&p.overlay){
        // Local warm overlays used to switch on at full opacity in one frame.
        st.alpha[p.id]=Math.min(.38,cheekHeat*.5);
      }
      if(drink && base.startsWith('brow_'))continue;
      hidden[p.id]=false;
      if(!p.overlay)hidden[base]=true;
      if(base.startsWith('iris_')){
        for(const prefix of ['eyewhite','lash'])hidden[prefix+'_'+base.slice(-1)]=true;
      }
    }
    animateLips(st,hidden,f,dt);
    if(f==='cry')st.mouthSway.sy=1+.045*pulse;
    if(f==='sleepy')st.mouthSway.sy=.38+.68*yawn;
    if(f==='confused'){
      for(let i=0;i<2;i++){
        const q=smooth((age-i*.26)/.28);
        show('ask'+i,{sx:(fr.facing<0?-1:1)*q,sy:q,ty:3*(1-q)+1.4*Math.sin(age*4+i),a:i?14:-8},q);
      }
    }
    if(['flustered','worried','scared'].includes(f))show('sweat',{ty:unit*3*smooth(age%1.5)},.85);
    for(const [i,side] of sides.entries()){
      const right=PV[i?'eyeR':'eyeL'][0]>mx;
      const eye=st[i?'eyeR':'eyeL'];
      const accent=1+.23*Math.sin(Math.PI*clamp(age/.22,0,1));
      const lift=['surprised','excited','scared'].includes(f)?-2:f==='angry'?1:f==='happy'?-.85:0;
      if(model.softFace){
        if(['neutral','content','waking','listening'].includes(f)){
          eye.sx=1.018;
          eye.sy*=1.012;
          eye.ty+=unit*.24;
        }

      }
      const asym=['thinking','confused','smug'].includes(f);
      const brow=brows[i],q=ease(drink?7:14,dt);
      const emphasis=drink?.sad ? drink.sad*.56 : .84;
      brow.a=lerp(brow.a,(right?-1:1)*(browAngles[f]||0)*acting*accent*emphasis,q);
      brow.ty=lerp(brow.ty,unit*acting*(lift+(asym?(right?-2.4:.9):0))*accent,q);
      const browY=brow.ty+blink*unit*.68+(model.softFace?unit*2:0);
      st['browMotion'+i]={a:brow.a,ty:browY};
      st['browMotion'+i+'Alt']={ty:browY};
      if(f==='angry'||f==='determined')eye.sy*=1-.092*smooth(age/.19);
      if(f==='sad' || f==='worried'||f==='shy'){
        const tilt=(right?1:-1)*(drink?drink.sad*3.2:4.8*smooth(age/.25));
        eye.a=tilt;
      }
      if(f==='love')show('sugar'+i,{s:1+.045*pulse},.92);
      if(f==='excited')show('shine'+i,{s:.93+.12*Math.sin(age*6+i)});
      if(cheekHeat>.01){
        show('flush'+i,{},Math.min(.94,cheekHeat*.85));
        show('cheek'+i,{},Math.min(.73,cheekHeat*.76));
      }
      if(f==='thinking'){eye.tx+=unit;eye.ty-=unit*1.25}
      if(!drink&&(f==='shy'||f==='sad')){
        const glance=smooth(age/.21)*(1-.45*smooth((age-.85)/.54));
        eye.ty+=.87*unit*glance;eye.tx-=unit*.68*glance;
        eye.sy*=1-.075*glance;
      }
      if(f==='smug'||f==='flustered')eye.tx+=unit*(f==='smug'?1.5:Math.sin(age*6));
      if(f==='confused'&&right)eye.ty-=1.2*unit;
      if(['surprised','excited','scared'].includes(f))eye.sy*=1.075;
      if(f==='cry'&&eyeUnits[i]){
        const stream='tear_stream_'+side;
        if(has(stream)){
          const pour=smooth((age-.055-i*.016)/.265);
          show(stream,{sy:Math.max(.01,pour)},pour);
        }else{
          const p=(age/1.28+i*.5)%1;
          show('tear'+i,{ty:unit*p*p*11,s:.78},smooth(p*6)*smooth((1-p)*4));
        }
      }
      if(!eyeUnits[i])continue;
      if(f==='happy'||f==='love'){
        const smile=acting*smooth(age/.14)*(1-smooth((age-.43)/.30));
        eye.sy*=1-.18*smile;
        eye.ty-=unit*.65*smile;
      }
      if(f==='sleepy'){
        const phase=(age+i*.075)%1.72;
        const close=smooth((phase-.12)/.88)*(1-smooth((phase-1.17)/.28));
        eye.sy=Math.min(eye.sy,1-.93*close);eye.ty+=unit*close*1.35;
      }
      const winkPhase=(age-.12)%2.25;
      const winkClose=f==='wink'&&i===1&&winkPhase>=0&&winkPhase<.32
        ? smooth(winkPhase/.09)*(1-smooth((winkPhase-.17)/.15)) : 0;
      if(winkClose>0)eye.sy=Math.min(eye.sy,1-.94*winkClose);
      // Let a smile peak once. Return to the original gaze while still smiling.
      const smilePeak=f==='happy'&&acting>.35&&age>.17&&age<.17+.32*acting;
      const shut=smilePeak||['sleep','bowing','squeeze','cry'].includes(f)||(f==='wink'&&i===1&&winkClose>.38);
      if(shut||eye.sy<.2){
        for(const base of ['eyewhite_','lash_','iris_']){
          hidden[base+side]=true;
          hidden[base+side+'@'+f]=true;
        }
        hidden['sugar'+i]=hidden['shine'+i]=true;
        if(f==='cry')show('sob'+i,{s:1+.055*Math.sin(Math.PI*clamp(age/.18,0,1))});
        else show((smilePeak||f==='wink'?'closed':'lid')+i,{tx:eye.tx,ty:eye.ty*.6});
      }
    }
  }


  let rig = null, canvas = null, mountedIn = null, pxScale = 0, artGroup = null;
  // Use the kit's own-pose contract. A turn switches drawings at mid-turn
  // and keeps enough width for a readable silhouette on every frame.
  const own=!!opts.kit?.FEATURES?.has?.('drawsPose');
  let direction=own && opts.host?.start?.facing<0?-1:1;
  let sx=direction,sy=1,dx=0,pin=256,oldGesture='',ignoredGesture='';
  const project=([x,y,...rest])=>[128+(x-128)*sx+dx,pin+(y-pin)*sy,...rest];
  const boxOnStage=([x,y,r,b])=>{
    const a=project([x,y]),z=project([r,b]);
    return [Math.min(a[0],z[0]),a[1],Math.max(a[0],z[0]),z[1]];
  };
  function orient(fr,face,kind,mode,t){
    if(!own)return;
    const facing=fr.facing??1;
    if(Math.abs(facing)>.015)direction=Math.sign(facing);
    const turn=1-clamp(Math.abs(facing),0,1);
    const mt=fr.modeT||0;
    const squash=mode==='crouch'?.095*smooth(mt/.15)
      :mode==='air'?-.041*Math.exp(-mt*3)
      :mode==='land'?.097*Math.sin(Math.PI*clamp(mt/.22,0,1))
      :mode==='drag'?-.035:0;
    const breath=pose?0:.007*Math.sin(t*2.1);
    dx=face?.shake?Math.sin(60*t)*1.4:kind==='shiver'?Math.sin(75*t)*1.1:0;
    pin=mode==='drag'?36:256;
    sx=direction*(1+.48*squash-.105*turn);
    sy=1-squash+breath+.012*turn;
    artGroup.setAttribute('transform',`translate(${128+dx} ${pin}) scale(${sx} ${sy}) translate(-128 ${-pin})`);
  }
  const accent = () => (model.schemes && model.schemes[0] && model.schemes[0].accent) || '#f06ba8';

  function mount(petG) {
    petG.textContent = '';
    rig?.dispose(); rig = null;
    const set = (el) => {
      el.setAttribute('x', VIEW[0]); el.setAttribute('y', VIEW[1]);
      el.setAttribute('width', VIEW[2] - VIEW[0]); el.setAttribute('height', VIEW[3] - VIEW[1]);
      return el;
    };
    canvas = document.createElementNS('http://www.w3.org/1999/xhtml', 'canvas');
    const fo = set(document.createElementNS(SVGNS, 'foreignObject'));
    canvas.style.cssText = 'width:100%;height:100%;display:block';
    artGroup=fo;
    fo.appendChild(canvas);
    blendCanvas=null;
    petG.append(fo);
    rig = createRig(canvas, { deformers, parts, view: VIEW });
    for (const n in tex) rig.upload(n, tex[n]);
    mountedIn = petG; pxScale = 0;
  }

  function fitCanvas() {
    if (!mountedIn) return;
    const m = mountedIn.getScreenCTM();
    if (!m) return;
    const k = Math.hypot(m.c, m.d) * (window.devicePixelRatio || 1) * 1.25;
    if (Math.abs(k - pxScale) / (pxScale || 1) < 0.08) return;
    pxScale = k;
    canvas.width = Math.max(16, Math.round((VIEW[2] - VIEW[0]) * Math.min(k, 6)));
    canvas.height = Math.max(16, Math.round((VIEW[3] - VIEW[1]) * Math.min(k, 6)));
  }

  /* ---------- per-frame state ---------- */
  const sp = {
    hair: spring(55, 7, 14), bangs: spring(110, 10, 12), skirt: spring(100, 9, 12),
    carryX: spring(30, 8, 7), carryTipX: spring(17, 6, 10), carryY: spring(22, 8, 1.8),
    headLag: spring(42, 7, 16),
    gust: spring(61, 8, 14),
    bow: spring(90, 8, 18), armN: spring(82, 13, 116), armF: spring(60, 9, 30),
    topwear: spring(58, 11, 2.2), sleeveNear: spring(38, 10, 1.8), sleeveFar: spring(34, 10, 1.6),
    lookX: spring(120, 10, 2.2), lookY: spring(120, 10, 1.6),
    mouth: spring(230, 22, 1), expression: spring(178, 22, 12),
    gaitHead: spring(105, 15, 2.8),
  };
  const trailingArms=[0,0];
  let lastT = null, pose = null, poseKey = '', poseEnteredAt = 0, thinkingMix = 0, talkHold = 0;
  let actionStart=0, activeCustomAction = null, activeCustomUntil = 0, nextCustomAction = 14;
  let pendingAction = null, lastMoodSignal = 'neutral', lastRequest = '';
  const moodFaces = new Set(opts.kit?.KIT_EXPRESSIONS || ['happy', 'wink', 'love', 'shy', 'surprised',
    'angry', 'sad', 'sleepy', 'smug', 'pout', 'worried', 'determined', 'flustered', 'scared', 'excited', 'cry', 'confused']);
  moodFaces.delete('neutral');
  moodFaces.delete('thinking'); // Leave the thinking pose available for its own transition.
  function customActionId(value) {
    if (!value) return '';
    if (typeof value === 'object') value = value.id || value.actionId || value.action || '';
    value = String(value);
    if (customActionById.has(value)) return value;
    return customActions.find(a => a.name === value)?.id || '';
  }
  function cancelAction() {
    if (activeCustomAction || pendingAction) nextCustomAction = (lastT || 0) + 15 + Math.random() * 24;
    pendingAction = null;
    activeCustomAction = null;
  }
  function queueAction(id, click = false) {
    if (!id || (click && (pendingAction || activeCustomAction))) return false;
    pendingAction = { id, click, deadline: (lastT || 0) + 3 };
    return true;
  }
  function pickAction(trigger) {
    const candidates = customActions.filter(a => a.trigger === trigger);
    if (!candidates.length) return '';
    const choice = candidates[Math.floor(Math.random() * candidates.length)];
    return Math.random() * 100 < clamp(Number(choice.chance) || 18, 1, 100) ? choice.id : '';
  }
  function startAction(id, t) {
    actionStart=t;
    activeCustomAction = id;
    pendingAction = null;
    const seconds = clamp(Number(customActionById.get(id).seconds) || 2.4, 1.2, 8);
    activeCustomUntil = t + seconds;
    opts.onActionStart?.(seconds);
    return id;
  }
  function chooseCustomAction(fr, t, hostMode, kind) {
    if (!customActions.length) return null;
    // A held input is a single request, not an instruction to restart every frame.
    const requested = customActionId(fr.actionId || fr.action || fr.extraAction || fr.gesture?.actionId);
    if (requested && requested !== lastRequest && !pendingAction) queueAction(requested);
    lastRequest = requested;
    const face = fr.mood || fr.face || 'neutral';
    const newMood = face !== lastMoodSignal && moodFaces.has(face);
    lastMoodSignal = face;
    const idle = hostMode === 'idle' && !kind && (fr.sit ?? 0) <= .04 && !crouch && !lie && !seatMix && !sleepMix;
    if (!idle) {
      // A tap can make the kit hop. Finish that response (or waking up / a
      // previous gesture) before showing a queued pose. Never slide it along.
      const waiting = pendingAction && t < pendingAction.deadline &&
        (hostMode === 'idle' || hostMode === 'wake' ||
         (pendingAction.click && ['crouch', 'air', 'land'].includes(hostMode)));
      if (!waiting) cancelAction();
      return null;
    }
    if (pendingAction) return startAction(pendingAction.id, t);
    if (activeCustomAction) {
      if (t < activeCustomUntil) return activeCustomAction;
      cancelAction();
      return null;
    }
    if ((fr.talk || 0) > .03 || fr.status || face === 'thinking' || face === 'listening') return null;
    const moodAction = newMood && pickAction('mood');
    if (moodAction) return startAction(moodAction, t);
    if (face !== 'neutral' || t < nextCustomAction) return null;
    nextCustomAction = t + 15 + Math.random() * 24;
    const randomAction = pickAction('random_idle');
    return randomAction ? startAction(randomAction, t) : null;
  }
  let blendCanvas = null;
  const index = new Map(parts.map(p=>[p.id,p]));
  const neutral = parts.filter(p=>!p.hiddenByDefault);
  const tailSpring = spring(48,9,28);
  // A breeze is one shared event.  All loose parts read the same value, with
  // their own spring and amplitude, so the character moves as one body.
  const wind = { active:false, elapsed:0, duration:.9, next:18, direction:1, strength:0, value:0,
    manualKey:null, manualPending:false };
  const windRandom = (a,b) => a + Math.random() * (b-a);
  function stepWind(fr, mode, kind, dt, t) {
    const breezeGesture = kind === 'wind';
    const request = breezeGesture ? {trigger:true,id:'gesture-wind',strength:1,duration:1.8} : fr.wind;
    const allowed = !['drag','air','sleep','dizzy'].includes(mode) && (!kind || breezeGesture)
      && (mode!=='sit'||(has('acting_seated')&&breezeGesture)) && !mode.startsWith('action_');
    const manual = request === true || !!(request && typeof request === 'object' && request.trigger);
    const manualKey = manual ? (request === true ? 'true' : JSON.stringify({
      id: request.id ?? request.triggerId ?? '',
      direction: request.direction ?? '', strength: request.strength ?? '', duration: request.duration ?? ''
    })) : null;
    const replay=breezeGesture && (fr.gesture.k||0)<(wind.previousK||0);
    wind.previousK=breezeGesture ? (fr.gesture.k||0) : 0;
    if (manual && (wind.manualKey !== manualKey || replay)) {
      wind.active=false;
      wind.manualKey = manualKey;
      wind.manualPending = true;
    } else if (!manual) {
      wind.manualKey = null;
      wind.manualPending = false;
    }
    if (request === false || !allowed) {
      wind.strong=false;
      wind.active = false; wind.elapsed = 0; wind.value = 0;
      if (t > wind.next) wind.next = t + windRandom(12, 28);
      return 0;
    }
    if (!wind.active && (wind.manualPending || (motion.breeze!==false && t >= wind.next))) {
      wind.active = true;
      wind.strong=manual || (mode==='idle' && Math.random()<.32);
      wind.manualPending = false;
      wind.elapsed = 0;
      wind.duration = clamp(Number(request?.duration) || (wind.strong?windRandom(1.35,1.85):windRandom(.72,1.15)), .55, 2.4);
      wind.direction = Number(request?.direction) < 0 ? -1 : (Number(request?.direction) > 0 ? 1 : (Math.random() < .5 ? -1 : 1));
      wind.strength = clamp(Number(request?.strength) || (wind.strong?windRandom(.76,1):windRandom(.38,.68)), .25, 1.1);
      wind.next = t + windRandom(15, 40);
    }
    if (!wind.active) return 0;
    wind.elapsed += dt;
    const p = clamp(wind.elapsed / wind.duration, 0, 1);
    const edge = p < .18 ? smooth(p / .18) : p > .62 ? smooth((1-p) / .38) : 1;
    wind.value = wind.direction * wind.strength * edge * (wind.strong ? .91+.12*Math.sin(p*14) : 1);
    if (p >= 1) { wind.active = false; wind.value = 0; wind.strong = false; }
    return wind.value;
  }
  
  // In source coordinates. The kit mirrors the whole rig on turns.
  const nearIndex=model.nearArmSide==='right'?1:0;
  const outward=nearIndex?-1:1;
  const rest = opts.kit?.STAND || [[104,212,104,241],[150,212,150,241]];
  const mood = {happy:-12,love:-14,excited:-16,shy:5,sad:15,angry:-5,cry:16,scared:15,thinking:3};
  const angles = {shy:5,thinking:-7,confused:-5,smug:3,worried:4};
  const has = id => index.has(id);
  const twins = parts.filter(p=>p.id.includes('@'));
  const getBox = ps=>[Math.min(...ps.map(p=>p.box[0])),Math.min(...ps.map(p=>p.box[1])),
                         Math.max(...ps.map(p=>p.box[0]+p.box[2])),Math.max(...ps.map(p=>p.box[1]+p.box[3]))];
  const bounds = getBox(neutral);


  // The prop follows the wrist. The straw tip, not the carton centre, is
  // constrained to the lip while sipping. All timing is in simulation seconds.
  function drinkAt(row, time) {
    if (!row?.sips || !has('acting_grip') || !has('acting_sleeve') || !has('acting_forearm')) return null;
    const long=row.sips===3, end=row.seconds;
    const ramp=(start,stop)=>smooth((time-start)/(stop-start));
    const span=(a,b,c,d)=>ramp(a,b)*(1-ramp(c,d));
    const reach=span(0,.45,end-.6,end);
    const pull=span(.24,.82,end-1.02,end-.24);
    const lift=span(.72,1.36,long?3.78:2.08,long?4.29:2.72);
    let sip=0,swallow=0;
    for(const beat of long?[1.36,2.11,3.05]:[1.36]){
      sip+=span(beat,beat+.22,beat+.38,beat+.61);
      swallow+=span(beat+.27,beat+.44,beat+.46,beat+.69);
    }
    const examine=long?span(3.91,4.44,6.18,6.74):0;
    const shake=long?span(4.48,4.64,5.13,5.36)*Math.sin((time-4.48)*Math.PI*4.75)*(1-.38*ramp(4.68,5.2)):0;
    const sad=long?span(5.28,5.93,6.47,7.35):0;
    const pleased=long?0:span(2,2.4,2.61,3.27);
    return {reach,pull,lift,sip,swallow,examine,shake,sad,pleased,
      visible:span(.28,.60,end-.66,end-.28),close:long ? .18*sip+.85*span(2.2,2.34,2.49,2.72):.49*sip+.94*pleased};
  }
  function drinkArm(d,st,hidden,shift){
    const {reach,pull,lift,sip,swallow,examine,shake,sad,visible}=d;
    st.armFar.a=6*reach-13*pull;
    st.armNear.a=-3.4*reach-5*d.pleased;
    // The gaze arrives before the carton. Keep the head quiet through each sip.
    st.neck.a=st.neck.a*(1-.78*reach)+1.32*reach-2.4*lift-.52*sip+1.45*examine+.76*sad;
    st.neck.ty=-.44*swallow+.53*sad;
    st.armNear.a*=.39;
    st.mouthSway.sx*=1-.47*lift;
    st.mouthSway.sy*=1-.28*lift;
    for (const n of ['eyeL','eyeR']){
      st[n].tx=st[n].tx*(1-.84*reach)+1.12*examine+.3*pull;
      st[n].ty=st[n].ty*(1-.63*reach)+1.15*examine+.28*sad;
      st[n].sy*=1-.123*sad;
    }
    if(visible<.001)return;
    const blend=smooth(visible);
    hidden.acting_sleeve=hidden.acting_forearm=hidden.acting_grip=false;
    st.alpha.arm_l=1-blend;
    for (const id of ['acting_sleeve','acting_forearm','acting_grip'])st.alpha[id]=blend;
    const [nx,ny]=PV.neck,[mx,my]=mouthPivot(),a=st.neck.a*Math.PI/180;
    const ax=mx-nx+shift*.575,ay=my-ny;
    const lipX=nx+ax*Math.cos(a)-ay*Math.sin(a);
    const lipY=ny+ax*Math.sin(a)+ay*Math.cos(a)+st.neck.ty;
    const x=lerp(151-3*pull+6.4*examine,lipX,lift)+shake*1.45;
    const y=lerp(164-23*pull-6*examine+2.2*sad,lipY,lift)+shake*1.06;
    const roll=lerp(9-12*pull,-2.25*sip,lift)+examine*3+shake*6.4;
    const sz=.63+.37*visible;
    const r=roll*Math.PI/180, c=Math.cos(r),s=Math.sin(r);
    const wx=x+sz*(10*c-23*s),wy=y+sz*(10*s+23*c);
    // Fold the elbow outwards and shorten the projected lower arm as it
    // swings towards the viewer. The cuff ends under the fingers.
    const ex=147+5*pull+3*lift+3*examine,ey=162-2*pull-3*lift+2*sad;
    const arm=(sx,sy,tx,ty,h,tilt=0)=>({
      tx:sx,ty:sy,a:Math.atan2(sx-tx,ty-sy)*180/Math.PI+tilt,
      sy:Math.hypot(tx-sx,ty-sy)/h
    });
    const [px,py]=PV.armFar;
    st.acting_sleeve={...arm(px,py,ex,ey,18.35,16),tx:0,ty:0};
    st.acting_forearm=arm(ex,ey,wx,wy,21.8);
    st.acting_grip={tx:x,ty:y,a:roll,s:sz};
  }

  // Continuous tracks are reversible. Going to sleep passes through seated
  // and hands-on-the-floor drawings, in reverse order on waking.
  let crouch=0,lie=0,impact=0,wasDizzy=false;
  function posture(mode,fr,dt){
    if(motion.transitions===false||!has('acting_seated')||!has('acting_bend'))return null;
    if(mode==='sleep'&&!has('acting_kneel')){
      crouch=lie=impact=0;
      return null;
    }
    const dizzy=mode==='dizzy',sleeping=mode==='sleep';
    const waking=mode==='wake' && fr.face!=='surprised' && (fr.modeT||0)<.88;
    const recover=dizzy && (fr.modeT||0)>2.57;
    const down=(dizzy&&!recover)||mode==='sit'||sleeping||waking;
    if(dizzy&&!wasDizzy)impact=1;
    wasDizzy=dizzy;
    const moveTo=(v,to,seconds)=>clamp(v+clamp(to-v,-dt/seconds,dt/seconds),0,1);
    const interrupt=['drag','air','walk','run','crouch','land'].includes(mode);
    if(interrupt){lie=0;crouch=0;impact=0}
    else{
      if(!sleeping)lie=moveTo(lie,0,dizzy ? .23 : .64);
      crouch=moveTo(crouch,down||lie>0?1:0,dizzy?(recover?.53:.30):sleeping?.59:.70);
      if(sleeping&&crouch===1)lie=moveTo(lie,1,1.08);
    }
    impact=Math.max(0,impact-dt/1.05);
    if(!crouch&&!lie&&!down)return null;
    const fold=smooth(crouch),bow=smooth(lie/.36),flat=smooth((lie-.34)/.57);
    const bump=Math.max(0,Math.sin(Math.PI*clamp((.81-impact)/.24,0,1)));
    const layer=lie>=.86?'sleep_pose'
      :lie>=.65&&has('acting_lower')?'acting_lower'
      :lie>=.31&&has('acting_kneel')?'acting_kneel':'';
    const clearHead=dizzy?clamp(((fr.modeT||0)-2.4)/.48,0,1):0;
    const shake=Math.sin(clearHead*Math.PI*4)*Math.sin(clearHead*Math.PI)*7;
    return {fold,bow,flat,bump,layer,dizzy,impact,shake,drop:fold*44+3.4*bump+bow*12,
      settle:Math.sin(Math.PI*fold),closed:lie>.09||fr.drowse>.72||fr.face==='squeeze'};
  }
  function sitDown(p,st,hidden,t){
    const {fold,bow,bump,settle,drop,dizzy,impact}=p;
    st.body.ty=drop;
    st.neck.a+=settle*6+bow*11+fold*(dizzy?Math.sin(10*t)*impact*9+p.shake:2);
    st.neck.tx=-20*bow-2.4*settle;
    st.neck.ty=Math.sin(t*2.05)*.63*fold;
    const hair=st.hairSway.fn;
    st.hairSway={fn:(u,v,x,y)=>{
      const [dx,dy]=hair(u,v,x,y), end=smooth((v-.47)/.53);
      return [dx+(2*u-1)*end*(9*fold+5*settle)+6*settle*v,
        dy-end*(22*fold+12*bow)+3.4*settle*v];
    }};
    if(has('acting_ends')&&fold>.52){
      hidden.acting_ends=false;
      st.alpha.acting_ends=smooth((fold-.52)/.48);
      st.acting_ends={fn:(u,v)=>[(1-v)*(-14*bow+3*settle), (1-v)*(drop-44)]};
    }
    const bend=has('acting_bend')&&fold>=.31&&fold<.745;
    const folded=fold>=.31;
    for(const id of ['leg_l','leg_r','arm_l','arm_r','skirt','torso_up']){
      if(folded)hidden[id]=true;
    }
    st.armNear.a-=22*settle;
    st.armFar.a-=6*settle;
    st.waist.a+=settle*2;
    for(const [i,id] of ['legBack','legFront'].entries()){
      st[id]={fn:(u,v)=>{
        const k=smooth(v/.83);
        return [k*(i?10:17)*fold+10*settle*Math.sin(k*Math.PI),-drop*k];
      }};
    }
    if(bend){
      hidden.acting_bend=false;
      // Roll the shins forward before contact, matching the shoes and knees
      // at the switch to the seated drawing. The soles stay on the floor.
      const slide=smooth((fold-.30)/.51);
      st.acting_bend={fn:(u,v)=>[
        -1+slide*3+smooth((v-.48)/.43)*(slide*30-7),
        (drop-16+st.neck.ty)*(1-v)-12*slide*Math.sin(Math.PI*v)
      ]};
    }else if(folded){
      hidden.acting_seated=false;
      st.acting_seated={fn:(u,v)=>[
        -smooth((v-.42)/.48)*(1-fold)*49-13*bow*(1-v)+2.5*bump*(u-.5),
        (drop-44+st.neck.ty)*(1-v)+(1.5*settle+24*(1-fold))*Math.sin(Math.PI*v)
      ]};
    }
  }

  // Generic rig: derive a compression distance from the chosen character.
  // Optional intermediate drawings are full, isolated cels of this costume.
  // When an artist provided none, bend the legs before landing on the seat.
  let seatMix=0, sleepMix=0,lastSeat='sit_pose';
  function sharedPose(mode,fr,dt){
    if(!model.posture || motion.transitions===false || has('acting_seated'))return null;
    const sleep=mode==='sleep'&&has('sleep_pose'),dizzy=mode==='dizzy';
    const seat=mode==='sit'&&has('sit_pose');
    if(!['sit','sleep','wake','idle','dizzy'].includes(mode)||
       (mode==='sleep'&&!sleep)||(dizzy&&!has('dizzy_pose'))){
      seatMix=sleepMix=0;return null;
    }
    if(dizzy)lastSeat=(fr.modeT||0)>2.39&&has('sit_pose')?'sit_pose':'dizzy_pose';
    else if(seat||sleep)lastSeat='sit_pose';
    const recover=dizzy&&(fr.modeT||0)>2.53;
    const down=seat||sleep||dizzy&&!recover;
    if(!down&&!seatMix&&!sleepMix)return null;
    const move=(v,to,seconds)=>v+clamp(to-v,-dt/seconds,dt/seconds);
    if(!sleep)sleepMix=move(sleepMix,0,.58);
    const direct=!has('sit_pose') && (sleep||sleepMix>0);
    if(direct){
      if(sleep)sleepMix=move(sleepMix,1,.86);
      seatMix=sleepMix;
    }else{
    seatMix=move(seatMix,down||sleepMix>0?1:0,dizzy?(recover?.47:.29):.66);
    if(sleep&&seatMix===1)sleepMix=move(sleepMix,1,.92);
    }
    const fold=smooth(seatMix),lay=smooth(sleepMix);
    let id='';
    if(sleepMix>=.74)id='sleep_pose';
    else if(sleepMix>.24&&has('bridge_kneel'))id='bridge_kneel';
    else if(fold>=.74&&has(lastSeat))id=lastSeat;
    else if(fold>=.26&&has('bridge_bend'))id='bridge_bend';
    else if(sleepMix>.52)id='sleep_pose';
    const bodyH=256-bounds[1],length=Math.min(...legsBySide.map(v=>v?.box[3]||bodyH*.32));
    const difference=clamp((index.get(lastSeat)?.box[1]??(bounds[1]+bodyH*.22))-bounds[1],8,bodyH*.31);
    const drop=Math.min(length*.43,difference*.88)*fold;
    return {fold,lay,id,drop,difference};
  }
  function drawShared(p,st){
    const {fold,lay,id,drop,difference}=p;
    if(id){
      const h=index.get(id).box[3];
      const press=id==='bridge_bend'?(.5-fold)*.26
        :id==='bridge_kneel'?(.49-lay)*.32
        :id==='sleep_pose'?(1-lay)*.45
        :Math.min(.092,(1-fold)*difference/h)-Math.min(lay,.5)*.20;
      st.pose.sy+=press;
      st.pose.sx-=press*.22;
      st.pose.ty-=(index.get(id).box[1]+h-PV.body[1])*press;
      st.pose.tx=id==='sleep_pose'?5*(1-lay):-lay*4;
      return;
    }
    st.body.ty=drop;
    st.waist.a=fold*4;
    st.neck.a+=fold*4;
    st.armNear.a-=fold*29;st.armFar.a-=fold*12;
    for(const name of ['legBack','legFront']){
      st[name]={fn:(u,v)=>{
        const k=clamp(v/.78,0,1);
        return [Math.sin(k*Math.PI)*drop*.64+k*fold*5,-k*drop];
      }};
    }
  }

  // A moving gust has staggered curls, not a stationary stack of lines.
  function streamers(st,hidden){
    if(!wind.active||!wind.strong||!windGain)return;
    const time=wind.elapsed/wind.duration, dir=wind.direction;
    for(let i=0;i<4;i++){
      const phase=clamp((time-.115*i)/.57,0,1);
      const id='gust'+i, k=Math.sin(phase*Math.PI);
      if(k<.03)continue;
      hidden[id]=false;
      st[id]={tx:dir*(phase*208-104),ty:-6*Math.sin(phase*4+i),sx:dir*(.66+.34*k),a:dir*(i%2?-7:4)};
      st.alpha[id]=Math.min(1,k*1.8,windGain*.85);
    }
  }

  let dropNow=0,poseBounds=null;
  function currentBounds(){
    return poseBounds || (pose?getBox([pose]):[bounds[0],bounds[1]+dropNow,bounds[2],bounds[3]]);
  }

  function draw(petG, face, fr) {
    if (!rig) mount(petG);
    fitCanvas();
    const dt = lastT == null ? 1 / 60 : clamp(fr.t - lastT, 0, 0.1);
    lastT = fr.t;

    const swing = fr.swing ?? 0;
    const look = fr.look || [0, 0];
    let blink = Math.max(blinkAt(fr.blink),smooth((clamp(fr.eyeClose||0,0,1)-.18)/.78));
    const low = fr.low ?? 0;
    const sit = fr.sit ?? 0;
    const hostMode = fr.mode || 'idle';
    const t = fr.t;

    // a soft idle breath, and the lean the kit already applied to the whole group is left alone
    const breath = Math.sin(t * 2.1) * 0.4;

    oldGesture=fr.gesture?.kind||'';
    if(oldGesture!==ignoredGesture)ignoredGesture='';
    const kind=ignoredGesture?'':oldGesture,k=fr.gesture?.k||0,env=Math.sin(k*Math.PI);
    const mode = chooseCustomAction(fr,t,hostMode,kind) || hostMode;
    const drink=drinkAt(customActionById.get(mode),t-actionStart);
    const sitting=posture(mode,fr,dt);
    const shared=sharedPose(mode,fr,dt);
    if(shared?.lay>.04)blink=1;
    const held=['drag','air'].includes(mode);
    let fname=fr.face||'neutral';
    if(drink){
      blink=Math.max(blink,drink.close);
      fname=drink.sad>.29?'sad':'neutral';
    }
    if(sitting){
      if(sitting.closed)blink=1;
      else if(model.poseEyes===false&&mode==='sit')blink=0;
      if(mode==='sleep')fname='sleepy';
      if(sitting.dizzy && (fr.modeT||0)<.2)fname='squeeze';
      if(sitting.dizzy && (fr.modeT||0)>=2.75)fname='worried';
    }
    const windForce = stepWind(fr, mode, kind, dt, t)*windGain;
    const gust=wind.strong?windForce:0;
    const gustTip=sp.gust.step(14*gust,dt);
    if(model.softFace && gust && fname==='neutral'){
      const phase=wind.elapsed/wind.duration;
      const shield=smooth((phase-.12)/.09)*(1-smooth((phase-.24)/.16));
      blink=Math.max(blink,shield*clamp(Math.abs(gust)*1.23,0,1));
    }
    const move=mode==='walk'||mode==='run', run=mode==='run';
    const {feet,stride,drop,effort,air}=gait(fr,low,sit,held,dt);
    const weight=move?clamp((stride[0]-stride[1])/18,-1.6,1.6)*follow:0;
    const headStep=sp.gaitHead.step(weight*.63-effort*runMix*1.1,dt);
    /* hair, bangs, skirt, bow: springs that lag the swing and one shared breeze */
    // A carried figure has a real body swing supplied by COO. Let long hair
    // lag that impulse with a second spring instead of freezing it in the
    // drag pose. The small oscillation settles when the pointer stops.
    const carry = mode==='drag'||mode==='air';
    const carryLag = carry ? clamp(swing*1.35 + Math.sin(t*8.2)*Math.min(8,Math.abs(swing)*.18),-52,52) : 0;
    // The host reports pointer velocity separately from body swing. Feed it
    // through two small springs so fast grabs and shakes move the hair mass,
    // then the tips, while vertical drag adds only a short follow-through.
    const dragVx=Number.isFinite(fr.dragVx)?fr.dragVx:0;
    const dragVy=Number.isFinite(fr.dragVy)?fr.dragVy:0;
    const carryX=sp.carryX.step(carry?clamp(-dragVx*.012,-7,7):0,dt);
    const carryTipX=sp.carryTipX.step(carryX,dt);
    const carryY=sp.carryY.step(carry?clamp(-dragVy*.003,-1.8,1.8):0,dt);
    const nod=kind==='nod'?env*Math.sin(k*Math.PI*2)*7:0;
    const shake=kind==='shake'?env*Math.sin(k*Math.PI*6)*6:0;
    const headImpulse=sp.headLag.step(
      nod*1.7+shake*1.35+headStep*1.45+(fr.tilt??0)*.42+(fr.lean??0)*.3+
      (move?Math.sin(t*(run?18:11))*effort*(run?7:3.4):0)+
      (mode==='air'?Math.sin((fr.modeT||0)*9)*8:0),dt);
    const hairS = sp.hair.step(-swing * 0.55 + carryLag*.48 + carryX + carryTipX*.55 + weight*4.1 + headImpulse + windForce * 7.0+gust*7, dt);
    const bangS = sp.bangs.step(-swing * 0.35 + carryLag*.2 + carryX*.24 + carryTipX*.12 + weight*1.7 + headImpulse*.42 + windForce * 4.2, dt);
    const skirtS = sp.skirt.step(-swing * 0.45 + carryLag*.12 + weight*(longHem?1.1:2.1) + windForce * (longHem?1.65:2.6), dt);
    const wideHat=(boxOf('headwear')?.[2]||0)>(boxOf('face')?.[2]||1)*1.55;
    const bowS = sp.bow.step(-swing * 0.8 + windForce * 3.3, dt)*(wideHat?.045:1);
    const windPhase=wind.active&&wind.strong?wind.elapsed/wind.duration:0;
    const hatFix=has('headwear')&&wind.strong
      ? smooth((windPhase-.2)/.16)*(1-smooth((windPhase-.62)/.2)) : 0;
    const topwearS = sp.topwear.step(windForce * 1.8, dt);
    const sleeveNearS = sp.sleeveNear.step(windForce * 1.15, dt);
    const sleeveFarS = sp.sleeveFar.step(windForce * 1.0, dt);
    const lookSX = sp.lookX.step(look[0], dt);
    const lookSY = sp.lookY.step(look[1], dt);
    const waveTime=clamp(Math.min(k,1-k)/.26,0,1);
    const wave=kind==='wave'&&waving&&!held?waveTime*waveTime*(3-2*waveTime):0;
    const flap=kind==='flap'?env*Math.sin(k*8*Math.PI)*38:0;
    if(prevFace!==fname){age=0;prevFace=fname}else age+=dt;
    // Delay the shoulder a fraction of a step. Release the swing on a stop.
    for(let i=0;i<2;i++){
      const goal=move?-stride[i]*(run?1.37:.96):0;
      trailingArms[i]=lerp(trailingArms[i],goal,ease(run?64:25,dt));
    }
    const armSwing=i=>held?0:trailingArms[i]+effort*runMix*5;
    const armN=sp.armN.step(outward*((held?32:0)+flap)+(move?0:-stride[nearIndex]*.70)-hatFix*38,dt)+armSwing(nearIndex);
    const armF=sp.armF.step(outward*((held?-28:0)-flap)+(move?0:-stride[1-nearIndex]*.70),dt)+armSwing(1-nearIndex);
    const tailA=tailSpring.step((mood[fname]||0)+Math.sin(t*(fname==='angry'?11:2.5))*6-swing*.42-stride[0]*.35+windForce*6.4,dt);
    const expressionTilt=sp.expression.step((angles[fname]||0)*acting,dt);
    const neckA=clamp(lookSX*1.6,-6,6)+expressionTilt+headStep+nod+shake+gust*2.6
      +(fname==='sleepy'?5*(.5-.5*Math.cos(age*3.55)):fname==='cry'?Math.sin(age*8)*1.3:0);
    const shift=lookSX*1.1+breath*.15;
    const gap = face?.gap ? (face.gap[0] + face.gap[1]) / 2 : 50;
    const mouthK = clamp((gap - 48) / 16, 0, 1);
    // 说话：kit 每帧给 talk 0..1（说一个音冲到 1 再衰减），用它张嘴。
    // 以前用 alpha 表达表情，整层反复变透明 / 变实，看起来就是一抖一抖一闪一闪。
    const talk = clamp(fr.talk ?? 0, 0, 1);
    // Speech is a small opening around the original lip line, never a full mouth stretch.
    const mouthOpen = sp.mouth.step(clamp(talk * 0.24 + mouthK * 0.06, 0, 0.28), dt);
    const smile=fname==='happy'?acting*smooth(age/.12):0;

    const eyesIn=face?.eyes||[];
    const isSpiral=fname==='dizzy'&&has('spiral_l')&&has('spiral_r');
    pose = ['sit','sleep','dizzy'].includes(mode) ? index.get(mode+'_pose')
      : mode.startsWith('action_') ? index.get(mode+'_pose') : null;
    if(mode==='dizzy' && fname==='squeeze' && has('sit_pose')) pose=index.get('sit_pose');
    if(mode==='wake' && sit>.7 && has('sit_pose')) pose=index.get('sit_pose');
    if(drink)pose=null;
    if(shared)pose=index.get(shared.id)||null;
    if(sitting){
      if(model.poseEyes===false&&mode==='dizzy'&&fname==='dizzy'&&sitting.fold===1)pose=index.get('dizzy_pose');
      else pose=index.get(sitting.layer)||null;
    }
    // Thinking is a face in the host, even during walking and gestures.
    const thinking=index.get('thinking_pose');
    talkHold=talk>.03 ? .3 : Math.max(0,talkHold-dt);
    const standing=thinking && mode==='idle' && !kind && sit<.04 && !talkHold;
    thinkingMix=standing ? clamp(thinkingMix+(fname==='thinking'?1:-1)*dt/.135,0,1) : 0;
    if(thinkingMix===1&&!sitting&&!shared)pose=thinking;
    dropNow=pose?0:sitting?.drop||shared?.drop||0;
    poseBounds=null;
    if(!pose&&sitting){
      poseBounds=[bounds[0]-7*sitting.fold,bounds[1]+dropNow,bounds[2]+7*sitting.fold,bounds[3]];
    }
    const activePose=pose?.id||'';
    if(activePose!==poseKey){poseKey=activePose;poseEnteredAt=t}
    // Keep a finished pose readable, then add a small landing settle and slow
    // breathing. The pose pivot is at the floor line, so vertical breathing
    // does not lift the feet off the stage.
    const poseAge=activePose?Math.max(0,t-poseEnteredAt):0;
    const landing=mode==='dizzy'?.026:mode==='sit'?.018:.008;
    const settle=activePose ? landing*(-Math.sin(Math.PI*clamp(poseAge/.125,0,1))
      +.42*Math.sin(Math.PI*clamp((poseAge-.125)/.19,0,1))) : 0;
    orient(fr,face,kind,mode,t);
    petG.classList?.toggle('studio-awake',mode!=='sleep');
    // Older kits already provide a full-body breathing cycle.
    const kitBreath=own?0:Math.sin(t*(mode==='sleep'?1.7:2.4));
    const poseBreath=own?(mode==='sleep'?.009*Math.sin(t*1.45):.004*Math.sin(t*2.1))
      :kitBreath*(mode==='sleep'?-.006:-.011);
    const scaleY=activePose?1+poseBreath+settle:1;
    const st = {
      body: { a: 0, ty:drop },
      alpha:{},blink,
      pose: activePose ? {sy:scaleY,sx:1+.007*kitBreath-settle*.25,
        ty:(pose.box[1]+pose.box[3]-PV.body[1])*(1-scaleY)} : {},
      waist: { a: clamp((fr.lean||0)*(fr.facing??1)*.44,-3,5.6)*travel+weight*.42 },
      neck: { a: neckA },
      topwearSway: { fn: (u,v) => [topwearS * (0.25 + 0.75 * (1-v)) * 0.42,
        Math.sin(t * 2.1 + u * 3 + v * 1.5) * Math.abs(topwearS) * 0.08] },
      hairSway: { fn: (u, v) => {
        const tip=smooth((v-.06)/.94), strand=Math.sin(t*2.7+u*8-v*4);
        const strandMotion=clamp(Math.abs(hairS)*.016+effort*(move?.15:0)+(carry?.22:0),0,.42);
        return [hairS*(.16+.84*tip)*.5+strand*tip*strandMotion,
          Math.sin(t*1.7+u*3)*.35+headImpulse*tip*.16+Math.abs(hairS)*tip*.025+carryY*tip*.45];
      } },
      bangsSway: { fn: (u, v) => {
        const tip=smooth((v-.24)/.76);
        return [bangS*(.20+.80*tip)*.27+Math.sin(t*3.2+u*6)*tip*.14,
          Math.sin(t*2.3+u*4)*.2+headImpulse*tip*.045];
      } },
      skirt: { fn: (u, v) => [skirtS * (0.2 + 0.8 * v) * 0.32, -sit * 6 * u+effort*follow*v*(1.2*(u-.5)*weight-air)] },
      legBack: feet[0], legFront: feet[1],
      tail: {a:tailA},
      tailBend:{fn:(u,v,x,y)=>{
        const [px,py]=PV.tail||PV.waist, box=boxOf('tail');
        const q=clamp(Math.hypot(x-px,y-py)/Math.max(box[2],box[3]),0,1);
        return [q*q*tailA*.16,q*q*(Math.sin(t*3-3*q)*3+swing*.2)];
      }},
      wings:{a:flap*.35+breath*3+windForce*2.8},cape:{a:-swing*.3+windForce*2.2}, earSway:{a:Math.sin(t*3)*1.4+(mood[fname]||0)*.17+windForce*3.2},
      neckwearSway:{a:windForce*1.8+swing*.12},
      armNear: { a: armN },
      armFar: { a: armF },
      armNearCloth: { a: sleeveNearS },
      armFarCloth: { a: sleeveFarS },
      // The gust tips attached headwear first, then the visible hand rises
      // briefly to steady it. The hat never detaches or changes into an item.
      bowSway: { a: bowS + breath * 0.6 + hatFix*5.5 },
      eyeL: { sy: 1 - blink * .94, tx: lookSX * .55, ty: lookSY * .45 + blink*unit*1.1 },
      eyeR: { sy: 1 - blink * .94, tx: lookSX * .55, ty: lookSY * .45 + blink*unit*1.1 },
      mouthSway: { sy: 1 + mouthOpen * .31 + smile*.07, sx: 1 + mouthOpen * .018 + smile*.025 },

      spiralL: { a: isSpiral ? Math.abs((eyesIn[0] || {}).rot ?? t * 6) * 57.3 : 0 },
      spiralR: { a: isSpiral ? Math.abs((eyesIn[1] || {}).rot ?? t * 6) * 57.3 : 0 },
    };
    if(waving&&effort>.01&&!wave){
      // Flex at the actual elbow. Keep the cuff on its original hand.
      st.waveBend=bendForearm(-effort*(4+runMix*22));
    }
    if(wave>0){
      const beat=Math.sin((k-.25)*Math.PI*8);
      st[waveParent].a=lerp(st[waveParent].a,raiseAngle-3*beat,wave);
      st.waveBend=bendForearm(wave*(bendAngle-15*beat));
    }
    // head shells: a small in-rect displacement, more for the front ones
    for (const k of ['headBack', 'headMid', 'headFront', 'headFeat']) {
      const w = deformers[k].follow;
      st[k] = { fn: (u, v) => [(shift * w) * 0.5, (breath * 0.25) * (v - 0.5)] };
    }

    st.mix=clamp(talk,0,1);
    const hidden={};
    for(const p of parts) hidden[p.id]=!!p.hiddenByDefault;
    if (pose) {
      for(const p of parts) hidden[p.id]=p!==pose;
      if(model.poseEyes){
        for(let i=0;i<2;i++){
          if(activePose==='sit_pose'&&(blink>.53||fr.drowse>.7||fname==='squeeze')){
            hidden['sit_eye_'+i]=false;
          }
          if(activePose==='dizzy_pose'){
            const id='dizzy_eye_'+i;
            hidden[id]=false;
            // Spin together, easing off before the squeeze and recovery.
            const time=Math.min(2.4,poseAge);
            st[id]={a:time*(525-66*time)};
          }
        }
      }
    } else {
      if(drink)drinkArm(drink,st,hidden,shift);
      expression(st,hidden,fname,fr,dt,drink);
      if(sitting)sitDown(sitting,st,hidden,t);
      if(!sitting||mode==='sit')streamers(st,hidden);
      if(isSpiral){
        if(model.softFace&&has('mouth@pout')){
          hidden.mouth=true;
          hidden['mouth@pout']=false;
          st.mouthSway.sx=lipGain;
          st.mouthSway.sy=Math.sqrt(lipGain);
          st.spiralL.s=st.spiralR.s=.94;
        }
        hidden.spiral_l=hidden.spiral_r=false;
        for(const p of parts)if(/^(eyewhite|iris|lash|brow)_/.test(p.id))hidden[p.id]=true;
      }
    }
    // The two staging drawings meet with the head above the hands.
    // Keep the palms and soles pinned while the shoulders descend.
    if(activePose==='acting_lower'){
      const prop=1-smooth((lie-.61)/.29);
      poseBounds=[33,144-prop*19,234,256];
      st.acting_lower={fn:(u,v)=>[11*prop-4, -prop*19*(1-smooth((v-.41)/.47))]};
    }else if(activePose==='acting_kneel'){
      const bow=sitting.bow,flat=sitting.flat;
      st.acting_kneel={fn:(u,v)=>[
        (1-v)*(6*(1-bow)-26*flat)+flat*(u-.5)*25*v,
        (1-smooth((v-.52)/.48))*(66*flat-10*(1-bow))]};
    }else if(activePose==='sleep_pose'&&sitting){
      const up=1-sitting.flat;
      st.pose.sy+=.21*up;
      st.pose.sx-=.11*up;
      st.pose.tx=10*up;
    }
    if(shared)drawShared(shared,st);
    if(!pose){
      const hair=st.hairSway.fn,hem=st.skirt.fn;
      const strength=gustTip;
      st.hairSway={fn:(u,v,x,y)=>{
        const [dx,dy]=hair(u,v,x,y);
        const tail=smooth((v-.17)/.83);
        return [dx+strength*tail*(1.18+.22*Math.sin(t*8-6*v+2*u)),
          dy-Math.abs(strength)*tail*(.31+.25*Math.sin(t*6+u*5-3*v))];
      }};
      st.skirt={fn:(u,v)=>{
        const [dx,dy]=hem(u,v);
        const flutter=smooth(v/.58);
        return [dx+gust*4.6*flutter,dy-flutter*gust*(5*(u-.5)+1.2*Math.sin(t*10+u*7))];
      }};
      if(model.softFace){
        st.bowSway.a*=.54;
        if(fname==='neutral'&&!drink)st.neck.a+=.78+.34*Math.sin(t*1.45);
      }
    }
    rig.render(st, { hidden });
    // Crossfade two finished silhouettes; fading individual layers reveals
    // the far arm through the torso. Only allocate during actual transitions.
    if(!sitting && !shared && thinkingMix>0 && thinkingMix<1){
      if(!blendCanvas){
        blendCanvas=document.createElementNS('http://www.w3.org/1999/xhtml','canvas');
        blendCanvas.style.cssText='width:100%;height:100%;display:block';
        canvas.after(blendCanvas);
      }
      const dst=blendCanvas;
      if(dst.width!==canvas.width || dst.height!==canvas.height){
        dst.width=canvas.width;dst.height=canvas.height;
      }
      const ctx=dst.getContext('2d'),u=smooth(thinkingMix);
      ctx.globalCompositeOperation='copy';ctx.globalAlpha=1-u;
      ctx.drawImage(canvas,0,0);
      const onlyPose={};
      for(const p of parts)onlyPose[p.id]=p!==thinking;
      rig.render(st,{hidden:onlyPose});
      ctx.globalCompositeOperation='lighter';ctx.globalAlpha=u;
      ctx.drawImage(canvas,0,0);
      canvas.style.display='none';dst.style.display='block';
    }else if(blendCanvas && canvas.style.display==='none'){
      canvas.style.display='block';blendCanvas.style.display='none';
    }
  }


  return {
    draw,drawsPose:own,project,
    interruptGesture(word){
      ignoredGesture=oldGesture===word?'':oldGesture;
      if(prevFace===word||word==='wave')age=0;
    },
    triggerAction(id) { return queueAction(customActionId(id)); },
    poke(){ return undefined; },
    onPoke() { return queueAction(pickAction('click'), true); },
    cancelAction,
    get customActions() { return customActions.slice(); },
    groupTilt(mode,tilt,lean){
      if((model.posture||has('acting_seated')) && ['wake','sit','dizzy'].includes(mode))return 0;
      return mode==='sleep'||mode==='walk'||mode==='run'?0:mode==='sit'?tilt*.18:mode==='dizzy'?tilt*.42:tilt+lean;},
    gestures:['wave','nod','shake','flap','wind'],
    get extent(){
      const b=currentBounds();
      return direction>0?b:[256-b[2],b[1],256-b[0],b[3]];
    },
    get outline(){return own?boxOnStage(currentBounds()):null},
    get hits(){
      if(pose){
        const [x,y,w,h]=pose.box;
        return [.28,.5,.72].map(k=>[x+w*k,y+h*(k===.5?.43:.64),Math.min(w*.33,h*.42)]).map(project);
      }
      return [[PV.head[0],PV.head[1]+dropNow,Math.max(25,(HEAD[2]-HEAD[0])*.38)],[128,188,45],[128,231,28]].map(project);
    },
    get anchors(){
      const [x,y,w,h]=pose?.box||[0,0,256,256];
      const P=pose?[x+w*.48,y+h*.36]:[PV.head[0],PV.head[1]+dropNow];
      const eyeTargets=pose?[P,P]:[PV.eyeL,PV.eyeR].map(([x,y])=>[x,y+dropNow]);
      return {gaze:project(P),head:project([P[0],currentBounds()[1]]),tear:project(eyeTargets[0]),
        tears:eyeTargets.map(project),
        z:project([P[0]+30,pose?y-22:52+dropNow]),hearts:direction>0?[70,150,80]:[106,186,80],
        bubble:project([P[0],pose?y-10:dropNow])};
    },
    colors: { z: accent() },
    setSkin() { /* one colour scheme: nothing to swap, the accent is fixed */ },
    dispose() { rig?.dispose(); rig = null; },
  };
}

/**
 * The pack's entry (figure.json `export`): the body contract of web/figure-frame.js — `step`, `layout`, `do`
 * and the rest — on top of this file's figure, which only draws. `opts.kit.createBody` builds it: the kit owns
 * the stage, the shadow and the particles; the figure owns the pixels.
 */
export async function createCharmingBody(base, opts) {
  // The kit's drops are sized for the default large face. Keep its sleep,
  // dust and musical effects, replacing only the face-specific particles.
  let body;
  const figure = await createCharmingFigure(base, {
    ...opts, onActionStart: seconds => body?.set?.({ hold: seconds + .2 }),
  });
  // Observe the kit's verified short tap, preserving its native hit testing,
  // jump/wake response and event delivery. Drags, drops and cancels are not taps.
  const host = { ...opts.host, emit(kind, detail) {
    if (kind === 'touch' && detail?.kind === 'poke' && !detail.woke) figure.onPoke();
    opts.host.emit?.(kind, detail);
  } };
  body = opts.kit.createBody(host, {
    css:'.kit .tearf,.kit .p-heart,.kit .studio-awake + g > path[stroke-linecap="round"][stroke-linejoin="round"]{display:none}', figure,
    words: { wind: { motion: { seconds: 1.8 } } },
  });
  // The frame advertises body.words and dispatches manifest words via do().
  // Coopanion vocabulary IDs allow hyphens but no underscore. Existing
  // texture IDs and studio previews still use the internal action_ prefix.
  const words = new Map(figure.customActions.map(a => [a.id.replace(/^action_/, 'action-'), a.id]));
  const ids = new Set(words.values());
  if(figure.drawsPose&&body.toStage){
    const toStage=body.toStage.bind(body);
    body.toStage=(x,y)=>toStage(...figure.project([x,y]));
  }
  const doWord = body.do.bind(body);
  body.words = [...new Set([...(body.words || []), ...words.keys()])];
  body.customActions = figure.customActions;
  body.triggerAction = value => {
    const id = words.get(value) || value;
    if (!ids.has(id) || !doWord('stand')) return false;
    figure.interruptGesture(id);
    return figure.triggerAction(id);
  };
  body.do = word => {
    if (ids.has(word) || words.has(word)) return body.triggerAction(word);
    const accepted = doWord(word);
    if (accepted){figure.cancelAction();figure.interruptGesture(word)}
    return accepted;
  };
  return body;
}
