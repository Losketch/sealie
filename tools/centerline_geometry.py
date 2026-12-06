"""Pure centerline parsing, normalization and path-cleanup geometry.

This module deliberately contains no font-outline or stroke-expansion backend.
"""
from __future__ import annotations

import math
from typing import Iterable

from fontTools.pens.basePen import BasePen
from fontTools.svgLib.path import parse_path

UNITS_PER_EM = 1024
BASELINE = 832
NORMALIZED_CENTERLINE_EXTENT = 738.0
FLATTEN_TOLERANCE = 0.10
TRIM_TOLERANCE = 0.01
ZIGZAG_TOLERANCE = 0.5
Point = tuple[float, float]


def point_segment_distance(point: Point, start: Point, end: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return math.dist(point, start)
    fraction = max(
        0.0,
        min(1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_squared),
    )
    return math.dist(point, (start[0] + fraction * dx, start[1] + fraction * dy))


def _midpoint(first: Point, second: Point) -> Point:
    return ((first[0] + second[0]) / 2, (first[1] + second[1]) / 2)


def flatten_cubic(
    start: Point,
    first: Point,
    second: Point,
    end: Point,
    tolerance: float = FLATTEN_TOLERANCE,
    depth: int = 0,
) -> list[Point]:
    """Subdivide until the entire cubic control hull is close to its chord."""
    error = max(point_segment_distance(first, start, end), point_segment_distance(second, start, end))
    if error <= tolerance:
        return [end]
    if depth >= 24:
        raise ValueError("Bezier flattening did not converge within 24 subdivisions")
    a, b, c = _midpoint(start, first), _midpoint(first, second), _midpoint(second, end)
    d, e = _midpoint(a, b), _midpoint(b, c)
    middle = _midpoint(d, e)
    return (
        flatten_cubic(start, a, d, middle, tolerance, depth + 1)
        + flatten_cubic(middle, e, c, end, tolerance, depth + 1)
    )


class CenterlinePen(BasePen):
    def __init__(self, tolerance: float = FLATTEN_TOLERANCE):
        super().__init__(None)
        self.tolerance = tolerance
        self.subpaths: list[tuple[list[Point], bool]] = []
        self.points: list[Point] = []

    def _moveTo(self, point):
        if self.points:
            raise ValueError("Each stroke must have exactly one continuous subpath")
        self.points = [tuple(point)]

    def _lineTo(self, point):
        point = tuple(point)
        if point != self.points[-1]:
            self.points.append(point)

    def _curveToOne(self, first, second, end):
        self.points.extend(
            flatten_cubic(self.points[-1], tuple(first), tuple(second), tuple(end), self.tolerance)
        )

    def _qCurveToOne(self, control, end):
        start = self.points[-1]
        first = tuple(start[axis] + 2 / 3 * (control[axis] - start[axis]) for axis in (0, 1))
        second = tuple(end[axis] + 2 / 3 * (control[axis] - end[axis]) for axis in (0, 1))
        self._curveToOne(first, second, end)

    def _closePath(self):
        self.subpaths.append((self.points, True))
        self.points = []

    def _endPath(self):
        self.subpaths.append((self.points, False))
        self.points = []


def flatten_path(
    path: str,
    closed: bool | None = None,
    tolerance: float = FLATTEN_TOLERANCE,
) -> tuple[list[Point], bool]:
    pen = CenterlinePen(tolerance)
    parse_path(path, pen)
    if pen.points:
        pen._endPath()
    if len(pen.subpaths) != 1:
        raise ValueError("Each stroke path must contain one continuous subpath")
    points, path_closed = pen.subpaths[0]
    if len(points) < 2:
        raise ValueError("Each stroke must contain at least one nonzero segment")
    if closed is not None and not closed and path_closed:
        raise ValueError("A closed SVG path must not declare closed=false")
    return points, bool(closed or path_closed)


def codepoint_number(value) -> int:
    if isinstance(value, int):
        number = value
    else:
        text = str(value).upper()
        number = int(text.removeprefix("U+").removeprefix("0X"), 16)
    if not 0 <= number <= 0x10FFFF or 0xD800 <= number <= 0xDFFF:
        raise ValueError(f"Invalid Unicode scalar value: {value!r}")
    return number


def source_transform(view_box: list[float]):
    if len(view_box) != 4:
        raise ValueError("viewBox must contain x, y, width, height")
    left, top, width, height = map(float, view_box)
    if width <= 0 or height <= 0:
        raise ValueError("viewBox width and height must be positive")
    scale = UNITS_PER_EM / max(width, height)
    x_margin = (UNITS_PER_EM - width * scale) / 2
    y_margin = (UNITS_PER_EM - height * scale) / 2

    def transform(point):
        return (
            (point[0] - left) * scale + x_margin,
            BASELINE - (point[1] - top) * scale - y_margin,
        )

    return transform, scale


def normalize_sources(sources: list[dict], extent: float = NORMALIZED_CENTERLINE_EXTENT) -> list[dict]:
    """Fit each complete glyph proportionally; never scale its pen width."""
    if not math.isfinite(extent) or not 0 < extent < UNITS_PER_EM:
        raise ValueError("Normalized extent must be positive and smaller than one em")
    result = []
    center = (UNITS_PER_EM / 2, BASELINE - UNITS_PER_EM / 2)
    for source in sources:
        points = [point for stroke, _ in source["strokes"] for point in stroke]
        bounds = (
            min(point[0] for point in points),
            min(point[1] for point in points),
            max(point[0] for point in points),
            max(point[1] for point in points),
        )
        longest = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
        if longest <= 0:
            raise ValueError(f"U+{source['codepoint']:05X}: cannot normalize an empty trajectory")
        factor = extent / longest
        offset = (
            center[0] - factor * (bounds[0] + bounds[2]) / 2,
            center[1] - factor * (bounds[1] + bounds[3]) / 2,
        )
        normalized = dict(source)
        normalized["strokes"] = [
            ([(factor * x + offset[0], factor * y + offset[1]) for x, y in stroke], closed)
            for stroke, closed in source["strokes"]
        ]
        normalized["normalization"] = {
            "preserve_aspect_ratio": True,
            "pen_width_scaled": False,
            "target_centerline_extent": extent,
            "matrix_font_units": [factor, 0, 0, factor, *offset],
            "original_centerline_bounds_font_units": list(bounds),
            "center_font_units": list(center),
        }
        result.append(normalized)
    return result


def _on_segment(point, start, end, tolerance=TRIM_TOLERANCE):
    return point_segment_distance(point, start, end) <= tolerance


def trim_retraced_ends(points):
    """Drop terminal vertices that double back along the previous segment."""
    points = list(points)
    while len(points) >= 3 and _on_segment(points[-1], points[-3], points[-2]):
        points.pop()
    while len(points) >= 3 and _on_segment(points[0], points[2], points[1]):
        points.pop(0)
    return points


def _reverses(first, middle, last):
    """True when the path turns back by more than 150 degrees at middle."""
    ux, uy = middle[0] - first[0], middle[1] - first[1]
    vx, vy = last[0] - middle[0], last[1] - middle[1]
    lengths = math.hypot(ux, uy) * math.hypot(vx, vy)
    return lengths > 0 and ux * vx + uy * vy < -math.cos(math.pi / 6) * lengths


def trim_zigzags(points):
    """Drop an interior back-step A-B-C-D when C retraces onto AB and B onto CD."""
    points = list(points)
    index = 1
    while index + 2 < len(points):
        first, middle, back, last = points[index - 1:index + 3]
        if (
            _reverses(first, middle, back)
            and _reverses(middle, back, last)
            and _on_segment(back, first, middle, ZIGZAG_TOLERANCE)
            and _on_segment(middle, back, last, ZIGZAG_TOLERANCE)
        ):
            del points[index + 1]
            index = max(1, index - 1)
        else:
            index += 1
    return points
