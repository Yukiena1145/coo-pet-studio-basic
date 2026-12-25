"""原画入库、模型输入与可见像素保护。"""
import io
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image


def cut_black(source):
    """Only key high-confidence, nearly black backdrops. Keep the original separately."""
    im = source.convert('RGBA')
    a = np.array(im)
    if min(im.size) < 32 or a[:,:,3].min() < 250:
        return im, False
    v = a[:,:,:3].max(2)
    edge = np.r_[v[0], v[-1], v[:,0], v[:,-1]]
    if np.mean(edge <= 10) < .8 or sum(int(v[y,x] <= 10) for y in (0,-1) for x in (0,-1)) < 3:
        return im, False
    _, labels, stats, _ = cv2.connectedComponentsWithStats((v <= 12).astype('uint8'), connectivity=4)
    border = np.unique(np.r_[labels[0],labels[-1],labels[:,0],labels[:,-1]])
    areas = stats[:,4]
    bg = np.zeros(len(stats),bool)
    bg[border] = areas[border] >= 8
    bg[0] = False
    mask = bg[labels]
    if not .08 < mask.mean() < .97:
        return im, False
    # Small gaps between strands can be enclosed. Require a near-pure black core
    # and proximity to exterior, keeping interior dark fabric and facial features.
    near = cv2.distanceTransform((~mask).astype('uint8'),cv2.DIST_L2,3)
    holes = np.unique(labels[(near < min(im.size)*.085) & (v<=2)])
    bg[holes] |= (areas[holes] >= max(18, v.size*.000025)) & (areas[holes] < .008*v.size)
    bg[0] = False
    mask = bg[labels]
    a[mask] = 0
    # Estimate foreground brightness one pixel inward to undo black antialiasing.
    dist = cv2.distanceTransform((~mask).astype('uint8'),cv2.DIST_L2,3)
    inner = cv2.dilate(np.where(dist > 1.4, v, 0).astype('uint8'),np.ones((3,3),np.uint8))
    fringe = (dist>0) & (dist<=1.4) & (v<inner*.92)
    opacity = (v[fringe]/inner[fringe]).clip(.15,1)
    a[fringe,:3] = np.rint(a[fringe,:3]/opacity[:,None]).clip(0,255)
    a[fringe,3] = np.rint(255*opacity)
    return Image.fromarray(a), True


def white(im):
    fg = im.convert('RGBA')
    bg = Image.new('RGB',fg.size,'white')
    bg.paste(fg,mask=fg.getchannel('A'))
    return bg


def model_png(path):
    # Comfy LoadImage sends RGB to GenerateLayers, with alpha on a separate port.
    with Image.open(path) as source:
        buf = io.BytesIO()
        white(source).save(buf, 'PNG')
        return buf.getvalue()


@lru_cache(maxsize=512)
def _coverage(path, mtime, size):
    with Image.open(path) as layer:
        a=np.asarray(layer.convert('RGBA'))[:,:,3]
        return int((a>40).sum()),int((a>=150).sum()),a.size


def rejected(project, state):
    """Report invalid parts before building. Respect manually replaced masks."""
    root=project.resolve()
    rejected={}
    layers=state.get('layers') or []
    parts=state.get('parts',{})
    face=next((l for l in layers if l['name']=='face'),None)
    face=parts.get('face',{}).get('bounds') or face
    for l in layers:
        name=l['name']
        p=parts.get(name,{})
        box=p.get('bounds') or l
        if l.get('suspect') and not p.get('src') and not p.get('keep'):
            rejected[name]=l['suspect']
            continue
        if face and name.split('-')[0] in ('eyewhite','eyelash','irides','eyebrow','ears','mouth') and box['h']>.70*face['h'] and box['w']>.64*face['w']:
            rejected[name]='五官范围异常，覆盖了大半张脸'
            continue
        if name=='nose' and face and (box['w']>=.55*face['w'] or box['h']>=.55*face['h']):
            rejected[name]='尺寸接近整张脸，不能当作鼻子'
            continue
        path=(project/(p.get('src') or l['file'])).resolve()
        if not path.is_relative_to(root) or not path.is_file():continue
        stat=path.stat()
        try: count,solid,total=_coverage(path,stat.st_mtime_ns,stat.st_size)
        except OSError:continue
        if count<10:
            rejected[name]='有效像素不足 10 个'
        elif name=='objects' and not p.get('keep') and not p.get('src'):
            if total>1024 and solid < max(10,total*.0005) and count>total*.02:
                rejected[name]='大面积半透明残影，缺少清晰实体'
            elif count<24 and count<total*.003:
                rejected[name]='只剩零散像素'
    return rejected


def _subject(master, side):
    """Register exactly as the splitter does, including odd padding."""
    with Image.open(master) as source:
        im=source.convert('RGBA')
    a=np.array(im)
    if a[:,:,3].min()>248:
        paper=a[:,:,:3].min(2)>=248
        if np.r_[paper[0],paper[-1],paper[:,0],paper[:,-1]].mean()<.80:
            return None
        _,labels=cv2.connectedComponents(paper.astype('uint8'),connectivity=4)
        ids=np.unique(np.r_[labels[0],labels[-1],labels[:,0],labels[:,-1]])
        a[np.isin(labels,ids[ids!=0]),3]=0
        im=Image.fromarray(a)
    n=max(im.size)
    page=Image.new('RGBA',(n,n))
    page.paste(im,((n-im.width)//2,(n-im.height)//2))
    return np.array(page.resize((side,side),Image.Resampling.LANCZOS))


def _recover_ornament(masks,staged,target):
    """Some splits put a pink lock of hair in headwear and omit the actual bow."""
    from . import artwork
    if 'headwear' not in masks or 'front hair' not in masks:return
    face=next((l for l in staged if l['name']=='face'),None)
    if not face:return
    (x,y,r,b),old=masks['headwear']
    if (r-x)*(b-y) > face['w']*face['h']*.6:return
    image=Image.fromarray(target)
    mask=artwork.ornament(image,face)
    if mask is None:return
    area=np.count_nonzero(old[:,:,3]>80)
    if area<20 or np.count_nonzero(mask[y:b,x:r]>80)>.12*area:return
    if np.count_nonzero(mask>80)<max(area*1.5,.08*face['w']*face['h']):return
    # Fill the displaced lock from the master on the bangs layer.
    (l,t,right,bottom),hair=masks['front hair']
    if x<l or r>right or y<t or b>bottom:return
    patch=hair[y-t:b-t,x-l:r-l]
    active=(old[:,:,3]>100)&(target[y:b,x:r,3]>80)
    patch[active]=target[y:b,x:r][active]
    bow,rect=artwork.crop_mask(image,mask)
    masks['headwear']=(rect,np.asarray(bow).copy())
    next(l for l in staged if l['name']=='headwear')['ornamentRecovered']=True

def _clothing_overlap(masks,names,owner,target):
    # An occluded sleeve has its own reconstructed pixels. Sampling the
    # visible skirt onto it would make a piece of the skirt wave with the arm.
    for name in ('handwear-l','handwear-r'):
        if name not in masks:continue
        (x,y,r,b),arm=masks[name]
        group=names.index(name)+1
        for garment in ('bottomwear','topwear'):
            if garment not in masks:continue
            (u,v,d,e),cloth=masks[garment]
            l,t,right,bot=max(x,u),max(y,v),min(r,d),min(b,e)
            if l>=right or t>=bot:continue
            a=arm[t-y:bot-y,l-x:right-x]
            c=cloth[t-v:bot-v,l-u:right-u]
            src=target[t:bot,l:right,:3].astype('int16')
            strip=owner[t:bot,l:right]
            usable=(strip==group)&(a[:,:,3]>115)&(c[:,:,3]>115)
            delta=np.abs(a[:,:,:3]-src).sum(2)-np.abs(c[:,:,:3]-src).sum(2)
            decisive=usable&(np.abs(delta)>40)
            if decisive.sum()>40 and (delta[decisive]>0).mean()>.65:
                strip[usable]=names.index(garment)+1

def restore(root, state, master, dest, upscale=False):
    """Reproject visible master pixels. Occluded pixels stay on their own layers.
    Read exclusively from the chosen master and immutable split, never the pose reference.
    """
    from . import assemble
    w,h=state['canvas']
    if w!=h or w>2048:return None
    with Image.open(master) as im:
        side=max(w,min(1536,max(im.size))) if upscale else w
    target=_subject(master,side)
    if target is None:return None
    alpha=target[:,:,3]
    visible=alpha>=30
    if visible.sum()<100:return None
    excluded=rejected(root,state)
    staged=[]
    masks={}
    order={}
    face=next((l for l in state['layers'] if l['name']=='face'),None)
    if not face:return None
    for layer in state['layers']:
        name=layer['name']
        box=[round(layer[k]*side/w) for k in ('left','top','right','bottom')]
        x,y,r,b=box
        if min(x,y)<0 or max(r,b)>side or x>=r or y>=b:return None
        file=(root/layer['file']).resolve()
        if not file.is_relative_to(root.resolve()):raise ValueError('图层不在项目内')
        with Image.open(file) as im:
            a=np.array(im.convert('RGBA').resize((r-x,b-y),Image.Resampling.LANCZOS))
        item=dict(layer,left=x,top=y,right=r,bottom=b,w=r-x,h=b-y,raw=layer['file'],rawBox={k:val for k,val in zip(('left','top','w','h'),(x,y,r-x,b-y))})
        staged.append(item)
        if name in excluded:continue
        key=name
        if name in ('ears','eyebrow','eyewhite','eyelash','irides'):
            key+='-l' if layer['left']+layer['right'] < face['left']+face['right'] else '-r'
        if key not in assemble.MAP:continue
        hit=a[:,:,3]>100
        if not hit.any():continue
        ref=target[y:b,x:r]
        if name in ('tail','wings','objects','earwear'):
            overlap=(ref[:,:,3][hit]>100).mean()
            match=(np.abs(a[:,:,:3][hit].astype('int16')-ref[:,:,:3][hit]).mean(1)<35).mean()
            if (overlap<.80 and match<.40) or (name=='earwear' and b-y>face['h']*side/w*.95 and match<.34):
                item['suspect']='轮廓或颜色与母版不符，请核对归属'
                continue
        masks[name]=(box,a)
        order[name]=assemble.z_of(assemble.MAP[key][0])
        if name.startswith('handwear'):order[name]=44
        if name=='footwear':order[name]=19
    if 'face' not in masks or not ('topwear' in masks or 'bottomwear' in masks):return None
    _recover_ornament(masks,staged,target)
    owner=np.zeros((side,side),np.uint8)
    names=sorted(masks,key=order.get)
    if len(names)>253:return None
    for i,name in enumerate(names,1):
        (x,y,r,b),a=masks[name]
        threshold=75 if name.startswith(('mouth','eyebrow','nose')) else 115
        owner[y:b,x:r][a[:,:,3]>=threshold]=i
    _clothing_overlap(masks,names,owner,target)
    # White enclosed gaps between a ponytail and the torso are cut off
    # from the outer background. Do not assign those gaps to the nearest leg.
    empty=(owner==0)&(target[:,:,:3].min(2)>=247)
    visible &= ~empty
    coverage=(owner[visible]>0).mean()
    if coverage<.64:return None
    # Where a long dress has been omitted in the middle, never paint it on
    # back hair. Interpolate its span only between measured garment boundaries.
    if 'topwear' in masks and 'bottomwear' in masks:
        (x,y,r,b),_=masks['topwear']
        (l,t,right,bottom),_=masks['bottomwear']
        if t>b and t-b<.35*side and l<r and right>x:
            for row in range(b,t):
                f=(row-b)/(t-b)
                strip=owner[row,round(x*(1-f)+l*f):round(r*(1-f)+right*f)]
                strip[np.isin(strip,[0]+[idx for idx,n in enumerate(names,1) if n in ('back hair','hairb','hair')])]=names.index('bottomwear')+1
    # Assign gaps near the silhouette to the nearest broad, stationary component.
    wide=[i for i,n in enumerate(names,1) if n in ('front hair','back hair','headwear','bottomwear','topwear','hair','hairb','hairf')]
    seed=np.isin(owner,wide)&visible
    if not seed.any():return None
    gap=(owner==0)&visible
    dist,labels=cv2.distanceTransformWithLabels((~seed).astype('uint8'),cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_PIXEL)
    lookup=np.zeros(labels.max()+1,np.uint8)
    lookup[labels[seed]]=owner[seed]
    fill=gap&(dist<side*.045)
    # Outline gaps close to extremities belong to that moving part. Do not
    # glue a wrist or a one-pixel outline of a stocking onto the skirt.
    moving=[i for i,n in enumerate(names,1) if n in ('legwear','footwear','handwear-l','handwear-r')]
    move_seed=np.isin(owner,moving)&visible
    if move_seed.any():
        nearby,ids=cv2.distanceTransformWithLabels((~move_seed).astype('uint8'),cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_PIXEL)
        source=np.zeros(ids.max()+1,np.uint8)
        source[ids[move_seed]]=owner[move_seed]
        edge=gap&(nearby<side*.008)&(nearby<dist)
        for idx in moving:
            name=names[idx-1]
            (x,y,r,b),_=masks[name]
            region=np.s_[y:b,x:r]
            active=edge[region]&(source[ids[region]]==idx)
            owner[region][active]=idx
        fill &= ~edge
    # Keep new material close to the supporting mask. A chain of isolated
    # antialiasing pixels cannot by itself extend a large clothing layer.
    fill &= (dist<side*.007)|(cv2.boxFilter(gap.astype('float32'),-1,(9,9))>.28)
    owner[fill]=lookup[labels[fill]]
    dest.mkdir(parents=True,exist_ok=True)
    count=0
    for index,item in enumerate(staged):
        name=item['name']
        if name not in masks:continue
        (x,y,r,b),a=masks[name]
        group=names.index(name)+1
        # Keep tiny expression masks separate so that blinks and lip sync
        # can still reveal clean underlying skin.
        feature=name.split('-')[0] in ('mouth','irides','eyelash','eyebrow','eyewhite','nose','ears')
        use=(owner==group)&visible
        if feature:
            if name.startswith(('irides','eyelash','eyewhite','eyebrow')) and 'front hair' in masks:
                hit=a[:,:,3]>100
                occluded=(owner[y:b,x:r][hit]==names.index('front hair')+1).mean()
                ref=target[y:b,x:r]
                match=(np.abs(a[hit,:3].astype('int16')-ref[hit,:3]).mean(1)<35).mean()
                if occluded>.90 or (occluded>.71 and match<.30):
                    item['suspect']='刘海已遮住该部位，避免重复露出'
                    continue
        elif name not in ('legwear','footwear','handwear-l','handwear-r','headwear'):
            # Bleed two pixels below adjacent layers to close sampling seams.
            rim=cv2.dilate(use.astype('uint8'),np.ones((3,3),np.uint8)).astype(bool)
            above=[i for i,k in enumerate(names,1) if i>group and k.split('-')[0] not in ('eyelash','eyewhite','irides','eyebrow','mouth','nose')]
            if name not in ('back hair','hairb','hair'):
                use |= rim & visible & np.isin(owner,[i for i in above if i not in moving])
        bounds=cv2.boundingRect(use.astype('uint8'))
        if bounds[2] and bounds[3]:
            u,v,d,e=bounds
            u,v,d,e=min(x,u),min(y,v),max(r,u+d),max(b,v+e)
        else:u,v,d,e=x,y,r,b
        pix=np.zeros((e-v,d-u,4),np.uint8)
        pix[y-v:b-v,x-u:r-u]=a
        # Preserve the model's hidden painting where it is covered by a
        # different foreground layer. Never extend it beyond the silhouette.
        if name not in ('handwear-l','handwear-r','legwear'):
            pix[:,:,3]=np.minimum(pix[:,:,3],alpha[v:e,u:d])
        take=use[v:e,u:d]
        if feature:
            # Sample only the opaque core, leaving soft lines untouched.
            take &= pix[:,:,3]>176
            pix[take,:3]=target[v:e,u:d][take,:3]
        else:
            pix[take]=target[v:e,u:d][take]
            fringe=(pix[:,:,3]>0)&(pix[:,:,3]<115)&visible[v:e,u:d]
            fringe &= take
            pix[fringe,:3]=target[v:e,u:d][fringe,:3]
        if name in ('bottomwear','topwear','back hair','front hair','footwear','legwear','handwear-l','handwear-r'):
            # Keep disconnected real ornaments but drop isolated fine specks.
            n,cc,stats,_=cv2.connectedComponentsWithStats((pix[:,:,3]>26).astype('uint8'),8)
            small=stats[:,cv2.CC_STAT_AREA]<max(6,side*side*.000025)
            small[0]=False
            pix[small[cc],3]=0
        if not np.any(pix[:,:,3]>40):continue
        path=dest/(str(index)+'.png')
        Image.fromarray(pix).save(path)
        item.update(file=path.relative_to(root).as_posix(),left=u,top=v,right=d,bottom=e,w=d-u,h=e-v)
        count+=1
    return dict(canvas=[side,side],layers=staged,detailReport=dict(
        count=count,sourceSize=w,message=f'已按选定母版回填 {count} 层可见纹理 · {side} px 画布。遮挡区域沿用模型推测，请核对刘海、袖口和裙边。'))

