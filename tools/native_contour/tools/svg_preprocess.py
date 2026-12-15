#!/usr/bin/env python3
"""Deterministic, non-destructive RDP preprocessing for seal-centerline-1 SVGs."""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

NS = '{http://www.w3.org/2000/svg}'
ET.register_namespace('', NS[1:-1])
GROUP = {'transform': 'matrix(1 0 0 -1 0 832)', 'fill': 'none',
         'stroke': '#000', 'stroke-width': '30', 'stroke-linecap': 'round',
         'stroke-linejoin': 'round'}
ROOT_KEYS = {'viewBox', 'data-codepoint', 'data-advance', 'data-schema'}
NUMBER = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
TOKEN = re.compile(r'[MLZ]|' + NUMBER)
VERSION = '1.1.0'


def sha(data):
    # Matches Sealie's SVG digest across Git newline conversions.
    return hashlib.sha256(data.replace(b'\r\n', b'\n').replace(b'\r', b'\n')).hexdigest()


def codepoint(value):
    m = re.fullmatch(r'U\+?([0-9A-Fa-f]+)', value)
    if not m:
        raise ValueError(f'Invalid codepoint: {value}')
    cp = int(m[1], 16)
    if not 0 <= cp <= 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
        raise ValueError(f'Invalid Unicode scalar: {value}')
    return cp


def parse_path(d):
    tokens = TOKEN.findall(d)
    if TOKEN.sub('', d).strip(' ,\t\r\n') or not tokens or tokens[0] != 'M':
        raise ValueError('Expected explicit absolute M/L/Z commands')
    points, lexemes = [], []
    i = 0
    closed = False
    while i < len(tokens):
        cmd = tokens[i]
        i += 1
        if cmd == 'Z' and i == len(tokens) and points:
            closed = True
            break
        if cmd != ('M' if not points else 'L') or i + 1 >= len(tokens):
            raise ValueError('Expected one explicit M/L subpath and optional terminal Z')
        x, y = tokens[i:i+2]
        p = (float(x), float(y))
        if not all(math.isfinite(v) and abs(v) <= 1e9 for v in p):
            raise ValueError('Nonfinite or out-of-range coordinate')
        points.append(p)
        lexemes.append((x, y))
        i += 2
    return points, lexemes, closed


def distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    denom = dx*dx + dy*dy
    if denom == 0:
        return math.hypot(p[0]-a[0], p[1]-a[1])
    t = max(0.0, min(1.0, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/denom))
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)


def rdp_indices(points, tolerance, protected=()):
    """Return retained source indices; iterative, deterministic tie-breaking."""
    if len(points) < 2:
        return list(range(len(points)))
    keep = {0, len(points)-1, *protected}
    # For an explicitly repeated start, avoid treating the whole loop as a
    # zero-length chord. Preserve a deterministic opposite anchor.
    if points[0] == points[-1] and len(points) > 2:
        farthest = max(range(1, len(points)-1), key=lambda i: distance(points[i], points[0], points[0]))
        keep.add(farthest)
    anchors = sorted(keep)
    stack = list(zip(anchors, anchors[1:]))
    while stack:
        lo, hi = stack.pop()
        if hi <= lo+1:
            continue
        idx = max(range(lo+1, hi), key=lambda i: distance(points[i], points[lo], points[hi]))
        if distance(points[idx], points[lo], points[hi]) > tolerance:
            keep.add(idx)
            stack.extend(((lo, idx), (idx, hi)))
    return sorted(keep)


def span_error(points, indices):
    return max((distance(points[i], points[a], points[b])
                for a, b in zip(indices, indices[1:])
                for i in range(a+1, b)), default=0.0)


def simplify(points, tolerance, protected=(), closed=False):
    if len(points) <= 2:
        return list(range(len(points))), 0.0, 'short-path'
    idx = rdp_indices(points, tolerance, protected)
    candidate = [points[i] for i in idx]
    # Do not collapse any drawable path or a nondegenerate closed loop.
    if len(set(candidate)) < min(2, len(set(points))):
        return list(range(len(points))), 0.0, 'collapse-fallback'
    if (closed or points[0] == points[-1]) and len(set(candidate)) < min(3, len(set(points))):
        return list(range(len(points))), 0.0, 'loop-fallback'
    err = span_error(points, idx)
    if err > tolerance + 1e-9:
        raise ValueError('RDP error exceeds tolerance')
    return idx, err, 'simplified' if len(idx) < len(points) else 'unchanged'


def nondegenerate_loop(points):
    """Require at least three distinct, noncollinear vertices.

    This is a conservative degeneracy screen, not a simplicity/topology test.
    A self-intersecting loop may have zero signed area and still be drawable.
    """
    if len(set(points)) < 3:
        return False
    a = points[0]
    b = next(p for p in points if p != a)
    dx, dy = b[0] - a[0], b[1] - a[1]
    return any(dx * (p[1] - a[1]) - dy * (p[0] - a[0]) != 0
               for p in points)


def preprocess(data, cp, tolerance, protect_shared=True, normalize_closed_paths=True):
    root = ET.fromstring(data)
    if root.tag != NS+'svg' or set(root.attrib) != ROOT_KEYS:
        raise ValueError('Unsupported root SVG structure')
    if (root.get('viewBox'), root.get('data-advance'), root.get('data-schema')) != ('0 0 1024 1024', '1024', 'seal-centerline-1') or codepoint(root.get('data-codepoint')) != cp:
        raise ValueError('SVG schema, metrics or codepoint mismatch')
    groups = list(root)
    if len(groups) != 1 or groups[0].tag != NS+'g' or groups[0].attrib != GROUP:
        raise ValueError('Unsupported group/stroke/transform')
    group = groups[0]
    parsed = []
    ids = set()
    frequency = collections.Counter()
    for path in group:
        if path.tag != NS+'path' or set(path.attrib) != {'id', 'd'} or list(path):
            raise ValueError('Expected plain path with id and d')
        pid = path.get('id')
        if not pid or pid in ids:
            raise ValueError('Missing or duplicate path id')
        ids.add(pid)
        pts, lex, closed = parse_path(path.get('d'))
        parsed.append((path, pts, lex, closed))
        frequency.update(set(pts))
    if not parsed:
        raise ValueError('Empty glyph')
    stats = []
    for path, pts, lex, closed in parsed:
        protected = [i for i, p in enumerate(pts) if frequency[p] > 1] if protect_shared else []
        idx, err, status = simplify(pts, tolerance, protected, closed)
        # Simplify with the original v1.0.0 anchors first. Only then replace
        # the final explicit return edge with the identical Z closing edge.
        # Keep the source seam vertex even when shared with another path.
        endpoint_coincident = len(pts) > 1 and pts[0] == pts[-1]
        implicit = not closed and endpoint_coincident
        retained = [pts[i] for i in idx]
        normalize = False
        if not implicit:
            closure_status = 'already-explicit' if closed else 'open'
        elif not normalize_closed_paths:
            closure_status = 'disabled'
        elif not nondegenerate_loop(pts) or not nondegenerate_loop(retained):
            closure_status = 'skipped-degenerate'
        elif len(retained) > 2 and retained[-2] == retained[0]:
            # Avoid a zero-length final closing edge when a repeated seam
            # survives RDP (e.g. a protected repeated vertex).
            closure_status = 'skipped-degenerate'
        else:
            normalize = True
            closure_status = 'normalized'
        output_idx = idx[:-1] if normalize else idx
        output_closed = closed or normalize
        if status == 'simplified' or normalize:
            d = ' '.join(('M' if k == 0 else 'L')+' '+lex[i][0]+' '+lex[i][1] for k, i in enumerate(output_idx))
            path.set('d', d + (' Z' if output_closed else ''))
        stats.append({'path_id': path.get('id'), 'points_before': len(pts),
                      'points_after': len(output_idx),
                      'max_span_error': err, 'status': status, 'svg_closed': closed,
                      'endpoint_coincident': endpoint_coincident,
                      'protected_shared_vertices': len(protected),
                      'points_after_rdp': len(idx),
                      'svg_closed_after': output_closed,
                      'closure_status': closure_status,
                      'closure_normalized': normalize,
                      'changed': status == 'simplified' or normalize})
    changed = any(s['changed'] for s in stats)
    if not changed:
        return data, stats
    ET.indent(root, space='  ')
    return ET.tostring(root, encoding='utf-8', short_empty_elements=True)+b'\n', stats


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def discover(src):
    files = {}
    for path in src.iterdir():
        if path.is_file() and path.suffix.lower() == '.svg':
            cp = codepoint(path.stem)
            if path.name != f'U{cp:05X}.svg' or cp in files:
                raise ValueError(f'Noncanonical or duplicate SVG filename: {path.name}')
            files[cp] = path
    if not files:
        raise ValueError('No canonical SVG files found')
    manifest_path = src/'manifest.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_bytes())
        entries = manifest['glyphs']
        cps = [codepoint(row['codepoint']) for row in entries]
        if cps != sorted(set(cps)) or set(cps) != set(files):
            raise ValueError('Source manifest and SVG filenames do not match')
        rows = dict(zip(cps, entries))
    else:
        manifest = {'schema_version': 1, 'format': 'seal-centerline-1', 'units_per_em': 1024,
                    'advance': 1024, 'baseline': 832, 'pen_width': 30}
        rows = {}
    return files, manifest, rows, manifest_path


def run(src, dst, tolerance=0.4, limit=0, protect_shared=True, normalize_closed_paths=True):
    start = time.perf_counter()
    src, dst = Path(src).resolve(), Path(dst).resolve()
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('Tolerance must be finite and positive')
    if limit < 0:
        raise ValueError('Limit must be nonnegative')
    if not src.is_dir():
        raise ValueError(f'Input directory does not exist: {src}')
    if src == dst or src in dst.parents or dst in src.parents:
        raise ValueError('Input and output must be disjoint directories')
    if dst.exists():
        raise ValueError(f'Output already exists; use a new directory: {dst}')
    files, manifest, source_rows, manifest_path = discover(src)
    selected = sorted(files)[:limit or None]
    dst.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.'+dst.name+'-', dir=dst.parent))
    glyph_rows, path_rows, derived = [], [], []
    try:
        for n, cp in enumerate(selected, 1):
            t0 = time.perf_counter()
            path = files[cp]
            data = path.read_bytes()
            source_sha = sha(data)
            if source_rows and source_rows[cp].get('svg_sha256') != source_sha:
                raise ValueError(f'Source manifest hash mismatch: {path.name}')
            try:
                output, stats = preprocess(data, cp, tolerance, protect_shared, normalize_closed_paths)
            except Exception as exc:
                raise ValueError(f'{path.name}: {exc}') from exc
            output_sha = sha(output)
            (stage/path.name).write_bytes(output)
            before = sum(s['points_before'] for s in stats)
            after = sum(s['points_after'] for s in stats)
            label = f'U+{cp:05X}'
            glyph_rows.append({'codepoint': label, 'file': path.name, 'paths': len(stats),
                               'points_before': before, 'points_after': after, 'points_removed': before-after,
                               'reduction_pct': 100*(before-after)/before,
                               'max_span_error': max(s['max_span_error'] for s in stats),
                               'changed_paths': sum(s['changed'] for s in stats),
                               'fallback_paths': sum(s['status'].endswith('-fallback') for s in stats),
                               'bytes_before': len(data), 'bytes_after': len(output),
                               'source_svg_sha256': source_sha, 'output_svg_sha256': output_sha,
                               'elapsed_s': time.perf_counter()-t0,
                               'points_after_rdp': sum(s['points_after_rdp'] for s in stats),
                               'rdp_changed_paths': sum(s['status']=='simplified' for s in stats),
                               'implicit_closed_paths': sum(s['endpoint_coincident'] and not s['svg_closed'] for s in stats),
                               'normalized_paths': sum(s['closure_normalized'] for s in stats),
                               'skipped_degenerate_paths': sum(s['closure_status']=='skipped-degenerate' for s in stats)})
            path_rows.extend({'codepoint': label, **s} for s in stats)
            # Keep authoring hashes as upstream provenance, not hashes of the derived geometry.
            derived.append({**source_rows.get(cp, {'codepoint': label}), 'svg_sha256': output_sha})
            if n % 250 == 0 or n == len(selected):
                print(f'[{n}/{len(selected)}] {path.name}', flush=True)
        before = sum(r['points_before'] for r in glyph_rows)
        after = sum(r['points_after'] for r in glyph_rows)
        changed = sum(r['changed_paths'] > 0 for r in glyph_rows)
        report = {'schema_version': 2, 'tool_version': VERSION, 'algorithm': 'RDP point-to-segment, retained source vertices',
                  'tolerance': tolerance, 'protect_exact_shared_vertices': protect_shared,
                  'source_directory': str(src), 'source_manifest_sha256': sha(manifest_path.read_bytes()) if manifest_path.exists() else None,
                  'available_glyphs': len(files), 'processed_glyphs': len(selected), 'full_input_processed': len(selected)==len(files),
                  'changed_glyphs': changed, 'unchanged_glyphs': len(selected)-changed,
                  'paths': len(path_rows), 'path_status_counts': dict(sorted(collections.Counter(s['status'] for s in path_rows).items())),
                  'points_before': before, 'points_after': after, 'points_removed': before-after,
                  'points_after_rdp': sum(r['points_after_rdp'] for r in glyph_rows),
                  'rdp_points_removed': before-sum(r['points_after_rdp'] for r in glyph_rows),
                  'closure_points_removed': sum(r['normalized_paths'] for r in glyph_rows),
                  'closure_normalization': {
                      'enabled': normalize_closed_paths,
                      'explicitly_closed_paths': sum(s['svg_closed'] for s in path_rows),
                      'implicitly_closed_paths': sum(r['implicit_closed_paths'] for r in glyph_rows),
                      'normalized_paths': sum(r['normalized_paths'] for r in glyph_rows),
                      'affected_glyphs': sum(r['normalized_paths'] > 0 for r in glyph_rows),
                      'skipped_degenerate_paths': sum(r['skipped_degenerate_paths'] for r in glyph_rows),
                      'disabled_paths': sum(s['closure_status']=='disabled' for s in path_rows),
                      'explicitly_closed_paths_after': sum(s['svg_closed_after'] for s in path_rows),
                      'remaining_implicitly_closed_paths': sum(s['endpoint_coincident'] and not s['svg_closed_after'] for s in path_rows),
                  },
                  'reduction_pct': 100*(before-after)/before,
                  'median_glyph_reduction_pct': statistics.median(r['reduction_pct'] for r in glyph_rows),
                  'max_span_error': max(r['max_span_error'] for r in glyph_rows),
                  'bytes_before': sum(r['bytes_before'] for r in glyph_rows), 'bytes_after': sum(r['bytes_after'] for r in glyph_rows),
                  'top_20_reductions': [{k:r[k] for k in ('codepoint','points_before','points_after','reduction_pct')} for r in sorted(glyph_rows,key=lambda r:(-r['reduction_pct'],r['codepoint']))[:20]],
                  'geometry_scope': 'RDP span error and exact closing-edge substitution under fixed round cap/join; no stroked-fill/topology or FontForge validation',
                  'elapsed_s': time.perf_counter()-start}
        write_json(stage/'manifest.json', {**manifest, 'glyphs': derived})
        write_json(stage/'preprocess-report.json', report)
        write_csv(stage/'preprocess-report.csv', glyph_rows)
        write_csv(stage/'preprocess-paths.csv', path_rows)
        if dst.exists():
            raise ValueError(f'Output appeared during processing: {dst}')
        stage.rename(dst)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=VERSION)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--tolerance', type=float, default=0.4)
    parser.add_argument('--limit', type=int, default=0, help='0 = all; otherwise first N Unicode codepoints')
    parser.add_argument('--no-protect-shared', action='store_true', help='Do not retain exact vertices shared between different paths')
    parser.add_argument('--no-normalize-closed-paths', action='store_true', help='Keep implicit closures as in v1.0.0 (diagnostic comparison)')
    args = parser.parse_args()
    try:
        report = run(args.input, args.output, args.tolerance, args.limit, not args.no_protect_shared, not args.no_normalize_closed_paths)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        parser.exit(1, f'ERROR: {exc}\n')
    print(json.dumps({k:v for k,v in report.items() if k!='top_20_reductions'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
