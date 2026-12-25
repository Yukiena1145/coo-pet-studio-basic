"""Project thumbnails, local preferences, diagnostics and portable figure packs."""
import base64,io,json,math,re,zipfile
from PIL import Image,ImageOps

SLIDERS={'contrast':(40,180,100),'brightness':(25,165,100),'blur':(0,30,0),
         'panX':(-100,100,0),'panY':(-100,100,0),'zoom':(50,300,100),
         'shade':(0,85,0),'tint':(0,200,100),'opacity':(55,100,90)}
def normalize(b,old):
    out={}
    for k,default in [('accent','#31645a'),('background','#f4f7fc')]:
        v=b.get(k,default)
        if not isinstance(v,str) or not re.fullmatch('#[0-9a-fA-F]{6}',v):raise ValueError('请选择六位颜色')
        out[k]=v
    for k,(minimum,maximum,default) in SLIDERS.items():
        val=float(b.get(k,default))
        if not math.isfinite(val):raise ValueError('无效外观参数')
        out[k]=max(minimum,min(maximum,round(val)))
    src=b.get('backgroundImage',old.get('backgroundImage',''))
    if src and src!=old.get('backgroundImage'):
        if not isinstance(src,str) or len(src)>22_000_000 or not re.match(r'^data:image/(?:png|jpe?g|webp|avif|gif);base64,',src,re.I):
            raise ValueError('背景图片格式或大小不支持')
        with Image.open(io.BytesIO(base64.b64decode(src.split(',',1)[1],validate=True))) as im:
            if im.width*im.height>24_000_000:raise ValueError('背景图过大')
            im.verify()
    out['backgroundImage']=src or ''
    return out

def thumb(s,d):
    st=s.read(d/'state.json')
    for key in ('master_chosen','input','original'):
        if not st.get(key):continue
        f=s.safe(d,st[key])
        if not f.is_file():continue
        with Image.open(f) as im:
            im.draft('RGB',(400,400))
            im.thumbnail((480,450),Image.Resampling.LANCZOS)
            image=ImageOps.exif_transpose(im).convert('RGBA')
            image.info.clear()
            buf=io.BytesIO()
            image.save(buf,'WEBP',quality=88)
            return buf.getvalue()
    raise ValueError('找不到封面')

def diagnostics(s,d,images=False):
    st=s.load(d)
    buf=io.BytesIO()
    report={'studio':s.VERSION,'canvas':st.get('canvas'),'steps':st.get('steps'),
            'excluded':s.fidelity.rejected(d,st),'layers':[], 'jobs':{},
            'checks':[i.get('code') for i in (st.get('preview') or {}).get('checks',[])],
            'assets':sorted(k for k in st.get('assets',{}) if k in s.ex.LABELS)}
    preview=st.get('preview') or {}
    report['motion']={k:v for k,v in preview.get('motion',{}).items()
                      if k in ('length','resolved','wind','stride','breeze','acting','follow','poseEyes','lip','blush','nose','transitions')}
    report['poseChecks']=preview.get('poseChecks',{})
    report['poseEyes']=bool(preview.get('poseEyes'))
    report['transitions']=preview.get('transitions',{})
    report['eyeWidth']=preview.get('eyeWidth')
    for l in st.get('layers',[]):
        q=st.get('parts',{}).get(l['name'],{})
        box=q.get('bounds') or l
        report['layers'].append(dict(name=l['name'],box=[box.get(k) for k in ('left','top','w','h')],
           visible=q.get('visible',True),binding=q.get('binding','auto'),edited=bool(q.get('src'))))
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for k in ('auto','polish','master','split','redraw','expr','extra-action-generate'):
            j=s.jobs.get((d,k))
            snap=j.snap() if j else st.get('jobs',{}).get(k,{})
            if snap:report['jobs'][k]=dict(status=snap.get('status'),seconds=snap.get('elapsed'),failed=bool(snap.get('error')))
        if images:
            files=[('master',st.get('master_chosen')),('layers',preview.get('before')),('rig',preview.get('aligned'))]
            for name in ('sit','sleep','dizzy','thinking'):
                files.extend((name,a.get('path')) for a in st.get('assets',{}).get(name,[])[:1] if not a.get('target'))
            for name,file in files:
                if not file:continue
                src=s.safe(d,file)
                if not src.is_file():continue
                im=s.artwork.rgba(src);im.info.clear();im.thumbnail((1024,1024))
                png=io.BytesIO();im.save(png,'PNG');z.writestr(name+'.png',png.getvalue())
        z.writestr('report.json',json.dumps(report,ensure_ascii=False,indent=2))
        z.writestr('README.md','# 形象工坊诊断\n查看 report.json 中的阶段、耗时、失败任务、图层坐标、隔离原因和预览检查。图像版附已有的母版、原始叠图、骨骼站姿和坐下、趴睡、摔晕、思考整图。未包含配置、密钥、提示词或本机路径。\n')
    return buf.getvalue()

def figure_zip(pack, pack_id):
    """Bundle only files used by the current studio runtime, never the project."""
    pack_id=str(pack_id)
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,31}',pack_id) or pack_id in ('coo','kitten','whale','charming-q'):
        raise ValueError('形象包 ID 无效')
    if not pack.is_dir() or pack.is_symlink():raise ValueError('找不到完整形象包')
    root=pack.resolve()
    def source(name):
        path=pack/name
        if path.is_symlink() or path.resolve()!=root/name:raise ValueError('形象包包含不安全的链接')
        if not path.is_file() or not path.stat().st_size:raise ValueError('角色包缺少 '+name+'，请重新合成')
        return path
    manifest=json.loads(source('figure.json').read_text(encoding='utf-8-sig'))
    thumb=f'thumbs/{pack_id}.png'
    if (manifest.get('id')!=pack_id or manifest.get('entry')!='figure.js'
            or manifest.get('model')!='model.json' or manifest.get('thumb')!=thumb
            or any(o.get('thumb',thumb)!=thumb for a in manifest['axes'] for o in a['options'])):
        raise ValueError('角色清单与当前预览不匹配，请重新合成')
    model=json.loads(source('model.json').read_text(encoding='utf-8-sig'))
    textures={part['tex'] for part in model['parts']}
    if model.get('talkMix'):
        textures.add('mouth@mix')
        with Image.open(source('tex/mouth@mix.png')) as im:im.verify()
    if any(not re.fullmatch(r'[a-zA-Z0-9_@-]+',tex) for tex in textures):
        raise ValueError('贴图文件名无效，请重新合成')
    names=['figure.json','figure.js','model.json',thumb]+[f'tex/{tex}.png' for tex in sorted(textures)]
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for name in names:archive.write(source(name),f'{pack_id}/{name}')
    data=buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.testzip() is not None:raise ValueError('角色压缩包校验失败')
    return data
