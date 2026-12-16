#!/usr/bin/env python3
"""Merge disjoint FontForge SFD shards and generate one verified static TTF."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback


def need(condition, message):
    if not condition:
        raise ValueError(message)


def validate_shard(font, expected, path):
    encoded = [glyph.unicode for glyph in font.glyphs() if glyph.unicode is not None and glyph.unicode >= 0]
    actual = sorted(encoded)
    need(len(encoded) == len(actual) and actual == expected,
         f'Shard cmap mismatch in {path}: expected={expected[:8]}, actual={actual[:8]}')
    need(font.em == 1024 and font.ascent == 800 and font.descent == 224,
         f'Shard metrics differ from Native Contour profile: {path}')
    wrong_widths = [glyph.glyphname for glyph in font.glyphs()
                    if glyph.unicode is not None and glyph.unicode >= 0 and glyph.width != 1024]
    need(not wrong_widths, f'Shard glyph advances differ from 1024 in {path}: {wrong_widths[:12]}')


def merge_and_generate(fontforge, manifest_path, output_path):
    manifest_path = Path(manifest_path).resolve()
    output_path = Path(output_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    expected = manifest.get('expected_codepoints')
    shards = manifest.get('shards')
    need(isinstance(expected, list) and expected, 'Merge manifest has no expected codepoints')
    need(expected == sorted(set(expected)), 'Expected codepoints must be unique and sorted')
    need(isinstance(shards, list) and shards, 'Merge manifest has no SFD shards')
    assigned = [cp for item in shards for cp in item.get('codepoints', [])]
    need(len(assigned) == len(set(assigned)) and sorted(assigned) == expected,
         'Shard codepoint assignments are incomplete or overlapping')
    shard_paths = [(manifest_path.parent / item['sfd']).resolve() for item in shards]
    need(all(path.is_relative_to(manifest_path.parent) for path in shard_paths),
         'SFD shard path escapes merge directory')
    need(len(set(shard_paths)) == len(shard_paths), 'Duplicate SFD shard path')
    for path in shard_paths:
        need(path.is_file() and path.stat().st_size > 0, f'Missing or empty SFD shard: {path}')

    font = fontforge.open(str(shard_paths[0]))
    if font is None:
        raise RuntimeError(f'FontForge could not open SFD shard: {shard_paths[0]}')
    try:
        font.encoding = 'UnicodeFull'
        validate_shard(font, shards[0]['codepoints'], shard_paths[0])
        merged_codepoints = list(shards[0]['codepoints'])
        for index, path in enumerate(shard_paths[1:], 1):
            print(f'MERGE shard {index + 1}/{len(shard_paths)}: {path.name}', flush=True)
            # Use FontForge's filename overload. It loads the source SFD inside
            # FontForge and manages that temporary SplineFont internally; do not
            # keep a second Python font object open across mergeFonts().
            font.mergeFonts(str(path))
            merged_codepoints.extend(shards[index]['codepoints'])
            validate_shard(font, sorted(merged_codepoints), f'after merging {path.name}')

        encoded = [glyph.unicode for glyph in font.glyphs() if glyph.unicode is not None and glyph.unicode >= 0]
        actual = sorted(encoded)
        need(len(encoded) == len(actual), 'Merged font contains duplicate Unicode mappings')
        need(actual == expected, (
            f'Merged cmap mismatch: expected {len(expected)} codepoints, '
            f'found {len(actual)}; missing={sorted(set(expected)-set(actual))[:12]}, '
            f'extra={sorted(set(actual)-set(expected))[:12]}'
        ))
        need(font.em == 1024 and font.ascent == 800 and font.descent == 224,
             'Merged font metrics differ from the Native Contour profile')
        wrong_widths = [glyph.glyphname for glyph in font.glyphs()
                        if glyph.unicode is not None and glyph.unicode >= 0 and glyph.width != 1024]
        need(not wrong_widths, f'Merged glyph advances differ from 1024: {wrong_widths[:12]}')

        output_path.parent.mkdir(parents=True, exist_ok=True)
        print(f'GENERATE merged TTF: {output_path}', flush=True)
        with tempfile.TemporaryDirectory(prefix='.sealie-merge-', dir=output_path.parent) as tmp:
            candidate = Path(tmp) / output_path.name
            font.generate(str(candidate))
            need(candidate.is_file() and candidate.stat().st_size > 0,
                 'FontForge did not generate the merged TTF')
            os.replace(candidate, output_path)
        print(f'Merged {len(shard_paths)} SFD shards: {len(actual)} glyphs -> {output_path}', flush=True)
        return len(actual)
    finally:
        # A close failure after a successful generate is a cleanup warning, not
        # a reason to discard the TTF: the downstream FontTools audits validate it.
        # Preserve an earlier merge/generate exception if cleanup also fails.
        had_active_exception = sys.exc_info()[0] is not None
        try:
            print('CLOSE merged FontForge font', flush=True)
            font.close()
        except Exception as close_error:
            output_ready = output_path.is_file() and output_path.stat().st_size > 0
            if output_ready or had_active_exception:
                print(f'WARNING: FontForge close failed after merge: {close_error}',
                      file=sys.stderr, flush=True)
            else:
                raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output_ttf', type=Path)
    args = parser.parse_args(argv)
    import fontforge
    merge_and_generate(fontforge, args.manifest, args.output_ttf)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr, flush=True)
        traceback.print_exc()
        raise SystemExit(1)
