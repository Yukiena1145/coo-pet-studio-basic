"""Face variants share anchors with the original. Poses have their own ground line."""
from io import BytesIO
import math
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from .artwork import rgba
from . import llm

FACES=dict(neutral="平静",happy="开心",shy="害羞",angry="生气",love="爱心眼",thinking="思考",
           wink="眨单眼",surprised="惊讶",sad="难过",sleepy="犯困",smug="得意",pout="嘟嘴",
           worried="担心",determined="认真",flustered="慌张",scared="害怕",excited="期待",cry="大哭",confused="疑惑")
POSES=dict(sit="坐在地面，双腿屈膝并拢，双臂环抱小腿，双手抱膝，自然睁眼，神情放松",
           dizzy="坐在地面，双臂抱膝，可见的眼睛变成清晰的同方向黑色漩涡眼，晕乎乎的小波浪嘴，微微歪头",
           sleep="趴在地面熟睡，闭着眼，脸枕在交叠的双手上，身体横向舒展，头发自然铺在地面，有尾巴才保留尾巴")
THINKING_POSE=(
    "以原图为底做局部修改，画出站立托腮思考的瞬间。仅调整画面右侧的手臂、袖口和神情。"
    "同侧手肘向下靠近身体，前臂从袖口自然向上，手掌根部轻托同侧下颌，指尖沿脸颊自然弯曲，"
    "手与脸有明确接触，保留原画的手形、手套和简化程度。不要遮挡眼睛、鼻子和嘴。"
    "脸微微靠向手心，眼睛睁开看向斜上方，轻挑单眉，嘴小而闭合。"
    "替换原来下垂的同侧手臂，全身只有两条手臂，另一只手保持原位。"
    "保持原朝向、头顶高度、躯干、腿脚位置及尾巴轮廓，不画问号、气泡或道具。")
FULL_POSES={**POSES,'thinking':THINKING_POSE}
LABELS={**FACES,'talk':'说话口型','sit':'抱膝坐下','dizzy':'摔晕 · 漩涡眼','sleep':'趴地睡觉'}
SPEC=dict(love='保留原本睁开的眼睛、虹膜与瞳孔，甜笑。小爱心由动画添加，不画爱心',happy='自然睁眼，眉梢微扬，开口笑',shy='视线往下，羞涩微笑，红晕',
          angry='双眉向内下压，瞪眼，嘴角向下',thinking='瞳孔往右上看，一边眉毛抬起，抿嘴思考',
          wink='左眼睁开、右眼闭合',excited='眼神明亮，嘴角上扬',sleepy='眼睛微睁，小嘴打哈欠，闭眼由动画控制',
          cry='双眉内侧轻抬，白眼和长泪由动画添加，只画向下弯的小哭嘴，禁止笑嘴，眼泪由动画添加',
          sad='眉头抬起，含泪垂眸，嘴角向下，不画泪滴',confused='一侧挑眉、睁眼、小圆嘴，不画问号',
          flustered='眉毛错开，眼神躲闪，嘴角紧张，不画汗滴',worried='眉头内侧上扬，紧张抿嘴，不画汗滴',
          smug='单眉轻挑，斜眼看向一边，嘴角一高一低',pout='微鼓脸颊，嘟起小嘴',
          scared='眼睛睁大，眉头上扬，小幅张口，不画汗滴',surprised='抬眉，眼睛睁圆，嘴呈小圆形',
          determined='眉头内压，目光坚定，嘴巴抿成短横线')
def list_library():
    return [dict(id=k,label="托腮思考" if k=='thinking' else v,group="pose" if k in FULL_POSES else "expr") for k,v in LABELS.items() if k!='neutral']

def _remove_pose_matte(ar):
    """Clear a large uniform edge matte from a full pose response."""
    alpha=ar[:,:,3]
    if (alpha>20).mean()<.25:return ar
    rgb=ar[:,:,:3].astype(np.int32)
    edge=np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]),axis=0)
    quant=np.clip((edge+8)//16,0,15)
    keys,counts=np.unique(quant[:,0]*256+quant[:,1]*16+quant[:,2],return_counts=True)
    if not len(keys):return ar
    key=int(keys[int(np.argmax(counts))])
    matte=np.array([(key//256)*16+8,((key//16)%16)*16+8,(key%16)*16+8],dtype=np.int32)
    # Very light mattes use the edge-median pass below, which is better at
    # separating white clothing from a light gray background.
    if matte.mean()>220:return ar
    share=float(counts.max())/max(1,len(edge))
    distance=np.sqrt(((rgb-matte)**2).sum(2))
    chroma=rgb.max(2)-rgb.min(2)
    # Keep the threshold tight enough that a white costume inside a light gray
    # matte remains a separate component.
    candidate=(alpha>20)&(distance<=28)&(chroma<=112)
    count,labels,stats,_=cv2.connectedComponentsWithStats(candidate.astype('uint8'),8)
    border=np.unique(np.r_[labels[0],labels[-1],labels[:,0],labels[:,-1]])
    remove=np.zeros(candidate.shape,dtype=bool)
    total=candidate.size
    for idx in set(int(x) for x in border if x):
        x,y,w,h,area=map(int,stats[idx])
        if area<max(64,total*.04) or (w<ar.shape[1]*.2 and h<ar.shape[0]*.2):continue
        if share<.14 and area<total*.12:continue
        remove|=labels==idx
    if remove.any():
        fringe=cv2.dilate(remove.astype('uint8'),np.ones((3,3),np.uint8),iterations=1).astype(bool)
        remove|=fringe&(distance<=52)&(chroma<=125)
        ar[:,:,3][remove]=0
    return ar


def generate(img,prompt,ref):
    data=llm.gen_image(img['base_url'],img['api_key'],img['model'],prompt,image=ref,timeout=img["timeout"],transparent=True)
    if not data:raise ValueError("模型没有返回图像")
    im=rgba(BytesIO(data[0]))
    if max(im.size)>8192: raise ValueError("返回图片过大")
    ar=np.asarray(im).copy()
    ar=_remove_pose_matte(ar)
    alpha=ar[:,:,3]
    if (alpha<20).mean()<.02:
        # Keep the older edge-median pass for very light gray mattes. Its
        # narrow distance preserves white clothes inside the silhouette.
        rgb=ar[:,:,:3].astype(np.int32)
        hsv=cv2.cvtColor(ar[:,:,:3],cv2.COLOR_RGB2HSV)
        edge=np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]),axis=0)
        matte=np.median(edge,axis=0)
        distance=np.sqrt(((rgb-matte)**2).sum(2))
        pale=(hsv[:,:,1]<58)&(hsv[:,:,2]>178)&(distance<26)
        count,cc=cv2.connectedComponents(pale.astype(np.uint8),connectivity=8)
        if count>1:
            border=np.unique(np.r_[cc[0],cc[-1],cc[:,0],cc[:,-1]])
            remove=np.isin(cc,border[border!=0]) & pale
            alpha[remove]=0
    if (alpha<20).mean()<.08 or (alpha>80).mean()<.001:
        raise ValueError("背景不透明或部件为空，已保留上次通过检查的素材")
    alpha[alpha<12]=0
    return Image.fromarray(ar)

def fit(im,size):
    box=im.getbbox()
    if not box:raise ValueError('空图')
    core=im.crop(box)
    ratio=(core.width/core.height)/(size[0]/size[1])
    if not .38<ratio<2.6:raise ValueError("返回内容比例异常，疑似整个人或缺件")
    return core.resize(size,Image.Resampling.LANCZOS)

def _pose_silhouette_check(im, eid):
    """Reject obviously incomplete full pose sheets before they replace a good asset.

    This is deliberately a conservative shape check. It cannot prove that a
    tiny ribbon or tail is semantically correct, so it checks the failures we
    can identify reliably here: empty output, clipped content, implausible
    pose proportions and a nearly empty silhouette.
    """
    alpha=np.asarray(im.getchannel('A'))>60
    ys,xs=np.nonzero(alpha)
    if not len(xs):raise ValueError(f'{LABELS.get(eid,eid)}为空，请重试')
    h,w=alpha.shape
    box=(int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1))
    bw,bh=box[2]-box[0],box[3]-box[1]
    if min(bw,bh)<100:raise ValueError(f'{LABELS.get(eid,eid)}尺寸过小，请重试')
    ratio=bw/bh
    fill=float(alpha.mean())
    if fill<.035:raise ValueError(f'{LABELS.get(eid,eid)}主体过于稀疏，可能缺少身体部件')
    if eid=='sleep' and ratio<.52:
        raise ValueError('睡觉姿势没有形成横向趴睡轮廓，请重试')
    if eid in ('sit','dizzy') and ratio>2.80:
        raise ValueError(f'{LABELS.get(eid,eid)}姿势比例异常，可能缺少下半身')
    if eid=='thinking' and not .30<ratio<1.65:
        raise ValueError('托腮姿势比例异常，疑似缺少完整身体')
    # Keep a small margin around the character. A crop that touches every
    # edge is usually a clipped hand, foot, hair lock or tail.
    edge=max(2,round(min(w,h)*.008))
    touched=sum(bool(x) for x in (alpha[:edge].any(),alpha[-edge:].any(),
                                  alpha[:,:edge].any(),alpha[:,-edge:].any()))
    if touched>=4 and (bw>w*.94 or bh>h*.94):
        raise ValueError(f'{LABELS.get(eid,eid)}贴边并疑似被裁切，请重试')
    return box

def pose(img,eid,ref,lock,out,*,hand='right',extra=''):
    action=FULL_POSES[eid]
    if eid=='thinking' and hand=='left':
        action=action.replace('画面右侧','画面左侧')
    extra=' '.join(str(extra or '').split())[:1200]
    pose_shape={
        'sit':'这是一张完整的坐地整图贴图。角色臀部落地，双腿屈膝并拢，双臂环抱小腿，双手抱膝。身体严格保持参考图头身比例，不能只画上半身，不能站立，不能跪下。',
        'dizzy':'这是一张完整的坐地整图贴图。沿用抱膝坐姿，臀部落地，双腿屈膝并拢，双臂环抱小腿。只把可见的眼睛改成同方向的清晰漩涡眼和晕乎乎的小嘴，不能变成站姿或半身图。',
        'sleep':'这是一张完整的横向趴地整图贴图。身体横向躺在地面，头脸放在交叠的双手上，双腿向后自然伸展，头发自然铺开，有尾巴才画尾巴。不能站立、坐着、跪着或只画头像。',
        'thinking':'这是一张完整的站立整图贴图。只改变一侧手臂为托腮姿势和思考表情，身体、双腿和脚的位置保持站立。'
    }[eid]
    prompt=(f"严格以参考图为同一角色，绘制一张独立完整的透明背景 PNG。保留线条、上色、头身比、发型、"
            f"头饰、鞋袜、服装纹样及所有设定。保留刘海对眼睛的原有遮挡，不补画被遮住的眼睛。没有尾巴的角色禁止添加尾巴。全身完整，四周留白，不裁边，无场景、阴影、字样。"
            f"这张图用于桌宠整张贴图替换，必须把角色完整画在一张图里，不要输出局部、头像、分镜或多个人物。"
            f"仅参考以下外观设定，动作以最后要求为准。\n{lock}\n动作要求\n{pose_shape}\n{action}")
    if extra:
        prompt+=("\n额外动作或道具要求\n"+extra+
                 "\n额外内容只增加动作或小道具，不能改变角色脸型、发型、头饰、服装、尾巴、双腿和画风。"
                 "道具需要有清楚轮廓，不能遮挡脸和关键设定，动作结束后可以隐藏。")
    prompt+=' 保持眼睛的大小和间距。嘴只画很小的细弧线，宽约一只眼睛的四分之一。鼻子隐去或只留一个极淡的小点，不画鼻梁。两颊仅淡淡晕染。'
    if eid=='thinking':
        prompt+='保持原全身构图，双腿笔直并排、同长同粗，双脚方向一致且落在同一水平线。'
    if eid=='dizzy' and 'sit' in ref.name:prompt+='。严格保持参考坐姿、大小和服装，只改变表情。'
    if eid=='dizzy' and 'sit' in ref.name:
        # A tightly cropped sit texture invites clipping on the second edit.
        original=rgba(ref)
        margin=round(max(original.size)*.10)
        canvas=Image.new('RGBA',(original.width+margin*2,original.height+margin*2))
        canvas.paste(original,(margin,margin))
        ref=out/'sit-reference.png'
        canvas.save(ref)
        prompt+='角色周围保持透明留白，不得放大角色。'
    im=generate(img,prompt,ref)
    _pose_silhouette_check(im,eid)
    if eid=='thinking':
        # Ignore isolated stray pixels when measuring the standing height.
        mask=np.asarray(im.getchannel('A'))>60
        rows=np.flatnonzero(mask.sum(1)>=max(3,im.width*.005))
        cols=np.flatnonzero(mask.sum(0)>=max(3,im.height*.005))
        if not rows.size or not cols.size:raise ValueError('托腮图为空，请重试')
        im=im.crop((max(0,int(cols[0])-2),max(0,int(rows[0])-2),int(cols[-1])+3,int(rows[-1])+3))
        if not .30<im.width/im.height<1.65 or (np.asarray(im.getchannel('A'))>60).mean()<.13:
            raise ValueError('托腮图疑似缺少全身，请重试或导入完整站姿 PNG')
    im=im.crop(im.getbbox())
    if min(im.size)<100 or not .35<im.width/im.height<3.6:raise ValueError('整图比例或分辨率异常')
    f=out/(eid+'_full.png');im.save(f)
    if eid=='thinking':return [dict(id=eid,path=f,hand=hand,source='ai-pose')]
    return [dict(id=eid,path=f)]

def make_spiral(size):
    im=Image.new("RGBA",(size,size))
    pts=[]
    for i in range(220):
        a=i*.085;r=size*.44*i/220
        pts.append((size/2+r*math.cos(a),size/2+r*math.sin(a)))
    ImageDraw.Draw(im).line(pts,fill='#442535',width=max(2,size//15),joint='curve')
    return im

def heart():
    im=Image.new('RGBA',(160,160))
    draw=ImageDraw.Draw(im)
    def pt(t):
        return (80+4.7*16*math.sin(t)**3,70-4.6*(13*math.cos(t)-5*math.cos(2*t)-2*math.cos(3*t)-math.cos(4*t)))
    draw.polygon([pt(i*.025) for i in range(252)],fill='#ffb6cb',outline='#ffe5ef',width=5)
    draw.ellipse((29,32,53,54),fill='white')
    return im

def local(pack,by,eid,out):
    assets=[]
    def add(k,im,expand=None,overlay=False):
        f=out/(k+'__'+eid+'.png')
        im.save(f);assets.append(dict(id=eid,path=f,target=k,source='local',expand=expand or [1,1],overlay=overlay))
    def base(k):return rgba(pack/'tex'/(by[k]['tex']+'.png'))
    if eid=='talk':
        im=base('mouth');w,h=im.size
        # A tiny speaking opening. The original lip line remains visible around it.
        ImageDraw.Draw(im).ellipse((w*.34,h*.36,w*.66,h*.68),fill='#8b4c5b')
        add('mouth',im)
        return assets
    if eid=='love':
        for side in 'lr':
            k='iris_'+side
            # Characters may intentionally show a single eye beneath their
            # bangs. Decorate every visible iris and accept that one-eye pose.
            if k not in by:continue
            _,_,w,h=by[k]['box']
            eye=base(k)
            # Keep the original iris visible.  The heart is a pale inset mark,
            # rather than a second oversized eye drawn over the character.
            size=max(1,round(min(eye.size)*.34))
            mark=heart().resize((size,size),Image.Resampling.LANCZOS)
            mark.putalpha(mark.getchannel('A').point(lambda p: round(p*.72)))
            eye.alpha_composite(mark,((eye.width-size)//2,(eye.height-size)//2))
            add(k,eye)
        if not any(a.get('target','').startswith('iris_') for a in assets):
            raise ValueError('缺少可用虹膜层')
    if eid in ['shy','love','flustered','happy','pout'] and 'face' in by:
        add('face',blush(by,.38 if eid=='shy' else .27),overlay=True)
    for k in ('brow_l','brow_r','mouth'):
        if k not in by:continue
        im=base(k)
        if k!='mouth':
            rot={'angry':18,'sad':-13,'thinking':11,'worried':-12,'determined':15,'confused':13}.get(eid,0)
            if not rot:continue
            if k.endswith('r') and eid not in ['thinking','confused']:rot=-rot
            v=im.rotate(rot,resample=Image.Resampling.BICUBIC,expand=True)
            add(k,v,[v.width/im.width,v.height/im.height])
        else:
            add(k,lip_art(eid))
    if not assets: raise ValueError('缺少可用的面部部件')
    return assets

def blush(by,strength=.48):
    im=Image.new('RGBA',(512,512))
    x,y,w,h=by['face']['box']
    for side in 'lr':
        eye=by.get('iris_'+side) or by.get('eyewhite_'+side)
        if not eye:continue
        l,t,a,b=eye['box'];cx=(l+a*.5-x)/w*512;cy=(t+b-y)/h*512+25
        ImageDraw.Draw(im).ellipse((cx-43,cy-13,cx+43,cy+13),fill=(237,119,145,round(78*strength/.48)))
    return im.filter(ImageFilter.GaussianBlur(7))

def facial(img,pack,by,eid,lock,out):
    # Preserve each character's original eyes and redraw only eyebrows and
    # mouth. Exact iris geometry is identity-critical, while image models
    # frequently enlarge eyes beyond their boxes. This keeps eye shape, color,
    # lashes and gaze stable across expressions.
    targets=['brow_l','brow_r','mouth']
    if any(k not in by for k in targets):raise ValueError('眼、眉或嘴缺层，请先修复')
    x0=min(by[k]['box'][0] for k in targets);y0=min(by[k]['box'][1] for k in targets)
    x1=max(by[k]['box'][0]+by[k]['box'][2] for k in targets);y1=max(by[k]['box'][1]+by[k]['box'][3] for k in targets)
    scale=730/max(x1-x0,y1-y0)
    def project(x,y):return (round(512+(x-(x1+x0)/2)*scale),round(512+(y-(y1+y0)/2)*scale))
    ref=Image.new('RGBA',(1024,1024))
    boxes={}
    for k,p in sorted(by.items(),key=lambda kv:kv[1]['z']):
        if k not in ['face',*targets,'eyewhite_l','eyewhite_r','lash_l','lash_r','nose']: continue
        x,y,w,h=p['box']
        u,v=project(x,y);r,b=project(x+w,y+h)
        ref.alpha_composite(rgba(pack/'tex'/(p['tex']+'.png')).resize((max(1,r-u),max(1,b-v))),(u,v))
        boxes[k]=(u,v,r,b)
    f=out/'face-guide.png';ref.save(f)
    prompt=(f"绘制同一角色的{LABELS[eid]}表情差分。只重新绘制两条眉毛和一张嘴，分别与参考脸的原位置对齐。"
            "参考图里已有的眼睛、眼白、虹膜、瞳孔、睫毛和视线方向必须原样保留，不要重新画，不要复制，不要放大眼睛。"
            "眉毛与嘴之间保持分离。只留两条眉和一张嘴，透明 PNG，不要脸皮、头型、头发、背景、文字、鼻子、腮红或身体。"
            "嘴型贴合原脸比例，沿用原画唇线颜色，笔触细、轻、两端收尖，避免粗描边、口红和夸张大嘴。"
            f"表情细节：{SPEC.get(eid,LABELS[eid])}。嘴型细节：{LIP_SPEC[eid]}。角色固定设定如下\n{lock}")
    result=generate(img,prompt,f)
    if not .86<result.width/result.height<1.16:raise ValueError('表情图不是正方形，拒绝强行缩放')
    result=result.resize((1024,1024),Image.Resampling.LANCZOS)
    a=np.asarray(result)[:,:,3]>65
    if a.mean()>.32:raise ValueError("返回了整脸或整图，请单独重试")
    rois={};natural={}
    for k in targets:
        region=[boxes[k]]
        if k.startswith('iris'):
            region += [boxes[m+'_'+k[-1]] for m in ('lash','eyewhite') if m+'_'+k[-1] in boxes]
        l,t,r,b=min(z[0] for z in region),min(z[1] for z in region),max(z[2] for z in region),max(z[3] for z in region)
        natural[k]=(l,t,r,b)
        pad=55 if k=='mouth' else 30
        rois[k]=(max(0,l-pad),max(0,t-pad),min(1024,r+pad),min(1024,b+pad))
    # Give adjacent brow/mouth crops a clean split at their natural landmarks.
    for brow in ('brow_l','brow_r'):
        L,T,R,B=rois[brow]
        lo,hi=natural[brow][3],natural['mouth'][1]
        if hi>lo:
            rois[brow]=(L,T,R,min(B,(lo+hi)//2))
    mask=np.zeros_like(a)
    for l,t,r,b in rois.values():mask[t:b,l:r]=1
    # Models may ignore the instruction and return oversized original-looking
    # eyes. Allow pixels inside the eye area for validation purposes, but never
    # package them. Only brows and mouth are extracted below.
    eye_keepout=np.zeros_like(mask)
    for side in 'lr':
        for key in ('iris_'+side,'eyewhite_'+side,'lash_'+side):
            if key not in boxes:continue
            l,t,r,b=boxes[key];pad=72
            eye_keepout[max(0,t-pad):min(1024,b+pad),max(0,l-pad):min(1024,r+pad)]=1
    face_box=boxes.get('face')
    if face_box:
        l,t,r,b=face_box;pad=90
        eye_keepout[max(0,t-pad):min(1024,b+pad),max(0,l-pad):min(1024,r+pad)]=1
    allowed=mask|eye_keepout
    if (a&~allowed).sum()>.12*a.sum():raise ValueError("出现脸部以外的内容，已拒收")
    assets=[]
    for k,(l,t,r,b) in rois.items():
        piece=result.crop((l,t,r,b))
        box=piece.getchannel('A').point(lambda p:255 if p>55 else 0).getbbox()
        if not box or min(box[2]-box[0],box[3]-box[1])<3: raise ValueError('没有画出 '+k)
        if box[0]<1 or box[1]<1 or box[2]>=piece.width or box[3]>=piece.height:raise ValueError(k+' 超出选区，请重试')
        piece=piece.crop(box)
        _,_,w,h=by[k]['box']
        mult=[piece.width/(w*scale),piece.height/(h*scale)]
        if not .35<mult[0]<2.6 or not .04<mult[1]<6:raise ValueError(k+' 尺寸异常')
        dest=out/(k+'__'+eid+'.png')
        piece.save(dest)
        assets.append(dict(id=eid,target=k,path=dest,expand=mult,source='ai-face'))
    if eid in ['shy','love','happy','flustered'] and 'face' in by:
        file=out/('blush__'+eid+'.png')
        blush(by,.38 if eid=='shy' else .27).save(file)
        assets.append(dict(id=eid,target='face',path=file,overlay=True))
    return assets


# Instructions are about the mouth alone. Eyes, gestures and symbols are rigged separately.
LIP_SPEC = {
    'happy':'浅弧笑嘴，两角略扬，中央留一点断笔，闭口',
    'love':'嘴角稍稍上翘，温柔的含笑小弧，闭口',
    'wink':'一边嘴角比另一边高一点，俏皮地笑',
    'shy':'欲言又止，极小的浅笑，有一点点断笔',
    'surprised':'小幅吸气，微张的窄椭圆小嘴，内侧浅珊瑚色',
    'sad':'轻轻咬住下唇，嘴角略向下，中央很浅的倒弧',
    'angry':'绷紧嘴角，短促的倒弧，轻微不对称',
    'thinking':'抿起的短细线，偏一边轻挑，几乎闭合',
    'confused':'斜向一边微启、像小豆芽的疑问嘴，不画符号',
    'cry':'上缘微颤、两端朝下的小哭嘴，内侧暗豆沙，舌尖只露一点粉色，绝不能是笑嘴',
    'flustered':'尴尬地抿住，略不对称的浅波浪细线',
    'sleepy':'松弛地打小哈欠，纵向微张，柔和浅粉内侧',
    'scared':'上缘拱起、下缘稍微发颤的小口，短小的倒豆形',
    'worried':'两端略垂，中央有个很轻的起伏',
    'determined':'紧抿的短横线，端部收尖',
    'pout':'轻微噘起的两道小弧线，不能画成数字',
    'smug':'单侧嘴角挑起的得意笑，另一端几乎平直',
    'excited':'开心地微张嘴，浅弧形上缘，圆润下缘，浅粉色舌尖'
}

def lip_anchor(by,pack):
    """Measure the ink, not the skin margin that a segmenter sometimes returns."""
    part=by['mouth']
    x,y,w,h=part['box']
    fx,fy,fw,fh=by['face']['box']
    eyes=[by.get('iris_'+s) for s in 'lr']
    centers=[e['box'][0]+e['box'][2]/2 for e in eyes if e]
    gap=abs(centers[1]-centers[0]) if len(centers)==2 else fw*.46
    gap=max(1,min(fw*.65,max(fw*.28,gap)))
    a=np.asarray(rgba(pack/'tex'/(part['tex']+'.png'))).astype(float)
    rgb=a[:,:,:3]; alpha=a[:,:,3]/255
    weights=alpha*np.maximum(0,222-rgb[:,:,1])
    yy,xx=np.nonzero(weights>max(4,weights.max()*.21))
    cx,cy,span=x+w/2,y+h/2,w
    color=(177,102,113)
    if len(xx):
        u0,u1=xx.min(),xx.max()+1
        cx=x+w*(u0+u1)/2/a.shape[1]
        cy=y+h*(yy.min()+yy.max()+1)/2/a.shape[0]
        span=w*(u1-u0)/a.shape[1]
        sample=np.median(rgb[yy,xx],axis=0)
        color=tuple(int(k) for k in np.clip(.52*sample+.48*np.array(color),62,205))
    if not fx+.19*fw<cx<fx+.81*fw or not fy+.57*fh<cy<fy+.96*fh:
        cx=sum(centers)/2 if len(centers)==2 else fx+fw*.54
        cy=fy+fh*.85
    return cx,cy,min(gap*.31,max(gap*.21,span)),color

def lip_art(eid,color=(177,102,113)):
    """Quadratic ink strokes with tapered ends on a transparent square."""
    im=Image.new('RGBA',(384,384))
    d=ImageDraw.Draw(im)
    def stroke(a,b,c,width=7):
        for i in range(101):
            t=i/100; q=1-t
            x,y=[3.84*(q*q*m+2*q*t*n+t*t*o) for m,n,o in zip(a,b,c)]
            r=width*1.92*(.26+.74*math.sin(math.pi*t)**.55)
            d.ellipse((x-r,y-r,x+r,y+r),fill=(*color,235))
    def opened(top,bottom,tongue=False,skew=0):
        pts=[]
        for sign in (1,-1):
            for i in range(101):
                t=sign*(i-50)/50
                pts.append((192+t*151,192+3.84*((top if sign==1 else bottom)*(1-t*t)**.69+skew*t)))
        d.polygon(pts,fill='#edaaa5',outline=color,width=9)
        if tongue:
            y=192+bottom*2.5
            d.ellipse((129,y-20,255,y+14),fill='#ffb4af')
    if eid in ('happy','love','shy','wink','smug'):
        left,right,depth={'happy':(40,38,59),'love':(43,43,57),'shy':(46,43,54),
                          'wink':(48,34,59),'smug':(53,36,55)}[eid]
        stroke((7,left),(47,depth+12),(94,right),9)
    elif eid in ('sad','angry','determined','thinking'):
        ends,mid={'sad':(58,33),'angry':(58,26),'determined':(52,46),'thinking':(52,52)}[eid]
        stroke((9,ends),(53,mid),(90,ends-(7 if eid=='thinking' else 1)),9)
    elif eid in ('worried','flustered','pout'):
        dy=10 if eid=='flustered' else 5
        stroke((9,49),(26,49-2*dy),(48,49))
        stroke((48,49),(70,49+2*dy),(91,46))
    elif eid=='cry': opened(-27,7,False)
    elif eid=='scared':opened(-27,5)
    elif eid=='confused':opened(-8,12,False,-6)
    elif eid=='excited':opened(-5,34,True)
    else:opened(-34,35,True)
    return im.crop(im.getbbox()).resize((192,max(12,round(192*(im.getbbox()[3]-im.getbbox()[1])/(im.getbbox()[2]-im.getbbox()[0])))),Image.Resampling.LANCZOS)

def mouth_only(img,pack,by,eid,out):
    if 'mouth' not in by or 'face' not in by:raise ValueError('缺少脸或嘴图层，无法对齐')
    # Compose a face reference and a separate close-up. Never send the full project.
    ref=Image.new('RGBA',(1024,1024),'#fff8f4')
    x,y,w,h=by['face']['box']; scale=560/max(w,h)
    for k,p in sorted(by.items(),key=lambda pair:pair[1]['z']):
        if k not in ('face','bangs','mouth','nose','eyewear') and not k.startswith(('iris_','lash_','brow_','eyewhite_')):continue
        l,t,a,b=p['box']
        if max(a,b)*scale>4096:continue
        piece=rgba(pack/'tex'/(p['tex']+'.png')).resize((max(1,int(a*scale)),max(1,int(b*scale))))
        ref.alpha_composite(piece,(round(310+(l-x-w/2)*scale),round(515+(t-y-h/2)*scale)))
    mouth=rgba(pack/'tex'/(by['mouth']['tex']+'.png'))
    k=min(320/mouth.width,230/mouth.height)
    mouth=mouth.resize((max(1,int(mouth.width*k)),max(1,int(mouth.height*k))),Image.Resampling.LANCZOS)
    ref.paste('#fff8f4',(628,0,1024,1024));ref.alpha_composite(mouth,(824-mouth.width//2,512-mouth.height//2))
    guide=out/'mouth-guide.png';ref.save(guide)
    prompt=("你是为同一位Q版角色绘制口型差分的原画师。左侧是原脸，右侧是放大的原嘴，只供参考。"
            f"只输出一个独立的{LABELS[eid]}嘴型：{LIP_SPEC[eid]}。"
            "沿用原画的视角、线色、线宽比例和笔触，两端自然收尖，线条有轻重。"
            "嘴巴单独放大居中，宽度约占画布一半，四周完全透明，PNG。"
            "严禁画脸、皮肤底色、眼鼻、手、饰品、符号、文字、背景、阴影、第二张嘴或参考图排版。"
            "不要写实嘴唇、口红、厚黑边或表情包贴纸。")
    im=generate(img,prompt,guide)
    mask=(np.asarray(im)[:,:,3]>38).astype('uint8')
    _,cc,stats,_=cv2.connectedComponentsWithStats(mask)
    if len(stats)<2:raise ValueError('没有识别到有效唇线')
    keep=np.flatnonzero(stats[1:,4]>=max(6,stats[1:,4].max()*.035))+1
    if not 1<=len(keep)<=4:raise ValueError('出现多余五官或多个嘴型，拒绝装入')
    active=np.isin(cc,keep)
    yy,xx=np.nonzero(active)
    box=(int(xx.min()),int(yy.min()),int(xx.max()+1),int(yy.max()+1))
    l,t,r,b=box;ratio=(r-l)/(b-t)
    if min(l,t,im.width-r,im.height-b)<2 or r-l<16 or not .4<ratio<34 or active.mean()>.32:
        raise ValueError('嘴型比例、大小或边界异常，保留原版')
    ar=np.asarray(im).copy()
    ar[cv2.dilate(active.astype('uint8'),np.ones((3,3),np.uint8))==0,3]=0
    skin=(ar[:,:,0]>216)&(ar[:,:,1]>186)&(ar[:,:,2]>148)&(ar[:,:,0]>ar[:,:,2]+0.)
    if skin[active].mean()>.52:raise ValueError('疑似带有大块肤色，请重新绘制透明嘴型')
    dest=out/('mouth__'+eid+'.png')
    Image.fromarray(ar).crop(box).save(dest)
    return [dict(id=eid,target='mouth',path=dest,source='ai-mouth')]

def restore_small_mouth(pack,model,st):
    # A tiny dot sometimes fails the general 10-pixel segmentation gate.
    # Use the source coordinates only if they are truly inside the lower face.
    by={p['id']:p for p in model['parts']}
    if 'face' not in by or 'mouth' in by or not st.get('parts',{}).get('mouth',{}).get('visible',True):return
    layers={v['name']:v for v in st.get('layers',[])}
    m,f=layers.get('mouth'),layers.get('face')
    if not m or not f or m['w']>f['w']*.19 or m['h']>f['h']*.17:return
    u=(m['left']+m['w']*.5-f['left'])/f['w']
    v=(m['top']+m['h']*.5-f['top'])/f['h']
    if not (.22<u<.78 and .56<v<.96):return
    x,y,w,h=by['face']['box']
    model['parts'].append(dict(id='mouth',tex='mouth',parent='headFeat',z=68,grid=[2,2],
                          box=[x+w*(u-.024),y+h*(v-.009),w*.048,h*.018]))
    lip_art('shy').save(pack/'tex/mouth.png')
    model['restoredMouth']=True

def stamp_lips(pack,model,assets):
    """Attach the chosen mouth in rig coordinates, with a small, local fallback."""
    by={p['id']:p for p in model['parts']}
    if 'mouth' not in by or 'face' not in by:return
    cx,cy,span,color=lip_anchor(by,pack)
    model['lipAnchor']=[cx,cy]
    # Account for perspective. A single visible eye is common on side bangs.
    widths=[]
    for side in ('l','r'):
        eye=by.get('eyewhite_'+side) or by.get('iris_'+side)
        if eye:widths.append(eye['box'][2])
    fw=by['face']['box'][2]
    eye=float(np.clip(sum(widths)/len(widths) if widths else fw*.207,fw*.135,fw*.27))
    model['eyeWidth']=round(eye,4)
    # Do not shrink a mouth which was already small. Thin strokes remain
    # legible even when reduced to a few desktop pixels.
    base=by['mouth']['box']
    if base[2]<fw*.38:
        w=min(base[2],eye*.30)
        h=min(base[3],max(eye*.065,w*.22))
        by['mouth']['box']=[cx-w/2,cy-h/2,w,h]
        if model.get('softFace'):
            lip_art('shy',color).save(pack/'tex/mouth.png')
    by_emotion={a['id']:a for a in assets if a.get('target')=='mouth'}
    ai_faces={a['id'] for a in assets if a.get('target','').startswith('iris_') and a['id']!='love'}
    scales=dict(happy=.415,shy=.245,thinking=.178,confused=.185,surprised=.235,
                sleepy=.235,scared=.30,pout=.213,cry=.34,excited=.43,determined=.24,
                love=.355,smug=.328,angry=.285,sad=.235,worried=.23,flustered=.27,wink=.355)
    for eid in LIP_SPEC:
        a=by_emotion.get(eid,{})
        name='mouth@'+eid
        p=by.get(name)
        custom=a.get('source') in ('ai-mouth','ai-face') or (not a.get('source') and eid in ai_faces)
        im=rgba(a['path']) if custom else lip_art(eid,color)
        w=min(eye*scales.get(eid,.29),span)
        h=min(eye*.29,max(eye*.056,w*im.height/im.width))
        # A very tall generated drawing should stay narrow instead of stretching.
        w=min(w,h*im.width/im.height*1.22)
        if p is None:
            p={**by['mouth'],'id':name,'tex':name,'hiddenByDefault':True}
            model['parts'].append(p)
        p['box']=[cx-w/2,cy-h/2,w,h]
        im.thumbnail((192,192),Image.Resampling.LANCZOS)
        im.save(pack/'tex'/(name+'.png'))



def tear_tracks(pack,model):
    # The edge of the jaw determines each tear's length independently.
    parts={p['id']:p for p in model['parts']}
    face=parts.get('face')
    if not face:return
    left,top,w,h=face['box']
    alpha=np.asarray(rgba(pack/'tex'/(face['tex']+'.png')))[:,:,3]
    for i,side in enumerate('lr'):
        iris=parts.get('iris_'+side)
        if not iris:continue
        x,y=model['pivots'].get(('eyeL','eyeR')[i],(0,0))
        diam=min(max(iris['box'][3]*.87,w*.16),w*.244)
        width=diam*.64
        high=top+h-y
        if not (width<high<h*.72 and left<x<left+w):continue
        # Slight taper and a cool, shaded edge. Clip in face coordinates
        # before binding so a turned head never leaks tears onto the dress.
        rows=round(96*high/width)
        yy,xx=np.mgrid[:rows,:96]
        v=(yy+.5)/rows
        u=(xx+.5)/96-.5
        ix=((x+u*width-left)*alpha.shape[1]/w).astype(int)
        iy=((y+v*high-top)*alpha.shape[0]/h).astype(int)
        valid=(ix>=0)&(ix<alpha.shape[1])&(iy>=0)&(iy<alpha.shape[0])
        a=np.zeros_like(yy,dtype=np.uint8)
        a[valid]=alpha[iy[valid],ix[valid]]
        edge=np.abs(u+(.10*v if x>left+w*.5 else -.10*v))
        # Keep the long, white stream readable against pale skin and bright
        # backgrounds. A cool blue-gray rim gives the contour enough contrast
        # without turning the tears into opaque blue stripes.
        shade=np.clip((edge-.30)*14,0,1)*.72+np.clip((v-.45)*2,0,1)*.34
        pixels=np.empty((*a.shape,4),np.uint8)
        pixels[:,:,:3]=255-shade[:,:,None]*np.array([92,104,58])
        pixels[:,:,3]=a*np.clip((.455-edge)*90,0,1)*.99
        if (pixels[:,:,3]>128).mean()<.25:continue
        name='tear_stream_'+side
        Image.fromarray(pixels).save(pack/'tex'/(name+'.png'))
        model['parts'].append(dict(id=name,tex=name,z=63,hiddenByDefault=True,parent='headFeat',
                                   box=[x-width/2,y,width,high],grid=[2,4]))
