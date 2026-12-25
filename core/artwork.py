"""All edits are made on copies, in See-through's square canvas coordinates."""
import math
import re
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageOps
from . import fidelity

def rgba(path):
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGBA")

def square(path, size):
    im = rgba(path)
    return ImageOps.pad(im, tuple(size), method=Image.Resampling.LANCZOS, color=(0,0,0,0))

def crop_mask(im, mask):
    a = np.asarray(im).copy()
    a[:,:,3] = np.minimum(mask, a[:,:,3])
    obj = Image.fromarray(a)
    b = obj.getbbox()
    if not b or (mask>60).sum()<12:
        raise ValueError("选区没有足够的有效像素，请调整范围")
    return obj.crop(b), b

def components(mask,min_area):
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype('uint8'))
    for k in range(1,n):
        x,y,w,h,area = map(int,stats[k])
        if area >= min_area:
            yield (x,y,w,h,area), labels==k

def ornament(master, face):
    # Dark ribbons against brighter hair. Require a broad compact body and a
    # contrasting fastener. Uncertain shapes are left for the paint editor.
    rgb = np.asarray(master)[:,:,:3]
    gray = cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    x,y = face["left"],face["top"]
    w,h=face["w"],face["h"]
    yy,xx=np.indices(gray.shape)
    zone=(yy<y+1.15*h)&(yy>y-.85*h)&(abs(xx-(x+w/2))<1.45*w)
    valid = (np.asarray(master)[:,:,3]>160)&zone
    best=None
    for (l,t,r,b,area),m in components(((gray<137)&(rgb[:,:,0].astype(float)-rgb[:,:,1]<49))&valid,w*h*.025):
        if r<.18*w or b<.16*h or r>1.25*w or b>1.8*h or t+b/2>y+.48*h or t>y+.12*h: continue
        if area/(r*b)<.14: continue
        near=cv2.dilate(m.astype('uint8'),np.ones((29,29),np.uint8))>0
        gold=(rgb[:,:,0]>165)&(rgb[:,:,1]>100)&(rgb[:,:,2]<150)&(rgb[:,:,1].astype(float)-rgb[:,:,2]>18)&near&zone
        gold &= yy<y+.32*h
        if gold.sum()<max(5,w*h*.00025): continue
        score=area
        if best and score<=best[0]: continue
        other=np.zeros_like(m)
        for (a,c,d,e,f),island in components(((gray<137)&(rgb[:,:,0].astype(float)-rgb[:,:,1]<49))&valid, .006*w*h):
            if ((island&near).any() or (gold.any() and cv2.dilate(gold.astype("uint8"), np.ones((49,49),np.uint8))[island].any())) and f < area*4: other |= island
        # Include pale highlights along the edge of a gold clasp.
        warm=(rgb[:,:,0]>190)&(rgb[:,:,1]>125)&(rgb[:,:,0].astype(float)-rgb[:,:,2]>31)&zone
        halo=cv2.dilate(gold.astype("uint8"),np.ones((13,13),np.uint8))>0
        merged=(m|gold|other|(warm&halo)).astype("uint8")
        contours,_=cv2.findContours(merged,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(merged,contours,-1,1,-1)
        best=score,cv2.GaussianBlur(merged*255,(3,3),.55)
    return best[1] if best else None

def quality(im):
    a=np.asarray(im)
    mask=a[:,:,3]>40
    if mask.sum()<18: return False
    rgb=a[:,:,:3][mask].astype(float)
    return not (np.mean(np.ptp(rgb,axis=-1))<37 and rgb.mean()>165)


def feature_expected(lock: str, words: tuple[str, ...]) -> bool:
    """Return whether the character notes positively require a feature.

    Vision notes often contain phrases such as ``无尾巴`` or ``未见头饰``.
    Those must not turn an absent feature into a blocking error.
    """
    text = re.sub(r"\s+", "", lock or "")
    clauses = re.split(r"[，。；;！!？?\n]", text)
    absent = ("无", "没有", "未见", "不含", "缺少", "看不清", "不确定",
              "未发现", "不存在", "未观察到", "没有看到", "看不到", "不明显")
    present = ("有", "带有", "带着", "保留", "长着", "一条", "两条", "长长",
               "明显的", "可见", "粉色", "黑色", "白色", "紫色", "蓝色", "红色", "毛茸茸", "蓬松")
    for clause in clauses:
        for word in words:
            for hit in re.finditer(re.escape(word), clause):
                left = clause[max(0, hit.start() - 12):hit.start()]
                right = clause[hit.end():hit.end() + 8]
                # A bare feature name is too weak to require a layer. Vision
                # notes often mention absent or uncertain features, or use
                # generic checklist wording. Require positive visual evidence.
                if any(neg in left or neg in right for neg in absent):
                    continue
                if any(marker in left or marker in right for marker in present):
                    return True
    return False

def layer(name,im,b,folder):
    path=folder/(name+'.png')
    im.save(path)
    x,y,x2,y2=b
    return dict(name=name,_name=name,_src=path,left=x,top=y,right=x2,bottom=y2,w=x2-x,h=y2-y,depth=.5)

def plane(item, size):
    im=Image.new('RGBA',size)
    im.alpha_composite(rgba(item['_src']),(item['left'],item['top']))
    return im

def cut(im):
    b=im.getbbox()
    if not b or b[2]-b[0]<8: raise ValueError('选区里没有足够的腿部像素，请重新框选一条腿')
    x,y,r,v=b
    cols=(np.asarray(im)[y:v,x:r,3]>64).sum(0)
    u=np.arange(len(cols))/len(cols)
    j=np.argmin(cols+abs(u-.5)*max(cols)*.55+((u<.27)|(u>.73))*max(cols)*3)
    return x+j

def _isolate_legs_below_skirt(im):
    """Remove a wide skirt/hem mistakenly included in the legwear mask.

    See-through may put the lower dress ruffle and both legs in one layer.
    Splitting that image down the middle duplicates half a skirt as each leg.
    Look for a sustained transition from a wide upper silhouette to narrower
    lower columns, then keep only the lower region. Return the input unchanged
    unless the transition is strong enough to be credible.
    """
    a=np.asarray(im.convert('RGBA')).copy()
    mask=a[:,:,3]>60
    ys=np.flatnonzero(mask.any(1))
    if len(ys)<24:return im,False
    first,last=int(ys[0]),int(ys[-1]);height=last-first+1
    if height<32:return im,False
    widths=np.zeros(mask.shape[0],dtype=int)
    for y in range(first,last+1):
        xs=np.flatnonzero(mask[y])
        if len(xs)>=2:widths[y]=int(xs[-1]-xs[0]+1)
    max_width=int(widths.max())
    if max_width<20:return im,False
    low=max(first+int(height*.22),first+8)
    high=min(last-int(height*.18),first+int(height*.72))
    # Require several rows of substantially narrower, non-empty pixels.
    for y in range(low,high+1):
        window=widths[y:min(last+1,y+6)]
        narrow=int(np.count_nonzero((window>0)&(window<max_width*.62)))
        if narrow<5:continue
        upper=widths[max(first,y-10):y]
        upper=upper[upper>0]
        lower=widths[y:min(last+1,y+18)]
        lower=lower[lower>0]
        if not len(upper) or len(lower)<8:continue
        if float(np.median(upper))<max_width*.68:continue
        if float(np.median(lower))>max_width*.66:continue
        # Avoid cutting off a naturally tapered trouser or a narrow skirt.
        if y-first<height*.22 or last-y<height*.18:continue
        # The first narrow row may sit immediately below a final broad hem
        # row because the six-row lookahead straddles the transition.
        a[:y+1,:,3]=0
        return Image.fromarray(a,'RGBA'),True
    return im,False

def _pair_boxes(im):
    """Only split at a real gap. A single shoe must not become two half shoes."""
    # A near-transparent resize fringe can stretch a shoe below the floor.
    if im.mode=='RGBA':
        alpha=np.asarray(im.getchannel('A'))
        if np.any((alpha>0)&(alpha<22)):
            im=im.copy()
            im.putalpha(Image.fromarray(np.where(alpha>=22,alpha,0).astype('uint8')))
    box = im.getbbox()
    if not box:
        return []
    x, y, r, b = box
    if r-x < 8:
        return [box]
    mid = int(cut(im))
    cols = (np.asarray(im.getchannel('A'))[y:b,x:r] > 60).sum(0)
    left, right = cols[:mid-x], cols[mid-x:]
    # Some masks have a thin bridge of colour over the two legs.
    if (min(left.sum(), right.sum()) < max(10, cols.sum() * .12)
            or cols[mid-x] > .18 * min(left.max(), right.max())):
        return [box]
    boxes = []
    for start, stop in ((x,mid),(mid,r)):
        a, top, z, bot = im.crop((start,y,stop,b)).getbbox()
        boxes.append((start+a, y+top, start+z, y+bot))
    return boxes


def _pair_leg_boxes(im):
    """Separate two tall leg silhouettes when their upper edges touch.

    Layer diffusion often joins the inner thighs for a few pixels. The
    general pair detector correctly refuses to split that connected mask,
    but a narrow valley in a tall leg layer is still a safe left/right cut.
    Keep this fallback local to legwear so it cannot bisect a single shoe.
    """
    boxes = _pair_boxes(im)
    if len(boxes) != 1:
        return boxes
    x, y, r, b = im.getbbox() or (0, 0, 0, 0)
    w, h = r-x, b-y
    if h < 1.2*w or w < 24:
        return boxes
    mid = int(cut(im))
    if not x + .35*w <= mid <= x + .65*w:
        return boxes
    alpha = np.asarray(im.getchannel('A'))[y:b, x:r] > 60
    local_mid = mid-x
    halves = (alpha[:, :local_mid], alpha[:, local_mid:])
    if any(side.sum() < alpha.sum()*.28 or side.any(1).sum() < h*.72 for side in halves):
        return boxes
    result = []
    for start, stop in ((x, mid), (mid, r)):
        box = im.crop((start, y, stop, b)).getbbox()
        if not box:
            return boxes
        a, top, z, bot = box
        result.append((start+a, y+top, start+z, y+bot))
    return result


def _shoe_seam(im):
    """Return a measured seam for a side-by-side pair of touching shoes."""
    box = im.getbbox()
    if not box:
        return None
    x, y, r, b = box
    w, h = r-x, b-y
    if w < 1.4*h or w < 80:
        return None
    alpha = np.asarray(im.getchannel('A'))
    # The two shoes overlap in projection. Follow the visible seam from the
    # cuff gap, around the crossing toes, and back between the soles.
    anchors = np.asarray([
        [0, .48], [.10, .47], [.22, .48], [.36, .52], [.50, .57],
        [.64, .59], [.76, .57], [.88, .53], [1, .50],
    ], dtype=np.float32)
    ys = np.arange(y, b, dtype=np.float32)
    seam = np.interp((ys-y)/h, anchors[:, 0], anchors[:, 1])*w+x
    xs = np.arange(w, dtype=np.float32)[None, :]
    left_alpha = alpha[y:b, x:r].copy()
    cut = seam[:, None]-x
    right_alpha = left_alpha.copy()
    left_alpha[xs >= cut] = 0
    right_alpha[xs < cut] = 0
    left = Image.fromarray(left_alpha.astype('uint8'), 'L')
    right = Image.fromarray(right_alpha.astype('uint8'), 'L')
    if min(left.getbbox()[2]-left.getbbox()[0], right.getbbox()[2]-right.getbbox()[0]) < .24*w:
        return None
    result=[]
    for mask in (left, right):
        a, top, z, bot = mask.getbbox()
        result.append((x+a, y+top, x+z, y+bot))
    return x, y, r, b, seam, result


def _split_overlapping_shoes(im):
    seam = _shoe_seam(im)
    return seam[-1] if seam else _pair_boxes(im)


def _shoe_piece(im, side):
    seam = _shoe_seam(im)
    if not seam:
        boxes = _pair_boxes(im)
        if len(boxes) != 2:
            return None
        x, y, r, b = boxes[side]
        return im.crop((x, y, r, b))
    x, y, r, b, edge, boxes = seam
    piece = im.crop((x, y, r, b)).copy()
    a = np.asarray(piece.getchannel('A')).copy()
    xs = np.arange(r-x)[None, :]
    cut = edge[:, None]-x
    a[xs >= cut if side == 0 else xs < cut] = 0
    piece.putalpha(Image.fromarray(a.astype('uint8'), 'L'))
    bx = piece.getchannel('A').getbbox()
    return piece.crop(bx) if bx else None


def _touching_shoes(leg_boxes,shoes,boxes,warn):
    # Only separate a joined silhouette when BOTH cuffs and BOTH soles
    # independently show a gap near the measured midpoint of two ankles.
    if len(boxes)!=1 or set(leg_boxes)!={0,1}:return boxes
    x,y,r,b=boxes[0]
    w,h=r-x,b-y
    if w<38 or h<18 or not .95<w/h<3.4:return boxes
    centers=[(leg_boxes[k][0]+leg_boxes[k][2])/2-x for k in (0,1)]
    if not .08*w<centers[0]<.44*w or not .56*w<centers[1]<.92*w:return boxes
    a=np.asarray(shoes.crop((x,y,r,b)).getchannel('A'))>80
    top=a.argmax(0)
    bottom=a[::-1].argmax(0)
    core=slice(int(.41*w),int(.59*w))
    left=slice(int(.15*w),int(.36*w))
    right=slice(int(.64*w),int(.85*w))
    candidates=np.arange(int(.41*w),int(.59*w))
    cuts=[]
    for edge,depth in ((top,.12),(bottom,.075)):
        border=max(np.median(edge[left]),np.median(edge[right]))
        if np.percentile(edge[core],80)-border<h*depth:return boxes
        cuts.append(candidates[edge[candidates]-border>=h*depth])
    candidates=np.intersect1d(*cuts)
    if len(candidates)<max(2,round(w*.023)):
        # At three-quarter view the near toe can cover the far heel.
        # Accept a short diagonal seam only with two independent, deep
        # notches and a very narrow waist between the two shoes.
        if min(map(len,cuts))<3 or h<36:return boxes
        x1,x2=min(((i,k) for i in cuts[0] for k in cuts[1]),key=lambda p:abs(p[0]-p[1]))
        if abs(x1-x2)>.045*w or top[x1]<.30*h or bottom[x2]<.15*h:return boxes
        if min(a[:,i].sum() for i in cuts[0])>.47*h:return boxes
        candidates=np.array([round((x1+x2)/2)])
    score=top[candidates]+bottom[candidates]-.45*np.abs(candidates-w*.5)
    mid=int(candidates[score.argmax()])
    if min(a[:,:mid].mean(),a[:,mid:].mean())<.36:return boxes
    warn.append('鞋跟相接，已按两处鞋口和鞋底分界拆分，请检查鞋边')
    return [(x,y,x+mid,b),(x+mid,y,r,b)]

def _match_shoes(leg_boxes, shoes, warn, boxes=None):
    """Pair each whole shoe with one nearby ankle in the original canvas."""
    paired = {}
    for shoe in _touching_shoes(leg_boxes,shoes,boxes if boxes is not None else _pair_boxes(shoes),warn):
        x,y,r,b = shoe
        candidates = []
        for side,(lx,ly,lr,lb) in leg_boxes.items():
            lw,lh = lr-lx,lb-ly
            overlap = min(lr,r)-max(lx,x)
            if (overlap < min(lw,r-x)*.24 or y-lb > max(1,lh*.015)
                    or b < lb-.18*lh or b-lb > max(6,lh*.7)
                    or r-x > lw*2.6 or b-y < max(2,lh*.06)):
                continue
            candidates.append((abs((lx+lr)-(x+r)),side))
        candidates.sort()
        if (not candidates or (len(candidates)>1 and
                candidates[1][0]-candidates[0][0] < (r-x)*.5)):
            warn.append('鞋子与脚踝错位、过小或两鞋粘连，未绑定这块鞋层。请对照原图检查或手绘一条带鞋的腿')
            continue
        side = candidates[0][1]
        if side in paired:
            warn.append('两块鞋层指向同一条腿，请检查拆层或手绘一条带鞋的腿')
            continue
        paired[side] = shoe
    return paired


def legs(items,size,folder,settings,warn):
    choice = str(settings.get('side','match'))
    review = dict(mode=choice, selected=None, trimmed=False, shoeSides=[])
    custom = items.get('singleleg')
    torso = items.get('bottomwear') or items.get('topwear') or items.get('face')
    hip = (torso['left']+torso['right'])/2 if torso else size[0]/2
    leg_boxes, options, paired = {}, {}, {}
    shoe_pieces = {}
    shoes_only=False
    if 'legwear' not in items and 'footwear' in items and 'bottomwear' in items:
        shoes=items['footwear']
        hem=items['bottomwear']
        boxes=_pair_boxes(plane(shoes,size))
        if (len(boxes)==2 and shoes['bottom']>=hem['bottom']-size[1]*.03 and
            shoes['top']<=hem['bottom'] and shoes['h']<size[1]*.24 and
            min(box[3]-box[1] for box in boxes)>=.70*shoes['h'] and
            abs(boxes[0][3]-boxes[1][3])<.12*shoes['h']):
            items['legwear']=items.pop('footwear')
            shoes_only=True
            if choice in ('auto','match'):
                choice='both'
                review['mode']='both'
            review.update(underSkirt=True,shoeSides=[0,1])
            warn.append('长裙下仅检测到两侧鞋袜，已按可见鞋袜绑定。未补画被遮挡的腿，请试走检查。')
    if 'legwear' in items:
        raw = plane(items['legwear'],size)
        leg_im, review['trimmed'] = (raw,False) if shoes_only else _isolate_legs_below_skirt(raw)
        if review['trimmed']:
            x,y,r,_ = raw.getbbox()
            raw.crop((x,y,r,leg_im.getbbox()[1])).save(folder/'skirt-cut.png')
            warn.append('已截去腿层上方疑似裙摆的区域。请查看截去的部分，确认裙边没有缺失')
        parts = _pair_leg_boxes(leg_im)
        for i,box in enumerate(parts):
            # A single leg belongs to its original side, even if it is the only option.
            side = i if len(parts)==2 else int((box[0]+box[2])/2 >= hip)
            leg_boxes[side] = box
        if 'footwear' in items and not (custom and choice=='custom'):
            shoes = plane(items['footwear'],size)
            shoe_boxes = _split_overlapping_shoes(shoes)
            paired = _match_shoes(leg_boxes,shoes,warn,shoe_boxes)
            if len(paired)==2:
                shoe_pieces = {side:_shoe_piece(shoes,side) for side in paired}
            review['shoeSides'] = sorted(paired)
            if len(paired)==2 and not shoes_only:
                offsets=[]
                for side,(x,y,r,b) in sorted(paired.items()):
                    pad=max(3,round((b-y)*.14))
                    band=np.asarray(leg_im.crop((x,max(0,y-pad),r,y+pad)))[:,:,3]>90
                    sole=np.asarray(shoes.crop((x,y+(b-y)//2,r,b)))[:,:,3]>90
                    if band.sum()<12 or sole.sum()<12:break
                    offsets.append(round(float((np.where(sole)[1].mean()-np.where(band)[1].mean())/(r-x)),3))
                if len(offsets)==2:
                    review['toeOffsets']=offsets
                    if min(offsets)<.035:
                        warn.append('鞋头可能朝正前方或两脚不一致，请核对鞋尖是否都比脚踝稍靠右')
            for side in leg_boxes.keys()-paired.keys():
                warn.append('画面'+('左','右')[side]+'腿未配到同侧鞋子，请核对鞋层、鞋底或手绘一条带鞋的腿')
        for side,box in leg_boxes.items():
            x,y,r,b = box
            shoe = paired.get(side)
            if shoe:
                x,y,r,b = min(x,shoe[0]),min(y,shoe[1]),max(r,shoe[2]),max(b,shoe[3])
            sample = Image.new('RGBA',(r-x,b-y))
            sample.alpha_composite(leg_im.crop(box),(box[0]-x,box[1]-y))
            if shoe:
                shoe_im = shoe_pieces.get(side) or shoes.crop(shoe)
                sample.alpha_composite(shoe_im,(shoe[0]-x,shoe[1]-y))
            sample.save(folder/('side%d.png'%side))
            options[side] = (sample,(x,y,r,b))

    floor = max((v[1][3] for v in options.values()),default=0)
    if choice=='match' and len(options)==2 and ('footwear' not in items or len(paired)==2):
        # Keep asymmetric patterns when the two complete legs have compatible
        # proportions and a level floor. One clear side still wins over debris.
        (a,lb),(b,rb)=options[0],options[1]
        height=max(a.height,b.height)
        mass=[int((np.asarray(im.getchannel('A'))>90).sum()) for im in (a,b)]
        if (min(a.height,b.height)>=height*.88 and abs(lb[3]-rb[3])<=max(3,height*.065)
                and min(a.width,b.width)>=.63*max(a.width,b.width)
                and max(a.width,b.width)<=height*.74
                and min(mass)>=max(12,.56*max(mass))):
            choice='both'
            review['mode']='both'
    if choice=='both':
        reason = ''
        if len(options)!=2:
            reason = '未分出两条独立的腿'
        elif 'footwear' in items and len(paired)!=2:
            reason = '没有为左右腿分别匹配到完整的鞋子'
        else:
            (left,lb),(right,rb) = options[0],options[1]
            h = max(left.height,right.height)
            if (min(left.height,right.height) < h*.75 or abs(lb[3]-rb[3]) > max(4,h*.2)
                    or min(left.width,right.width) < .45*max(left.width,right.width)):
                reason = '左右腿鞋的尺寸或脚底高度相差过大'
        if reason:
            raise ValueError('无法保留原双腿：'+reason+'。请改用自动选择或选一侧完整的腿鞋复制，也可以手绘单腿')
        templates = [left,right]
        review['selected'] = 'both'
    elif custom and (choice=='custom' or not options):
        custom_im = plane(custom,size)
        custom_box = custom_im.getbbox()
        if not custom_box:
            raise ValueError('手绘单腿为空，请重新框选一条完整的腿和鞋子')
        templates = [custom_im.crop(custom_box)]*2
        floor = custom_box[3]
        review['selected'] = 'custom'
    elif not options:
        warn.append('没有检测到腿部图层，请先拆层，或从母版手绘一条腿作为复制来源')
        return review
    else:
        if len(options)==1:
            warn.append('只检测到一条独立的腿，已按原方向复制为双腿，请检查轮廓是否完整')
        selected = int(choice) if choice in ('0','1') else None
        if selected not in options:
            if choice=='custom':
                warn.append('没有可用的手绘单腿，已改用自动选择')
            elif selected is not None:
                warn.append('选中的那一侧没有可用的腿，已改用自动选择')
            def score(side):
                im = options[side][0]
                area = np.count_nonzero(np.asarray(im.getchannel('A')) > 60)
                return (side in paired, area / im.width**.45)
            selected = max(options,key=score)
        review['selected'] = str(selected)
        templates = [options[selected][0]]*2

    # Both modes publish equal boxes and aligned soles. Preserve differences in
    # horizontal shape by padding narrower shoes, never stretching them sideways.
    orig = [(v[1][0]+v[1][2])/2 for v in options.values()]
    center = (sum(orig)/2 if len(orig)==2 else hip)+int(settings.get('dx',0))
    width = max(im.width for im in templates)
    distance = (orig[1]-orig[0] if len(orig)==2 else width*1.25)+int(settings.get('gap',0))
    distance = max(width+max(2,round(width*.045)),round(distance))
    floor += int(settings.get('dy',0))
    scale = max(.65,min(1.35,float(settings.get('scale',1))))
    height = max(5,round(max(im.height for im in templates)*scale))
    if not shoes_only and width>height*.75:
        warn.append('腿部可能粘连，请在工作台重新选择模板')
    if len(options)==2 and distance>width*2.3:
        warn.append('两腿间距较大，检查是否对准胯部')
    for k in ('legwear','footwear','singleleg'):
        items.pop(k,None)
    for i,n in enumerate(('studio_leg_l','studio_leg_r')):
        im = templates[i]
        resized = im.resize((im.width,height),Image.Resampling.LANCZOS)
        padded = Image.new('RGBA',(width,height))
        padded.paste(resized,((width-im.width)//2,0))
        x = round(center+(i-.5)*distance-width/2)
        items[n] = layer(n,padded,(x,floor-height,x+width,floor),folder)
    return review

ARM_NAMES = ('handwear-l','handwear-r')

def _merge_oversized_nose(items, size, folder, warn):
    """Drop a face-sized fragment mislabeled as a nose from pack assembly."""
    face, nose = items.get('face'), items.get('nose')
    if not face or not nose:
        return
    fw, fh = max(1, face['w']), max(1, face['h'])
    if nose['w'] < fw * .55 and nose['h'] < fh * .55:
        return
    items.pop('nose', None)
    warn.append('“鼻子”图层尺寸接近整张脸，已忽略这个误拆图层，保留原脸部图层')
    return True


def _arm_size_suspicious(item, torso):
    """Reject clothing-sized fragments that the splitter names as arms."""
    if not torso:
        return False
    tw, th = max(1, torso['w']), max(1, torso['h'])
    area_ratio = (item['w'] * item['h']) / (tw * th)
    return item['w'] > tw * .46 or area_ratio > .55 or item['w'] / max(1, item['h']) > .78

def _arm_mismatch(item, image, torso, master=None, size=None):
    """Assess visible pixels, ignoring the splitter's transparent margins."""
    mask = np.asarray(image.getchannel('A')) > 40
    rows = np.flatnonzero(mask.any(1))
    cols = np.flatnonzero(mask.any(0))
    if not len(rows):
        return '没有清晰的手臂轮廓'
    w,h = int(cols[-1]-cols[0]+1),int(rows[-1]-rows[0]+1)
    # A diagonal arm can have a wide bounding box. Measure actual sleeve
    # thickness along its centreline before treating a puff sleeve as cloth.
    thin=False
    if torso and h>=.8*torso['h'] and w/h<.5:
        widths=mask[rows].sum(axis=1)
        thin=(np.median(widths)<.39*torso['w'] and np.percentile(widths,90)<.58*torso['w']
              and mask.sum() < .64*torso['w']*torso['h'])
    if w > .78*h or (not thin and _arm_size_suspicious(dict(w=w,h=h),torso)):
        # Long detached sleeves with visible skin at the cuff are valid arms.
        # The master image can distinguish that case from a large skirt panel.
        if torso and master is not None:
            master_crop = square(master, size)
            master_crop = master_crop.crop((item['left'],item['top'],item['right'],item['bottom']))
            rgb = np.asarray(master_crop.convert('RGBA'))
            skin = ((rgb[:,:,0] > rgb[:,:,2]*1.12) & (rgb[:,:,0] > rgb[:,:,1]*1.04)
                    & (rgb[:,:,3] > 180) & mask)
            if skin.sum() >= max(80, int(mask.sum()*.035)):
                return ''
        return '轮廓过宽或面积接近衣物'
    if len(rows) < h*.72 or mask.sum() < w*h*.13:
        return '轮廓断开或只剩细碎像素'
    if not torso:
        return ''
    tw,th = max(1,torso['w']),max(1,torso['h'])
    top = item['top'] + int(rows[0])
    if h < .28*th or h > 2.65*th:
        return '长度与躯干比例不符'
    if not torso['top']-.4*th <= top <= torso['top']+.65*th:
        return '上端偏离肩部高度'
    # The upper sleeve is a better guide than the hand or the centre of a cuff.
    row = rows[round((len(rows)-1)*.16)]
    shoulder = item['left'] + float(np.median(np.flatnonzero(mask[row])))
    offset = abs(shoulder - (torso['left']+torso['right'])/2)/tw
    if offset > .92:
        return '上端离躯干太远'
    if offset < .11:
        return '位置靠近衣服正中，可能是领带或装饰'
    return ''


def arm_layout(items, size, master, mode='auto', *, parts=None, review=None):
    """Keep the source label for editing. Infer screen side and occlusion separately."""
    torso = items.get('topwear')
    reference = torso or items.get('face')
    mid = (reference['left']+reference['right'])/2 if reference else size[0]/2
    if review is None:
        review = {}
    arms = {}
    for name in ARM_NAMES:
        item = items.get(name)
        if not item:
            continue
        binding = (parts or {}).get(name,{}).get('binding','auto')
        if binding not in ('arm','cloth','auto'):
            binding = 'auto'
        reason = ''
        if binding == 'auto':
            reason = _arm_mismatch(item,rgba(item['_src']),torso,master,size)
        as_cloth = binding=='cloth' or bool(reason)
        if as_cloth:
            # Keep the source pixels at their original position on the torso.
            item['_unverified_arm'] = True
        else:
            item.pop('_unverified_arm',None)
            arms[name] = item
        if binding=='cloth':
            reason = '已手动指定为衣物，随躯干移动，不参与挥手'
        elif binding=='arm':
            reason = '已手动指定为手臂'
        side = 'left' if (item['left']+item['right'])/2 < mid else 'right'
        review[name] = dict(binding=binding,resolved='cloth' if as_cloth else 'arm',
                            reason=reason or '已自动绑定为手臂',side=side)
    if not arms:
        return {}
    outfit=Image.new('RGBA',size)
    for n in ('topwear','bottomwear'):
        if n in items:
            layer=items[n]
            outfit.alpha_composite(rgba(layer['_src']),(layer['left'],layer['top']))
    ref=square(master,size)
    result={}
    for n,l in arms.items():
        box=(l['left'],l['top'],l['right'],l['bottom'])
        arm=np.asarray(rgba(l['_src']),dtype=np.int16)
        fabric=np.asarray(outfit.crop(box),dtype=np.int16)
        source=np.asarray(ref.crop(box),dtype=np.int16)
        # Measure only pixels where clothing, arm and master overlap and differ.
        # Disregard antialiasing, similar colours and transparent margins.
        active=arm[:,:,3]>170
        overlap=active & (fabric[:,:,3]>170) & (source[:,:,3]>180)
        delta=np.abs(fabric[:,:,:3]-source[:,:,:3]).sum(2)-np.abs(arm[:,:,:3]-source[:,:,:3]).sum(2)
        usable=overlap & (np.abs(delta)>39)
        votes=int(usable.sum())
        score=float((delta[usable]>0).mean()) if votes>=max(20,active.sum()*.025) else None

        # The joint is inside the upper sleeve, independent of the hand's extension.
        rows=np.flatnonzero(active.any(1))
        if len(rows):
            row=rows[round((len(rows)-1)*.16)]
            xs=np.flatnonzero(active[row])
            px=l['left']+float(np.median(xs))
            py=l['top']+float(row)
        else:
            px,py=l['left']+l['w']/2,l['top']+l['h']*.16
        def landmark(frac):
            if not len(rows):return [px,l['top']+l['h']*frac]
            row=rows[round((len(rows)-1)*frac)]
            return [l['left']+float(np.median(np.flatnonzero(active[row]))),l['top']+float(row)]
        result[n]=dict(score=score,shoulder=[px,py],elbow=landmark(.56),wrist=landmark(.82))

    order=sorted(result,key=lambda n:result[n]['shoulder'][0])
    for i,n in enumerate(order):
        left=(i==0) if len(order)==2 else result[n]['shoulder'][0]<mid
        result[n]['side']='left' if left else 'right'
        review[n]['side']=result[n]['side']
        # The master faces right. The kit mirrors both the head and the wave.
        result[n]['wave']=n==order[-1]
    # A right-facing character normally has the screen-left arm in front.
    near=order[0]
    if mode in ('left','right'):
        near=next((n for n in order if result[n]['side']==mode),near)
    elif len(order)==2:
        a,b=[result[n]['score'] for n in order]
        if (b if b is not None else .5) - (a if a is not None else .5) > .20:
            near=order[1]
    both=mode=='both' or (mode=='auto' and len(order)==2 and
                         all((r['score'] or 0)>.68 for r in result.values()))
    for n,r in result.items():
        r['near']=n==near
        r['front']=both or r['near']
        if len(order)==1:
            if mode in ('left','right'):r['front']=r['side']==mode
            elif mode=='auto' and r['score'] is not None:r['front']=r['score']>=.32
    return result


def _guard_eye_layers(d,items,parts,folder,warn):
    """Filter eye pixels copied into moving hair or the middle of a hat."""
    face=items.get('face')
    if not face:return
    for name in ('front hair','headwear'):
        layer=items.get(name)
        if not layer:continue
        manual=parts.get(name,{})
        if any(manual.get(k) for k in ('redrawn','bounds','src','keep')):continue
        box=layer.get('rawBox')
        if not box or not layer.get('raw'):continue
        path=(d/layer['raw']).resolve()
        if not path.is_relative_to(d.resolve()) or not path.is_file():continue
        im=rgba(layer['_src'])
        raw=Image.new('RGBA',im.size)
        raw.paste(rgba(path).resize((box['w'],box['h']),Image.Resampling.LANCZOS),
                  (box['left']-layer['left'],box['top']-layer['top']))
        a=np.array(im)
        base=np.asarray(raw)
        active=np.zeros(a.shape[:2],np.uint8)
        covered=0
        for key,eye in items.items():
            if not key.startswith(('eyewhite','irides','eyelash')):continue
            if eye['w']>.5*face['w'] or eye['h']>.5*face['h']:continue
            x=eye['left']-layer['left']
            y=eye['top']-layer['top']
            pad=max(2,round(face['w']*.032))
            cv2.rectangle(active,(x-pad,y-pad),(x+eye['w']+pad,y+eye['h']+pad),255,-1)
            if not key.startswith('irides') or x<0 or y<0:continue
            area=a[y:y+eye['h'],x:x+eye['w']]
            if area.shape[:2]!=(eye['h'],eye['w']):continue
            ref=np.asarray(rgba(eye['_src']))
            mask=(ref[:,:,3]>100)&(area[:,:,3]>160)
            if mask.mean()<.4:continue
            match=np.abs(area[mask,:3].astype('int16')-ref[mask,:3]).mean(1)
            if (match<26).mean()>.60:covered+=1
        if name=='headwear':
            if covered<2:continue
            # Exact copies of both pupils on a foreground accessory identify
            # a flattened face. Remove only the overlap with the face plane.
            mask=Image.new('L',im.size)
            mask.paste(rgba(face['_src']).getchannel('A'),
                (face['left']-layer['left'],face['top']-layer['top']))
            cut=np.asarray(mask)>128
            cut[:max(0,int(face['top']+.30*face['h']-layer['top']))]=False
            a[cut,3]=0
            warn.append('头饰含重复眼睛，已清理遮脸区域，请试播闭眼并核对帽檐')
        else:
            # Revert only around eyes where detail transfer added dark ink.
            change=(active>0)&(a[:,:,3]>50)&((base[:,:,3]<40)|
                (base[:,:,:3].mean(2)-a[:,:,:3].mean(2)>28))
            if not change.any():continue
            patch=cv2.dilate(change.astype('uint8'),np.ones((3,3),np.uint8))>0
            a[patch]=base[patch]
        layer['_src']=folder/(name.replace(' ','-')+'-clean.png')
        Image.fromarray(a).save(layer['_src'])

def _remove_leg_bleed_from_skirt(items,size,folder,warn):
    """Remove warm skin pixels accidentally assigned to the dress layer."""
    skirt=items.get('bottomwear')
    legs=items.get('legwear')
    if not skirt or not legs:
        return
    dress=np.asarray(plane(skirt,size))
    body=np.asarray(plane(legs,size))
    overlap=(dress[:,:,3]>70)&(body[:,:,3]>70)
    rgb=dress[:,:,:3].astype(np.int16)
    skin=(rgb[:,:,0]>150)&(rgb[:,:,1]>78)&(rgb[:,:,0]-rgb[:,:,1]>8)
    skin&=(rgb[:,:,1]-rgb[:,:,2]>2)&(rgb[:,:,0]>rgb[:,:,2]*1.08)
    yy=np.indices(overlap.shape)[0]
    cut=overlap&skin&(yy>=skirt['top']+round(skirt['h']*.38))
    if int(cut.sum())<12:
        return
    alpha=np.asarray(rgba(skirt['_src']).getchannel('A')).copy()
    ys,xs=np.where(cut)
    ys-=skirt['top']
    xs-=skirt['left']
    ok=(ys>=0)&(ys<alpha.shape[0])&(xs>=0)&(xs<alpha.shape[1])
    alpha[ys[ok],xs[ok]]=0
    im=np.asarray(rgba(skirt['_src'])).copy()
    im[:,:,3]=alpha
    path=folder/'skirt-no-leg-bleed.png'
    Image.fromarray(im,'RGBA').save(path)
    skirt['_src']=path
    warn.append('已从裙层移除误拆入的腿部肤色像素，腿层保留为独立部件')

def _clean_eye_base(d,items,parts,folder):
    """Keep lashes on the moving eyelid, including its faint lower rim."""
    face=items.get('face',{})
    manual=parts.get('face',{})
    box=face.get('rawBox')
    if (not box or not face.get('raw') or manual.get('src') or manual.get('bounds')
            or manual.get('redrawn') or face.get('file')==face.get('raw')):return
    f=(d/face['raw']).resolve()
    if not f.is_relative_to(d.resolve()) or not f.is_file():return
    im=rgba(face['_src'])
    raw=Image.new('RGBA',im.size)
    raw.paste(rgba(f).resize((box['w'],box['h']),Image.Resampling.LANCZOS),
              (box['left']-face['left'],box['top']-face['top']))
    mask=np.zeros((im.height,im.width),np.uint8)
    for key,eye in items.items():
        if not key.startswith(('eyewhite','irides','eyelash','eyebrow')):continue
        if eye['w']>im.width*.52 or eye['h']>im.height*.5:continue
        x=eye['left']-face['left']
        y=eye['top']-face['top']
        pad=max(2,round(im.width*.022))
        cv2.rectangle(mask,(x-pad,y-pad),(x+eye['w']+pad,y+eye['h']+pad),255,-1)
    pixels=np.array(im)
    base=np.asarray(raw)
    # Only remove added ink over existing opaque skin. Preserve the outer
    # contour, native blush, the original layer and all user-painted pixels.
    changed=(mask>0)&(base[:,:,3]>230)&(pixels[:,:,3]>210)
    changed&=(base[:,:,:3].mean(2)-pixels[:,:,:3].mean(2)>17)
    if not changed.any():return
    pixels[changed,:3]=base[changed,:3]
    face['_src']=folder/'face-clean.png'
    Image.fromarray(pixels).save(face['_src'])

def prepare(d,st,folder,master):
    folder.mkdir(parents=True,exist_ok=True)
    size=tuple(st['canvas'])
    if len(size)!=2 or not all(size):raise ValueError('旧图层缺少画布坐标，请重新拆层')
    items={}
    warn=[]
    removed=[]
    rejected=fidelity.rejected(d,st)
    for src in st['layers']:
        name=src['name']
        p=st.get('parts',{}).get(name,{})
        if not p.get('visible',True):continue
        if name in rejected:
            removed.append(name)
            if name=='nose' and rejected[name]=='有效像素不足 10 个':
                warn.append('鼻子图层只有少量像素，已跳过该层。原图保留在拆层部件中。')
            else:
                warn.append('已隔离 '+name+'，'+rejected[name])
            continue
        f=(d/(p.get('src') or src['file'])).resolve()
        if not f.is_relative_to(d.resolve()) or not f.is_file():raise ValueError('图层文件缺失 '+name)
        item={**src,**p.get('bounds',{}),'_src':f,'_name':name}
        if min(item['w'],item['h'])<=0:raise ValueError('坐标无效，请重新拆层')
        im=rgba(f)
        if im.size!=(item['w'],item['h']):
            im=im.resize((item['w'],item['h']),Image.Resampling.LANCZOS)
            item=layer(name,im,(item['left'],item['top'],item['right'],item['bottom']),folder)
        alpha = np.asarray(im)[:,:,3] > 40
        if alpha.sum()<10:
            removed.append(name)
            warn.append('已忽略几乎为空的“'+name+'”图层')
            continue
        # Large nominal crops containing only a few isolated pixels are noise,
        # not usable layers. Keep tiny facial details such as a mouth or brow.
        if name in ('objects','wings','tail','cape') and alpha.any():
            count, labels, stats, _ = cv2.connectedComponentsWithStats(alpha.astype('uint8'), 8)
            largest = int(stats[1:, cv2.CC_STAT_AREA].max()) if count > 1 else 0
            if alpha.mean() < .003 and largest < 24:
                warn.append('已忽略几乎为空的“'+name+'”图层碎片')
                removed.append(name)
                continue
        items[name]=item
    if not items: raise ValueError('没有可用部件')
    _remove_leg_bleed_from_skirt(items,size,folder,warn)
    _clean_eye_base(d,items,st.get('parts',{}),folder)
    _guard_eye_layers(d,items,st.get('parts',{}),folder,warn)
    if _merge_oversized_nose(items, size, folder, warn):removed.append('nose')
    manual=st.get('parts',{}).get('headwear',{})
    face=items.get('face')
    hw=items.get('headwear')
    expected=st.get('art',{}).get('character_lock','')
    if face and manual.get('visible',True) and not manual.get('redrawn') and (not hw or not quality(rgba(hw['_src']))):
        raw=square(master,size)
        mask=ornament(raw,face)
        if mask is not None:
            im,b=crop_mask(raw,mask)
            items['headwear']=layer('headwear',im,b,folder)
            items['headwear']['repaired']=True
            warn.append("头饰由母版自动提取，请核对轮廓，可在部件台描边修正")
        elif hw or feature_expected(expected, ('发饰', '蝴蝶结', '头冠', '帽子', '头戴')):
            raise ValueError("角色设定包含头饰，但没有可靠的头饰图层。请在部件台框选头饰后再预览")
    for k in ('tail','wings'):
        if k not in items and feature_expected(expected, ('尾巴',) if k=='tail' else ('翅膀', '翼')):
            warn.append('特征清单写有'+('尾巴' if k=='tail' else '翅膀')+'，但没有对应图层。请看一眼母版；如果角色本来没有这个部件，可忽略此提示')
    for name,item in list(items.items()):
        p=st.get('parts',{}).get(name,{})
        if p.get('eraseFrom') in items and p['eraseFrom']!=name:
            old=items[p['eraseFrom']]
            full=plane(old,size)
            mask=plane(item,size).getchannel('A')
            full.paste((0,0,0,0),(0,0,*size),mask)
            box=full.getbbox()
            if box:items[p['eraseFrom']]=layer(p['eraseFrom'],full.crop(box),box,folder)
            else:
                del items[p['eraseFrom']]
                warn.append('手动选区覆盖了整个 '+p['eraseFrom']+'，合成时已去掉重叠图层。可用版本记录恢复')
    arm_review={}
    arms=arm_layout(items,size,master,st.get('armOrder','auto'),parts=st.get('parts'),review=arm_review)
    for name,decision in arm_review.items():
        if decision['resolved']=='cloth':
            message='“'+name+'”'+decision['reason']
            if decision['binding']=='auto':
                message+='，已自动按衣物保留。如果是手臂，请在部件卡改为手臂'
            warn.append(message)
    if len(arms)==1 and len(arm_review)==1:
        warn.append('仅检测到一条可见手臂，请核对另一侧是否被隐藏或缺层')
    # Projects may provide two complete, already-separated leg-and-shoe layers.
    # Use them directly instead of asking the automatic selector to split them.
    if 'studio_leg_l' in items and 'studio_leg_r' in items:
        leg_review=dict(mode='both',selected='both',trimmed=False,shoeSides=[0,1],shoeMismatch=False)
        for i,n in enumerate(('studio_leg_l','studio_leg_r')):
            item=items[n];f=folder/('side%d.png'%i);plane(item,size).save(f)
    else:
        leg_review=legs(items,size,folder,st.get('legs',{}),warn)
    return dict(armReview=arm_review,legReview=leg_review,canvas=size,layers=list(items.values()),arms=arms,settings=st.get('poses',{}),warnings=warn,removed=removed,
                tailRoot=st.get('tailRoot'),zedit={n:p['z'] for n,p in st.get('parts',{}).items() if p.get('z') is not None})

