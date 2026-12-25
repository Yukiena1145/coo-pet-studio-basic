"""Offline tests for appearance-preserving local animation and upgrades."""
from io import BytesIO
import json
import subprocess
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image, ImageDraw

if __package__:
    from . import test_studio as fixture
else:
    import test_studio as fixture

s=fixture.s

class StudioMotion(unittest.TestCase):
    setUp=fixture.Studio.setUp
    op=fixture.Studio.op

    def add_poses(self,occlude=False):
        for name in ('sit','dizzy'):
            im=Image.new('RGBA',(480,640),'#ffe3cd')
            draw=ImageDraw.Draw(im)
            for x in (183,289):
                if occlude and x==289:continue
                if name=='sit':
                    draw.ellipse((x-22,155,x+22,199),fill='#591a3f')
                else:
                    draw.ellipse((x-22,155,x+22,199),fill='#160b24')
                    for radius in (5,10,15):
                        draw.ellipse((x-radius,177-radius,x+radius,177+radius),outline='#eee5ce',width=2)
            file=name+'.png'
            im.save(self.d/file)
            self.st['assets'][name]=[dict(id=name,path=file)]
        s.save(self.d,self.st)

    def test_pair_creates_rig_without_changing_original_and_controls_can_disable_it(self):
        self.add_poses()
        before=s.digest(self.d/'sit.png')
        self.op('change',op='motion',length='short',acting=110,follow=40,poseEyes=True)
        pack,prev=s.build(self.d,s.load(self.d),{})
        self.assertTrue(prev['poseEyes'])
        parts=s.verify(pack)
        for i in ('0','1'):
            self.assertTrue(parts['sit_eye_'+i]['hiddenByDefault'])
            self.assertEqual(len(parts['dizzy_eye_'+i]['spinPivot']),2)
        self.assertEqual(s.digest(self.d/'sit.png'),before)
        self.op('change',op='motion',poseEyes=False)
        pack,prev=s.build(self.d,s.load(self.d),{})
        self.assertFalse(prev['poseEyes'])
        self.assertNotIn('sit_eye_0',s.verify(pack))

    def test_partial_or_unregistered_eye_pair_has_no_overlays(self):
        self.add_poses(occlude=True)
        pack,prev=s.build(self.d,s.load(self.d),{})
        self.assertFalse(prev['poseEyes'])
        self.assertNotIn('dizzy_eye_0',s.verify(pack))
        self.add_poses()
        with Image.open(self.d/'sit.png') as im:im.resize((400,558)).save(self.d/'dizzy.png')
        pack,prev=s.build(self.d,s.load(self.d),{})
        self.assertFalse(prev['poseEyes'])

    def test_palette_and_upright_sleep_advisories_do_not_autogenerate(self):
        ref=self.d/'pink.png'
        sleep=self.d/'sleep.png'
        Image.new('RGBA',(120,230),'#ed78ac').save(ref)
        Image.new('RGBA',(120,230),'#112ddd').save(sleep)
        with patch.object(s,'provider',side_effect=AssertionError):
            report=s.pose_review.compare(ref,{'sleep':sleep,'sit':ref})
        self.assertEqual(report,{'sleep':['palette','upright'],'sit':[]})

    def test_diagnostics_only_attach_opted_in_pose_images(self):
        self.add_poses()
        self.op('preview',density=2)
        for images in (True,False):
            with zipfile.ZipFile(BytesIO(s.workspace.diagnostics(s,self.d,images))) as z:
                self.assertEqual('sit.png' in z.namelist(),images)
                self.assertEqual('dizzy.png' in z.namelist(),images)
                report=json.loads(z.read('report.json'))
                self.assertTrue(report['poseEyes'])
                self.assertEqual(set(report['poseChecks']),{'sit','dizzy'})

    def test_outfit_inherits_motion_but_new_hem_stays_automatic(self):
        self.op('change',op='motion',length='long',stride=70,wind=72,acting=92,follow=105,breeze=False)
        draft=self.op('outfit-start',category='clothing')['state']
        self.assertEqual(draft['motion']['length'],'auto')
        self.assertEqual(draft['motion']['acting'],92)
        self.assertFalse(draft['breeze'])
        self.assertEqual(s.load(self.d)['motion']['length'],'long')
        for field in ('acting','follow'):
            for n in (-1,151,float('nan')):
                with self.assertRaises(ValueError):s.wardrobe.controls({field:n})

    def test_rebuild_old_preview_locally_at_original_density(self):
        self.op('preview',density=4.2)
        st=s.load(self.d)
        st['preview']['studioVersion']='2.0'
        s.save(self.d,st)
        st=s.load(self.d)
        self.assertNotIn('preview',st)
        self.assertEqual(st['refreshDensity'],4.2)
        with patch.object(s,'provider',side_effect=AssertionError):
            self.op('preview',density=st['refreshDensity'])
        st=s.load(self.d)
        self.assertNotIn('refreshDensity',st)
        self.assertEqual(st['preview']['density'],4.2)

    def test_cancel_unicode_and_timeout_for_picker(self):
        with self.assertRaises(ValueError):self.op('choose-directory',kind='unknown')
        if s.os.name!='nt':self.skipTest('Windows chooser')
        with patch.object(s.subprocess,'run') as run:
            run.return_value=subprocess.CompletedProcess([],0,stdout='')
            self.assertEqual(self.op('choose-directory',kind='split_output')['path'],'')
            folder=str(self.d/'中文 目录')
            run.return_value.stdout=folder+'\n'
            self.assertEqual(self.op('choose-directory',kind='install',current=folder)['path'],folder)
            self.assertEqual(run.call_args.kwargs['env']['PET_STUDIO_PICKER_CURRENT'],folder)
            self.assertNotIn(folder,run.call_args.args[0][-1])
            self.assertNotIn('-WindowStyle',run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs['creationflags'],subprocess.CREATE_NO_WINDOW)
            run.side_effect=subprocess.TimeoutExpired('dialog',125)
            with self.assertRaisesRegex(ValueError,'超时'):self.op('choose-directory',kind='install')

