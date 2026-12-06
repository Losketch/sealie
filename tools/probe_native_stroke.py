#!/usr/bin/env python3
"""Build a small CFF master set with native FontForge Stroke and compare topology."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont

from fontforge_bridge import DEFAULT_FONTFORGE, build_fontforge, fontforge_version
from otf_builder import STYLES, WEIGHTS, WIDTHS, _validate_fontforge_masters
from svg_font import read_svg


def topology_signature(font, glyph_name):
    pen = RecordingPen()
    font.getGlyphSet()[glyph_name].draw(pen)
    return tuple((operator, len(points)) for operator, points in pen.value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--svg-dir", type=Path, default=Path("svg"))
    parser.add_argument("--output", type=Path, default=Path("build-native-stroke-probe"))
    parser.add_argument("--glyphs", type=int, default=64)
    parser.add_argument("--family", default="Sealie")
    parser.add_argument("--fontforge", default=DEFAULT_FONTFORGE)
    args = parser.parse_args()

    if args.glyphs < 1:
        parser.error("--glyphs must be at least 1")

    svg_dir = args.svg_dir.resolve()
    manifest = json.loads((svg_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = manifest["glyphs"][:args.glyphs]
    if not rows:
        raise ValueError("SVG manifest contains no glyphs")

    first = rows[0]["codepoint"][2:]
    last = rows[-1]["codepoint"][2:]
    output = args.output.resolve() / f"U{first}-U{last}"
    output.mkdir(parents=True, exist_ok=True)
    sources = [
        read_svg(svg_dir / f"U{int(row['codepoint'][2:], 16):05X}.svg")
        for row in rows
    ]
    masters = [
        {"style": style, "weight": weight, "stroke_width": width}
        for style, weight, width in zip(STYLES, WEIGHTS, WIDTHS)
    ]
    version = fontforge_version(args.fontforge)
    paths = build_fontforge(
        sources, output, args.family, masters, executable=args.fontforge
    )
    _validate_fontforge_masters(paths, sources)

    expected = {
        int(row["codepoint"][2:], 16): f"u{int(row['codepoint'][2:], 16):05X}"
        for row in rows
    }
    signatures = {name: {} for name in expected.values()}
    for style, path in zip(STYLES, paths):
        with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as font:
            if font.sfntVersion != "OTTO" or "CFF " not in font or "CFF2" in font:
                raise ValueError(f"Expected a static CFF OTF for {style}: {path}")
            for name in expected.values():
                signatures[name][style] = topology_signature(font, name)

    mismatches = []
    for codepoint, name in expected.items():
        reference = signatures[name]["Regular"]
        if any(signatures[name][style] != reference for style in STYLES if style != "Regular"):
            mismatches.append({
                "codepoint": f"U+{codepoint:04X}",
                "glyph": name,
                "reference_style": "Regular",
                "signatures": {
                    style: [[operator, count] for operator, count in signatures[name][style]]
                    for style in STYLES
                },
            })

    report = {
        "schema_version": 1,
        "result": "compatible" if not mismatches else "topology_mismatch",
        "glyph_count": len(rows),
        "first_codepoint": rows[0]["codepoint"],
        "last_codepoint": rows[-1]["codepoint"],
        "fontforge_version": version,
        "weight_masters": [
            {"style": style, "weight": weight, "stroke_width": width}
            for style, weight, width in zip(STYLES, WEIGHTS, WIDTHS)
        ],
        "stroke": {
            "nib": "circular",
            "cap": "round",
            "join": "round",
            "accuracy": 0.05,
            "extrema": False,
            "simplify": False,
            "removeoverlap": "none",
        },
        "topology_signature": "RecordingPen operation names and point counts; coordinates excluded",
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "variable_font_built": False,
        "files": [
            {
                "name": path.name,
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in paths
        ],
    }
    report_path = output / "native-stroke-probe.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not mismatches else 2


if __name__ == "__main__":
    raise SystemExit(main())
