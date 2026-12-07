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

    def test_curvature_cusp_is_resolved_by_capsule_sweep_union(self):
        # The apex curvature radius (24 units) is below the maximum brush
        # radius (24.75). The affine offset is singular, so the fallback
        # resolves the round-brush sweep as a union of segment capsules.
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

    def test_u3d12f_stroke15_near_tangent_arrangement_closes(self):
        # Exact source polyline from tests/sample-svg/U3D12F.svg, stroke-15.
        # At the minimum master width the filled boundary contains two
        # sub-tolerance sliver gaps near tangential offset intersections.
        points = (
            (303.0481218236723, -25.288730942034327), (305.6753289829536, -7.059119484007887), (308.01647374696165, 11.262282490609081),
            (310.09677037395494, 29.675283884280407), (311.9414331221919, 48.1796935994697), (313.5756762499309, 66.77532053864076),
            (315.02471401543045, 85.46197360425711), (316.313760676949, 104.23946169878278), (317.468030492745, 123.10759372468145),
            (319.45114163659116, 160.07338789865213), (321.33641084186485, 196.59685497532595), (322.25216439106566, 213.51735276110327),
            (323.0596293363776, 230.40634068645505), (323.6009166467186, 247.50613042737726), (323.71813729100677, 265.0590336598659),
            (323.37627087629807, 284.23933766664214), (323.22317874726093, 293.8937409083376), (323.2220197760918, 303.4692421006113),
            (323.4778232920333, 312.8745390872432), (324.09561862432787, 322.018329712013), (324.5730848869958, 326.4636282148809),
            (325.1804351022178, 330.8093118187008), (325.93079793614936, 335.0439677539452), (326.8373020549458, 339.1561832510864),
            (328.0149937048869, 343.47899177204556), (329.4003871436988, 347.63201013202473), (331.0007440777601, 351.6038467945561),
            (332.82332621344915, 355.38311022317157), (334.87539525714436, 358.95840888140333), (337.1642129152242, 362.31835123278336),
            (339.69704089406713, 365.45154574084387), (342.4811409000515, 368.3466008691169), (345.3859190001932, 370.8881043222223),
            (348.5143024508359, 373.2083911440303), (351.85285072526136, 375.31505215334295), (355.3881232967518, 377.2156781689622),
            (359.1066796385891, 378.9178600096901), (362.99507922405536, 380.4291884943286), (367.03988152643257, 381.7572544416799),
            (371.22764601900263, 382.9096486705458), (375.3680742805358, 383.85815885888996), (379.6185495087049, 384.66258814021415),
            (383.9699162736296, 385.33362337882136), (388.4130191454297, 385.8819514390145), (397.5378114901349, 386.65323348137014),
            (406.91968310377837, 387.0619291817044), (416.48539054731805, 387.1935334544404), (426.1616903817116, 387.13354121400164),
            (445.55309346689245, 386.78074685129263), (463.5750916071296, 386.5660239973853), (481.316133902924, 386.50817098769977),
            (516.3888451056933, 386.5651322088827), (553.0606604920084, 386.54474847168), (571.6559087749501, 386.61150521101865),
            (590.524044339692, 386.82876187670325), (610.2415164432496, 387.1383398854681), (619.9991194322199, 387.1235298264068),
            (629.5611659424023, 386.85729910878695), (638.8315551461108, 386.23588177041137), (643.3273467493852, 385.75955125525365),
            (647.7141862156586, 385.15551184908304), (651.9800609414704, 384.410792806625), (656.1129583233594, 383.51242338260477),
            (660.1008657578648, 382.4474328317479), (663.9317706415261, 381.20285040877957), (667.7329748983805, 379.7079439263092),
            (671.3461710291301, 378.0021506960301), (674.7656154911567, 376.0823282251234), (677.9855647418428, 373.9453340207704),
            (681.0002752385697, 371.58802559015254), (683.8040034387197, 369.0072604404508), (686.391005799675, 366.1998960788467),
            (688.755538778817, 363.1627900125212), (690.8057446215337, 360.04371548908546), (692.6575381389482, 356.7267806998969),
            (694.3212704476091, 353.22713543297033), (695.8072926640641, 349.55992947632024), (697.1259559048619, 345.7403126179614),
            (698.2876112865506, 341.7834346459085), (699.3026099256786, 337.70444534817614), (700.1813029387936, 333.51849451277894),
            (701.5120460210742, 325.3010775058463), (702.4473233685644, 316.79695049532296), (703.0481800275741, 308.0521679874511),
            (703.3756610444132, 299.11278448847315), (703.4908114653917, 290.02485450463104), (703.4546763368196, 280.83443254216695),
            (703.1727296162628, 262.33033070634167), (702.9313751973696, 243.31061586805814), (702.8270695615747, 224.43687831442884),
            (702.8609699106255, 205.70281182675666), (703.0342334462694, 187.1021101863446), (703.3480173702537, 168.62846717449557),
            (703.8034788843263, 150.27557657251242), (704.4017751902343, 132.0371321616981), (705.1440634897251, 113.90682772335572),
            (706.0447291806686, 95.79303021941982), (707.1455907739189, 77.78054625929886), (708.5001661961635, 59.86783644617279),
            (710.1619733740886, 42.05336138322161), (712.1845302343809, 24.33558167362535), (714.6213547037269, 6.712957920564126),
            (717.5259647088135, -10.816049272782152), (719.1704136393491, -19.545927721068452), (720.9518781763277, -28.252979303233452),
        )
        plans = plan_source_strokes(
            {"codepoint": 0x3D12F, "strokes": [(points, False)]},
            max_width=49.5, tolerance=0.05,
        )
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assertEqual(len(plan.slots), 1)
        self.assert_same_topology(plan)
        for width in WEIGHTS:
            contours = render_stroke(plan, width)
            self.assertEqual(len(contours), 1)
            self.assertLess(contour_area(contours[0]), 0)
        self.assertFalse(_has_self_intersection(
            _sample_contour(render_stroke(plan, WEIGHTS[-1])[0], steps=2)
        ))

    def test_u3d1bd_stroke3_cusp_uses_capsule_union_without_sliver_holes(self):
        # Exact M/L centerline from tests/sample-svg/U3D1BD.svg, stroke-3.
        # The old open-offset fill produced tiny negative-winding sliver loops
        # at wider masters. The disk-sweep union must remain one outer contour.
        source_path = ROOT / "tests" / "fixtures" / "U3D1BD-stroke-3.txt"
        tokens = source_path.read_text(encoding="utf-8").replace("M", " ").replace("L", " ").split()
        points = tuple(
            (float(tokens[index]), float(tokens[index + 1]))
            for index in range(0, len(tokens), 2)
        )
        plans = plan_source_strokes({
            "codepoint": 0x3D1BD,
            "strokes": [(points, False)],
        })
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assertEqual(len(plan.slots), 1)
        self.assertEqual(plan.slots[0].winding, 1)
        self.assert_same_topology(plan)
        for width in WEIGHTS:
            contours = render_stroke(plan, width)
            self.assertEqual(len(contours), 1)
            self.assertLess(contour_area(contours[0]), 0)
            self.assertFalse(_has_self_intersection(_sample_contour(contours[0], steps=2)))

    def test_u3d1f1_stroke8_near_coincident_capsule_edges_keep_boundary_closed(self):
        # Exact M/L centerline from U+3D1F1.svg, stroke-8. Adjacent capsule
        # boundaries become nearly coincident at a shallow intersection; the
        # local-clearance probe must not jump across the narrow separation.
        source_path = ROOT / "tests" / "fixtures" / "U3D1F1-stroke-8.txt"
        tokens = source_path.read_text(encoding="utf-8").replace("M", " ").replace("L", " ").split()
        points = tuple(
            (float(tokens[index]), float(tokens[index + 1]))
            for index in range(0, len(tokens), 2)
        )
        plans = plan_source_strokes({
            "codepoint": 0x3D1F1,
            "strokes": [(points, False)],
        })
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual(plan.geometry_mode, "sweep-fill")
        self.assertEqual(len(plan.slots), 1)
        self.assertEqual(plan.slots[0].winding, 1)
        self.assert_same_topology(plan)
        for width in WEIGHTS:
            contours = render_stroke(plan, width)
            self.assertEqual(len(contours), 1)
            self.assertLess(contour_area(contours[0]), 0)
            self.assertFalse(_has_self_intersection(_sample_contour(contours[0], steps=2)))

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
