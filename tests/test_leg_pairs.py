"""Offline geometry checks for paired shoes and asymmetric legs."""
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import artwork


class LegPairs(unittest.TestCase):
    size = (160,160)
    legs = [((48,55,65,121),'pink'), ((89,57,109,120),'blue')]
    shoes = [((45,115,70,133),'red'), ((86,115,116,135),'green')]

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def put(self,name,areas):
        image = Image.new('RGBA',self.size)
        draw = ImageDraw.Draw(image)
        for box,color in areas:
            draw.rectangle(box,fill=color)
        box = image.getbbox()
        return artwork.layer(name,image.crop(box),box,self.folder)

    def render(self,mode='both',legs=None,shoes=None,**settings):
        items = {'legwear':self.put('legwear',self.legs if legs is None else legs)}
        if shoes is None:
            shoes = self.shoes
        if shoes:
            items['footwear'] = self.put('footwear',shoes)
        self.warnings = []
        self.review = artwork.legs(items,self.size,self.folder,dict(side=mode,**settings),self.warnings)
        self.assertNotIn('footwear',items)
        self.parts = [items['studio_leg_'+side] for side in 'lr']
        return [artwork.rgba(p['_src']) for p in self.parts]

    def test_automatic_pair_preserves_two_different_shoes(self):
        left,right=self.render('match')
        self.assertEqual(self.review['mode'],'both')
        self.assertEqual(self.review['selected'],'both')
        self.assertEqual(left.getpixel((left.width//2,left.height-3)),(255,0,0,255))
        self.assertEqual(right.getpixel((right.width//2,right.height-3)),(0,128,0,255))

    def test_automatic_pair_falls_back_to_the_complete_side(self):
        left,right=self.render('match',shoes=self.shoes[1:])
        self.assertEqual(self.review['selected'],'1')
        self.assertEqual(left.tobytes(),right.tobytes())

    def test_distinct_shoes_keep_color_and_share_baseline(self):
        left,right = self.render(gap=-100,dy=4,scale=1.1)
        self.assertEqual(self.review['selected'],'both')
        self.assertEqual(self.review['shoeSides'],[0,1])
        self.assertEqual(left.size,right.size)
        self.assertEqual(left.getbbox()[3],left.height)
        self.assertEqual(right.getbbox()[3],right.height)
        self.assertEqual(left.getpixel((left.width//2,left.height-3)),(255,0,0,255))
        self.assertEqual(right.getpixel((right.width//2,right.height-3)),(0,128,0,255))
        a,b = self.parts
        self.assertEqual(a['bottom'],140)
        self.assertEqual(a['bottom'],b['bottom'])
        self.assertLess(a['right'],b['left'])
        for side in (0,1):
            self.assertTrue((self.folder/f'side{side}.png').is_file())

    def test_touching_shoe_heels_split_only_at_two_aligned_cuffs_and_soles(self):
        shoes=Image.new('RGBA',(100,40))
        draw=ImageDraw.Draw(shoes)
        for x in (15,65):
            draw.rounded_rectangle((x,0,x+19,37),radius=7,fill='blue')
        draw.rectangle((41,15,58,20),fill='blue')
        boxes={0:(15,0,36,80),1:(64,0,85,80)}
        split=artwork._touching_shoes(boxes,shoes,artwork._pair_boxes(shoes),[])
        self.assertEqual(len(split),2)
        self.assertLessEqual(split[0][2],split[1][0])
        broken=Image.new('RGBA',(100,40))
        ImageDraw.Draw(broken).rectangle((41,33,58,38),fill='blue')
        connected=Image.alpha_composite(shoes,broken)
        # The touching-heel pixels must not trigger a center split if the
        # two cuff baselines do not provide a matching open seam.
        draw=ImageDraw.Draw(connected)
        draw.rectangle((41,0,58,14),fill='blue')
        self.assertEqual(len(artwork._touching_shoes(boxes,connected,[(5,0,95,40)],[])),1)

    def test_offset_notches_are_not_a_safe_seam(self):
        image=Image.new('RGBA',(100,40),'navy')
        d=ImageDraw.Draw(image)
        d.rectangle((41,0,48,9),fill=(0,0,0,0))
        d.rectangle((51,32,58,39),fill=(0,0,0,0))
        ankles={0:(15,0,36,80),1:(64,0,85,80)}
        self.assertEqual(len(artwork._touching_shoes(ankles,image,[image.getbbox()],[])),1)
        d.rectangle((41,32,48,39),fill=(0,0,0,0))
        self.assertEqual(len(artwork._touching_shoes(ankles,image,[image.getbbox()],[])),2)

    def test_only_one_shoe_is_not_split_or_assigned_to_the_other_leg(self):
        with self.assertRaisesRegex(ValueError,'鞋子.*自动选择'):
            self.render(shoes=self.shoes[1:])
        left,right = self.render('auto',shoes=self.shoes[1:])
        self.assertEqual(self.review['selected'],'1')
        self.assertEqual(self.review['shoeSides'],[1])
        self.assertEqual(left.tobytes(),right.tobytes())
        self.assertEqual(left.width,31)
        self.assertTrue(any('左腿未配到' in w for w in self.warnings))

    def test_displaced_shoe_cannot_float_or_change_the_baseline(self):
        shoes = [self.shoes[0],((89,127,107,145),'yellow')]
        with self.assertRaisesRegex(ValueError,'匹配'):
            self.render(shoes=shoes)
        self.render('auto',shoes=shoes)
        self.assertEqual(self.review['shoeSides'],[0])
        self.assertEqual(self.parts[0]['bottom'],134)
        self.assertTrue(any('错位' in w for w in self.warnings))

    def test_joined_shoes_cannot_be_used_as_a_pair(self):
        with self.assertRaisesRegex(ValueError,'鞋子.*自动选择'):
            self.render(shoes=[((45,115,116,135),'green')])

    def test_custom_leg_uses_its_own_baseline_and_ignores_split_shoes(self):
        items = {'legwear':self.put('legwear',self.legs),
                 'singleleg':self.put('singleleg',[((80,52,106,127),'black')]),
                 'footwear':self.put('footwear',self.shoes[1:])}
        warnings = []
        review = artwork.legs(items,self.size,self.folder,dict(side='custom'),warnings)
        self.assertEqual(review['selected'],'custom')
        self.assertEqual(items['studio_leg_l']['bottom'],128)
        self.assertFalse(any('鞋' in w for w in warnings))

    def test_one_leg_keeps_its_width_and_its_actual_side(self):
        with self.assertRaisesRegex(ValueError,'独立.*自动选择'):
            self.render(legs=self.legs[1:],shoes=[])
        left,right = self.render('auto',legs=self.legs[1:],shoes=[])
        self.assertEqual(self.review['selected'],'1')
        self.assertEqual(left.width,21)
        self.assertEqual(left.tobytes(),right.tobytes())
        self.assertTrue((self.folder/'side1.png').exists())
        self.assertFalse((self.folder/'side0.png').exists())

    def test_no_separate_footwear_required_when_already_part_of_the_leg(self):
        left,right = self.render(shoes=[])
        self.assertEqual(self.review['shoeSides'],[])
        self.assertNotEqual(left.tobytes(),right.tobytes())
        self.assertFalse(self.warnings)

    def test_mismatched_heights_need_manual_choice(self):
        with self.assertRaisesRegex(ValueError,'尺寸.*自动选择'):
            self.render(legs=[self.legs[0],((89,92,109,120),'blue')],shoes=[])

    def test_removed_skirt_is_retained_for_review(self):
        legs = [((9,20,148,54),'red'),*self.legs]
        self.render(legs=legs,shoes=[])
        self.assertTrue(self.review['trimmed'])
        cut = artwork.rgba(self.folder/'skirt-cut.png')
        self.assertEqual(cut.getpixel((0,0)),(255,0,0,255))
        self.assertLess(cut.height,40)
        self.assertGreater(self.parts[0]['top'],50)


if __name__ == '__main__':
    unittest.main()
