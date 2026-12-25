"""Resumable automatic character creation. Only the user can publish a pack."""
import time
from . import wardrobe,performance

BASIC = ('happy','shy','angry','love','thinking','wink','surprised','sad','sleepy','talk','sit','sleep','dizzy')

class Phase:
    """Use the existing generation routines while keeping one overall progress bar."""
    def __init__(self, job, start, end):
        self.job,self.start,self.end=job,start,end
        self.cards={}
        self.cancel,self.trace,self.lock=job.cancel,job.trace,job.lock

    def update(self,p,message):
        self.job.update(self.start+(self.end-self.start)*max(0,min(1,p)),message)

def plan(st,tier,ex,resolve=None):
    fine=tier=='fine'
    items=tuple(k for k in ex.LABELS if k!='neutral') if fine else BASIC
    assets=st.get('assets') or {}
    missing=[k for k in items if not assets.get(k)]
    new_master=not (st.get('chosen') or st.get('master_candidates'))
    idle=fine and not any(a.get('path') for a in st.get('extra_actions',[]))
    guide=wardrobe.needs_reference(st)
    bridges=performance.missing(st,resolve) if fine else []
    return dict(tier=tier,bridges=bridges,missing=missing,master=new_master,idle=idle,guide=guide,
                images=len(bridges)+int(guide)+int(new_master)+sum(k in ex.POSES for k in missing)+int(idle),
                vision=new_master and not (st.get('art') or {}).get('character_lock'))

def run(s,job,d,b):
    tier=b.get('tier','base')
    if tier not in ('base','fine'):raise ValueError('制作规格无效')
    st=s.load(d)
    how=plan(st,tier,s.ex)
    def check():
        if '*' in job.cancel:raise ValueError('制作已停止，已保存完成的部分，可继续制作')
    def phase(start,end,msg):
        check()
        job.update(start,msg)
        return Phase(job,start,end)
    if how['vision']:
        art=st.get('art') or {}
        s.polish(phase(.01,.13,'识别角色外观和服饰'),d,art)
    if how['master']:
        s.candidates(phase(.13,.29,'绘制空手母版'),d,dict(count=1,workers=1,retries=0))
    check()
    st=s.load(d)
    if not st.get('chosen'):
        options=st.get('master_candidates') or []
        if not options:raise ValueError('还没有可用的母版，请检查生图设置')
        file=options[-1]
        def choose(cur):
            s.snapshot(d,cur,'自动选择母版前')
            cur.update(chosen=file,master_chosen=file)
            cur['steps']['master']='done'
        s.mutate(d,choose)
    if not st.get('layers'):
        stage=phase(.29,.57,'准备拆层引擎')
        addr=s.config.load()['split']['comfy']
        if not s.split.alive(addr):
            if addr.rstrip('/') not in ('http://127.0.0.1:8188','http://localhost:8188'):
                raise ValueError('无法连接指定的拆层服务，请检查引擎地址')
            s.program('open-comfy',{},b'',{})
            deadline=time.monotonic()+210
            while not s.split.alive(addr):
                check()
                if time.monotonic()>=deadline:raise ValueError('拆层引擎尚未就绪，稍后可继续制作')
                time.sleep(2)
        check()
        s.do_split(stage,d,{'automatic':tier})
    check()
    st=s.load(d)
    if not st.get('preview'):
        _,preview=s.build(d,st,{})
    else:preview=st['preview']
    for issue in preview.get('checks',[]):
        if issue['level']=='block':raise ValueError(issue['message']+' 请进入专业模式修正后继续')
    guide_error=''
    if wardrobe.needs_reference(st,preview):
        try:wardrobe.make_reference(s,phase(.54,.57,'生成换装底稿'),d,{})
        except Exception as exc:guide_error='换装底稿未生成，'+s.problem(exc)
    missing=plan(st,tier,s.ex)['missing']
    if missing:
        try:
            s.expressions(phase(.57,.89,'制作表情与整图姿势'),d,dict(items=missing,mode='deform'))
        except ValueError:
            check()
            if not s.load(d).get('errors'):raise
    check()
    st=s.load(d)
    error=''
    if tier=='fine' and performance.missing(st,lambda p:s.safe(d,p)) and not st.get('errors'):
        try:
            performance.draw_bridges(s,phase(.89,.93,'按当前服饰绘制中间姿势'),d,d,st)
        except Exception as exc:
            check()
            error='已保留本地过渡，补画未完成，'+s.problem(exc)
    if how['idle'] and not st.get('errors'):
        hint=(st.get('art') or {}).get('habit_prompt','').strip()
        if len(hint)<3 or hint.startswith('无'):hint='站立，轻轻整理最有辨识度的服饰或发饰，露出自然浅笑，双脚保持原位。'
        try:
            s.extra_action_generate(phase(.93,.96,'绘制特色待机动作草图'),d,
                dict(name='日常小动作',prompt=hint,trigger='random_idle',chance=18))
        except Exception as exc:
            error+='待机草图未生成，'+s.problem(exc)
    phase(.96,1,'核对贴图和动作')
    st=s.load(d)
    _,preview=s.build(d,st,dict(name=st.get('pack_name') or s.project_catalog()['projects'].get(d.name,{}).get('name')))
    check()
    def finish(cur):
        cur.update(preview=preview,pack_id=preview['pack_id'],pack_name=preview['name'])
    s.mutate(d,finish)
    remaining=plan(st,tier,s.ex)['missing']
    if remaining:
        raise ValueError('草稿已保存，还需补做'+ '、'.join(s.ex.LABELS[k] for k in remaining)+'。'+str(st.get('errors',{}).get(remaining[0],'')))
    if error or guide_error:raise ValueError(' '.join(x for x in (error,guide_error) if x))
    return '预览已就绪，请试播走路、坐下、趴睡和摔晕。'+('特色动作草图可在确认后加入。' if tier=='fine' else '')
