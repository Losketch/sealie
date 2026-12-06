#!/usr/bin/env python3
"""Build CFF OTF masters from one Regular outline using FontForge Change Weight."""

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

BASE_STYLE = "Regular"
BASE_WEIGHT = 400
BASE_STROKE_WIDTH = 30.0
CHANGE_WEIGHT_TYPE = "CJK"
CHANGE_WEIGHT_COUNTER_TYPE = "squish"
CHANGE_WEIGHT_REMOVE_OVERLAP = 0
RESERVED_GLYPHS = frozenset((".notdef", ".null", "nonmarkingreturn"))
EXPECTED_STYLES = ("Light", "Regular", "Medium", "SemiBold", "Bold")
EXPECTED_WEIGHTS = (300, 400, 500, 600, 700)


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
    """Stroke each source path independently and retain every output contour.

    This operation is performed only once, at the Regular base width. All
    other masters are derived from the saved Regular SFD by glyph.changeWeight.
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


def set_font_style(font, family, style, weight):
    """Update names and OS/2 weight on a reopened copy of the Regular SFD."""
    font.familyname = family
    font.fontname = f"{_postscript_family(family)}-{style}"
    font.fullname = f"{family} {style}"
    font.os2_weight = int(weight)


def weight_delta(master, base_master):
    """Return the requested stem-width change relative to the Regular base."""
    return round(
        float(master["stroke_width"]) - float(base_master["stroke_width"]),
        6,
    )


def apply_native_change_weight(font, master, base_master):
    """Apply FontForge's own Change Weight to every mapped glyph in one SFD.

    There is deliberately no post-hoc point insertion, curve splitting,
    re-fitting, contour reordering, or anchor alignment in this pipeline.
    """
    delta = weight_delta(master, base_master)
    if delta == 0:
        return delta

    for glyph in font.glyphs():
        glyph_name = getattr(glyph, "glyphname", "")
        if glyph_name in RESERVED_GLYPHS:
            continue
        try:
            glyph.changeWeight(
                delta,
                CHANGE_WEIGHT_TYPE,
                0,
                0,
                CHANGE_WEIGHT_COUNTER_TYPE,
                CHANGE_WEIGHT_REMOVE_OVERLAP,
            )
        except Exception as exc:
            codepoint = getattr(glyph, "unicode", -1)
            label = f"U+{codepoint:04X}" if codepoint >= 0 else glyph_name
            raise RuntimeError(
                f"FontForge Change Weight failed for {label} ({master['style']}, "
                f"delta={delta:+g}): {exc}"
            ) from exc
        # CJK Change Weight should preserve the advance, but make the project
        # invariant explicit rather than relying on that side effect.
        glyph.width = FONT_UNITS_PER_EM
    return delta


def _generate(font, output, style):
    try:
        font.generate(str(output), flags=GENERATION_FLAGS)
    finally:
        font.close()
    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError(f"FontForge did not generate {style}: {output}")
    return output


def validate_masters(masters):
    styles = tuple(master["style"] for master in masters)
    weights = tuple(int(master["weight"]) for master in masters)
    if styles != EXPECTED_STYLES or weights != EXPECTED_WEIGHTS:
        raise ValueError(
            "Expected Light/Regular/Medium/SemiBold/Bold masters at "
            "300/400/500/600/700"
        )
    base = next(master for master in masters if master["style"] == BASE_STYLE)
    if int(base["weight"]) != BASE_WEIGHT:
        raise ValueError("Regular base master must have weight 400")
    if abs(float(base["stroke_width"]) - BASE_STROKE_WIDTH) > 1e-6:
        raise ValueError(
            f"Regular base stroke width must be {BASE_STROKE_WIDTH:g}"
        )
    return base


def build_masters(payload, output_dir):
    masters = payload["masters"]
    base_master = validate_masters(masters)
    output_dir = Path(output_dir)
    base_sfd = output_dir / ".sealie-regular-base.sfd"

    base_font = configure_font(
        payload["family"],
        BASE_STYLE,
        BASE_WEIGHT,
        payload["units_per_em"],
        payload["ascent"],
        payload["descent"],
    )
    make_notdef(base_font)
    for source in payload["glyphs"]:
        glyph = base_font.createChar(int(source["codepoint"]), source["name"])
        set_glyph_outline(glyph, source["strokes"], base_master["stroke_width"])

    # Save the cubic Regular SFD once. Every non-Regular master is reopened
    # from this exact file, so no weight is derived cumulatively from another.
    try:
        base_font.save(str(base_sfd))
        regular_path = output_dir / f"{BASE_STYLE}.otf"
        regular_path = _generate(base_font, regular_path, BASE_STYLE)
    except Exception:
        try:
            base_font.close()
        except Exception:
            pass
        raise

    outputs = []
    deltas = {}
    for master in masters:
        style = master["style"]
        output = output_dir / f"{style}.otf"
        if style == BASE_STYLE:
            outputs.append(regular_path)
            deltas[style] = 0.0
            continue

        derived_font = fontforge.open(str(base_sfd))
        try:
            set_font_style(
                derived_font,
                payload["family"],
                style,
                master["weight"],
            )
            delta = apply_native_change_weight(derived_font, master, base_master)
            derived_font.generate(str(output), flags=GENERATION_FLAGS)
        except Exception:
            try:
                derived_font.close()
            except Exception:
                pass
            raise
        else:
            derived_font.close()

        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError(f"FontForge did not generate {style}: {output}")
        outputs.append(output)
        deltas[style] = delta

    # The SFD is an intermediate source. Keep it only when a build fails so it
    # remains available for diagnosing a FontForge Change Weight problem.
    if base_sfd.exists():
        base_sfd.unlink()
    return outputs, deltas, float(base_master["stroke_width"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_json", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()

    payload = json.loads(args.input_json.read_text(encoding="utf-8"))
    if payload["schema_version"] != 1:
        raise ValueError("Unsupported FontForge input schema")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    outputs, deltas, base_stroke_width = build_masters(payload, args.output_dir)
    report = {
        "schema_version": 3,
        "backend": "FontForge circular stroke + native glyph.changeWeight",
        "fontforge_version": str(fontforge.version()),
        "base_master": {
            "style": BASE_STYLE,
            "weight": BASE_WEIGHT,
            "stroke_width": base_stroke_width,
        },
        "weight_derivation": {
            "method": "glyph.changeWeight",
            "type": CHANGE_WEIGHT_TYPE,
            "counter_type": CHANGE_WEIGHT_COUNTER_TYPE,
            "removeoverlap": bool(CHANGE_WEIGHT_REMOVE_OVERLAP),
            "deltas": deltas,
        },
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
        "topology_normalization": "disabled; native FontForge output only",
        "outputs": [path.name for path in outputs],
    }
    (args.output_dir / "fontforge-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
