"""Low-cost checks and optional eye cels for two versions of the same seated art."""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def _cut(path,limit):
    with Image.open(path) as raw:
        im=raw.convert('RGBA')
        im=im.crop(im.getbbox() or (0,0,im.width,im.height))
        im.thumbnail((limit,limit),Image.Resampling.LANCZOS)
        return np.array(im)


def _palette(im):
    # Work in perceptual colour space. Ignore white mattes, edges and empty pixels.
    rgb=im[:,:,:3]
    mask=(im[:,:,3]>210)&(rgb.min(2)<229)
    if mask.sum()<80:return None
    lab=cv2.cvtColor(rgb,cv2.COLOR_RGB2LAB)[mask].astype('float32')
    # A fixed grid avoids random sampling, and suppresses tiny stray specks.
    keys,counts=np.unique((lab//18).astype('int32')@np.array([256,16,1]),return_counts=True)
    take=counts>=max(2,len(lab)*.0025)
    if not take.any():return None
    k=keys[take]
    tones=np.stack((k//256,(k//16)%16,k%16),axis=1)*18+9
    return tones,counts[take]/counts[take].sum()


def _missing(one,two):
    tones,weights=one
    nearest=np.linalg.norm(tones[:,None]-two[0][None,:],axis=2).min(1)
    return float(weights[nearest>36].sum())


def compare(master,assets):
    reference=_palette(_cut(master,224))
    report={}
    for key,path in assets.items():
        im=_cut(path,224)
        other=_palette(im)
        warnings=[]
        if reference is not None and other is not None:
            if _missing(reference,other)>.31 or _missing(other,reference)>.31:
                warnings.append('palette')
        if key=='sleep' and im.shape[1]<1.10*im.shape[0]:
            warnings.append('upright')
        report[key]=warnings
    return report


def _find_eyes(a,b):
    # The subject must be registered down to individual pixels. Unrelated AI
    # redraws, single-eye poses, occlusion and ambiguous patterns stay static.
    if a.shape!=b.shape or min(a.shape[:2])<200:return []
    h,w=a.shape[:2]
    diff=(cv2.absdiff(a,b).max(2)>40).astype('uint8')
    if not .0007<diff.mean()<.029 or diff[int(.61*h):].mean()>.001:return []
    k=max(1,round(h*.002))
    joined=cv2.dilate(diff,np.ones((2*k+1,2*k+1),'uint8'))
    _,_,stats,_=cv2.connectedComponentsWithStats(joined)
    pairs=[]
    for x,y,r,t,area in stats[1:].tolist():
        if not (.12*h<y<.50*h and .024*h<t<.11*h and .52<r/t<1.55 and area>.35*r*t):continue
        if min(x,w-x-r)<.45*r:continue
        region=b[y:y+t,x:x+r]
        if region[:,:,3].min()<245:continue
        dark=region[:,:,:3].mean(2)<110
        # A bright spiral on a darker iris crosses a horizontal line repeatedly.
        lines=dark[int(.35*t):int(.65*t)]
        if np.median(np.count_nonzero(np.diff(lines,axis=1),axis=1))<6:continue
        if not .28<dark.mean()<.89:continue
        pairs.append((x,y,r,t))
    if len(pairs)!=2:return []
    left,right=sorted(pairs)
    x,y,r,t=left
    u,v,p,q=right
    if not (1.25<(u-x)/max(r,p)<4 and abs(y-v)<.62*max(t,q) and .64<t/q<1.56):return []
    return [left,right]


def _cels(a,b,box,slope):
    x,y,w,h=box
    pad=round(.32*h)
    l,t=x-pad,y-pad
    if min(l,t)<0 or x+w+pad>a.shape[1]:return
    before=a[t:y+h+pad,l:x+w+pad]
    after=b[t:y+h+pad,l:x+w+pad]
    if before[:,:,3].min()<240:return
    height,width=before.shape[:2]
    # Detect the lash rim in both versions. An eroded silhouette or a fringe
    # running through the eye means the patch would erase artwork. Skip it.
    dark=(np.minimum(before[:,:,:3].mean(2),after[:,:,:3].mean(2))<101).astype('uint8')
    _,labels,stats,_=cv2.connectedComponentsWithStats(dark)
    if len(stats)<2:return
    label=1+np.argmax(stats[1:,4])
    u,v,r,s,_=map(int,stats[label])
    if min(u,v,width-u-r,height-v-s)<2 or not (.65*w<r<1.4*w and .65*h<s<1.35*h):return
    hull=cv2.convexHull(cv2.findNonZero((labels==label).astype('uint8')))
    mask=cv2.fillConvexPoly(np.zeros_like(dark),hull,255)
    margin=max(2,round(.082*h))
    mask=cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*margin+1,2*margin+1)))
    ring=(cv2.dilate(mask,np.ones((margin*2+1,)*2,'uint8'))>0)&(mask==0)
    skin=before[:,:,:3][ring]
    skin=skin[(skin.min(1)>150)&(skin.max(1)-skin.min(1)<65)]
    if len(skin)<.09*ring.sum() or not len(skin):return
    # Use sampled colours only. Keep the original full pose untouched.
    yy,xx=np.mgrid[:height,:width]
    cx,cy=u+r*.5,v+s*.5
    shade=np.clip((yy-v)/max(s,1),0,1)[:,:,None]
    lid=np.zeros_like(before)
    lid[:,:,:3]=np.percentile(skin,68,axis=0)*(1-shade)+np.percentile(skin,39,axis=0)*shade
    lid[:,:,3]=cv2.GaussianBlur(mask,(0,0),max(.85,margin*.35))
    ink=tuple(int(k) for k in np.percentile(before[:,:,:3][dark>0],15,axis=0))+(255,)
    z=np.linspace(-1,1,40)
    line=np.round(np.stack((cx+z*r*.46,cy+s*(.19-.18*z*z)+slope*z*r*.46),axis=1)).astype('int32')
    cv2.polylines(lid,[line],False,ink,max(2,round(s*.066)),cv2.LINE_AA)
    # Only lift the spiral inside the pupil. Leave the lashes fixed.
    mx,my=pad+w*.50,pad+h*.51
    radius=round(min(w*.335,h*.34))
    if radius<6:return
    dist=np.hypot(xx-mx,yy-my)/radius
    wheel=after.copy()
    wheel[:,:,3]=(255*np.clip((1-dist)*7,0,1)).astype('uint8')
    return (lid,l,t),(wheel,l,t,l+mx,t+my)


def prepare(pack,model,assets,enabled=True):
    files={a['id']:Path(a['path']) for a in assets
           if a.get('id') in ('sit','sleep','dizzy','thinking') and not a.get('target')}
    if not enabled or not {'sit','dizzy'}<=files.keys():return False
    a,b=(_cut(files[k],1440) for k in ('sit','dizzy'))
    eyes=_find_eyes(a,b)
    if not eyes:return False
    (x,y,r,t),(u,v,p,q)=eyes
    slope=np.clip((v-y+(q-t)*.5)/(u-x+(p-r)*.5),-.4,.4)
    result=[_cels(a,b,eye,slope) for eye in eyes]
    if not all(result):return False
    parts={p['id']:p for p in model['parts']}
    if not {'sit_pose','dizzy_pose'}<=parts.keys():return False
    for i,(lid,wheel) in enumerate(result):
        for key,cell in [('sit',lid),('dizzy',wheel)]:
            im,l,t,*pivot=cell
            x,y,w,h=parts[key+'_pose']['box']
            sx,sy=w/a.shape[1],h/a.shape[0]
            name=key+'_eye_'+str(i)
            part=dict(id=name,tex=name,box=[x+l*sx,y+t*sy,im.shape[1]*sx,im.shape[0]*sy],
                      parent='pose',grid=[2,2],z=121,hiddenByDefault=True)
            if pivot:part['spinPivot']=[x+pivot[0]*sx,y+pivot[1]*sy]
            Image.fromarray(im).save(pack/'tex'/(name+'.png'))
            model['parts'].append(part)
    return True

