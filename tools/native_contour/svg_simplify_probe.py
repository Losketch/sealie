#!/usr/bin/env python3
"""Sealie: isolate built-in SVG stroke simplification from post-import simplify.
Place at the toolkit root beside svg_to_ttf.py. Requires tools/sealie_bounds.py.
Build with FontForge; audit with normal Python and tools/audit_fill.py.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))

CODEPOINTS = (0x3D37F, 0x3D7F2, 0x3D86E, 0x3D66E)
FLAGS = ('forcelines', 'mergelines', 'smoothcurves', 'setstarttoextremum', 'ignoreextrema')
# name, built-in simplify, post API, error, flags
MODES = (
    ('00-builtin', True, None, None, ()),
    ('01-raw', False, None, None, ()),
    ('02-equivalent-glyph', False, 'glyph', 1.0, FLAGS),
    ('03-equivalent-layer', False, 'layer', 1.0, FLAGS),
    ('04-keep-extrema', False, 'glyph', 1.0, tuple(f for f in FLAGS if f != 'ignoreextrema')),
    ('05-no-force-lines', False, 'glyph', 1.0, tuple(f for f in FLAGS if f != 'forcelines')),
    ('06-gentle', False, 'glyph', .5, ('mergelines', 'smoothcurves')),
    ('07-cleanup', False, 'glyph', 0., ('cleanup',)),
)


def snapshot(glyph):
    layer = glyph.foreground
    return dict(contours=len(layer), points=sum(len(c) for c in layer),
                quadratic=bool(layer.is_quadratic), bounds=tuple(glyph.boundingBox()) if len(layer) else None)


def stage_fields(prefix, state, expected, errors):
    err, outward, inward = errors(state['bounds'], expected)
    return {prefix+'_'+k: v for k,v in state.items()} | {
        prefix+'_bounds_error': err, prefix+'_outward_error': outward,
        prefix+'_inward_error': inward}


def write_csv(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', encoding='utf-8-sig', newline='') as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)


def build(args):
    import fontforge
    from svg_to_ttf import configure_font
    from sealie_bounds import selected_sources, read_reference, errors, ADVANCE
    sources, _ = selected_sources(args.svg_dir, 0, args.codepoint or CODEPOINTS)
    refs = [(cp,p,*read_reference(cp,p,row)) for cp,p,row in sources]
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    config = dict(accuracy=1.0, tangent_bounds=.1, linefixup=.005, linelenmax=0,
                  codepoints=[cp for cp,_,_,_ in refs],
                  sources={f'U+{cp:05X}': digest for cp,_,_,digest in refs},
                  modes=[dict(name=m[0], builtin_simplify=m[1], post_api=m[2], error=m[3], flags=m[4]) for m in MODES])
    (out/'config.json').write_text(json.dumps(config, indent=2)+'\n', encoding='utf-8')
    rows, failed = [], False
    for mode, builtin, api, err, flags in MODES:
        font = fontforge.font()
        mode_rows = []
        try:
            configure_font(font, 'Sealie Probe '+mode)
            # Unique names prevent Windows font preview/cache collisions.
            for cp, path, expected, digest in refs:
                row = dict(mode=mode, glyph=f'U+{cp:05X}', svg_sha256=digest,
                           accuracy=1.0, builtin_simplify=builtin, post_api=api or '',
                           post_error=err, post_flags=';'.join(flags), expected_bounds=expected)
                mode_rows.append(row)
                print(f'BEGIN {mode} {row["glyph"]}', flush=True)
                try:
                    glyph = font.createChar(cp)
                    start = time.perf_counter()
                    glyph.importOutlines(str(path), accuracy=1.0, simplify=builtin)
                    row['import_s'] = time.perf_counter()-start
                    before = snapshot(glyph)
                    row.update(stage_fields('before', before, expected, errors))
                    if not before['contours']:
                        raise ValueError('Empty imported layer')
                    start = time.perf_counter()
                    if api == 'glyph':
                        glyph.simplify(err, flags, .1, .005, 0)
                    elif api == 'layer':
                        layer = glyph.foreground
                        layer.simplify(err, flags, .1, .005, 0)
                        glyph.setLayer(layer, 1)
                    row['post_s'] = time.perf_counter()-start
                    after = snapshot(glyph)
                    row.update(stage_fields('after', after, expected, errors))
                    if not after['contours'] or not all(math.isfinite(x) for x in after['bounds']):
                        raise ValueError('Empty or nonfinite final layer')
                    glyph.width = ADVANCE
                    row['status'] = 'OK'
                    print(f'  points {before["points"]} -> {after["points"]}; bounds {after["bounds"]}', flush=True)
                except Exception as exc:
                    row.update(status='ERROR', error=repr(exc)); failed = True
                    print('  ERROR:', exc, flush=True)
            if all(r.get('status') == 'OK' for r in mode_rows):
                try:
                    font.generate(str(out/(mode+'.ttf')))
                    print('Saved:', out/(mode+'.ttf'), flush=True)
                except Exception as exc:
                    failed = True
                    for row in mode_rows:
                        row.update(status='GENERATE_ERROR', error=repr(exc))
            else:
                print('Skipping incomplete mode:', mode, flush=True)
        finally:
            font.close()
            rows.extend(mode_rows)
            write_csv(out/'probe.csv', rows)
    return 1 if failed else 0


def audit(args):
    from fontTools.ttLib import TTFont
    from fontTools.pens.boundsPen import BoundsPen
    from sealie_bounds import selected_sources, read_reference, errors
    from audit_fill import compare
    out = args.output_dir
    config = json.loads((out/'config.json').read_text(encoding='utf-8'))
    sources, _ = selected_sources(args.svg_dir, 0, config['codepoints'])
    refs = []
    for cp,p,m in sources:
        expected,digest = read_reference(cp,p,m)
        if config['sources'][f'U+{cp:05X}'] != digest:
            raise ValueError(f'SVG changed since probe: {p}')
        refs.append((cp,p,expected,digest))
    rows = []
    for mode in config['modes']:
        name = mode['name']; path = out/(name+'.ttf')
        if not path.exists():
            for cp,_,_,_ in refs:
                rows.append(dict(mode=name, glyph=f'U+{cp:05X}', status='MISSING_FONT'))
            continue
        with TTFont(path) as font:
            if font['head'].unitsPerEm != 1024 or 'glyf' not in font:
                raise ValueError(f'Expected 1024 UPM TTF: {path}')
            cmap, gs = font.getBestCmap(), font.getGlyphSet()
            for cp,svg,expected,digest in refs:
                row = dict(mode=name, glyph=f'U+{cp:05X}', svg_sha256=digest, scale=args.scale, margin=args.margin)
                rows.append(row)
                try:
                    gn = cmap[cp]; gl = font['glyf'][gn]
                    coords, ends, _ = gl.getCoordinates(font['glyf'])
                    pen = BoundsPen(gs); gs[gn].draw(pen)
                    error, outward, inward = errors(pen.bounds, expected)
                    row.update(ttf_points=len(coords), ttf_contours=len(ends), bounds=pen.bounds,
                               bounds_error=error, outward_error=outward, inward_error=inward)
                    row.update(compare(svg.read_bytes(), gs, gn, expected, args.scale, args.margin))
                    row['deep_area'] = row['deep_extra_area']+row['deep_missing_area']
                    # Numeric screening only; do not claim topology pass or choose a winner.
                    row['status'] = 'MEASURED'
                    print(f'{name:24} {row["glyph"]} points={len(coords):4} deep={row["deep_area"]:10.2f} raw={row["raw_difference_pct"]:8.3f}% bounds={error:.3f}', flush=True)
                except Exception as exc:
                    row.update(status='ERROR', error=repr(exc))
                    print(name,row['glyph'],exc,flush=True)
    write_csv(out/'fill-comparison.csv', rows)
    print('Report:',out/'fill-comparison.csv')
    return int(any(r['status']!='MEASURED' for r in rows))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('svg_dir', type=Path)
    p.add_argument('output_dir', type=Path)
    p.add_argument('--audit', action='store_true')
    p.add_argument('--codepoint', action='append', type=lambda s:int(s.upper().removeprefix('U+').removeprefix('0X'),16), default=[])
    p.add_argument('--scale', type=int, choices=(1,2,3,4), default=3)
    p.add_argument('--margin', type=float, default=3.)
    a=p.parse_args()
    if not math.isfinite(a.margin) or a.margin<0:
        p.error('margin must be finite and nonnegative')
    if a.audit and a.codepoint:
        p.error('audit uses the codepoints recorded in config.json')
    return audit(a) if a.audit else build(a)


if __name__=='__main__':
    raise SystemExit(main())
