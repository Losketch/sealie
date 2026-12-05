"""Regression tests for cubic centerline fitting and quadratic outline output."""
from __future__ import annotations
import math
import sys
from pathlib import Path
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from bezier_fit import fit_polyline, _bezier
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.recordingPen import RecordingPen


class BezierFitTests(unittest.TestCase):
    def test_exact_line_remains_a_line(self):
        segments = fit_polyline([(0, 0), (10, 0), (20, 0), (30, 0)])
        self.assertEqual(segments, [(None, None, (30.0, 0.0))])

    def test_sampled_cubic_is_fitted_within_tolerance(self):
        source = ((0.0, 0.0), (30.0, 80.0), (70.0, 80.0), (100.0, 0.0))
        points = [_bezier(source, index / 40) for index in range(41)]
        segments = fit_polyline(points, tolerance=0.4)
        self.assertTrue(segments)
        self.assertTrue(any(control_1 is not None for control_1, _, _ in segments))
        self.assertEqual(segments[-1][2], points[-1])

        starts = [points[0]]
        starts.extend(segment[2] for segment in segments)
        maximum = 0.0
        for point in points:
            nearest = float("inf")
            for start, (control_1, control_2, end) in zip(starts, segments):
                if control_1 is None:
                    samples = [(
                        start[0] + (end[0] - start[0]) * step / 200,
                        start[1] + (end[1] - start[1]) * step / 200,
                    ) for step in range(201)]
                else:
                    cubic = (start, control_1, control_2, end)
                    samples = [_bezier(cubic, step / 200) for step in range(201)]
                nearest = min(nearest, *(math.dist(point, sample) for sample in samples))
            maximum = max(maximum, nearest)
        self.assertLessEqual(maximum, 0.4)

    def test_sharp_corner_is_preserved_as_a_segment_boundary(self):
        segments = fit_polyline([
            (0, 0), (10, 0), (20, 0), (20, 10), (20, 20)
        ])
        self.assertEqual([segment[2] for segment in segments], [
            (20.0, 0.0), (20.0, 20.0)
        ])

    def test_closed_smooth_loop_returns_to_its_start(self):
        points = [
            (50 * math.cos(index * math.tau / 64),
             50 * math.sin(index * math.tau / 64))
            for index in range(64)
        ]
        segments = fit_polyline(points, closed=True, tolerance=0.4)
        self.assertEqual(len(segments), 4)
        self.assertEqual(segments[-1][2], points[0])
        self.assertTrue(all(segment[0] is not None for segment in segments))

    def test_subunit_microcusp_is_preserved_as_line_segments(self):
        points = [
            (702.8579260027111, 300.7472290885894),
            (702.8579750377991, 300.74737642397287),
            (703.1337386115454, 300.7524177957682),
            (702.857926002711, 300.74722908858973),
        ]
        segments = fit_polyline(points)
        self.assertEqual([segment[2] for segment in segments], points[1:])
        self.assertTrue(all(segment[0] is None for segment in segments))

    def test_closed_loop_with_one_corner_is_not_dropped(self):
        points = [
            (0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0),
            (40.0, 1.0), (45.0, 8.0), (40.0, 16.0), (30.0, 20.0),
            (20.0, 20.0), (10.0, 20.0), (0.0, 20.0), (-5.0, 10.0),
        ]
        segments = fit_polyline(points, closed=True)
        self.assertTrue(segments)
        self.assertEqual(segments[-1][2], points[0])

    def test_rejects_nonfinite_points_and_invalid_tolerance(self):
        with self.assertRaises(ValueError):
            fit_polyline([(0, 0), (float("nan"), 1)])
        with self.assertRaises(ValueError):
            fit_polyline([(0, 0), (1, 1)], tolerance=0)

    def test_cubic_outline_converter_emits_quadratic_beziers(self):
        recording = RecordingPen()
        pen = Cu2QuPen(recording, 0.05)
        pen.moveTo((0, 0))
        pen.curveTo((0, 10), (10, 10), (10, 0))
        pen.closePath()
        operators = [operator for operator, _ in recording.value]
        self.assertIn("qCurveTo", operators)
        self.assertNotIn("curveTo", operators)

    def test_stroke_backend_feeds_cubics_and_records_quadratics(self):
        # This isolates the adapter contract from PathOps' native geometry.
        try:
            import compact_backend
        except ModuleNotFoundError:
            self.skipTest("compact_backend is supplied by the target repository")

        class FakePath:
            last = None

            def __init__(self):
                self.calls = []
                FakePath.last = self

            def moveTo(self, *point):
                self.calls.append(("moveTo", point))

            def lineTo(self, *point):
                self.calls.append(("lineTo", point))

            def cubicTo(self, *points):
                self.calls.append(("cubicTo", points))

            def close(self):
                self.calls.append(("close", ()))

            def stroke(self, *args):
                self.calls.append(("stroke", args))

            def convertConicsToQuads(self, *args):
                self.calls.append(("convertConicsToQuads", args))

            def draw(self, pen):
                pen.moveTo((0, 0))
                pen.curveTo((0, 10), (10, 10), (10, 0))
                pen.closePath()

        fake_pathops = mock.Mock()
        fake_pathops.Path = FakePath
        with mock.patch.object(compact_backend, "pathops", fake_pathops):
            curve = ((0.0, 0.0), (10.0, 15.0), (20.0, 15.0), (30.0, 0.0))
            points = [_bezier(curve, index / 20) for index in range(21)]
            value = compact_backend._stroke(points, False, 15.0)
        self.assertTrue(any(call[0] == "cubicTo" for call in FakePath.last.calls))
        self.assertTrue(any(operator == "qCurveTo" for operator, _ in value))
        self.assertFalse(any(operator == "curveTo" for operator, _ in value))


if __name__ == "__main__":
    unittest.main()
