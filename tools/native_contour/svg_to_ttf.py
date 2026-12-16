#!/usr/bin/env python3
"""Sealie native contour Stroke -> static TTF. Run via fontforge -script.
Canonical RDP M/L/Z input; no SVG Importer or global outline cleanup.
"""
import argparse
import collections
import csv
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / 'tools'))
from sealie_bounds import (UPM, ASCENT, DESCENT, ADVANCE, codepoint,
                          selected_sources, sha, errors)

from native_stroke import parse_strokes, build_layer

from weight_profiles import PROFILES, profile

VERSION = '1.5.1'


def import_modes(accuracy=1.0, retry=True, simplify=True):
    if not math.isfinite(accuracy) or accuracy <= 0:
        raise ValueError('accuracy must be finite and positive')
    values = list(dict.fromkeys([accuracy, .5, .25, .1] if retry else [accuracy]))
    modes = [(f'accuracy-{v*100:03.0f}' if v in (1., .5, .25, .1) else f'accuracy-{v:g}',
              {'accuracy': v, 'simplify': simplify}) for v in values]
    if retry and simplify:
        modes.append(('no-simplify', {'accuracy': .25, 'simplify': False}))
    return modes


def bounds(glyph):
    return tuple(glyph.boundingBox()) if len(glyph.foreground) else None


def stroke_adaptive(ff, glyph, strokes, expected, *, accuracy=1., tolerance=2., retry=True,
                    simplify=True, extrema=False, removeoverlap='contour',
                    overlap_fallback=True, trace=False):
    """Rebuild a whole glyph for each attempt; optionally fall back contour -> layer."""
    if glyph.foreground.is_quadratic:
        raise ValueError('Native Stroke requires cubic foreground (as in the verified probe)')

    attempts = []
    overlap_modes = [removeoverlap]
    if overlap_fallback and removeoverlap == 'contour':
        overlap_modes.append('layer')

    for overlap_index, overlap_mode in enumerate(overlap_modes):
        for mode, options in import_modes(accuracy, retry, simplify):
            start = time.perf_counter()
            row = {'mode':mode, **options, 'removeoverlap':overlap_mode, 'extrema':extrema}
            try:
                # Always rebuild every source stroke. Never reuse a partial layer from
                # a failed attempt or mix contour/layer output within one glyph.
                layer, strokes_report = build_layer(
                    ff, strokes, tolerance=tolerance, trace=trace,
                    extrema=extrema, removeoverlap=overlap_mode, **options)
                row['strokes'] = strokes_report
                glyph.setLayer(layer, 1)
                actual = bounds(glyph)
                err, outward, inward = errors(actual, expected)
                row.update(
                    bounds=actual if actual is not None and all(map(math.isfinite, actual)) else None,
                    error=err if math.isfinite(err) else None,
                    outward=outward if math.isfinite(outward) else None,
                    inward=inward if math.isfinite(inward) else None)
                if err <= tolerance and actual[1] >= -DESCENT and actual[3] <= ASCENT:
                    row.update(status='OK', seconds=time.perf_counter()-start)
                    attempts.append(row)
                    return mode, options, attempts
                raise ValueError(f'glyph bounds mismatch: error={err:.3f} bounds={actual}')
            except Exception as e:
                row.update(status='ERROR', exception=str(e), seconds=time.perf_counter()-start)
                if hasattr(e, 'stroke_records'):
                    row['strokes'] = e.stroke_records
                attempts.append(row)
                glyph.clear()
                print(f'  RETRY U+{glyph.unicode:X} {mode} ({overlap_mode}): {e}', flush=True)

        if overlap_index + 1 < len(overlap_modes):
            print(
                f'  FALLBACK U+{glyph.unicode:X}: all {overlap_mode} attempts failed; '
                f'rebuilding whole glyph with {overlap_modes[overlap_index + 1]}',
                flush=True)

    glyph.clear()
    tried = ', '.join(overlap_modes)
    exc = RuntimeError(f'No acceptable native outline after overlap modes: {tried}')
    exc.attempts = attempts
    raise exc


def configure_font(font, name, weight=400):
    style, _ = profile(weight)
    font.encoding = 'UnicodeFull'
    font.em = UPM
    font.ascent = ASCENT
    font.descent = DESCENT
    font.familyname = name if weight in (400,700) else name+' '+style
    font.fullname = name+' '+style
    font.fontname = ''.join(c for c in name if c.isascii() and c.isalnum()) + '-'+style
    font.weight = style
    font.os2_weight = weight
    font.version = '1.0'
    # Match the current diagnostic coordinate profile, not the older L2 metrics.
    for field in ('hhea_ascent_add','hhea_descent_add','os2_typoascent_add','os2_typodescent_add',
                  'os2_winascent_add','os2_windescent_add'):
        setattr(font, field, False)
    font.hhea_ascent, font.hhea_descent, font.hhea_linegap = ASCENT, -DESCENT, 0
    font.os2_typoascent, font.os2_typodescent, font.os2_typolinegap = ASCENT, -DESCENT, 0
    font.os2_winascent, font.os2_windescent = ASCENT, DESCENT
    font.os2_use_typo_metrics = True


FIELDS = ['glyph','file','size_bytes','create_s','import_s','width_s','total_s','import_mode','accuracy',
          'simplify','attempt_count','requested_removeoverlap','removeoverlap','overlap_fallback',
          'overlap_fallback_attempted','extrema','source_strokes','contours','points','bounds_error','outward_error','inward_error',
          'expected_xmin','expected_ymin','expected_xmax','expected_ymax','xmin','ymin','xmax','ymax',
          'svg_sha256','weight','pen_width','status','error','attempts_json']



def selection_codepoints(path):
    selection = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    values = selection.get('codepoints') if isinstance(selection, dict) else None
    if not isinstance(values, list) or not values:
        raise ValueError('Selection file must contain a non-empty codepoints array')
    selected = []
    for value in values:
        if isinstance(value, str):
            token = value.strip().upper()
            if token.startswith('U+'):
                token = token[2:]
            selected.append(int(token, 16))
        else:
            selected.append(int(value))
    if any(cp < 0 or cp > 0x10FFFF for cp in selected):
        raise ValueError('Selection contains an invalid Unicode codepoint')
    if len(set(selected)) != len(selected) or selected != sorted(selected):
        raise ValueError('Selection codepoints must be unique and sorted')
    return selected

def build(args):
    import fontforge
    if args.selection_file:
        if args.limit or args.codepoint:
            raise ValueError('--selection-file cannot be combined with --limit or --codepoint')
        selected = selection_codepoints(args.selection_file)
        sources, available = selected_sources(args.svg_dir, 0, selected)
    else:
        sources, available = selected_sources(args.svg_dir, args.limit, args.codepoint)
    # Validate inputs before allocating the FontForge font. Never process a stale manifest.
    refs = []
    for cp,p,row in sources:
        data = p.read_bytes()
        digest = sha(data)
        if row is not None and row.get('svg_sha256') != digest:
            raise ValueError(f'SVG manifest hash mismatch: {p.name}')
        strokes, expected = parse_strokes(data, cp, profile(args.weight)[1])
        refs.append((cp,p,expected,digest,strokes))
    if not refs:
        raise ValueError('No selected SVGs')
    output = args.output_ttf.resolve()
    expected_suffix = '.sfd' if args.save_sfd else '.ttf'
    if output.suffix.lower() != expected_suffix:
        raise ValueError(f'Expected {expected_suffix} output')
    if output.exists() and not args.overwrite:
        raise ValueError('Output exists; use --overwrite or choose another filename')
    output.parent.mkdir(parents=True, exist_ok=True)
    report = Path(str(output)+'.timings.csv')
    if report.exists() and not args.overwrite:
        raise ValueError('Timing report exists; use --overwrite or choose another filename')
    font = fontforge.font()
    start = time.perf_counter()
    records = []
    failed = []
    label = f'[{args.shard_label}] ' if args.shard_label else ''
    print(f'{label}SVG directory: {args.svg_dir.resolve()}\n{label}Found {available} SVG files\n{label}本次处理: {len(refs)} / {available}', flush=True)
    try:
        configure_font(font,args.font_name,args.weight)
        with report.open('w',encoding='utf-8-sig',newline='') as f:
            writer = csv.DictWriter(f,fieldnames=FIELDS)
            writer.writeheader()
            for index,(cp,path,expected,digest,strokes) in enumerate(refs,1):
                row = {'glyph': f'U+{cp:05X}', 'file':path.name,'size_bytes':path.stat().st_size,
                       'svg_sha256':digest, 'weight':args.weight, 'pen_width':profile(args.weight)[1], 'source_strokes':len(strokes), **dict(zip(('expected_xmin','expected_ymin','expected_xmax','expected_ymax'),expected))}
                t0 = time.perf_counter()
                glyph = None
                attempts = []
                try:
                    if args.trace_imports or args.trace_strokes:
                        print(f'{label}BEGIN {path.name}',flush=True)
                    glyph = font.createChar(cp)
                    t1 = time.perf_counter()
                    row['create_s'] = t1-t0
                    mode, options, attempts = stroke_adaptive(
                        fontforge,glyph,strokes,expected,accuracy=args.accuracy,tolerance=args.bounds_tolerance,
                        retry=not args.no_retry,simplify=not args.no_simplify,extrema=args.extrema,
                        removeoverlap=args.remove_overlap,
                        overlap_fallback=not args.no_overlap_fallback,
                        trace=args.trace_strokes)
                    t2 = time.perf_counter()
                    glyph.width = ADVANCE
                    t3 = time.perf_counter()
                    actual = bounds(glyph)
                    if actual is None or actual[1] < -DESCENT or actual[3] > ASCENT:
                        raise RuntimeError(f'Outline exceeds fixed vertical metrics: {actual}')
                    err,outward,inward = errors(actual,expected)
                    accepted_overlap = attempts[-1]['removeoverlap']
                    fallback_attempted = any(
                        attempt['removeoverlap'] != args.remove_overlap for attempt in attempts)
                    row.update(import_s=t2-t1,width_s=t3-t2,total_s=t3-t0,import_mode=mode,
                               accuracy=options['accuracy'],simplify=options['simplify'],attempt_count=len(attempts),
                               requested_removeoverlap=args.remove_overlap,
                               removeoverlap=accepted_overlap,
                               overlap_fallback=(accepted_overlap != args.remove_overlap),
                               overlap_fallback_attempted=fallback_attempted,
                               extrema=args.extrema,contours=len(glyph.foreground),points=sum(len(c) for c in glyph.foreground),
                               bounds_error=err,outward_error=outward,inward_error=inward,status='OK',
                               attempts_json=json.dumps(attempts,allow_nan=False))
                    row.update(zip(('xmin','ymin','xmax','ymax'),actual))
                    records.append(row)
                    if len(attempts)>1:
                        print(f'{label}  ACCEPT {path.name} {mode} error={err:.3f}',flush=True)
                except Exception as exc:
                    if glyph is not None:
                        glyph.clear()
                    failed_attempts = getattr(exc, 'attempts', attempts)
                    row.update(status='ERROR',error=str(exc),total_s=time.perf_counter()-t0,
                               attempt_count=len(failed_attempts),
                               requested_removeoverlap=args.remove_overlap,
                               removeoverlap='',
                               overlap_fallback=False,
                               overlap_fallback_attempted=any(
                                   attempt.get('removeoverlap') != args.remove_overlap
                                   for attempt in failed_attempts),
                               attempts_json=json.dumps(failed_attempts,allow_nan=False))
                    failed.append(path.name)
                    print(f'{label}ERROR {path.name}: {exc}',flush=True)
                writer.writerow(row)
                f.flush()
                if index % 5 == 0 or index == len(refs):
                    avg=sum(r['import_s'] for r in records)/max(1,len(records))
                    print(f'{label}[{index}/{len(refs)}] Current: {path.name} | Import: {row.get("import_s",0):.3f}s | Average: {avg:.3f}s',flush=True)
        print(f'\n{label}========== IMPORT REPORT ==========\n{label}Imported: {len(records)}\n{label}Failed: {len(failed)}')
        for key in ('create_s','import_s','width_s'):
            print(f'{label}{key}: {sum(r[key] for r in records):.3f}s')
        print(f'{label}Accepted modes: {dict(collections.Counter(r["import_mode"] for r in records))}')
        print(f'{label}Accepted overlap modes: {dict(collections.Counter(r["removeoverlap"] for r in records))}')
        fallback_glyphs = [r['glyph'] for r in records if r['overlap_fallback']]
        print(f'{label}Layer fallbacks: {len(fallback_glyphs)} / {len(records)}')
        if fallback_glyphs:
            print(f'{label}Fallback glyphs: {", ".join(fallback_glyphs[:30])}' +
                  (' ...' if len(fallback_glyphs) > 30 else ''), flush=True)
        print(f'{label}Backend: native; requested overlap: {args.remove_overlap}')
        print(f'{label}========== SLOWEST 20 GLYPHS ==========')
        for r in sorted(records,key=lambda r:r['import_s'],reverse=True)[:20]:
            print(f"{label}{r['glyph']:>10} | {r['import_s']:8.3f}s | {r['size_bytes']:10} bytes | {r['import_mode']}")
        print('Timing CSV:',report,flush=True)
        if failed:
            raise RuntimeError(f'{len(failed)} glyphs failed; no new font generated. See {report}')
        # Generate to a temporary sibling, replacing the target only on success.
        with tempfile.TemporaryDirectory(prefix='.sealie-ttf-',dir=output.parent) as tmp:
            candidate = Path(tmp)/output.name
            t=time.perf_counter()
            if args.save_sfd:
                font.save(str(candidate))
            else:
                font.generate(str(candidate))
            if not candidate.is_file() or not candidate.stat().st_size:
                raise RuntimeError('FontForge did not generate a font')
            print(f'Generation time: {time.perf_counter()-t:.2f}s')
            os.replace(candidate,output)
        kind = 'SFD shard' if args.save_sfd else 'TTF'
        print(f'Total time: {time.perf_counter()-start:.2f}s\nSaved {kind}: {output}',flush=True)
    finally:
        font.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version=VERSION)
    parser.add_argument('svg_dir',nargs='?',type=Path,default=Path('svg'))
    parser.add_argument('output_ttf',nargs='?',type=Path,default=Path('you.ttf'))
    parser.add_argument('--limit',type=int,default=0)
    parser.add_argument('--selection-file',type=Path,help='JSON file with an exact codepoints array for a process shard')
    parser.add_argument('--save-sfd',action='store_true',help='Save native SFD instead of generating TTF (internal shard mode)')
    parser.add_argument('--shard-label',default='',help='Optional label included in progress output')
    parser.add_argument('--codepoint',action='append',type=codepoint,default=[],help='repeat for targeted tests (U+3D1BE)')
    parser.add_argument('--weight',type=int,choices=tuple(PROFILES),default=400)
    parser.add_argument('--accuracy',type=float,default=1.)
    parser.add_argument('--bounds-tolerance',type=float,default=2.)
    parser.add_argument('--no-retry',action='store_true',help='Only use requested accuracy; diagnostic')
    parser.add_argument('--no-simplify',action='store_true',help='Disable internal Stroke simplification on every attempt')
    parser.add_argument('--remove-overlap',choices=('contour','layer','none'),default='contour',
                        help='Native overlap mode; contour is primary and automatically falls back to layer')
    parser.add_argument('--no-overlap-fallback',action='store_true',
                        help='Disable automatic whole-glyph contour-to-layer fallback')
    parser.add_argument('--extrema',action='store_true',help='Enable Stroke extrema insertion (diagnostic)')
    parser.add_argument('--trace-strokes',action='store_true',help='Trace each source stroke; useful for native warnings')
    parser.add_argument('--trace-imports',action='store_true',help='Log each glyph before import for native warning attribution')
    parser.add_argument('--overwrite',action='store_true')
    parser.add_argument('--font-name',default='You Font')
    args=parser.parse_args()
    if not math.isfinite(args.bounds_tolerance) or args.bounds_tolerance<=0:
        parser.error('bounds tolerance must be finite and positive')
    try:
        import_modes(args.accuracy,not args.no_retry,not args.no_simplify)
        build(args)
    except Exception as exc:
        parser.exit(1,f'ERROR: {exc}\n')


if __name__=='__main__':
    main()
