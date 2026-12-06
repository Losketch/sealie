#!/usr/bin/env python3
"""Build CFF/CFF2 OpenType fonts from canonical Sealie centerline SVGs."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import time
from collections import deque
from pathlib import Path

import fontTools
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

from cff_font import (
    FONT_UNITS_PER_EM,
    STYLES,
    WEIGHTS,
    WIDTHS,
    build_variable_font,
    merge_cff_chunks,
    save_webfont,
)
from fontforge_bridge import DEFAULT_FONTFORGE, build_fontforge, fontforge_version
from svg_font import atomic, digest, read_svg


LEGACY_TTF_OUTPUTS = tuple(f"{style}.ttf" for style in STYLES) + ("Variable.ttf",)

WEIGHT_DERIVATION = {
    "method": "FontForge glyph.changeWeight",
    "base_style": "Regular",
    "base_stroke_width": WIDTHS[1],
    "type": "CJK",
    "counter_type": "squish",
    "removeoverlap": False,
    "deltas": {
        style: round(width - WIDTHS[1], 6)
        for style, width in zip(STYLES, WIDTHS)
    },
    "topology_normalization": "disabled",
}


def remove_legacy_ttf_outputs(directory):
    """Remove only the known TTF filenames emitted by the previous builder."""
    directory = Path(directory)
    removed = []
    for name in LEGACY_TTF_OUTPUTS:
        path = directory / name
        if path.is_file():
            path.unlink()
            removed.append(path)
    return removed


def _validate_fontforge_masters(paths, sources, styles=STYLES):
    expected = {
        int(source["codepoint"]): f"u{int(source['codepoint']):05X}"
        for source in sources
    }
    notdef_reference = None
    for style, path in zip(styles, paths):
        with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as font:
            if font.sfntVersion != "OTTO" or "CFF " not in font or "CFF2" in font:
                raise ValueError(f"FontForge did not generate a static CFF OTF: {path}")
            upem = font["head"].unitsPerEm
            if upem != FONT_UNITS_PER_EM:
                raise ValueError(
                    f"FontForge output has unexpected unitsPerEm: {upem} (expected 1024)"
                )
            if font.getBestCmap() != expected:
                raise ValueError(f"FontForge cmap mismatch in {style}")
            glyph_set = font.getGlyphSet()
            notdef = glyph_set[".notdef"]
            from fontTools.pens.recordingPen import RecordingPen
            recording = RecordingPen()
            notdef.draw(recording)
            if notdef_reference is None:
                notdef_reference = recording.value
            elif recording.value != notdef_reference:
                raise ValueError("FontForge generated different .notdef outlines across masters")

            for name in expected.values():
                bounds = BoundsPen(glyph_set)
                glyph_set[name].draw(bounds)
                if bounds.bounds is None:
                    raise ValueError("Empty FontForge glyph: " + name)
                x_min, y_min, x_max, y_max = bounds.bounds
                if x_min < 0 or x_max > 1024 or y_min < -192 or y_max > 896:
                    raise ValueError("Glyph exceeds fixed em/line metrics: " + name)
                if font["hmtx"][name][0] != FONT_UNITS_PER_EM:
                    raise ValueError("Glyph advance is not 1024: " + name)


def build_chunk(rows, svg_dir, folder, family, fontforge_executable, ff_version):
    folder = Path(folder)
    svg_dir = Path(svg_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for row in rows:
        cp = int(row["codepoint"][2:], 16)
        path = svg_dir / f"U{cp:05X}.svg"
        if digest(path) != row["svg_sha256"]:
            raise ValueError("Stale SVG manifest: " + row["codepoint"])

    backend_script = Path(__file__).with_name("fontforge_backend.py")
    bridge_script = Path(__file__).with_name("fontforge_bridge.py")
    bezier_script = Path(__file__).with_name("bezier_fit.py")
    cff_script = Path(__file__).with_name("cff_font.py")
    identity_data = {
        "rows": rows,
        "family": family,
        "fontforge_version": ff_version,
        "builder": digest(Path(__file__)),
        "fontforge_backend": digest(backend_script),
        "fontforge_bridge": digest(bridge_script),
        "reader": digest(Path(__file__).with_name("svg_font.py")),
        "centerline_geometry": digest(Path(__file__).with_name("centerline_geometry.py")),
        "bezier": digest(bezier_script),
        "cff_builder": digest(cff_script),
        "fonttools": fontTools.__version__,
        "outline_format": "CFF static OTF / CFF2 variable OTF",
        "weight_derivation": WEIGHT_DERIVATION,
        "stroke": {
            "base_width": WIDTHS[1],
            "nib": "circular",
            "cap": "round",
            "join": "round",
            "accuracy": 0.05,
            "extrema": False,
            "simplify": False,
            "removeoverlap": "none",
        },
    }
    identity = hashlib.sha256(
        json.dumps(identity_data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    marker = folder / "complete.json"
    if marker.exists():
        old = json.loads(marker.read_text(encoding="utf-8"))
        if old.get("identity") == identity and all(
            (folder / name).exists() and digest(folder / name) == sha
            for name, sha in old.get("files", {}).items()
        ):
            return old

    # The same cache directory may have been populated by the former TTF/gvar
    # builder. Remove only its known outputs before generating CFF/CFF2 files.
    remove_legacy_ttf_outputs(folder)

    sources = [
        read_svg(svg_dir / f"U{int(row['codepoint'][2:], 16):05X}.svg")
        for row in rows
    ]
    master_specs = [
        {"style": style, "weight": weight, "stroke_width": width}
        for style, weight, width in zip(STYLES, WEIGHTS, WIDTHS)
    ]
    generated = build_fontforge(
        sources,
        folder,
        family,
        master_specs,
        executable=fontforge_executable,
    )
    _validate_fontforge_masters(generated, sources)

    variable_path = folder / "Variable.otf"
    build_variable_font(generated, variable_path, family)
    files = {
        path.name: digest(path)
        for path in [*generated, variable_path]
    }
    report = {
        "identity": identity,
        "glyph_count": len(rows),
        "fontforge_version": ff_version,
        "backend": "FontForge circular stroke + native Change Weight",
        "outline_format": "CFF (static OTF) / CFF2 (variable OTF)",
        "weight_derivation": WEIGHT_DERIVATION,
        "topology_policy": "native FontForge output only; no post-hoc topology normalization; fail-fast",
        "units_per_em": FONT_UNITS_PER_EM,
        "advance": FONT_UNITS_PER_EM,
        "files": files,
    }
    atomic(marker, (json.dumps(report, indent=2) + "\n").encode())
    return report


def _build_chunk_job(arguments):
    rows, svg_dir, folder, family, fontforge_executable, ff_version, web = arguments
    report = build_chunk(rows, svg_dir, folder, family, fontforge_executable, ff_version)
    target = Path(web) / (Path(folder).name + ".woff")
    cached = report.get("webfont", {})
    if not target.exists() or cached.get("sha256") != digest(target):
        save_webfont(Path(folder) / "Variable.otf", target, "woff")
        report["webfont"] = {
            "name": target.name,
            "bytes": target.stat().st_size,
            "sha256": digest(target),
        }
        atomic(Path(folder) / "complete.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def build(
    svg_dir,
    output,
    cache,
    family="Sealie",
    chunk_size=64,
    woff2=True,
    workers=None,
    fontforge_executable=DEFAULT_FONTFORGE,
):
    started = time.monotonic()
    svg_dir, output, cache = Path(svg_dir), Path(output), Path(cache)
    ff_version = fontforge_version(fontforge_executable)
    manifest = json.loads((svg_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = manifest["glyphs"]
    cps = [int(row["codepoint"][2:], 16) for row in rows]
    if not rows or cps != sorted(set(cps)) or not 1 <= chunk_size <= 64:
        raise ValueError("Expected sorted unique repertoire and chunk size 1–64")

    output.mkdir(parents=True, exist_ok=True)
    remove_legacy_ttf_outputs(output)
    cache.mkdir(parents=True, exist_ok=True)
    web = output / "variable"
    web.mkdir(exist_ok=True)
    folders = []
    reports = []
    css = ["/* Sealie CFF2 variable webfonts; weights 300–700. */"]
    jobs = []
    for start in range(0, len(rows), chunk_size):
        selected = rows[start:start + chunk_size]
        first, last = selected[0]["codepoint"][2:], selected[-1]["codepoint"][2:]
        folder = cache / f"U{first}-U{last}"
        jobs.append((selected, svg_dir, folder, family, fontforge_executable, ff_version, web))

    worker_count = min(4, max(1, workers or os.cpu_count() or 1))
    with concurrent.futures.ProcessPoolExecutor(max_workers=worker_count) as pool:
        submitted = min(worker_count, len(jobs))
        pending = deque(pool.submit(_build_chunk_job, job) for job in jobs[:submitted])
        for number, (selected, _svg_dir, folder, _family, _exe, _version, _web) in enumerate(jobs, 1):
            report = pending.popleft().result()
            if submitted < len(jobs):
                pending.append(pool.submit(_build_chunk_job, jobs[submitted]))
                submitted += 1
            first, last = selected[0]["codepoint"][2:], selected[-1]["codepoint"][2:]
            folders.append(folder)
            reports.append(report)
            target = web / (folder.name + ".woff")
            css.append(
                '@font-face{font-family:"Seal";src:url("variable/' + target.name
                + '") format("woff");font-style:normal;font-weight:300 700;font-display:swap;'
                + "unicode-range:U+" + first + "-" + last + ";}"
            )
            print(json.dumps({
                "phase": "chunks",
                "complete": number,
                "total": math.ceil(len(rows) / chunk_size),
                "fontforge_version": ff_version,
                "elapsed_seconds": round(time.monotonic() - started, 1),
            }), flush=True)

    expected = {cp: f"u{cp:05X}" for cp in cps}
    master_paths = []
    for weight, style in zip(WEIGHTS, STYLES):
        target = output / (style + ".otf")
        chunks = [folder / (style + ".otf") for folder in folders]
        merge_cff_chunks(chunks, target, expected, family, style, weight)
        master_paths.append(target)
        print(json.dumps({"phase": "merged", "style": style, "bytes": target.stat().st_size}), flush=True)

    variable_path = output / "Variable.otf"
    build_variable_font(master_paths, variable_path, family)
    print(json.dumps({"phase": "merged", "style": "Variable", "bytes": variable_path.stat().st_size}), flush=True)

    save_webfont(output / "Regular.otf", output / "Regular.woff", "woff")
    save_webfont(variable_path, output / "Variable.woff", "woff")
    if woff2:
        save_webfont(output / "Regular.otf", output / "Regular.woff2", "woff2")
    atomic(output / "variable.css", ("\n".join(css) + "\n").encode())

    files = [
        path for path in output.iterdir()
        if path.is_file() and path.suffix in [".otf", ".woff", ".woff2", ".css"]
    ] + sorted(web.glob("*.woff"))
    report = {
        "schema_version": 2,
        "glyph_count": len(cps),
        "family": family,
        "units_per_em": FONT_UNITS_PER_EM,
        "advance": FONT_UNITS_PER_EM,
        "svg_manifest_sha256": digest(svg_dir / "manifest.json"),
        "fontforge_version": ff_version,
        "backend": "FontForge circular stroke + native Change Weight",
        "outline_format": "CFF (static OTF) / CFF2 (variable OTF)",
        "weight_derivation": WEIGHT_DERIVATION,
        "stroke": {
            "base_width": WIDTHS[1],
            "nib": "circular",
            "cap": "round",
            "join": "round",
            "accuracy": 0.05,
            "extrema": False,
            "simplify": False,
            "removeoverlap": "none",
        },
        "axis": {"tag": "wght", "minimum": 300, "default": 400, "maximum": 700},
        "pen_widths": dict(zip(map(str, WEIGHTS), WIDTHS)),
        "centerline_bezier_fit": {
            "algorithm": "Schneider-style least-squares cubic fitting",
            "input_vertex_error_target": 0.4,
            "corner_turn_degrees": 55.0,
            "source_svg_rewritten": False,
        },
        "variable_outline": "CFF2 cubic CharStrings",
        "topology_policy": "native FontForge output only; no post-hoc topology normalization; fail-fast",
        "chunk_size": chunk_size,
        "elapsed_seconds": time.monotonic() - started,
        "chunks": reports,
        "files": [
            {"name": str(path.relative_to(output)), "bytes": path.stat().st_size, "sha256": digest(path)}
            for path in files
        ],
    }
    atomic(output / "build-manifest.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--svg-dir", type=Path, default=Path("svg"))
    parser.add_argument("--output", type=Path, default=Path("build"))
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--family", default="Sealie")
    parser.add_argument("--chunk-size", type=int, default=64)
    parser.add_argument("--no-woff2", action="store_true")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--fontforge", default=DEFAULT_FONTFORGE, help="FontForge executable")
    args = parser.parse_args()
    build(
        args.svg_dir,
        args.output,
        args.cache or args.output / ".build-cache",
        args.family,
        args.chunk_size,
        not args.no_woff2,
        args.workers,
        args.fontforge,
    )


if __name__ == "__main__":
    main()
