// node --test tests/test_actions.mjs
// Set COOPANION_KIT to the shipped web/kit folder for the host integration case.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { join } from 'node:path';

const file = new URL('../template/figure.js', import.meta.url);
const source = await readFile(file);
const { createCharmingBody } = await import('data:text/javascript;base64,' + source.toString('base64'));
const manual = 'action_1111111111111111', tap = 'action_2222222222222222';
const mood = 'action_3333333333333333', idle = 'action_4444444444444444';
const missing = 'action_5555555555555555';
const manualWord = manual.replace('_', '-');

// A texture-free rig records exactly which sprites the renderer selects.
function element() {
  return {
    style: {}, ownerDocument: globalThis.document,
    setAttribute() {}, append() {}, appendChild() {}, remove() {},
    getScreenCTM: () => null, getContext: () => ({ scale() {}, fill() {}, stroke() {}, fillRect(){},createRadialGradient:()=>({addColorStop(){}}) }),
    set innerHTML(value) { if (value.includes('<ellipse')) this.children = [element(), element(), element()]; },
  };
}
globalThis.document = { head: element(), createElement: element, createElementNS: element };
globalThis.Path2D = class {};

async function setup(kit = {}) {
  const actions = [manual, tap, mood, idle].map((id, i) =>
    ({ id, trigger: ['manual', 'click', 'mood', 'random_idle'][i], seconds: 2.4, chance: 100 }));
  const model = {
    view: [0, 0, 256, 256], pivots: { head: [128, 100] }, headRect: [78, 50, 178, 150],
    parts: [{ id: 'face', tex: 'face', box: [78, 50, 100, 100] }, ...actions.map(({ id }) =>
      ({ id: id + '_pose', tex: id, parent: 'pose', hiddenByDefault: true, box: [60, 56, 120, 200] }))],
    customActions: [...actions, { id: missing }],
  };
  let hidden, figure, host;
  const events = [];
  const body = await createCharmingBody(new URL('.', file), {
    kit: {
      ...kit,
      createRig: () => ({ upload() {}, dispose() {}, render(_state, result) { hidden = result.hidden; } }),
      createBody(h, options) {
        host = h;
        figure = options.figure;
        return kit.createBody ? kit.createBody(h, options) :
          { do: word => ['stand', 'walk', 'run'].includes(word), words: ['stand', 'walk', 'run'] };
      },
    },
    model, loadImage: async () => ({}),
    host: { root: element(), emit: (kind, detail) => events.push([kind, detail]), sound() {},
      bounds: () => ({ W: 920, H: 440, S: 1, floorY: 370 }) },
  });
  const group = element();
  const frame = (t, overrides) => figure.draw(group, {}, { t, mode: 'idle', face: 'neutral', ...overrides });
  const expect = id => {
    assert.equal(hidden.face, !!id);
    assert.deepEqual(actions.filter(a => !hidden[a.id + '_pose']).map(a => a.id), id ? [id] : []);
  };
  return { body, frame, expect, host, events };
}

test('manual requests win, invalid IDs do not clear a request or active pose, and expiration restores the rig', async () => {
  const { body, frame, expect, host } = await setup();
  assert.ok(body.words.includes(manualWord));
  assert.ok(body.words.every(id => /^[a-z0-9][a-z0-9-]{0,31}$/.test(id)));
  assert.ok(!body.words.includes(missing.replace('_', '-')));
  assert.equal(body.triggerAction(manual), true);
  assert.equal(body.triggerAction(missing), false);
  host.emit('touch', { kind: 'poke' });
  frame(0, { face: 'happy' }); expect(manual);
  assert.equal(body.do('unknown'), false);
  frame(1, { face: 'sad' }); expect(manual);
  frame(2.5, { face: 'sad' }); expect(null);
  assert.equal(body.do(manualWord), true);
  frame(2.6); expect(manual);
  frame(2.7, { mode: 'run' }); expect(null);
  frame(3); expect(null);
});

test('kit tap, one-shot mood and idle probability use the correct events', async () => {
  const { frame, expect, host, events } = await setup();
  frame(0); expect(null);
  host.emit('touch', { kind: 'drop' });
  frame(.1); expect(null);
  host.emit('touch', { kind: 'poke' });
  frame(.2, { mode: 'crouch' }); expect(null);
  frame(.6, { mode: 'air' }); expect(null);
  frame(1, { face: 'happy' }); expect(tap);
  assert.deepEqual(events[1], ['touch', { kind: 'poke' }]);
  frame(3.5, { face: 'happy' }); expect(null);
  frame(3.6, { face: 'happy' }); expect(null);
  frame(3.7, { face: 'angry' }); expect(mood);
  frame(3.8, { mode: 'walk' }); expect(null);
  frame(60, { face: 'thinking' }); expect(null);
  frame(61); expect(idle);
  frame(63.6); expect(null);
});

test('shipped kit dispatches action words and distinguishes a short tap from a cancel', {
  skip: !process.env.COOPANION_KIT,
}, async () => {
  const kit = await import(pathToFileURL(join(process.env.COOPANION_KIT, 'body.js')).href);
  const { body, expect, events } = await setup(kit);
  body.set({ roam: 'off' });
  const step = (n = 1) => { for (let i = 0; i < n; i++) body.step(1 / 60, true); };
  step(); expect(null);
  assert.equal(body.do(manualWord), true);
  step(); expect(manual);
  assert.equal(body.do('walk'), true);
  step(); expect(null);
  body.do('sleep'); step(60);
  assert.equal(body.triggerAction(manual), true);
  step(125); expect(manual);
  step(160); expect(null);
  const point = body.toStage(128, 100);
  body.pointer('down', { ...point, t: 5000 });
  body.pointer('cancel', { ...point, t: 5100 });
  step(); expect(null);
  body.pointer('down', { ...point, t: 5200 });
  body.pointer('up', { ...point, t: 5300 });
  step(90); expect(tap);
  assert.equal(events.filter(([k, d]) => k === 'touch' && d.kind === 'poke').length, 1);
  body.dispose();
});

// Check the renderer at reproducible times without video capture or a model call.
async function captureFigure(motion={},calibrated=false,posture=false,hat=false) {
  const { createCharmingFigure }=await import('data:text/javascript;base64,' + source.toString('base64'));
  const image=(id,box,parent='body',hiddenByDefault=false)=>({id,tex:id,box,parent,hiddenByDefault,z:40});
  const parts=[image('face',[82,60,104,88]), image('iris_l',[95,82,12,16],'eyeL'),
    image('iris_r',[132,82,12,16],'eyeR'),image('mouth',[111,120,7,3]),
    image('leg_l',[90,168,24,88],'legBack'),image('leg_r',[141,168,24,88],'legFront')];
  if(hat){parts.push(image('headwear',[74,35,108,42],'bowSway'));parts.push(image('headwear_ground',[148,244,138,12],'body',true));}
  for(const k of ['sit','dizzy','sleep']){
    parts.push(image(k+'_pose',[46,90,160,166],'pose',true));
    if(k!=='sleep')for(let i=0;i<2;i++){
      const p=image(k+'_eye_'+i,[89+i*30,118,16,16],'pose',true);
      if(k==='dizzy')p.spinPivot=[97+i*30,126];
      parts.push(p);
    }
  }
  const customActions=[];
  if(posture)for(const side of ['l','r'])parts.push(image('tear_stream_'+side,[95,90,8,39],'headFeat',true));
  if(posture)for(const k of ['bend','kneel'])parts.push(image('bridge_'+k,[54,70,148,186],'pose',true));
  if(calibrated){
    for(const name of ['sleeve','forearm','grip','ends','bend','seated','kneel','lower']){
      parts.push({...image('acting_'+name,[80,125,80,131],'pose',true),pivot:[0,0]});
    }
    for(const [id,sips,seconds] of [[manual,3,7.65],[tap,1,3.65]]){
      customActions.push({id,trigger:'manual',sips,seconds});
      parts.push(image(id+'_pose',[60,56,120,200],'pose',true));
    }
    for(const id of ['spiral_l','spiral_r'])parts.push(image(id,[91,82,11,12],'eyeL',true));
  }
  const group=element();
  let snapshot;
  const figure=await createCharmingFigure(new URL('.',file),{
    loadImage:async()=>({}),
    kit:{FEATURES:new Set(['drawsPose']),createRig:()=>({upload(){},dispose(){},render(st,result){snapshot={st,hidden:result.hidden}}})},
    model:{view:[-12,-12,268,268],parts,posture,poseEyes:true,motion,softFace:calibrated,customActions,headRect:[70,42,190,155],
      pivots:{head:[137,95],eyeL:[101,90],eyeR:[138,90],legBack:[102,168],legFront:[153,168]}}});
  const frame=(t,extra={})=>{
    figure.draw(group,{}, {t,mode:'idle',face:'neutral',...extra});
    return snapshot;
  };
  return {frame,figure};
}

test('turn keeps a full silhouette and mirrored contact centres even on the zero crossing',async()=>{
  const {frame,figure}=await captureFigure();
  for(const [i,facing] of [1,.5,.02,0,-.02,-.5,-1].entries()){
    frame(i/60,{facing});
    const [x,y,r,b]=figure.outline;
    assert.ok(r-x>=90&&b-y>180);
    assert.equal(figure.hits[0][0],figure.project([137,95])[0]);
    assert.equal(figure.anchors.gaze[0],figure.hits[0][0]);
    assert.equal(figure.project([128,256])[1],256);
  }
  assert.equal(figure.hits[0][0],119);
});

test('asymmetric blink, blink during wave, smiling eyes and return to the open gaze',async()=>{
  const {frame}=await captureFigure();
  const closing=frame(0,{blink:.6}).st.blink;
  assert.equal(frame(.035,{blink:1,gesture:{kind:'wave',k:.5}}).hidden.lid0,false);
  assert.ok(frame(.08,{blink:.6}).st.blink<closing);
  frame(.14,{face:'happy'});
  frame(.24,{face:'happy'});
  const happy=frame(.34,{face:'happy'});
  assert.equal(happy.hidden.closed0,false);
  assert.equal(happy.hidden.iris_l,true);
  for(let i=4;i<=10;i++)frame(i/10,{face:'happy'});
  assert.equal(frame(1.1,{face:'happy'}).hidden.iris_l,false);
});

test('pose eye details stay attached to their own seated art and clear on sleep or walking',async()=>{
  const {frame}=await captureFigure();
  assert.equal(frame(0,{mode:'sit'}).hidden.sit_eye_0,true);
  assert.equal(frame(.1,{mode:'sit',blink:1}).hidden.sit_eye_0,false);
  assert.equal(frame(.3,{mode:'dizzy',face:'dizzy'}).hidden.dizzy_eye_0,false);
  const spin=frame(.55,{mode:'dizzy',face:'dizzy'});
  assert.ok(spin.st.dizzy_eye_1.a>0);
  assert.equal(spin.st.dizzy_eye_1.a,spin.st.dizzy_eye_0.a);
  const recover=frame(2.8,{mode:'dizzy',face:'squeeze'});
  assert.equal(recover.hidden.sit_eye_0,false);
  assert.equal(recover.hidden.dizzy_eye_0,true);
  const sleep=frame(3,{mode:'sleep',face:'sleep'});
  assert.deepEqual(Object.keys(sleep.hidden).filter(id=>!sleep.hidden[id]),['sleep_pose']);
  assert.equal(frame(4,{mode:'walk'}).hidden.sit_eye_1,true);
});

test('contact foot stays grounded, a long hem reduces the free foot lift, and zero wind is stable',async()=>{
  const values=[];
  for(const resolved of ['short','long']){
    const {frame}=await captureFigure({resolved,wind:0});
    const {st}=frame(0,{mode:'walk',low:3,legs:[[104,212,111,241],[150,212,143,233]],wind:true});
    const grounded=st.legBack.fn(.5,1,102,256);
    assert.ok(Math.abs(grounded[1]+st.body.ty)<1e-8);
    values.push(st.legFront.fn(.5,1,153,256)[1]);
    assert.equal(st.neckwearSway.a,0);
  }
  assert.ok(values[0]<values[1]);
});

test('144 Hz keyframes keep springs bounded through walking, a gust, sleep and recovery',async()=>{
  const {frame}=await captureFigure({resolved:'long',wind:140,breeze:false});
  let gustSeen=false,sleepSeen=false,recovered=false;
  for(let i=0;i<=144*6;i++){
    const t=i/144;
    const mode=t<2?'walk':t<3?'idle':t<4?'sleep':'idle';
    const gust=t>=2&&t<2.9;
    const legs=[[104,212,104+Math.sin(t*Math.PI*2)*12,241-Math.max(0,Math.sin(t*Math.PI*2))*5],
      [150,212,150-Math.sin(t*Math.PI*2)*12,241-Math.max(0,-Math.sin(t*Math.PI*2))*5]];
    const {st}=frame(t,{mode,swing:mode==='walk'?Math.sin(t*Math.PI*2)*18:0,legs,
      wind:gust?{trigger:true,id:'gust',strength:.8,duration:.85}:false});
    if(gust&&Math.abs(st.neckwearSway.a)>.01)gustSeen=true;
    if(mode==='sleep'&&Math.abs(st.pose.sy-1)>.0001)sleepSeen=true;
    if(t>=4.1&&!st.pose.sy)recovered=true;
    for(const value of [st.hairSway.fn(.5,.9),st.bangsSway.fn(.5,.9),st.skirt.fn(.5,.9),
      st.bowSway.a,st.neckwearSway.a,...Object.values(st.pose)]){
      assert.ok((Array.isArray(value)?value.every(Number.isFinite):Number.isFinite(value)),`non-finite value at ${t}`);
    }
    assert.ok(Math.abs(st.bowSway.a)<19,`bow escaped its spring limit at ${t}`);
    assert.ok(st.pose.sy===undefined||Math.abs(st.pose.sy-1)<.04,`pose left its settle range at ${t}`);
  }
  assert.ok(gustSeen);
  assert.ok(sleepSeen);
  assert.ok(recovered);
});

for(const hz of [30,60,144]){
  test(hz+' Hz drinking keeps the rig, counts sips, then stows the drink',async()=>{
    for(const [id,sips,seconds] of [[manual,3,7.65],[tap,1,3.65]]){
      const {figure,frame}=await captureFigure({breeze:false},true);
      assert.ok(figure.triggerAction(id));
      let count=0,tilted=false,low=0,high=0,last;
      for(let i=0;i<=Math.ceil(seconds*hz);i++){
        const t=i/hz,{st,hidden}=frame(t);
        assert.equal(hidden.face,false);
        assert.equal(hidden[id+'_pose'],true);
        if(t<=(sips===3?3.78:1.98)){
          // Each sip tips the carton. The character needn't shut both eyes
          // on every sip, and an unrelated blink must not count as drinking.
          const sip=t>1.36 && st.acting_grip?.a < -1.55;
          if(!tilted && sip)count++;
          tilted=sip;
        }
        if(t>.65&&t<seconds-.66){
          for(const name of ['grip','forearm','sleeve']){
            assert.equal(hidden['acting_'+name],false);
            assert.equal(st.alpha['acting_'+name],1);
          }
          const grip=st.acting_grip;
          assert.ok(Object.values(grip).every(Number.isFinite));
          if(last)assert.ok(Math.hypot(grip.tx-last.tx,grip.ty-last.ty)*hz<155);
          last=grip;
          if(t>4.48&&t<5.26){low=Math.min(low,grip.a);high=Math.max(high,grip.a)}
        }
        if(t>=seconds)assert.ok(hidden.acting_grip && hidden.acting_sleeve && hidden.acting_forearm);
      }
      assert.equal(count,sips);
      if(sips===3)assert.ok(low<-2 && high>2 && high-low<13);
      assert.ok(figure.triggerAction(id));
      frame(seconds+.05);
      assert.equal(frame(seconds+1).hidden.acting_grip,false);
      assert.equal(frame(seconds+1.1,{mode:'run'}).hidden.acting_grip,true);
      assert.equal(frame(seconds+1.2).hidden.acting_grip,true);
    }
  });
  test(hz+' Hz sitting, lowering, waking and recovery preserve the face and the order of poses',async()=>{
    const {frame}=await captureFigure({breeze:false},true);
    let seq=[],spin=false;
    for(let i=0;i<8*hz;i++){
      const t=i/hz;
      const mode=t<1?'sit':t<3?'sleep':t<4.8?'wake':t<5?'idle':t<8?'dizzy':'idle';
      const face=mode==='dizzy'?(t<7.4?'dizzy':'squeeze'):'neutral';
      const {hidden,st}=frame(t,{mode,modeT:t-(t>=5?5:t>=3?3:t>=1?1:0),face});
      const id=['acting_bend','acting_seated','acting_kneel','acting_lower','sleep_pose'].find(n=>!hidden[n])||'stand';
      if(id!==seq.at(-1))seq.push(id);
      if(['stand','acting_bend','acting_seated'].includes(id))assert.equal(hidden.face,false);
      assert.ok(hidden.sit_pose&&hidden.dizzy_pose);
      if(t>=5.4&&t<7.39){
        assert.equal(hidden.spiral_l,false);
        assert.equal(hidden.iris_l,true);
        spin ||= st.spiralL.a>1;
      }
    }
    assert.ok(spin);
    assert.deepEqual(seq,['stand','acting_bend','acting_seated','acting_kneel','acting_lower','sleep_pose',
      'acting_lower','acting_kneel','acting_seated','acting_bend','stand','acting_bend','acting_seated','acting_bend','stand']);
    assert.equal(frame(8.1,{mode:'walk'}).hidden.spiral_l,true);
  });
}

test('a manual gust works with random breezes off, settles, and respects zero wind',async()=>{
  for(const wind of [0,100]){
    const {frame}=await captureFigure({breeze:false,wind},true);
    let lines=false,reach=0;
    for(let i=0;i<240;i++){
      const t=i/60;
      const {st,hidden}=frame(t,t<1.8?{gesture:{kind:'wind',k:t/1.8}}:{});
      const tip=Math.abs(st.hairSway.fn(.7,1)[0]);
      reach=Math.max(reach,tip);
      if(!hidden.gust0)lines=true;
      if(t>3.6)assert.ok(tip<.2&&hidden.gust0&&hidden.gust3);
    }
    assert.equal(lines,wind!==0);
    assert.ok(wind?reach>10:reach===0);
  }
});

test('being carried gives hair a measurable lag response',async()=>{
  const normalRig=await captureFigure({breeze:false});
  const carriedRig=await captureFigure({breeze:false});
  normalRig.frame(0,{mode:'idle',swing:0});
  carriedRig.frame(0,{mode:'drag',swing:0});
  const normal=normalRig.frame(.5,{mode:'idle',swing:0}).st.hairSway.fn(.6,1)[0];
  const carried=carriedRig.frame(.5,{mode:'drag',swing:24}).st.hairSway.fn(.6,1)[0];
  assert.ok(Math.abs(carried)>Math.abs(normal)+.05,`hair lag was too small: ${normal} -> ${carried}`);
});

test('drag velocity moves the hair sideways while keeping vertical follow-through small',async()=>{
  const stillRig=await captureFigure({breeze:false});
  const dragRig=await captureFigure({breeze:false});
  stillRig.frame(0,{mode:'idle',swing:0,dragVx:0,dragVy:0});
  dragRig.frame(0,{mode:'drag',swing:0,dragVx:0,dragVy:0});
  let still,dragged;
  for(let i=1;i<=18;i++){
    const t=i/60;
    still=stillRig.frame(t,{mode:'idle',swing:0,dragVx:0,dragVy:0}).st.hairSway.fn(.78,.96);
    dragged=dragRig.frame(t,{mode:'drag',swing:0,dragVx:i<7?680:0,dragVy:i<7?900:0}).st.hairSway.fn(.78,.96);
  }
  assert.ok(Math.abs(dragged[0])>Math.abs(still[0])+.5,`drag did not move the hair sideways: ${still[0]} -> ${dragged[0]}`);
  assert.ok(Math.abs(dragged[1]-still[1])<2,`vertical drag stretched the hair: ${still[1]} -> ${dragged[1]}`);
});

test('hair reacts to walking, running, jumps, nods and shakes',async()=>{
  const read=async(mode,extra={})=>{
    const rig=await captureFigure({breeze:false});
    rig.frame(0,{mode,swing:0,...extra});
    const {st}=rig.frame(.32,{mode,swing:mode==='drag'?22:0,...extra});
    return st.hairSway.fn(.7,.96)[0];
  };
  const walk=await read('walk',{legs:[[104,212,114,233],[150,212,140,239]]});
  const run=await read('run',{legs:[[104,212,128,228],[150,212,126,236]]});
  const jump=await read('air',{modeT:.31});
  const nod=await read('idle',{gesture:{kind:'nod',k:.37}});
  const shake=await read('idle',{gesture:{kind:'shake',k:.29}});
  assert.ok(Math.abs(walk)>.03&&Math.abs(run)>.03&&Math.abs(jump)>.03);
  assert.ok(Math.abs(nod)>.03&&Math.abs(shake)>.03);
});

test('gust keeps headwear attached and does not create a loose ground item',async()=>{
  const {frame}=await captureFigure({breeze:false},false,false,true);
  let state,reach=0;
  for(let i=0;i<110;i++){
    state=frame(i/60,{gesture:i<108?{kind:'wind',k:i/107}:null});
    reach=Math.max(reach,Math.abs(state.st.armNear.a));
  }
  assert.equal(state.hidden.headwear,false);
  assert.equal(state.hidden.headwear_ground,true);
  assert.ok(reach>10,`wind did not prompt a brief hand adjustment: ${reach}`);
});

for(const hz of [30,60,144]){
  test(hz+' Hz shared posture descends and reverses, then yields to a run',async()=>{
    const {frame}=await captureFigure({breeze:false},false,true);
    const keys=['bridge_bend','sit_pose','bridge_kneel','sleep_pose'];
    const seen=[];
    for(let i=0;i<4*hz;i++){
      const t=i/hz,mode=t<2?'sleep':t<3.6?'wake':'run';
      const {hidden}=frame(t,{mode});
      const pose=keys.filter(k=>hidden[k]===false);
      assert.ok(pose.length<=1);
      if(pose.length&&pose[0]!==seen.at(-1))seen.push(pose[0]);
      if(mode==='run')assert.deepEqual(pose,[]);
    }
    assert.deepEqual(seen,[...keys,'bridge_kneel','sit_pose','bridge_bend']);
    for(let i=0;i<hz;i++)frame(4+i/hz,{mode:'sleep'});
    const {hidden}=frame(5,{mode:'run'});
    assert.ok(keys.every(k=>hidden[k]));
  });
  test(hz+' Hz support during walks and flight during runs',async()=>{
    for(const mode of ['walk','run']){
      const {frame}=await captureFigure({breeze:false});
      let flight=0,contact=0;
      for(let i=0;i<2*hz;i++){
        const t=i/hz,x=Math.sin(12*t)*14,y=Math.cos(12*t)*10;
        const legs=[[104,212,104+x,241-Math.max(0,y)],[150,212,150-x,241+Math.min(0,y)]];
        const {st}=frame(t,{mode,legs});
        const soles=[st.legBack.fn(.5,1,102,256)[1],st.legFront.fn(.5,1,153,256)[1]];
        const low=Math.max(...soles)+st.body.ty;
        assert.ok(low<1e-6);
        if(low<-.05)flight++;else contact++;
      }
      assert.ok(contact>hz*.35);
      if(mode==='run')assert.ok(flight>hz*.1);else assert.equal(flight,0);
    }
  });
}

test('comic crying grows both white streams and leaves no sprites on a blink or sad face',async()=>{
  const {frame}=await captureFigure({},false,true);
  let small;
  for(let i=0;i<=40;i++){
    const {hidden,st}=frame(i/60,{face:'cry',blink:.98});
    for(const side of ['l','r']){
      assert.ok(hidden['iris_'+side]);
      assert.equal(hidden['tear_stream_'+side],false);
    }
    assert.equal(hidden.sob0,false);assert.equal(hidden.sob1,false);
    if(i===6)small=st.tear_stream_l.sy;
    if(i===40)assert.ok(st.tear_stream_l.sy===1&&small<.5);
  }
  for(const face of ['sad','happy','neutral']){
    const {hidden}=frame(1,{face,blink:1});
    assert.ok(hidden.sob0&&hidden.sob1&&hidden.tear_stream_l&&hidden.tear_stream_r);
  }
});
