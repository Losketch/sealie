#!/usr/bin/env python3
"""Diagnose Sealie SVG stroke spikes without changing source SVGs.
Run with fontforge -script svg_spike_probe.py INPUT_DIR OUTPUT_DIR.
Uses FontForge's original test metrics (1024 UPM, 800/224).
"""
import argparse
import copy
import csv
import math
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

NS = '{http://www.w3.org/2000/svg}'
ET.register_namespace('', NS[1:-1])
CASES = {'U3D1BE.svg': 'stroke-12', 'U3D14C.svg': 'stroke-18'}
NUMBER = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
POINT = re.compile(rf'([ML])\s*({NUMBER})[\s,]+({NUMBER})')


def parse_path(d):
    d = d.strip()
    closed = d.endswith('Z')
    body = d[:-1] if closed else d
    matches = list(POINT.finditer(body))
    if (not matches or matches[0][1] != 'M' or any(m[1] != 'L' for m in matches[1:])
            or POINT.sub('', body).strip()):
        raise ValueError(f'Unsupported path: {d[:80]}')
    points = [(m[2], m[3]) for m in matches]
    if not all(math.isfinite(float(v)) for p in points for v in p):
        raise ValueError('Non-finite coordinates')
    return points, closed


def serialize(points, closed):
    return ' '.join(('M' if i == 0 else 'L') + ' ' + ' '.join(p)
                    for i, p in enumerate(points)) + (' Z' if closed else '')


def variant(root, stroke_id, isolated, change):
    root = copy.deepcopy(root)
    group = root.find(NS + 'g')
    if group is None or any(n.tag != NS+'path' for n in group):
        raise ValueError('Expected canonical Sealie centerline group')
    targets = [n for n in group if n.get('id') == stroke_id]
    if len(targets) != 1:
        raise ValueError(f'Expected exactly one {stroke_id}')
    target = targets[0]
    pts, closed = parse_path(target.attrib['d'])
    if change == 'reverse':
        pts = [pts[0]] + pts[:0:-1] if closed else pts[::-1]
    elif change == 'rotate':
        if not closed:
            raise ValueError('Rotate requires explicit Z')
        k = len(pts)//2
        pts = pts[k:] + pts[:k]
    elif change != 'original':
        raise ValueError(change)
    if change != 'original':
        target.set('d', serialize(pts, closed))
    if isolated:
        for n in list(group):
            if n is not target:
                group.remove(n)
    return root


def expected_bounds(root):
    group = root.find(NS + 'g')
    if (root.get('viewBox') != '0 0 1024 1024' or
            group.get('transform') != 'matrix(1 0 0 -1 0 832)' or
            group.get('stroke-linecap') != 'round' or group.get('stroke-linejoin') != 'round' or
            group.get('fill') != 'none' or any(set(n.attrib)-{'id','d'} for n in group)):
        raise ValueError('Unexpected SVG geometry/style; expected canonical Sealie format')
    radius = float(group.get('stroke-width'))/2
    pts = [(float(x), float(y)-32) for n in group for x,y in parse_path(n.attrib['d'])[0]]
    return (min(x for x,y in pts)-radius, min(y for x,y in pts)-radius,
            max(x for x,y in pts)+radius, max(y for x,y in pts)+radius)


def excursion(b, ref):
    return max(0, ref[0]-b[0], ref[1]-b[1], b[2]-ref[2], b[3]-ref[3])


def main():
    import fontforge
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('input', type=Path)
    ap.add_argument('output', type=Path)
    args = ap.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    fields = ['glyph','stroke','scope','variant','accuracy','simplify','seconds','contours','points',
              'xmin','ymin','xmax','ymax','expected_xmin','expected_ymin','expected_xmax','expected_ymax',
              'outward_error','status','ttf','error']
    with (args.output/'probe.csv').open('w', newline='', encoding='utf-8-sig') as report:
        writer = csv.DictWriter(report, fieldnames=fields)
        writer.writeheader()
        for filename, stroke_id in CASES.items():
            source = ET.parse(args.input/filename).getroot()
            target = next(n for n in source.find(NS+'g') if n.get('id') == stroke_id)
            _, closed = parse_path(target.attrib['d'])
            cp = int(filename[1:-4],16)
            tests = [('default', 'original', .25, True), ('accuracy-010','original',.1,True),
                     ('accuracy-050','original',.5,True), ('accuracy-100','original',1.,True),
                     ('no-simplify','original',.25,False), ('reverse','reverse',.25,True)]
            if closed:
                tests.append(('rotate-seam','rotate',.25,True))
            for isolated in (True, False):
                scope = 'stroke' if isolated else 'whole'
                for label, change, accuracy, simplify in tests:
                    name = f'{filename[:-4]}-{scope}-{label}'
                    root = variant(source, stroke_id, isolated, change)
                    ref = expected_bounds(root)
                    svg_path = args.output/(name+'.svg')
                    ttf_path = args.output/(name+'.ttf')
                    ET.ElementTree(root).write(svg_path, encoding='utf-8', xml_declaration=True)
                    row = dict(glyph=f'U+{cp:X}', stroke=stroke_id, scope=scope, variant=label,
                               accuracy=accuracy, simplify=simplify, **dict(zip(('expected_xmin','expected_ymin','expected_xmax','expected_ymax'),ref)))
                    font = fontforge.font()
                    try:
                        font.encoding = 'UnicodeFull'
                        font.em = 1024
                        font.ascent = 800
                        font.descent = 224
                        glyph = font.createChar(cp)
                        print(f'BEGIN {name}', flush=True)
                        start = time.perf_counter()
                        glyph.importOutlines(str(svg_path), accuracy=accuracy, simplify=simplify)
                        row['seconds'] = time.perf_counter()-start
                        layer = glyph.foreground
                        b = glyph.boundingBox()
                        row.update(zip(('xmin','ymin','xmax','ymax'),b))
                        row['contours'] = len(layer)
                        row['points'] = sum(len(c) for c in layer)
                        row['outward_error'] = excursion(b,ref)
                        row['status'] = 'CHECK' if not len(layer) or row['outward_error'] > 2 else 'BOUNDS_OK'
                        print(f'  {row["status"]} {tuple(round(v,3) for v in b)} '
                              f'outside={row["outward_error"]:.3f}', flush=True)
                        glyph.width = 1024
                        font.generate(str(ttf_path))
                        row['ttf'] = ttf_path.name
                    except Exception as e:
                        row['status'] = 'ERROR'
                        row['error'] = repr(e)
                        print(f'  ERROR {e}', flush=True)
                    finally:
                        font.close()
                        writer.writerow(row)
                        report.flush()
    print('Report:', args.output/'probe.csv')


def audit(output):
    from fontTools.ttLib import TTFont
    from fontTools.pens.boundsPen import BoundsPen
    with (output/'probe.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    fields = ['glyph','scope','variant','outward_error_before_generate','outward_error_after_generate',
              'actual_bounds','stored_glyf_bounds','status','ttf']
    with (output/'post-generate.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        for row in rows:
            if not row['ttf']:
                continue
            with TTFont(output/row['ttf']) as font:
                name = font.getBestCmap()[int(row['glyph'][2:],16)]
                gs = font.getGlyphSet()
                pen = BoundsPen(gs)
                gs[name].draw(pen)
                ref = tuple(float(row['expected_'+k]) for k in ('xmin','ymin','xmax','ymax'))
                g = font['glyf'][name]
                bbox = tuple(getattr(g,k,None) for k in ('xMin','yMin','xMax','yMax'))
                after = excursion(pen.bounds,ref) if pen.bounds else None
                result = dict(glyph=row['glyph'],scope=row['scope'],variant=row['variant'],
                              outward_error_before_generate=row['outward_error'],
                              outward_error_after_generate=after,actual_bounds=pen.bounds,
                              stored_glyf_bounds=bbox,status='CHECK' if after is None or after>2 else 'BOUNDS_OK',
                              ttf=row['ttf'])
                writer.writerow(result)
                print(row['ttf'],result['status'], 'before=',row['outward_error'], 'after=',after)
    print('Report:',output/'post-generate.csv')


if __name__ == '__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--audit':
        audit(Path(sys.argv[2]))
    else:
        main()
