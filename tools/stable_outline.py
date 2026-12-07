"""Stable round-brush sweep outlines for variable-font masters.

Regular strokes retain the affine Hermite-offset fast path and its shared
subdivision plan.  If that path becomes singular or self-intersecting at the
maximum width, fallback strokes use a union of per-span capsule polygons.  This
models the round-brush sweep directly and avoids artifacts from filling a folded
parallel-offset chain at cusps and tight turns.

Only spans belonging to one authored stroke are unioned.  Separate source
strokes remain separate contours.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

Point = tuple[float, float]
_EPS = 1e-10
_SNAP = 1e-6
_DEFAULT_MIN_WIDTH = 23.5
_DEFAULT_MASTER_COUNT = 5


def add(a: Point, b: Point) -> Point:
    return a[0] + b[0], a[1] + b[1]


def sub(a: Point, b: Point) -> Point:
    return a[0] - b[0], a[1] - b[1]


def mul(a: Point, scalar: float) -> Point:
    return a[0] * scalar, a[1] * scalar


def dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def cross(a: Point, b: Point) -> float:
    return a[0] * b[1] - a[1] * b[0]


def norm(a: Point) -> float:
    return math.hypot(a[0], a[1])


def distance(a: Point, b: Point) -> float:
    return norm(sub(a, b))


def unit(a: Point) -> Point:
    length = norm(a)
    if length <= _EPS:
        raise ValueError("degenerate tangent")
    return a[0] / length, a[1] / length


def left_normal(tangent: Point) -> Point:
    return -tangent[1], tangent[0]


@dataclass(frozen=True)
class CenterSegment:
    kind: Literal["line", "cubic"]
    p0: Point
    p1: Point | None
    p2: Point | None
    p3: Point

    @classmethod
    def line(cls, p0: Point, p3: Point) -> "CenterSegment":
        return cls("line", tuple(map(float, p0)), None, None, tuple(map(float, p3)))

    @classmethod
    def cubic(
        cls, p0: Point, p1: Point, p2: Point, p3: Point
    ) -> "CenterSegment":
        return cls(
            "cubic", tuple(map(float, p0)), tuple(map(float, p1)),
            tuple(map(float, p2)), tuple(map(float, p3)),
        )


def eval_seg(segment: CenterSegment, t: float) -> Point:
    if segment.kind == "line":
        return add(segment.p0, mul(sub(segment.p3, segment.p0), t))
    p0, p1, p2, p3 = segment.p0, segment.p1, segment.p2, segment.p3
    assert p1 is not None and p2 is not None
    mt = 1.0 - t
    return tuple(
        mt**3 * p0[i] + 3 * mt**2 * t * p1[i]
        + 3 * mt * t**2 * p2[i] + t**3 * p3[i]
        for i in (0, 1)
    )  # type: ignore[return-value]


def deriv_seg(segment: CenterSegment, t: float) -> Point:
    if segment.kind == "line":
        return sub(segment.p3, segment.p0)
    p0, p1, p2, p3 = segment.p0, segment.p1, segment.p2, segment.p3
    assert p1 is not None and p2 is not None
    mt = 1.0 - t
    return tuple(
        3 * mt**2 * (p1[i] - p0[i])
        + 6 * mt * t * (p2[i] - p1[i])
        + 3 * t**2 * (p3[i] - p2[i])
        for i in (0, 1)
    )  # type: ignore[return-value]


def second_seg(segment: CenterSegment, t: float) -> Point:
    if segment.kind == "line":
        return 0.0, 0.0
    p0, p1, p2, p3 = segment.p0, segment.p1, segment.p2, segment.p3
    assert p1 is not None and p2 is not None
    mt = 1.0 - t
    return tuple(
        6 * mt * (p2[i] - 2 * p1[i] + p0[i])
        + 6 * t * (p3[i] - 2 * p2[i] + p1[i])
        for i in (0, 1)
    )  # type: ignore[return-value]


def tangent_seg(segment: CenterSegment, t: float) -> Point:
    tangent = deriv_seg(segment, t)
    if norm(tangent) <= _EPS and segment.kind == "cubic":
        assert segment.p1 is not None and segment.p2 is not None
        if t <= 0.5:
            tangent = sub(segment.p2, segment.p0)
        else:
            tangent = sub(segment.p3, segment.p1)
    return unit(tangent)


def offset_data(segment: CenterSegment, t: float, radius: float, side: int):
    point = eval_seg(segment, t)
    derivative = deriv_seg(segment, t)
    speed = norm(derivative)
    if speed <= _EPS:
        raise ValueError("centerline has a zero tangent")
    acceleration = second_seg(segment, t)
    derivative_dot = dot(derivative, acceleration)
    normal = (-derivative[1] / speed, derivative[0] / speed)
    normal_derivative = (
        -acceleration[1] / speed + derivative[1] * derivative_dot / speed**3,
        acceleration[0] / speed - derivative[0] * derivative_dot / speed**3,
    )
    curvature = cross(derivative, acceleration) / speed**3
    if 1 - side * radius * curvature <= 1e-5:
        raise ValueError("offset cusp/singularity at maximum width")
    return (
        add(point, mul(normal, side * radius)),
        add(derivative, mul(normal_derivative, side * radius)),
    )


def hermite_offset(segment: CenterSegment, t0: float, t1: float, radius: float, side: int):
    q0, d0 = offset_data(segment, t0, radius, side)
    q1, d1 = offset_data(segment, t1, radius, side)
    interval = t1 - t0
    return (q0, add(q0, mul(d0, interval / 3)),
            sub(q1, mul(d1, interval / 3)), q1)


def _plan_cubic_intervals(segment: CenterSegment, radius: float, tolerance: float, max_depth: int = 14):
    accepted = []

    def visit(start: float, end: float, depth: int):
        curves = [hermite_offset(segment, start, end, radius, side) for side in (-1, 1)]
        error = 0.0
        for fraction in (0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875):
            parameter = start + (end - start) * fraction
            for side, curve in zip((-1, 1), curves):
                exact, _ = offset_data(segment, parameter, radius, side)
                error = max(error, distance(exact, cubic_eval(curve, fraction)))
        if error <= tolerance:
            accepted.append((start, end))
            return
        if depth >= max_depth:
            raise ValueError("offset subdivision did not converge")
        middle = (start + end) / 2
        visit(start, middle, depth + 1)
        visit(middle, end, depth + 1)

    visit(0.0, 1.0, 0)
    return tuple([accepted[0][0]] + [end for _, end in accepted])


def reverse_segment(segment: CenterSegment) -> CenterSegment:
    if segment.kind == "line":
        return CenterSegment.line(segment.p3, segment.p0)
    assert segment.p1 is not None and segment.p2 is not None
    return CenterSegment.cubic(segment.p3, segment.p2, segment.p1, segment.p0)


def reverse_segments(segments):
    return tuple(reverse_segment(segment) for segment in reversed(segments))


@dataclass(frozen=True)
class JoinPlan:
    angle: float
    outer_side: int
    outer_pieces: int
    inner_kind: str


def make_join_plan(previous: CenterSegment, following: CenterSegment) -> JoinPlan:
    incoming = tangent_seg(previous, 1.0)
    outgoing = tangent_seg(following, 0.0)
    angle = math.atan2(cross(incoming, outgoing), dot(incoming, outgoing))
    if abs(angle) < 1e-8:
        return JoinPlan(0.0, 0, 0, "smooth")
    if abs(abs(angle) - math.pi) < 1e-5:
        raise ValueError("180-degree centerline reversal needs explicit source cleanup")
    outer_side = -1 if angle > 0 else 1
    outer_pieces = max(1, math.ceil(abs(angle) / (math.pi / 2)))
    miter_ratio = 1 / max(abs(math.cos(angle / 2)), 1e-12)
    return JoinPlan(angle, outer_side, outer_pieces, "miter" if miter_ratio <= 8.0 else "bevel")


def cubic_eval(curve: tuple[Point, Point, Point, Point], t: float) -> Point:
    p0, p1, p2, p3 = curve
    mt = 1.0 - t
    return tuple(
        mt**3 * p0[i] + 3 * mt**2 * t * p1[i]
        + 3 * mt * t**2 * p2[i] + t**3 * p3[i]
        for i in (0, 1)
    )  # type: ignore[return-value]


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    vector = sub(end, start)
    length_squared = dot(vector, vector)
    if length_squared <= _EPS:
        return distance(point, start)
    t = max(0.0, min(1.0, dot(sub(point, start), vector) / length_squared))
    return distance(point, add(start, mul(vector, t)))


def _split_cubic_half(
    p0: Point, p1: Point, p2: Point, p3: Point
) -> tuple[tuple[Point, Point, Point, Point], tuple[Point, Point, Point, Point]]:
    p01 = mul(add(p0, p1), 0.5)
    p12 = mul(add(p1, p2), 0.5)
    p23 = mul(add(p2, p3), 0.5)
    p012 = mul(add(p01, p12), 0.5)
    p123 = mul(add(p12, p23), 0.5)
    middle = mul(add(p012, p123), 0.5)
    return (p0, p01, p012, middle), (middle, p123, p23, p3)


def _flatten_cubic(
    p0: Point, p1: Point, p2: Point, p3: Point,
    tolerance: float, output: list[Point], depth: int = 0,
) -> None:
    flatness = max(
        _point_segment_distance(p1, p0, p3),
        _point_segment_distance(p2, p0, p3),
    )
    if flatness <= tolerance:
        output.append(p3)
        return
    if depth >= 22:
        raise ValueError("centerline flattening did not converge")
    left, right = _split_cubic_half(p0, p1, p2, p3)
    _flatten_cubic(*left, tolerance, output, depth + 1)
    _flatten_cubic(*right, tolerance, output, depth + 1)


def _flatten_segments(
    segments: tuple[CenterSegment, ...], tolerance: float, closed: bool
) -> list[Point]:
    points = [segments[0].p0]
    for segment in segments:
        if segment.kind == "line":
            points.append(segment.p3)
        else:
            assert segment.p1 is not None and segment.p2 is not None
            _flatten_cubic(
                segment.p0, segment.p1, segment.p2, segment.p3,
                tolerance, points,
            )
    clean: list[Point] = []
    for point in points:
        if not clean or distance(point, clean[-1]) > 1e-8:
            clean.append(point)
    if closed and len(clean) > 1 and distance(clean[-1], clean[0]) <= 1e-5:
        clean.pop()
    if len(clean) < (3 if closed else 2):
        raise ValueError("centerline has too few distinct points")
    return clean


def signed_area(points: list[Point]) -> float:
    return 0.5 * sum(
        cross(a, b) for a, b in zip(points, points[1:] + points[:1])
    )


def _canonicalize_points(points: list[Point], closed: bool) -> list[Point]:
    result = list(points)
    if closed:
        area = signed_area(result)
        if abs(area) <= 1e-8:
            raise ValueError("closed centerline has zero signed area")
        if area < 0:
            result.reverse()
        start = min(range(len(result)), key=lambda i: (result[i][0], result[i][1]))
        result = result[start:] + result[:start]
    elif result[-1] < result[0]:
        result.reverse()
    return result


def _arc_steps(max_width: float, tolerance: float) -> int:
    radius = max_width / 2
    ratio = min(0.999999, max(0.0, tolerance / radius))
    max_angle = 2 * math.acos(1 - ratio) if ratio else math.pi / 64
    return max(12, min(128, math.ceil(math.pi / max(max_angle, 1e-5))))


def _capsule_polygon(start: Point, end: Point, radius: float, arc_steps: int) -> list[Point]:
    tangent = unit(sub(end, start))
    normal = left_normal(tangent)
    negative_normal = mul(normal, -1.0)
    start_angle = math.atan2(negative_normal[1], negative_normal[0])
    points = [add(start, mul(negative_normal, radius)), add(end, mul(negative_normal, radius))]
    for index in range(1, arc_steps + 1):
        angle = start_angle + math.pi * index / arc_steps
        points.append((end[0] + radius * math.cos(angle), end[1] + radius * math.sin(angle)))
    points.append(add(start, mul(normal, radius)))
    normal_angle = math.atan2(normal[1], normal[0])
    for index in range(1, arc_steps):
        angle = normal_angle + math.pi * index / arc_steps
        points.append((start[0] + radius * math.cos(angle), start[1] + radius * math.sin(angle)))
    if signed_area(points) < 0:
        points.reverse()
    return points


def _bbox(points: list[Point]) -> tuple[float, float, float, float]:
    return (
        min(p[0] for p in points), min(p[1] for p in points),
        max(p[0] for p in points), max(p[1] for p in points),
    )


def _bbox_overlaps(a, b, epsilon: float = 1e-9) -> bool:
    return not (
        a[2] < b[0] - epsilon or b[2] < a[0] - epsilon
        or a[3] < b[1] - epsilon or b[3] < a[1] - epsilon
    )


def _cell_range(bounds, cell_size: float):
    return (
        range(math.floor(bounds[0] / cell_size), math.floor(bounds[2] / cell_size) + 1),
        range(math.floor(bounds[1] / cell_size), math.floor(bounds[3] / cell_size) + 1),
    )


def _segment_intersections(a: Point, b: Point, c: Point, d: Point):
    """Return all (t, u) split parameters for two closed line segments."""
    r, s = sub(b, a), sub(d, c)
    rr, ss = dot(r, r), dot(s, s)
    if rr <= _EPS or ss <= _EPS:
        return ()
    qmp = sub(c, a)
    denominator = cross(r, s)
    scale = max(1.0, math.sqrt(rr * ss))
    epsilon = 1e-10 * scale
    if abs(denominator) > epsilon:
        t = cross(qmp, s) / denominator
        u = cross(qmp, r) / denominator
        if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
            return ((max(0.0, min(1.0, t)), max(0.0, min(1.0, u))),)
        return ()
    if abs(cross(qmp, r)) > epsilon:
        return ()
    t0, t1 = dot(sub(c, a), r) / rr, dot(sub(d, a), r) / rr
    low, high = max(0.0, min(t0, t1)), min(1.0, max(t0, t1))
    if high < low - 1e-9:
        return ()
    result = []
    for t in (low, high):
        point = add(a, mul(r, t))
        u = dot(sub(point, c), s) / ss
        result.append((max(0.0, min(1.0, t)), max(0.0, min(1.0, u))))
    return tuple(result)


def _arrangement_probe_epsilon(radius: float, fragment_length: float) -> float:
    """Choose a local side probe that cannot jump across a short edge fragment."""
    return max(1e-9, min(1e-4, radius * 1e-6, fragment_length * 1e-4))


def _stitch_near_open_vertices(
    directed: list[tuple[Point, Point]], radius: float,
) -> list[tuple[Point, Point]]:
    """Join uniquely matched dangling endpoints caused by sub-tolerance slivers.

    A planar fill boundary is a collection of closed loops.  Near-tangent
    intersections can nevertheless leave one incoming and one outgoing edge
    at coordinates that differ slightly more than ``_SNAP``: the intervening
    fragment has equal fill state on both sides and is correctly omitted, but
    its two endpoint keys then fail to meet.  Only degree-unbalanced vertices
    are considered, and only a unique reciprocal match inside a tiny geometric
    tolerance is stitched.  Larger or ambiguous gaps remain hard errors.
    """
    if not directed:
        return directed

    def key(point: Point) -> tuple[int, int]:
        return round(point[0] / _SNAP), round(point[1] / _SNAP)

    node_points: dict[tuple[int, int], list[Point]] = defaultdict(list)
    incoming: dict[tuple[int, int], int] = defaultdict(int)
    outgoing: dict[tuple[int, int], int] = defaultdict(int)
    for start, end in directed:
        start_key, end_key = key(start), key(end)
        node_points[start_key].append(start)
        node_points[end_key].append(end)
        outgoing[start_key] += 1
        incoming[end_key] += 1

    centers = {
        vertex_key: (
            sum(point[0] for point in points) / len(points),
            sum(point[1] for point in points) / len(points),
        )
        for vertex_key, points in node_points.items()
    }
    ends = {
        vertex_key: incoming[vertex_key] - outgoing[vertex_key]
        for vertex_key in node_points
        if incoming[vertex_key] > outgoing[vertex_key]
    }
    starts = {
        vertex_key: outgoing[vertex_key] - incoming[vertex_key]
        for vertex_key in node_points
        if outgoing[vertex_key] > incoming[vertex_key]
    }
    if not ends or not starts:
        return directed

    # Keep the endpoint correction far below the 0.05-unit centerline tolerance.
    stitch_tolerance = min(2.5e-3, max(4.0 * _SNAP, radius * 1e-4))

    def unique_nearest(source_key, candidates):
        ranked = sorted(
            (distance(centers[source_key], centers[candidate]), candidate)
            for candidate in candidates if candidate != source_key
        )
        if not ranked or ranked[0][0] > stitch_tolerance:
            return None
        if (len(ranked) > 1
                and ranked[1][0] - ranked[0][0] <= max(2.0 * _SNAP, stitch_tolerance * 1e-3)):
            return None
        return ranked[0][1]

    nearest_start = {
        end_key: unique_nearest(
            end_key, [key for key, count in starts.items() if count == end_count]
        )
        for end_key, end_count in ends.items()
    }
    nearest_end = {
        start_key: unique_nearest(
            start_key, [key for key, count in ends.items() if count == start_count]
        )
        for start_key, start_count in starts.items()
    }
    replacements: dict[tuple[int, int], Point] = {}
    for end_key, start_key in nearest_start.items():
        if start_key is None or nearest_end.get(start_key) != end_key:
            continue
        midpoint = mul(add(centers[end_key], centers[start_key]), 0.5)
        replacements[end_key] = midpoint
        replacements[start_key] = midpoint

    if not replacements:
        return directed

    stitched = []
    for start, end in directed:
        start = replacements.get(key(start), start)
        end = replacements.get(key(end), end)
        if key(start) != key(end):
            stitched.append((start, end))
    return stitched


def _point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    x, y = point
    winding = 0
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        if a[1] <= y:
            if b[1] > y and cross(sub(b, a), sub(point, a)) > 0:
                winding += 1
        elif b[1] <= y and cross(sub(b, a), sub(point, a)) < 0:
            winding -= 1
    return winding != 0


def _polygon_union_boundaries(polygons: list[list[Point]], radius: float) -> list[list[Point]]:
    """Extract simple, correctly wound loops from a union of convex polygons."""
    if not polygons:
        return []
    cell_size = max(2.0 * radius, 16.0)
    polygon_bounds = [_bbox(poly) for poly in polygons]
    polygon_grid: dict[tuple[int, int], set[int]] = defaultdict(set)
    for polygon_id, bounds in enumerate(polygon_bounds):
        xs, ys = _cell_range(bounds, cell_size)
        for x in xs:
            for y in ys:
                polygon_grid[(x, y)].add(polygon_id)

    edges = []
    edge_grid: dict[tuple[int, int], set[int]] = defaultdict(set)
    for polygon_id, polygon in enumerate(polygons):
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            if distance(a, b) <= 1e-10:
                continue
            bounds = (
                min(a[0], b[0]), min(a[1], b[1]),
                max(a[0], b[0]), max(a[1], b[1]),
            )
            edge_id = len(edges)
            edges.append({"polygon": polygon_id, "a": a, "b": b,
                          "bounds": bounds, "splits": [0.0, 1.0]})
            xs, ys = _cell_range(bounds, cell_size)
            for x in xs:
                for y in ys:
                    edge_grid[(x, y)].add(edge_id)

    # Split every polygon edge at crossings with edges from other capsules.
    edge_candidates: list[set[int]] = []
    for edge_id, edge in enumerate(edges):
        candidates: set[int] = set()
        xs, ys = _cell_range(edge["bounds"], cell_size)
        for x in xs:
            for y in ys:
                candidates.update(edge_grid[(x, y)])
        edge_candidates.append(candidates)
        for other_id in candidates:
            if other_id <= edge_id:
                continue
            other = edges[other_id]
            if edge["polygon"] == other["polygon"]:
                continue
            if not _bbox_overlaps(edge["bounds"], other["bounds"]):
                continue
            for t, u in _segment_intersections(edge["a"], edge["b"], other["a"], other["b"]):
                edge["splits"].append(t)
                other["splits"].append(u)

    def inside_union(point: Point) -> bool:
        cell = (math.floor(point[0] / cell_size), math.floor(point[1] / cell_size))
        for polygon_id in polygon_grid.get(cell, ()):
            bounds = polygon_bounds[polygon_id]
            if (bounds[0] - 1e-7 <= point[0] <= bounds[2] + 1e-7
                    and bounds[1] - 1e-7 <= point[1] <= bounds[3] + 1e-7
                    and _point_in_polygon(point, polygons[polygon_id])):
                return True
        return False

    probe_epsilon = max(1e-6, min(1e-4, radius * 1e-6))
    boundary_edges: dict[tuple[tuple[int, int], tuple[int, int]], tuple[Point, Point]] = {}

    def key(point: Point) -> tuple[int, int]:
        return round(point[0] / _SNAP), round(point[1] / _SNAP)

    for edge in edges:
        values = sorted(edge["splits"])
        unique = []
        for value in values:
            if not unique or value - unique[-1] > 1e-8:
                unique.append(value)
        a, b = edge["a"], edge["b"]
        vector = sub(b, a)
        for t0, t1 in zip(unique, unique[1:]):
            if t1 - t0 <= 1e-9:
                continue
            p0, p1 = add(a, mul(vector, t0)), add(a, mul(vector, t1))
            piece = sub(p1, p0)
            length = norm(piece)
            if length <= 1e-8:
                continue
            # A fixed probe can jump across a very narrow feature near an offset cusp.
            probe_epsilon = _arrangement_probe_epsilon(radius, length)
            midpoint = mul(add(p0, p1), 0.5)
            clearance = math.inf
            for other_id in edge_candidates[edge_id]:
                if other_id == edge_id:
                    continue
                other = edges[other_id]
                clearance = min(
                    clearance,
                    _point_segment_distance(midpoint, other["a"], other["b"]),
                )
            if math.isfinite(clearance):
                probe_epsilon = min(
                    probe_epsilon, max(1e-12, clearance * 0.25)
                )
            normal = (-piece[1] / length, piece[0] / length)
            left_inside = inside_union(add(midpoint, mul(normal, probe_epsilon)))
            right_inside = inside_union(sub(midpoint, mul(normal, probe_epsilon)))
            if left_inside == right_inside:
                continue
            if left_inside:
                start, end = p0, p1
            else:
                start, end = p1, p0
            start_key, end_key = key(start), key(end)
            if start_key == end_key:
                continue
            boundary_edges[(start_key, end_key)] = (start, end)

    directed = list(boundary_edges.values())
    directed = _stitch_near_open_vertices(directed, radius)
    if not directed:
        raise ValueError("sweep union produced no visible boundary")
    outgoing: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, (start, _) in enumerate(directed):
        outgoing[key(start)].append(index)

    def choose_next(incoming: Point, candidates: list[int]) -> int:
        back_angle = math.atan2(-incoming[1], -incoming[0])
        # Face traversal: choose the outgoing boundary immediately clockwise
        # from the reverse incoming half-edge, keeping filled area on the left.
        return min(
            candidates,
            key=lambda index: (
                (back_angle - math.atan2(
                    directed[index][1][1] - directed[index][0][1],
                    directed[index][1][0] - directed[index][0][0],
                )) % (2 * math.pi),
                index,
            ),
        )

    unused = set(range(len(directed)))
    loops: list[list[Point]] = []
    while unused:
        first_index = min(unused, key=lambda i: (key(directed[i][0]), key(directed[i][1])))
        first_key = key(directed[first_index][0])
        current_index = first_index
        loop: list[Point] = []
        for _ in range(len(directed) + 1):
            if current_index not in unused:
                if key(directed[current_index][0]) == first_key:
                    break
                raise ValueError("sweep boundary arrangement contains a reused edge")
            unused.remove(current_index)
            start, end = directed[current_index]
            loop.append(start)
            end_key = key(end)
            if end_key == first_key:
                break
            candidates = [i for i in outgoing.get(end_key, ()) if i in unused]
            if not candidates:
                raise ValueError("sweep boundary arrangement has an open contour")
            current_index = choose_next(sub(end, start), candidates)
        else:
            raise ValueError("sweep boundary arrangement did not close")

        cleaned: list[Point] = []
        for point in loop:
            if not cleaned or distance(point, cleaned[-1]) > 1e-7:
                cleaned.append(point)
        if len(cleaned) > 2 and distance(cleaned[0], cleaned[-1]) <= 1e-7:
            cleaned.pop()
        if len(cleaned) >= 3 and abs(signed_area(cleaned)) > 1e-8:
            loops.append(_remove_collinear(cleaned))

    if unused:
        raise ValueError("not all sweep boundary edges were assigned to contours")
    if not loops:
        raise ValueError("sweep union produced no nondegenerate contour")
    return loops


def _remove_collinear(points: list[Point], tolerance: float = 1e-7) -> list[Point]:
    result = list(points)
    changed = True
    while changed and len(result) > 3:
        changed = False
        filtered = []
        count = len(result)
        for index, current in enumerate(result):
            previous = result[(index - 1) % count]
            following = result[(index + 1) % count]
            if _point_segment_distance(current, previous, following) <= tolerance:
                changed = True
            else:
                filtered.append(current)
        if len(filtered) >= 3:
            result = filtered
        else:
            break
    return result


def _loop_centroid(points: list[Point]) -> Point:
    area6 = 6.0 * signed_area(points)
    if abs(area6) <= 1e-10:
        return (
            sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points),
        )
    cx = cy = 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        factor = cross(a, b)
        cx += (a[0] + b[0]) * factor
        cy += (a[1] + b[1]) * factor
    return cx / area6, cy / area6


def _loop_perimeter(points: list[Point]) -> float:
    return sum(distance(a, b) for a, b in zip(points, points[1:] + points[:1]))


def _resample_loop(points: list[Point], count: int, seam_target: Point) -> list[Point]:
    if count < 4:
        raise ValueError("a contour needs at least four samples")
    start_index = min(range(len(points)), key=lambda i: distance(points[i], seam_target))
    ordered = points[start_index:] + points[:start_index]
    lengths = [distance(a, b) for a, b in zip(ordered, ordered[1:] + ordered[:1])]
    perimeter = sum(lengths)
    if perimeter <= _EPS:
        raise ValueError("cannot resample a zero-perimeter contour")
    result = []
    edge_index = 0
    edge_start_distance = 0.0
    for sample_index in range(count):
        target_distance = perimeter * sample_index / count
        while edge_index < len(lengths) - 1 and edge_start_distance + lengths[edge_index] < target_distance:
            edge_start_distance += lengths[edge_index]
            edge_index += 1
        edge_length = lengths[edge_index]
        fraction = 0.0 if edge_length <= _EPS else (target_distance - edge_start_distance) / edge_length
        a = ordered[edge_index]
        b = ordered[(edge_index + 1) % len(ordered)]
        result.append(add(a, mul(sub(b, a), fraction)))
    return result


def _catmull_rom_contour(points: list[Point], closed: bool = True) -> "OutlineContour":
    commands = []
    count = len(points)
    for index, start in enumerate(points):
        end = points[(index + 1) % count]
        previous = points[(index - 1) % count]
        following = points[(index + 2) % count]
        chord = distance(start, end)
        c1 = add(start, mul(sub(end, previous), 1.0 / 6.0))
        c2 = sub(end, mul(sub(following, start), 1.0 / 6.0))
        # Limit handles so uneven local curvature cannot make a loop overshoot.
        handle_limit = 0.42 * chord
        for control, anchor in ((c1, start), (c2, end)):
            if distance(control, anchor) > handle_limit and handle_limit > 0:
                direction = unit(sub(control, anchor))
                if control == c1:
                    c1 = add(anchor, mul(direction, handle_limit))
                else:
                    c2 = add(anchor, mul(direction, handle_limit))
        commands.append(OutlineCommand("curve", (c1, c2, end)))
    return OutlineContour(points[0], tuple(commands), closed)


def _circle_points(center: Point, radius: float, count: int, winding: int) -> list[Point]:
    direction = 1 if winding >= 0 else -1
    return [
        (center[0] + radius * math.cos(direction * 2 * math.pi * i / count),
         center[1] + radius * math.sin(direction * 2 * math.pi * i / count))
        for i in range(count)
    ]


@dataclass(frozen=True)
class ContourSlot:
    winding: int
    reference_center: Point
    seam_target: Point
    sample_count: int


@dataclass(frozen=True)
class StrokePlan:
    segments: tuple[CenterSegment, ...]
    closed: bool
    centerline_points: tuple[Point, ...]
    geometry_mode: Literal["affine-offset", "sweep-fill"]
    max_width: float
    min_width: float
    arc_steps: int
    tolerance: float
    intervals: tuple[tuple[float, ...], ...]
    joins: tuple[JoinPlan, ...]
    slots: tuple[ContourSlot, ...]
    master_widths: tuple[float, ...]
    master_samples: tuple[tuple[tuple[Point, ...], ...], ...]
    path_id: str = ""
    fallback_reason: str = ""


@dataclass(frozen=True)
class DotPlan:
    center: Point
    max_width: float
    path_id: str = ""
    min_width: float = _DEFAULT_MIN_WIDTH


@dataclass(frozen=True)
class OutlineCommand:
    op: Literal["line", "curve"]
    points: tuple[Point, ...]


@dataclass(frozen=True)
class OutlineContour:
    start: Point
    commands: tuple[OutlineCommand, ...]
    closed: bool = True

    def signature(self):
        return tuple((command.op, len(command.points)) for command in self.commands) + (("close", 0),)


def arc_commands(center: Point, radius: float, start_angle: float, sweep: float, pieces: int):
    commands = []
    for index in range(pieces):
        a = start_angle + sweep * index / pieces
        b = start_angle + sweep * (index + 1) / pieces
        delta = b - a
        k = 4.0 / 3.0 * math.tan(delta / 4.0)
        p0 = (center[0] + radius * math.cos(a), center[1] + radius * math.sin(a))
        p3 = (center[0] + radius * math.cos(b), center[1] + radius * math.sin(b))
        c1 = (p0[0] - k * radius * math.sin(a), p0[1] + k * radius * math.cos(a))
        c2 = (p3[0] + k * radius * math.sin(b), p3[1] - k * radius * math.cos(b))
        commands.append(OutlineCommand("curve", (c1, c2, p3)))
    return commands



def _arc_polyline(center: Point, radius: float, start: Point, sweep: float, arc_steps: int):
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    pieces = max(1, math.ceil(abs(sweep) / math.pi * arc_steps))
    return [
        (center[0] + radius * math.cos(start_angle + sweep * index / pieces),
         center[1] + radius * math.sin(start_angle + sweep * index / pieces))
        for index in range(pieces + 1)
    ]


def _join_polyline(
    vertex: Point, incoming: Point, outgoing: Point, side: int,
    radius: float, arc_steps: int,
):
    normal_in = left_normal(incoming)
    normal_out = left_normal(outgoing)
    q_in = add(vertex, mul(normal_in, side * radius))
    q_out = add(vertex, mul(normal_out, side * radius))
    angle = math.atan2(cross(incoming, outgoing), dot(incoming, outgoing))
    if abs(angle) <= 1e-8:
        return [q_in, q_out]
    if abs(abs(angle) - math.pi) <= 1e-5:
        raise ValueError("180-degree centerline reversal needs explicit source cleanup")

    outer_side = -1 if angle > 0 else 1
    if side == outer_side:
        return _arc_polyline(vertex, radius, q_in, angle, arc_steps)

    denominator = cross(incoming, outgoing)
    if abs(denominator) > 1e-10:
        distance_along = cross(sub(q_out, q_in), outgoing) / denominator
        miter = add(q_in, mul(incoming, distance_along))
        if distance(miter, vertex) <= 8.0 * radius:
            return [q_in, miter, q_out]
    return [q_in, q_out]


def _offset_chain(
    points: tuple[Point, ...], radius: float, side: int,
    closed: bool, arc_steps: int,
) -> list[Point]:
    if closed:
        raise ValueError("closed paths use capsule-union geometry")
    tangents = [unit(sub(b, a)) for a, b in zip(points, points[1:])]
    first_normal = left_normal(tangents[0])
    chain = [add(points[0], mul(first_normal, side * radius))]
    for index in range(1, len(points) - 1):
        join = _join_polyline(
            points[index], tangents[index - 1], tangents[index],
            side, radius, arc_steps,
        )
        chain.extend(join)
    chain.append(add(points[-1], mul(left_normal(tangents[-1]), side * radius)))
    return chain


def _open_outline_path(points: tuple[Point, ...], radius: float, arc_steps: int) -> list[Point]:
    left = _offset_chain(points, radius, +1, False, arc_steps)
    right = _offset_chain(points, radius, -1, False, arc_steps)
    end_cap = _arc_polyline(points[-1], radius, left[-1], -math.pi, arc_steps)
    start_cap = _arc_polyline(points[0], radius, right[0], -math.pi, arc_steps)
    outline = list(left)
    outline.extend(end_cap[1:])
    outline.extend(list(reversed(right))[1:])
    outline.extend(start_cap[1:-1])
    return _remove_collinear(outline)


def _winding_number(point: Point, paths: list[list[Point]]) -> int:
    winding = 0
    for path in paths:
        x, y = point
        for a, b in zip(path, path[1:] + path[:1]):
            if a[1] <= y:
                if b[1] > y and cross(sub(b, a), sub(point, a)) > 0:
                    winding += 1
            elif b[1] <= y and cross(sub(b, a), sub(point, a)) < 0:
                winding -= 1
    return winding


def _filled_boundaries(paths: list[list[Point]], radius: float) -> list[list[Point]]:
    """Resolve self-crossings by extracting the boundary of nonzero winding fill."""
    if not paths:
        return []
    cell_size = max(2.0 * radius, 16.0)
    edges = []
    edge_grid: dict[tuple[int, int], set[int]] = defaultdict(set)
    path_counts = [len(path) for path in paths]
    path_bounds = [_bbox(path) for path in paths]
    for path_id, path in enumerate(paths):
        for edge_index, (a, b) in enumerate(zip(path, path[1:] + path[:1])):
            if distance(a, b) <= 1e-9:
                continue
            bounds = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
            edge_id = len(edges)
            edges.append({
                "path": path_id, "index": edge_index, "a": a, "b": b,
                "bounds": bounds, "splits": [0.0, 1.0],
            })
            xs, ys = _cell_range(bounds, cell_size)
            for x in xs:
                for y in ys:
                    edge_grid[(x, y)].add(edge_id)

    for edge_id, edge in enumerate(edges):
        candidates: set[int] = set()
        xs, ys = _cell_range(edge["bounds"], cell_size)
        for x in xs:
            for y in ys:
                candidates.update(edge_grid[(x, y)])
        for other_id in candidates:
            if other_id <= edge_id:
                continue
            other = edges[other_id]
            if not _bbox_overlaps(edge["bounds"], other["bounds"]):
                continue
            if edge["path"] == other["path"]:
                count = path_counts[edge["path"]]
                delta = abs(edge["index"] - other["index"])
                if delta <= 1 or delta == count - 1:
                    continue
            for t, u in _segment_intersections(edge["a"], edge["b"], other["a"], other["b"]):
                edge["splits"].append(t)
                other["splits"].append(u)

    def inside(point: Point) -> bool:
        in_any_bounds = any(
            bounds[0] - 1e-7 <= point[0] <= bounds[2] + 1e-7
            and bounds[1] - 1e-7 <= point[1] <= bounds[3] + 1e-7
            for bounds in path_bounds
        )
        return in_any_bounds and _winding_number(point, paths) != 0

    probe_epsilon = max(1e-6, min(1e-4, radius * 1e-6))
    boundary_edges = {}

    def key(point: Point):
        return round(point[0] / _SNAP), round(point[1] / _SNAP)

    for edge in edges:
        values = sorted(edge["splits"])
        unique = []
        for value in values:
            if not unique or value - unique[-1] > 1e-8:
                unique.append(value)
        a, b = edge["a"], edge["b"]
        vector = sub(b, a)
        for t0, t1 in zip(unique, unique[1:]):
            if t1 - t0 <= 1e-9:
                continue
            p0, p1 = add(a, mul(vector, t0)), add(a, mul(vector, t1))
            piece = sub(p1, p0)
            length = norm(piece)
            if length <= 1e-8:
                continue
            # A fixed probe can jump across a very narrow feature near an offset cusp.
            probe_epsilon = _arrangement_probe_epsilon(radius, length)
            midpoint = mul(add(p0, p1), 0.5)
            normal = (-piece[1] / length, piece[0] / length)
            left_inside = inside(add(midpoint, mul(normal, probe_epsilon)))
            right_inside = inside(sub(midpoint, mul(normal, probe_epsilon)))
            if left_inside == right_inside:
                continue
            start, end = (p0, p1) if left_inside else (p1, p0)
            start_key, end_key = key(start), key(end)
            if start_key != end_key:
                boundary_edges[(start_key, end_key)] = (start, end)

    directed = list(boundary_edges.values())
    directed = _stitch_near_open_vertices(directed, radius)
    if not directed:
        raise ValueError("offset fill produced no visible boundary")
    outgoing: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, (start, _) in enumerate(directed):
        outgoing[key(start)].append(index)

    def choose_next(incoming: Point, candidates: list[int]) -> int:
        back_angle = math.atan2(-incoming[1], -incoming[0])
        return min(candidates, key=lambda index: (
            (back_angle - math.atan2(
                directed[index][1][1] - directed[index][0][1],
                directed[index][1][0] - directed[index][0][0],
            )) % (2 * math.pi), index,
        ))

    unused = set(range(len(directed)))
    loops = []
    while unused:
        first_index = min(unused, key=lambda i: (key(directed[i][0]), key(directed[i][1])))
        first_key = key(directed[first_index][0])
        current_index = first_index
        loop = []
        for _ in range(len(directed) + 1):
            if current_index not in unused:
                raise ValueError("offset fill arrangement reused a boundary edge")
            unused.remove(current_index)
            start, end = directed[current_index]
            loop.append(start)
            end_key = key(end)
            if end_key == first_key:
                break
            candidates = [i for i in outgoing.get(end_key, ()) if i in unused]
            if not candidates:
                raise ValueError("offset fill arrangement has an open contour")
            current_index = choose_next(sub(end, start), candidates)
        else:
            raise ValueError("offset fill arrangement did not close")
        cleaned = []
        for point in loop:
            if not cleaned or distance(point, cleaned[-1]) > 1e-7:
                cleaned.append(point)
        if len(cleaned) >= 3 and abs(signed_area(cleaned)) > 1e-8:
            loops.append(_remove_collinear(cleaned))
    if unused:
        raise ValueError("not all offset fill edges were assigned to contours")
    if not loops:
        raise ValueError("offset fill produced no nondegenerate contour")
    return loops

def _sweep_polygons(points: tuple[Point, ...], radius: float, arc_steps: int, closed: bool):
    spans = list(zip(points, points[1:]))
    if closed:
        spans.append((points[-1], points[0]))
    polygons = []
    for start, end in spans:
        if distance(start, end) <= 1e-8:
            continue
        polygons.append(_capsule_polygon(start, end, radius, arc_steps))
    return polygons


def _extract_loops(points: tuple[Point, ...], radius: float, arc_steps: int, closed: bool):
    # Use the same geometric construction for open and closed fallback strokes.
    # Filling a folded open-offset chain can create tiny nonzero-winding loops
    # near cusps even when the true round-brush sweep is simply connected.
    # A union of per-span capsules represents the swept disks directly; open
    # paths get round end caps from their first and last segment capsules.
    polygons = _sweep_polygons(points, radius, arc_steps, closed)
    if not polygons:
        raise ValueError("centerline sweep has no nonzero spans")
    return _polygon_union_boundaries(polygons, radius)


def _loop_slots(loops: list[list[Point]]):
    positive = [loop for loop in loops if signed_area(loop) > 0]
    negative = [loop for loop in loops if signed_area(loop) < 0]
    if len(positive) != 1:
        raise ValueError(f"sweep should have one outer boundary, found {len(positive)}")
    ordered = [positive[0]]
    # Stable deterministic order for holes; they are matched by centroid later.
    negative.sort(key=lambda loop: (_loop_centroid(loop)[0], _loop_centroid(loop)[1]))
    ordered.extend(negative)
    return ordered


def _map_loops_to_slots(loops: list[list[Point]], slots: tuple[ContourSlot, ...]):
    positive = [loop for loop in loops if signed_area(loop) > 0]
    negative = [loop for loop in loops if signed_area(loop) < 0]
    slot_positive = [i for i, slot in enumerate(slots) if slot.winding > 0]
    slot_negative = [i for i, slot in enumerate(slots) if slot.winding < 0]
    if len(positive) != len(slot_positive):
        raise ValueError("sweep outer-contour topology changed")
    if len(negative) > len(slot_negative):
        raise ValueError("sweep created a new hole above the planned minimum width")
    result: dict[int, list[Point]] = {}
    for slot_index, loop in zip(slot_positive, sorted(positive, key=lambda p: -abs(signed_area(p)))):
        result[slot_index] = loop
    available = set(range(len(negative)))
    for slot_index in slot_negative:
        if not available:
            break
        center = slots[slot_index].reference_center
        candidate = min(available, key=lambda i: distance(_loop_centroid(negative[i]), center))
        result[slot_index] = negative[candidate]
        available.remove(candidate)
    return result


def _make_slots(
    points: tuple[Point, ...], closed: bool, min_width: float, max_width: float,
    arc_steps: int, tolerance: float,
):
    master_widths = tuple(
        min_width + (max_width - min_width) * i / (_DEFAULT_MASTER_COUNT - 1)
        for i in range(_DEFAULT_MASTER_COUNT)
    )
    geometries = [
        _extract_loops(points, width / 2, arc_steps, closed)
        for width in master_widths
    ]
    first_loops = _loop_slots(geometries[0])
    start_tangent = unit(sub(points[1], points[0]))
    start_normal = left_normal(start_tangent)
    outer_target = add(points[0], mul(start_normal, -min_width / 2 if closed else min_width / 2))
    inner_target = add(points[0], mul(start_normal, min_width / 2))

    raw_slots = []
    for loop in first_loops:
        winding = 1 if signed_area(loop) > 0 else -1
        target = outer_target if winding > 0 else inner_target
        raw_slots.append({
            "winding": winding,
            "center": _loop_centroid(loop),
            "seam": loop[min(range(len(loop)), key=lambda i: distance(loop[i], target))],
            "max_perimeter": _loop_perimeter(loop),
        })

    temporary_slots = tuple(
        ContourSlot(item["winding"], item["center"], item["seam"], 4)
        for item in raw_slots
    )
    mapped_geometries = [
        _map_loops_to_slots(loops, temporary_slots) for loops in geometries
    ]
    # A growing disk sweep can remove holes but cannot create new ones.  The
    # planned slots come from the minimum width and remain present at every
    # master, including as microscopic contours after a hole closes.
    for mapped in mapped_geometries:
        for slot_index, loop in mapped.items():
            raw_slots[slot_index]["max_perimeter"] = max(
                raw_slots[slot_index]["max_perimeter"], _loop_perimeter(loop)
            )

    spacing = max(2.5, min(4.0, max_width / 12.0))
    slots = tuple(
        ContourSlot(
            item["winding"], item["center"], item["seam"],
            max(16, math.ceil(item["max_perimeter"] / spacing)),
        )
        for item in raw_slots
    )
    master_samples = []
    for mapped in mapped_geometries:
        contour_samples = []
        for slot_index, slot in enumerate(slots):
            loop = mapped.get(slot_index)
            if loop is None:
                tiny_radius = max(1e-5, min_width * 1e-7)
                samples = _circle_points(
                    slot.reference_center, tiny_radius, slot.sample_count, slot.winding
                )
            else:
                samples = _resample_loop(loop, slot.sample_count, slot.seam_target)
            contour_samples.append(tuple(samples))
        master_samples.append(tuple(contour_samples))
    return slots, master_widths, tuple(master_samples)


def build_stroke_plan(
    segments, closed: bool = False, max_width: float = 49.5,
    tolerance: float = 0.05, path_id: str = "", min_width: float = _DEFAULT_MIN_WIDTH,
) -> StrokePlan:
    segments = tuple(segments)
    if not segments:
        raise ValueError("stroke requires at least one segment (use dot plan for a point)")
    if not math.isfinite(max_width) or max_width <= 0:
        raise ValueError("max_width must be finite and positive")
    if not math.isfinite(min_width) or min_width <= 0 or min_width > max_width:
        raise ValueError("min_width must be finite, positive, and no greater than max_width")
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("geometry tolerance must be finite and positive")

    for index, segment in enumerate(segments):
        if segment.kind not in ("line", "cubic"):
            raise ValueError("unsupported centerline segment")
        coordinates = [segment.p0, segment.p3]
        if segment.kind == "cubic":
            if segment.p1 is None or segment.p2 is None:
                raise ValueError("cubic segment requires two control points")
            coordinates.extend((segment.p1, segment.p2))
        elif distance(segment.p0, segment.p3) <= 1e-8:
            raise ValueError(f"zero-length line segment in {path_id or 'stroke'}")
        if any(len(point) != 2 for point in coordinates):
            raise ValueError(f"centerline points must be 2D in {path_id or 'stroke'}")
        if any(not math.isfinite(float(value)) for point in coordinates for value in point):
            raise ValueError(f"nonfinite centerline coordinate in {path_id or 'stroke'}")
        if index and distance(segments[index - 1].p3, segment.p0) > 1e-5:
            raise ValueError(f"disconnected centerline segments in {path_id or 'stroke'}")

    endpoints_close = distance(segments[-1].p3, segments[0].p0) <= 1e-5
    if closed and not endpoints_close:
        raise ValueError("closed centerline does not return to its start")
    # An explicitly repeated endpoint is geometrically closed even without Z.
    closed = bool(closed or endpoints_close)

    join_pairs = list(zip(segments, segments[1:]))
    if closed:
        join_pairs.append((segments[-1], segments[0]))
    for previous, following in join_pairs:
        incoming = tangent_seg(previous, 1.0)
        outgoing = tangent_seg(following, 0.0)
        if dot(incoming, outgoing) < -1.0 + 1e-7 and abs(cross(incoming, outgoing)) < 1e-7:
            raise ValueError("180-degree centerline reversal needs explicit source cleanup")

    flatten_tolerance = max(0.025, min(0.1, tolerance))
    try:
        points = _flatten_segments(segments, flatten_tolerance, closed)
    except ValueError as exc:
        raise ValueError(f"{path_id or 'stroke'}: {exc}") from exc

    # Canonicalize direction for both geometry paths.  The source segment list
    # remains the affine fast-path representation; the flattened points are
    # the robust fallback representation.
    if closed:
        if signed_area(points) < 0:
            segments = reverse_segments(segments)
    elif segments[-1].p3 < segments[0].p0:
        segments = reverse_segments(segments)
    points = _canonicalize_points(points, closed)
    arc_steps = _arc_steps(max_width, tolerance)
    master_widths = tuple(
        min_width + (max_width - min_width) * index / (_DEFAULT_MASTER_COUNT - 1)
        for index in range(_DEFAULT_MASTER_COUNT)
    )
    label = path_id or "stroke"

    # Preserve the original affine Hermite representation whenever both offset
    # sides remain regular and the resulting outline is simple.  This keeps the
    # fast path exactly affine in stroke width.
    intervals = []
    joins = []
    affine_failure = None
    try:
        radius = max_width / 2
        for index, segment in enumerate(segments):
            if segment.kind == "line":
                intervals.append((0.0, 1.0))
            else:
                try:
                    intervals.append(_plan_cubic_intervals(segment, radius, tolerance))
                except ValueError as exc:
                    raise ValueError(f"{label}, centerline segment {index}: {exc}") from exc
        join_count = len(segments) if closed else len(segments) - 1
        for index in range(join_count):
            try:
                joins.append(make_join_plan(segments[index], segments[(index + 1) % len(segments)]))
            except ValueError as exc:
                raise ValueError(f"{label}, join {index}: {exc}") from exc
        affine_plan = StrokePlan(
            segments=segments, closed=closed, centerline_points=tuple(points),
            geometry_mode="affine-offset", max_width=float(max_width),
            min_width=float(min_width), arc_steps=arc_steps, tolerance=float(tolerance),
            intervals=tuple(intervals), joins=tuple(joins), slots=(),
            master_widths=master_widths, master_samples=(), path_id=path_id,
            fallback_reason="",
        )
        if _affine_outline_is_safe(affine_plan):
            return affine_plan
        affine_failure = "affine offset outline self-intersects or changes winding"
    except ValueError as exc:
        message = str(exc)
        if "offset cusp/singularity" not in message and "offset subdivision did not converge" not in message:
            raise
        affine_failure = message

    # Singular or self-intersecting offsets use the brush-sweep boundary path.
    try:
        slots, sweep_widths, master_samples = _make_slots(
            tuple(points), closed, min_width, max_width, arc_steps, tolerance
        )
    except ValueError as exc:
        raise ValueError(
            f"{label}: affine offset unavailable ({affine_failure}); "
            f"sweep fallback failed: {exc}"
        ) from exc
    return StrokePlan(
        segments=segments, closed=closed, centerline_points=tuple(points),
        geometry_mode="sweep-fill", max_width=float(max_width),
        min_width=float(min_width), arc_steps=arc_steps, tolerance=float(tolerance),
        intervals=(), joins=(), slots=slots, master_widths=sweep_widths,
        master_samples=master_samples, path_id=path_id,
        fallback_reason=affine_failure or "affine offset unavailable",
    )


def build_dot_plan(
    center: Point, max_width: float = 49.5, path_id: str = "",
    min_width: float = _DEFAULT_MIN_WIDTH,
) -> DotPlan:
    if len(center) != 2:
        raise ValueError("dot center must be a 2D point")
    if not all(math.isfinite(float(value)) for value in center):
        raise ValueError("dot center must be finite")
    if not math.isfinite(max_width) or max_width <= 0:
        raise ValueError("max_width must be finite and positive")
    if not math.isfinite(min_width) or min_width <= 0 or min_width > max_width:
        raise ValueError("min_width must be finite, positive, and no greater than max_width")
    return DotPlan(tuple(map(float, center)), float(max_width), path_id, float(min_width))


def _join_commands(join: JoinPlan, previous: CenterSegment, following: CenterSegment, side: int, radius: float):
    if join.angle == 0.0:
        return []
    vertex = previous.p3
    incoming = tangent_seg(previous, 1.0)
    outgoing = tangent_seg(following, 0.0)
    q_in = add(vertex, mul(left_normal(incoming), side * radius))
    q_out = add(vertex, mul(left_normal(outgoing), side * radius))
    if side == join.outer_side:
        start_angle = math.atan2(q_in[1] - vertex[1], q_in[0] - vertex[0])
        return arc_commands(vertex, radius, start_angle, join.angle, join.outer_pieces)
    if join.inner_kind == "miter":
        denominator = cross(incoming, outgoing)
        if abs(denominator) > 1e-9:
            distance_along = cross(sub(q_out, q_in), outgoing) / denominator
            miter = add(q_in, mul(incoming, distance_along))
            return [OutlineCommand("line", (miter,)), OutlineCommand("line", (q_out,))]
    return [OutlineCommand("line", (q_out,))]


def _render_affine_side_chain(plan: StrokePlan, side: int, radius: float):
    first, _ = offset_data(plan.segments[0], 0.0, radius, side)
    commands = []
    for index, segment in enumerate(plan.segments):
        parameters = plan.intervals[index]
        if segment.kind == "line":
            endpoint, _ = offset_data(segment, 1.0, radius, side)
            commands.append(OutlineCommand("line", (endpoint,)))
        else:
            for t0, t1 in zip(parameters, parameters[1:]):
                curve = hermite_offset(segment, t0, t1, radius, side)
                commands.append(OutlineCommand("curve", curve[1:]))
        if index < len(plan.segments) - 1 or plan.closed:
            commands.extend(_join_commands(
                plan.joins[index], segment, plan.segments[(index + 1) % len(plan.segments)],
                side, radius,
            ))
    return first, tuple(commands)


def _reverse_chain(start: Point, commands: tuple[OutlineCommand, ...]):
    current = start
    records = []
    for command in commands:
        endpoint = command.points[0] if command.op == "line" else command.points[2]
        records.append((current, command, endpoint))
        current = endpoint
    reversed_commands = []
    for old_start, command, _ in reversed(records):
        if command.op == "line":
            reversed_commands.append(OutlineCommand("line", (old_start,)))
        else:
            control_1, control_2, _ = command.points
            reversed_commands.append(OutlineCommand("curve", (control_2, control_1, old_start)))
    return current, tuple(reversed_commands)


def _render_affine_stroke(plan: StrokePlan, width: float) -> list[OutlineContour]:
    radius = width / 2
    if plan.closed:
        outer_start, outer_commands = _render_affine_side_chain(plan, -1, radius)
        inner_start, inner_commands = _render_affine_side_chain(plan, +1, radius)
        inner_start, inner_commands = _reverse_chain(inner_start, inner_commands)
        return [
            OutlineContour(outer_start, outer_commands, True),
            OutlineContour(inner_start, inner_commands, True),
        ]
    left_start, left_commands = _render_affine_side_chain(plan, +1, radius)
    right_start, right_commands = _render_affine_side_chain(plan, -1, radius)
    end = plan.segments[-1].p3
    end_tangent = tangent_seg(plan.segments[-1], 1.0)
    end_normal = left_normal(end_tangent)
    end_angle = math.atan2(end_normal[1], end_normal[0])
    end_cap = arc_commands(end, radius, end_angle, -math.pi, 2)
    _, reverse_right = _reverse_chain(right_start, right_commands)
    start = plan.segments[0].p0
    start_tangent = tangent_seg(plan.segments[0], 0.0)
    right_normal = mul(left_normal(start_tangent), -1.0)
    start_angle = math.atan2(right_normal[1], right_normal[0])
    start_cap = arc_commands(start, radius, start_angle, -math.pi, 2)
    commands = left_commands + tuple(end_cap) + reverse_right + tuple(start_cap)
    return [OutlineContour(left_start, commands, True)]


def _sample_outline_contour(contour: OutlineContour, steps: int = 8):
    points = [contour.start]
    current = contour.start
    for command in contour.commands:
        if command.op == "line":
            current = command.points[0]
            points.append(current)
        else:
            curve = (current, *command.points)
            for index in range(1, steps + 1):
                points.append(cubic_eval(curve, index / steps))
            current = command.points[2]
    if len(points) > 1 and distance(points[-1], points[0]) <= 1e-8:
        points.pop()
    return points


def _has_self_intersections(points: list[Point]) -> bool:
    count = len(points)
    for first in range(count):
        a, b = points[first], points[(first + 1) % count]
        for second in range(first + 1, count):
            if second == first or second == (first + 1) % count or (second + 1) % count == first:
                continue
            c, d = points[second], points[(second + 1) % count]
            ab_c, ab_d = cross(sub(b, a), sub(c, a)), cross(sub(b, a), sub(d, a))
            cd_a, cd_b = cross(sub(d, c), sub(a, c)), cross(sub(d, c), sub(b, c))
            if ab_c * ab_d < -1e-8 and cd_a * cd_b < -1e-8:
                return True
    return False


def _affine_outline_is_safe(plan: StrokePlan) -> bool:
    try:
        contours = _render_affine_stroke(plan, plan.max_width)
    except ValueError:
        return False
    if plan.closed and len(contours) != 2:
        return False
    if not plan.closed and len(contours) != 1:
        return False
    for contour in contours:
        if _has_self_intersections(_sample_outline_contour(contour)):
            return False
    if plan.closed and contour_area(contours[1]) >= -1e-6:
        return False
    return True


def _render_sweep(plan: StrokePlan, width: float) -> list[OutlineContour]:
    master_index = next(
        (i for i, master_width in enumerate(plan.master_widths)
         if abs(width - master_width) <= 1e-9),
        None,
    )
    if master_index is not None:
        samples_by_slot = plan.master_samples[master_index]
    else:
        loops = _extract_loops(
            plan.centerline_points, width / 2, plan.arc_steps, plan.closed
        )
        mapped = _map_loops_to_slots(loops, plan.slots)
        samples = []
        for slot_index, slot in enumerate(plan.slots):
            loop = mapped.get(slot_index)
            if loop is None:
                tiny_radius = max(1e-5, width * 1e-7)
                points = _circle_points(
                    slot.reference_center, tiny_radius, slot.sample_count, slot.winding
                )
            else:
                points = _resample_loop(loop, slot.sample_count, slot.seam_target)
            samples.append(tuple(points))
        samples_by_slot = tuple(samples)
    contours = [_catmull_rom_contour(list(samples)) for samples in samples_by_slot]
    if not plan.closed:
        # Keep open-stroke winding consistent with the affine fast path.
        contours = [OutlineContour(*_reverse_chain(contour.start, contour.commands), True)
                    for contour in contours]
    return contours


def render_stroke(plan, width: float) -> list[OutlineContour]:
    if not math.isfinite(width) or width < plan.min_width - 1e-9 or width > plan.max_width + 1e-9:
        raise ValueError(
            f"stroke width must be within the planned range {plan.min_width:g}..{plan.max_width:g}"
        )
    if isinstance(plan, DotPlan):
        radius = width / 2
        commands = tuple(arc_commands(plan.center, radius, math.pi / 2, -2 * math.pi, 4))
        return [OutlineContour((plan.center[0], plan.center[1] + radius), commands, True)]
    if plan.geometry_mode == "affine-offset":
        return _render_affine_stroke(plan, width)
    return _render_sweep(plan, width)


def topology_signature(contours):
    return tuple(contour.signature() for contour in contours)


def outline_to_svg_path(contour, precision: int = 6) -> str:
    def fmt(point):
        return f"{point[0]:.{precision}f} {point[1]:.{precision}f}"
    output = [f"M {fmt(contour.start)}"]
    for command in contour.commands:
        if command.op == "line":
            output.append(f"L {fmt(command.points[0])}")
        else:
            output.append("C " + " ".join(fmt(point) for point in command.points))
    if contour.closed:
        output.append("Z")
    return " ".join(output)


def contour_area(contour: OutlineContour, steps: int = 12) -> float:
    points = [contour.start]
    current = contour.start
    for command in contour.commands:
        if command.op == "line":
            current = command.points[0]
            points.append(current)
        else:
            curve = (current, *command.points)
            for index in range(1, steps + 1):
                points.append(cubic_eval(curve, index / steps))
            current = command.points[2]
    if len(points) > 1 and distance(points[-1], points[0]) <= 1e-8:
        points.pop()
    return signed_area(points)


def plan_source_strokes(source, max_width: float = 49.5, tolerance: float = 0.05,
                        min_width: float = _DEFAULT_MIN_WIDTH):
    """Plan directly from svg_font.read_svg() output; no KAGE data conversion."""
    from bezier_fit import fit_polyline

    plans = []
    for index, (points, closed) in enumerate(source["strokes"], 1):
        if len(points) == 1:
            plans.append(build_dot_plan(points[0], max_width, f"stroke-{index}", min_width))
            continue
        fitted = fit_polyline(points, closed=closed)
        segments = []
        current = tuple(map(float, points[0]))
        for control_1, control_2, endpoint in fitted:
            endpoint = tuple(map(float, endpoint))
            if control_1 is None:
                segment = CenterSegment.line(current, endpoint)
            else:
                segment = CenterSegment.cubic(
                    current, tuple(map(float, control_1)),
                    tuple(map(float, control_2)), endpoint,
                )
            segments.append(segment)
            current = endpoint
        if not segments:
            raise ValueError(f"stroke-{index}: centerline fitting produced no segments")
        plans.append(build_stroke_plan(
            segments, closed, max_width, tolerance, f"stroke-{index}", min_width
        ))
    return tuple(plans)


def render_source_strokes(plans, width: float):
    contours = []
    for plan in plans:
        contours.extend(render_stroke(plan, width))
    return contours


def signature_report(plans, widths=(23.5, 30.0, 36.5, 43.0, 49.5)):
    reports = []
    baseline = None
    for width in widths:
        signature = tuple(topology_signature(render_source_strokes(plans, width)))
        if baseline is None:
            baseline = signature
        reports.append({
            "stroke_width": width,
            "topology_matches_reference": signature == baseline,
            "contour_count": len(signature),
            "commands_per_contour": [len(contour) for contour in signature],
        })
    if not all(item["topology_matches_reference"] for item in reports):
        raise AssertionError("weight masters do not share the same outline topology")
    return reports