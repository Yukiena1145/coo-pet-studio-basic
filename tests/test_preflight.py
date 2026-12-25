"""Publish checks exercised through the studio's offline synthetic project."""
import base64
import io
import json
import unittest
import zipfile
from unittest.mock import patch

from PIL import Image, ImageDraw

if __package__:
    from . import test_studio as fixture
else:
    import test_studio as fixture

s = fixture.s


class Preflight(unittest.TestCase):
    # Use the fixture's temporary project/config/install roots without inheriting its tests.
    setUp = fixture.Studio.setUp
    op = fixture.Studio.op

    def preview(self):
        self.op('preview',density=1)
        prev = s.load(self.d)['preview']
        return self.d/'renders'/prev['key']/'pack',prev

    def set_layer(self,name,xy,image):
        x,y = xy
        w,h = image.size
        path = self.d/'layers'/(name+'.png')
        image.save(path)
        state = s.load(self.d)
        state['layers'] = [l for l in state['layers'] if l['name']!=name]
        state['layers'].append(dict(name=name,file=s.rel(self.d,path),left=x,top=y,
                                    right=x+w,bottom=y+h,w=w,h=h))
        s.invalidate(state)
        s.save(self.d,state)

    def assert_unpublished(self,prev):
        for parent in ('packs','figures'):
            self.assertFalse((self.root/parent/prev['pack_id']).exists())

    def test_missing_torso_is_a_draft_until_repaired_from_master(self):
        state = s.load(self.d)
        state['layers'] = [l for l in state['layers'] if l['name']!='topwear']
        s.save(self.d,state)
        _,draft = self.preview()
        self.assertIn(('torso','block'),[(x['code'],x['level']) for x in draft['checks']])
        for install in (False,True):
            with self.assertRaisesRegex(ValueError,'躯干'):
                self.op('publish',key=draft['key'],install=install,reviewed=['torso','dress'])
        self.assert_unpublished(draft)
        self.assertEqual(s.load(self.d)['preview']['key'],draft['key'])
        mask = Image.new('RGBA',(512,512))
        ImageDraw.Draw(mask).rectangle((200,242,294,321),fill='black')
        self.op('change',op='extract',part='topwear',white=False,
                mask=base64.b64encode(fixture.png_bytes(mask)).decode())
        self.assertNotIn('preview',s.load(self.d))
        _,fixed = self.preview()
        self.assertFalse(fixed['checks'])
        with self.assertRaises(ValueError):
            self.op('publish',key=draft['key'],install=True)
        self.assertTrue(self.op('publish',key=fixed['key'],install=True)['ok'])
        self.assertTrue((self.root/'figures'/fixed['pack_id']/'model.json').is_file())

    def test_export_zip_matches_coopanion_import_layout_without_publishing(self):
        pack,prev=self.preview()
        (pack/'config.json').write_text('not a figure resource')
        (pack/'tex'/'draft.png').write_bytes(fixture.png())
        reviewed=[x['code'] for x in prev.get('checks',[]) if x.get('level')=='review']
        pack_id,data=s.export_pack(self.d,s.load(self.d),dict(key=prev['key'],reviewed=reviewed))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names=archive.namelist()
            self.assertTrue(names)
            self.assertEqual({name.split('/',1)[0] for name in names},{pack_id})
            self.assertIn(pack_id+'/figure.json',names)
            self.assertIn(pack_id+'/model.json',names)
            self.assertIn(pack_id+'/figure.js',names)
            self.assertTrue(any(name.startswith(pack_id+'/tex/') for name in names))
            self.assertFalse(any(name.endswith('/_preview.png') for name in names))
            self.assertFalse(any(name.endswith(('/config.json','/draft.png')) for name in names))
            self.assertEqual(json.loads(archive.read(pack_id+'/figure.json'))['id'],pack_id)
            self.assertIsNone(archive.testzip())
        self.assert_unpublished(prev)
        with self.assertRaisesRegex(ValueError,'预览已变化'):
            s.export_pack(self.d,s.load(self.d),dict(key='0'*16,reviewed=reviewed))

    def test_export_rejects_unmatched_manifest_and_missing_lip_image(self):
        pack,p=self.preview()
        st=s.load(self.d)
        req=dict(key=p['key'],reviewed=[])
        manifest=s.read(pack/'figure.json')
        s.write(pack/'figure.json',{**manifest,'id':'another-pet'})
        with self.assertRaisesRegex(ValueError,'清单'):
            s.export_pack(self.d,st,req)
        s.write(pack/'figure.json',manifest)
        model=s.read(pack/'model.json')
        s.write(pack/'model.json',{**model,'talkMix':True})
        (pack/'tex'/'mouth@mix.png').unlink(missing_ok=True)
        with self.assertRaisesRegex(ValueError,'mouth@mix'):
            s.export_pack(self.d,st,req)
        self.assert_unpublished(p)

    def test_both_zip_routes_and_outfit_isolation(self):
        import threading
        from http.client import HTTPConnection
        _,p=self.preview()
        run=self.op('outfit-start',name='短裙',category='clothing')
        outfit=run['state']
        rid=run['run_id']
        outfit.update(canvas=self.st['canvas'],layers=self.st['layers'],chosen=dict(path=outfit['base_master']))
        s.save_outfit(self.d,rid,outfit)
        s.outfit_preview_job(s.Job(self.d,'outfit'),self.d,
                             dict(run_id=rid,pack_id='new-skirt',motion={'length':'short','wind':0},density=1))
        _,st=s.outfit_run(self.d,rid)
        q=st['preview']
        before=(self.d/'state.json').read_bytes()
        other=s.outfit_run_path(self.d,rid)/'state.json'
        previous=other.read_bytes()
        with s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler) as httpd:
            worker=threading.Thread(target=httpd.serve_forever,daemon=True)
            worker.start()
            try:
                for route,preview in [('pack-export',p),('outfit-export',q)]:
                    req={'id':self.pid,'run_id':rid,'key':preview['key'],'reviewed':[]}
                    conn=HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
                    self.addCleanup(conn.close)
                    conn.request('POST','/api/'+route,json.dumps(req))
                    resp=conn.getresponse()
                    data=resp.read()
                    self.assertEqual(resp.status,200,data[:200])
                    self.assertEqual(resp.getheader('Content-Type'),'application/zip')
                    self.assertIn('figure-'+preview['pack_id']+'.zip',resp.getheader('Content-Disposition'))
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        prefix=preview['pack_id']+'/'
                        self.assertTrue(all(name.startswith(prefix) for name in z.namelist()))
                        self.assertEqual(json.loads(z.read(prefix+'figure.json'))['version'],s.VERSION)
                        self.assertEqual(json.loads(z.read(prefix+'model.json'))['motion'],preview['motion'])
                    self.assert_unpublished(preview)
                conn.request('POST','/api/outfit-export',json.dumps({**req,'key':p['key']}))
                resp=conn.getresponse()
                self.assertEqual(resp.status,400)
                self.assertIn('预览已变化',json.loads(resp.read())['error'])
            finally:
                httpd.shutdown()
                worker.join(2)
        self.assertEqual(before,(self.d/'state.json').read_bytes())
        self.assertEqual(previous,other.read_bytes())
        st['preview_folder']='renders/'+p['key']
        with self.assertRaisesRegex(ValueError,'不匹配'):
            s.export_outfit_pack(self.d,rid,st,req)

    def test_dress_needs_its_own_explicit_confirmation(self):
        self.op('change',op='edit',part='topwear',visible=False)
        self.set_layer('bottomwear',(175,245),Image.new('RGBA',(146,125),'navy'))
        pack,prev = self.preview()
        pivots=s.read(pack/'model.json')['pivots']
        self.assertGreater(pivots['waist'][1],pivots['neck'][1])
        self.assertIn(('dress','review'),[(c['code'],c['level']) for c in prev['checks']])
        for bad in ([],['torso'],'dress'):
            with self.assertRaisesRegex(ValueError,'确认'):
                self.op('publish',key=prev['key'],install=True,reviewed=bad)
            with self.assertRaisesRegex(ValueError,'确认'):
                s.export_pack(self.d,s.load(self.d),dict(key=prev['key'],reviewed=bad))
        self.assert_unpublished(prev)
        self.assertTrue(self.op('publish',key=prev['key'],install=False,reviewed=['dress'])['ok'])

    def test_import_local_action_review_then_publish(self):
        image=fixture.pose_sheet('happy')
        png=base64.b64encode(fixture.png_bytes(image)).decode()
        with patch.object(s,'provider',side_effect=AssertionError('Unexpected provider call')):
            a=self.op('extra-action-import',name='抬手',trigger='click',chance=72,data='data:image/png;base64,'+png)['action']
            self.assertEqual(a['status'],'preview')
            pack,prev=self.preview()
            self.assertNotIn('customActions',s.read(pack/'model.json'))
            self.op('extra-action-approve',action_id=a['id'])
            self.assertNotIn('preview',s.load(self.d))
            pack,prev=self.preview()
            action=s.read(pack/'model.json')['customActions'][0]
            self.assertEqual((action['trigger'],action['chance']),('click',72))
            self.assertTrue(self.op('publish',key=prev['key'],install=False)['ok'])

    def test_unusable_action_image_does_not_change_project(self):
        for im in [Image.new('RGB',(256,256),'blue'),Image.new('RGBA',(256,256))]:
            with self.assertRaises(ValueError):
                self.op('extra-action-import',name='举手',data=base64.b64encode(fixture.png_bytes(im)).decode())
        self.assertFalse(s.load(self.d).get('extra_actions'))

    def test_adjust_trigger_without_regeneration_and_change_master(self):
        png=base64.b64encode(fixture.png_bytes(fixture.pose_sheet('happy'))).decode()
        action=self.op('extra-action-import',name='看书',data=png)['action']
        self.op('extra-action-approve',action_id=action['id'])
        self.preview()
        self.op('extra-action-trigger',action_id=action['id'],trigger='mood',chance=70)
        self.assertNotIn('preview',s.load(self.d))
        pack,_=self.preview()
        new=s.read(pack/'model.json')['customActions'][0]
        self.assertEqual((new['trigger'],new['chance']),('mood',70))
        st=s.load(self.d)
        (self.d/'other.png').write_bytes(fixture.png('yellow'))
        st['master_candidates']=['other.png']
        s.save(self.d,st)
        self.op('choose',file='other.png')
        after=s.load(self.d)['extra_actions'][0]
        self.assertEqual(after['path'],action['path'])
        self.assertEqual(after['status'],'preview')

    def test_offline_generated_action_requires_review(self):
        job=s.Job(self.d,'extra-action-generate')
        with patch.object(s.ex,'generate',return_value=fixture.pose_sheet('happy')),patch.object(s,'provider',return_value={}):
            s.extra_action_generate(job,self.d,dict(name='递茶',prompt='双手拿着茶杯'))
            self.assertEqual(s.load(self.d)['extra_actions'][0]['status'],'preview')

    def test_aligned_stance_is_on_original_canvas(self):
        _,prev=self.preview()
        with Image.open(self.d/prev['aligned']) as image:
            self.assertEqual(image.size,(512,512))
            self.assertEqual(image.getbbox()[1],85)
            self.assertEqual(image.getbbox()[3],470)

    def test_runtime_version_and_assets(self):
        import threading
        from urllib.request import build_opener, ProxyHandler
        class Quiet(s.Handler):
            def log_message(self,*args): pass
        with s.ThreadingHTTPServer(('127.0.0.1',0),Quiet) as httpd:
            worker=threading.Thread(target=httpd.serve_forever,daemon=True)
            worker.start()
            def read(path):
                with build_opener(ProxyHandler({})).open('http://127.0.0.1:%d/%s'%(httpd.server_port,path),timeout=4) as resp:
                    return resp.read().decode()
            try:
                version=json.loads(read('api/version'))
                self.assertEqual(version['version'],s.VERSION)
                self.assertEqual(version['desktop_api'],'2.0.4')
                html=read('')
                self.assertNotIn('__STUDIO_VERSION__',html)
                self.assertIn('形象工坊 '+s.VERSION,html)
                for asset in ('settings.js','review.js','export.js','review.css'):
                    self.assertIn(asset+'?v='+s.VERSION,html)
                    self.assertTrue(read(asset+'?v='+s.VERSION))
            finally:
                httpd.shutdown()
                worker.join(2)

    def test_recheck_real_alpha_even_if_preview_initially_passed(self):
        pack,prev = self.preview()
        self.assertFalse(prev['checks'])
        # A full-size transparent texture with only a small collar is not a body.
        path = pack/'tex'/'torso_up.png'
        with Image.open(path) as src:
            collar = Image.new('RGBA',src.size)
        collar.paste('blue',(0,0,collar.width,2))
        collar.save(path)
        with self.assertRaisesRegex(ValueError,'未覆盖躯干'):
            self.op('publish',key=prev['key'],install=False,reviewed=['torso'])
        with self.assertRaisesRegex(ValueError,'未覆盖躯干'):
            s.export_pack(self.d,s.load(self.d),dict(key=prev['key'],reviewed=['torso']))
        self.assert_unpublished(prev)

    def test_upgrade_invalidates_main_and_outfit_previews(self):
        pack,prev = self.preview()
        old = s.load(self.d)
        run_id = s.uid()
        folder = s.outfit_run_path(self.d,run_id)
        folder.mkdir(parents=True)
        outfit = dict(id=run_id,project_id=self.d.name,stage='built',
                      preview=prev,preview_folder=s.rel(self.d,pack.parent))
        s.write(folder/'state.json',outfit)
        with patch.object(s,'VERSION','99.91.93'):
            self.assertNotIn('preview',s.load(self.d))
            _,current = s.outfit_run(self.d,run_id)
            self.assertNotIn('preview',current)
            self.assertNotIn('preview_folder',current)
            self.assertEqual(current['steps']['publish'],'pending')
            request = dict(key=prev['key'],install=True)
            with self.assertRaises(ValueError):
                self.op('publish',**request)
            with self.assertRaisesRegex(ValueError,'升级'):
                s.publish(self.d,old,request)
            with self.assertRaisesRegex(ValueError,'升级'):
                s.publish_outfit(self.d,run_id,outfit,request)
        self.assert_unpublished(prev)

    def test_arm_as_cloth_cannot_move_waist_and_requires_review(self):
        base,_ = self.preview()
        waist = s.read(base/'model.json')['pivots']['waist']
        key = 'handwear-r'
        self.set_layer(key,(80,180),Image.new('RGBA',(112,197),'navy'))
        pack,prev = self.preview()
        self.assertEqual(s.verify(pack)['arm_r']['parent'],'waist')
        self.assertEqual(s.read(pack/'model.json')['pivots']['waist'],waist)
        self.assertEqual(prev['armReview'][key]['resolved'],'cloth')
        self.assertIn((key,'review'),[(x['code'],x['level']) for x in prev['checks']])
        with self.assertRaisesRegex(ValueError,'确认'):
            self.op('publish',key=prev['key'],install=False)
        self.assertTrue(self.op('publish',key=prev['key'],install=False,reviewed=[key])['ok'])
        self.op('change',op='edit',part=key,binding='cloth')
        self.assertNotIn('preview',s.load(self.d))
        pack,manual = self.preview()
        self.assertFalse(manual['checks'])
        self.assertEqual(s.read(pack/'model.json')['pivots']['waist'],waist)
        self.op('change',op='edit',part=key,binding='arm')
        pack,arm = self.preview()
        self.assertTrue(arm['arms'][key]['wave'])
        self.assertIn(s.verify(pack)['arm_r']['parent'],('armNear','armFar'))
        self.assertEqual(s.read(pack/'model.json')['pivots']['waist'],waist)

    def test_paired_mode_preserves_asymmetry_but_clone_checks_pixels(self):
        shoes = Image.new('RGBA',(80,30))
        shoes.paste('red',(0,0,30,30))
        shoes.paste('blue',(50,0,80,30))
        self.set_layer('footwear',(210,440),shoes)
        self.op('change',op='legs',side='both',gap=0,dx=0,dy=0,scale=1)
        pack,prev = self.preview()
        self.assertEqual(prev['legReview']['selected'],'both')
        self.assertEqual(s.read(pack/'model.json')['legMode'],'both')
        self.assertNotEqual(s.digest(pack/'tex/leg_l.png'),s.digest(pack/'tex/leg_r.png'))
        self.assertTrue(self.op('publish',key=prev['key'],install=False)['ok'])
        self.op('change',op='legs',side='auto',gap=0,dx=0,dy=0,scale=1)
        clone,prev = self.preview()
        self.assertEqual(s.digest(clone/'tex/leg_l.png'),s.digest(clone/'tex/leg_r.png'))
        (clone/'tex/leg_r.png').write_bytes(fixture.png('orange'))
        with self.assertRaisesRegex(ValueError,'双腿'):
            self.op('publish',key=prev['key'],install=True,replace=True)
        self.assertFalse((self.root/'figures'/prev['pack_id']).exists())

    def test_skirt_cut_and_unpaired_shoe_need_separate_reviews(self):
        legs = Image.new('RGBA',(200,135))
        legs.paste('orange',(0,0,200,36))
        legs.paste('navy',(60,36,90,135))
        legs.paste('blue',(110,36,140,135))
        self.set_layer('legwear',(150,318),legs)
        self.set_layer('footwear',(210,440),Image.new('RGBA',(30,30),'red'))
        self.op('change',op='legs',side='1',gap=0,dx=0,dy=0,scale=1)
        _,prev = self.preview()
        review = prev['legReview']
        self.assertTrue(review['trimmed'])
        self.assertTrue(review['shoeMismatch'])
        self.assertEqual(review['shoeSides'],[0])
        self.assertTrue((self.d/review['cutImage']).is_file())
        self.assertEqual({x['code'] for x in prev['checks']},{'skirt-cut','shoes'})
        for checked in (['skirt-cut'],['shoes']):
            with self.assertRaisesRegex(ValueError,'确认'):
                self.op('publish',key=prev['key'],install=True,reviewed=checked)
        self.assert_unpublished(prev)
        self.assertTrue(self.op('publish',key=prev['key'],install=True,
                                reviewed=['skirt-cut','shoes'])['ok'])

    def test_removing_approved_motion_invalidates_pack(self):
        aid = s.uid()
        path = self.d/'motion.png'
        fixture.pose_sheet('sit').save(path)
        state = s.load(self.d)
        state['extra_actions'] = [dict(id=aid,name='喝豆奶',trigger='manual',chance=18,
                                       status='preview',path=s.rel(self.d,path))]
        s.save(self.d,state)
        self.op('extra-action-approve',action_id=aid)
        pack,prev = self.preview()
        self.assertIn('action_'+aid+'_pose',s.verify(pack))
        self.op('extra-action-delete',action_id=aid)
        self.assertNotIn('preview',s.load(self.d))
        with self.assertRaises(ValueError):
            self.op('publish',key=prev['key'],install=False)
        pack,_ = self.preview()
        self.assertNotIn('action_'+aid+'_pose',s.verify(pack))

    def test_before_image_uses_original_coordinates_before_edit_or_hide(self):
        self.set_layer('topwear',(200,242),Image.new('RGBA',(95,80),'orange'))
        self.op('change',op='edit',part='topwear',visible=False)
        mask = Image.new('RGBA',(512,512))
        ImageDraw.Draw(mask).rectangle((1,1,14,14),fill='black')
        self.op('change',op='extract',part='nose',white=False,
                mask=base64.b64encode(fixture.png_bytes(mask)).decode())
        _,prev = self.preview()
        before = self.d/prev['before']
        self.assertEqual(before.name,'before.png')
        with Image.open(before) as image:
            self.assertEqual(image.size,(512,512))
            self.assertEqual(image.getpixel((243,279)),(255,165,0,255))
            self.assertEqual(image.getpixel((6,6))[3],0)


if __name__ == '__main__':
    unittest.main()
