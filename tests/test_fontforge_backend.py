import importlib.util, sys, types, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
class FakeFont:
 def __init__(self): self.ascent=800; self.descent=200
 @property
 def em(self): return self.ascent+self.descent
 @em.setter
 def em(self,new_em):
  old=self.ascent+self.descent; d=self.descent
  self.descent=round(int(new_em)*d/old); self.ascent=int(new_em)-self.descent
class FakeGlyph:
 def __init__(self,name,unicode_value):
  self.glyphname=name; self.unicode=unicode_value; self.width=900; self.calls=[]
 def changeWeight(self,*args): self.calls.append(args)
class FakeFontWithGlyphs:
 def __init__(self,glyphs): self._glyphs=glyphs
 def glyphs(self): return iter(self._glyphs)
class FontForgeBackendTests(unittest.TestCase):
 @staticmethod
 def load_backend():
  fake=types.ModuleType('fontforge'); fake.font=FakeFont
  spec=importlib.util.spec_from_file_location('fontforge_backend_test',ROOT/'tools'/'fontforge_backend.py')
  module=importlib.util.module_from_spec(spec)
  with patch.dict(sys.modules,{'fontforge':fake}): spec.loader.exec_module(module)
  return module
 def test_internal_ascent_and_descent_sum_to_fixed_1024_upm(self):
  font=self.load_backend().configure_font('Sealie','Regular',400,1024,896,192)
  self.assertEqual(font.em,1024); self.assertEqual((font.ascent,font.descent),(832,192))
  self.assertEqual((font.hhea_ascent,font.hhea_descent),(896,-192))
  self.assertEqual((font.os2_typoascent,font.os2_typodescent),(896,-192))
 def test_backend_rejects_non_1024_em_input(self):
  with self.assertRaisesRegex(ValueError,'requires unitsPerEm 1024'):
   self.load_backend().configure_font('Sealie','Regular',400,1088,896,192)
 def test_master_plan_requires_the_current_regular_base_width(self):
  backend=self.load_backend()
  masters=[
   {'style':'Light','weight':300,'stroke_width':23.5},
   {'style':'Regular','weight':400,'stroke_width':30.0},
   {'style':'Medium','weight':500,'stroke_width':36.5},
   {'style':'SemiBold','weight':600,'stroke_width':43.0},
   {'style':'Bold','weight':700,'stroke_width':49.5},
  ]
  self.assertEqual(backend.validate_masters(masters),masters[1])
  masters[1]={'style':'Regular','weight':400,'stroke_width':31.0}
  with self.assertRaisesRegex(ValueError,'Regular base stroke width must be 30'):
   backend.validate_masters(masters)
 def test_native_change_weight_deltas_are_based_on_regular_stem_width(self):
  backend=self.load_backend()
  regular={'style':'Regular','weight':400,'stroke_width':30.0}
  expected={'Light':-6.5,'Regular':0.0,'Medium':6.5,'SemiBold':13.0,'Bold':19.5}
  for style,delta in expected.items():
   master={'style':style,'stroke_width':30.0+delta}
   self.assertEqual(backend.weight_delta(master,regular),delta)
 def test_native_change_weight_calls_fontforge_once_on_each_mapped_glyph(self):
  backend=self.load_backend()
  notdef=FakeGlyph('.notdef',-1)
  glyph=FakeGlyph('u3D001',0x3D001)
  font=FakeFontWithGlyphs([notdef,glyph])
  regular={'style':'Regular','stroke_width':30.0}
  bold={'style':'Bold','stroke_width':49.5}
  self.assertEqual(backend.apply_native_change_weight(font,bold,regular),19.5)
  self.assertEqual(notdef.calls,[])
  self.assertEqual(glyph.calls,[(19.5,'CJK',0,0,'squish',0)])
  self.assertEqual(glyph.width,1024)
 def test_regular_master_is_not_modified_by_change_weight(self):
  backend=self.load_backend()
  glyph=FakeGlyph('u3D001',0x3D001)
  font=FakeFontWithGlyphs([glyph])
  regular={'style':'Regular','stroke_width':30.0}
  self.assertEqual(backend.apply_native_change_weight(font,regular,regular),0.0)
  self.assertEqual(glyph.calls,[])
if __name__=='__main__': unittest.main()
