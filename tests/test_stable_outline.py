import math
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from stable_outline import (
    CenterSegment, build_stroke_plan, build_dot_plan, render_stroke,
    topology_signature, contour_area, arc_commands, plan_source_strokes,
)

WEIGHTS = (23.5, 30.0, 36.5, 43.0, 49.5)


def flattened_coordinates(contours):
    values = []
    for contour in contours:
        values.extend(contour.start)
        for command in contour.commands:
            for point in command.points:
                values.extend(point)
    return values


def _orientation(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _proper_intersection(a, b, c, d):
    ab_c = _orientation(a, b, c)
    ab_d = _orientation(a, b, d)
    cd_a = _orientation(c, d, a)
    cd_b = _orientation(c, d, b)
    return ab_c * ab_d < -1e-8 and cd_a * cd_b < -1e-8


def _sample_contour(contour, steps=8):
    points = [contour.start]
    current = contour.start
    for command in contour.commands:
        if command.op == "line":
            current = command.points[0]
            points.append(current)
        else:
            curve = (current, *command.points)
            for index in range(1, steps + 1):
                t = index / steps
                mt = 1 - t
                point = tuple(
                    mt**3 * curve[0][axis]
                    + 3 * mt**2 * t * curve[1][axis]
                    + 3 * mt * t**2 * curve[2][axis]
                    + t**3 * curve[3][axis]
                    for axis in (0, 1)
                )
                points.append(point)
            current = command.points[2]
    if points[-1] == points[0]:
        points.pop()
    return points


def _has_self_intersection(points):
    count = len(points)
    for first in range(count):
        a, b = points[first], points[(first + 1) % count]
        for second in range(first + 1, count):
            if second == first or second == (first + 1) % count or (second + 1) % count == first:
                continue
            c, d = points[second], points[(second + 1) % count]
            if _proper_intersection(a, b, c, d):
                return True
    return False


class StableOutlineTests(unittest.TestCase):
    def assert_same_topology(self, plan):
        signatures = [topology_signature(render_stroke(plan, width)) for width in WEIGHTS]
        self.assertTrue(all(signature == signatures[0] for signature in signatures))
        return signatures[0]

    def test_straight_line_generates_a_round_capsule(self):
        plan = build_stroke_plan([CenterSegment.line((0, 0), (100, 0))])
        signature = self.assert_same_topology(plan)
        self.assertEqual(len(signature), 1)
        self.assertEqual(plan.geometry_mode, "affine-offset")
        self.assertEqual([op for op, _ in signature[0]],
                         ["line", "curve", "curve", "line", "curve", "curve", "close"])
        expected_area = 100 * 30 + math.pi * 15**2
        self.assertAlmostEqual(abs(contour_area(render_stroke(plan, 30)[0])), expected_area, delta=5)

    def test_cubic_centerline_is_flattened_once_for_all_masters(self):
        plan = build_stroke_plan([
            CenterSegment.cubic((0, 0), (0, 100), (100, 100), (100, 0))
        ], tolerance=0.05)
        self.assertGreater(len(plan.centerline_points), 2)
        self.assertEqual(plan.geometry_mode, "affine-offset")
        self.assertGreater(len(plan.intervals[0]), 2)
        self.assert_same_topology(plan)

    def test_cubic_outline_coordinates_are_affine_in_stroke_width(self):
        plan = build_stroke_plan([
            CenterSegment.cubic((0, 0), (0, 100), (100, 100), (100, 0))
        ], tolerance=0.05)
        self.assertEqual(plan.geometry_mode, "affine-offset")
        a = flattened_coordinates(render_stroke(plan, 30.0))
        b = flattened_coordinates(render_stroke(plan, 36.5))
        middle = flattened_coordinates(render_stroke(plan, 33.25))
        self.assertEqual(len(a), len(b))
        self.assertEqual(len(a), len(middle))
        self.assertLess(max(abs(m - (x + y) / 2) for x, y, m in zip(a, b, middle)), 1e-6)

    def test_straight_capsule_coordinates_scale_affinely_with_width(self):
        plan = build_stroke_plan([CenterSegment.line((0, 0), (100, 0))])
        a = flattened_coordinates(render_stroke(plan, 30.0))
        b = flattened_coordinates(render_stroke(plan, 36.5))
        middle = flattened_coordinates(render_stroke(plan, 33.25))
        self.assertEqual(len(a), len(b))
        self.assertEqual(len(a), len(middle))
        # The sweep geometry is piecewise linear between the five masters;
        # the straight-line case remains an exact affine capsule.
        self.assertLess(max(abs(m - (x + y) / 2) for x, y, m in zip(a, b, middle)), 0.5)

    def test_right_angle_join_is_a_round_sweep_not_a_miter_branch(self):
        plan = build_stroke_plan([
            CenterSegment.line((0, 0), (100, 0)),
            CenterSegment.line((100, 0), (100, 100)),
        ])
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assert_same_topology(plan)
        contour = render_stroke(plan, 30)[0]
        self.assertTrue(all(command.op == "curve" for command in contour.commands))
        self.assertLess(contour_area(contour), 0)

    def test_sharp_turn_has_fixed_topology_without_miter_limit_branching(self):
        angle = math.radians(170)
        end = (100 + 100 * math.cos(angle), 100 * math.sin(angle))
        plan = build_stroke_plan([
            CenterSegment.line((0, 0), (100, 0)),
            CenterSegment.line((100, 0), end),
        ])
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assert_same_topology(plan)
        self.assertEqual(len(render_stroke(plan, 30)), 1)

    def test_dot_is_a_four_cubic_circle_for_every_weight(self):
        plan = build_dot_plan((20, 30))
        self.assert_same_topology(plan)
        contours = render_stroke(plan, 30)
        self.assertEqual(len(contours[0].commands), 4)
        self.assertTrue(all(command.op == "curve" for command in contours[0].commands))

    def test_closed_square_generates_oppositely_wound_ring_contours(self):
        plan = build_stroke_plan([
            CenterSegment.line((0, 0), (100, 0)),
            CenterSegment.line((100, 0), (100, 100)),
            CenterSegment.line((100, 100), (0, 100)),
            CenterSegment.line((0, 100), (0, 0)),
        ], closed=True)
        self.assert_same_topology(plan)
        contours = render_stroke(plan, 30)
        self.assertEqual(len(contours), 2)
        self.assertGreater(contour_area(contours[0]), 0)
        self.assertLess(contour_area(contours[1]), 0)

    def test_closed_clockwise_input_is_canonicalized(self):
        plan = build_stroke_plan([
            CenterSegment.line((0, 0), (0, 100)),
            CenterSegment.line((0, 100), (100, 100)),
            CenterSegment.line((100, 100), (100, 0)),
            CenterSegment.line((100, 0), (0, 0)),
        ], closed=True)
        self.assertGreater(contour_area(render_stroke(plan, 30)[0]), 0)
        self.assert_same_topology(plan)

    def test_hole_closes_without_changing_master_topology(self):
        radius = 17
        commands = arc_commands((0, 0), radius, math.pi / 2, 2 * math.pi, 4)
        segments = []
        current = (0, radius)
        for command in commands:
            c1, c2, endpoint = command.points
            segments.append(CenterSegment.cubic(current, c1, c2, endpoint))
            current = endpoint
        plan = build_stroke_plan(segments, closed=True)
        self.assertEqual(len(plan.slots), 2)
        signatures = [topology_signature(render_stroke(plan, width)) for width in WEIGHTS]
        self.assertTrue(all(signature == signatures[0] for signature in signatures))
        hole_areas = [contour_area(render_stroke(plan, width)[1]) for width in WEIGHTS]
        self.assertLess(hole_areas[0], 0)
        self.assertGreaterEqual(abs(hole_areas[-1]), 0)
        self.assertLess(abs(hole_areas[-1]), abs(hole_areas[0]))

    def test_curvature_cusp_is_resolved_by_offset_fill_clipping(self):
        # The apex curvature radius (24 units) is below the maximum brush
        # radius (24.75). The affine offset is singular, but the fallback
        # resolves the folded boundary into one valid open-stroke region.
        plan = build_stroke_plan([
            CenterSegment.cubic((0, 0), (20, 100), (80, 100), (100, 0))
        ], tolerance=0.05)
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assertIn("offset cusp/singularity", plan.fallback_reason)
        self.assertEqual(len(plan.master_samples), 5)
        self.assertEqual(len(plan.slots), 1)
        contours = [render_stroke(plan, width)[0] for width in WEIGHTS]
        self.assertTrue(all(math.isfinite(contour_area(contour)) for contour in contours))
        self.assertTrue(all(contour_area(contour) < 0 for contour in contours))
        self.assertTrue(all(not _has_self_intersection(_sample_contour(contour)) for contour in contours))
        self.assert_same_topology(plan)

    def test_near_collinear_u3d001_turn_keeps_sweep_boundary_closed(self):
        # Three consecutive centerline points from U+3D001 stroke-1.
        # The tiny turn creates short arrangement fragments at maximum width;
        # a radius-only side probe incorrectly classified the boundary as open.
        points = (
            (0.0, 0.0),
            (-0.4246003506977, -32.3299590152792),
            (-0.9028343023256, -66.1884811046508),
        )
        plan = build_stroke_plan([
            CenterSegment.line(points[0], points[1]),
            CenterSegment.line(points[1], points[2]),
        ], path_id="U+3D001 stroke-1")
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assert_same_topology(plan)
        for width in WEIGHTS:
            contour = render_stroke(plan, width)[0]
            self.assertLess(contour_area(contour), 0)
            self.assertFalse(_has_self_intersection(_sample_contour(contour)))

    def test_cusp_on_later_segment_falls_back_with_segment_diagnostic(self):
        plan = build_stroke_plan([
            CenterSegment.line((0, 0), (20, 0)),
            CenterSegment.line((20, 0), (40, 0)),
            CenterSegment.line((40, 0), (60, 0)),
            CenterSegment.cubic((60, 0), (80, 100), (120, 100), (140, 0)),
        ], path_id="stroke-3")
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assertIn("stroke-3, centerline segment 3", plan.fallback_reason)
        self.assertIn("offset cusp/singularity", plan.fallback_reason)
        self.assert_same_topology(plan)

    def test_open_fast_and_fallback_paths_use_the_same_outer_winding(self):
        regular = build_stroke_plan([
            CenterSegment.cubic((0, 0), (0, 100), (100, 100), (100, 0))
        ])
        cusp = build_stroke_plan([
            CenterSegment.cubic((0, 0), (20, 100), (80, 100), (100, 0))
        ])
        self.assertEqual(regular.geometry_mode, "affine-offset")
        self.assertEqual(cusp.geometry_mode, "sweep-fill")
        self.assertLess(contour_area(render_stroke(regular, 30)[0]), 0)
        self.assertLess(contour_area(render_stroke(cusp, 30)[0]), 0)

    def test_open_self_crossing_stroke_keeps_stable_hole_slot(self):
        plan = build_stroke_plan([
            CenterSegment.line((-100, -100), (100, 100)),
            CenterSegment.line((100, 100), (-100, 100)),
            CenterSegment.line((-100, 100), (100, -100)),
        ])
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assertEqual([slot.winding for slot in plan.slots], [1, -1])
        self.assert_same_topology(plan)

    def test_repeated_endpoint_without_close_command_is_inferred_closed(self):
        plan = build_stroke_plan([
            CenterSegment.line((0, 0), (100, 0)),
            CenterSegment.line((100, 0), (100, 100)),
            CenterSegment.line((100, 100), (0, 100)),
            CenterSegment.line((0, 100), (0, 0)),
        ], closed=False)
        self.assertTrue(plan.closed)
        self.assertEqual(len(plan.slots), 2)
        self.assert_same_topology(plan)

    def test_closed_small_circle_has_no_inner_hole(self):
        commands = arc_commands((0, 0), 10, math.pi / 2, 2 * math.pi, 4)
        segments = []
        current = (0, 10)
        for command in commands:
            c1, c2, endpoint = command.points
            segments.append(CenterSegment.cubic(current, c1, c2, endpoint))
            current = endpoint
        plan = build_stroke_plan(segments, closed=True, max_width=49.5)
        self.assertEqual(len(plan.slots), 1)
        self.assert_same_topology(plan)

    def test_rejects_disconnected_segments(self):
        with self.assertRaisesRegex(ValueError, "disconnected"):
            build_stroke_plan([
                CenterSegment.line((0, 0), (100, 0)),
                CenterSegment.line((101, 0), (100, 100)),
            ])

    def test_svg_reader_output_is_planned_directly_without_kage_data(self):
        fake = types.ModuleType("bezier_fit")
        fake.fit_polyline = lambda points, closed=False: [(None, None, points[-1])]
        previous = sys.modules.get("bezier_fit")
        sys.modules["bezier_fit"] = fake
        try:
            source = {"codepoint": 0x3D000, "strokes": [([(10, 20), (210, 20)], False)]}
            plans = plan_source_strokes(source, max_width=49.5)
            self.assertEqual(len(plans), 1)
            self.assert_same_topology(plans[0])
        finally:
            if previous is None:
                sys.modules.pop("bezier_fit", None)
            else:
                sys.modules["bezier_fit"] = previous

    def test_open_path_direction_is_canonicalized(self):
        forward = build_stroke_plan([CenterSegment.line((0, 0), (100, 0))])
        reverse = build_stroke_plan([CenterSegment.line((100, 0), (0, 0))])
        a = render_stroke(forward, 30)[0]
        b = render_stroke(reverse, 30)[0]
        self.assertEqual(topology_signature([a]), topology_signature([b]))
        self.assertEqual(a.start, b.start)
        for command_a, command_b in zip(a.commands, b.commands):
            self.assertEqual(command_a.op, command_b.op)
            for point_a, point_b in zip(command_a.points, command_b.points):
                self.assertAlmostEqual(point_a[0], point_b[0], places=6)
                self.assertAlmostEqual(point_a[1], point_b[1], places=6)

    def test_rejects_180_degree_reversal(self):
        with self.assertRaisesRegex(ValueError, "180-degree"):
            build_stroke_plan([
                CenterSegment.line((0, 0), (100, 0)),
                CenterSegment.line((100, 0), (0, 0)),
            ])

    def test_rejects_zero_width(self):
        plan = build_stroke_plan([CenterSegment.line((0, 0), (100, 0))])
        with self.assertRaises(ValueError):
            render_stroke(plan, 0)

    def test_rejects_width_outside_planned_master_range(self):
        plan = build_stroke_plan([CenterSegment.line((0, 0), (100, 0))])
        with self.assertRaisesRegex(ValueError, "planned range"):
            render_stroke(plan, 20)


if __name__ == "__main__":
    unittest.main()
