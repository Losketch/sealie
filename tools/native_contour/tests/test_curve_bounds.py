import math
import random
import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from native_stroke import layer_bounds, _cubic_axis_bounds, validate_layer
from test_svg_to_ttf import Point, Contour, Layer


def layer_for(points):
    c=Contour(Point(*p) for p in points); c.closed=True
    return Layer([c])


class TestCurveBounds(unittest.TestCase):
    def assertBox(self, got, expected):
        for a,b in zip(got,expected): self.assertAlmostEqual(a,b,places=8)

    def test_cubic_control_overshoot_is_not_curve_spike(self):
        # Endpoints at y=0, controls y=20: actual maximum is 15.
        layer=layer_for([(0,0,True),(0,20,False),(30,20,False),(30,0,True)])
        self.assertEqual(layer.boundingBox(),(0,0,30,20))
        self.assertBox(layer_bounds(layer),(0,0,30,15))
        self.assertEqual(validate_layer(layer,(0,0,30,15))[1],0)

    def test_true_spike_rejected(self):
        layer=layer_for([(0,0,True),(0,200,False),(30,200,False),(30,0,True)])
        self.assertAlmostEqual(validate_layer(layer,(0,0,30,15))[1],135)

    def test_closing_curve_offcurve_start(self):
        layer=layer_for([(30,20,False),(30,0,True),(0,0,True),(0,20,False)])
        self.assertBox(layer_bounds(layer),(0,0,30,15))

    def test_circle_rotated_45(self):
        # Circle approximation rotated by 45 degrees: handles extend beyond curve bounds.
        r=15.;k=4*(math.sqrt(2)-1)/3; pts=[]
        for i in range(4):
            a=math.pi/4+i*math.pi/2; b=a+math.pi/2
            pts.extend([(r*math.cos(a),r*math.sin(a),True),
                        (r*(math.cos(a)-k*math.sin(a)),r*(math.sin(a)+k*math.cos(a)),False),
                        (r*(math.cos(b)+k*math.sin(b)),r*(math.sin(b)-k*math.cos(b)),False)])
        layer=layer_for(pts)
        self.assertGreater(layer.boundingBox()[2]-r,1)
        self.assertBox(layer_bounds(layer),(-r,-r,r,r))

    def test_degenerate_linear_derivative(self):
        self.assertEqual(_cubic_axis_bounds(0,20,20,0),(0,15))
        self.assertEqual(_cubic_axis_bounds(5,5,5,5),(5,5))

    def test_invalid_control_count(self):
        with self.assertRaises(ValueError): layer_bounds(layer_for([(0,0,True),(0,1,False),(1,1,True)]))

    def test_no_anchor(self):
        with self.assertRaises(ValueError): layer_bounds(layer_for([(0,0,False),(1,1,False)]))

    def test_random_against_fonttools(self):
        try: from fontTools.misc.bezierTools import calcCubicBounds
        except ImportError: self.skipTest('optional FontTools unavailable')
        rng=random.Random(1301)
        for i in range(2000):
            p=[(rng.uniform(-1500,1500),rng.uniform(-1500,1500)) for _ in range(4)]
            l=layer_for([(*v,j in (0,3)) for j,v in enumerate(p)])
            self.assertBox(layer_bounds(l),calcCubicBounds(*p))

if __name__=='__main__': unittest.main()
