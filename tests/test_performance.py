"""Verify local acting controls, fallbacks and portable exports."""
from io import BytesIO
import json
import unittest
import zipfile
from unittest.mock import patch

if __package__:
    from . import test_studio as fixture
else:
    import test_studio as fixture

s=fixture.s

class Acting(unittest.TestCase):
    op=fixture.Studio.op

    def setUp(self):
        fixture.Studio.setUp(self)
        self.st.update(splitKey='test-geometry',performance=dict(
            version=1,master=s.digest(self.d/'input.png'),split='test-geometry',
            files={k:'input.png' for k in s.performance.LAYOUT}))
        self.st['extra_actions']=[dict(id=str(i)*16,name='饮用'+str(i),path='input.png',
            status='approved',trigger='manual',sips=i) for i in (1,3)]

    def test_duration_names_and_files_survive_portable_export(self):
        with patch.object(s,'provider',side_effect=AssertionError('must be local')):
            pack,preview=s.build(self.d,self.st,{})
            _,data=s.export_rendered_pack(self.d,preview,{'key':preview['key']})
        model=s.read(pack/'model.json')
        with zipfile.ZipFile(BytesIO(data)) as z:
            root=preview['pack_id']+'/'
            self.assertEqual(z.testzip(),None)
            for name in ('grip','sleeve','forearm'):
                self.assertIn(root+'tex/acting_'+name+'.png',z.namelist())
            words={w['id']:w for w in json.loads(z.read(root+'figure.json'))['vocab']}
            self.assertIn('起一阵风',words['wind']['names']['zh'])
            for a,seconds in zip(model['customActions'],(3.65,7.65),strict=True):
                self.assertEqual(a['seconds'],seconds)
                self.assertEqual(words[a['id'].replace('_','-')]['seconds'],seconds)

    def test_new_master_does_not_receive_old_props(self):
        self.st['performance']['master']='other'
        pack,_=s.build(self.d,self.st,{})
        model=s.read(pack/'model.json')
        self.assertTrue(all('sips' not in action for action in model['customActions']))
        self.assertNotIn('softFace',model)
        self.assertFalse((pack/'tex/acting_grip.png').exists())

    def test_only_approved_drink_attaches_a_prop(self):
        self.st['extra_actions'][0]['status']='preview'
        self.st['extra_actions'][1]['status']='draft'
        pack,_=s.build(self.d,self.st,{})
        self.assertFalse((pack/'tex/acting_grip.png').exists())

    def test_pose_overrides_and_restoration(self):
        rig=self.st['performance']
        rig.update(sit='input.png',dizzy='input.png',sleep='input.png')
        meta=dict(assets=[dict(id=k,path=self.d/'input.png') for k in ('sit','dizzy','sleep')],custom_actions=[])
        for name,values,body,bridge in [('sleep',{'x':3},True,False),('sit',{'scale':1.1},False,False),('sit',{'scale':1,'x':0,'y':0},True,True)]:
            self.st['poses']={name:values}
            s.performance.prepare(self.st,meta,rig['master'],lambda p:s.safe(self.d,p))
            self.assertEqual('seated' in meta['actingParts'],body)
            self.assertEqual('lower' in meta['actingParts'],bridge)

    def test_missing_grip_does_not_silently_revert_to_still(self):
        self.st['performance']['files'].pop('grip')
        with self.assertRaisesRegex(ValueError,'grip'):
            s.build(self.d,self.st,{})
