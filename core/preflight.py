"""Preview-only comparisons and checks against the actual exported textures."""
import numpy as np
from PIL import Image

from . import artwork, assemble


def compare_layers(project, state, destination):
    """Before edits, leg pairing or rig placement. Keep the original canvas ratio."""
    size = tuple(state['canvas'])
    image = Image.new('RGBA', size)
    layers = [l for l in state['layers'] if not l.get('custom')]
    def order(layer):
        if layer.get('depth') is not None:
            return -float(layer['depth'])
        name = assemble.MAP.get(layer['name'])
        # A separate shoe should cover the ankle in the source composite.
        if layer['name']=='footwear':
            return assemble.z_of('legs') + 1
        return assemble.z_of(name[0]) if name else 0
    for layer in sorted(layers, key=order):
        path = (project / (layer.get('raw') or layer['file'])).resolve()
        if not path.is_relative_to(project.resolve()) or not path.is_file():
            return False
        part = artwork.rgba(path)
        layer=layer.get('rawBox',layer)
        width, height = int(layer['w']), int(layer['h'])
        if min(width, height) <= 0:
            continue
        if part.size != (width, height):
            part = part.resize((width, height), Image.Resampling.LANCZOS)
        image.alpha_composite(part, (int(layer['left']), int(layer['top'])))
    image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    image.save(destination)
    return True


def compare_stance(pack, model, destination):
    """Place final rig textures on the same scale as the unedited layers."""
    units = model['units']
    width, height = model['canvas']
    scale = min(1, 1024 / max(width, height))
    plate = Image.new('RGBA', (round(width*scale), round(height*scale)))
    for part in model['parts']:
        if part.get('hiddenByDefault'):
            continue
        x, y, w, h = part['box']
        px = round((units['X0'] + (x-128)/units['S'])*scale)
        py = round((units['FEET'] + (y-256)/units['S'])*scale)
        size = tuple(max(1, round(k/units['S']*scale)) for k in (w,h))
        with Image.open(pack/'tex'/(part['tex']+'.png')) as im:
            plate.alpha_composite(im.convert('RGBA').resize(size, Image.Resampling.LANCZOS), (px,py))
    plate.save(destination)


def covers_body(pack, by, key):
    """Check actual alpha between chin and legs, not just the garment's name or bounds."""
    part = by.get(key)
    if not part or part.get('hiddenByDefault'):
        return False
    fx, fy, fw, fh = by['face']['box']
    chin = fy + fh
    hip = min(by[k]['box'][1] for k in ('leg_l', 'leg_r'))
    x, y, w, h = part['box']
    if min(w, h) <= 0:
        return False
    with Image.open(pack / 'tex' / (part['tex'] + '.png')) as image:
        alpha = np.asarray(image.convert('RGBA').getchannel('A')) > 40
    # Sample the central span of the character. A narrow collar, hem or a
    # full-canvas PNG containing only a few dots cannot count as a torso.
    rows = y + (np.arange(alpha.shape[0]) + .5) * h / alpha.shape[0]
    cols = x + (np.arange(alpha.shape[1]) + .5) * w / alpha.shape[1]
    centre = fx + fw / 2
    span = max(hip - chin, fh * .12)
    zone = (rows >= chin - .08 * span) & (rows <= chin + .85 * span)
    middle = np.abs(cols - centre) <= fw * .38
    widths = alpha[zone][:, middle].sum(axis=1) * w / alpha.shape[1]
    coverage = np.count_nonzero(widths >= fw * .075) * h / alpha.shape[0]
    return coverage >= span * .30


def assess(pack, by, arms, legs):
    issues = []
    def add(code, level, message, target):
        issues.append(dict(code=code, level=level, message=message, target=target))
    if not covers_body(pack, by, 'torso_up'):
        missing = '没有识别到上衣/躯干图层' if 'torso_up' not in by else '上衣图层未覆盖躯干'
        if covers_body(pack, by, 'skirt'):
            add('dress', 'review', missing + '。请确认连衣裙或连体服确实覆盖了躯干。', 'bottomwear')
        else:
            add('torso', 'block', missing + '，请恢复上衣或从母版提取完整躯干。', 'topwear')
    for key, arm in arms.items():
        if arm['binding'] == 'auto' and arm['resolved'] == 'cloth':
            side = '左' if arm['side'] == 'left' else '右'
            add(key, 'review', f'画面{side}侧按衣物保留，不参与挥手。请核对绑定。', key)
    if legs.get('underSkirt'):
        add('under-skirt','review','长裙下只有鞋袜可见。请试走确认鞋袜始终接住裙摆。','footwear')
    if legs.get('trimmed'):
        add('skirt-cut', 'review', '腿层已裁去疑似裙摆的部分，请对照截取图确认裙边完整。', 'legwear')
    if legs.get('shoeMismatch'):
        add('shoes', 'review', '所选腿未配到独立鞋子，请确认鞋子已画在腿上或角色本来就没穿鞋。', 'footwear')
    return issues


def require_ready(pack, by, preview, request, version):
    if preview.get('studioVersion') != version:
        raise ValueError('工坊已升级，请重新合成预览')
    issues = assess(pack, by, preview.get('armReview', {}), preview.get('legReview', {}))
    for issue in issues:
        if issue['level'] == 'block':
            raise ValueError(issue['message'] + '项目已保留为草稿。')
    checked = request.get('reviewed', [])
    if not isinstance(checked, list) or any(i['code'] not in checked for i in issues):
        raise ValueError('请核对这一版预览中的待确认部件，再打包或安装')
