#!/usr/bin/env python3
"""FontForge-native centerline expansion; run with ``fontforge -script``."""

import argparse
import json
from pathlib import Path

import fontforge

STROKE_ACCURACY = 0.05
STROKE_CAP = "round"
STROKE_JOIN = "round"
STROKE_REMOVE_OVERLAP = "none"
STROKE_EXTREMA = False
STROKE_SIMPLIFY = False
GENERATION_FLAGS = ("opentype", "round", "dummy-dsig", "apple")
FONT_UNITS_PER_EM = 1024



def stroked_path(stroke, width):
    """Build one cubic centerline and expand it with FontForge's stroke engine."""
    centerline = fontforge.layer(False)
    contour = fontforge.contour(False)
    start = stroke["start"]
    contour.moveTo(float(start[0]), float(start[1]))

    for segment in stroke["segments"]:
        if segment["kind"] == "line":
            end = segment["end"]
            contour.lineTo(float(end[0]), float(end[1]))
        else:
            control_1 = segment["control_1"]
            control_2 = segment["control_2"]
            end = segment["end"]
            contour.cubicTo(
                (float(control_1[0]), float(control_1[1])),
                (float(control_2[0]), float(control_2[1])),
                (float(end[0]), float(end[1])),
            )

    contour.closed = bool(stroke["closed"])
    centerline += contour
    centerline.stroke(
        "circular",
        float(width),
        cap=STROKE_CAP,
        join=STROKE_JOIN,
        accuracy=STROKE_ACCURACY,
        extrema=STROKE_EXTREMA,
        simplify=STROKE_SIMPLIFY,
        removeoverlap=STROKE_REMOVE_OVERLAP,
    )
    centerline.correctDirection()
    return centerline


def set_glyph_outline(glyph, strokes, width):
    """Stroke source paths independently and retain every generated contour.

    Remove Overlap is deliberately disabled: the build keeps authored strokes
    independent and performs no Boolean union or post-hoc topology repair.
    """
    outline = fontforge.layer(False)
    for stroke in strokes:
        expanded = stroked_path(stroke, width)
        for contour in expanded:
            outline += contour.dup()
    glyph.setLayer(outline, 1)
    glyph.width = FONT_UNITS_PER_EM


def make_notdef(font):
    glyph = font.createChar(-1, ".notdef")
    glyph.width = FONT_UNITS_PER_EM
    set_glyph_outline(glyph, [{
        "start": [160, 0],
        "segments": [
            {"kind": "line", "end": [160, 640]},
            {"kind": "line", "end": [640, 640]},
            {"kind": "line", "end": [640, 0]},
            {"kind": "line", "end": [160, 0]},
        ],
        "closed": True,
    }], 32.0)
    return glyph


def _postscript_family(family):
    return "".join(
        character for character in family
        if character.isascii() and character.isalnum()
    ) or "Sealie"


def configure_font(family, style, weight, units_per_em, ascent, descent):
    units_per_em = int(units_per_em)
    ascent = int(ascent)
    descent = int(descent)
    if units_per_em != FONT_UNITS_PER_EM:
        raise ValueError(
            f"Sealie requires unitsPerEm {FONT_UNITS_PER_EM}, got {units_per_em}"
        )
    if not 0 <= descent <= units_per_em:
        raise ValueError(f"Invalid font descent for {units_per_em} UPM: {descent}")

    font = fontforge.font()
    font.encoding = "UnicodeFull"
    # FontForge defines font.em as ascent + descent. Keep its internal em
    # metrics at 832 + 192 = 1024; hhea and OS/2 retain the independent 896/-192
    # line metrics used by the SVG design grid.
    font.em = units_per_em
    font.is_quadratic = False
    font.ascent = units_per_em - descent
    font.descent = descent
    if int(font.em) != units_per_em:
        raise ValueError(
            f"FontForge em size is {font.em}, expected {units_per_em}"
        )
    font.familyname = family
    font.fontname = f"{_postscript_family(family)}-{style}"
    font.fullname = f"{family} {style}"
    font.version = "1.400"
    font.copyright = "Copyright 2026 ieb and Sealie contributors."
    font.os2_weight = int(weight)
    font.os2_typoascent = int(ascent)
    font.os2_typodescent = -int(descent)
    font.os2_typolinegap = 0
    font.os2_winascent = int(ascent)
    font.os2_windescent = int(descent)
    font.hhea_ascent = int(ascent)
    font.hhea_descent = -int(descent)
    font.hhea_linegap = 0
    font.os2_use_typo_metrics = True
    return font


def build_master(payload, master, output_dir):
    """Build one static CFF OTF directly from the canonical centerlines."""
    font = configure_font(
        payload["family"],
        master["style"],
        master["weight"],
        payload["units_per_em"],
        payload["ascent"],
        payload["descent"],
    )
    try:
        make_notdef(font)
        for source in payload["glyphs"]:
            glyph = font.createChar(int(source["codepoint"]), source["name"])
            set_glyph_outline(glyph, source["strokes"], master["stroke_width"])

        output = Path(output_dir) / f"{master['style']}.otf"
        font.generate(str(output), flags=GENERATION_FLAGS)
    finally:
        font.close()

    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError(f"FontForge did not generate {output}")
    return output


def build_masters(payload, output_dir):
    """Build every weight independently from the same centerline source."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    return [build_master(payload, master, output_dir) for master in payload["masters"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_json", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()

    payload = json.loads(args.input_json.read_text(encoding="utf-8"))
    if payload["schema_version"] != 1:
        raise ValueError("Unsupported FontForge input schema")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    outputs = build_masters(payload, args.output_dir)
    report = {
        "schema_version": 2,
        "backend": "FontForge circular stroke expansion",
        "fontforge_version": str(fontforge.version()),
        "stroke": {
            "nib": "circular",
            "cap": STROKE_CAP,
            "join": STROKE_JOIN,
            "accuracy": STROKE_ACCURACY,
            "extrema": STROKE_EXTREMA,
            "simplify": STROKE_SIMPLIFY,
            "removeoverlap": STROKE_REMOVE_OVERLAP,
        },
        "glyph_count": len(payload["glyphs"]),
        "units_per_em": FONT_UNITS_PER_EM,
        "advance": FONT_UNITS_PER_EM,
        "outline_format": "CFF cubic OTF",
        "outline_layer": "Foreground",
        "outline_layer_index": 1,
        "master_generation": "independent native Stroke from centerlines",
        "topology_policy": "native FontForge output only; no post-hoc topology normalization; fail-fast",
        "outputs": [path.name for path in outputs],
    }
    (args.output_dir / "fontforge-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
