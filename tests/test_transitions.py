"""Offline coverage for alternate costumes, interrupted jobs and small features."""
import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw
if __package__:
    from . import test_studio as fixture
else:
    import test_studio as fixture
s=fixture.s

class Transitions(unittest.TestCase):
    setUp=fixture.Studio.setUp
    op=fixture.Studio.op

    def ready(self):
        for name in ('sit','sleep','dizzy'):
            fixture.pose_sheet(name).save(self.d/(name+'.png'))
            self.st['assets'][name]=[dict(id=name,path=name+'.png')]
        s.save(self.d,self.st)

    def test_partial_retry_and_invalidation(self):
        self.ready()
        def draw():
            s.performance.draw_bridges(s,s.Job(self.d,'expr'),self.d,self.d,s.load(self.d))
        with patch.object(s,'provider',return_value={}),patch.object(s.ex,'generate',
             side_effect=[fixture.pose_sheet('sit'),ValueError('stop'),fixture.pose_sheet('sleep')]) as gen,patch.object(
             s.pose_review,'compare',return_value=dict(bend=[],kneel=[])):
            with self.assertRaisesRegex(ValueError,'stop'):draw()
            self.assertEqual(s.performance.missing(s.load(self.d)),['kneel'])
            draw()
            draw()
            self.assertEqual(gen.call_count,3)
        st=s.load(self.d)
        pack,preview=s.build(self.d,st,{})
        self.assertEqual(preview['transitions'],dict(mode='rig',bend=True,kneel=True))
        self.assertTrue(s.read(pack/'model.json')['posture'])
        path=self.d/st['bridges']['kneel']['file']
        path.rename(path.with_suffix('.old'))
        self.assertEqual(s.automatic.plan(st,'fine',s.ex,lambda p:s.safe(self.d,p))['bridges'],['kneel'])
        st['master_chosen']='different.png'
        self.assertEqual(s.performance.missing(st),['bend','kneel'])
        st['motion']=dict(transitions=False)
        with patch.object(s,'provider',side_effect=AssertionError):
            s.performance.draw_bridges(s,s.Job(self.d,'expr'),self.d,self.d,st)
        self.assertEqual(s.performance.missing(st),[])

    def test_face_controls_and_local_mode(self):
        self.ready()
        self.op('change',op='motion',length='short',lip=79,nose='off',blush=57,transitions=True)
        st=s.load(self.d)
        pack,preview=s.build(self.d,st,{})
        self.assertEqual(preview['transitions'],dict(mode='rig',bend=False,kneel=False))
        model=s.read(pack/'model.json')
        self.assertEqual([model['motion'][k] for k in ('lip','blush','nose')],[79,57,'off'])
        for item in model['parts']:
            if item['id'] in ('mouth','mouth@sad'):
                self.assertLessEqual(item['box'][2],model['eyeWidth']*.301)
        for bad in [dict(lip=0),dict(blush=180),dict(nose='giant')]:
            with self.assertRaises(ValueError):s.wardrobe.controls(bad)
        self.assertEqual(s.automatic.plan(st,'base',s.ex)['bridges'],[])

    def test_clean_eye_ink_only_in_copy(self):
        base=Image.new('RGBA',(100,100),'#ffeedd')
        base.save(self.d/'raw.png')
        ImageDraw.Draw(base).line((22,53,38,53),fill='#201122')
        base.save(self.d/'restored.png')
        face=dict(left=0,top=0,rawBox=dict(left=0,top=0,w=100,h=100),raw='raw.png',
                  file='restored.png',_src=self.d/'restored.png')
        items={'face':face,'eyewhite-l':dict(left=20,top=30,w=20,h=23)}
        s.artwork._clean_eye_base(self.d,items,{'face':dict(redrawn=True)},self.d)
        self.assertEqual(face['_src'].name,'restored.png')
        s.artwork._clean_eye_base(self.d,items,{},self.d)
        self.assertEqual(s.artwork.rgba(face['_src']).getpixel((30,53)),(255,238,221,255))
        self.assertEqual(s.artwork.rgba(self.d/'restored.png').getpixel((30,53)),(32,17,34,255))

    def test_shoe_seam_requires_both_notches_and_rejects_faint_dust(self):
        im=Image.new('RGBA',(100,80))
        pen=ImageDraw.Draw(im)
        pen.rectangle((0,0,99,59),fill='pink')
        pen.rectangle((43,0,49,32),fill=(0,0,0,0))
        legs={0:(10,0,40,50),1:(60,0,90,50)}
        boxes=[(0,0,100,60)]
        self.assertEqual(s.artwork._touching_shoes(legs,im,boxes,[]),boxes)
        pen.rectangle((51,38,56,59),fill=(0,0,0,0))
        self.assertEqual(len(s.artwork._touching_shoes(legs,im,boxes,[])),2)
        pen.point((40,79),fill=(255,0,0,3))
        self.assertEqual(s.artwork._pair_boxes(im)[0][-1],60)

    def test_tear_strips_align_with_each_eye_and_shoe_check(self):
        pack,preview=s.build(self.d,self.st,{})
        m=s.read(pack/'model.json')
        parts={p['id']:p for p in m['parts']}
        for side in 'lr':
            p=parts['tear_stream_'+side]
            self.assertTrue(p['hiddenByDefault'])
            x,y,w,h=p['box']
            cx,cy=m['pivots']['eye'+side.upper()]
            self.assertAlmostEqual(x+w/2,cx)
            self.assertAlmostEqual(y,cy)
            self.assertGreater(h,w)
        self.assertIn(s.TOES,s.master_prompt({}))
        self.assertEqual(len(preview['legReview']['toeOffsets']),2)

    def test_duplicate_eyes_on_hat_and_bangs(self):
        raw=Image.new('RGBA',(100,100),'#ffeedd')
        raw.save(self.d/'clean.png')
        hat=raw.copy()
        for x in (20,60):ImageDraw.Draw(hat).rectangle((x,40,x+14,54),fill='black')
        hat.save(self.d/'hat.png')
        Image.new('RGBA',(15,15),'black').save(self.d/'eye.png')
        base=dict(left=0,top=0,w=100,h=100,rawBox=dict(left=0,top=0,w=100,h=100),
                  raw='clean.png',file='hat.png',_src=self.d/'hat.png')
        items={'face':dict(base,_src=self.d/'clean.png'),'headwear':base.copy(),'front hair':base.copy()}
        for x,k in [(20,'l'),(60,'r')]:
            items['irides-'+k]=dict(left=x,top=40,w=15,h=15,_src=self.d/'eye.png')
        warn=[]
        s.artwork._guard_eye_layers(self.d,items,{},self.d,warn)
        self.assertTrue(warn)
        self.assertEqual(s.artwork.rgba(items['headwear']['_src']).getpixel((25,42))[3],0)
        self.assertEqual(s.artwork.rgba(items['front hair']['_src']).getpixel((25,42))[0],255)
        self.assertEqual(s.artwork.rgba(self.d/'hat.png').getpixel((25,42)),(0,0,0,255))
