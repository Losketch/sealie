import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import svg_to_ttf as m
import native_stroke as n
import svg_native_contour_probe as probe
from sealie_bounds import source_bounds, errors

REF=(252,-96,772,672)
BAD=(252,-1012,772,672)

class Point:
    def __init__(self,x,y,on_curve=True): self.x=x;self.y=y;self.on_curve=on_curve

class Contour(list):
    closed=False
    def moveTo(self,x,y): self.append(Point(x,y))
    def lineTo(self,x,y): self.append(Point(x,y))
    def dup(self):
        c=Contour(Point(p.x,p.y,p.on_curve) for p in self); c.closed=self.closed;return c

class Layer(list):
    is_quadratic=False
    def __iadd__(self,c): self.append(c);return self
    def dup(self): return Layer(c.dup() for c in self)
    def boundingBox(self):
        p=[p for c in self for p in c];return min(x.x for x in p),min(x.y for x in p),max(x.x for x in p),max(x.y for x in p)
    def stroke(self,*args,**opts):
        # Mock geometry: rectangular bounding box, NOT FontForge output.
        self.calls=(args,opts)
        self.source=tuple((p.x,p.y) for p in self[0]),self[0].closed
        b=self.boundingBox(); r=args[1]/2; self[:]=make_layer((b[0]-r,b[1]-r,b[2]+r,b[3]+r))

def make_layer(box):
    if box is None:return Layer()
    c=Contour(Point(x,y) for x,y in [(box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])]); c.closed=True;return Layer([c])

class FF:
    @staticmethod
    def layer(order):
        assert order is False
        return Layer()
    @staticmethod
    def contour(order):
        assert order is False
        return Contour()

class Glyph:
    unicode=0x3D66E
    def __init__(self):self.foreground=Layer()
    def setLayer(self,layer,index):
        assert index==1; self.foreground=layer.dup()
    def boundingBox(self):return self.foreground.boundingBox()
    def clear(self):self.foreground=Layer()

class TestNative(unittest.TestCase):
    def test_order(self):
        self.assertEqual([x[0] for x in m.import_modes()],['accuracy-100','accuracy-050','accuracy-025','accuracy-010','no-simplify'])
    def test_no_simplify_all_attempts(self):
        self.assertEqual(len(m.import_modes(simplify=False)),4)
        self.assertTrue(all(not opts['simplify'] for _,opts in m.import_modes(simplify=False)))
    def test_no_retry(self):self.assertEqual(len(m.import_modes(retry=False)),1)
    def test_invalid_accuracy(self):
        for a in (0,-1,math.nan,math.inf):
            with self.assertRaises(ValueError):m.import_modes(a)
    def test_dedup(self):self.assertEqual([x[0] for x in m.import_modes(.5)],['accuracy-050','accuracy-025','accuracy-010','no-simplify'])
    def test_defaults(self):
        s=n.Stroke('s',((1,2),(3,4)),False); l=n.stroke_layer(FF,s)
        self.assertEqual(l.source,(((1,-30),(3,-28)),False))
        self.assertEqual(l.calls,(('circular',30.),dict(cap='round',join='round',accuracy=1.,extrema=False,simplify=True,removeoverlap='contour')))
    def test_dot(self):
        l=n.stroke_layer(FF,n.Stroke('dot',((1,2),(1,2)),False));self.assertEqual(l.source,(((1,-30),),False));self.assertEqual(l.boundingBox(),(-14,-45,16,-15))
    def test_move_only(self):self.assertFalse(n.stroke_layer(FF,n.Stroke('m',((1,2),),False)))
    def test_closed(self):
        l=n.stroke_layer(FF,n.Stroke('s',((1,2),(3,4),(5,6)),True));self.assertTrue(l.source[1]);self.assertEqual(len(l.source[0]),3)
    def test_real_probe_equivalence(self):
        count=0
        for cp in (0x3D66E,0x3D7F2,0x3D86E):
            p=Path(__file__).parent/'native-fixtures'/f'U{cp:X}.svg'; data=p.read_bytes(); strokes,b=n.parse_strokes(data,cp)
            self.assertEqual(b,source_bounds(data,cp))
            for s,node in zip(strokes,ET.fromstring(data)[0]):
                l=n.stroke_layer(FF,s); old=probe.native_stroke(FF,node,'contour',1.,True)
                self.assertEqual((l.source,l.calls),(old.source,old.calls));count+=1
        self.assertEqual(count,40)
    def test_all_native_fixtures(self):
        for p in (Path(__file__).parent/'native-fixtures').glob('*.svg'):
            cp=int(p.stem[1:],16); strokes,ref=n.parse_strokes(p.read_bytes(),cp); layer,rows=n.build_layer(FF,strokes)
            self.assertEqual(len(rows),len(strokes));self.assertLess(errors(layer.boundingBox(),ref)[0],1e-9)
    def test_local_bounds(self):
        s=n.Stroke('bad',((0,0),(1,1)),False)
        with patch.object(n,'stroke_layer',return_value=make_layer((0,0,100,100))):
            with self.assertRaisesRegex(RuntimeError,'bad: local bounds'):n.build_layer(FF,[s])
    def test_open_output(self):
        l=make_layer(REF);l[0].closed=False
        with self.assertRaises(ValueError):n.validate_layer(l,REF)
    def test_nonfinite(self):
        l=make_layer(REF);l[0][0].x=math.nan
        with self.assertRaises(ValueError):n.validate_layer(l,REF)
    def test_default_accepts(self):
        g=Glyph()
        with patch.object(m,'build_layer',return_value=(make_layer(REF),[])) as f:
            mode,opts,attempts=m.stroke_adaptive(FF,g,[],REF);self.assertEqual((mode,len(attempts)),('accuracy-100',1));self.assertEqual(m.bounds(g),REF);self.assertEqual(f.call_args.kwargs['removeoverlap'],'contour')
    def test_retry(self):
        g=Glyph()
        with patch.object(m,'build_layer',side_effect=[(make_layer(BAD),[]),(make_layer(REF),[])]) as f:
            mode,opts,attempts=m.stroke_adaptive(FF,g,[],REF);self.assertEqual((mode,len(attempts)),('accuracy-050',2));self.assertEqual(m.bounds(g),REF)
    def test_no_simplify_fallback(self):
        g=Glyph()
        with patch.object(m,'build_layer',side_effect=[(make_layer(BAD),[])]*4+[(make_layer(REF),[])]):
            mode,opts,attempts=m.stroke_adaptive(FF,g,[],REF);self.assertEqual((mode,opts['simplify'],len(attempts)),('no-simplify',False,5))
    def test_contour_exhaustion_falls_back_to_layer_for_whole_glyph(self):
        g=Glyph()
        calls=[]
        def candidate(*args, **kwargs):
            calls.append(kwargs['removeoverlap'])
            if kwargs['removeoverlap']=='contour':
                raise RuntimeError('contour rejected')
            return make_layer(REF), []
        with patch.object(m,'build_layer',side_effect=candidate):
            mode,opts,attempts=m.stroke_adaptive(FF,g,[],REF)
        self.assertEqual(mode,'accuracy-100')
        self.assertEqual(calls,['contour']*5+['layer'])
        self.assertEqual([row['removeoverlap'] for row in attempts],['contour']*5+['layer'])
        self.assertEqual(attempts[-1]['status'],'OK')
        self.assertEqual(m.bounds(g),REF)

    def test_contour_success_does_not_try_layer(self):
        g=Glyph()
        with patch.object(m,'build_layer',return_value=(make_layer(REF),[])) as build:
            mode,opts,attempts=m.stroke_adaptive(FF,g,[],REF)
        self.assertEqual((mode,len(attempts)),('accuracy-100',1))
        self.assertEqual(build.call_count,1)
        self.assertEqual(build.call_args.kwargs['removeoverlap'],'contour')

    def test_layer_fallback_can_be_disabled(self):
        g=Glyph()
        with patch.object(m,'build_layer',side_effect=RuntimeError('contour rejected')) as build:
            with self.assertRaisesRegex(RuntimeError,'overlap modes: contour'):
                m.stroke_adaptive(FF,g,[],REF,overlap_fallback=False)
        self.assertEqual(build.call_count,5)
        self.assertFalse(g.foreground)

    def test_no_retry_still_allows_one_layer_fallback_attempt(self):
        g=Glyph()
        calls=[]
        def candidate(*args, **kwargs):
            calls.append(kwargs['removeoverlap'])
            if kwargs['removeoverlap']=='contour':
                raise RuntimeError('contour rejected')
            return make_layer(REF), []
        with patch.object(m,'build_layer',side_effect=candidate):
            mode,opts,attempts=m.stroke_adaptive(FF,g,[],REF,retry=False)
        self.assertEqual(mode,'accuracy-100')
        self.assertEqual(calls,['contour','layer'])
        self.assertEqual(len(attempts),2)

    def test_explicit_layer_does_not_trigger_another_fallback(self):
        g=Glyph()
        with patch.object(m,'build_layer',return_value=(make_layer(REF),[])) as build:
            m.stroke_adaptive(FF,g,[],REF,removeoverlap='layer')
        self.assertEqual(build.call_count,1)
        self.assertEqual(build.call_args.kwargs['removeoverlap'],'layer')

    def test_both_overlap_modes_exhausted_fail_the_glyph(self):
        g=Glyph()
        calls=[]
        def candidate(*args, **kwargs):
            calls.append(kwargs['removeoverlap'])
            raise RuntimeError(f"{kwargs['removeoverlap']} rejected")
        with patch.object(m,'build_layer',side_effect=candidate):
            with self.assertRaisesRegex(RuntimeError,'overlap modes: contour, layer') as caught:
                m.stroke_adaptive(FF,g,[],REF)
        self.assertEqual(calls,['contour']*5+['layer']*5)
        self.assertEqual(len(caught.exception.attempts),10)
        self.assertFalse(g.foreground)

    def test_failure_clears(self):
        g=Glyph()
        with patch.object(m,'build_layer',return_value=(make_layer(BAD),[])):
            with self.assertRaises(RuntimeError) as e:m.stroke_adaptive(
                FF,g,[],REF,retry=False,overlap_fallback=False)
            self.assertFalse(g.foreground);self.assertEqual(len(e.exception.attempts),1)
    def test_exception_retry(self):
        g=Glyph()
        with patch.object(m,'build_layer',side_effect=[RuntimeError('stroke'),(make_layer(REF),[])]):
            self.assertEqual(m.stroke_adaptive(FF,g,[],REF)[0],'accuracy-050')
    def test_inward_and_outward(self):self.assertEqual(errors((255,-96,775,672),REF),(3,3,3))
    def test_source_bounds(self):
        p=Path(__file__).parent/'fixtures'/'U3D1BB.svg';self.assertEqual(source_bounds(p.read_bytes(),0x3D1BB),REF)
    def test_bad_transform(self):
        p=Path(__file__).parent/'native-fixtures'/'U3D66E.svg';data=p.read_bytes().replace(b'0 832)',b'0 833)')
        with self.assertRaises(ValueError):n.parse_strokes(data,0x3D66E)

if __name__=='__main__':unittest.main()
