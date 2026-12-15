#!/usr/bin/env python3
"""Raster fill screening for static Sealie TTFs (seal-centerline-1, 800/224).
Place beside tools/audit_font.py in toolkit v1.3.0. Does not modify fonts or SVGs.
Requires fonttools, numpy, scipy, and pycairo (or cairocffi with Cairo installed).
"""
import argparse
import csv
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

try:
    import cairo
except ImportError:
    import cairocffi as cairo
import numpy as np
from scipy.ndimage import distance_transform_edt
from fontTools.ttLib import TTFont
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from sealie_bounds import (UPM, ASCENT, SVG_BASELINE, GROUP, codepoint, parse_path,
                           selected_sources, read_reference)


from weight_profiles import PROFILES, profile


class CairoPen(BasePen):
    def __init__(self, glyphset, ctx):
        super().__init__(glyphset)
        self.ctx = ctx

    def _moveTo(self, p): self.ctx.move_to(*p)
    def _lineTo(self, p): self.ctx.line_to(*p)
    def _curveToOne(self, a, b, c): self.ctx.curve_to(*a, *b, *c)
    def _qCurveToOne(self, a, b):
        p = self._getCurrentPoint()
        c1 = tuple(x + (y-x)*2/3 for x, y in zip(p, a))
        c2 = tuple(x + (y-x)*2/3 for x, y in zip(b, a))
        self._curveToOne(c1, c2, b)
    def _closePath(self): self.ctx.close_path()
    def _endPath(self): self.ctx.new_sub_path()


def canvas(bounds, scale):
    x0, y0, x1, y1 = bounds
    w, h = (x1-x0)*scale, (y1-y0)*scale
    surf = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    ctx = cairo.Context(surf)
    ctx.scale(scale, -scale)
    ctx.translate(-x0, -y1)
    ctx.set_antialias(cairo.ANTIALIAS_NONE)
    ctx.set_source_rgba(1, 1, 1, 1)
    ctx.set_fill_rule(cairo.FILL_RULE_WINDING)
    ctx.set_tolerance(0.05)
    return surf, ctx


def mask(surf):
    surf.flush()
    return np.frombuffer(surf.get_data(), np.uint8).reshape(
        surf.get_height(), surf.get_stride())[:, :surf.get_width()].copy() > 127


def compare(svg_data, gs, name, reference, scale=1, margin=3, stroke_width=30.0):
    pen = BoundsPen(gs)
    gs[name].draw(pen)
    if pen.bounds is None or not all(math.isfinite(v) for v in pen.bounds):
        raise ValueError('Empty or nonfinite font outline')
    a, b = reference, pen.bounds
    pad = math.ceil(margin)+3
    bounds = (math.floor(min(a[0], b[0]))-pad, math.floor(min(a[1], b[1]))-pad,
              math.ceil(max(a[2], b[2]))+pad, math.ceil(max(a[3], b[3]))+pad)
    w, h = (bounds[2]-bounds[0])*scale, (bounds[3]-bounds[1])*scale
    if w*h > 25_000_000:
        raise ValueError('Raster extent too large; run bounds audit first')
    surface, ctx = canvas(bounds, scale)
    ctx.set_line_width(stroke_width)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    for node in ET.fromstring(svg_data)[0]:
        points, _, closed = parse_path(node.get('d'))
        if len(points) < 2 and not closed:
            continue
        ctx.move_to(points[0][0], points[0][1]+ASCENT-SVG_BASELINE)
        for x, y in points[1:]:
            ctx.line_to(x, y+ASCENT-SVG_BASELINE)
        if closed:
            ctx.close_path()
        # Each SVG path is painted separately; union, not XOR.
        ctx.stroke()
    ref = mask(surface)
    surface, ctx = canvas(bounds, scale)
    gs[name].draw(CairoPen(gs, ctx))
    ctx.fill()
    actual = mask(surface)
    extra, missing = actual & ~ref, ref & ~actual
    # Ignore changes in a reference-boundary band. EDT measures pixel-centre
    # distances; rasterization is a screen, not an exact topology proof.
    deep_extra = int(np.count_nonzero(extra & (distance_transform_edt(~ref) > margin*scale))) if extra.any() else 0
    deep_missing = int(np.count_nonzero(missing & (distance_transform_edt(ref) > margin*scale))) if missing.any() else 0
    count = int(ref.sum())
    if count == 0:
        raise ValueError('Empty reference raster')
    unit = scale*scale
    return dict(reference_area=count/unit, extra_area=int(extra.sum())/unit,
                missing_area=int(missing.sum())/unit,
                raw_difference_pct=100*(int(extra.sum())+int(missing.sum()))/count,
                deep_extra_area=deep_extra/unit, deep_missing_area=deep_missing/unit,
                deep_difference_pct=100*(deep_extra+deep_missing)/count)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('svg_dir', type=Path)
    p.add_argument('font', type=Path)
    p.add_argument('--limit', type=int, default=0)
    p.add_argument('--codepoint', type=codepoint, action='append', default=[])
    p.add_argument('--weight',type=int,choices=tuple(PROFILES),help='Defaults to font OS/2 weight class')
    p.add_argument('--scale', type=int, choices=(1,2,3,4), default=1)
    p.add_argument('--margin', type=float, default=3.0)
    p.add_argument('--min-deep-area', type=float, default=4.0,
                   help='CHECK if total deep difference area >= this many square font units')
    p.add_argument('--report', type=Path)
    a = p.parse_args()
    if not math.isfinite(a.margin) or a.margin < 0 or not math.isfinite(a.min_deep_area) or a.min_deep_area <= 0:
        p.error('margin must be nonnegative and min-deep-area must be positive')
    sources, _ = selected_sources(a.svg_dir, a.limit, a.codepoint)
    if not sources:
        p.error('No selected source SVGs')
    report = a.report or Path(str(a.font)+'.fill.csv')
    report.parent.mkdir(parents=True, exist_ok=True)
    fields = ['glyph','file','glyph_name','svg_sha256','reference_area','extra_area','missing_area',
              'raw_difference_pct','deep_extra_area','deep_missing_area','deep_difference_pct','status','error']
    flagged = []
    with TTFont(a.font) as font, report.open('w', newline='', encoding='utf-8-sig') as fp:
        if font['head'].unitsPerEm != UPM or 'glyf' not in font:
            p.error('Expected static TrueType font with 1024 UPM')
        weight=font['OS/2'].usWeightClass if a.weight is None else a.weight
        if 'fvar' in font or weight not in PROFILES or font['OS/2'].usWeightClass != weight:
            p.error('Expected matching static weight profile')
        width=profile(weight)[1]
        cmap, gs = font.getBestCmap() or {}, font.getGlyphSet()
        wr = csv.DictWriter(fp, fieldnames=fields); wr.writeheader()
        for i, (cp, path, manifest) in enumerate(sources, 1):
            row = dict(glyph=f'U+{cp:05X}', file=path.name, glyph_name=cmap.get(cp), status='OK')
            try:
                ref, digest = read_reference(cp, path, manifest,width)
                row['svg_sha256'] = digest
                if cp not in cmap:
                    raise ValueError('Missing cmap entry')
                row.update(compare(path.read_bytes(), gs, cmap[cp], ref, a.scale, a.margin,width))
                if row['deep_extra_area'] + row['deep_missing_area'] >= a.min_deep_area:
                    row['status'] = 'CHECK'
            except Exception as e:
                row.update(status='ERROR', error=str(e))
            if row['status'] != 'OK':
                flagged.append(row['glyph'])
                print(row['glyph'], row['status'], 'deep area:', row.get('deep_extra_area'), row.get('deep_missing_area'), row.get('error',''), flush=True)
            wr.writerow(row)
            if i % 100 == 0 or i == len(sources):
                fp.flush(); print(f'{i}/{len(sources)}; flagged={len(flagged)}', flush=True)
    summary = dict(font=str(a.font), weight=weight, pen_width=width, scale=a.scale, margin=a.margin, min_deep_area=a.min_deep_area,
                   scope='raster fill screening, not exact topology proof', checked=len(sources),
                   flagged=flagged, passed=not flagged)
    Path(str(report)+'.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('Report:', report)
    return 2 if flagged else 0


if __name__ == '__main__':
    raise SystemExit(main())
