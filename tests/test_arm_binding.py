"""Arm classification and manual overrides, using only temporary layers."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import artwork


class ArmBinding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.master = self.root/'reference.png'
        Image.new('RGBA',(256,256),'white').save(self.master)
        self.state = {'canvas':[256,256],'layers':[],'parts':{}}
        self.add_layer('topwear',80,90,90,75)

    def add_layer(self,name,x,y,w,h,pixels=None):
        im = pixels or Image.new('RGBA',(w,h),'blue')
        filename = name+'.png'
        im.save(self.root/filename)
        layer = dict(name=name,file=filename,left=x,top=y,right=x+w,bottom=y+h,w=w,h=h)
        self.state['layers'] = [v for v in self.state['layers'] if v['name']!=name]+[layer]

    def prepare(self,binding='auto',visible=True):
        self.state['parts']['handwear-l'] = dict(binding=binding,visible=visible)
        result = artwork.prepare(self.root,self.state,self.root/'render',self.master)
        json.dumps(result['armReview'])
        return result

    def test_auto_keeps_the_normal_arm_and_direction(self):
        self.add_layer('handwear-l',151,98,23,100)
        self.add_layer('handwear-r',79,98,23,100)
        result = self.prepare()
        self.assertTrue(result['arms']['handwear-l']['wave'])
        self.assertFalse(result['arms']['handwear-r']['wave'])
        self.assertEqual(result['armReview']['handwear-l']['side'],'right')
        self.assertEqual(result['armReview']['handwear-r']['resolved'],'arm')

    def test_narrow_clothing_or_detached_fragment_is_not_a_shoulder(self):
        for x,y,w,h,reason in [(116,96,18,65,'正中'),(221,93,20,80,'太远'),
                               (151,160,20,48,'高度'),(151,102,8,15,'长度')]:
            with self.subTest(reason=reason):
                self.add_layer('handwear-l',x,y,w,h)
                result = self.prepare()
                self.assertFalse(result['arms'])
                review = result['armReview']['handwear-l']
                self.assertEqual(review['resolved'],'cloth')
                self.assertIn(reason,review['reason'])
                self.assertTrue(any('自动按衣物' in s for s in result['warnings']))

    def test_visible_contour_survives_large_transparent_margins(self):
        im = Image.new('RGBA',(100,125))
        im.paste('blue',(40,20,62,120))
        self.add_layer('handwear-l',111,78,*im.size,pixels=im)
        self.assertIn('handwear-l',self.prepare()['arms'])

    def test_broken_fragments_are_not_a_continuous_arm(self):
        im = Image.new('RGBA',(18,95))
        im.paste('blue',(0,0,18,20))
        im.paste('blue',(0,75,18,95))
        self.add_layer('handwear-l',150,95,*im.size,pixels=im)
        self.assertIn('断开',self.prepare()['armReview']['handwear-l']['reason'])

    def test_manual_arm_accepts_a_wide_sleeve_and_auto_is_reversible(self):
        self.add_layer('handwear-l',145,98,52,91)
        self.assertFalse(self.prepare()['arms'])
        manual = self.prepare('arm')
        self.assertTrue(manual['arms']['handwear-l']['wave'])
        self.assertEqual(manual['armReview']['handwear-l']['binding'],'arm')
        self.assertFalse(any(p.get('_unverified_arm') for p in manual['layers']))
        self.assertFalse(self.prepare()['arms'])

    def test_manual_clothing_stays_in_place_and_the_other_arm_waves(self):
        self.add_layer('handwear-l',151,98,23,100)
        self.add_layer('handwear-r',79,98,23,100)
        result = self.prepare('cloth')
        self.assertEqual(list(result['arms']),['handwear-r'])
        self.assertTrue(result['arms']['handwear-r']['wave'])
        cloth = next(p for p in result['layers'] if p['name']=='handwear-l')
        self.assertTrue(cloth['_unverified_arm'])
        self.assertEqual((cloth['left'],cloth['top']),(151,98))
        self.assertTrue(any('手动指定为衣物' in s for s in result['warnings']))
        self.assertFalse(any('自动按衣物' in s for s in result['warnings']))
        self.assertEqual(self.prepare()['armReview']['handwear-l']['resolved'],'arm')

    def test_hidden_arm_never_reappears_when_forced(self):
        self.add_layer('handwear-l',151,98,23,100)
        result = self.prepare('arm',visible=False)
        self.assertFalse(result['arms'])
        self.assertFalse(result['armReview'])


if __name__ == '__main__':
    unittest.main()
