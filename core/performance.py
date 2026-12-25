"""Optional calibrated accessories and in-between drawings in rig units."""
from PIL import Image

# Each entry carries its own local pivot. The assembled model holds all geometry
# needed by the installed pack, with no project paths or network dependencies.
LAYOUT = {
    'grip':    ([0,0,13.3,26.87], [0,0], 102),
    'forearm': ([-4.5,0,9,24], [0,0], 52),
    'sleeve':  ([132.16,132.78,24.64,35.4], [139.21,141.84], 24),
    'ends':    ([45,85,162,171], [128,256], 11),
    'bend':    ([96,142,72.25,114], [128,256], 46),
    'lower':   ([33,144,195.9,112], [128,256], 120),
    'seated':  ([89.2,170,96.4,86], [130,256], 46),
    'kneel':   ([42,91,167.88,165], [128,256], 120),
}

def prepare(st, meta, master_hash, resolve):
    rig=st.get('performance') or {}
    if not (rig.get('version')==1 and rig.get('split')==st.get('splitKey')
            and rig.get('master')==master_hash):
        return
    files=rig.get('files',{})
    poses={a['id']:a['path'] for a in meta['assets'] if not a.get('target')}
    def current(k):
        return k in poses and rig.get(k) and resolve(rig[k])==poses[k]
    wanted=[]
    if any(a.get('sips') in (1,3) for a in meta['custom_actions']):
        wanted.extend(('forearm','sleeve','grip'))
    def adjusted(k):
        pose=st.get('poses',{}).get(k,{})
        return pose.get('x',0)!=0 or pose.get('y',0)!=0 or pose.get('scale',1)!=1
    if current('sit') and current('dizzy') and not any(adjusted(k) for k in ('sit','dizzy')):
        wanted.extend(('ends','bend','seated'))
        if current('sleep') and not adjusted('sleep'):
            wanted.extend(('kneel','lower'))
    meta['actingParts']={}
    for key in wanted:
        if not files.get(key) or not resolve(files[key]).is_file():
            raise ValueError('缺少动作部件 '+key+'，请恢复粉铃的工程备份')
        meta['actingParts'][key]=resolve(files[key])
    meta['softFace']=True

def attach(model, meta, pack, density):
    if not meta.get('softFace'):return
    model['softFace']=True
    for key,path in meta['actingParts'].items():
        box,pivot,z=LAYOUT[key]
        with Image.open(path) as im:
            item=im.convert('RGBA')
        if not item.getbbox():raise ValueError('动作部件为空 '+key)
        name='acting_'+key
        item.resize(tuple(max(1,round(k*density)) for k in box[2:]),Image.Resampling.LANCZOS).save(pack/'tex'/(name+'.png'))
        model['parts'].append(dict(id=name,tex=name,z=z,box=box,pivot=pivot,parent='pose',
                                   grid=[10,14] if key in ('kneel','lower','bend','seated','ends') else [3,4],hiddenByDefault=True))
    model['parts'].sort(key=lambda p:p['z'])

# Optional drawings never modify the source stand, seat or sleeping pose.
STAGES={
    'bend':('sit','角色刚开始坐下，屈双膝半蹲，两脚踏地，臀部仍明显离地，身体略前倾，手扶膝盖，眼睛自然睁开。不可站直，不可已经坐地。'),
    'kneel':('sleep','角色将要趴睡，屈膝跪在地面，两只手掌撑地，手臂略弯，脸离地，低头闭眼，双腿向画面右侧收在身后。不可已经趴平。')
}

def source_key(st,key):
    def path(k):
        return next((v['path'] for v in st.get('assets',{}).get(k,[]) if v.get('path') and not v.get('target')),None)
    return [st.get('master_chosen') or st.get('input'),path('sit'),path('sleep') if key=='kneel' else None]

def missing(st,resolve=None):
    if st.get('motion',{}).get('transitions') is False:return []
    rig=st.get('performance') or {}
    result=[]
    for name in STAGES:
        ref=source_key(st,name)
        if rig.get('version')==1 and rig.get('split')==st.get('splitKey') and rig.get('sit')==ref[1] and (name=='bend' or rig.get('sleep')==ref[2]):
            continue
        row=st.get('bridges',{}).get(name,{})
        if not row.get('file') or row.get('source')!=ref or (resolve and not resolve(row['file']).is_file()):result.append(name)
    return result

def draw_bridges(s,j,d,folder,st):
    keys=missing(st,lambda p:s.safe(d,p))
    if not keys:return
    master=s.master(d,st)
    if any(not source_key(st,k)[1] or k=='kneel' and not source_key(st,k)[2] for k in keys):
        raise ValueError('请先完成坐下与趴睡姿势')
    c=s.provider('image')
    for i,name in enumerate(keys):
        if j.cancel:raise ValueError('已停止，保留完成的过渡')
        j.update(.09+.69*i/len(keys),'补画'+('半蹲' if name=='bend' else '跪撑'))
        dest=folder/'artwork'/s.uid()
        dest.mkdir(parents=True)
        prompt=('以参考图角色为唯一母版，画一张用于动作过渡的透明背景 PNG 单人全身插画。'
                '严格保持脸型、刘海、原头身比、视角、线条粗细、配色、头饰、衣服和鞋子。'
                '只画一人，四周留白，手脚完整，无道具、文字、投影、分镜。嘴要非常小，腮红很淡，鼻子省略。'
                '姿势为'+STAGES[name][1])
        with s.image_gate:
            if j.cancel:raise ValueError('已停止')
            im=s.ex.generate(c,prompt,master)
        box=s.ex._pose_silhouette_check(im,name)
        im=im.crop(box)
        if not .33<=im.width/im.height<=2.3:raise ValueError('过渡图宽高异常，请检查是否为单人全身像')
        path=dest/(name+'.png');im.save(path)
        if s.pose_review.compare(master,{name:path})[name]:
            raise ValueError('过渡图配色和当前母版不匹配，保留本地过渡')
        ref=source_key(st,name)
        def commit(cur):
            if source_key(cur,name)!=ref:raise ValueError('母版或动作已变化，请重新生成')
            cur.setdefault('bridges',{})[name]=dict(file=s.rel(d,path),source=ref)
            cur.pop('preview',None)
        if d==folder:s.mutate(d,commit)
        else:
            commit(st)
            s.save_outfit(d,st['id'],st)

def bind_bridges(st,model,meta,pack,density,resolve):
    if model.get('motion',{}).get('transitions') is False:return {'mode':'off'}
    if 'seated' in meta.get('actingParts',{}):
        return dict(mode='calibrated',bend=True,kneel='kneel' in meta['actingParts'])
    by={p['id']:p for p in model['parts']}
    if not any(k+'_pose' in by for k in ('sit','dizzy','sleep')):return {'mode':'none'}
    model['posture']=True
    report=dict(mode='rig',bend=False,kneel=False)
    for key,(target,_) in STAGES.items():
        a=st.get('bridges',{}).get(key,{})
        if key in missing(st) or not a.get('file') or target+'_pose' not in by:continue
        f=resolve(a['file'])
        if not f.is_file():continue
        with Image.open(f) as source:
            im=source.convert('RGBA')
        if not im.getbbox():continue
        im=im.crop(im.getbbox())
        seat=by.get('sit_pose',by[target+'_pose'])['box']
        prev=(256-min(p['box'][1] for p in model['parts'] if not p.get('hiddenByDefault'))) if key=='bend' else seat[3]
        dest=by[target+'_pose']['box']
        h=min(.5*(prev+dest[3]),246*im.height/im.width)
        w=h*im.width/im.height
        name='bridge_'+key
        im.resize((max(1,round(w*density)),max(1,round(h*density))),Image.Resampling.LANCZOS).save(pack/'tex'/(name+'.png'))
        model['parts'].append(dict(id=name,tex=name,parent='pose',box=[128-w/2,256-h,w,h],grid=[3,3],z=120,hiddenByDefault=True))
        report[key]=True
    return report
