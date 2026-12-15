"""Strict source bounds for the Sealie 1024 UPM, 800/224 import test profile."""
import math
import xml.etree.ElementTree as ET
from svg_preprocess import NS, GROUP, ROOT_KEYS, codepoint, parse_path, discover, sha

UPM = 1024
ASCENT = 800
DESCENT = 224
SVG_BASELINE = 832
ADVANCE = 1024


def selected_sources(directory, limit=0, codepoints=()):
    if limit < 0:
        raise ValueError('limit must be nonnegative')
    if limit and codepoints:
        raise ValueError('--limit and --codepoint are mutually exclusive')
    files, _, rows, _ = discover(directory)
    cps = sorted(set(codepoints)) if codepoints else sorted(files)[:limit or None]
    missing = set(cps) - set(files)
    if missing:
        raise ValueError('Missing SVGs: ' + ', '.join(f'U+{cp:05X}' for cp in sorted(missing)))
    return [(cp, files[cp], rows.get(cp)) for cp in cps], len(files)


def source_bounds(data, cp, stroke_width=30.0):
    root = ET.fromstring(data)
    if (root.tag != NS+'svg' or set(root.attrib) != ROOT_KEYS or
        root.get('viewBox') != '0 0 1024 1024' or
        root.get('data-schema') != 'seal-centerline-1' or
        root.get('data-advance') != '1024' or codepoint(root.get('data-codepoint')) != cp):
        raise ValueError('Unsupported SVG root or codepoint')
    if len(root) != 1 or root[0].tag != NS+'g' or root[0].attrib != GROUP:
        raise ValueError('Unsupported SVG stroke style or transform')
    points, ids = [], set()
    for path in root[0]:
        if path.tag != NS+'path' or set(path.attrib) != {'id','d'} or len(path):
            raise ValueError('Expected canonical path')
        if not path.get('id') or path.get('id') in ids:
            raise ValueError('Missing or duplicate path ID')
        ids.add(path.get('id'))
        pts, _, closed = parse_path(path.get('d'))
        # A move-only subpath has no drawn segment. A zero-length explicit
        # line may render a round dot; retain its coordinates in the bound.
        if len(pts) > 1 or closed:
            points.extend(pts)
    if not points:
        raise ValueError('No drawable paths (M-only paths have no SVG stroke)')
    if not math.isfinite(stroke_width) or stroke_width <= 0:
        raise ValueError("Invalid stroke width")
    r = stroke_width / 2
    offset = ASCENT - SVG_BASELINE
    return (min(x for x,y in points)-r, min(y for x,y in points)+offset-r,
            max(x for x,y in points)+r, max(y for x,y in points)+offset+r)


def read_reference(cp, path, row=None, stroke_width=30.0):
    data = path.read_bytes()
    digest = sha(data)
    if row is not None and row.get('svg_sha256') != digest:
        raise ValueError(f'SVG manifest hash mismatch: {path.name}')
    return source_bounds(data, cp, stroke_width), digest


def errors(actual, expected):
    if actual is None or len(actual) != 4 or not all(math.isfinite(v) for v in actual):
        return math.inf, math.inf, math.inf
    outward = max(0., expected[0]-actual[0], expected[1]-actual[1],
                  actual[2]-expected[2], actual[3]-expected[3])
    inward = max(0., actual[0]-expected[0], actual[1]-expected[1],
                 expected[2]-actual[2], expected[3]-actual[3])
    return max(outward, inward), outward, inward
