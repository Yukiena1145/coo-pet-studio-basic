"""A garment owns its whole-body poses. Only face overlays can be reused."""
import math
import numpy as np
from PIL import Image

def overlays(assets):
    out={}
    for name,group in assets.items():
        keep=[a for a in group if a.get('target') and not a.get('custom_pose')]
        if keep:out[name]=keep
    return out

def controls(b):
    length=b.get('length','auto')
    if length not in ('auto','long','short','free'):raise ValueError('未知下装类型')
    out={'length':length}
    if 'poseEyes' in b:out['poseEyes']=b['poseEyes'] is True
    if 'nose' in b:
        if b['nose'] not in ('auto','original','off','dot'):raise ValueError('未知鼻子样式')
        out['nose']=b['nose']
    if 'transitions' in b:out['transitions']=b['transitions'] is True
    for k,lo,hi in [('lip',55,150),('blush',0,150),('stride',55,125),('wind',0,160),('acting',0,150),('follow',0,150)]:
        if k in ('lip','blush','acting','follow') and k not in b:continue
        val=float(b.get(k,100))
        if not math.isfinite(val) or not lo<=val<=hi:raise ValueError('动作调节超出范围')
        out[k]=round(val)
    return out

def profile(model,st,legs,pack=None):
    """Prefer the rendered hem over text describing a previous costume."""
    settings=controls(st.get('motion',{}))
    boxes={p['id']:p['box'] for p in model['parts'] if not p.get('hiddenByDefault')}
    skirt=boxes.get('skirt')
    mode=settings['length']
    if mode=='auto':
        mode='free'
        if skirt and 'leg_l' in boxes and 'leg_r' in boxes:
            floor=max(sum(boxes[k][1::2]) for k in ('leg_l','leg_r'))
            head=boxes.get('face',[0,0,0,0])
            hem=skirt[1]+skirt[3]
            if pack is not None:
                # Ignore long ribbons at the sides and tiny transparent specks.
                with Image.open(pack/'tex'/'skirt.png') as image:
                    alpha=np.asarray(image.convert('RGBA').getchannel('A'))>100
                h,w=alpha.shape
                rows=np.flatnonzero(alpha[:,int(.25*w):max(int(.75*w),1)].sum(1)>=w*.15)
                if len(rows):hem=skirt[1]+(rows[-1]+1)*skirt[3]/h
            gap=floor-hem
            mode='long' if legs.get('underSkirt') or gap<.23*(floor-head[1]) else 'short'
    return {**settings,'resolved':mode}

def needs_reference(st,preview=None):
    p=preview or st.get('preview') or {}
    return not st.get('wardrobeBase') and (p.get('motion') or {}).get('resolved')=='long'

def make_reference(s,j,d,b):
    st=s.load(d)
    if st.get('wardrobeBase') and s.safe(d,st['wardrobeBase']).is_file():
        return '已保留换装底稿'
    if not st.get('chosen'):raise ValueError('请先选定空手母版')
    src=s.master(d,st)
    j.update(.12,'补画长裙遮挡下的换装底稿')
    c=s.provider('image')
    prompt=('给参考角色画一张用于换装定位的全身单人立绘。锁定原图站姿、头身比例、脸、头发、发饰、鞋子和脚底高度。'
            '用简洁的运动套装替换衣裙，上身穿不透明圆领短袖运动衫，下身穿不透明及膝运动短裤和长袜。'
            '补齐被原有服饰遮挡的双臂、双腿和两只鞋。左右膝踝位置对称，鞋子之间留出清晰空隙。鞋尖跟随身体平行朝画面右前方约15度。'
            '保持原画风，完整穿着，双手空着自然垂下。全身完整，无道具，纯白背景，无文字、裁边或投影。')
    with s.image_gate:
        if j.cancel:raise ValueError('已停止')
        image=s.ex.generate(c,prompt,src)
    s.ex._pose_silhouette_check(image,'thinking')
    if j.cancel:raise ValueError('已停止')
    path=d/'artwork'/s.uid()/'wardrobe.png'
    path.parent.mkdir(parents=True)
    image.save(path)
    def save(cur):
        if s.master(d,cur)!=src:raise ValueError('母版已变更，请重新生成底稿')
        cur['wardrobeBase']=s.rel(d,path)
    s.mutate(d,save)
    return '换装底稿已保存，可在新服饰方案中使用'

def draw_poses(s,j,d,folder,st):
    """Commit after each image to keep successful work through model outages."""
    src=s.master(d,st)
    key=s.digest(src)
    if st.get('poseSource')!=key:
        st['assets']=overlays(st.get('assets',{}))
    st['poseSource']=key
    missing=[k for k in ('sit','sleep','dizzy') if not st['assets'].get(k)]
    if not missing:return
    c=s.provider('image')
    for i,k in enumerate(missing):
        if j.cancel:raise ValueError('已停止，已完成的姿势仍会保留')
        j.update(.12+.68*i/len(missing),'新服饰 · '+s.ex.LABELS[k])
        out=folder/'poses'/s.uid()
        out.mkdir(parents=True)
        ref=src
        if k=='dizzy' and st['assets'].get('sit'):ref=s.safe(d,st['assets']['sit'][0]['path'])
        with s.image_gate:
            if j.cancel:raise ValueError('已停止')
            group=s.ex.pose(c,k,ref,'只保留图中当前服饰和全部配件。'+st.get('brief','')[:480],out)
        st['assets'][k]=[{**a,'path':s.rel(d,a['path'])} for a in group]
        st.pop('preview',None)
        s.save_outfit(d,st['id'],st)
