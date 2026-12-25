import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image, ImageDraw
import server as s
from core import fidelity, artwork, split


class DetailChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        p=patch.object(s,'PROJECTS',self.root)
        p.start()
        self.addCleanup(p.stop)

    def png(self,im):
        b=io.BytesIO()
        im.save(b,'PNG')
        return b.getvalue()

    def test_black_toggle_preserves_source_and_chosen_candidate(self):
        im=Image.new('RGB',(128,160),'black')
        d=ImageDraw.Draw(im)
        d.rectangle((20,12,102,144),'#182544')
        d.rectangle((50,45,65,62),'black')
        pid=s.program('upload',{},self.png(im),{})['id']
        root=s.project(pid)
        st=s.load(root)
        self.assertTrue(st['keyed'])
        self.assertEqual(artwork.rgba(root/'input.png').getpixel((56,48))[3],255)
        self.assertEqual(artwork.rgba(root/'input.png').getpixel((0,0))[3],0)
        self.assertEqual(artwork.rgba(root/'original.png').convert('RGB').tobytes(),im.tobytes())
        self.assertEqual(artwork.rgba(s.reference_for_model(root,st)).getpixel((0,0)),(255,255,255,255))
        st.update(chosen='cand.png',master_chosen='cand.png')
        s.save(root,st)
        for clean in (False,True):
            s.program('reference',dict(id=pid,clean=clean),b'',{})
            self.assertEqual(s.load(root)['chosen'],'cand.png')
            self.assertEqual(s.load(root)['keyed'],clean)

    def test_nothing_to_key(self):
        for color in ('black','white','#444444',(0,0,0,0)):
            self.assertFalse(fidelity.cut_black(Image.new('RGBA',(96,96),color))[1])

    def test_comfy_receives_white_not_hidden_rgb(self):
        f=self.root/'alpha.png'
        Image.new('RGBA',(32,32),(23,9,0,0)).save(f)
        with Image.open(io.BytesIO(fidelity.model_png(f))) as im:
            self.assertEqual(im.getpixel((1,1)),(255,255,255))

    def test_matte_does_not_eat_solid_or_navy(self):
        for colour in ('#1a2443','#a19189'):
            blob=self.png(Image.new('RGBA',(100,100),colour))
            self.assertEqual(split._remove_layer_matte(blob),blob)

    def test_both_proportions_require_empty_hands_and_respect_bangs(self):
        for mode in ('chibi','source'):
            prompt=s.master_prompt(dict(proportion=mode,habit_prompt='抱着玩偶，拿着书'))
            self.assertIn('手里空无一物',prompt)
            self.assertIn('禁止掀开刘海',prompt)
            self.assertNotIn('抱着玩偶',prompt)
            self.assertEqual('两头身' in prompt, mode=='chibi')

    def part(self,name,box,colour):
        x,y,r,b=box
        f=self.root/(name+'.png')
        Image.new('RGBA',(r-x,b-y),colour).save(f)
        return dict(name=name,file=f.name,left=x,top=y,right=r,bottom=b,w=r-x,h=b-y)

    def test_quarantine_and_small_mouth(self):
        layers=[self.part('face',(4,5,74,84),'pink'),self.part('nose',(5,7,73,85),'tan'),
                self.part('eyewear',(0,0,1,2),'red'),self.part('objects',(0,0,111,143),(77,22,22,56)),
                self.part('mouth',(31,60,36,65),'red'),self.part('eyewhite-r',(3,2,70,88),'white')]
        st=dict(layers=layers)
        self.assertEqual(set(fidelity.rejected(self.root,st)),{'eyewear','nose','objects','eyewhite-r'})
        st['parts']={'objects':{'keep':True}}
        self.assertNotIn('objects',fidelity.rejected(self.root,st))

    def test_recovery_samples_chosen_not_upload_and_can_revert(self):
        d=self.root/'ace00001'
        d.mkdir()
        self.root=d
        layers=[self.part('face',(32,12,95,63),'pink'),self.part('topwear',(25,60,103,120),'blue')]
        st=dict(id=d.name,version=2,steps={},parts={},input='raw.png',master_chosen='chosen.png',chosen='chosen.png',layers=layers,canvas=[128,128])
        Image.new('RGBA',(128,128),'orange').save(d/'raw.png')
        im=Image.new('RGBA',(128,128))
        draw=ImageDraw.Draw(im)
        draw.rectangle((32,12,94,62),'pink')
        draw.rectangle((25,60,102,119),'navy')
        draw.rectangle((42,80,50,86),'gold')
        im.save(d/'chosen.png')
        s.save(d,st)
        s.program('recover',dict(id=d.name),b'',{})
        part=s.load(d)['layers'][1]
        self.assertEqual(artwork.rgba(d/part['file']).getpixel((45-part['left'],81-part['top'])),(255,215,0,255))
        self.assertEqual(artwork.rgba(d/'topwear.png').getpixel((20,21)),(0,0,255,255))
        s.program('undo-recover',dict(id=d.name),b'',{})
        self.assertEqual(s.load(d)['layers'],layers)

    def test_skirt_needs_two_attached_shoes(self):
        for count in (1,2):
            shoes=Image.new('RGBA',(92,40))
            for i in range(count):
                ImageDraw.Draw(shoes).rectangle((i*52,0,i*52+36,39),'navy')
            items={'bottomwear':artwork.layer('bottomwear',Image.new('RGBA',(144,90),'blue'),(40,115,184,205),self.root),
                   'footwear':artwork.layer('footwear',shoes,(70,187,162,227),self.root)}
            review=artwork.legs(items,(256,256),self.root,{},[])
            self.assertEqual(bool(review.get('underSkirt')),count==2)
            if count==2:self.assertEqual(review['selected'],'both')

