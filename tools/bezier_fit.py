"""Fit editable centerline polylines with cubic Bezier segments.

The input SVG remains an M/L/Z polyline source.  This module reconstructs
smooth cubic centerlines at build time, with a bounded data-point error.  The
result is then stroked by the existing FontForge stroke backend and converted to
quadratic Beziers for TrueType glyf outlines.

Algorithm: Schneider-style least-squares cubic fitting with chord-length
parameterization, Newton reparameterization, recursive subdivision, and
explicit corner preservation.  No source SVG is rewritten.
"""
from __future__ import annotations

import math
from typing import Iterable

Point = tuple[float, float]
# Each segment is (control_1, control_2, endpoint); a pair of None controls
# denotes a straight line.  The segment start is the previous endpoint.
Segment = tuple[Point | None, Point | None, Point]
DEFAULT_TOLERANCE = 0.4
CORNER_TURN_DEGREES = 55.0
_EPS = 1e-12


def _add(a: Point, b: Point) -> Point:
    return a[0] + b[0], a[1] + b[1]


def _sub(a: Point, b: Point) -> Point:
    return a[0] - b[0], a[1] - b[1]


def _scale(a: Point, value: float) -> Point:
    return a[0] * value, a[1] * value


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _length(a: Point) -> float:
    return math.hypot(a[0], a[1])


def _distance(a: Point, b: Point) -> float:
    return math.dist(a, b)


def _normalize(a: Point) -> Point:
    length = _length(a)
    if length <= _EPS:
        return 0.0, 0.0
    return a[0] / length, a[1] / length


def _neg(a: Point) -> Point:
    return -a[0], -a[1]


def _bezier(points: tuple[Point, Point, Point, Point], t: float) -> Point:
    p0, p1, p2, p3 = points
    mt = 1.0 - t
    b0, b1, b2, b3 = mt**3, 3.0 * t * mt**2, 3.0 * t**2 * mt, t**3
    return (b0*p0[0] + b1*p1[0] + b2*p2[0] + b3*p3[0],
            b0*p0[1] + b1*p1[1] + b2*p2[1] + b3*p3[1])


def _bezier_prime(points: tuple[Point, Point, Point, Point], t: float) -> Point:
    p0, p1, p2, p3 = points
    mt = 1.0 - t
    return (
        3.0 * mt * mt * (p1[0] - p0[0])
        + 6.0 * mt * t * (p2[0] - p1[0])
        + 3.0 * t * t * (p3[0] - p2[0]),
        3.0 * mt * mt * (p1[1] - p0[1])
        + 6.0 * mt * t * (p2[1] - p1[1])
        + 3.0 * t * t * (p3[1] - p2[1]),
    )


def _bezier_second(points: tuple[Point, Point, Point, Point], t: float) -> Point:
    p0, p1, p2, p3 = points
    mt = 1.0 - t
    return (
        6.0 * mt * (p2[0] - 2.0*p1[0] + p0[0])
        + 6.0 * t * (p3[0] - 2.0*p2[0] + p1[0]),
        6.0 * mt * (p2[1] - 2.0*p1[1] + p0[1])
        + 6.0 * t * (p3[1] - 2.0*p2[1] + p1[1]),
    )


def _chord_parameters(points: list[Point]) -> list[float]:
    distances = [_distance(a, b) for a, b in zip(points, points[1:])]
    total = sum(distances)
    if total <= _EPS:
        return [i / (len(points) - 1) for i in range(len(points))]
    values = [0.0]
    running = 0.0
    for distance in distances:
        running += distance
        values.append(running / total)
    return values


def _generate_cubic(points: list[Point], parameters: list[float],
                    left_tangent: Point, right_tangent: Point
                    ) -> tuple[Point, Point, Point, Point]:
    p0, p3 = points[0], points[-1]
    c00 = c01 = c11 = x0 = x1 = 0.0
    for point, u in zip(points, parameters):
        mt = 1.0 - u
        b0, b1, b2, b3 = mt**3, 3.0*u*mt**2, 3.0*u*u*mt, u**3
        a0 = _scale(left_tangent, b1)
        a1 = _scale(right_tangent, b2)
        base = _add(_scale(p0, b0 + b1), _scale(p3, b2 + b3))
        residual = _sub(point, base)
        c00 += _dot(a0, a0)
        c01 += _dot(a0, a1)
        c11 += _dot(a1, a1)
        x0 += _dot(a0, residual)
        x1 += _dot(a1, residual)
    determinant = c00*c11 - c01*c01
    chord = _distance(p0, p3)
    if abs(determinant) > _EPS:
        alpha_left = (x0*c11 - x1*c01) / determinant
        alpha_right = (c00*x1 - c01*x0) / determinant
    else:
        alpha_left = alpha_right = -1.0
    minimum = max(chord * 1e-6, 1e-6)
    if alpha_left < minimum or alpha_right < minimum:
        alpha_left = alpha_right = chord / 3.0
    return (p0, _add(p0, _scale(left_tangent, alpha_left)),
            _add(p3, _scale(right_tangent, alpha_right)), p3)


def _maximum_error(points: list[Point], curve: tuple[Point, Point, Point, Point],
                   parameters: list[float]) -> tuple[float, int]:
    maximum = 0.0
    split = max(1, (len(points) - 1) // 2)
    for index in range(1, len(points) - 1):
        fitted = _bezier(curve, parameters[index])
        error = _dot(_sub(fitted, points[index]), _sub(fitted, points[index]))
        if error > maximum:
            maximum, split = error, index
    return maximum, split


def _reparameterize(points: list[Point],
                    curve: tuple[Point, Point, Point, Point],
                    parameters: list[float]) -> list[float]:
    result = [0.0]
    for point, u in zip(points[1:-1], parameters[1:-1]):
        q = _bezier(curve, u)
        q1 = _bezier_prime(curve, u)
        q2 = _bezier_second(curve, u)
        delta = _sub(q, point)
        numerator = _dot(delta, q1)
        denominator = _dot(q1, q1) + _dot(delta, q2)
        if abs(denominator) <= _EPS:
            updated = u
        else:
            updated = u - numerator / denominator
        # A reparameterization must remain ordered and within the curve.
        result.append(min(1.0, max(0.0, updated)))
    result.append(1.0)
    if any(a >= b for a, b in zip(result, result[1:])):
        return parameters
    return result


def _is_line(points: list[Point], tolerance: float) -> bool:
    if len(points) <= 2:
        return True
    start, end = points[0], points[-1]
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length <= _EPS:
        return False
    for point in points[1:-1]:
        distance = abs(dy*point[0] - dx*point[1] + end[0]*start[1] - end[1]*start[0]) / length
        projection = ((point[0]-start[0])*dx + (point[1]-start[1])*dy) / (length*length)
        if distance > tolerance or projection < -1e-6 or projection > 1.000001:
            return False
    return True


def _fit_recursive(points: list[Point], left_tangent: Point,
                   right_tangent: Point, tolerance: float,
                   depth: int = 0) -> list[Segment]:
    if len(points) < 2:
        return []
    if len(points) == 2 or _is_line(points, tolerance * 0.25):
        return [(None, None, points[-1])]
    if depth > 32:
        raise ValueError("Bezier fitting exceeded 32 recursive subdivisions")

    parameters = _chord_parameters(points)
    curve = _generate_cubic(points, parameters, left_tangent, right_tangent)
    maximum, split = _maximum_error(points, curve, parameters)
    tolerance_squared = tolerance * tolerance
    if maximum <= tolerance_squared:
        return [(curve[1], curve[2], curve[3])]

    if maximum <= tolerance_squared * 16.0:
        for _ in range(4):
            parameters = _reparameterize(points, curve, parameters)
            curve = _generate_cubic(points, parameters, left_tangent, right_tangent)
            maximum, split = _maximum_error(points, curve, parameters)
            if maximum <= tolerance_squared:
                return [(curve[1], curve[2], curve[3])]

    split = min(len(points) - 2, max(1, split))
    center = _normalize(_sub(points[split - 1], points[split + 1]))
    if _length(center) <= _EPS:
        center = _normalize(_sub(points[split - 1], points[split]))
    if _length(center) <= _EPS:
        center = _normalize(_sub(points[split], points[split + 1]))
    if _length(center) <= _EPS:
        center = left_tangent
    left = _fit_recursive(points[:split + 1], left_tangent, center,
                          tolerance, depth + 1)
    right = _fit_recursive(points[split:], _neg(center), right_tangent,
                           tolerance, depth + 1)
    return left + right


def _fit_open(points: list[Point], tolerance: float) -> list[Segment]:
    if len(points) < 2:
        return []
    if len(points) == 2 or _is_line(points, tolerance * 0.25):
        return [(None, None, points[-1])]
    left = _normalize(_sub(points[1], points[0]))
    right = _normalize(_sub(points[-2], points[-1]))
    return _fit_recursive(points, left, right, tolerance)


def _corner_indices(points: list[Point], closed: bool) -> list[int]:
    count = len(points)
    if count < 3:
        return []
    threshold = math.cos(math.radians(CORNER_TURN_DEGREES))
    indices = range(count) if closed else range(1, count - 1)
    corners = []
    for index in indices:
        previous = points[(index - 1) % count]
        current = points[index]
        following = points[(index + 1) % count]
        incoming = _normalize(_sub(current, previous))
        outgoing = _normalize(_sub(following, current))
        if _length(incoming) > _EPS and _length(outgoing) > _EPS:
            if _dot(incoming, outgoing) < threshold:
                corners.append(index)
    return corners


def _cyclic_slice(points: list[Point], start: int, end: int) -> list[Point]:
    result = [points[start]]
    index = start
    while index != end:
        index = (index + 1) % len(points)
        result.append(points[index])
    return result


def fit_polyline(points: Iterable[Point], closed: bool = False,
                 tolerance: float = DEFAULT_TOLERANCE
                 ) -> list[Segment]:
    """Return line/cubic segments approximating a centerline polyline.

    Endpoints are preserved exactly. Corners with a turn of at least 55° are
    retained as explicit segment boundaries. Closed smooth loops are split at
    four deterministic anchors so they are represented by several cubics
    rather than one degenerate closed cubic.
    """
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Bezier tolerance must be finite and positive")
    clean: list[Point] = []
    for point in points:
        value = (float(point[0]), float(point[1]))
        if not math.isfinite(value[0]) or not math.isfinite(value[1]):
            raise ValueError("Centerline coordinates must be finite")
        if not clean or value != clean[-1]:
            clean.append(value)
    if closed and len(clean) > 1 and clean[-1] == clean[0]:
        clean.pop()
    if len(clean) < 2:
        return []
    if not closed:
        boundaries = [0] + _corner_indices(clean, False) + [len(clean) - 1]
        result: list[Segment] = []
        for start, end in zip(boundaries, boundaries[1:]):
            result.extend(_fit_open(clean[start:end + 1], tolerance))
        return result

    corners = _corner_indices(clean, True)
    if not corners:
        count = len(clean)
        corners = sorted(set((0, count // 4, count // 2, (3 * count) // 4)))
        if len(corners) < 2:
            corners = [0, count // 2]
    else:
        corners = sorted(corners)
        if len(corners) == 1:
            # A single detected corner is not enough to partition a closed
            # contour; add an opposite deterministic seam rather than
            # accidentally returning an empty path.
            corners = sorted((corners[0], (corners[0] + len(clean) // 2) % len(clean)))
    result = []
    for index, start in enumerate(corners):
        end = corners[(index + 1) % len(corners)]
        if start == end:
            continue
        result.extend(_fit_open(_cyclic_slice(clean, start, end), tolerance))
    return result
