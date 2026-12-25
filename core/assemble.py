"""图层 → 可安装的形象包。

几何全部从 See-through 给的坐标推：脚底取所有层最下沿、头顶取最上沿、腰取上衣底、
眼取虹膜中心、肩取袖子上部的有效像素中心。

部件命名改成 Coopanion 那一套（hair_back / bangs / face / torso_up / skirt / leg_l …），
figure.js 里的变形器树按这套名字挂。
"""

from __future__ import annotations

import json
import math
import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

# See-through 层名 -> (部件 id, 父变形器, 网格)
MAP: dict[str, tuple[str, str, list[int]]] = {
    "back hair":  ("hair_back", "hairSway", [8, 12]),
    "front hair": ("bangs",     "bangsSway", [8, 8]),
    "face":       ("face",      "headMid",  [6, 6]),
    "ears":       ("ear_r",     "headMid",  [2, 2]),
    "ears-l":     ("ear_l",     "headMid",  [2, 2]),
    "ears-r":     ("ear_r",     "headMid",  [2, 2]),
    "neck":       ("neck",      "neck",     [3, 3]),
    "headwear":   ("headwear",  "headMid",  [5, 5]),
    "eyebrow-l":  ("brow_l",    "headFeat", [3, 1]),
    "eyebrow-r":  ("brow_r",    "headFeat", [3, 1]),
    "eyelash-l":  ("lash_l",    "eyeL",     [3, 2]),
    "eyelash-r":  ("lash_r",    "eyeR",     [3, 2]),
    "eyewhite-l": ("eyewhite_l", "eyeL",    [3, 3]),
    "eyewhite-r": ("eyewhite_r", "eyeR",    [3, 3]),
    "irides-l":   ("iris_l",    "eyeL",     [3, 3]),
    "irides-r":   ("iris_r",    "eyeR",     [3, 3]),
    "mouth":      ("mouth",     "headFeat", [2, 2]),
    "topwear":    ("torso_up",  "waist",    [6, 6]),
    "bottomwear": ("skirt",     "skirt",    [8, 6]),
    "legwear":    ("legs",      "body",     [4, 10]),
    "footwear":   ("footwear",  "body",     [3, 2]),
    "handwear-l": ("arm_l",     "armFar",  [4, 6]),
    "handwear-r": ("arm_r",     "armNear",   [4, 6]),
}
MAP.update({
    'studio_leg_l':('leg_l','legBack',[4,10]),'studio_leg_r':('leg_r','legFront',[4,10]),
    'tail':('tail','tailBend',[10,8]),'wings':('wings','wings',[8,6]),
    'neckwear':('neckwear','waist',[3,3]),'earwear':('earwear','headMid',[3,4]),
    'eyewear':('eyewear','headFeat',[4,3]),'nose':('nose','headFeat',[2,2]),
    'objects':('objects','waist',[4,4]),'cape':('cape','cape',[6,8]),
    'antenna':('antenna','bowSway',[4,5]),'animalears':('animalears','earSway',[5,4]),
    'hairb':('hair_back','hairSway',[8,12]),'hairf':('bangs','bangsSway',[8,8]),
    'hair':('hair_back','hairSway',[8,12]),
})
MAP['headwear']=('headwear','bowSway',[5,5])

class AssembleError(RuntimeError):
    pass


# 绘制层级：按部件类型写死，不再信 See-through 给的 depth。
# depth 是按整块估出来的，同一张脸上的眼白和虹膜能差出 10，结果虹膜被眼白盖住、
# 蝴蝶结沉到最底下看不见。这几种错误全都由此而来。
Z_FIXED: dict[str, float] = {
    "hair_back": 10,
    "footwear": 14, "foot_l": 14, "foot_r": 14,
    "legs": 18, "leg_l": 18, "leg_r": 18,
    "torso_up": 30,
    "arm_far": 24, "arm_l": 24,
    "skirt": 40,
    "arm_near": 44, "arm_r": 44,
    "neck": 48,
    "face": 50,
    "ear_r": 49.5, "ear_l": 49.5,
    "eyewhite_r": 60, "eyewhite_l": 60,
    "iris_r": 62, "iris_l": 62,
    "lash_r": 64, "lash_l": 64,
    "brow_r": 66, "brow_l": 66,
    "mouth": 68,
    "headwear": 95, "tail": 8, "wings": 6,"cape":7, "eyewear":76,"earwear":78, "neckwear":49,"objects":45,"nose":57,"antenna":96,"animalears":55,
    "bangs": 90,
}


def z_of(pid: str, depth: float | None = None) -> float:
    """部件类型定层级；表里没有的（比如螺旋、替身）才退回 depth。"""
    if pid in Z_FIXED:
        return Z_FIXED[pid]
    base = pid.split("@")[0]
    if base in Z_FIXED:
        return Z_FIXED[base] + (0.5 if "@" in pid else 0)
    if pid.startswith("spiral"):
        return 100.0
    if pid == "sit_pose":
        return 120.0
    return round(50 + (1.0 - (depth or 0.5)) * 30, 2)


def _prepare_vocab(vocab: list[dict], actions: list[dict]) -> None:
    """Keep internal texture IDs separate from Coopanion words (src/packs.ts)."""
    if not any(word["id"] == "flap" for word in vocab):
        vocab.append({"id": "flap", "kind": "motion", "names": {"zh": ["扑腾"], "en": ["flutter"]},
                      "about": {"zh": "轻轻扑腾", "en": "flaps"}, "seconds": 1.6})
    for action in actions:
        word_id = action["id"].replace("action_", "action-", 1)
        vocab.append({"id": word_id, "kind": "motion",
                      "names": {"zh": [action["name"]] + (["喝果汁"] if action.get("sips")==1 else []), "en": [word_id + "-motion"]},
                      "about": {"zh": "角色特色动作", "en": "custom character action"},
                      "seconds": action["seconds"]})

    # IDs and aliases in every language share a single namespace. Reserve
    # even later IDs first, so a user's label cannot shadow another motion.
    used = set()
    for word in vocab:
        key = word.get("id", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", key) or key in used:
            raise AssembleError(f"动作编号无效或重复：{key}")
        used.add(key)

    def unique_alias(raw: str) -> str:
        # INLINE_TAG_MAX counts UTF-16 code units in the host. Ignore a split
        # surrogate at the boundary, and always leave room for the suffix.
        clean = re.sub(r"[,，、\s【】<>＜＞\ufeff\x00-\x1f]", "", raw) or "特色动作"
        encoded = clean.encode("utf-16-le")
        suffix = ""
        index = 1
        while True:
            alias = encoded[:2 * (32 - len(suffix))].decode("utf-16-le", "ignore") + suffix
            if alias not in used:
                used.add(alias)
                return alias
            index += 1
            suffix = f"-{index}"

    for word in vocab:
        word["names"] = {lang: [unique_alias(n) for n in aliases]
                         for lang, aliases in word.get("names", {}).items()}


def build_pack(*, layers_meta: dict, layers_dir: Path, out_dir: Path, pack_id: str,
               name_zh: str, name_en: str = "", top_rig: float = 40.0,
               density: float = 3.2, template_js: Path | None = None,
               expr_sets: list[dict] | None = None) -> dict[str, Any]:
    """Assemble layers into packs/<id>/. Returns a summary dict."""
    raw = layers_meta.get("layers") or layers_meta.get("raw") or []
    if not raw:
        raise AssembleError("没有图层数据（layers.json 是空的）")
    canvas = layers_meta.get("canvas") or [None, None]

    def key_of(L: dict) -> str:
        """Identify the part by its original See-through name, not the user's display label."""
        return L.get("_name") or L.get("name") or ""

    def normalized_layers(source: list[dict]) -> list[dict]:
        """Normalize aliases and combine fragments that share a runtime part.

        Generic ears are assigned by their position.  Other aliases such as
        ``back hair`` and ``hairb`` may describe separate pieces of one runtime
        part.  They are composited in source coordinates so neither layer
        overwrites the other's texture during pack creation.
        """
        face = next((x for x in source if key_of(x) == "face"), None)
        face_mid = ((face["left"] + face["right"]) / 2) if face else (canvas[0] or 0) / 2
        chosen: dict[str, dict] = {}
        areas: dict[str, int] = {}
        for layer in source:
            key = key_of(layer)
            if key in ("ears", "eyebrow", "eyewhite", "eyelash", "irides"):
                mid = (layer.get("left", 0) + layer.get("right", 0)) / 2
                if key == "ears":
                    key += "-l" if mid < face_mid else "-r"
                else:
                    # See-through uses character left (screen right). Prefer
                    # the matching measured iris in projects with swapped labels.
                    peers=[p for p in source if key_of(p) in ('irides-l','irides-r','eyelash-l','eyelash-r')]
                    peer=min(peers,key=lambda p:abs((p['left']+p['right'])/2-mid),default=None)
                    if peer and (peer['left']+peer['right']-2*face_mid)*(mid-face_mid)>0:
                        key += key_of(peer)[-2:]
                    else:
                        key += "-l" if mid >= face_mid else "-r"
            area = max(0, int(layer.get("w", 0))) * max(0, int(layer.get("h", 0)))
            old_area = areas.get(key, -1)
            if key not in chosen or area > old_area:
                chosen[key] = {**layer, "_name": key, "_source_name": key_of(layer)}
                areas[key] = area
            elif area == old_area:
                # Prefer an explicitly named side over the generic alias.
                old_key = chosen[key].get("_source_name") or chosen[key].get("name")
                source_key = key_of(layer)
                if old_key == "ears" and source_key != "ears":
                    chosen[key] = {**layer, "_name": key, "_source_name": source_key}
        grouped: dict[str, list[dict]] = {}
        unassigned: list[dict] = []
        for layer in chosen.values():
            key = key_of(layer)
            if key in MAP:
                grouped.setdefault(MAP[key][0], []).append(layer)
            else:
                unassigned.append(layer)

        merged: list[dict] = list(unassigned)
        for pid, members in grouped.items():
            if len(members) == 1:
                merged.append(members[0])
                continue
            mappings = {(MAP[key_of(layer)][1], tuple(MAP[key_of(layer)][2])) for layer in members}
            if len(mappings) != 1:
                raise AssembleError(f"{pid} 的别名绑定设置不一致，无法安全合并")

            names = [key_of(layer) for layer in members]
            canonical = next((name for name in MAP if MAP[name][0] == pid), names[0])
            left = min(int(layer["left"]) for layer in members)
            top = min(int(layer["top"]) for layer in members)
            right = max(int(layer["right"]) for layer in members)
            bottom = max(int(layer["bottom"]) for layer in members)
            if right <= left or bottom <= top:
                raise AssembleError(f"{pid} 的图层坐标无效")
            composite = Image.new("RGBA", (right - left, bottom - top))
            for layer in sorted(members, key=lambda item: -(item.get("depth") or 0)):
                with Image.open(layer["_src"]) as image:
                    image = image.convert("RGBA")
                expected = (max(1, int(layer["right"] - layer["left"])),
                            max(1, int(layer["bottom"] - layer["top"])))
                if image.size != expected:
                    image = image.resize(expected, Image.Resampling.LANCZOS)
                composite.alpha_composite(image, (int(layer["left"]) - left,
                                                  int(layer["top"]) - top))
            item = {**members[0], "name": canonical, "_name": canonical,
                    "_source_name": canonical, "_source_names": names,
                    "_image": composite, "left": left, "top": top,
                    "right": right, "bottom": bottom,
                    "w": right - left, "h": bottom - top,
                    "depth": max((layer.get("depth") or 0) for layer in members)}
            merged.append(item)
        return merged

    raw = normalized_layers(raw)

    warnings = list(layers_meta.get('warnings',[]))
    for L in raw:
        if key_of(L) not in MAP: warnings.append("未映射的部件 " + key_of(L))
        elif len(L.get("_source_names",[]))>1:
            warnings.append(f"{MAP[key_of(L)][0]} 已合并 {len(L['_source_names'])} 个来源图层，保留各层可见像素")
    usable = [L for L in raw if key_of(L) in MAP]
    if not usable:
        raise AssembleError("这批图层没有一个是认识的部件名")
    usable.sort(key=lambda L: -(L.get("depth") or 0))     # 深度大 = 远，先画

    left = min(L["left"] for L in usable)
    right = max(L["right"] for L in usable)
    top = min(L["top"] for L in usable)
    feet = max((L["bottom"] for L in usable if key_of(L).startswith("studio_leg")),default=max(L["bottom"] for L in usable))
    H = max(1, feet - top)
    S = (256.0 - top_rig) / H
    body = next((L for L in usable if key_of(L)=="topwear"),None)
    X0 = (body["left"]+body["right"])/2 if body else (left + right) / 2.0
    DS = density * S

    def U(x: float) -> float:
        return 128 + (x - X0) * S

    def V(y: float) -> float:
        return 256 - (feet - y) * S

    tex_dir = out_dir / "tex"
    tex_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "thumbs").mkdir(parents=True, exist_ok=True)

    parts: list[dict] = []
    by: dict[str, dict] = {}

    arms=layers_meta.get('arms',{})
    zedit=layers_meta.get('zedit',{})
    garments=[zedit.get(key_of(l),z_of(MAP[key_of(l)][0])) for l in usable
              if key_of(l) in ('topwear','bottomwear')]
    front=max([Z_FIXED['arm_near'],*[z+2 for z in garments]])
    back=min([Z_FIXED['arm_far'],*[z-2 for z in garments]])
    part_counts: dict[str, int] = {}
    for L in usable:
        if L.get("_image") is not None:
            im=L["_image"].copy()
        else:
            with Image.open(L["_src"]) as image:
                im=image.convert("RGBA")
        kname=key_of(L)
        pid, parent, grid = MAP[kname]
        if L.get('_unverified_arm') and kname in ('handwear-l','handwear-r'):
            # A broad splitter fragment may contain a sleeve or dress edge.
            # Keep it at its measured source position and attach it to the
            # body so it cannot swing independently as a false arm.
            parent='waist'
        part_counts[pid]=part_counts.get(pid,0)+1
        if part_counts[pid]>1:
            # Defensive fallback for future mappings that share an id but are
            # intentionally kept as distinct source layers.
            pid=f"{pid}__part{part_counts[pid]}"
            warnings.append(f"{MAP[kname][0]} 的重复图层已分配独立部件，避免纹理覆盖")
        z=z_of(pid,L.get('depth'))
        if "__part" in pid:
            z=z_of(pid.split("__part",1)[0],L.get('depth'))
        if kname in arms:
            role=arms[kname]
            parent='armNear' if role['near'] else 'armFar'
            z=(front if role['near'] else front-1) if role['front'] else back
            if role.get('wave'):grid=[12,36]
        source_names=L.get("_source_names",[kname])
        edited=[(name,zedit[name]) for name in source_names if name in zedit]
        if edited:
            z=edited[0][1]
            if len({value for _,value in edited})>1:
                warnings.append(f"合并的 {MAP[kname][0]} 图层层级设置不一致，已采用 {edited[0][0]} 的设置")
        else:
            z=zedit.get(kname,z)
        if pid in ('ear_l','ear_r'):
            # Keep ear contours behind the shared face plane even in edited projects.
            face_z=zedit.get('face',Z_FIXED['face'])
            if z>=face_z:
                if kname in zedit:warnings.append('普通耳朵的层级已限制在脸后，防止遮挡眼睛')
                z=face_z-.5
        tw, th = max(1, round(im.width * DS)), max(1, round(im.height * DS))
        im.resize((tw, th), Image.LANCZOS).save(tex_dir / f"{pid}.png")
        parts.append({
            "id": pid, "tex": pid,
            "z": z,
            "parent": parent, "grid": grid,
            "box": [round(U(L["left"]), 2), round(V(L["top"]), 2),
                    round(im.width * S, 2), round(im.height * S, 2)],
        })

    by = {p["id"]: p for p in parts}
    if not parts:
        raise AssembleError("一个部件都没生成出来")

    # ---- 晕眩用的螺旋：程序画，不依赖 AI ----
    # kit 的 dizzy 表情给的是 eye.shape='spiral' + rot，我们的包是贴图渲染，
    # 所以预先做两张螺旋图盖在眼睛上，晕的时候显示并旋转，平时隐藏。
    from . import expressions as _ex

    # 两只眼睛画一样大的螺旋：先量两只眼，取平均直径
    eye_dia = []
    for side in ("l", "r"):
        e = by.get(f"iris_{side}") or by.get(f"eyewhite_{side}") or by.get(f"lash_{side}")
        if e:
            eb = e["box"]
            eye_dia.append(min(eb[2], eb[3]))
    # 有人手工提供了更好的螺旋就优先用它，两处路径都找
    spiral_tmpl = None
    for _c in (Path(layers_dir) / "expr" / "spiral_template.png",
               Path(layers_dir).parent / "expr" / "spiral_template.png"):
        if _c.is_file():
            try:
                spiral_tmpl = Image.open(_c).convert("RGBA")
                break
            except Exception:
                spiral_tmpl = None
    dia_px = max(18, int((sum(eye_dia) / len(eye_dia) if eye_dia else 16) * 1.5 / max(S, 1e-6)))

    for side, par in (("l", "eyeL"), ("r", "eyeR")):
        eye = by.get(f"iris_{side}") or by.get(f"eyewhite_{side}") or by.get(f"lash_{side}")
        if not eye:
            continue
        eb = eye["box"]
        sp = (spiral_tmpl.copy() if spiral_tmpl is not None else _ex.make_spiral(max(48, dia_px * 2)))
        sp = sp.resize((max(12, dia_px), max(12, dia_px)), Image.LANCZOS)
        name = f"spiral_{side}"
        sp.save(tex_dir / f"{name}.png")
        top_z = max((p.get("z") or 0) for p in parts if str(p["id"]).startswith(
            ("iris", "eyewhite", "lash", "brow"))) + 6
        cx = eb[0] + eb[2] / 2
        cy = eb[1] + eb[3] / 2
        w_rig = dia_px * S
        parts.append({
            "id": name, "tex": name,
            "z": round(top_z, 2),
            "parent": par, "grid": [4, 4],
            "box": [round(cx - w_rig / 2, 2), round(cy - w_rig / 2, 2),
                    round(w_rig, 2), round(w_rig, 2)],
            "hiddenByDefault": True,     # figure.js 平时不画它
        })
    by = {p["id"]: p for p in parts}

    # Only current, approved assets, never loose files from previous attempts.
    opts=layers_meta.get("settings",{})
    for asset in layers_meta.get('assets',[]):
        key=asset['id']
        im=Image.open(asset['path']).convert('RGBA')
        if not im.getbbox():
            raise AssembleError(key+" 是空图")
        if (key in _ex.FULL_POSES or asset.get('custom_pose')) and not asset.get("target"):
            im=im.crop(im.getbbox())
            settings=opts.get(key,{})
            scale=float(settings.get('scale',1))
            if key=='thinking' or asset.get('custom_pose'):
                # A standing pose keeps the rig's height and sole line. The
                # view expands below to include props extending past either side.
                k=(256-top_rig)/im.height*scale
                if asset.get('custom_pose') and im.width*k > 3*(256-top_rig)*scale:
                    k=3*(256-top_rig)*scale/im.width
                    warnings.append(f"{key} 的道具图过宽，已等比缩小，请检查角色高度")
                feet_mask=np.asarray(im.getchannel('A'))[int(.94*im.height):]>80
                xs=np.flatnonzero(feet_mask.any(axis=0))
                anchor=(int(xs[0])+int(xs[-1])+1)/2 if len(xs) else im.width/2
                legs=[by[n]['box'] for n in ('leg_l','leg_r') if n in by]
                cx=sum(x+w/2 for x,y,w,h in legs)/len(legs) if legs else 128
                x0=cx-anchor*k
            else:
                h0=216*(.48 if key=='sleep' else .77)
                k=min(h0/im.height,246/im.width)*scale
                x0=128-im.width*k/2
            w,h=im.width*k,im.height*k
            box=[x0+settings.get("x",0),256-h+settings.get("y",0),w,h]
            name=key+'_pose'
            part=dict(id=name,tex=name,parent='pose',grid=[3,3],z=120,box=box,hiddenByDefault=True)
        elif key=="talk":
            if 'mouth' in by:
                with Image.open(tex_dir/'mouth.png') as original:
                    im.resize(original.size).save(tex_dir/'mouth@mix.png')
            continue
        else:
            base=asset.get('target')
            if base not in by:
                warnings.append(f"无法应用 {key} 缺少 {base}")
                continue
            orig=by[base]
            name=base+'@'+key
            # Pixels may extend beyond the source (an open smile or a blush).
            x,y,w,h=orig['box']
            mw,mh=asset.get('expand',[1,1])
            box=[x-w*(mw-1)/2,y-h*(mh-1)/2,w*mw,h*mh]
            part={**orig,'id':name,'tex':name,'box':box,'hiddenByDefault':True}
            if base=='face' and asset.get('overlay'):
                part.update(overlay=True,z=57)
        im.resize((max(1,round(box[2]*density)),max(1,round(box[3]*density))),Image.Resampling.LANCZOS).save(tex_dir/(name+'.png'))
        parts.append(part)
    # ---- 关节 ----
    lay = {key_of(L): L for L in usable}
    faceL = lay.get("face") or max(usable, key=lambda L: L["bottom"] - L["top"])
    twL = lay.get("topwear") or faceL
    bwL = lay.get("bottomwear") or lay.get("legwear") or twL
    if 'topwear' not in lay and 'bottomwear' in lay:
        # On a one-piece dress the waist falls between the chin and the hips.
        chin = faceL['bottom']
        hip = min((lay[k]['top'] for k in ('studio_leg_l','studio_leg_r') if k in lay),default=bwL['bottom'])
        if hip>chin and bwL['top'] < chin + .45*(hip-chin):
            twL = {**bwL,'top':chin,'bottom':chin+.65*(hip-chin)}

    def px2rig(xp: float, yp: float) -> list[float]:
        return [round(U(xp), 2), round(V(yp), 2)]

    pivots: dict[str, list[float]] = {
        "body": [128.0, 256.0],
        "waist": px2rig((twL["left"] + twL["right"]) / 2, twL["bottom"]),
        "neck": px2rig((faceL["left"] + faceL["right"]) / 2, faceL["bottom"]),
        "head": px2rig((faceL["left"] + faceL["right"]) / 2,
                       (faceL["top"] + faceL["bottom"]) / 2),
        "legFront": [142.0, px2rig(0, bwL["bottom"])[1]],
        "legBack": [114.0, px2rig(0, bwL["bottom"])[1]],
    }
    for side, key in (("l", "eyeL"), ("r", "eyeR")):
        ir = lay.get(f"irides-{side}")
        if ir:
            pivots[key] = px2rig((ir["left"] + ir["right"]) / 2, (ir["top"] + ir["bottom"]) / 2)
    for src_name in ('handwear-l','handwear-r'):
        hw=lay.get(src_name)
        if hw:
            pid=MAP[src_name][0]
            part=by.get(pid)
            if part and part.get('parent') in ('armNear','armFar'):
                pivot=arms.get(src_name,{}).get('shoulder',[(hw['left']+hw['right'])/2,hw['top']+.16*hw['h']])
                pivots[part['parent']]=px2rig(*pivot)
    # 缺手时按肩点推，别让 figure.js 拿到 undefined
    tw_top = px2rig(0, twL["top"])[1]
    tw_bot = px2rig(0, twL["bottom"])[1]
    shoulder = tw_top + (tw_bot - tw_top) * 0.18
    pivots.setdefault("armNear", [round(128 - 26, 2), round(shoulder, 2)])
    pivots.setdefault("armFar", [round(128 + 26, 2), round(shoulder, 2)])
    for pid, key in (("leg_l", "legBack"), ("leg_r", "legFront")):
        if pid in by:
            b = by[pid]["box"]
            pivots[key] = [round(b[0] + b[2] / 2, 2), round(b[1], 2)]
    pivots.setdefault("eyeL", [round(pivots["head"][0] + 10, 2), pivots["head"][1]])
    pivots.setdefault("eyeR", [round(pivots["head"][0] - 10, 2), pivots["head"][1]])

    fw = faceL["right"] - faceL["left"]
    fh = faceL["bottom"] - faceL["top"]
    head_rect = [round(U(faceL["left"] - fw * 0.15), 1), round(V(faceL["top"] - fh * 0.25), 1),
                 round(U(faceL["right"] + fw * 0.15), 1), round(V(faceL["bottom"] + fh * 0.35), 1)]
    head_rect = [min(head_rect[0], head_rect[2]), min(head_rect[1], head_rect[3]),
                 max(head_rect[0], head_rect[2]), max(head_rect[1], head_rect[3])]

    for n,key in (("tail","tail"),("headwear","bow"),("animalears","animalears")):
        if n in by:
            x,y,w,h=by[n]["box"]
            pivots[key]=[x+w*.5,y+h*.6]
            if n=="tail":
                root=layers_meta.get("tailRoot")
                pivots[key]=px2rig(*root) if root else [x+w*(.9 if x+w/2<128 else .1), y+h*.45]
    wave={}
    for n,arm in arms.items():
        if arm.get('wave'):
            pid=MAP[n][0]
            wave=dict(id=pid,elbow=px2rig(*arm['elbow']),wrist=px2rig(*arm['wrist']))
            break
    view = [min(-14,min(q["box"][0] for q in parts)-14),min(-10,min(q["box"][1] for q in parts)-12),
            max(270,max(q["box"][0]+q["box"][2] for q in parts)+14),max(274,max(q["box"][1]+q["box"][3] for q in parts)+8)]
    model = {
        "units": {"S": round(S, 6), "X0": round(X0, 2), "FEET": feet,
                  "DS": round(DS, 5), "featDS": 1},
        "pivots": pivots,
        "headRect": head_rect,
        "wave":wave,
        "nearArmSide": next((a["side"] for a in arms.values() if a["near"]),"left"),
        "parts": sorted(parts, key=lambda p: p["z"]),
        "view": view,
        "canvas": canvas,
        "schemes": [{"id": "default", "accent": "#f06ba8", "ready": True}],
        "outfits": [{"id": "default"}],
    }
    custom_actions=[]
    for action in layers_meta.get('custom_actions',[]):
        aid=str(action.get('asset_id') or '')
        if not re.fullmatch(r'action_[a-f0-9]{16}',aid):
            continue
        custom_actions.append({
            'id':aid,
            'name':str(action.get('name') or '特色动作')[:80],
            'trigger':str(action.get('trigger') or 'manual'),
            'chance':max(1,min(100,int(action.get('chance') or 18))),
            'seconds':2.4,
        })
        count=action.get('sips')
        if 'grip' in layers_meta.get('actingParts',{}) and count in (1,3):
            custom_actions[-1].update(sips=count,seconds=3.65 if count==1 else 7.65)
    if custom_actions:
        model['customActions']=custom_actions
    if expr_sets:
        model["expressions"] = expr_sets
    (out_dir / "model.json").write_text(json.dumps(model, ensure_ascii=False, indent=1),
                                        encoding="utf-8")

    # ---- 运行时 + 清单 ----
    if not template_js or not template_js.is_file():
        raise AssembleError("缺少运行时模板")
    shutil.copy2(template_js, out_dir/"figure.js")
    manifest=json.loads(template_js.with_suffix('.json').read_text(encoding='utf8'))
    manifest.update(id=pack_id,version=layers_meta.get("studioVersion") or manifest["version"],
                    name={"zh":name_zh,"zh-Hant":name_zh,"en":name_en or name_zh},
                    about={"zh":f"{name_zh} · 形象工坊","en":name_en or pack_id},thumb=f"thumbs/{pack_id}.png",author="pet-studio")
    manifest.pop("credits",None)
    for axis in manifest["axes"]:
        for opt in axis["options"]:opt["thumb"]=manifest["thumb"]
    _prepare_vocab(manifest['vocab'], custom_actions)
    (out_dir/"figure.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=1),encoding="utf8")
    _render_thumb(model, out_dir, pack_id)
    return {"pack_dir": str(out_dir), "parts": len(parts),
            "pivots": pivots, "units": model["units"], "warnings": warnings}


def _render_thumb(model: dict, out_dir: Path, pack_id: str, scale: int = 4) -> Path | None:
    v = model["view"]
    W, H = int((v[2] - v[0]) * scale), int((v[3] - v[1]) * scale)
    plate = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for part in model["parts"]:
        if part.get("hiddenByDefault"): continue
        f = out_dir / "tex" / f"{part['tex']}.png"
        if not f.is_file():
            continue
        im = Image.open(f).convert("RGBA")
        b = part["box"]
        plate.alpha_composite(
            im.resize((max(1, int(b[2] * scale)), max(1, int(b[3] * scale))), Image.LANCZOS),
            (int((b[0] - v[0]) * scale), int((b[1] - v[1]) * scale)))

    bb = plate.getbbox()
    if not bb:
        return None
    crop = plate.crop(bb)
    side = max(crop.width, crop.height)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.alpha_composite(crop, ((side - crop.width) // 2, (side - crop.height) // 2))
    thumb = out_dir / "thumbs" / f"{pack_id}.png"
    sq.resize((160, 160), Image.LANCZOS).save(thumb)
    white = Image.new("RGB", crop.size, (255, 255, 255))
    white.paste(crop, (0, 0), crop)
    white.save(out_dir / "_preview.png")
    return thumb
