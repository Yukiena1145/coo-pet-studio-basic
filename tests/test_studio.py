"""Offline regression checks. No provider requests, real installation or project edits."""
import sys, io, json, shutil, tempfile, unittest, threading, time, base64, urllib.error
import inspect
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server as s
from core import expressions as ex,artwork,config,split

def png(color='blue',size=(256,256)):
    b=io.BytesIO();Image.new('RGBA',size,color).save(b,'PNG');return b.getvalue()

def png_bytes(image):
    b=io.BytesIO();image.save(b,'PNG');return b.getvalue()

def pose_sheet(eid):
    im=Image.new('RGBA',(480,520),(0,0,0,0));d=ImageDraw.Draw(im)
    if eid=='sleep':
        d.ellipse((24,150,456,390),fill='pink')
    else:
        d.polygon([(175,26),(305,26),(340,150),(310,270),(320,475),(265,475),(240,315),(215,475),(160,475),(170,270),(140,150)],fill='pink')
    return im

class MasterCandidates(unittest.TestCase):
    def test_request_overrides_master_defaults_and_limits_retries(self):
        saved=dict(candidates=2,workers=1,retries=1,size='768x1024')
        # Fail every attempt before submission so the exact retry budget is observable.
        for settings,request,count,attempts,size in [
            ({},{},3,2,'1024x1536'),
            (saved,{},2,2,'768x1024'),
            (saved,dict(count=1,workers=1,retries=0),1,1,'768x1024'),
            (saved,dict(count=1,retries=2,size='512x768'),1,3,'512x768'),
            (dict(candidates=1,retries=0),{},1,1,'1024x1536'),
            (saved,dict(count=0,retries=-1),1,1,'768x1024'),
            (dict(candidates=9,retries=5),{},8,3,'1024x1536'),
        ]:
            with self.subTest(settings=settings,request=request), tempfile.TemporaryDirectory() as tmp:
                d=Path(tmp)
                job=s.Job(d,'master')
                provider=dict(base_url='https://example.invalid',api_key='',model='mock',timeout=1)
                error=s.llm.ApiError('preflight failed',retry_safe=True)
                with (patch.object(s,'load',return_value={'art':{}}),
                      patch.object(s,'provider',return_value=provider),
                      patch.object(config,'load',return_value={'master':settings}),
                      patch.object(s.time,'sleep'),
                      patch.object(s.llm,'gen_image',side_effect=error) as api):
                    with self.assertRaisesRegex(ValueError,'preflight failed'):
                        s.candidates(job,d,request)
                self.assertEqual(len(job.cards),count)
                self.assertEqual(api.call_count,count*attempts)
                self.assertEqual({call.kwargs['size'] for call in api.call_args_list},{size})

class Studio(unittest.TestCase):
    def test_leg_cloning_removes_wide_skirt_hem_from_leg_source(self):
        folder=Path(tempfile.mkdtemp())
        try:
            source=Image.new('RGBA',(128,128),(0,0,0,0));draw=ImageDraw.Draw(source)
            draw.rectangle((14,38,113,64),fill=(40,30,110,255))
            draw.rectangle((39,62,54,115),fill=(245,220,230,255))
            draw.rectangle((72,62,87,115),fill=(245,220,230,255))
            leg_path=folder/'legwear.png';source.save(leg_path)
            items={'legwear':dict(name='legwear',_name='legwear',_src=leg_path,left=0,top=0,right=128,bottom=128,w=128,h=128)}
            warn=[]
            artwork.legs(items,(128,128),folder,dict(side='auto',gap=0,dx=0,dy=0,scale=1),warn)
            self.assertTrue(any('裙摆' in x for x in warn))
            for name in ('studio_leg_l','studio_leg_r'):
                im=artwork.rgba(items[name]['_src'])
                rgb=np.asarray(im)[:,:,:3]
                alpha=np.asarray(im)[:,:,3]>60
                # The dress-blue region must not survive in cloned leg pieces.
                self.assertFalse(np.any(alpha & (rgb[:,:,2]>90) & (rgb[:,:,0]<100)))
                self.assertGreater(int(alpha.sum()),100)
        finally:
            shutil.rmtree(folder,ignore_errors=True)

    def test_preview_warns_when_torso_layer_is_missing(self):
        st=s.load(self.d)
        st['layers']=[layer for layer in st['layers'] if layer['name']!='topwear']
        _,preview=s.build(self.d,st,{})
        self.assertTrue(any('没有识别到上衣/躯干' in warning for warning in preview['warnings']))

    def test_oversized_nose_fragment_is_dropped_without_changing_face(self):
        folder=Path(tempfile.mkdtemp())
        try:
            face_path=folder/'face.png';nose_path=folder/'nose.png'
            Image.new('RGBA',(50,60),(240,190,200,255)).save(face_path)
            overlay=Image.new('RGBA',(48,55),(0,0,0,0))
            ImageDraw.Draw(overlay).rectangle((5,5,30,34),fill=(70,40,90,255))
            overlay.save(nose_path)
            face=dict(name='face',_name='face',_src=face_path,left=100,top=100,right=150,bottom=160,w=50,h=60)
            nose=dict(name='nose',_name='nose',_src=nose_path,left=102,top=102,right=150,bottom=157,w=48,h=55)
            items={'face':face,'nose':nose};warnings=[]
            before=np.asarray(artwork.rgba(face_path)).copy()
            artwork._merge_oversized_nose(items,(256,256),folder,warnings)
            self.assertNotIn('nose',items)
            self.assertIn('鼻子',warnings[0])
            self.assertEqual(items['face']['_src'],face_path)
            self.assertTrue(np.array_equal(before,np.asarray(artwork.rgba(items['face']['_src']))))
        finally:
            shutil.rmtree(folder,ignore_errors=True)

    def test_wide_clothing_fragment_is_not_an_arm(self):
        torso=dict(w=236,h=261)
        self.assertTrue(artwork._arm_size_suspicious(dict(w=112,h=197),torso))
        self.assertTrue(artwork._arm_size_suspicious(dict(w=195,h=217),torso))
        self.assertFalse(artwork._arm_size_suspicious(dict(w=26,h=117),dict(w=95,h=80)))

    def test_skirt_leg_bleed_is_removed_only_at_the_shared_skin_edge(self):
        folder=Path(tempfile.mkdtemp())
        try:
            skirt=Image.new('RGBA',(120,100),(0,0,0,0))
            leg=Image.new('RGBA',(120,100),(0,0,0,0))
            ds,dl=ImageDraw.Draw(skirt),ImageDraw.Draw(leg)
            ds.rectangle((20,10,99,84),fill=(245,245,255,255))
            ds.rectangle((35,70,53,92),fill=(244,180,145,255))
            dl.rectangle((35,70,53,99),fill=(244,180,145,255))
            skirt.save(folder/'skirt.png');leg.save(folder/'leg.png')
            items={
                'bottomwear':dict(_src=folder/'skirt.png',left=0,top=0,right=120,bottom=100,w=120,h=100),
                'legwear':dict(_src=folder/'leg.png',left=0,top=0,right=120,bottom=100,w=120,h=100)}
            warn=[]
            artwork._remove_leg_bleed_from_skirt(items,(120,100),folder,warn)
            result=artwork.rgba(items['bottomwear']['_src'])
            self.assertEqual(result.getpixel((43,80))[3],0)
            self.assertGreater(result.getpixel((43,30))[3],200)
            self.assertTrue(warn)
        finally:
            shutil.rmtree(folder,ignore_errors=True)

    def test_suspicious_arm_pixels_remain_in_pack_as_body_layer(self):
        st=s.load(self.d)
        path=self.d/'layers'/'handwear-r.png'
        Image.new('RGBA',(112,197),(50,40,120,255)).save(path)
        st['layers'].append(dict(name='handwear-r',file=s.rel(self.d,path),left=80,top=180,right=192,bottom=377,w=112,h=197))
        self.st=st
        packed,_=s.build(self.d,st,{})
        arm=s.verify(packed)['arm_r']
        self.assertEqual(arm['parent'],'waist')

    def test_empty_optional_layer_is_omitted_and_reported(self):
        st={'canvas':[128,128],'layers':[]}
        folder=Path(tempfile.mkdtemp())
        try:
            for name,box in [('face',(32,20,64,60)),('objects',(0,0,120,120))]:
                im=Image.new('RGBA',(box[2]-box[0],box[3]-box[1]),(0,0,0,0))
                if name=='face':ImageDraw.Draw(im).ellipse((2,2,28,38),fill='pink')
                f=folder/(name+'.png');im.save(f)
                st['layers'].append(dict(name=name,file=str(f.relative_to(folder)),left=box[0],top=box[1],right=box[2],bottom=box[3],w=box[2]-box[0],h=box[3]-box[1]))
            master=folder/'master.png';Image.new('RGBA',(128,128),'white').save(master)
            result=artwork.prepare(folder,st,folder/'render',master)
            self.assertIn('objects',result['removed'])
            self.assertFalse(any(x['name']=='objects' for x in result['layers']))
        finally:
            shutil.rmtree(folder,ignore_errors=True)

    def test_reference_action_clues_survive_as_separate_project_notes(self):
        design,habit=s.split_reference_notes('粉色双马尾，黑蝴蝶结。双手捧着豆奶杯正在喝。')
        self.assertIn('双马尾',design)
        self.assertNotIn('豆奶',design)
        self.assertIn('豆奶',habit)
        prompt=s.master_prompt({'requirement':'图中角色正在喝豆奶','character_lock':design,'master_prompt':''})
        self.assertIn('双手空着',prompt)
        self.assertNotIn('豆奶',prompt)

    def test_soy_milk_action_prompt_keeps_character_and_makes_prop_readable(self):
        prompt=s.extra_action_prompt('喝豆奶','双手捧着喝一口','蓝发，圆眼，白外套')
        self.assertIn('同一角色',prompt)
        self.assertIn('吸管',prompt)
        self.assertIn('脸和眼睛完全露出',prompt)
        self.assertIn('蓝发，圆眼，白外套',prompt)

    def test_outfit_factory_accepts_text_only_designs(self):
        run=s.create_outfit_run(self.d,dict(name='文字裤子',category='clothing'))['run_id']
        with patch.object(s.llm,'text_chat',return_value='保持角色外观，设计一条与原画风格一致的高腰短裤。'):
            s.outfit_prompt_job(s.Job(self.d,'outfit:'+run+':prompt'),self.d,
                                {'run_id':run,'brief':'纯文字设计一条和上衣同风格的裤子','reference_id':''})
        _,state=s.outfit_run(self.d,run)
        self.assertIn('高腰短裤',state['prompt'])
        self.assertEqual(state['active_reference_id'],'')
        with patch.object(s.llm,'gen_image',return_value=[png('pink',(256,256))]):
            s.outfit_templates_job(s.Job(self.d,'outfit:'+run+':templates'),self.d,
                                   {'run_id':run,'prompt':state['prompt'],'count':1,'reference_id':''})
        _,state=s.outfit_run(self.d,run)
        self.assertEqual(len(state['candidates']),1)

    def test_long_dress_has_a_separate_neutral_wardrobe_reference(self):
        original=s.digest(s.master(self.d,s.load(self.d)))
        with patch.object(s,'provider',return_value={}),patch.object(ex,'generate',return_value=pose_sheet('sit')):
            job=s.Job(self.d,'wardrobe-base')
            job.run(s.wardrobe_job,{})
            self.assertEqual(job.status,'done',job.error)
        base=s.load(self.d)
        self.assertNotEqual(s.master(self.d,base),base['wardrobeBase'])
        self.assertEqual(s.digest(s.master(self.d,base)),original)
        run=s.create_outfit_run(self.d,dict(name='新裙长',category='clothing',useBase=True))
        _,outfit=s.outfit_run(self.d,run['run_id'])
        self.assertTrue(s.safe(self.d,outfit['guide']).is_relative_to(s.outfit_run_path(self.d,run['run_id'])))
        seen=[]
        def generate(*args,**kw):
            with Image.open(kw['image']) as sample,Image.open(s.master(self.d,base)) as original:
                seen.append((sample.size,original.size))
            return [png('pink',(256,256))]
        with patch.object(s,'provider',return_value={'base_url':'http://127.0.0.1','api_key':'test','model':'mock','timeout':10}),patch.object(s.llm,'gen_image',side_effect=generate):
            job=s.Job(self.d,'templates')
            try:s.outfit_templates_job(job,self.d,dict(run_id=run['run_id'],prompt='新裙子',count=1))
            except ValueError:self.fail(str(job.cards))
        self.assertGreater(seen[0][0][0],seen[0][0][1])
        self.assertEqual(s.digest(s.master(self.d,s.load(self.d))),original)
        model={'parts':[dict(id='face',box=[100,0,40,45]),dict(id='skirt',box=[100,45,40,50]),
                        dict(id='leg_l',box=[105,100,12,15]),dict(id='leg_r',box=[123,100,12,15])]}
        self.assertEqual(s.wardrobe.profile(model,{},dict(underSkirt=False))['resolved'],'long')
        folder=self.root/'short';(folder/'tex').mkdir(parents=True)
        alpha=Image.new('RGBA',(40,100));ImageDraw.Draw(alpha).rectangle((8,0,31,54),fill='pink')
        ImageDraw.Draw(alpha).rectangle((0,0,7,99),fill='purple');ImageDraw.Draw(alpha).rectangle((32,0,39,99),fill='purple')
        alpha.save(folder/'tex'/'skirt.png')
        self.assertEqual(s.wardrobe.profile(model,{},dict(underSkirt=False),folder)['resolved'],'short')

    def test_relay_errors_and_safe_preflight_retry(self):
        error=urllib.error.HTTPError('https://relay.test/v1/images/edits',403,'forbidden',{},io.BytesIO(b'code 1010'))
        msg=str(s.llm._http_error(error.url,error,action='参考图编辑'))
        self.assertIn('1010',msg)
        calls=[]
        def flaky(*args,**kwargs):
            calls.append(1)
            if len(calls)==1:raise s.llm.ApiError('匿名线路检查失败',retry_safe=True)
            return [png()]
        with patch.object(s.llm,'gen_image',side_effect=flaky):
            s.candidates(s.Job(self.d,'master'),self.d,dict(count=1,workers=1,retries=1,size='1024x1536'))
        self.assertEqual(len(calls),2)

    def test_rejected_batch_does_not_resubmit(self):
        job=s.Job(self.d,'master')
        with patch.object(s.llm,'gen_image',side_effect=s.llm.ApiError('HTTP 403 · 1010',status=403)) as api:
            with self.assertRaisesRegex(ValueError,'1010'):
                s.candidates(job,self.d,dict(count=5,workers=3,retries=2))
        self.assertEqual(api.call_count,1)
        self.assertEqual(sum(c['state']=='已暂停' for c in job.cards.values()),4)

    def test_changed_provider_cannot_reuse_key(self):
        with patch.object(s.llm,'list_models') as api:
            with self.assertRaisesRegex(ValueError,'密钥'):
                self.op('models',role='image',base_url='https://new.invalid',api_key='')
            api.assert_not_called()
        self.op('config',providers={'image':{'base_url':'https://new.invalid','model':'image'}})
        self.assertFalse(config.role_cfg('image')['api_key'])
        self.assertEqual(config.role_cfg('chat')['api_key'],'test')

    def test_chat_list_is_not_filtered_and_force_refresh_works(self):
        with patch.object(s.llm,'list_models',return_value=dict(all=['chat','image'],models=['image'],image_count=1)):
            self.assertEqual(self.op('models',role='chat')['models'],['chat','image'])
            self.assertEqual(self.op('auto-model',force=True)['model'],'image')

    def test_model_list_prefers_image_capable_models(self):
        with patch.object(s.llm,'list_models',return_value={
            'all':['gpt-4o','gpt-image-1'],'models':['gpt-image-1'],'image_count':1,'count':2}):
            result=s.program('models',dict(role='image',base_url='http://relay.test/v1',api_key='test'),b'',{})
        self.assertEqual(result['models'],['gpt-image-1'])

    def test_preserve_custom_model_and_stop_on_text_only_catalog(self):
        config.save({'providers':{'image':{'model':'custom-art-id'}}})
        with patch.object(s.llm,'list_models') as listing:
            self.assertEqual(s.provider('image')['model'],'custom-art-id')
            listing.assert_not_called()
        config.save({'providers':{'image':{'model':'gpt-4o'}}})
        with patch.object(s.llm,'list_models',return_value=dict(all=['gpt-4o'],models=[],image_count=0)):
            with self.assertRaisesRegex(ValueError,'生图模型'):s.provider('image')
        with patch.object(s.llm,'list_models',side_effect=s.llm.ApiError('HTTP 403',status=403)):
            with self.assertRaisesRegex(s.llm.ApiError,'403'):s.provider('image')

    def test_provider_auto_switches_text_model_to_image_model(self):
        config.save({'providers':{'image':{'base_url':'http://relay.test/v1','api_key':'test','model':'gpt-4o'}}})
        with patch.object(s.llm,'list_models',return_value={
            'all':['gpt-4o','gpt-image-1'],'models':['gpt-image-1'],'image_count':1,'count':2}):
            picked=s.provider('image')
        self.assertEqual(picked['model'],'gpt-image-1')
        self.assertEqual(config.role_cfg('image')['model'],'gpt-image-1')

    def test_light_gray_matte_is_removed_without_erasing_white_character_detail(self):
        im=Image.new('RGBA',(256,256),(236,236,236,255))
        ImageDraw.Draw(im).rectangle((78,35,178,220),fill=(255,255,255,255))
        with patch.object(ex.llm,'gen_image',return_value=[png_bytes(im)]):
            clean=ex.generate(dict(base_url='mock',api_key='test',model='mock',timeout=1),'test',Path('unused'))
        ar=np.asarray(clean)
        self.assertEqual(ar[0,0,3],0)
        self.assertEqual(ar[100,120,3],255)

    def test_confirmed_extra_action_is_packaged_as_callable_motion(self):
        aid='ab12cd34ef56ab78';asset_id='action_'+aid
        path=self.d/'artwork'/'extra-actions'/'preview.png';path.parent.mkdir(parents=True,exist_ok=True)
        pose_sheet('sit').save(path)
        st=s.load(self.d)
        st['extra_actions']=[dict(id=aid,name='喝豆奶',prompt='双手捧豆奶',trigger='manual',chance=18,
                                   path=s.rel(self.d,path),status='preview')]
        s.save(self.d,st)
        s.extra_action_approve(self.d,aid)
        pack,_=s.build(self.d,s.load(self.d),{})
        by=s.verify(pack);manifest=s.read(pack/'figure.json')
        self.assertEqual(manifest['version'],s.VERSION)
        self.assertIn(asset_id+'_pose',by)
        motion=next(x for x in manifest['vocab'] if x['id']=='action-'+aid)
        self.assertEqual(motion['kind'],'motion')
        self.assertEqual(motion['names']['zh'],['喝豆奶'])
        model=s.read(pack/'model.json')
        self.assertEqual(model['customActions'][0]['id'],asset_id)
        self.assertIn("mode.startsWith('action_')",(pack/'figure.js').read_text(encoding='utf-8'))

    def test_custom_motion_names_fit_coopanion_vocabulary(self):
        path=self.d/'action.png'
        pose_sheet('thinking').save(path)
        names=['喝豆奶','喝豆奶','开心','wave','\ufeff【 ＜,，、＞ 】', 'a'+'🥛'*28,'a'+'🥛'*22,
               'action-0000000000000009','喝 豆，奶']
        st=s.load(self.d)
        st['extra_actions']=[dict(id=f'{i:016x}',name=name,trigger='manual',chance=18,
                                  path=s.rel(self.d,path),status='approved')
                             for i,name in enumerate(names,1)]
        pack,_=s.build(self.d,st,dict(density=1))
        manifest=s.read(pack/'figure.json')
        words=manifest['vocab']
        self.assertEqual([a['name'] for a in s.read(pack/'model.json')['customActions']],names)
        self.assertEqual(sum(w['id'].startswith('action-') for w in words),len(names))
        used=set()
        for word in words:
            self.assertRegex(word['id'],r'^[a-z0-9][a-z0-9-]{0,31}$')
            self.assertNotIn(word['id'],used)
            used.add(word['id'])
            self.assertIn(word['kind'],('expression','motion'))
            self.assertGreater(word['seconds'],0)
            self.assertTrue(any(v.strip() for v in word['about'].values()))
            for aliases in word['names'].values():
                for alias in aliases:
                    self.assertTrue(alias)
                    self.assertNotIn(alias,used)
                    used.add(alias)
                    self.assertNotRegex(alias,r'[,，、\s【】<>＜＞\ufeff]')
                    self.assertLessEqual(len(alias.encode('utf-16-le')),64)

    def test_wide_custom_action_preserves_standing_height_and_foot_center(self):
        path=self.d/'wide.png'
        im=Image.new('RGBA',(680,400))
        draw=ImageDraw.Draw(im)
        draw.rectangle((60,0,179,399),fill='pink')
        draw.rectangle((180,110,659,180),fill='blue')
        im.save(path)
        st=s.load(self.d)
        aid='ab12cd34ef56ab78'
        st['extra_actions']=[dict(id=aid,name='小扇子',path=s.rel(self.d,path),status='approved')]
        pack,_=s.build(self.d,st,{})
        by=s.verify(pack)
        x,y,w,h=by['action_'+aid+'_pose']['box']
        cx=sum(by[k]['box'][0]+by[k]['box'][2]/2 for k in ('leg_l','leg_r'))/2
        self.assertAlmostEqual(h,216)
        self.assertAlmostEqual(y+h,256)
        self.assertAlmostEqual(w,324)
        self.assertAlmostEqual(x+w*(60/600),cx)
        view=s.read(pack/'model.json')['view']
        self.assertGreater(view[2],x+w)

    def test_manifest_version_comes_from_studio_or_template(self):
        meta=artwork.prepare(self.d,s.load(self.d),self.d/'edit',self.d/'input.png')
        template_version=s.read(s.TEMPLATE.with_suffix('.json'))['version']
        for i,expected in enumerate((template_version,'42.0.1')):
            if i:meta['studioVersion']=expected
            pack=self.d/f'pack{i}'
            s.assemble.build_pack(layers_meta=meta,layers_dir=self.d,out_dir=pack,
                                  pack_id='mock',name_zh='测试',density=1,template_js=s.TEMPLATE)
            self.assertEqual(s.read(pack/'figure.json')['version'],expected)

    def test_split_wait_has_hard_and_idle_timeout(self):
        params=inspect.signature(split.split_master).parameters
        self.assertEqual(params['timeout_sec'].default,3600)
        self.assertEqual(params['idle_timeout_sec'].default,1800)
        self.assertIn('cancelled',params)

    def test_cancel_prompt_removes_queued_or_interrupts_running_job(self):
        calls=[]
        def fake_api(host,path,payload=None,timeout=60):
            calls.append((path,payload))
            if path=='/queue':return {'queue_pending':[[1,'pending-id']], 'queue_running':[[1,'running-id']]}
            return {}
        with patch.object(split,'_api',fake_api):
            split._cancel_prompt('http://127.0.0.1:8188','pending-id')
            split._cancel_prompt('http://127.0.0.1:8188','running-id')
        self.assertIn(('/queue',{'delete':['pending-id']}),calls)
        self.assertIn(('/interrupt',{'prompt_id':'running-id'}),calls)

    def test_reference_action_clues_stay_out_of_neutral_master(self):
        observed=('角色固定外观：粉色双马尾、黑色蝴蝶结、白色上衣。\n'
                  '临时动作与道具线索：双手捧着豆奶杯正在喝。')
        design,habit=s.split_reference_notes(observed)
        self.assertIn('双马尾',design)
        self.assertNotIn('豆奶',design)
        self.assertIn('豆奶',habit)
        prompt=s.master_prompt({'requirement':'参考图片里角色正在喝豆奶',
                                'character_lock':design,'master_prompt':''})
        self.assertIn('双手空着',prompt)
        self.assertIn('自然站姿',prompt)
        self.assertIn('禁止坐卧',prompt)
        self.assertNotIn('豆奶',prompt)

    def test_master_prompt_locks_a_visible_right_facing_angle(self):
        prompt=s.master_prompt({'character_lock':'粉色双马尾','master_prompt':'角色正面站立'})
        self.assertIn('鼻尖与脸部中线略偏向画面右侧',prompt)
        self.assertIn('脸不能正对镜头',prompt)
        self.assertIn('画面左侧的远眼略窄',prompt)
        self.assertIn('手里空无一物',prompt)

    def test_leg_source_keeps_screen_side_when_only_one_half_is_visible(self):
        folder=self.root/'single-leg';folder.mkdir()
        im=Image.new('RGBA',(512,512),(0,0,0,0))
        ImageDraw.Draw(im).rectangle((330,250,375,445),fill='pink')
        path=folder/'legwear.png';im.save(path)
        hand=Image.new('RGBA',(512,512),(0,0,0,0))
        ImageDraw.Draw(hand).rectangle((220,250,260,445),fill='blue')
        custom=folder/'singleleg.png';hand.save(custom)
        item=lambda name,file:dict(name=name,_name=name,_src=file,left=0,top=0,right=512,bottom=512,w=512,h=512)
        items={'legwear':item('legwear',path),'singleleg':item('singleleg',custom)}
        artwork.legs(items,(512,512),folder,dict(side='1',gap=0,dx=0,dy=0,scale=1),[])
        self.assertIn('studio_leg_l',items)
        self.assertIn('studio_leg_r',items)
        self.assertTrue((folder/'studio_leg_l.png').is_file())

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.root=root
        for mod,key,path in [(s,'PROJECTS',root/'projects'),(s,'PACKS',root/'packs'),(config,'CONFIG_PATH',root/'config.json')]:
            p=patch.object(mod,key,path);p.start();self.addCleanup(p.stop)
        config.save(dict(install=dict(target=str(root/'figures')),providers={k:dict(model='mock',base_url='http://127.0.0.1',api_key='test') for k in ['image','vision','chat']}))
        pid=s.program('upload',{},png('white',(512,512)),{})['id']
        self.d=s.project(pid)
        self.pid=pid
        self.op('choose',file='input.png')
        self.st=s.load(self.d)
        self.st.update(canvas=[512,512],layers=[])
        for name,x,y,w,h in [('face',157,85,180,170),('eyebrow-l',185,123,35,6),('eyebrow-r',265,123,35,6),
                         ('irides-l',185,156,35,40),('irides-r',265,156,35,40),('mouth',233,219,22,12),
                         ('topwear',200,242,95,80),('bottomwear',175,320,146,49),('legwear',210,354,80,99),
                         ('footwear',210,440,80,30),('tail',278,285,105,50),('wings',234,290,50,100)]:
            f=self.d/'layers'/(name+'.png');f.parent.mkdir(exist_ok=True)
            im=Image.new('RGBA',(w,h),'pink')
            if name in ('legwear','footwear'):im.paste((0,0,0,0),(30,0,50,h))
            im.save(f)
            self.st['layers'].append(dict(name=name,left=x,top=y,w=w,h=h,bottom=y+h,right=x+w,file=s.rel(self.d,f)))
        s.save(self.d,self.st)
    def op(self,cmd,**kw):return s.program(cmd,dict(id=self.pid,**kw),b'',{})
    def test_automatic_resumes_without_repeating_paid_work(self):
        self.op('project-options',mode='simple',tier='base',pinned=True)
        self.op('project-rename',name='粉铃')
        self.assertEqual(s.project_listing()[0]['mode'],'simple')
        def fake(c,prompt,ref):
            return pose_sheet('sleep' if '趴在地面' in prompt else 'sit')
        with patch.object(ex,'generate',side_effect=fake) as draw,patch.object(s,'candidates') as make:
            for i in range(2):
                job=s.Job(self.d,'auto')
                job.run(s.automatic_job,dict(tier='base'))
                self.assertEqual(job.status,'done',job.error)
                self.assertEqual(draw.call_count,3)
                self.assertFalse(make.called)
                st=s.load(self.d)
                self.assertEqual(st['preview']['name'],'粉铃')
                self.assertFalse(s.automatic.plan(st,'base',ex)['missing'])
                self.assertEqual(st['preview']['motion']['resolved'],'short')
                self.assertNotIn('install',st['steps'])
        self.op('change',op='motion',length='long',wind=62,stride=93,breeze=False)
        pack,summary=s.build(self.d,s.load(self.d),{})
        self.assertEqual(s.read(pack/'model.json')['motion'],dict(length='long',resolved='long',wind=62,stride=93,breeze=False))
        with self.assertRaises(ValueError):self.op('change',op='motion',stride=999)

    def test_automatic_recovers_partial_generation(self):
        def fake(c,prompt,ref):
            if '趴在地面' in prompt:raise ValueError('模拟中断')
            return pose_sheet('sit')
        with patch.object(ex,'generate',side_effect=fake):
            job=s.Job(self.d,'auto')
            job.run(s.automatic_job,dict(tier='base'))
        self.assertEqual(job.status,'error')
        st=s.load(self.d)
        self.assertEqual(s.automatic.plan(st,'base',ex)['missing'],['sleep'])
        self.assertTrue(st['preview'])
        with patch.object(ex,'generate',return_value=pose_sheet('sleep')) as generate:
            job=s.Job(self.d,'auto')
            job.run(s.automatic_job,dict(tier='base'))
            self.assertEqual(job.status,'done',job.error)
            self.assertEqual(generate.call_count,1)
        job=s.Job(self.d,'auto')
        job.cancel.add('*')
        with self.assertRaisesRegex(ValueError,'停止'):s.automatic_job(job,self.d,{})

    def test_wardrobe_never_exports_old_clothes_in_new_poses(self):
        with patch.object(ex,'generate',return_value=pose_sheet('sit')):
            s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['sit','happy'],mode='deform'))
        old=s.load(self.d)
        run=self.op('outfit-start',category='clothing')
        st=run['state']
        self.assertNotIn('sit',st['assets'])
        self.assertIn('happy',st['assets'])
        run_id=run['run_id']
        folder=s.outfit_run_path(self.d,run_id)
        path=folder/'new.png'
        Image.new('RGBA',(512,512),'#f1f1f1').save(path)
        st.update(canvas=old['canvas'],layers=old['layers'],chosen=dict(path=s.rel(self.d,path),key='new'),assets=old['assets'])
        s.save_outfit(self.d,run_id,st)
        b=dict(run_id=run_id,pack_id='trial-dress',generatePoses=True,motion={'length':'long'})
        with patch.object(ex,'generate',side_effect=lambda c,p,r:pose_sheet('sleep' if '趴在地面' in p else 'sit')) as draw:
            for i in range(2):
                s.outfit_preview_job(s.Job(self.d,'outfit'),self.d,b)
                self.assertEqual(draw.call_count,3)
        _,outfit=s.outfit_run(self.d,run_id)
        self.assertEqual(outfit['preview']['motion']['resolved'],'long')
        for eid in ex.POSES:self.assertTrue((self.d/outfit['assets'][eid][0]['path']).is_relative_to(folder))
        self.assertEqual(s.load(self.d)['assets'],old['assets'])

    def test_preferences_and_safe_report(self):
        import zipfile
        url='data:image/png;base64,'+base64.b64encode(png()).decode()
        self.op('appearance',accent='#112233',backgroundImage=url,blur=350)
        prefs=self.root/'studio-appearance.json'
        self.assertEqual(s.read(prefs)['blur'],30)
        self.op('appearance',panX=35,shade=28)
        self.assertEqual(s.read(prefs)['backgroundImage'],url)
        with self.assertRaises(ValueError):self.op('appearance',backgroundImage='not_an_image')
        self.assertTrue(s.workspace.thumb(s,self.d).startswith(b'RIFF'))
        self.st['jobs']=dict(auto=dict(status='error',error='sk-SECRET'))
        self.st['art']['requirement']='PROMPT_SECRET'
        s.save(self.d,self.st)
        for images in (True,False):
            with zipfile.ZipFile(io.BytesIO(s.workspace.diagnostics(s,self.d,images))) as z:
                self.assertEqual('master.png' in z.namelist(),images)
                report=z.read('report.json')
                self.assertNotIn(b'SECRET',report)
                self.assertNotIn(str(self.d).encode(),report)
                self.assertTrue(json.loads(report)['jobs']['auto']['failed'])

    def test_legs_and_tail(self):
        for side in ('0','1','auto'):
            self.op('change',op='legs',side=side,gap=-90,dx=0,dy=0,scale=1)
            pack,summary=s.build(self.d,s.load(self.d),{})
            by=s.verify(pack)
            self.assertEqual(by['tail']['parent'],'tailBend')
            self.assertEqual(by['wings']['parent'],'wings')
            self.assertAlmostEqual(sum(by['leg_l']['box'][1::2]),256,places=1)
            self.assertNotEqual(by['leg_l']['parent'],by['leg_r']['parent'])
    def test_publish_restore(self):
        self.op('preview')
        st=s.load(self.d)
        k=st['preview']['key']
        self.assertTrue(self.op('publish',key=k,install=True)['ok'])
        self.assertTrue(self.op('publish',key=k,install=True)['confirm'])
        self.assertEqual(len(self.op('publish',key=k,install=True,replace=True)['backups']),2)
        self.op('reset',level='all')
        cur=s.load(self.d)
        self.assertFalse(cur.get('layers'))
        self.op('history',key=cur['versions'][0]['key'])
        self.assertTrue(s.load(self.d)['layers'])
        self.assertTrue((self.root/'figures'/st['pack_id']/'figure.js').exists())
    def test_faces(self):
        j=s.Job(self.d,'expr')
        s.expressions(j,self.d,dict(items=[k for k in ex.FACES if k!='neutral']+['talk'],mode='deform'))
        st=s.load(self.d);self.assertEqual(len(st['assets']),19)
        pack,_=s.build(self.d,st,{})
        by=s.verify(pack)
        self.assertTrue(by['face@shy']['overlay'])
        self.assertTrue((pack/'tex/mouth@mix.png').exists())
        self.assertIn('iris_l@love',by)
        self.assertIn('mouth@surprised',by)
    def test_ai_sheet(self):
        prompts=[]
        def sheet(c,prompt,ref):
            prompts.append(prompt)
            if '托腮' in prompt:return pose_sheet('thinking')
            im=Image.new('RGBA',(1024,1024));draw=ImageDraw.Draw(im)
            for pos in [(185,123,35,6),(265,123,35,6),(185,156,35,40),(265,156,35,40),(233,219,22,12)]:
                x,y,w,h=pos
                draw.ellipse(tuple(round(512+z*730/115) for z in [x-242.5,y-177,x+w-242.5,y+h-177]),fill='pink')
            return im
        with patch.object(ex,'generate',sheet):
            s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['happy','thinking'],mode='ai'))
        st=s.load(self.d)
        self.assertEqual(len(st['assets']['happy']),4)
        self.assertFalse(any(a.get('target','').startswith('iris_') for a in st['assets']['happy']))
        self.assertIn('眼睛、眼白、虹膜、瞳孔、睫毛和视线方向必须原样保留',prompts[0])
        self.assertEqual(len(st['assets']['thinking']),1)
        self.assertEqual(st['assets']['thinking'][0]['id'],'thinking')
        self.assertIsNone(st['assets']['thinking'][0].get('target'))
        pack,_=s.build(self.d,st,{})
        by=s.verify(pack)
        self.assertIn('thinking_pose',by)
        self.assertNotIn('iris_r@thinking',by)
        self.assertAlmostEqual(by['thinking_pose']['box'][3],216)
        with patch.object(ex,'generate',return_value=Image.new('RGBA',(1024,1024),'white')):
            with self.assertRaises(ValueError):s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['happy'],mode='ai'))
        self.assertEqual(s.load(self.d)['assets'],st['assets'])

    def test_ai_mouth_only_keeps_expression_parts_and_checks_mouth(self):
        s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['happy'],mode='deform'))
        def mouth_image(*args,**kwargs):
            prompt=args[3]
            self.assertIn('左侧是原脸',prompt)
            self.assertIn('原画',prompt)
            im=Image.new('RGBA',(256,256))
            ImageDraw.Draw(im).arc((62,100,194,158),190,350,fill=(164,99,109,235),width=7)
            import io
            buf=io.BytesIO();im.save(buf,'PNG')
            return [buf.getvalue()]
        with patch.object(s.llm,'gen_image',mouth_image):
            try:s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['happy'],mode='mouth'))
            except ValueError as e:self.fail(f'{e}: {s.load(self.d).get("errors")}')
        assets=s.load(self.d)['assets']['happy']
        self.assertTrue(any(a.get('source')=='local' and a.get('target')=='face' for a in assets))
        ai=next(a for a in assets if a.get('source')=='ai-mouth')
        self.assertEqual(ai['target'],'mouth')
        pack,_=s.build(self.d,s.load(self.d),{})
        model=s.read(pack/'model.json')
        lip=next(p for p in model['parts'] if p['id']=='mouth@happy')
        self.assertTrue((pack/'tex/mouth@happy.png').is_file())
        self.assertLess(lip['box'][2],model['parts'][0]['box'][2])
        before=s.digest(s.safe(self.d,ai['path']))
        with patch.object(s.llm,'gen_image',return_value=[png('white')]):
            with self.assertRaisesRegex(ValueError,'未通过'):
                s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['happy'],mode='mouth'))
        after=s.load(self.d)['assets']['happy']
        kept=next(a for a in after if a.get('source')=='ai-mouth')
        self.assertEqual(s.digest(s.safe(self.d,kept['path'])),before)

    def test_thinking_redraw_replaces_old_parts_and_keeps_last_good(self):
        def draw(**opts):
            return s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['thinking'],**opts))
        with patch.object(s.llm,'gen_image') as api:
            draw(mode='deform')
            api.assert_not_called()
        im=Image.new('RGBA',(512,512))
        ink=ImageDraw.Draw(im)
        ink.rectangle((96,40,350,440),fill='pink')
        ink.rectangle((320,160,481,230),fill='pink')
        buf=io.BytesIO();im.save(buf,'PNG')
        with patch.object(s.llm,'gen_image',return_value=[buf.getvalue()]) as api, patch.object(s,'build') as build:
            draw(mode='deform',thinkingPose=True)
            self.assertIn('画面右侧',api.call_args.args[3])
            draw(mode='mouth',thinkingHand='left')
            build.assert_not_called()
            self.assertEqual(api.call_count,2)
            self.assertIn('托腮',api.call_args.args[3])
            self.assertIn('画面左侧',api.call_args.args[3])
            self.assertEqual(api.call_args.kwargs['image'],self.d/'input.png')
            self.assertTrue(api.call_args.kwargs['transparent'])
        st=s.load(self.d)
        self.assertEqual(len(st['assets']['thinking']),1)
        s.invalidate(st,5)
        pack,_=s.build(self.d,st,{})
        parts=s.verify(pack)
        x,y,w,h=parts['thinking_pose']['box']
        self.assertAlmostEqual(y+h,256)
        legs=[parts[k]['box'] for k in ('leg_l','leg_r')]
        self.assertAlmostEqual(x+w*127.5/386,sum(l[0]+l[2]/2 for l in legs)/2)
        with patch.object(s.llm,'gen_image',return_value=[png('white')]):
            with self.assertRaisesRegex(ValueError,'未通过'):draw(mode='mouth')
        self.assertEqual(s.load(self.d)['assets'],st['assets'])
        self.op('asset-upload',eid='thinking',data='data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode())
        self.op('change',op='pose',pose='thinking',x=3,y=-4,scale=1.1)
        pack,_=s.build(self.d,s.load(self.d),{})
        x,y,w,h=s.verify(pack)['thinking_pose']['box']
        self.assertAlmostEqual(y+h,252)
        self.assertAlmostEqual(h,237.6)

    def test_poses(self):
        refs=[]
        def fake(c,prompt,ref):
            refs.append(ref.name)
            if ref.name=='sit-reference.png':
                padded=ex.rgba(ref)
                original=ex.rgba(self.d/s.load(self.d)['assets']['sit'][0]['path'])
                self.assertGreater(padded.width,original.width)
                self.assertGreater(padded.height,original.height)
                self.assertEqual(padded.crop(padded.getbbox()).tobytes(),original.tobytes())
            eid='sleep' if '趴在地面' in prompt else 'sit'
            return pose_sheet(eid)
        with patch.object(ex,'generate',fake):
            s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['sleep','dizzy','sit']))
        self.assertEqual(refs[-1],'sit-reference.png')
        pack,_=s.build(self.d,s.load(self.d),{})
        by=s.verify(pack)
        for k in ex.POSES:
            part=by[k+'_pose']
            self.assertTrue(part['hiddenByDefault'])
            self.assertEqual(part['parent'],'pose')
            self.assertAlmostEqual(sum(part['box'][1::2]),256)
        self.assertLess(by['sleep_pose']['box'][3],by['sit_pose']['box'][3])

    def test_full_pose_prompt_spells_out_shape_and_accepts_tan_matte(self):
        prompts=[]
        def fake(c,prompt,ref):
            prompts.append(prompt)
            im=Image.new('RGBA',(512,512),(0,0,0,0))
            ImageDraw.Draw(im).ellipse((120,60,392,440),fill='pink')
            return im
        with patch.object(ex,'generate',fake):
            s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['sit','dizzy','sleep'],mode='deform'))
        self.assertIn('坐地整图贴图',prompts[0])
        self.assertTrue(any('横向趴地整图贴图' in p for p in prompts))
        self.assertTrue(any('漩涡眼' in p for p in prompts))
        self.assertNotIn('sit',s.load(self.d).get('errors',{}))
    def test_cache(self):
        def fake(host,src,out,**opts):
            shutil.copytree(self.d/'layers',out/'layers')
            return dict(layers=s.load(self.d)['layers'] if not s.load(self.d).get('splitKey') else self.st['layers'],canvas=[512,512])
        with patch.object(split,'split_master',side_effect=fake) as mock:
            for i in range(2):s.do_split(s.Job(self.d,'split'),self.d,{})
            self.assertEqual(mock.call_count,1)
            config.save(dict(split=dict(depth=320)))
            s.do_split(s.Job(self.d,'split'),self.d,{})
            self.assertEqual(mock.call_count,2)
            s.do_split(s.Job(self.d,'split'),self.d,{'force':True})
            self.assertEqual(mock.call_count,3)
    def test_candidate_selection(self):
        ready=threading.Event()
        def image(*args,**kw):
            if ready.is_set(): time.sleep(.32)
            ready.set()
            return [png()]
        with patch.object(s.llm,'gen_image',image):
            self.op('master',count=3,workers=1)
            for i in range(100):
                if s.load(self.d).get('master_candidates'):break
                time.sleep(.01)
            first=s.load(self.d)['master_candidates'][0]
            self.op('choose',file=first)
            self.assertTrue(s.running(self.d,'master'))
            while s.running(self.d,'master'):time.sleep(.05)
            st=s.load(self.d)
            self.assertEqual(first,st['chosen']);self.assertEqual(len(set(st['master_candidates'])),3)
            self.assertFalse(st.get('layers'))
    def test_edit_mask(self):
        im=Image.new('RGBA',(512,512));ImageDraw.Draw(im).rectangle((210,352,236,470),fill='black')
        buf=io.BytesIO();im.save(buf,'PNG')
        self.op('change',op='extract',mask=base64.b64encode(buf.getvalue()).decode(),part='singleleg',white=False)
        pack,_=s.build(self.d,s.load(self.d),{})
        self.assertIn('leg_l',s.verify(pack))
    def test_duplicate(self):
        for invalid in ['Upper','too-long'*5,'coo','a_a','']:
            with self.assertRaises(ValueError):s.packid(invalid)

    def test_unwind_both_destinations(self):
        self.op('preview')
        st=s.load(self.d);k=st['preview']['key']
        self.op('publish',key=k,install=True)
        old=[self.root/group/st['pack_id'] for group in ('packs','figures')]
        for dest in old:(dest/'original').write_text('unchanged')
        rename=Path.rename
        def fail_once(path,target):
            if path.name.startswith('prepare-') and target==old[1]:raise PermissionError('test')
            return rename(path,target)
        with patch.object(Path,'rename',fail_once):
            with self.assertRaises(PermissionError):self.op('publish',key=k,install=True,replace=True)
        for dest in old:
            s.verify(dest)
            self.assertEqual((dest/'original').read_text(),'unchanged')
    def test_old_project(self):
        st=self.st.copy()
        st.pop('version')
        st['master_candidates']=['input.png']
        st['art']=dict(master_prompt='身体微侧约20度面朝画面右侧',requirement='')
        shutil.copy(self.d/'input.png',self.d/'master_chosen.png')
        s.write(self.d/'layers.json',dict(layers=st['layers'],canvas=st['canvas']))
        s.write(self.d/'state.json',st)
        cur=s.load(self.d)
        self.assertEqual(cur['chosen'],'input.png')
        self.assertIn('15',cur['art']['master_prompt'])
        self.assertEqual(cur['art']['requirement'],s.DEFAULT)
        self.assertNotIn('version',s.read(self.d/'state.json'))
        self.op('preview')
        self.assertTrue(s.load(self.d).get('preview'))
    def test_collect_and_graph(self):
        folder=self.root/'source';folder.mkdir()
        meta=dict(width=512,height=512,layers=[])
        for layer in self.st['layers']:
            f='unique_314_'+layer['name']+'.png'
            shutil.copy(self.d/layer['file'],folder/f)
            meta['layers'].append(dict(**layer,filename=f))
        s.write(folder/'unique_314_layers.json',meta)
        graph=split._graph('input.png','unique',512,8,'nf4',False,256)
        self.assertEqual(graph['5']['inputs']['resolution_depth'],256)
        saved,out=split._collect('',{},'unique',self.d/'cache',lambda *a:None,folder)
        self.assertEqual(out['canvas'],[512,512])
        self.assertEqual(len(saved),len(self.st['layers']))
        (folder/'unique_314_mouth.png').unlink()
        with self.assertRaises(split.SplitError):
            split._collect('',{},'unique',self.d/'bad',lambda *a:None,folder)

    def test_collect_removes_edge_connected_gray_brown_layer_matte(self):
        folder=self.root/'matte-source';folder.mkdir()
        matte=Image.new('RGBA',(120,120),(142,126,111,255))
        draw=ImageDraw.Draw(matte)
        draw.rectangle((42,20,78,104),fill=(30,25,35,255))
        blob=io.BytesIO();matte.save(blob,'PNG')
        src=folder/'unique_314_face.png';src.write_bytes(blob.getvalue())
        meta={'width':120,'height':120,'layers':[{'name':'face','filename':src.name,'left':0,'top':0,'right':120,'bottom':120}]}
        s.write(folder/'unique_314_layers.json',meta)
        saved,_=split._collect('',{},'unique',self.d/'matte-cache',lambda *a:None,folder)
        out=Image.open(self.d/'matte-cache'/'layers'/'face.png').convert('RGBA')
        self.assertEqual(out.getpixel((0,0))[3],0)
        self.assertEqual(out.getpixel((60,60))[:3],(30,25,35))

    def test_collect_keeps_small_black_detail_at_edge(self):
        folder=self.root/'edge-detail';folder.mkdir()
        im=Image.new('RGBA',(120,120),(142,126,111,255))
        ImageDraw.Draw(im).rectangle((0,0,5,5),fill=(10,10,10,255))
        blob=io.BytesIO();im.save(blob,'PNG')
        src=folder/'unique_314_face.png';src.write_bytes(blob.getvalue())
        s.write(folder/'unique_314_layers.json',{'width':120,'height':120,'layers':[{'name':'face','filename':src.name,'left':0,'top':0,'right':120,'bottom':120}]})
        split._collect('',{},'unique',self.d/'edge-cache',lambda *a:None,folder)
        out=Image.open(self.d/'edge-cache'/'layers'/'face.png').convert('RGBA')
        self.assertEqual(out.getpixel((2,2))[:3],(10,10,10))
    def test_polish_and_local_mouth(self):
        with patch.object(s.llm,'vision_chat',return_value='有尾巴') as vision,patch.object(s.llm,'text_chat',return_value='提示词'):
            s.polish(s.Job(self.d,'polish'),self.d,{})
            self.assertIn(s.DEFAULT,vision.call_args.args[3])
        self.assertEqual(s.load(self.d)['art']['character_lock'],'有尾巴')
        config.save(dict(providers={'image':dict(model='')}))
        ids=['happy','shy','angry','love','thinking','wink','surprised','sad','sleepy','smug','pout','worried','determined','flustered','scared','excited','cry','confused','talk']
        with patch.object(s.llm,'gen_image',side_effect=AssertionError('本地表情不应调用生图')):
            s.expressions(s.Job(self.d,'expr'),self.d,dict(items=ids,mode='deform'))
        self.assertTrue(all(k in s.load(self.d)['assets'] for k in ids))
        s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['talk'],mode='ai'))
        self.assertIn('talk',s.load(self.d)['assets'])
    def test_ornament(self):
        im=Image.new('RGBA',(512,512),'white')
        dr=ImageDraw.Draw(im)
        dr.rectangle([65,44,185,130],fill='#322a42')
        dr.rectangle([164,56,185,79],fill='#f2b542')
        im.save(self.d/'input.png')
        pack,summary=s.build(self.d,self.st,{})
        self.assertIn('headwear',summary['repaired'])
        self.assertIn('headwear',s.verify(pack))
        self.op('change',op='edit',part='headwear',visible=False)
        pack,_=s.build(self.d,s.load(self.d),{})
        self.assertNotIn('headwear',s.verify(pack))


    def arm_fixture(self,visible=('handwear-r',)):
        # The source's "right" label is on the viewer's left.
        st=s.load(self.d)
        ref=Image.new('RGBA',(512,512),'pink')
        for name,x in [('handwear-l',268),('handwear-r',200)]:
            file=self.d/'layers'/(name+'.png')
            im=Image.new('RGBA',(26,117),'blue');im.save(file)
            if name in visible:ref.alpha_composite(im,(x,256))
            st['layers'].append(dict(name=name,left=x,top=256,w=26,h=117,bottom=373,right=x+26,file=s.rel(self.d,file)))
        ref.save(self.d/'input.png')
        s.save(self.d,st)

    def test_arm_order_from_pixels(self):
        self.arm_fixture()
        d=self.d
        for side in ('left','right','both'):
            if side=='right':
                ref=Image.new('RGBA',(512,512),'pink')
                ref.paste('blue',(268,256,294,373))
                ref.save(d/'input.png')
            if side=='both':
                ref.paste('blue',(200,256,226,373))
                ref.save(d/'input.png')
            pack,preview=s.build(d,s.load(d),{})
            by=s.verify(pack)
            model=s.read(pack/'model.json')
            self.assertEqual(preview['arms']['handwear-r']['side'],'left')
            for name in ('arm_l','arm_r'):
                front=side=='both' or (side=='left')==(name=='arm_r')
                if front:self.assertGreater(by[name]['z'],by['skirt']['z'])
                else:self.assertLess(by[name]['z'],by['torso_up']['z'])
                x,y,w,h=by[name]['box']
                px,py=model['pivots'][by[name]['parent']]
                self.assertTrue(x<px<x+w and y<py<y+h*.3)
            self.assertEqual(model['nearArmSide'],'left' if side=='both' else side)
            self.assertEqual(by['arm_l' if side=='right' else 'arm_r']['parent'],'armNear')

    def test_arm_edit_preserves_legs_and_expressions(self):
        self.arm_fixture()
        s.expressions(s.Job(self.d,'expr'),self.d,dict(items=['happy'],mode='deform'))
        self.op('change',op='legs',side='1',gap=4,dx=2,dy=0,scale=.96)
        self.op('change',op='edit',part='handwear-r',z=12)
        self.op('change',op='edit',part='bottomwear',z=46)
        orig=s.load(self.d)
        old,_=s.build(self.d,orig,{})
        self.assertEqual(s.verify(old)['arm_r']['z'],12)
        for order in ('right','left','both','auto'):
            self.op('change',op='arms',order=order)
            st=s.load(self.d)
            self.assertEqual(st['legs'],orig['legs'])
            self.assertEqual(st['assets'],orig['assets'])
            pack,_=s.build(self.d,st,{})
            by=s.verify(pack)
            self.assertEqual(by['skirt']['z'],46)
            self.assertGreater(by['arm_l' if order=='right' else 'arm_r']['z'],46)
            for name in ('leg_l','leg_r'):
                self.assertEqual(s.digest(old/'tex'/(name+'.png')),s.digest(pack/'tex'/(name+'.png')))
        self.op('history',key=st['versions'][0]['key'])
        self.assertEqual(s.load(self.d)['armOrder'],'both')

    def test_missing_arm_and_outdated_preview(self):
        self.arm_fixture()
        self.op('change',op='edit',part='handwear-l',visible=False)
        self.op('preview')
        st=s.load(self.d)
        self.assertEqual(list(st['preview']['arms']),['handwear-r'])
        self.assertEqual(st['preview']['studioVersion'],s.VERSION)
        st['preview'].pop('studioVersion')
        s.save(self.d,st)
        self.assertNotIn('preview',s.load(self.d))
        with self.assertRaises(ValueError):
            self.op('publish',key=st['preview']['key'])


    def test_wave_side_independent_of_layer_order(self):
        self.arm_fixture()
        for order in ('auto','left','right','both'):
            self.op('change',op='arms',order=order)
            pack,preview=s.build(self.d,s.load(self.d),{})
            model=s.read(pack/'model.json')
            self.assertTrue(preview['arms']['handwear-l']['wave'])
            self.assertFalse(preview['arms']['handwear-r']['wave'])
            spec=model['wave']
            self.assertEqual(spec['id'],'arm_l')
            arm=s.verify(pack)[spec['id']]
            shoulder=model['pivots'][arm['parent']]
            self.assertLess(shoulder[1],spec['elbow'][1])
            self.assertLess(spec['elbow'][1],spec['wrist'][1])
            self.assertLess(spec['wrist'][1],arm['box'][1]+arm['box'][3])
        self.op('change',op='edit',part='handwear-l',visible=False)
        pack,_=s.build(self.d,s.load(self.d),{})
        self.assertEqual(s.read(pack/'model.json')['wave']['id'],'arm_r')

    def test_ears_behind_face(self):
        st=s.load(self.d)
        for name,x in [('ears-l',294),('ears-r',136),('earwear',320),('animalears',238)]:
            f=self.d/'layers'/(name+'.png')
            f.write_bytes(png('orange',(36,34)))
            st['layers'].append(dict(name=name,file=s.rel(self.d,f),left=x,top=175,w=36,h=34,right=x+36,bottom=209))
        s.save(self.d,st)
        for adjusted in (False,True):
            if adjusted:
                self.op('change',op='edit',part='ears-l',z=78)
                self.op('change',op='edit',part='face',z=49)
            pack,preview=s.build(self.d,s.load(self.d),{})
            by=s.verify(pack)
            self.assertLess(by['ear_l']['z'],by['face']['z'])
            self.assertLess(by['ear_r']['z'],by['face']['z'])
            self.assertGreater(by['earwear']['z'],by['face']['z'])
            self.assertGreater(by['animalears']['z'],by['face']['z'])
            if adjusted:self.assertTrue(any('耳朵' in w for w in preview['warnings']))
        st['layers']=[l for l in st['layers'] if l['name']!='ears-r']
        next(l for l in st['layers'] if l['name']=='ears-l')['name']='ears'
        pack,_=s.build(self.d,st,{})
        by=s.verify(pack)
        self.assertLess(by['ear_r']['z'],by['face']['z'])

    def test_hair_aliases_merge_without_losing_source_pixels(self):
        st=s.load(self.d)
        for name,x,color in [('back hair',24,(235,35,45,255)),('hairb',376,(32,75,238,255))]:
            f=self.d/'layers'/(name.replace(' ','_')+'.png')
            Image.new('RGBA',(64,72),color).save(f)
            st['layers'].append(dict(name=name,left=x,top=18,w=64,h=72,bottom=90,right=x+64,file=s.rel(self.d,f)))
        s.save(self.d,st)
        with patch.object(artwork,'ornament',return_value=None):
            pack,summary=s.build(self.d,s.load(self.d),{})
        model=s.read(pack/'model.json')
        ids=[p['id'] for p in model['parts']]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(ids.count('hair_back'),1)
        self.assertTrue(any('hair_back 已合并 2 个来源图层' in w for w in summary['warnings']))
        with Image.open(pack/'tex/hair_back.png') as texture:
            pixels=np.asarray(texture.convert('RGBA'))
        self.assertTrue(np.any(np.all(pixels==[235,35,45,255],axis=2)))
        self.assertTrue(np.any(np.all(pixels==[32,75,238,255],axis=2)))

    def test_runtime_wind_has_low_amplitude_clothing_and_sleeve_targets(self):
        runtime=(Path(__file__).resolve().parents[1]/'template'/'figure.js').read_text(encoding='utf-8')
        self.assertIn("topwearSway: { kind: 'warp', parent: 'waist'",runtime)
        self.assertIn("armNearCloth: { kind: 'rot', parent: 'armNear'",runtime)
        self.assertIn("armFarCloth: { kind: 'rot', parent: 'armFar'",runtime)
        self.assertIn('topwear: spring(58, 11, 2.2)',runtime)
        self.assertIn('windForce * 1.8',runtime)
        self.assertIn('windForce * 1.15',runtime)


if __name__=='__main__':unittest.main()

