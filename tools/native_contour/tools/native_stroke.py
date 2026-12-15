"""Native cubic-outline Stroke for canonical seal-centerline-1 SVGs.
No cross-stroke boolean or global direction correction.
"""
from dataclasses import dataclass
import math
import xml.etree.ElementTree as ET
from sealie_bounds import (ASCENT, SVG_BASELINE, GROUP, parse_path, source_bounds, errors)

WIDTH = float(GROUP['stroke-width'])
OFFSET = ASCENT - SVG_BASELINE

@dataclass(frozen=True)
class Stroke:
    id: str
    points: tuple
    closed: bool
    width: float = WIDTH

    @property
    def drawable(self):
        return len(self.points) > 1 or self.closed

    @property
    def expected(self):
        r = self.width / 2
        xs, ys = zip(*self.points)
        return (min(xs)-r, min(ys)+OFFSET-r, max(xs)+r, max(ys)+OFFSET+r)


def parse_strokes(data, cp, stroke_width=WIDTH):
    # Validate the exact schema/transform/style before interpreting coordinates.
    expected = source_bounds(data, cp, stroke_width)
    strokes = []
    for node in ET.fromstring(data)[0]:
        pts, _, closed = parse_path(node.get('d'))
        strokes.append(Stroke(node.get('id'), tuple(pts), closed, stroke_width))
    return tuple(strokes), expected


def stroke_layer(ff, stroke, *, accuracy=1., simplify=True, extrema=False, removeoverlap='contour'):
    layer = ff.layer(False)
    if not stroke.drawable:
        return layer
    c = ff.contour(False)
    pts = stroke.points
    c.moveTo(pts[0][0], pts[0][1]+ASCENT-SVG_BASELINE)
    # FontForge has an explicit single-point round nib implementation. Use it
    # for a drawn zero-length path rather than feeding zero-length splines.
    is_dot = all(p == pts[0] for p in pts)
    if not is_dot:
        for x, y in pts[1:]:
            c.lineTo(x, y+ASCENT-SVG_BASELINE)
        c.closed = stroke.closed
    else:
        c.closed = False
    layer += c
    layer.stroke('circular', stroke.width, cap='round', join='round', accuracy=accuracy,
                 extrema=extrema, simplify=simplify, removeoverlap=removeoverlap)
    return layer


def _cubic_axis_bounds(p0, p1, p2, p3):
    """Exact scalar cubic Bézier bounds (up to floating-point roundoff).

    Solve B'(t)=0 in (0,1), not the control-polygon extrema. The
    derivative coefficients use coordinate differences for translation stability.
    """
    lo, hi = min(p0, p3), max(p0, p3)
    if lo <= p1 <= hi and lo <= p2 <= hi:
        return lo, hi  # convex hull already proves endpoint extrema
    d0, d1, d2 = p1-p0, p2-p1, p3-p2
    a, b, c = d0-2*d1+d2, 2*(d1-d0), d0
    # Normalize to keep the discriminant well scaled.
    scale = max(abs(a), abs(b), abs(c))
    if scale == 0:
        return lo, hi
    a, b, c = a/scale, b/scale, c/scale
    if abs(a) <= 1e-15:
        roots = () if abs(b) <= 1e-15 else (-c/b,)
    else:
        disc = b*b-4*a*c
        if disc < 0:
            roots = ()
        else:
            q = -0.5*(b+math.copysign(math.sqrt(disc), b))
            roots = (-b/(2*a),) if q == 0 else (q/a, c/q)
    for t in roots:
        if 0 < t < 1:
            # de Casteljau evaluation avoids cancellation in power basis.
            u = 1-t
            v = u*(u*(u*p0+t*p1)+t*(u*p1+t*p2))+t*(u*(u*p1+t*p2)+t*(u*p2+t*p3))
            lo, hi = min(lo, v), max(hi, v)
    return lo, hi


def layer_bounds(layer):
    """Tight geometric bounds of closed cubic FontForge contours.

    FontForge's layer.boundingBox() is a control-point box. Never use it
    as a tight bound. This implementation is standard-library-only and
    leaves the layer unmodified. Reject non-cubic or malformed geometry.
    """
    if layer.is_quadratic:
        raise ValueError('expected cubic Stroke output')
    result = None
    for contour in layer:
        pts = [(float(p.x), float(p.y), bool(p.on_curve)) for p in contour]
        if not contour.closed or not pts:
            raise ValueError('open or empty output contour')
        if any(not math.isfinite(v) for x,y,_ in pts for v in (x,y)):
            raise ValueError('nonfinite outline point')
        start = next((i for i,p in enumerate(pts) if p[2]), None)
        if start is None:
            raise ValueError('cubic contour has no on-curve point')
        # A closed cubic contour may start on a control point.
        pts = pts[start:]+pts[:start]+[pts[start]]
        p0 = pts[0]
        box = (p0[0],p0[1],p0[0],p0[1])
        controls = []
        for p in pts[1:]:
            if not p[2]:
                controls.append(p)
                continue
            if not controls:
                xb = (min(p0[0],p[0]),max(p0[0],p[0]))
                yb = (min(p0[1],p[1]),max(p0[1],p[1]))
            elif len(controls) == 2:
                p1,p2 = controls
                xb = _cubic_axis_bounds(p0[0],p1[0],p2[0],p[0])
                yb = _cubic_axis_bounds(p0[1],p1[1],p2[1],p[1])
            else:
                raise ValueError('malformed cubic segment: expected zero or two off-curve points')
            box = (min(box[0],xb[0]),min(box[1],yb[0]),max(box[2],xb[1]),max(box[3],yb[1]))
            p0, controls = p, []
        result = box if result is None else (min(result[0],box[0]),min(result[1],box[1]),max(result[2],box[2]),max(result[3],box[3]))
    return result


def validate_layer(layer, expected):
    if not len(layer):
        raise ValueError('empty stroke output')
    for contour in layer:
        if not contour.closed or not len(contour):
            raise ValueError('open or empty output contour')
        if any(not math.isfinite(v) for p in contour for v in (p.x,p.y)):
            raise ValueError('nonfinite outline point')
    actual = layer_bounds(layer)
    err, outward, inward = errors(actual, expected)
    return actual, err, outward, inward


def build_layer(ff, strokes, *, tolerance=2., trace=False, **options):
    """One candidate, each stroke independently expanded and checked.
    An error rejects the whole candidate. No partial geometry is committed.
    """
    combined = ff.layer(False)
    records = []
    for stroke in strokes:
        if not stroke.drawable:
            records.append({'stroke':stroke.id,'status':'SKIP_MOVE_ONLY'})
            continue
        if trace:
            print('    STROKE', stroke.id, flush=True)
        try:
            layer = stroke_layer(ff, stroke, **options)
            actual, err, outward, inward = validate_layer(layer, stroke.expected)
            records.append({'stroke':stroke.id,'status':'OK' if err<=tolerance else 'CHECK',
                            'bounds':actual if actual is not None and all(map(math.isfinite,actual)) else None,
                            'error':err if math.isfinite(err) else None,
                            'expected_bounds':stroke.expected, 'bounds_kind':'curve-extrema',
                            'outward_error':outward if math.isfinite(outward) else None,
                            'inward_error':inward if math.isfinite(inward) else None,
                            'contours':len(layer),'points':sum(len(c) for c in layer)})
            if err > tolerance:
                raise ValueError(f'local bounds error={err:.3f} bounds={actual}')
            for contour in layer:
                combined += contour.dup()
        except Exception as e:
            ex = RuntimeError(f'{stroke.id}: {e}')
            ex.stroke_records = records + [{'stroke':stroke.id,'status':'ERROR','error':str(e)}]
            raise ex from e
    if not len(combined):
        raise ValueError('no drawable output')
    return combined, records
