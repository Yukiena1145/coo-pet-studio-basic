"""Local pet studio. All work in a project is versioned until explicit publication."""
import atexit, base64, hashlib, io, json, os, re, shutil, subprocess, sys, threading, time, uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse,parse_qsl,unquote
import numpy as np
from PIL import Image,ImageOps
_LOCAL_PYLIBS=Path(__file__).resolve().parent.parent/'imagegen'/'pylibs'
if _LOCAL_PYLIBS.is_dir() and str(_LOCAL_PYLIBS) not in sys.path:
    sys.path.insert(0,str(_LOCAL_PYLIBS))
from core import artwork, assemble, config, expressions as ex, llm, preflight, split, fidelity, workspace, automatic, wardrobe, pose_review, resource_guard

from core import performance

VERSION='3.4.2'
OUTFIT_CATEGORIES={
    'clothing':'服装', 'jewelry':'首饰', 'headwear':'头饰',
    'socks':'袜子', 'shoes':'鞋子', 'accessory':'其他配件'
}
ROOT=Path(__file__).resolve().parent
PROJECTS=ROOT/'projects'
BASIC_EDITION = os.environ.get('PET_STUDIO_EDITION','full').strip().lower()=='basic'
PACKS=ROOT.parent.parent/'packs'
TEMPLATE=ROOT/'template'/'figure.js'
_KIT_CANDIDATES = [
    Path(os.environ['COOPANION_KIT']) if os.environ.get('COOPANION_KIT') else None,
    Path(os.environ['COOPANION_HOME']) / 'resources' / 'app' / 'node_modules' / 'cortico-world-desktop-pet' / 'web' / 'kit'
        if os.environ.get('COOPANION_HOME') else None,
    ROOT.parent.parent / 'Coopanion' / 'resources' / 'app' / 'node_modules' / 'cortico-world-desktop-pet' / 'web' / 'kit',
]
KIT=next((p for p in _KIT_CANDIDATES if p and p.is_dir()), _KIT_CANDIDATES[-1])
DEFAULT="所有上传图只用于提取角色身份和固定外观，绝不沿用图中的动作、站姿、倾斜、屈膝、交叉腿、手势、表情或手持行为。无论上传图是什么姿势，母版一律重新画成统一标准站姿。保留角色可辨认的脸、发型、发饰、瞳色、服装设计、配色、鞋袜和固定配件。头部、胸口与双脚统一轻微朝画面右侧转约15度。"
FACING="母版统一朝向：头部、胸口和骨盆轻微转向画面右侧约15度。必须能看出不是正对镜头：鼻尖和下巴中线略向右，画面左侧脸颊露出更少，右侧脸颊轮廓更清楚，一侧肩膀稍靠近观者，另一侧稍远。整体仍然正直、自然，属于轻微三分之四侧身，不是纯侧脸。不可把整个身体向一侧倾斜来表示角度。双脚方向单独按后文执行。只依据角色本身决定眼睛数量、眼形和刘海遮挡，不能因新朝向掀开刘海、补眼或改脸。"
TOES='双腿笔直向下，膝盖、脚踝与髋部在各自一条竖直线上。两只脚平行并排、鞋底同高。两只鞋都画成明显的侧视鞋型，鞋跟在画面左、鞋头在画面右，鞋底是横向左右延伸的短线形，不是朝观者的椭圆鞋头。能看见鞋外侧和鞋头侧边，鞋尖明确朝画面右侧。禁止鞋头朝向观者或画面下方。左右鞋尖同向，不外八。'
STANCE="母版站姿硬性要求，优先于所有参考图和动作线索：角色全身竖直站立、重心均匀，两条腿从髋到膝、踝都伸直且平行。两膝不弯、不抬腿、不迈步、不交叉、不前后错位、不内八或外八。正面看两条腿各自清楚可辨，左右脚并排分开一小段距离，膝盖中心分别垂直对齐同侧脚踝；两脚跟同时落在同一水平地面，不一前一后。"+TOES+"双臂自然垂在身体两侧，手掌放松，双手空着。裙子或长外套按原设计自然遮住身体，不能为了展示腿而改短服装；衣摆以下仍须保持双腿笔直并排、鞋尖朝右。保留服饰原有左右不对称。禁止坐卧、弯腰、托腮、挥手、喝东西、拿道具、抬腿、屈膝、交叉腿、踮脚或摆动作。最终只输出一名空手直立角色。"
RULES="只提取并保留角色的固定身份与外观，包括脸型、眼睛和刘海遮挡、发型、发饰、服装结构与纹样、鞋袜和长期佩戴的配件。参考图里的动作、身体角度、表情、手势、手上物品和背景都不属于母版姿势，必须忽略。长期佩戴的包袋、腰饰等配件仍保留外观，固定在身体合适位置，不画成手持、肩背互动或正在使用的动作。生成两头身Q版全身角色，采用统一的空手直立站姿，头部、胸口和双脚轻微朝画面右侧转约15度。纯白或透明背景，无文字、阴影和额外人物。"

DETAILS="按参考图逐区提取外观：保留发束轮廓、刘海遮眼方向、眼形和瞳色，头饰主体、侧边垂带和金属小件；逐项记录服饰的形状、数量、配色、印花、花边、褶皱、层次和长度。只复制设计，不复制物品与身体之间的接触关系，不复制任何姿势。重新绘制统一标准站姿，补全因参考图动作或手持物遮挡的服装区域。长裙和外套保持原长度，不能为露腿改短；左右鞋完整落地、脚尖都朝画面右侧。头顶、发梢、裙角和鞋底完整，四周留少量白边。"

def split_reference_notes(text):
    """Separate fixed character design from temporary pose/prop clues in vision output."""
    lines=str(text or '').splitlines();design=[];habits=[];target=None
    markers=('临时动作与道具线索','动作/道具线索','临时动作/道具','可能的习惯','动作线索','正在进行的动作')
    action_terms=('正在喝','喝着','拿着','手持','捧着','抱着','挥手','坐着','趴着','躺着','跳舞','吃着','咬着','使用着','打着伞','拿起','手里有','手中有','道具：','物品：')
    for line in lines:
        clean=line.strip()
        if any(marker in clean for marker in markers):
            target=habits
            tail=re.split(r'[:：]',clean,maxsplit=1)
            if len(tail)>1 and tail[1].strip():habits.append(tail[1].strip())
            continue
        if target is habits and clean.startswith(('固定外观','角色固定设定','永久外观')):target=design
        clauses=[part.strip() for part in re.split(r'[，。；;！!？?]',clean) if part.strip()]
        for clause in clauses:
            if target is None and any(term in clause for term in action_terms):
                habits.append(clause);continue
            (target if target is not None else design).append(clause)
    return '\n'.join(x for x in design if x), '；'.join(x for x in habits if x)

_POSE_CLAUSE=re.compile(r'母版站姿|标准站姿|统一站姿|站姿|站立|直立|身体朝|角色朝|头部和躯干都朝|朝画面|朝右|右前方转|面朝画面|鼻尖.*偏右|脚尖.*朝|鞋尖.*朝|鞋跟在|双腿.*(?:直|平行|伸|垂)|两条腿.*(?:直|平行|垂)|双脚.*(?:朝|同高|平行|落地)|膝盖.*(?:对齐|不弯)|双臂.*(?:下垂|垂在)|双手空|手里空无一物|不摆动作|不做动作|正面证件照|纯侧脸|抬腿|屈膝|交叉腿|迈步|前后错位|当前姿势|当前表情|手势|手臂屈肘|手臂抬起|手臂自然下垂|手部被|手里拿|手中拿|手持|身体轻微倾斜')

def appearance_only_clauses(text):
    """Strip saved pose instructions so old projects cannot overrule the fixed master stance."""
    clauses=re.split(r'[\r\n，。；;]+',str(text or ''))
    return '，'.join(c.strip() for c in clauses if c.strip() and not _POSE_CLAUSE.search(c))

def master_prompt(art):
    fixed=appearance_only_clauses(art.get('character_lock',''))
    details=appearance_only_clauses(art.get('master_prompt',''))
    fields=[RULES,fixed,details]
    cleaned=[s.replace(STANCE,'').replace(FACING,'').replace('两只眼仍须自然完整可见，不改变眼睛数量、大小设定或角色身份。','').strip() for s in fields if s.strip()]
    prompt='\n'.join(dict.fromkeys(cleaned+[DETAILS,FACING,STANCE]))
    if art.get('proportion')=='source':
        prompt=prompt.replace('两头身 Q 版','保持参考图头身比、脸型和画风的').replace('两头身Q版','原比例')
        prompt+='\n头身比例以参考图为准，不放大头部，不缩短躯干和衣裙。'
    return prompt

def inspect_master_stance(image_path):
    """Check that a generated master follows the shared neutral stance."""
    c=provider('vision')
    if not config.ready('vision'):return None,'视觉检查未配置'
    answer=llm.vision_chat(c['base_url'],c['api_key'],c['model'],
        '只检查姿势，不描述外观。逐项严格回答“是”或“否”。\n'
        '1. 两条腿是否从髋到膝、踝伸直、并排且不交叉？\n'
        '2. 两只脚跟是否同时落地且大致同高？\n'
        '3. 两只鞋是否都是侧视，鞋跟在画面左、鞋尖明确朝画面右，而非朝向观者？\n'
        '4. 头部和胸口是否轻微朝画面右侧转，且身体没有倾斜？\n'
        '每项只回答是或否，最后一行总结。',image_path,
        timeout=c['timeout'],max_side=1100,detail='high')
    flags=re.findall(r'(?:^|\n)\s*[1-4][.、:)：\-]\s*(是|否)',str(answer))
    if len(flags)!=4:return None,'姿势检查无法明确判定：'+str(answer)[:240]
    return all(x=='是' for x in flags),str(answer)[:400]

locks=defaultdict(threading.RLock)
guard=threading.RLock()
jobs={}
job_guard=threading.RLock()
engine=None
engine_owned=False
engine_job_handle=None
SERVER_INSTANCE=uuid.uuid4().hex
image_gate=threading.Lock()
_engine_logs=[]

def _attach_engine_job(proc):
    """Tie a ComfyUI process started by this server to the server lifetime."""
    global engine_job_handle
    if os.name!='nt':return False
    import ctypes
    from ctypes import wintypes
    class BasicLimit(ctypes.Structure):
        _fields_=[('PerProcessUserTimeLimit',ctypes.c_longlong),('PerJobUserTimeLimit',ctypes.c_longlong),
                  ('LimitFlags',wintypes.DWORD),('MinimumWorkingSetSize',ctypes.c_size_t),
                  ('MaximumWorkingSetSize',ctypes.c_size_t),('ActiveProcessLimit',wintypes.DWORD),
                  ('Affinity',ctypes.c_size_t),('PriorityClass',wintypes.DWORD),('SchedulingClass',wintypes.DWORD)]
    class IoCounters(ctypes.Structure):
        _fields_=[('ReadOperationCount',ctypes.c_ulonglong),('WriteOperationCount',ctypes.c_ulonglong),
                  ('OtherOperationCount',ctypes.c_ulonglong),('ReadTransferCount',ctypes.c_ulonglong),
                  ('WriteTransferCount',ctypes.c_ulonglong),('OtherTransferCount',ctypes.c_ulonglong)]
    class ExtendedLimit(ctypes.Structure):
        _fields_=[('BasicLimitInformation',BasicLimit),('IoInfo',IoCounters),
                  ('ProcessMemoryLimit',ctypes.c_size_t),('JobMemoryLimit',ctypes.c_size_t),
                  ('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]
    kernel=ctypes.windll.kernel32
    kernel.CreateJobObjectW.restype=wintypes.HANDLE
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE]
    kernel.SetInformationJobObject.argtypes=[wintypes.HANDLE,wintypes.INT,ctypes.c_void_p,wintypes.DWORD]
    job=kernel.CreateJobObjectW(None,None)
    if not job:return False
    info=ExtendedLimit();info.BasicLimitInformation.LimitFlags=0x00002000
    if not kernel.SetInformationJobObject(job,9,ctypes.byref(info),ctypes.sizeof(info)):
        kernel.CloseHandle(job);return False
    process=kernel.OpenProcess(0x0101,False,proc.pid)
    if not process or not kernel.AssignProcessToJobObject(job,process):
        if process:kernel.CloseHandle(process)
        kernel.CloseHandle(job);return False
    kernel.CloseHandle(process);engine_job_handle=job
    return True

def _start_owned_comfy():
    global engine,engine_owned
    cfg=config.load().get('split',{});host=str(cfg.get('comfy') or '')
    if split.alive(host):return False
    if host not in ('http://127.0.0.1:8188','http://localhost:8188'):
        raise ValueError('当前 ComfyUI 地址不是本机 8188，不能由工坊安全托管启动。')
    tools=ROOT.parent.parent/'tools'
    comfy=tools/'comfyui'/'ComfyUI-master'
    libs=tools/'comfyui'/'libs';pylibs=tools/'imagegen'/'pylibs'
    py=Path.home()/'.dsh'/'dsh-runtimes'/'dsh-primary-runtime'/'dependencies'/'python'/'python.exe'
    if not (comfy/'main.py').is_file() or not py.is_file():
        raise ValueError('找不到 ComfyUI 或形象工坊 Python 运行时。')
    scratch=tools/'imagegen'/'tmp';scratch.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy()
    env['PYTHONPATH']=os.pathsep.join(str(x) for x in (libs,pylibs) if x.is_dir())
    env['PATH']=os.pathsep.join([str(libs),str(libs/'torch'/'lib'),str(pylibs),env.get('PATH','')])
    env['TEMP']=str(scratch);env['TMP']=str(scratch);env['PYTORCH_CUDA_ALLOC_CONF']='expandable_segments:True'
    out=open(tools/'comfyui'/'out.log','ab',buffering=0)
    err=open(tools/'comfyui'/'err.log','ab',buffering=0)
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    try:
        engine=subprocess.Popen([str(py),str(comfy/'main.py'),'--listen','127.0.0.1','--port','8188',
                                 '--lowvram','--disable-auto-launch'],cwd=str(comfy),env=env,
                                stdout=out,stderr=err,creationflags=flags)
        engine_owned=True;_engine_logs.extend((out,err))
        _attach_engine_job(engine)
        return True
    except Exception:
        out.close();err.close();raise

def _stop_owned_comfy():
    global engine,engine_owned,engine_job_handle
    if not engine_owned:return
    proc=engine
    if engine_job_handle and os.name=='nt':
        try:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(engine_job_handle)
        except Exception:pass
        engine_job_handle=None
    elif proc and proc.poll() is None:
        try:proc.terminate();proc.wait(timeout=8)
        except Exception:
            try:proc.kill()
            except Exception:pass
    for stream in _engine_logs:
        try:stream.close()
        except Exception:pass
    _engine_logs.clear();engine=None;engine_owned=False

atexit.register(_stop_owned_comfy)
def uid():return uuid.uuid4().hex[:16]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(f):return json.loads(f.read_text(encoding='utf-8-sig'))
def write(f,obj):
    f.parent.mkdir(parents=True,exist_ok=True)
    temp=f.with_name(f.name+'.'+uid()+'.tmp')
    temp.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf8')
    temp.replace(f)
def rel(d,f):return f.relative_to(d).as_posix()
def safe(d,path):
    f=(d/path).resolve()
    if not f.is_relative_to(d.resolve()):raise ValueError('文件不在当前项目内')
    return f
def project(pid):
    if not re.fullmatch('[a-f0-9]{8}',str(pid)):raise ValueError('请先上传立绘或打开项目')
    return safe(PROJECTS,pid)
def load(d):
    st=read(d/'state.json')
    st.setdefault('outfit_drafts',[])
    st.setdefault('outfit_references',[])
    st.setdefault('extra_actions',[])
    st.setdefault('outfit_results',[])
    if 'version' not in st:
        st.update(version=2,jobs={},assets={},versions=[],steps={'upload':'done'},chosen=None)
        if (d/'master_chosen.png').is_file():
            st['master_chosen']='master_chosen.png'
            key=digest(d/'master_chosen.png')
            st['chosen']=next((n for n in st.get('master_candidates',[]) if safe(d,n).is_file() and digest(safe(d,n))==key),'master_chosen.png')
            if st['chosen'] not in st.setdefault('master_candidates',[]):st['master_candidates'].append(st['chosen'])
            st['steps']['master']='done'
        if (d/'layers.json').is_file():
            st.update(read(d/'layers.json'))
            st['steps']['split']='done'
            if (d/'expr/sit_full.png').is_file():
                st['assets']['sit']=[dict(id='sit',path='expr/sit_full.png')]
        if st.get('art'):
            st['steps']['polish']='done'
            art=st['art']
            if not art.get('requirement'):art['requirement']=DEFAULT
            art['master_prompt']=(art.get('master_prompt') or '').replace('身体微侧约20度面朝画面右侧','身体微侧约15度面朝画面右侧')
        st['legacy']=True
        st.pop('expressions',None)
    if st.get('preview') and st['preview'].get('studioVersion')!=VERSION:
        st['refreshDensity']=st['preview'].get('density') or config.load()['pack']['density']
        st.pop('preview',None)
        st['steps'].pop('build',None)
        st['steps'].pop('install',None)
    return st
def save(d,st):
    if st.get('preview'):st.pop('refreshDensity',None)
    st['rev']=uid()
    write(d/'state.json',st)
def mutate(d,fn):
    with locks[d]:
        st=load(d);fn(st);save(d,st)
def snapshot(d,st,why):
    key=uid()
    write(d/'history'/(key+'.json'),{k:v for k,v in st.items() if k not in ('versions','jobs')})
    st.setdefault('versions',[]).insert(0,dict(key=key,label=time.strftime('%m-%d %H:%M')+' '+why))
def invalidate(st,level=6):
    st.pop('refreshDensity',None)
    st.pop('preview',None)
    for step,n in [('master',3),('split',4),('expr',5),('build',6),('install',6)]:
        if level<=n:st['steps'].pop(step,None)
    if level<=4:st.update(assets={},errors={})
    elif level==5:
        st['assets']={k:v for k,v in st.get('assets',{}).items()
                      if k in ex.FULL_POSES and v and not v[0].get('target')}
        st['errors']={k:v for k,v in st.get('errors',{}).items() if k in ex.FULL_POSES}
    if level<=4:
        for k in ('canvas','layers','parts','tailRoot','legs','armOrder','poses','splitKey','legacy','detailReport'):st.pop(k,None)
    if level<=3:
        st.update(master_chosen=None,chosen=None)
        st.pop('performance',None)
        st.pop('wardrobeBase',None)
        review_old_actions(st)

def review_old_actions(st):
    for action in st.get('extra_actions',[]):
        if action.get('status')=='approved':action['status']='preview'

def master(d,st):return safe(d,st.get('master_chosen') or st['input'])

def _image_model_score(model):
    name=str(model or '').lower()
    score=0
    for term,weight in (
        ('gpt-image',120),('imagen',110),('seedream',105),('nano-banana',105),('banana',100),
        ('flux',90),('qwen-image',90),('kolors',80),('ideogram',80),('recraft',75),
        ('gemini-3-pro-image',100),('gemini-2.5-flash-image',95),('dall',80),('image',45)):
        if term in name:score+=weight
    if any(term in name for term in ('chat','completion','vision','embed','audio','tts','whisper','text')):
        score-=120
    return score

def auto_image_model(*,force=False):
    """Pick a provider-listed image model once the user starts an image job.

    A manually entered model is kept when the provider does not expose a
    catalog, so custom relay IDs remain usable. When the catalog is available,
    an empty or text-only selection is replaced by the highest-scoring image
    model and persisted in the normal config file.
    """
    c=config.role_cfg('image')
    if not c['base_url'] or not c['api_key']:
        return c, None
    current_name=c['model'].lower()
    obvious_text=any(term in current_name for term in (
        'chat','completion','vision','embed','audio','tts','whisper','text',
        'claude','deepseek','llama','mistral','gpt-4','gpt-3.5','qwen2.5',
        'gemini-2.5-pro','gemini-3-pro',
    ))
    if current_name and not force and (not obvious_text or _image_model_score(current_name)>0):
        return c,None
    try:
        catalog=llm.list_models(c['base_url'],c['api_key'])
    except llm.ApiError as exc:
        if force or not current_name or exc.status in (401,403,407,429):raise
        return c,None
    if not catalog.get('image_count'):
        if force or not current_name or current_name in {str(m).lower() for m in catalog.get('all',[])}:
            raise ValueError('列表里没有能识别的生图模型，请填写服务商给出的生图模型名')
        return c,None
    images=list(dict.fromkeys(str(x) for x in (catalog.get('models') or []) if str(x)))
    all_models=set(str(x) for x in (catalog.get('all') or []) if str(x))
    current=c['model']
    if current and current in images and not force:
        return c, None
    # A custom model not present in /models may still be valid. Keep it unless
    # the provider explicitly listed it as a non-image model.
    if current and current not in all_models and not force:
        return c, None
    if not images:
        return c, None
    selected=max(images,key=lambda x:(_image_model_score(x),-len(x)))
    if selected==current:return c,None
    with guard:
        if config.role_cfg('image')!=c:raise ValueError('供应商配置已变化，请重新选择模型')
        saved=config.save({'providers':{'image':{'model':selected}}})
    return config.role_cfg('image',saved),selected

def provider(role):
    c=config.role_cfg(role)
    picked=None
    if role=='image':
        c,picked=auto_image_model()
    if not all(c.values()):raise ValueError('请配置'+config.ROLE_LABELS[role])
    return c

def outfit_run_path(d,run_id):
    run_id=str(run_id or '')
    if not re.fullmatch('[a-f0-9]{16}',run_id):raise ValueError('服饰制作编号无效')
    return safe(d,Path('outfit')/'runs'/run_id)

def outfit_run(d,run_id):
    folder=outfit_run_path(d,run_id)
    state_file=folder/'state.json'
    if not state_file.is_file():raise ValueError('找不到这份服饰制作记录')
    st=read(state_file)
    if st.get('id')!=str(run_id) or st.get('project_id')!=d.name:raise ValueError('服饰制作记录与当前角色不匹配')
    if st.get('preview') and st['preview'].get('studioVersion')!=VERSION:
        st.pop('preview',None)
        st.pop('preview_folder',None)
        st['stage']='split_ready'
        st.setdefault('steps',{}).update(build='active',publish='pending')
    return folder,st

def outfit_index(d):
    path=safe(d,'outfit/index.json')
    if not path.is_file():return {'runs':[]}
    try:
        value=read(path)
        return value if isinstance(value,dict) and isinstance(value.get('runs'),list) else {'runs':[]}
    except Exception:return {'runs':[]}

def save_outfit(d,run_id,st):
    folder=outfit_run_path(d,run_id)
    if st.get('id')!=str(run_id) or st.get('project_id')!=d.name:raise ValueError('服饰制作记录与当前角色不匹配')
    st['updated']=time.strftime('%Y-%m-%d %H:%M')
    write(folder/'state.json',st)
    with locks[d]:
        index=outfit_index(d)
        summary={k:st.get(k) for k in ('id','name','category','category_label','stage','created','updated','pack_id')}
        rows=[x for x in index['runs'] if x.get('id')!=str(run_id)]
        rows.insert(0,summary)
        write(safe(d,'outfit/index.json'),{'runs':rows[:100]})
    return st

def outfit_job_key(run_id,stage):return f'outfit:{run_id}:{stage}'

def outfit_snapshot(folder,st,why):
    key=uid()
    write(folder/'history'/(key+'.json'),st)
    st.setdefault('versions',[]).insert(0,dict(key=key,label=time.strftime('%m-%d %H:%M')+' '+why))

def outfit_missing_layers(st):
    raw_names={str(x.get('name') or '').strip().lower() for x in st.get('layers',[])}
    aliases={
        'torso_up':'topwear','shirt':'topwear','blouse':'topwear',
        'skirt':'bottomwear','dress':'bottomwear','pants':'bottomwear','bottom':'bottomwear',
        'legs':'legwear','leg_l':'legwear','leg_r':'legwear','left_leg':'legwear','right_leg':'legwear',
        'foot_l':'footwear','foot_r':'footwear','shoe_l':'footwear','shoe_r':'footwear',
        'bow':'headwear','ribbon':'headwear','hair_accessory':'headwear',
        'ear':'animalears','ears':'animalears','ear_l':'animalears','ear_r':'animalears',
        'tail_back':'tail'
    }
    names={aliases.get(name,name) for name in raw_names}
    missing=[]
    if 'face' not in names:missing.append('缺少脸部图层')
    if 'legwear' not in names and 'singleleg' not in names and not {'bottomwear','footwear'}<=names:missing.append('没有识别到腿部来源。拆层后可选择一条腿克隆；也可手绘选出一条腿作为来源')
    expected={
        'clothing':({'topwear','bottomwear'},'缺少衣服主体图层'),
        'jewelry':({'earwear','neckwear','objects'},'缺少首饰图层，可框选后保存为耳饰、颈饰或其他物件'),
        'headwear':({'headwear','animalears','antenna'},'缺少头饰图层，可框选头饰并保存为头饰'),
        'socks':({'legwear'},'缺少袜子或腿部装饰图层'),
        'shoes':({'footwear'},'缺少鞋子图层'),
        'accessory':({'objects','tail','wings','cape','eyewear','earwear','neckwear'},'缺少配件图层，请框选目标配件')
    }
    want=expected.get(st.get('category'))
    if want and not (names & want[0]):missing.append(want[1])
    return missing

def create_outfit_run(d,b):
    base=load(d)
    if not base.get('chosen'):raise ValueError('先在形象工坊选定一张角色母版')
    src=master(d,base)
    if not src.is_file():raise ValueError('找不到已选角色母版')
    category=str(b.get('category') or 'clothing')
    if category not in OUTFIT_CATEGORIES:raise ValueError('服饰分类无效')
    name=' '.join(str(b.get('name') or '').split())[:80]
    if not name:name=OUTFIT_CATEGORIES[category]+'造型'
    run_id=uid();folder=outfit_run_path(d,run_id);folder.mkdir(parents=True,exist_ok=False)
    source=folder/'source.png';shutil.copy2(src,source)
    st=dict(version=1,id=run_id,project_id=d.name,name=name,category=category,
        category_label=OUTFIT_CATEGORIES[category],stage='reference',created=time.strftime('%Y-%m-%d %H:%M'),
        base_master=rel(d,source),base_master_hash=digest(source),
        character_lock=(base.get('art') or {}).get('character_lock',''),
        art=dict(character_lock=(base.get('art') or {}).get('character_lock',''),requirement=DEFAULT,master_prompt=''),
        references=[],active_reference_id=None,brief='',reference_description='',prompt='',
        candidates=[],chosen=None,layers=[],canvas=None,parts={},assets=wardrobe.overlays(base.get('assets',{})),
        errors={},steps=dict(reference='active',prompt='pending',templates='pending',choose='pending',
                            split='pending',build='pending',publish='pending'),
        pack_id='outfit-'+run_id[:8],density=base.get('pack_density'))
    # Carry the actor's expression style across outfits. Re-evaluate the new hem.
    st['motion']={**base.get('motion',{}),'length':'auto'}
    st['softFace']=bool(base.get('softFace') or base.get('performance',{}).get('version')==1)
    st['breeze']=base.get('breeze',True)
    if category=='clothing' and b.get('useBase') and base.get('wardrobeBase'):
        guide=safe(d,base['wardrobeBase'])
        if not guide.is_file():raise ValueError('换装底稿缺失')
        shutil.copy2(guide,folder/'guide.png')
        st['guide']=rel(d,folder/'guide.png')
    save_outfit(d,run_id,st)
    return dict(ok=True,run_id=run_id,state=st)

def validated_directory(value,label,*,suffix=None,create=False,writable=False):
    raw=str(value or '').strip()
    if not raw:return ''
    path=Path(raw)
    if not path.is_absolute():raise ValueError(label+'必须是完整路径')
    if '..' in path.parts:raise ValueError(label+'不能包含上级目录跳转')
    current=Path(path.anchor)
    for part in path.parts[1:]:
        current=current/part
        if current.exists() and (current.is_symlink() or is_junction(current)):
            raise ValueError(label+'不能经过符号链接或联接目录')
    path=path.resolve(strict=False)
    if path==Path(path.anchor):raise ValueError(label+'不能指向磁盘根目录')
    if suffix and path.name.lower()!=suffix.lower():raise ValueError(label+'目录名必须是 '+suffix)
    if path.exists() and (not path.is_dir() or path.is_symlink() or is_junction(path)):
        raise ValueError(label+'必须是普通文件夹，不能是文件或链接')
    if create:path.mkdir(parents=True,exist_ok=True)
    if writable:
        if not path.is_dir():raise ValueError(label+'文件夹不存在')
        probe=path/('.pet-studio-check-'+uid())
        fd=None;created=False
        try:
            fd=os.open(probe,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);created=True
            os.write(fd,b'ok')
        except OSError:raise ValueError(label+'文件夹不可写')
        finally:
            if fd is not None:os.close(fd)
            if created:probe.unlink(missing_ok=True)
    return str(path)

def choose_directory(kind,current=''):
    if kind not in ('install','split_output'):
        raise ValueError('未知目录类型')
    if os.name!='nt':
        raise ValueError('当前系统没有可用的 Windows 目录选择器')
    script=(
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d=New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$d.Description=$env:PET_STUDIO_PICKER_TITLE; "
        "$d.SelectedPath=$env:PET_STUDIO_PICKER_CURRENT; "
        "$d.ShowNewFolderButton=$true; "
        "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
        "{[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
        "[Console]::WriteLine($d.SelectedPath)}; $d.Dispose()"
    )
    env=os.environ.copy()
    env['PET_STUDIO_PICKER_TITLE']={'install':'选择 Coopanion 的 figures 角色包目录',
                                   'split_output':'选择拆层结果输出目录'}[kind]
    env['PET_STUDIO_PICKER_CURRENT']=str(current or '')
    try:
        result=subprocess.run(
            # CREATE_NO_WINDOW already suppresses the console. -WindowStyle
            # Hidden also hides the first dialog when there is no console.
            ['powershell.exe','-NoProfile','-STA','-Command',script],
            capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=125,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError('目录选择已超时') from exc
    except OSError as exc:
        raise ValueError('无法启动 Windows 目录选择器') from exc
    if result.returncode:
        raise ValueError('Windows 目录选择器启动失败')
    return result.stdout.strip()

def project_catalog():
    file=PROJECTS/'catalog.json'
    if not file.is_file():return {'projects':{}}
    try:
        value=read(file)
        return value if isinstance(value,dict) and isinstance(value.get('projects'),dict) else {'projects':{}}
    except Exception:return {'projects':{}}

def save_project_catalog(catalog):
    write(PROJECTS/'catalog.json',catalog)

def project_listing():
    catalog=project_catalog()['projects'];rows=[]
    if not PROJECTS.is_dir():return rows
    for folder in PROJECTS.iterdir():
        if (not re.fullmatch('[a-f0-9]{8}',folder.name) or not folder.is_dir() or
            folder.is_symlink() or is_junction(folder) or not (folder/'state.json').is_file()):continue
        try:
            st=read(folder/'state.json')
            steps=st.get('steps') or {}
            stage='未开始'
            for key,label in (('install','已安装'),('build','已打包'),('expr','表情完成'),
                              ('split','已拆层'),('master','已选母版'),('polish','已补提示词'),('upload','已上传角色')):
                if steps.get(key) in ('done','partial'):
                    stage=label;break
            row=catalog.get(folder.name,{})
            if not st.get('input') and not st.get('master_chosen'):continue
            rows.append(dict(id=folder.name,name=str(row.get('name') or st.get('project_name') or st.get('pack_name') or '未命名 · '+folder.name)[:80],
                mode=row.get('mode','pro'),tier=row.get('tier','base'),pinned=bool(row.get('pinned')),stamp=(folder/'state.json').stat().st_mtime_ns,
                stage=stage,updatedAt=time.strftime('%Y-%m-%d %H:%M',time.localtime((folder/'state.json').stat().st_mtime)),
                archived=bool(row.get('archived',False))))
        except Exception:continue
    rows.sort(key=lambda x:x['updatedAt'],reverse=True)
    return rows


def apply_network(cfg=None):
    cfg = cfg or config.load()
    llm.set_proxy((cfg.get('network') or {}).get('proxy_url') or '')
def problem(e):
    msg=str(e)
    return re.sub(r'(https?://\S+|sk-[\w-]+|Bearer\s+\S+)','[已隐去]',msg)[:220] or type(e).__name__
def running(d,kind):
    j=jobs.get((d,kind));return j and j.status=='running'
def idle(d):
    if any(running(d,k) for k in ('auto','wardrobe-base','expr','split','polish','redraw','extra-action-generate')):raise ValueError('请等待项目当前任务完成')
class Job:
    def __init__(self,d,kind):
        self.d,self.kind=d,kind
        self.start=time.monotonic()
        self.end=None
        self.message='已开始'
        self.progress=0
        self.trace=[]
        self.cards={}
        self.cancel=set()
        self.status='running'
        self.error=''
        self.lock=threading.RLock()
    def update(self,p,m):
        with self.lock:self.progress=max(self.progress,p);self.message=m
    def snap(self):
        with self.lock:
            return dict(status=self.status,progress=self.progress,message=self.message,error=self.error,
                        elapsed=round((self.end or time.monotonic())-self.start,1),trace=self.trace[:],cards=[x.copy() for x in self.cards.values()])
    def run(self,fn,b,persist=True):
        try:
            note=fn(self,self.d,b)
            if '*' in self.cancel:
                self.update(self.progress,'已停止')
                state='cancelled'
            else:
                self.update(1,note or '完成')
                state='done'
        except split.SplitCancelled as e:
            self.error=problem(e);state='cancelled'
        except Exception as e:
            self.error=problem(e);state='error'
        self.status=state;self.end=time.monotonic()
        if persist:
            with locks[self.d]:
                mutate(self.d,lambda st:st.setdefault('jobs',{}).update({self.kind:self.snap()}))

def spawn(d,kind,fn,b):
    with locks[d]:
        idle(d)
        if running(d,kind) or kind=='auto' and any(key[0]==d and obj.status=='running' for key,obj in list(jobs.items())):raise ValueError('任务已在运行')
        with job_guard:
            if any(obj.status=='running' for obj in jobs.values()):
                raise ValueError('另一个工程正在执行任务，请等待它结束后再启动。为避免拆层峰值叠加，工坊一次只运行一个生成或拆层任务。')
            issue=resource_guard.admission_error(resource_guard.memory_status())
            if issue:raise ValueError(issue)
            if kind=='auto':
                mutate(d,lambda st:st.setdefault('jobs',{}).update(auto={'status':'running','progress':0}))
            job=Job(d,kind);jobs[d,kind]=job
            threading.Thread(target=job.run,args=(fn,b),daemon=True).start()
            return dict(ok=True,job=kind)

def spawn_outfit(d,run_id,stage,fn,b):
    kind=outfit_job_key(run_id,stage)
    with locks[d]:
        folder,st=outfit_run(d,run_id)
        if any(key[0]==d and key[1].startswith(f'outfit:{run_id}:') and job.status=='running'
               for key,job in list(jobs.items())):
            raise ValueError('这份服饰正在处理，请等当前步骤完成或先停止')
        with job_guard:
            if any(obj.status=='running' for obj in jobs.values()):
                raise ValueError('另一个工程正在执行任务，请等待它结束后再启动。为避免拆层峰值叠加，工坊一次只运行一个生成或拆层任务。')
            issue=resource_guard.admission_error(resource_guard.memory_status())
            if issue:raise ValueError(issue)
            labels={'prompt':('writing_prompt','prompt'),'templates':('generating_templates','templates'),
                    'split':('splitting','split'),'build':('building','build')}
            next_stage,step=labels[stage]
            st['stage']=next_stage;st.setdefault('steps',{})[step]='active'
            st['task_owner']=SERVER_INSTANCE;st['task_started']=time.time()
            save_outfit(d,run_id,st)
            job=Job(d,kind);jobs[d,kind]=job
        def work(task,directory,payload):
            try:return fn(task,directory,payload)
            except split.SplitCancelled as exc:
                try:
                    _,current=outfit_run(directory,run_id)
                    current.setdefault('errors',{}).pop(stage,None)
                    current.setdefault('steps',{})[step]='cancelled'
                    current['stage']={'prompt':'reference_ready','templates':'prompt_ready',
                                      'split':'chosen','build':'split_ready'}[stage]
                    current.pop('task_owner',None);current.pop('task_started',None)
                    save_outfit(directory,run_id,current)
                except Exception:pass
                raise
            except Exception as exc:
                try:
                    _,current=outfit_run(directory,run_id)
                    current.setdefault('errors',{})[stage]=problem(exc)
                    current.setdefault('steps',{})[step]='error'
                    current['stage']={'prompt':'reference_ready','templates':'prompt_ready',
                                      'split':'chosen','build':'split_ready'}[stage]
                    current.pop('task_owner',None);current.pop('task_started',None)
                    save_outfit(directory,run_id,current)
                except Exception:pass
                raise
            finally:
                try:
                    _,current=outfit_run(directory,run_id)
                    if current.get('task_owner')==SERVER_INSTANCE:
                        current.pop('task_owner',None);current.pop('task_started',None)
                        save_outfit(directory,run_id,current)
                except Exception:pass
        threading.Thread(target=job.run,args=(work,{'run_id':run_id,**b},False),daemon=True).start()
        return dict(ok=True,run_id=run_id,job=stage)

def reference_for_model(d,st):
    source=safe(d,st['input'])
    if not st.get('keyed'):return source
    dst=d/'reference-white.png'
    if not dst.exists():
        tmp=d/(uid()+'.png')
        tmp.write_bytes(fidelity.model_png(source))
        tmp.replace(dst)
    return dst

def polish(j,d,b):
    st=load(d)
    req=b.get('requirement','').strip() or DEFAULT
    j.update(.12,'视觉模型正在识别细节')
    c=provider('vision')
    observed=llm.vision_chat(c['base_url'],c['api_key'],c['model'],
        "请识别这张角色参考图并严格分成两个区块输出。\n"
        "角色固定外观：只列图片中能确认的长期外形，包括头发、头饰、脸、眼睛、衣服、配色、花纹、鞋袜、尾巴等。按画面左右写清刘海遮挡哪只眼、发饰主体和垂带、袖口、领口、衣裙的叠穿顺序、每层边缘、纹饰图案及数量、左右不对称的位置。保护原有遮挡，不能假设眼睛都露出。明确区分‘有’‘没有’和‘看不清’，不要把清单示例、猜测、动作线条或头发误写成尾巴。\n"
        "临时动作与道具线索：只列图片中当前姿势、表情、手势、手上拿着或正在使用的物品、食物饮料和动作。若看起来像喝豆奶、拿玩偶等习惯，只作为待用户确认的特色动作建议，不得写进固定外观。没有明显线索则写“无”。\n"
        "不要把临时道具写成衣服或角色固有配件。逐项描述颜色、形状、画面左右位置和数量。不确定写看不清，不虚构。用户补充要求只用于固定外观识别："+req,
        reference_for_model(d,st),timeout=c['timeout'],max_side=1536,detail='high')
    lock,habit_hint=split_reference_notes(observed)
    if not lock:lock=observed
    j.update(.66,'整理母版提示词')
    extra=''
    if config.ready('chat'):
        c=provider('chat')
        try:extra=llm.text_chat(c['base_url'],c['api_key'],c['model'],
            "把角色固定外观整理成可用于绘制母版的补充提示词，只输出一段。\n"
            "只整理角色固定外观，以及用户提出且不与固定站姿冲突的外观调整。把用户要求里的姿势、表情、习惯、手持物和正在进行的事视为单独特色动作，全部忽略，不写入母版提示词。母版必须是双手空着自然下垂的直立站姿；禁止把饮料、食物、玩偶或其他道具画进母版。不得改变角色固定外观。\n"
            +RULES+FACING+STANCE+'\n用户补充要求（只采纳外观内容）：\n'+req+'\n固定外观清单：\n'+lock,timeout=c['timeout'])
        except Exception:j.trace.append('对话调用失败，已使用内置模板')
    def finish(st):
        st['art']=dict(proportion=b.get('proportion',st.get('art',{}).get('proportion','chibi')),character_lock=lock,habit_prompt=habit_hint,habit_name='',master_prompt=(extra or RULES).replace(STANCE,'').strip()+'\n'+STANCE,requirement=req)
        st['steps']['polish']='done'
    mutate(d,finish)

def candidates(j,d,b):
    st=load(d);c=provider('image')
    prompt=master_prompt(st['art'])
    out=d/'master';out.mkdir(exist_ok=True)
    if (d/'pose_ref.png').is_file():
        prompt=('主参考图和外观补充图仅经过视觉识别，下面的文字已提取其中固定服饰、配色、发型和配件。'
                '不要重现任何上传图的动作、手持物互动或身体朝向；只根据文字设计外观，并严格采用统一母版站姿。\n'+prompt)
    cfg_master=config.load().get('master',{})
    n=max(1,min(8,int(b.get('count',cfg_master.get('candidates',3)))))
    workers=max(1,min(3,int(b.get('workers',cfg_master.get('workers',1)))))
    retries=max(0,min(2,int(b.get('retries',cfg_master.get('retries',1)))))
    attempts=1+retries
    size=b.get('size') or cfg_master.get('size') or '1024x1536'
    keys=[uid() for _ in range(n)]
    with j.lock:
        for i,key in enumerate(keys):j.cards[key]=dict(key=key,num=i+1,state='排队',trace=[])
    blocked=threading.Event()
    # 所有项目的图片请求共享一个闸门。即使用户同时打开多个项目，也不会
    # 把中转站瞬间打爆。workers 只负责本项目的任务调度。
    def one(key):
        card=j.cards[key]
        start=time.monotonic()
        pose_feedback=''
        pose_unresolved=False
        def cancelled():return '*' in j.cancel or key in j.cancel
        def report(label,s):card['trace'].append(f'{label} {s:.1f}s')
        try:
            for attempt in range(attempts):
                if cancelled():return
                card.update(state='生成中' if not attempt else '重试中',start=time.time())
                try:
                    attempt_prompt=prompt
                    if pose_feedback:
                        attempt_prompt+='\n站姿检查反馈：'+pose_feedback+'。请只修正姿势，双腿伸直并排，两只鞋侧向画面右侧且鞋跟在左，头部和胸口轻微朝右；保持固定外观不变。'
                    with image_gate:
                        if cancelled():return
                        if blocked.is_set():
                            card.update(state='已暂停',error='同批请求已被拒绝，未再提交。请先检查生图设置。')
                            return
                        try:
                            # Drawing from an action reference makes the image model
                            # preserve bent limbs and carried props despite pose text.
                            # Vision already extracted fixed appearance in polish(),
                            # so master generation uses that description without the image.
                            blobs=llm.gen_image(c['base_url'],c['api_key'],c['model'],attempt_prompt,image=None,size=size,timeout=c['timeout'],trace=report)
                        except llm.ApiError as exc:
                            if exc.status in (401,403,407,404,405,429):blocked.set()
                            raise
                    if cancelled():return
                    if not blobs:raise ValueError('模型未返回图片')
                    im=artwork.rgba(io.BytesIO(blobs[0]))
                    if not im.getbbox() or min(im.size)<128:raise ValueError('候选尺寸过小或为空')
                    f=out/f'cand-{key}.png'
                    im.save(f)
                    valid,stance_note=inspect_master_stance(f)
                    if valid is False:
                        pose_feedback=stance_note
                        if attempt+1<attempts:
                            card.update(state='站姿不合格，正在重画',stance=stance_note)
                            exc=ValueError('站姿检查未通过，已准备重画：'+stance_note)
                            exc.retry_safe=True
                            raise exc
                        pose_unresolved=True
                        card.update(state='站姿需人工检查',stance=stance_note)
                    if valid is None:report('站姿检查待人工核对',0)
                    def commit(st):
                        st.setdefault('master_candidates',[]).append(rel(d,f))
                        st.setdefault('timings',{})[rel(d,f)]=round(time.monotonic()-start,1)
                    mutate(d,commit)
                    card.update(state='站姿需人工检查' if pose_unresolved else '已完成',file=rel(d,f),stance_warning=pose_feedback if pose_unresolved else '')
                    return
                except Exception as e:
                    # Only anonymous preflight failures are safe to repeat.
                    if attempt+1>=attempts or not getattr(e,'retry_safe',False):raise
                    card.update(state='正在重新检查线路')
                    # Back off between attempts so a relay has time to recover.
                    delay=(1.5,4.0,8.0)[min(attempt,2)]
                    for _ in range(round(delay*10)):
                        if cancelled():return
                        time.sleep(.1)
        except Exception as e:card.update(state='失败',error=problem(e))
        finally:
            if cancelled() and 'file' not in card:card.update(state='已取消')
            card['seconds']=round(time.monotonic()-start,1)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i,fut in enumerate(as_completed([pool.submit(one,k) for k in keys]),1):
            fut.result();j.update(i/n,f'已结束 {i}/{n}，可先选图继续')
    good=sum('file' in c for c in j.cards.values())
    if not good:
        cause=next((c.get('error') for c in j.cards.values() if c['state']=='失败'),None)
        if cause:raise ValueError(cause)
    return '已生成 %d/%d 张，单张失败可补图'%(good,n)

def wardrobe_job(j,d,b):
    return wardrobe.make_reference(sys.modules[__name__],j,d,b)

def automatic_job(j,d,b):
    return automatic.run(sys.modules[__name__],j,d,b)

def do_split(j,d,b):
    st=load(d)
    if not st.get('chosen'):raise ValueError("先确认母版，或明确选择原图")
    c=config.load()['split'];src=master(d,st)
    if b.get('automatic')=='fine':
        c={**c,'resolution':max(768,int(c['resolution'])),'steps':max(16,int(c['steps']))}
    pars=dict(resolution=int(c['resolution']),steps=int(c['steps']),depth=int(c.get('depth',384)),use_lama=bool(c['lama']),quant=c['quant'])
    if pars['depth']!=-1 and not 64<=pars['depth']<=2048:raise ValueError('深度分辨率应为 64 至 2048，或 -1')
    if not (512<=pars['resolution']<=2048 and 1<=pars['steps']<=100):raise ValueError("拆层参数超出范围")
    node=ROOT.parent/'comfyui/ComfyUI-master/custom_nodes/ComfyUI-See-through/nodes.py'
    ver=(digest(node) if node.is_file() else 'remote')+digest(Path(split.__file__))+digest(Path(fidelity.__file__))
    modeldir=ROOT.parent/'comfyui/ComfyUI-master/models/SeeThrough'
    weights=[(f.name,f.stat().st_size,f.stat().st_mtime_ns) for f in modeldir.rglob('*.safetensors')] if modeldir.is_dir() else []
    key=hashlib.sha256((digest(src)+str(pars)+ver+str(sorted(weights))+c['comfy']).encode()).hexdigest()
    cache=d/'cache'/key
    hit=False
    if (cache/'current.json').is_file() and not b.get('force'):
        try:
            out=safe(cache,read(cache/'current.json')['dir']);m=read(out/'layers.json')
            hit=bool(m['layers']) and all((out/x['file']).is_file() and digest(out/x['file'])==x['hash'] for x in m['layers'])
        except Exception:hit=False
    if not hit:
        out=cache/uid();out.mkdir(parents=True)
        m=split.split_master(c['comfy'],src,out,**pars,progress=j.update,
                             cancelled=lambda: '*' in j.cancel,
                             output_dir=Path(c['output_dir']) if c.get('output_dir') else None)
        if not any(x['name']=='face' for x in m['layers']):raise ValueError('缺少脸部，未覆盖上次拆层')
        for x in m['layers']:
            with Image.open(out/x['file']) as im:im.verify()
            x['hash']=digest(out/x['file'])
        write(out/'layers.json',m)
        write(cache/'current.json',dict(dir=out.name))
    def finish(cur):
        if cur.get('splitKey')==key and hit and cur.get('layers'):return
        snapshot(d,cur,'拆层前');invalidate(cur,4)
        layers=[{**x,'file':rel(d,out/x['file'])} for x in m['layers']]
        cur.update(canvas=m['canvas'],layers=layers,splitKey=key,parts={});cur['steps']['split']='done'
        restored=fidelity.restore(d,cur,src,d/'artwork'/uid(),upscale=True)
        if restored:cur.update(restored)
    mutate(d,finish)
    current=load(d)
    skipped=len(fidelity.rejected(d,current))
    result=('已复用缓存' if hit else '拆层完成')+f" · {len(current['layers'])-skipped} 个部件，隔离 {skipped} 层"
    if not load(d).get('preview'):
        try:
            def inspect(cur):
                _,cur['preview']=build(d,cur,{})
            mutate(d,inspect)
        except Exception as exc:
            return result+'。已保存图层，请在部件台检查 '+problem(exc)
    return result


def packid(value):
    if not re.fullmatch('[a-z0-9][a-z0-9-]{0,31}',value) or value in ('coo','kitten','whale','charming-q'):
        raise ValueError('请使用 1–32 位小写字母、数字、连字符，首位不能是连字符，避开内置名称')
    if re.fullmatch(r'con|prn|aux|nul|com[1-9]|lpt[1-9]',value):
        raise ValueError('这个 ID 是 Windows 保留的文件名，请换一个')
    return value

def verify(pack):
    model=read(pack/'model.json'); manifest=read(pack/'figure.json')
    names=set()
    for word in manifest['vocab']:
        for alias in [word['id'],*[v for ns in word['names'].values() for v in ns]]:
            if alias in names:raise ValueError("重复动作别名 "+alias)
            names.add(alias)
    files=[pack/manifest['thumb'],pack/'figure.js',*[pack/o['thumb'] for a in manifest['axes'] for o in a['options'] if 'thumb' in o]]
    by={p['id']:p for p in model['parts']}
    if len(by)!=len(model['parts']):raise ValueError('部件 ID 重复')
    files += [pack/'tex'/(x['tex']+'.png') for x in by.values()]
    if any(not f.is_file() for f in files):raise ValueError("包内资源不完整")
    for f in files:
        if f.suffix=='.png':
            with Image.open(f) as im:im.verify()
    if not all(k in by for k in ('face','leg_l','leg_r')):raise ValueError('请先补齐脸和两条腿')
    for key in ('ear_l','ear_r'):
        if key in by and by[key]['z']>=by['face']['z']:raise ValueError('普通耳朵应在脸层后方')
    a,b=by['leg_l']['box'],by['leg_r']['box']
    first,second=sorted((a,b),key=lambda box:box[0])
    if (first[0]+first[2]>second[0] or a[1:]!=b[1:] or
            (model.get('legMode')!='both' and digest(pack/'tex/leg_l.png')!=digest(pack/'tex/leg_r.png'))):
        raise ValueError("双腿未对齐或相互重叠")
    for key in ('face','leg_l','leg_r'):
        with Image.open(pack/'tex'/(by[key]['tex']+'.png')) as im:
            if not im.convert('RGBA').getchannel('A').getbbox():
                raise ValueError('脸或腿部贴图为空，请重新提取')
    if abs((a[0]+a[2]/2)-(b[0]+b[2]/2)) < max(1.0, min(a[2], b[2])*.18):
        raise ValueError("双腿间距过小，可能仍然重叠")
    return by

def export_rendered_pack(root,preview,b):
    key=preview.get('key') if preview else None
    if not key or b.get('key')!=key or not re.fullmatch('[a-f0-9]{16}',key):
        raise ValueError('角色预览已变化，请重新合成')
    pack=root/'renders'/key/'pack'
    if pack.resolve()!=root.resolve()/'renders'/key/'pack':
        raise ValueError('预览目录已变化，请重新合成')
    pack_id=packid(preview['pack_id'])
    preflight.require_ready(pack,verify(pack),preview,b,VERSION)
    return pack_id,workspace.figure_zip(pack,pack_id)

def export_pack(d,st,b):
    prev=st.get('preview')
    if not prev:raise ValueError('请先合成并检查角色预览')
    return export_rendered_pack(d,prev,b)

def export_outfit_pack(d,run_id,st,b):
    prev=st.get('preview')
    if not prev:raise ValueError('请先绑骨并检查服饰预览')
    folder=outfit_run_path(d,run_id)
    if st.get('id')!=run_id or st.get('project_id')!=d.name or st.get('preview_folder')!=rel(d,folder/'renders'/prev['key']):
        raise ValueError('预览与这套造型不匹配，请重新绑骨')
    return export_rendered_pack(folder,prev,b)

def build(d,st,b,render_root=None):
    if not st.get('layers'):raise ValueError("请先完成拆层")
    name=packid(b.get('pack_id') or st.get('pack_id') or 'pet-'+d.name)
    label=b.get('name') or st.get('pack_name') or name
    den=min(6,max(1,float(b.get('density') or config.load()['pack']['density'])))
    render_base=safe(d,Path(render_root) if render_root else Path('renders'))
    folder=render_base/uid()
    pack=folder/'pack'
    meta=artwork.prepare(d,st,folder/'edit',master(d,st))
    meta['studioVersion']=VERSION
    meta['assets']=[{**a,'path':safe(d,a['path'])} for group in st.get('assets',{}).values() for a in group]
    custom_actions=[]
    for action in st.get('extra_actions',[]):
        aid=str(action.get('id') or '')
        asset_id='action_'+aid
        if action.get('status')!='approved' or not re.fullmatch(r'[a-f0-9]{16}',aid):continue
        action_path=safe(d,action.get('path') or '')
        if not action_path.is_file():raise ValueError('找不到已确认的特色动作图片，请移除或重新生成该动作')
        meta['assets'].append({'id':asset_id,'path':action_path,'custom_pose':True})
        custom_actions.append({**action,'asset_id':asset_id})
    meta['custom_actions']=custom_actions
    # Action controls are needed for both the original project and an outfit
    # render.  A separate render root must not silently drop drink actions.
    if st.get('performance'):
        performance.prepare(st,meta,digest(master(d,st)),lambda path:safe(d,path))
    if not any(a['id']=='love' for a in meta['assets']):
        dest=folder/'edit'/'heart.png';ex.heart().save(dest)
        for side in 'lr':meta['assets'].append(dict(id='love',target='iris_'+side,path=dest,expand=[1.48,1.02]))
    summary=assemble.build_pack(layers_meta=meta,layers_dir=d,out_dir=pack,pack_id=name,name_zh=label,name_en=name,density=den,template_js=TEMPLATE)
    model=read(pack/'model.json')
    performance.attach(model,meta,pack,den)
    if st.get('softFace'):model['softFace']=True
    model['legMode']=meta['legReview']['mode']
    model['motion']=wardrobe.profile(model,st,meta['legReview'],pack)
    model['motion']['breeze']=st.get('breeze',True)
    ex.restore_small_mouth(pack,model,st)
    ex.stamp_lips(pack,model,meta['assets'])
    ex.tear_tracks(pack,model)
    approach=performance.bind_bridges(st,model,meta,pack,den,lambda p:safe(d,p))
    model['poseEyes']=pose_review.prepare(pack,model,meta['assets'],model['motion'].get('poseEyes',True))
    if 'seated' in meta.get('actingParts',{}) and model['motion'].get('poseEyes',True):
        model['poseEyes']=True
    pose_paths={a['id']:a['path'] for a in meta['assets'] if a['id'] in ex.FULL_POSES and not a.get('target')}
    pose_checks=pose_review.compare(master(d,st),pose_paths) if pose_paths else {}
    notes=[]
    for key,codes in pose_checks.items():
        if 'palette' in codes:notes.append(ex.LABELS[key]+'的配色和母版差异较大，请对照发色、发饰和衣服。')
        if 'upright' in codes:notes.append('睡姿偏竖直，请核对是否真的趴下，手脚有没有被截断。')
    model['talkMix']=(pack/'tex/mouth@mix.png').exists()
    write(pack/'model.json',model)
    by=verify(pack)
    warn=summary['warnings']
    if model.get('restoredMouth'):notes.append('嘴部原图很小，已在原位置补上短唇线。')
    warn.extend(notes)
    legs=meta['legReview']
    if legs.get('trimmed'):legs['cutImage']=rel(d,folder/'edit'/'skirt-cut.png')
    shoes_visible=any(l['name']=='footwear' for l in st['layers']) and st.get('parts',{}).get('footwear',{}).get('visible',True)
    legs['shoeMismatch']=bool(shoes_visible and legs.get('selected') in ('0','1') and int(legs['selected']) not in legs['shoeSides'])
    checks=preflight.assess(pack,by,meta['armReview'],legs)
    warn[:0]=[issue['message'] for issue in checks]
    hidden_iris={f"iris_{side}" for side in ('l','r') if f"irides-{side}" in meta.get('removed',[])}
    if any(k not in by and k not in hidden_iris for k in ('iris_l','iris_r')):warn.append("虹膜层不完整，请检查双眼")
    if st.get('legacy'):warn.append('旧项目已保留原图层及坐姿，建议重新生成表情')
    for k in ex.POSES:
        if k+'_pose' not in by:warn.append('未制作 '+ex.LABELS[k]+'，使用基础骨骼动作')
    for k in st.get('errors',{}):warn.append(ex.LABELS.get(k,k)+' 需检查，请查看素材页')
    preview=dict(studioVersion=VERSION,transitions=approach,eyeWidth=model.get('eyeWidth'),motion=model['motion'],arms=meta['arms'],key=folder.name,warnings=warn,checks=checks,
                 poseChecks=pose_checks,poseNotes=notes,poseEyes=model['poseEyes'],
                 poseTextures={k:by[k+'_pose']['tex'] for k in ex.FULL_POSES if k+'_pose' in by},
                 legReview=legs,armReview=meta['armReview'],faceZ=by['face']['z'],removed=meta.get('removed',[]),parts=len(by),name=label,pack_id=name,density=den,
                 sides=[rel(d,f) for f in sorted((folder/'edit').glob('side*.png'))])
    comparison=folder/'edit'/'before.png'
    aligned=folder/'edit'/'aligned.png'
    preflight.compare_stance(pack,model,aligned)
    preview['aligned']=rel(d,aligned)
    try:
        if preflight.compare_layers(d,st,comparison):preview['before']=rel(d,comparison)
    except (ValueError, OSError, Image.DecompressionBombError):
        warn.append('原始图层对照图不可用，请检查原始文件')
    for layer in meta['layers']:
        if layer.get('repaired'):
            fixed={k:layer[k] for k in ('name','w','h','left','right','top','bottom')}
            fixed.update(file=rel(d,layer['_src']),repaired=True)
            preview.setdefault('repaired',{})[layer['name']]=fixed
    return pack,preview

def outfit_generate(j,d,b):
    st=load(d);c=provider('image');category=OUTFIT_CATEGORIES.get(str(b.get('category') or ''),'其他配件')
    prompt=' '.join(str(b.get('prompt') or '').split())[:2400]
    if not prompt:raise ValueError('请先填写服饰或配件要求')
    ref_ids=[str(x) for x in (b.get('reference_ids') or []) if str(x)]
    if len(ref_ids)>1:raise ValueError('一次请选择一张主要风格参考图')
    refs={str(x.get('id')):x for x in st.get('outfit_references',[])}
    if any(x not in refs for x in ref_ids):raise ValueError('服饰参考图已变化，请重新选择')
    out=d/'outfit'/uid();out.mkdir(parents=True,exist_ok=True)
    source=master(d,st)
    same_style=bool(b.get('same_style',True)) and bool(ref_ids)
    if ref_ids:
        # 只上传一张图给中转站，左右拼图并在提示词中明确角色和风格参考的位置。
        combined=out/'references.png';llm.compose_reference(source,safe(d,refs[ref_ids[0]]['path']),combined);source=combined
        style='沿用右侧参考图的颜色、材质、花纹和装饰语言，与角色原有画风一致。' if same_style else '右侧图片仅供结构参考，不要继承它的颜色、材质、花纹或画风。'
    else:style='没有服饰参考图，依据文字要求设计并保持原角色画风。'
    layout='左侧是唯一角色参考，右侧是服饰参考。' if ref_ids else '图中是唯一角色参考，没有额外服饰参考。'
    lock=st.get('art',{}).get('character_lock','')
    reference_note=' '.join(str(b.get('reference_note') or '').split())[:500]
    full=(f'{layout}生成一张角色服饰变体预览，目标类别为{category}。'
          f'严格保留角色的脸、发型、头饰、耳朵、尾巴、身体比例、双腿长度和鞋子位置，不新增人物，不删掉原有设定。'
          f'{style}只改变指定的服装或配件，边缘清楚，方便后续拆成独立透明图层。{prompt}'
          +(f'参考细节说明：{reference_note}' if reference_note else '')+(f'\n角色原有细节：{lock}' if lock else ''))
    j.update(.12,'准备角色与服饰参考图')
    with image_gate:
        blobs=llm.gen_image(c['base_url'],c['api_key'],c['model'],full,image=source,size='1024x1536',timeout=c['timeout'],trace=lambda label,sec:j.trace.append(f'{label} {sec:.1f}s'))
    if not blobs:raise ValueError('模型未返回服饰图片')
    im=artwork.rgba(io.BytesIO(blobs[0]))
    if not im.getbbox() or min(im.size)<128:raise ValueError('服饰图片为空或尺寸过小')
    result=out/'result.png';im.save(result)
    item=dict(id=uid(),path=rel(d,result),category=str(b.get('category') or ''),category_label=category,prompt=prompt,reference_ids=ref_ids,same_style=same_style,created=time.strftime('%Y-%m-%d %H:%M'))
    mutate(d,lambda cur:cur.setdefault('outfit_results',[]).insert(0,item))
    return '服饰变体生成完成'

def outfit_prompt_job(j,d,b):
    run_id=b['run_id'];folder,st=outfit_run(d,run_id)
    brief=' '.join(str(b.get('brief',st.get('brief',''))).split())[:1600]
    if not brief:raise ValueError('先写清楚要制作的服饰或配件')
    reference_id=str(b.get('reference_id') or st.get('active_reference_id') or '')
    refs={str(x.get('id')):x for x in st.get('references',[])}
    character=safe(d,st['base_master'])
    if not character.is_file():raise ValueError('原角色参考图已丢失')
    category=OUTFIT_CATEGORIES.get(st.get('category'),'其他配件')
    chat=provider('chat')
    detail='没有额外服饰参考图，完全依据用户的文字要求设计。'
    if reference_id:
        if reference_id not in refs:raise ValueError('服饰参考图已变化，请重新上传')
        reference=safe(d,refs[reference_id]['path'])
        if not reference.is_file():raise ValueError('服饰参考图文件已丢失，请重新上传')
        paired=folder/'prompt-reference.png'
        llm.compose_reference(character,reference,paired)
        vision=provider('vision')
        j.update(.12,'视觉模型正在查看角色和服饰参考图')
        detail=llm.vision_chat(vision['base_url'],vision['api_key'],vision['model'],
            '左边是原角色，右边是服饰参考图。只描述右边服饰的可见类别、颜色、形状、材质、花纹、结构和装饰位置。不要猜看不清的内容，不要描述人物身份。',
            paired,timeout=vision['timeout'],max_side=1600,detail='high')
        if not detail:raise ValueError('没有识别到服饰参考图内容')
    j.update(.62,'对话模型正在整理可编辑的生成提示词')
    instruction=(
        '请把用户的口语要求整理成一段可直接交给生图模型的中文提示词。'
        '只改用户指定的服装或配件类别，不改变角色脸、发型、发饰、耳朵、尾巴、体型、双腿长度、站姿和画风。'
        '让服饰结构清楚、轮廓完整，方便后续拆成图层。角色头部和躯干保持轻微朝画面右侧转约15度，脸不能正对镜头，也不能变成纯侧脸；鼻尖略偏右，画面左侧远眼略窄，肩线轻微不对称。保持空手自然站姿，纯白或透明背景，不加文字和额外人物。'
        '有参考图时继承参考图的颜色、材质、花纹和装饰风格，没有参考图时完全依据用户文字设计。输出最终提示词本身，不要解释。\n'
        f'配件类别：{category}\n用户要求：{brief}\n参考图观察：{detail}\n角色原有细节：{st.get("character_lock","")}'
    )
    prompt=llm.text_chat(chat['base_url'],chat['api_key'],chat['model'],instruction,timeout=chat['timeout'])
    prompt='\n'.join(x.strip() for x in str(prompt or '').splitlines() if x.strip())[:5000]
    if not prompt:raise ValueError('模型没有整理出有效提示词')
    st.update(brief=brief,active_reference_id=reference_id,reference_description=detail,prompt=prompt,
              stage='prompt_ready')
    st.setdefault('steps',{}).update(prompt='done',templates='pending',choose='pending',split='pending',build='pending',publish='pending')
    save_outfit(d,run_id,st)
    return '提示词已整理，可检查并修改后生成模板'

def outfit_templates_job(j,d,b):
    run_id=b['run_id'];folder,st=outfit_run(d,run_id)
    prompt=' '.join(str(b.get('prompt',st.get('prompt',''))).split())[:5000]
    if not prompt:raise ValueError('先生成或填写服饰提示词')
    reference_id=str(b.get('reference_id') or st.get('active_reference_id') or '')
    refs={str(x.get('id')):x for x in st.get('references',[])}
    source=safe(d,st['base_master'])
    if not source.is_file():raise ValueError('角色参考图已丢失')
    count=max(1,min(6,int(b.get('count',3))))
    out=folder/'templates';out.mkdir(parents=True,exist_ok=True)
    paired=source
    guide_text=''
    if st.get('guide'):
        combined=out/(uid()+'-body.png')
        llm.compose_reference(source,safe(d,st['guide']),combined)
        paired=source=combined
        guide_text='角色参考区有两幅画，从左到右是原角色、运动服站姿底稿。第二幅只用于补足手脚和位置，不继承运动服。只输出一个完整角色。'
    if reference_id:
        if reference_id not in refs:raise ValueError('服饰参考图已变化，请重新上传')
        reference=safe(d,refs[reference_id]['path'])
        if not reference.is_file():raise ValueError('服饰参考图文件已丢失，请重新上传')
        paired=out/(uid()+'-reference.png');llm.compose_reference(source,reference,paired)
    image_provider=provider('image')
    keys=[uid() for _ in range(count)]
    with j.lock:
        for i,key in enumerate(keys):j.cards[key]=dict(key=key,num=i+1,state='排队',trace=[])
    results=[];errors=[]
    for i,key in enumerate(keys):
        card=j.cards[key]
        if '*' in j.cancel:card.update(state='已取消');continue
        card.update(state='生成中',start=time.time())
        j.update(i/count,f'正在生成服饰模板 {i+1}/{count}')
        try:
            def trace(label,seconds):card['trace'].append(f'{label} {seconds:.1f}s')
            with image_gate:
                if '*' in j.cancel:card.update(state='已取消');continue
                blobs=llm.gen_image(image_provider['base_url'],image_provider['api_key'],image_provider['model'],
                    (('从左到右依次是原角色、运动服站姿底稿和服饰参考图。' if st.get('guide') else '左侧是角色原始形象，右侧是服饰参考图。') if reference_id else '图中是角色原始形象。')+
                    guide_text+'仅按提示词更换目标服饰，不增加人物。\n'+prompt+'\n'+TOES+'若有宽檐帽，帽檐在脸朝向的右前方上翘，不能压住眼睛。',
                    image=paired,size='1024x1536',timeout=image_provider['timeout'],trace=trace)
            if '*' in j.cancel:card.update(state='已取消');continue
            if not blobs:raise ValueError('模型未返回图片')
            im=artwork.rgba(io.BytesIO(blobs[0]))
            if not im.getbbox() or min(im.size)<128:raise ValueError('模板为空或尺寸过小')
            path=out/(key+'.png');im.save(path)
            row=dict(key=key,path=rel(d,path),number=i+1,created=time.strftime('%Y-%m-%d %H:%M'))
            results.append(row);card.update(state='已完成',file=row['path'])
        except Exception as exc:
            errors.append(problem(exc));card.update(state='失败',error=problem(exc))
        finally:card['seconds']=round(time.time()-card.get('start',time.time()),1)
        j.update((i+1)/count,f'已处理 {i+1}/{count}')
    _,st=outfit_run(d,run_id)
    existing=st.get('candidates',[])
    st['candidates']=results+existing
    if results:
        st.update(prompt=prompt,stage='templates_ready')
        st.setdefault('steps',{}).update(templates='done',choose='active',split='pending',build='pending',publish='pending')
        st.pop('chosen',None);st.pop('layers',None);st.pop('preview',None)
    save_outfit(d,run_id,st)
    if not results and errors:raise ValueError('服饰模板生成失败，请检查任务记录后重试')
    return f'已生成 {len(results)}/{count} 张服饰模板'

def outfit_split_job(j,d,b):
    run_id=b['run_id'];folder,st=outfit_run(d,run_id)
    chosen=st.get('chosen') or {}
    src=safe(d,chosen.get('path',''))
    if not src.is_file():raise ValueError('先选定一张服饰模板')
    c=config.load()['split']
    pars=dict(resolution=int(c['resolution']),steps=int(c['steps']),depth=int(c.get('depth',384)),use_lama=bool(c['lama']),quant=c['quant'])
    if pars['depth']!=-1 and not 64<=pars['depth']<=2048:raise ValueError('深度分辨率应为 64 至 2048，或 -1')
    if not (512<=pars['resolution']<=2048 and 1<=pars['steps']<=100):raise ValueError('拆层参数超出范围')
    out=folder/'splits'/uid();out.mkdir(parents=True,exist_ok=False)
    j.update(.08,'正在把整张服饰模板拆成角色部件')
    meta=split.split_master(c['comfy'],src,out,**pars,progress=j.update,
                            cancelled=lambda: '*' in j.cancel,
                            output_dir=Path(c['output_dir']) if c.get('output_dir') else None)
    layers=meta.get('layers') or []
    names={str(x.get('name')) for x in layers}
    if 'face' not in names:raise ValueError('拆层结果缺少角色脸，不能继续绑骨')
    st.update(input=st['base_master'],master_chosen=chosen['path'],
        canvas=meta['canvas'],layers=[{**x,'file':rel(d,out/x['file'])} for x in layers],
        parts={},legs={},poses={},armOrder='auto',split_path=rel(d,out),stage='split_ready')
    restored=fidelity.restore(d,st,src,folder/'artwork'/uid(),upscale=True)
    if restored:st.update(restored)
    st['validation']=outfit_missing_layers(st)
    st.setdefault('steps',{}).update(split='done',build='active',publish='pending')
    st.pop('preview',None)
    save_outfit(d,run_id,st)
    return '拆层完成，可检查并修正部件后生成骨骼预览'

def outfit_preview_job(j,d,b):
    run_id=b['run_id'];folder,st=outfit_run(d,run_id)
    if not st.get('layers'):raise ValueError('先完成服饰模板拆层')
    missing=outfit_missing_layers(st)
    if missing:raise ValueError('还不能绑骨打包：'+'；'.join(missing))
    pack_id=packid(' '.join(str(b.get('pack_id') or st.get('pack_id') or '').split()))
    name=' '.join(str(b.get('name') or st.get('name') or '服饰造型').split())[:80] or '服饰造型'
    st.update(pack_id=pack_id,name=name,master_chosen=st['chosen']['path'])
    st.setdefault('art',{})['master_prompt']=st.get('prompt','')
    if st.get('poseSource')!=digest(master(d,st)):
        st['assets']=wardrobe.overlays(st.get('assets',{}))
    if 'motion' in b:st['motion']=wardrobe.controls({**st.get('motion',{}),**b['motion']})
    if 'breeze' in b:st['breeze']=bool(b['breeze'])
    if b.get('generatePoses') is True:wardrobe.draw_poses(sys.modules[__name__],j,d,folder,st)
    if b.get('generateBridges') is True:performance.draw_bridges(sys.modules[__name__],j,d,folder,st)
    j.update(.86,'正在从拆分部件计算骨架和位置')
    pack,preview=build(d,st,{'pack_id':pack_id,'name':name,'density':b.get('density')},render_root=folder/'renders')
    if j.cancel:raise ValueError('预览已停止')
    st.get('errors',{}).pop('build',None)
    st['density']=preview['density']
    st['preview']=preview;st['preview_folder']=rel(d,pack.parent);st['stage']='built'
    st.setdefault('steps',{}).update(build='done',publish='active')
    save_outfit(d,run_id,st)
    return '骨骼预览已完成，可检查角色后打包或安装'

def publish_outfit(d,run_id,st,b):
    prev=st.get('preview')
    if not prev or b.get('key')!=prev.get('key'):raise ValueError('服饰包已变化，请重新生成预览')
    name=packid(prev['pack_id']);src=safe(d,Path(st.get('preview_folder') or '')/'pack')
    preflight.require_ready(src,verify(src),prev,b,VERSION)
    install=bool(b.get('install'));roots=[PACKS]
    if install:
        root=Path(config.load()['install']['target'])
        if not root.is_absolute() or root.name.lower()!='figures':raise ValueError('安装目标须为 figures 形象目录')
        roots.append(root)
    with guard:
        targets=[]
        for root in roots:
            root.mkdir(parents=True,exist_ok=True);dest=root/name
            for child in root.iterdir():
                if not child.is_dir() or child.is_symlink() or is_junction(child):continue
                f=child/'figure.json'
                if f.is_file() and child!=dest:
                    try:other=read(f).get('id')
                    except Exception:continue
                    if other==name:raise ValueError('已有相同 ID 的形象 '+child.name+'，请修改这个服饰包的 ID')
            if dest.exists():
                if dest.is_symlink() or is_junction(dest) or not (dest/'figure.json').is_file() or read(dest/'figure.json').get('id')!=name:
                    raise ValueError('目标不是同一个服饰包，请换一个 ID')
                if not b.get('replace'):return dict(ok=False,confirm=True,error='已有同名服饰包，将备份后替换 '+str(dest))
            targets.append(dest)
        swaps=[]
        try:
            for dest in targets:
                archive=dest.parent.parent/('figures-archive' if dest.parent!=PACKS else 'packs-archive')
                archive.mkdir(exist_ok=True);stage=archive/('prepare-'+uid())
                shutil.copytree(src,stage,ignore=shutil.ignore_patterns('_preview.png'));verify(stage)
                old=archive/(name+'-'+uid()) if dest.exists() else None
                if old:dest.rename(old)
                swaps.append((dest,old,stage));stage.rename(dest)
        except Exception:
            for dest,old,stage in reversed(swaps):
                if dest.exists():dest.rename(stage)
                if old:old.rename(dest)
            raise
    st['stage']='published';st.setdefault('steps',{})['publish']='done'
    st['published_to']=[str(x) for x in targets]
    save_outfit(d,run_id,st)
    return dict(ok=True,target=str(targets[-1]),backups=[str(old) for _,old,_ in swaps if old])

def action_fields(b, *, prompt_required=True):
    name=' '.join(str(b.get('name') or '').split())[:80]
    prompt=' '.join(str(b.get('prompt') or '').split())[:2400]
    trigger=str(b.get('trigger') or 'manual')
    chance=max(1,min(100,int(b.get('chance') or 18)))
    if not name:raise ValueError('请填写特色动作名称')
    if prompt_required and not prompt:raise ValueError('请填写特色动作描述')
    if trigger not in {'random_idle','click','mood','manual'}:raise ValueError('特色动作触发方式无效')
    return dict(name=name,prompt=prompt,trigger=trigger,chance=chance)

def extra_action_generate(j,d,b):
    st=load(d)
    fields=action_fields(b)
    c=provider('image')
    lock=st.get('art',{}).get('character_lock','')
    full=extra_action_prompt(fields['name'],fields['prompt'],lock)
    j.update(.12,'准备角色形象和特色动作要求')
    with image_gate:
        if j.cancel:return '已停止动作生成'
        im=ex.generate(c,full,master(d,st))
    if j.cancel:return '已停止动作生成'
    save_action_image(d,fields,im)
    return '特色动作预览已生成并保存'

def save_action_image(d,fields,im):
    if not im.getbbox() or min(im.size)<128:raise ValueError('特色动作图片为空或尺寸过小')
    alpha=np.asarray(im.getchannel('A'))>60
    ys,xs=np.nonzero(alpha)
    if len(xs)<1200:raise ValueError('特色动作主体太少，可能只画出了道具，请重试')
    if xs.min()<3 or ys.min()<3 or xs.max()>=im.width-3 or ys.max()>=im.height-3:
        raise ValueError('特色动作贴边或被裁切，请重新生成')
    if alpha.mean()<.055:raise ValueError('特色动作主体过于稀疏，请检查是否画出了完整角色')
    out=d/'artwork'/'extra-actions'/uid();out.mkdir(parents=True,exist_ok=True)
    image_path=out/'preview.png';im.save(image_path)
    action=dict(id=uid(),**fields,path=rel(d,image_path),status='preview',created=time.strftime('%Y-%m-%d %H:%M'))
    mutate(d,lambda cur:cur.setdefault('extra_actions',[]).insert(0,action))
    return action

def extra_action_approve(d,action_id):
    if not re.fullmatch(r'[a-f0-9]{16}',str(action_id or '')):raise ValueError('特色动作编号无效')
    def approve(cur):
        action=next((a for a in cur.get('extra_actions',[]) if a.get('id')==action_id),None)
        if not action:raise ValueError('特色动作不存在')
        path=safe(d,action.get('path') or '')
        if not path.is_file():raise ValueError('找不到特色动作图，请重新生成')
        action['status']='approved'
        action['asset_id']='action_'+action_id
        invalidate(cur,6)
    mutate(d,approve)
    return dict(ok=True,asset_id='action_'+action_id)

def extra_action_prompt(name,prompt,lock=''):
    """Turn a casual action note into a readable, identity-preserving pose brief."""
    text=' '.join(str(prompt or '').split())[:2400]
    title=' '.join(str(name or '').split())[:80]
    base=(
        '以输入图片作为唯一角色身份与画风参考，绘制同一角色的一张全身特色动作差分图。'
        '保持原有头身比例、脸型、眼睛形状与颜色、发型、发饰、服装、配色、花纹、鞋袜和可见附属物。'
        '只改变完成动作所必需的姿势和手臂，不重设计角色，不换衣，不增删角色固有部件。'
        '动作读起来要一眼明白，手臂数量正常，手掌和手指简洁自然，与道具确实接触。'
        '道具尺寸符合角色比例，放置自然，不遮住眼睛、表情、头饰或服装标志细节。'
        '角色完整入画，保持参考图视角和线条上色方式，透明背景，无地面、场景、投影、文字、品牌和气泡。'
        '只画一个角色和动作需要的道具，不画动作分镜或第二姿势。')
    if any(k in (title+text) for k in ('豆奶','豆浆','牛奶','饮料','喝一口','吸管')):
        action=(
            '喝饮料的自然瞬间。角色双手捧住一盒小饮料，纸盒约为头部宽度的三分之一，'
            '吸管从盒顶伸出并自然碰到嘴边；手指简化但能看出在扶稳纸盒。'
            '纸盒位于胸口偏下，脸和眼睛完全露出。保持嘴部只轻微靠近吸管，避免夸张张嘴或闭眼。'
            '纸盒不印文字、商标或复杂图案。')
    else:
        action='按用户写的单一动作完成一帧，优先保证动作姿势、手和道具之间的关系清楚。'
    return (base+'\n动作名称：'+title+'\n动作要求：'+action+'\n用户补充：'+text+
            '\n固定外观参考：'+str(lock or '以输入角色图为准'))

def expressions(j,d,b):
    st=load(d)
    wanted=list(dict.fromkeys(e for e in b['items'] if e in ex.LABELS and e!='neutral'))
    if b.get('bridges') is True:
        snapshot_reason='补画过渡前'
        mutate(d,lambda cur:snapshot(d,cur,snapshot_reason))
        performance.draw_bridges(sys.modules[__name__],j,d,d,load(d))
        return '过渡已就绪，重新合成后试播'
    if not wanted:raise ValueError("请选择表情或姿势")
    extra=' '.join(str(b.get('extraPrompt') or '').split())[:1200]
    only_mouth=b.get('mode')=='mouth'
    ai=b.get('mode')!='deform'
    # Old local-only requests must stay offline. The pose checkbox explicitly opts in.
    poses=ex.FULL_POSES if ai or b.get('thinkingPose') is True else ex.POSES
    if extra and not any(e in poses for e in wanted):
        raise ValueError('额外动作或道具提示需要同时选择一个整图姿势')
    img=provider('image') if any(e in poses or (ai and e!='talk') for e in wanted) else None
    if not st.get('layers'):raise ValueError('请先完成拆层')
    # Standalone poses only use the master. A redraw must not depend on
    # assembling an old pose or on finding a complete set of facial layers.
    if any(e not in poses for e in wanted):
        j.update(.02,'校准当前部件')
        pack,_=build(d,st,{})
        by={p['id']:p for p in read(pack/'model.json')['parts'] if not p.get('hiddenByDefault')}
    lock=b.get('lock') or st.get('art',{}).get('character_lock','')
    wanted.sort(key=lambda k:0 if k=='sit' else (2 if k=='dizzy' else 1))
    mutate(d,lambda s:snapshot(d,s,'生成素材前'))
    fail=0
    for i,eid in enumerate(wanted):
        if '*' in j.cancel:return '已停止，保留已生成素材'
        j.update(.06+.9*i/len(wanted),f'{i+1}/{len(wanted)} · {ex.LABELS[eid]}')
        out=d/'artwork'/uid();out.mkdir(parents=True)
        try:
            if eid in poses:
                ref=master(d,st)
                sit=load(d).get('assets',{}).get('sit')
                if eid=='dizzy' and sit:ref=safe(d,sit[0]['path'])
                hand='left' if b.get('thinkingHand')=='left' else 'right'
                assets=ex.pose(img,eid,ref,lock,out,hand=hand,extra=extra)
            elif only_mouth and eid!='talk':
                assets=ex.mouth_only(img,pack,by,eid,out)
            elif ai and eid!='talk':
                assets=ex.facial(img,pack,by,eid,lock,out)
            else:assets=ex.local(pack,by,eid,out)
            def commit(cur):
                invalidate(cur)
                saved=cur.setdefault('assets',{})
                keep=[a for a in saved.get(eid,[]) if a.get('target')!='mouth'] if only_mouth and eid in ex.FACES and eid not in poses else []
                saved[eid]=keep+[{**a,'path':rel(d,a['path'])} for a in assets]
                cur.setdefault('errors',{}).pop(eid,None)
                if eid=='sit' and 'dizzy' in cur['assets'] and 'dizzy' not in wanted:
                    cur['errors']['dizzy']='坐姿已更新，请确认或重做摔晕'
            mutate(d,commit)
        except Exception as exc:
            fail+=1
            mutate(d,lambda cur:cur.setdefault('errors',{}).update({eid:problem(exc)}))
    mutate(d,lambda cur:cur['steps'].update(expr='partial' if cur.get('errors') else 'done'))
    if fail:raise ValueError(f'{fail} 项未通过，其他已保存。可在下方单独重试')
    return '素材生成完成'

def redraw(j,d,b):
    name=b['part'];st=load(d)
    corrected=st.get('preview',{}).get('repaired',{}).get(name)
    src=corrected or next(v for v in st['layers'] if v['name']==name)
    path=safe(d,src['file'] if corrected else st.get('parts',{}).get(name,{}).get('src') or src['file'])
    original=artwork.rgba(path)
    f=d/'artwork'/uid()/(name+'.png');f.parent.mkdir(parents=True)
    j.update(.1,'正在重画 '+name)
    im=ex.generate(provider('image'),b['instruction']+'\n仅重画参考图所示单个透明部件 '+name+'，不画脸、身体或背景，保持原构图。'+b.get('lock',''),path)
    ex.fit(im,original.size).save(f)
    def finish(cur):
        snapshot(d,cur,'重画部件前')
        if corrected:
            if not any(x['name']==name for x in cur['layers']):cur['layers'].append(dict(**src,custom=True))
            cur.setdefault('parts',{}).setdefault(name,{}).update(bounds=src)
        cur.setdefault('parts',{}).setdefault(name,{}).update(src=rel(d,f),redrawn=True)
        invalidate(cur,5 if name.startswith(('irides','eye','face','mouth')) else 6)
    mutate(d,finish)

def change(d,st,b,snapshot_history=True):
    if snapshot_history:snapshot(d,st,'编辑前')
    mode=b['op'];name=b.get('part','')
    if mode=='legs': 
        if str(b.get('side')) not in ('0','1','auto','match','custom','both'):raise ValueError('请选择有效的腿鞋来源')
        st['legs']={k:float(b[k]) for k in ('gap','dx','dy','scale')}
        st['legs']['side']=str(b['side'])
    elif mode=='arms':
        if b.get('order') not in ('auto','left','right','both'):raise ValueError('未知手臂顺序')
        st['armOrder']=b['order']
        for n in artwork.ARM_NAMES:
            st.get('parts',{}).get(n,{}).pop('z',None)
    elif mode=='motion':
        st['motion']=wardrobe.controls(b)
        st['breeze']=bool(b.get('breeze',True))
    elif mode=='pose':
        st.setdefault('poses',{})[b['pose']]={k:float(b[k]) for k in ('x','y','scale')}
    elif mode=='root':st['tailRoot']=b['point']
    elif mode=='restore':
        st['parts']={};st['legs']={};st.pop('tailRoot',None);st.pop('armOrder',None)
        st['layers']=[v for v in st['layers'] if not v.get('custom')]
    elif mode=='extract':
        if name not in (*assemble.MAP,'singleleg'):raise ValueError('未知部件')
        im=artwork.square(master(d,st),st['canvas'])
        mask=Image.open(io.BytesIO(base64.b64decode(b['mask'].split(',')[-1]))).convert('RGBA').getchannel('A')
        if im.size!=mask.size:raise ValueError('画布尺寸已变化')
        a=np.asarray(mask).copy()
        if b.get('white'):a[np.asarray(im)[:,:,:3].min(2)>246]=0
        obj,box=artwork.crop_mask(im,a)
        folder=d/'artwork'/uid();folder.mkdir(parents=True)
        l=artwork.layer(name,obj,box,folder);l['file']=rel(d,l.pop('_src'));l.pop('_name')
        if not any(x['name']==name for x in st['layers']):st['layers'].append(dict(**l,custom=True))
        st.setdefault('parts',{}).setdefault(name,{}).update(src=l['file'],redrawn=True,visible=True,bounds=l,eraseFrom=b.get('eraseFrom'))
        if name=='singleleg':st.setdefault('legs',{})['side']='custom'
    else:
        if name not in {v['name'] for v in st['layers']}|{'headwear'}:raise ValueError('部件不存在')
        part=st.setdefault('parts',{}).setdefault(name,{})
        if mode=='reset':part.clear()
        else:
            if 'binding' in b:
                if name not in artwork.ARM_NAMES or b['binding'] not in ('auto','arm','cloth'):
                    raise ValueError('请选择有效的手臂绑定方式')
                part['binding']=b['binding']
            if 'keep' in b:part['keep']=bool(b['keep'])
            part.update({k:b[k] for k in ('visible','label','z') if k in b})
    invalidate(st,5 if mode=='restore' or name.startswith(('face','mouth','eye','irides')) else 6)

def is_junction(path):
    if hasattr(path,'is_junction'):return path.is_junction()
    # Python 3.11 on Windows exposes mount points via lstat.
    import stat
    return os.name=='nt' and getattr(path.lstat(),'st_reparse_tag',0)==stat.IO_REPARSE_TAG_MOUNT_POINT

def publish(d,st,b):
    prev=st.get('preview')
    if not prev or b['key']!=prev['key']:raise ValueError('部件已更新，请先重新预览')
    name=packid(prev['pack_id'])
    src=d/'renders'/prev['key']/'pack'
    preflight.require_ready(src,verify(src),prev,b,VERSION)
    install=bool(b.get('install'))
    roots=[PACKS]
    if install:
        root=Path(config.load()['install']['target'])
        if not root.is_absolute() or root.name.lower()!='figures':raise ValueError('安装目标须为 figures 形象目录')
        roots.append(root)
    with guard:
        targets=[]
        for root in roots:
            root.mkdir(parents=True,exist_ok=True)
            dest=root/name
            for child in root.iterdir():
                if not child.is_dir() or child.is_symlink() or is_junction(child):continue
                f=child/'figure.json'
                if f.is_file() and child!=dest:
                    try:other=read(f).get('id')
                    except Exception:continue
                    if other==name:raise ValueError('已有相同 ID 的形象 '+child.name+'，请使用新 ID')
            if dest.exists():
                if dest.is_symlink() or is_junction(dest) or not (dest/'figure.json').is_file() or read(dest/'figure.json').get('id')!=name:raise ValueError('目标不是同一形象，请换一个 ID')
                if not b.get('replace'):return dict(ok=False,confirm=True,error='已有同名形象，将备份后替换 '+str(dest))
            targets.append(dest)
        swaps=[]
        try:
            for dest in targets:
                archive=dest.parent.parent/('figures-archive' if dest.parent!=PACKS else 'packs-archive')
                archive.mkdir(exist_ok=True)
                stage=archive/('prepare-'+uid())
                shutil.copytree(src,stage,ignore=shutil.ignore_patterns('_preview.png'));verify(stage)
                old=archive/(name+'-'+uid()) if dest.exists() else None
                if old:dest.rename(old)
                swaps.append((dest,old,stage))
                stage.rename(dest)
        except Exception:
            for dest,old,stage in reversed(swaps):
                if dest.exists():dest.rename(stage)
                if old:old.rename(dest)
            raise
        st['steps']['build']='done'
        if install:st['steps']['install']='done'
        save(d,st)
        return dict(ok=True,target=str(targets[-1]),backups=[str(old) for _,old,_ in swaps if old])


def program(op,b,raw,headers):
    global engine
    if BASIC_EDITION and (op.startswith('outfit-') or op.startswith('extra-action-')):
        raise ValueError('此开源基础版不提供服饰工坊和特色动作接口')
    if op=='config':
        with guard:
            patch={k:b[k] for k in ['providers','split','master','pack'] if k in b}
            if 'network' in b:patch['network']={'proxy_url':llm.proxy_url(b['network'].get('proxy_url'))}
            for role,entry in patch.get('providers',{}).items():
                if role not in config.ROLE_LABELS:raise ValueError('未知模型类型')
                old=config.role_cfg(role)
                if 'base_url' in entry:
                    url=entry['base_url'].strip().rstrip('/')
                    if url:llm._root(url)
                    entry['base_url']=url
                    if old['api_key'] and old['base_url'].rstrip('/')!=url:
                        try:same=bool(url) and llm._root(old['base_url'])==llm._root(url)
                        except llm.ApiError:same=False
                        if not same and not config._scrub({'providers':{role:entry}})['providers'][role].get('api_key','').strip():
                            entry['api_key']=''
            if 'install' in b:
                install=b.get('install') or {}
                if 'target' in install:
                    target=validated_directory(install.get('target'),'安装路径',suffix='figures')
                    if not target:raise ValueError('安装路径不能为空')
                    patch['install']={'target':target}
                if 'auto' in install:patch.setdefault('install',{})['auto']=bool(install['auto'])
            if 'split' in b and 'output_dir' in (b.get('split') or {}):
                patch.setdefault('split',{})['output_dir']=validated_directory(
                    b['split'].get('output_dir'),'拆层输出路径',create=True,writable=True)
            saved=config.save(patch);apply_network(saved)
            return config.public(saved)
    pref=PROJECTS.parent/'studio-appearance.json'
    if op=='appearance':
        with guard:
            old=read(pref) if pref.is_file() else {}
            write(pref,workspace.normalize(b,old))
        return dict(ok=True)
    if op=='choose-directory':
        return dict(path=choose_directory(b.get('kind'),b.get('current','')))
    if op in ('project-rename','project-archive','project-restore','project-options'):
        d=project(b.get('id'))
        if not (d/'state.json').is_file():raise ValueError('项目不存在')
        with locks[d],guard:
            catalog=project_catalog();row=dict(catalog['projects'].get(d.name) or {})
            if op=='project-options':
                for k,valid in [('mode',('simple','pro')),('tier',('base','fine'))]:
                    if k in b:
                        if b[k] not in valid:raise ValueError('无效模式')
                        row[k]=b[k]
                if 'pinned' in b:row['pinned']=bool(b['pinned'])
            elif op=='project-rename':
                name=' '.join(str(b.get('name') or '').split())[:80]
                if not name:raise ValueError('项目名称不能为空')
                row['name']=name
            elif op=='project-archive':row.update(archived=True,archivedAt=time.strftime('%Y-%m-%d %H:%M'))
            else:row.update(archived=False,archivedAt='')
            catalog['projects'][d.name]=row;save_project_catalog(catalog)
        return dict(ok=True,project=next((x for x in project_listing() if x['id']==d.name),None))
    if op=='check-route':
        _,label,note=llm.check_route(b.get('base_url'),configured=b.get('proxy_url',''))
        return dict(ok=True,route=label,message=note)
    apply_network()
    if op=='models':
        c=config.role_cfg(b['role'])
        base=(b.get('base_url') or c['base_url'] or '').strip()
        if not base:raise ValueError('请先填写 API 地址')
        key=(b.get('api_key') or '').strip()
        if not key and c['api_key'] and c['base_url'] and llm._root(base)==llm._root(c['base_url']):
            key=c['api_key']
        if not key:raise ValueError('请为当前 API 地址填写密钥')
        r=llm.list_models(base,key,configured=b.get('proxy_url'))
        return dict(ok=True,models=r['models'] if b['role']=='image' else r['all'],all=r['all'],image_count=r['image_count'])
    if op=='auto-model':
        if str(b.get('role') or 'image')!='image':raise ValueError('自动选择目前只用于生图模型')
        c,picked=auto_image_model(force=bool(b.get('force')))
        if not all(c.values()):raise ValueError('无法自动选择：请先填写生图 API 地址和密钥')
        return dict(ok=True,model=c['model'],changed=bool(picked),config=config.public(config.load()))
    if op=='test':
        c=provider(b['role'])
        args=(c['base_url'],c['api_key'],c['model'])
        if b['role']=='chat':text=llm.text_chat(*args,'只回答 OK',timeout=c['timeout'])
        else:
            import tempfile
            with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                f=Path(tmp)/'test.png'
                x=Image.new('RGBA',(512,512))
                from PIL import ImageDraw
                ImageDraw.Draw(x).ellipse((100,100,412,412),fill='red');x.save(f)
                if b['role']=='vision':text=llm.vision_chat(*args,'图片中心的图形和颜色是什么？',f,timeout=c['timeout'])
                else:
                    result=llm.gen_image(*args,'只将红圆换为蓝圆，背景透明。',f,transparent=True,timeout=c['timeout'])
                    if not result:raise ValueError('未收到图片')
                    im=artwork.rgba(io.BytesIO(result[0]))
                    text='编辑接口返回了图片，'+('含透明像素' if im.getextrema()[3][0]<20 else '未检测到透明背景')
        return {'ok':True,'message':text[:100],'model':c['model']}
    if op=='open-comfy':
        with guard:
            if not split.alive(config.load()['split']['comfy']) and (engine is None or engine.poll() is not None):
                _start_owned_comfy()
        return {'ok':True}
    if op in ('upload','pose-ref','outfit-reference-upload'):
        d=project(uid()[:8] if op=='upload' else headers['X-Project'])
        im=artwork.rgba(io.BytesIO(raw))
        if op=='upload':
            d.mkdir(parents=True,exist_ok=False)
            cleaned,keyed=fidelity.cut_black(im)
            if keyed:im.save(d/'original.png')
            cleaned.save(d/'input.png')
            save(d,dict(version=2,id=d.name,input='input.png',original='original.png' if keyed else 'input.png',keyed=keyed,steps={'upload':'done'},art=dict(requirement=DEFAULT),assets={},parts={},jobs={},versions=[],outfit_drafts=[],outfit_references=[],extra_actions=[],outfit_results=[]))
        elif op=='pose-ref':
            with locks[d]:
                if running(d,'master') or running(d,'auto'):raise ValueError('请等待母版完成')
                im.save(d/'pose_ref.png')
        else:
            run_id=headers.get('X-Outfit-Run')
            if not run_id:raise ValueError('请先新建服饰制作记录，再上传参考图')
            if not im.getbbox() or min(im.size)<32:raise ValueError('参考图没有足够的有效内容')
            folder,st=outfit_run(d,run_id)
            f=folder/'references'/(uid()+'.png');f.parent.mkdir(parents=True,exist_ok=True);im.save(f)
            ref=dict(id=uid(),path=rel(d,f),name=str(headers.get('X-Reference-Name') or '服饰参考图')[:80],created=time.strftime('%Y-%m-%d %H:%M'))
            st.setdefault('references',[]).insert(0,ref)
            if not st.get('active_reference_id'):st['active_reference_id']=ref['id']
            st['stage']='reference_ready';st.setdefault('steps',{})['reference']='done'
            save_outfit(d,run_id,st)
            return dict(ok=True,reference=ref)
        return dict(ok=True,id=d.name,input='input.png')
    d=project(b.get('id'))
    if op=='outfit-start':return create_outfit_run(d,b)
    if op in ('outfit-change','outfit-choose','outfit-publish','outfit-reference-select'):
        if any(running(d,outfit_job_key(b.get('run_id'),stage)) for stage in ('prompt','templates','split','build')):
            raise ValueError('服饰任务正在进行，请稍后调整')
    if op in ('outfit-prompt','outfit-templates','outfit-split','outfit-preview'):
        run_id=str(b.get('run_id') or '')
        folder,st=outfit_run(d,run_id)
        stage={'outfit-prompt':'prompt','outfit-templates':'templates',
               'outfit-split':'split','outfit-preview':'build'}[op]
        if op=='outfit-prompt':
            fn=outfit_prompt_job
        elif op=='outfit-templates':
            if not st.get('prompt') and not b.get('prompt'):raise ValueError('先生成或填写服饰提示词')
            fn=outfit_templates_job
        elif op=='outfit-split':
            if not st.get('chosen'):raise ValueError('先选定一张服饰模板')
            fn=outfit_split_job
        else:
            if not st.get('layers'):raise ValueError('先完成服饰模板拆层')
            fn=outfit_preview_job
        return spawn_outfit(d,run_id,stage,fn,b)
    if op=='outfit-reference-select':
        run_id=str(b.get('run_id') or '');folder,st=outfit_run(d,run_id)
        reference_id=str(b.get('reference_id') or '')
        if not any(x.get('id')==reference_id for x in st.get('references',[])):raise ValueError('找不到服饰参考图')
        st['active_reference_id']=reference_id;st['stage']='reference_ready'
        st.setdefault('steps',{})['reference']='done';save_outfit(d,run_id,st)
        return dict(ok=True)
    if op=='outfit-choose':
        run_id=str(b.get('run_id') or '');folder,st=outfit_run(d,run_id)
        key=str(b.get('key') or '')
        candidate=next((x for x in st.get('candidates',[]) if x.get('key')==key),None)
        if not candidate or not safe(d,candidate.get('path','')).is_file():raise ValueError('模板已变化，请刷新候选')
        if (st.get('chosen') or {}).get('key')!=key:
            outfit_snapshot(folder,st,'更换模板前')
            st['assets']=wardrobe.overlays(st.get('assets',{}))
            st.pop('poseSource',None)
            st['motion']={**st.get('motion',{}),'length':'auto','stride':100}
            for field in ('layers','canvas','parts','legs','poses','armOrder','tailRoot','preview','preview_folder'):
                st.pop(field,None)
            st['steps'].update(split='pending',build='pending',publish='pending')
        st['chosen']=candidate.copy();st['stage']='chosen';st['steps'].update(choose='done',split='active')
        st['validation']=[]
        save_outfit(d,run_id,st);return dict(ok=True)
    if op=='outfit-change':
        run_id=str(b.get('run_id') or '');folder,st=outfit_run(d,run_id)
        if not st.get('layers'):raise ValueError('先完成服饰模板拆层')
        outfit_snapshot(folder,st,'编辑前')
        change(d,st,b,snapshot_history=False)
        st['validation']=outfit_missing_layers(st)
        st['stage']='split_ready';st['steps'].update(split='done',build='pending',publish='pending')
        save_outfit(d,run_id,st);return dict(ok=True)
    if op=='outfit-publish':
        run_id=str(b.get('run_id') or '');folder,st=outfit_run(d,run_id)
        result=publish_outfit(d,run_id,st,b)
        return result
    if op=='outfit-cancel':
        run_id=str(b.get('run_id') or '');outfit_run(d,run_id)
        stage=str(b.get('stage') or '')
        if stage not in ('prompt','templates','split','build'):raise ValueError('无法停止这个服饰步骤')
        j=jobs.get((d,outfit_job_key(run_id,stage)))
        if j and j.status=='running':j.cancel.add('*')
        return dict(ok=True)
    if op=='outfit-save':
        name=' '.join(str(b.get('name') or '').split())[:80]
        category=str(b.get('category') or '')
        prompt=' '.join(str(b.get('prompt') or '').split())[:2400]
        if category not in OUTFIT_CATEGORIES:raise ValueError('服饰分类无效')
        if not name:raise ValueError('请填写服饰草稿名称')
        if not prompt:raise ValueError('请填写服饰或配件要求')
        ref_ids=[str(x) for x in (b.get('reference_ids') or []) if str(x)]
        known={str(x.get('id')) for x in load(d).get('outfit_references',[])}
        if any(x not in known for x in ref_ids):raise ValueError('服饰参考图已变化，请重新选择')
        draft=dict(id=uid(),name=name,category=category,category_label=OUTFIT_CATEGORIES[category],prompt=prompt,
                   reference_note=' '.join(str(b.get('reference_note') or '').split())[:500],reference_ids=ref_ids,
                   same_style=bool(b.get('same_style',True)),status='draft',created=time.strftime('%Y-%m-%d %H:%M'))
        mutate(d,lambda cur:cur.setdefault('outfit_drafts',[]).insert(0,draft))
        return dict(ok=True,draft=draft)
    if op=='outfit-delete':
        draft_id=str(b.get('draft_id') or '')
        if not draft_id:raise ValueError('缺少服饰草稿 ID')
        def remove(cur):
            before=len(cur.get('outfit_drafts',[]));cur['outfit_drafts']=[x for x in cur.get('outfit_drafts',[]) if x.get('id')!=draft_id]
            if len(cur['outfit_drafts'])==before:raise ValueError('服饰草稿不存在')
        mutate(d,remove)
        return dict(ok=True)
    if op.startswith('extra-action-') and running(d,'auto'):raise ValueError('自动制作中，请稍后调整动作')
    if op=='extra-action-import':
        fields=action_fields(b,prompt_required=False)
        payload=base64.b64decode(b['data'].split(',')[-1],validate=True)
        with Image.open(io.BytesIO(payload)) as image:
            if image.format!='PNG' or getattr(image,'is_animated',False):
                raise ValueError('请选择一张静态透明 PNG')
            im=image.convert('RGBA')
        if im.getextrema()[3][0]>25:raise ValueError('动作需要透明背景，请提供透明底 PNG')
        return dict(ok=True,action=save_action_image(d,fields,im))
    if op=='extra-action-save':
        action=dict(id=uid(),**action_fields(b),status='draft',created=time.strftime('%Y-%m-%d %H:%M'))
        mutate(d,lambda cur:cur.setdefault('extra_actions',[]).insert(0,action))
        return dict(ok=True,action=action)
    if op=='extra-action-trigger':
        def set_trigger(cur):
            action=next((x for x in cur.get('extra_actions',[]) if x.get('id')==b.get('action_id')),None)
            if not action:raise ValueError('特色动作不存在，请刷新后重试')
            fields=action_fields({**action,'trigger':b.get('trigger'),'chance':b.get('chance')},prompt_required=False)
            snapshot(d,cur,'调整动作触发前')
            action.update(trigger=fields['trigger'],chance=fields['chance'])
            if action['status']=='approved':invalidate(cur)
        mutate(d,set_trigger)
        return dict(ok=True)
    if op=='extra-action-delete':
        action_id=str(b.get('action_id') or '')
        if not action_id:raise ValueError('缺少特色动作 ID')
        def remove_action(cur):
            item=next((x for x in cur.get('extra_actions',[]) if x.get('id')==action_id),None)
            if not item:raise ValueError('特色动作不存在')
            snapshot(d,cur,'删除特色动作前')
            cur['extra_actions'].remove(item)
            if item.get('status')=='approved':invalidate(cur)
        mutate(d,remove_action)
        return dict(ok=True)
    if op=='extra-action-approve':
        return extra_action_approve(d,str(b.get('action_id') or ''))
    if op=='review':
        st=load(d);c=provider('vision')
        (d/'master').mkdir(exist_ok=True)
        if b['file'] not in st.get('master_candidates',[]):raise ValueError('候选已变化')
        f=d/'master'/(uid()+'-compare.png')
        llm.compose_reference(safe(d,st['input']),safe(d,b['file']),f)
        txt=llm.vision_chat(c['base_url'],c['api_key'],c['model'],'左侧为原始角色，右侧为候选。对比头饰、服装、五官、尾巴、鞋袜，指出缺失或不一致的细节。检查向画面右侧微转15度，并先逐区核对刘海遮眼方向、发饰垂带、衣裙层数、花纹数量和左右非对称细节。原图手持物应移除，手应自然垂下，检查移除后露出的袖口和衣襟是否完整。逐项检查以下站姿。'+STANCE+'分行短评，200字以内。',f,timeout=c['timeout'],max_side=1600,detail='high')
        mutate(d,lambda cur:cur.setdefault('reviews',{}).update({b['file']:txt}))
        return dict(ok=True)
    with locks[d]:
        if op=='cancel':
            j=jobs.get((d,b['kind']))
            if j:j.cancel.add(b.get('key','*'))
            return dict(ok=True)
        idle(d)
        st=load(d)
        if op in ('art','master'):
            if op=='master' and running(d,'master'):raise ValueError('正在生成，稍后可追加')
            previous=st.get('art') or {}
            st['art']={k:str(b.get(k,previous.get(k,'')) or '').strip() for k in ('requirement','character_lock','master_prompt','habit_prompt','habit_name','proportion')}
            st['art']['requirement']=st['art']['requirement'] or DEFAULT
            save(d,st)
        actions={'auto':automatic_job,'wardrobe-base':wardrobe_job,'master':candidates,'split':do_split,'expr':expressions,'polish':polish,'redraw':redraw,'outfit-generate':outfit_generate,'extra-action-generate':extra_action_generate}
        if op in actions:return spawn(d,op,actions[op],b)
        if op=='art':return dict(ok=True)
        if op=='pose-ref-clear':
            if running(d,'master'):raise ValueError("正在生成")
            (d/'pose_ref.png').unlink(missing_ok=True)
        elif op=='undo-recover':
            if not st.get('detailReport'):raise ValueError('当前没有回填层')
            snapshot(d,st,'关闭母版回填前')
            for l in st['layers']:
                if not l.get('raw'):continue
                l.update(l.pop('rawBox'))
                l.update(file=l.pop('raw'),right=l['left']+l['w'],bottom=l['top']+l['h'])
                l.pop('suspect',None)
                l.pop('ornamentRecovered',None)
            st.pop('detailReport',None)
            invalidate(st)
        elif op=='recover':
            if st.get('detailReport') or not st.get('layers'):raise ValueError('当前没有可修复的原始拆层')
            raw={**st,'parts':{},'layers':[l for l in st['layers'] if not l.get('custom')]}
            restored=fidelity.restore(d,raw,master(d,st),d/'artwork'/uid())
            if not restored:raise ValueError('母版背景或坐标不足以安全对齐，请先核对母版和图层')
            snapshot(d,st,'母版细节修复前')
            restored['layers'].extend(l for l in st['layers'] if l.get('custom'))
            st.update(restored)
            invalidate(st)
        elif op=='reference':
            if running(d,'master'):raise ValueError('请等待母版生成结束')
            original=st.get('original') or st['input']
            src=safe(d,original)
            file=original
            if b.get('clean'):
                image,keyed=fidelity.cut_black(artwork.rgba(src))
                if keyed:
                    file=st.get('clean_file') or ('input.png' if original=='original.png' else 'cut-'+uid()+'.png')
                    if not safe(d,file).is_file():image.save(safe(d,file))
            if st['input']!=file:
                snapshot(d,st,'切换参考图背景前')
                if st.get('chosen')==st['input']:
                    invalidate(st,3)
                st.update(original=original,keyed=file!=original,input=file)
                if file!=original:st['clean_file']=file
        elif op in ('choose','remove'):
            file=b['file']
            if file not in st.get('master_candidates',[])+[st['input']]:raise ValueError('未找到候选')
            if op=='remove':
                if file==st.get('chosen'):raise ValueError('请先选择其他母版')
                st['master_candidates'].remove(file)
            elif file!=st.get('chosen'):
                snapshot(d,st,'更换母版前')
                if digest(master(d,st))!=digest(safe(d,file)):
                    invalidate(st,4)
                    st.pop('wardrobeBase',None)
                    review_old_actions(st)
                st.update(chosen=file,master_chosen=file)
                st['steps']['master']='done'
        elif op=='change':change(d,st,b)
        elif op=='discard':
            snapshot(d,st,'移除素材前')
            st.get('assets',{}).pop(b['eid'],None)
            st.get('errors',{}).pop(b['eid'],None)
            invalidate(st)
        elif op=='reset':
            if running(d,'master'):raise ValueError('正在生成候选')
            snapshot(d,st,'重置前')
            invalidate(st,3 if b['level']=='all' else 4)
            if b['level']=='all':st['master_candidates']=[]
            st['jobs']={}
            for k in list(jobs):
                if k[0]==d:jobs.pop(k)
        elif op=='history':
            if running(d,'master'):raise ValueError('正在生成候选')
            key=b['key']
            if not any(v['key']==key for v in st['versions']):raise ValueError("找不到版本")
            snapshot(d,st,'恢复前')
            st={**read(d/'history'/(key+'.json')),'versions':st['versions'],'jobs':{}}
            invalidate(st)
            for k in list(jobs):
                if k[0]==d:jobs.pop(k)
        elif op=='asset-upload':
            eid=b['eid']
            if eid not in ex.FULL_POSES:raise ValueError("无效姿势")
            im=artwork.rgba(io.BytesIO(base64.b64decode(b['data'].split(',')[-1])))
            if not im.getbbox() or im.getextrema()[3][0]>25:raise ValueError("请提供透明底 PNG")
            f=d/'artwork'/uid()/(eid+'_full.png')
            f.parent.mkdir(parents=True)
            im.save(f)
            snapshot(d,st,'导入姿势前')
            st.setdefault('assets',{})[eid]=[dict(id=eid,path=rel(d,f))]
            if eid=='sit' and 'dizzy' in st['assets']:st.setdefault('errors',{})['dizzy']='坐姿已更新，请确认或重做摔晕'
            st.setdefault('errors',{}).pop(eid,None)
            invalidate(st)
        elif op=='preview': 
            _,prev=build(d,st,b)
            st.update(preview=prev,pack_id=prev['pack_id'],pack_name=prev['name'])
        elif op=='publish':return publish(d,st,b)
        else:raise ValueError('未知操作')
        save(d,st)
    return dict(ok=True)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def send(self,data,code=200,ctype='application/json',filename=None):
        if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',ctype)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        if ctype=='application/zip':self.send_header('Content-Disposition','attachment; filename="'+(filename or 'studio-diagnostics.zip')+'"')
        self.end_headers()
        try:self.wfile.write(data)
        except OSError:pass
    def file(self,f):
        if not f or not f.is_file():return self.send({},404)
        return self.send(f.read_bytes(),200,{'.js':'text/javascript','.html':'text/html; charset=utf-8','.json':'application/json','.jpg':'image/jpeg','.jpeg':'image/jpeg'}.get(f.suffix.lower(),'image/png'))
    def do_GET(self):
        try:
            u=urlparse(self.path);p=unquote(u.path);q=dict(parse_qsl(u.query))
            if BASIC_EDITION and (p.startswith('/api/outfit-') or p.startswith('/outfit-preview/')):
                return self.send({'error':'此开源基础版不提供服饰工坊'},404)
            # The installed desktop launcher currently accepts API versions up
            # to 2.0.4. Keep the studio build version visible while retaining
            # the older handshake until the launcher itself is updated.
            if p=='/api/version':return self.send({'version':VERSION,'desktop_api':'2.0.4'})
            if p=='/favicon.ico':return self.send(b'',204)
            if p in ('/','/index.html'):
                page=(ROOT/'ui/index.html').read_text(encoding='utf-8').replace('__STUDIO_VERSION__',VERSION)
                return self.send(page.encode('utf-8'),200,'text/html; charset=utf-8')
            if p=='/settings.js':return self.file(ROOT/'ui/settings.js')
            if p in ('/review.js','/export.js'):return self.file(ROOT/'ui'/p[1:])
            if p=='/review.css':return self.send((ROOT/'ui/review.css').read_bytes(),200,'text/css; charset=utf-8')
            if p in ('/kit/body.js','/kit/rig.js'):return self.file(KIT/Path(p).name)
            if p=='/api/config':return self.send({**config.public(),'requirement':DEFAULT})
            if p=='/api/paths':
                cfg=config.load()
                return self.send(dict(workspace=str(ROOT.parent.parent.resolve()),project=str(PROJECTS.resolve()),
                    install=str((cfg.get('install') or {}).get('target') or ''),
                    split_output=str((cfg.get('split') or {}).get('output_dir') or '')))
            if p=='/api/appearance':
                pref=PROJECTS.parent/'studio-appearance.json'
                return self.send(read(pref) if pref.is_file() else {})
            if p=='/api/cover':
                return self.send(workspace.thumb(sys.modules[__name__],project(q.get('id'))),200,'image/webp')
            if p=='/api/diagnostics':
                d=project(q.get('id'))
                with locks[d]:data=workspace.diagnostics(sys.modules[__name__],d,q.get('images')=='1')
                return self.send(data,200,'application/zip')
            if p=='/library.js':return self.file(ROOT/'ui/library.js')
            if p=='/library.css':return self.send((ROOT/'ui/library.css').read_bytes(),200,'text/css; charset=utf-8')
            if p=='/api/project-list':return self.send(project_listing())
            if p=='/api/outfit-runs':
                d=project(q.get('id'));return self.send(outfit_index(d)['runs'])
            if p=='/api/outfit-state':
                d=project(q.get('id'));run_id=str(q.get('run_id') or '')
                folder,st=outfit_run(d,run_id)
                if st.get('task_owner')!=SERVER_INSTANCE:
                    active_stage=next((name for name in ('prompt','templates','split','build')
                                       if st.get('steps',{}).get(name)=='active'),None)
                    if active_stage:
                        st.setdefault('steps',{})[active_stage]='error'
                        st.setdefault('errors',{})[active_stage]='工坊上次退出时任务中断，已保留现有文件，可从此步骤重试。'
                        st['stage']={'prompt':'reference_ready','templates':'prompt_ready',
                                     'split':'chosen','build':'split_ready'}[active_stage]
                        st.pop('task_owner',None);st.pop('task_started',None)
                        save_outfit(d,run_id,st)
                active={}
                for stage in ('prompt','templates','split','build'):
                    job=jobs.get((d,outfit_job_key(run_id,stage)))
                    if job:active[stage]=job.snap()
                st['bridgeMissing']=performance.missing({**st,'motion':{**st.get('motion',{}),'transitions':True}},lambda p:safe(d,p))
                st['jobs']=active
                return self.send(st)
            if p=='/api/outfit-categories':return self.send([dict(id=k,label=v) for k,v in OUTFIT_CATEGORIES.items()])
            if p=='/api/library':return self.send(ex.list_library())
            if p=='/api/engine':return self.send(dict(ok=split.alive(config.load()['split']['comfy'])))
            if p=='/api/projects':
                return self.send([d.name for d in sorted(PROJECTS.glob('????????'),key=lambda v:v.stat().st_mtime,reverse=True) if re.fullmatch('[a-f0-9]{8}',d.name) and (d/'state.json').is_file()])
            outfit_match=re.fullmatch(r'/outfit-preview/([0-9a-f]{8})/([a-f0-9]{16})/([a-f0-9]{16})/(model\.json|figure\.js|figure\.json|_preview\.png|tex/[\w@-]+\.png)',p)
            if outfit_match:
                pid,run_id,key,name=outfit_match.groups()
                return self.file(safe(project(pid),Path('outfit')/'runs'/run_id/'renders'/key/'pack'/name))
            match=re.fullmatch(r'/preview/([0-9a-f]{8})/([a-f0-9]{16})/(model\.json|figure\.js|figure\.json|_preview\.png|tex/[\w@-]+\.png)',p)
            if match:
                pid,key,name=match.groups()
                return self.file(safe(project(pid),f'renders/{key}/pack/{name}'))
            d=project(q.get('id'))
            if p=='/api/artifact' and Path(q['f']).suffix.lower() in ('.png','.jpg','.jpeg','.webp'):return self.file(safe(d,q['f']))
            if p=='/api/state':
                with locks[d]:
                    st=load(d)
                    for k in ('auto','wardrobe-base','polish','master','split','expr','redraw','outfit-generate','extra-action-generate'):
                        if (d,k) in jobs:st.setdefault('jobs',{})[k]=jobs[d,k].snap()
                        elif st.get('jobs',{}).get(k,{}).get('status')=='running':st['jobs'][k].update(status='error',error='上次任务已中断，可重试')
                    row=project_catalog()['projects'].get(d.name,{})
                    st['options']=row
                    st['bridgeMissing']=performance.missing(st,lambda p:safe(d,p))
                    st['plan']=automatic.plan(st,row.get('tier','base'),ex,lambda p:safe(d,p))
                    st['poseRef']=(d/'pose_ref.png').is_file()
                    st['quarantine']=fidelity.rejected(d,st)
                    return self.send(st)
            return self.send({},404)
        except Exception as e:return self.send({'error':problem(e)},400)
    def do_POST(self):
        try:
            op=urlparse(self.path).path.removeprefix('/api/')
            raw=self.rfile.read(int(self.headers.get('Content-Length',0)))
            b={} if op in ('upload','pose-ref','outfit-reference-upload') else json.loads(raw or b'{}')
            if BASIC_EDITION and (op.startswith('outfit-') or op.startswith('extra-action-')):
                return self.send(dict(ok=False,error='此开源基础版不提供服饰工坊和特色动作接口'),403)
            if op in ('pack-export','outfit-export'):
                d=project(b.get('id'))
                with locks[d]:
                    if op=='pack-export':pack_id,data=export_pack(d,load(d),b)
                    else:
                        run_id=str(b.get('run_id') or '')
                        _,st=outfit_run(d,run_id)
                        pack_id,data=export_outfit_pack(d,run_id,st,b)
                return self.send(data,200,'application/zip','figure-'+pack_id+'.zip')
            self.send(program(op,b,raw,self.headers))
        except Exception as e:self.send(dict(ok=False,error=problem(e)),400)
if __name__=='__main__':
    port=int(os.environ.get('PORT','8800'))
    print(f'形象工坊  http://127.0.0.1:{port}',flush=True)
    ThreadingHTTPServer.request_queue_size=64
    ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()



