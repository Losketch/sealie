#!/usr/bin/env python3
"""Build a small CFF/CFF2 proof using direct SVG-to-outline geometry.

This is an isolated prototype. It does not change the production builder and
requires only the existing Sealie tools plus FontTools; FontForge is not used.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

from cff_font import (
    FONT_ASCENT,
    FONT_DESCENT,
    FONT_UNITS_PER_EM,
    STYLES,
    WEIGHTS,
    WIDTHS,
    _font_names,
    _set_deterministic_metadata,
    build_variable_font,
    merge_cff_chunks,
    save_webfont,
)
from stable_outline import (
    DotPlan,
    outline_to_svg_path,
    plan_source_strokes,
    render_source_strokes,
    signature_report,
    topology_signature,
)
from svg_font import atomic, digest, read_svg


def _draw_contours(pen, contours):
    for contour in contours:
        pen.moveTo(contour.start)
        for command in contour.commands:
            if command.op == "line":
                pen.lineTo(command.points[0])
            else:
                pen.curveTo(*command.points)
        pen.closePath()


def _make_notdef(pen):
    pen.moveTo((160, 0))
    pen.lineTo((160, 640))
    pen.lineTo((640, 640))
    pen.lineTo((640, 0))
    pen.closePath()


def _build_static_chunk(sources, plans_by_codepoint, style, weight, width, target, family):
    """Create one CFF1 chunk directly from generated cubic contours."""
    names = [".notdef"] + [f"u{int(s['codepoint']):05X}" for s in sources]
    charstrings = {}
    for source in sources:
        codepoint = int(source["codepoint"])
        name = f"u{codepoint:05X}"
        pen = T2CharStringPen(FONT_UNITS_PER_EM, None, roundTolerance=0)
        _draw_contours(pen, render_source_strokes(plans_by_codepoint[codepoint], width))
        charstrings[name] = pen.getCharString()

    notdef_pen = T2CharStringPen(FONT_UNITS_PER_EM, None, roundTolerance=0)
    _make_notdef(notdef_pen)
    charstrings[".notdef"] = notdef_pen.getCharString()

    cmap = {int(s["codepoint"]): f"u{int(s['codepoint']):05X}" for s in sources}
    metrics = {name: (FONT_UNITS_PER_EM, 0) for name in names}
    ps_name, name_strings = _font_names(family, style)

    builder = FontBuilder(FONT_UNITS_PER_EM, isTTF=False)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(cmap)
    builder.setupCFF(
        ps_name,
        {"FullName": f"{family} {style}", "FamilyName": family, "Weight": style},
        charstrings,
        {},
    )
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=FONT_ASCENT, descent=FONT_DESCENT, lineGap=0)
    selection = (1 << 5) if weight >= 700 else ((1 << 6) if weight == 400 else 0)
    builder.setupOS2(
        sTypoAscender=FONT_ASCENT,
        sTypoDescender=FONT_DESCENT,
        sTypoLineGap=0,
        usWinAscent=FONT_ASCENT,
        usWinDescent=-FONT_DESCENT,
        usWeightClass=int(weight),
        fsSelection=selection,
        sxHeight=512,
        sCapHeight=704,
    )
    builder.setupNameTable(name_strings)
    builder.setupPost(keepGlyphNames=True)
    builder.setupMaxp()
    _set_deterministic_metadata(builder.font, int(weight))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    builder.font.save(target)
    builder.font.close()
    return target


def _record_glyph(font, name):
    pen = RecordingPen()
    font.getGlyphSet()[name].draw(pen)
    return pen.value


def _recording_topology(font, name):
    recording = RecordingPen()
    font.getGlyphSet()[name].draw(recording)
    return tuple((operation, len(points)) for operation, points in recording.value)


def _verify_master_instances(variable_path, master_paths):
    """Check that instancing preserves path command topology.

    FontTools may quantize CFF2 coordinates when making a static instance, so
    this check intentionally compares command topology rather than exact
    floating-point coordinates. Exact geometric linearity is tested upstream
    on the uncompiled outline coordinates.
    """
    with TTFont(master_paths[1], recalcBBoxes=False, recalcTimestamp=False) as default_master:
        reference = {
            name: _recording_topology(default_master, name)
            for name in default_master.getGlyphOrder()
        }
    with TTFont(variable_path, recalcBBoxes=False, recalcTimestamp=False) as variable:
        for weight, master_path in zip(WEIGHTS, master_paths):
            instance = instantiateVariableFont(variable, {"wght": weight}, inplace=False)
            with TTFont(master_path, recalcBBoxes=False, recalcTimestamp=False) as master:
                for name in master.getGlyphOrder():
                    expected = _recording_topology(master, name)
                    actual = _recording_topology(instance, name)
                    if actual != expected:
                        raise ValueError(f"CFF2 master topology mismatch at wght={weight}: {name}")
            instance.close()
        for weight in (350, 450, 550, 650):
            instance = instantiateVariableFont(variable, {"wght": weight}, inplace=False)
            glyph_set = instance.getGlyphSet()
            for name in instance.getGlyphOrder():
                if name == ".notdef":
                    continue
                if _recording_topology(instance, name) != reference[name]:
                    raise ValueError(f"CFF2 topology changed at wght={weight}: {name}")
                bounds = BoundsPen(glyph_set)
                glyph_set[name].draw(bounds)
                if bounds.bounds is None:
                    raise ValueError(f"Empty interpolated glyph at wght={weight}: {name}")
                x_min, y_min, x_max, y_max = bounds.bounds
                if x_min < 0 or x_max > 1024 or y_min < -192 or y_max > 896:
                    raise ValueError(f"Interpolated glyph exceeds metrics at wght={weight}: {name}")
            instance.close()


def _write_debug_svg(path, codepoint, contours):
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"',
        f' data-codepoint="U+{codepoint:05X}" data-outline-engine="sealie-stable-outline-1">',
        '  <g transform="matrix(1 0 0 -1 0 832)" fill="#000" fill-rule="nonzero">',
    ]
    for index, contour in enumerate(contours, 1):
        lines.append(
            f'    <path id="outline-{index}" d="{outline_to_svg_path(contour)}"/>'
        )
    lines.extend(["  </g>", "</svg>", ""])
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def build(svg_dir, output, family="Sealie", tolerance=0.05, debug_svg=False):
    svg_dir, output = Path(svg_dir), Path(output)
    manifest = json.loads((svg_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = manifest["glyphs"]
    if not rows:
        raise ValueError("Empty SVG manifest")
    codepoints = [int(row["codepoint"][2:], 16) for row in rows]
    if codepoints != sorted(set(codepoints)):
        raise ValueError("Manifest must contain sorted unique codepoints")

    sources = []
    plans_by_codepoint = {}
    plan_summary = {}
    for row, codepoint in zip(rows, codepoints):
        svg_path = svg_dir / f"U{codepoint:05X}.svg"
        if digest(svg_path) != row["svg_sha256"]:
            raise ValueError(f"SVG hash mismatch: {svg_path.name}")
        source = read_svg(svg_path)
        if source["codepoint"] != codepoint:
            raise ValueError(f"SVG/manifest codepoint mismatch: {svg_path.name}")
        try:
            plans = plan_source_strokes(source, max_width=WIDTHS[-1], tolerance=tolerance)
            signature_report(plans, WIDTHS)
        except Exception as exc:
            raise ValueError(f"U+{codepoint:05X}: {exc}") from exc
        sources.append(source)
        plans_by_codepoint[codepoint] = plans
        plan_summary[f"U+{codepoint:05X}"] = [
            {
                "stroke": plan.path_id,
                "kind": "dot" if isinstance(plan, DotPlan) else "path",
                "centerline_segments": 0 if isinstance(plan, DotPlan) else len(plan.segments),
                "flattened_centerline_points": 0 if isinstance(plan, DotPlan) else len(plan.centerline_points),
                "geometry": "dot" if isinstance(plan, DotPlan) else plan.geometry_mode,
                "fallback_reason": "" if isinstance(plan, DotPlan) else plan.fallback_reason,
                "offset_pieces": [] if isinstance(plan, DotPlan) or plan.geometry_mode == "sweep-fill"
                    else [len(intervals) - 1 for intervals in plan.intervals],
                "join_types": [] if isinstance(plan, DotPlan) or plan.geometry_mode == "sweep-fill"
                    else [join.inner_kind for join in plan.joins],
                "contour_slots": 1 if isinstance(plan, DotPlan) else (
                    len(plan.slots) if plan.geometry_mode == "sweep-fill"
                    else (2 if plan.closed else 1)
                ),
            }
            for plan in plans
        ]

    output.mkdir(parents=True, exist_ok=True)
    expected = {cp: f"u{cp:05X}" for cp in codepoints}
    master_paths = []
    for style, weight, width in zip(STYLES, WEIGHTS, WIDTHS):
        chunk = output / f"{style}.chunk.otf"
        _build_static_chunk(sources, plans_by_codepoint, style, weight, width, chunk, family)
        master = output / f"{style}.otf"
        merge_cff_chunks([chunk], master, expected, family, style, weight)
        chunk.unlink()
        master_paths.append(master)
        if debug_svg:
            for source in sources:
                cp = int(source["codepoint"])
                contours = render_source_strokes(plans_by_codepoint[cp], width)
                _write_debug_svg(output / "debug-svg" / style / f"U{cp:05X}.svg", cp, contours)

    variable_path = output / "Variable.otf"
    build_variable_font(master_paths, variable_path, family)
    _verify_master_instances(variable_path, master_paths)
    save_webfont(variable_path, output / "Variable.woff", "woff")

    report = {
        "schema_version": 1,
        "glyph_count": len(sources),
        "family": family,
        "units_per_em": FONT_UNITS_PER_EM,
        "backend": "Sealie Stable Outline Engine",
        "pipeline": "SVG reader -> centerline Beziers -> affine Hermite offset when regular -> per-stroke sweep/fill fallback when singular -> CFF/CFF2",
        "fontforge_required": False,
        "kage_data_required": False,
        "kage_cpp_usage": "architecture reference only; no KageData conversion or code dependency",
        "max_width": WIDTHS[-1],
        "offset_tolerance": tolerance,
        "axis": {"tag": "wght", "minimum": 300, "default": 400, "maximum": 700},
        "weights": dict(zip(map(str, WEIGHTS), WIDTHS)),
        "topology_policy": "regular Hermite offsets retain affine coordinates and a shared subdivision plan; fallback geometries share fixed per-stroke contour slots and sample counts, with disappearing holes retained as microscopic reverse-wound contours; separate source strokes remain separate",
        "plans": plan_summary,
        "files": {
            path.name: digest(path)
            for path in [*master_paths, variable_path, output / "Variable.woff"]
        },
    }
    atomic(output / "stable-outline-report.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--svg-dir", type=Path, default=Path("tests/sample-svg"))
    parser.add_argument("--output", type=Path, default=Path("build/stable-outline-probe"))
    parser.add_argument("--family", default="Sealie")
    parser.add_argument("--tolerance", type=float, default=0.05)
    parser.add_argument("--debug-svg", action="store_true")
    args = parser.parse_args()
    report = build(args.svg_dir, args.output, args.family, args.tolerance, args.debug_svg)
    print(json.dumps({k: v for k, v in report.items() if k != "plans"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
