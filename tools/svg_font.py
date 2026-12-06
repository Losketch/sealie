#!/usr/bin/env python3
"""Standalone exact centerline SVG -> FontForge-expanded Regular CFF OTF."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

import fontTools
from fontTools.ttLib import TTFont

from cff_font import FONT_UNITS_PER_EM, merge_cff_chunks, save_webfont
from centerline_geometry import codepoint_number
from fontforge_bridge import DEFAULT_FONTFORGE, build_fontforge, fontforge_version

NS = "{http://www.w3.org/2000/svg}"
TRANSFORM = "matrix(1 0 0 -1 0 832)"


def digest(path):
    """Hash SVG source independently of Git's Windows newline conversion."""
    path = Path(path)
    data = path.read_bytes()
    if path.suffix.lower() == ".svg":
        data = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def write_if_changed(path, data):
    path = Path(path)
    if path.exists() and path.read_bytes() == data:
        return False
    atomic(path, data)
    return True


def read_svg(path):
    path = Path(path)
    root = ET.fromstring(path.read_bytes())
    if root.tag != NS + "svg" or root.get("viewBox") != "0 0 1024 1024":
        raise ValueError("Expected 1024 SVG viewBox")
    cp = codepoint_number(root.attrib["data-codepoint"])
    if path.stem != f"U{cp:05X}":
        raise ValueError("SVG filename/codepoint mismatch")
    if set(root.attrib) - {"viewBox", "data-codepoint", "data-advance", "data-schema"}:
        raise ValueError("Unsupported root SVG attributes")
    if root.get("data-advance") != "1024" or root.get("data-schema") != "seal-centerline-1":
        raise ValueError("Unsupported SVG schema/advance")

    children = list(root)
    if len(children) != 1:
        raise ValueError("Expected one centerline group")
    group = children[0]
    expected = {
        "transform": TRANSFORM,
        "fill": "none",
        "stroke": "#000",
        "stroke-width": "30",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
    }
    if group.tag != NS + "g" or group.attrib != expected:
        raise ValueError("Unsupported group transform/stroke attributes")

    strokes = []
    token = re.compile(r"[MLZ]|[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
    for node in group:
        if node.tag != NS + "path" or set(node.attrib) - {"id", "d"}:
            raise ValueError("Only untransformed M/L/Z paths supported")
        text = node.attrib["d"]
        tokens = token.findall(text)
        if token.sub("", text).strip(" ,\t\n\r"):
            raise ValueError("Unsupported path command")
        if not tokens or tokens[0] != "M":
            raise ValueError("Path must begin M")
        points, index, closed = [], 0, False
        while index < len(tokens):
            command = tokens[index]
            index += 1
            if command == "Z":
                if index != len(tokens):
                    raise ValueError("Z must terminate path")
                closed = True
                break
            if command not in ("M", "L") or (command == "M" and points):
                raise ValueError("One subpath per stroke required")
            if index + 1 >= len(tokens):
                raise ValueError("Incomplete point")
            x, y = float(tokens[index]), float(tokens[index + 1])
            index += 2
            if not math.isfinite(x + y):
                raise ValueError("Nonfinite coordinate")
            points.append((x, y))
        if not points:
            raise ValueError("Empty stroke")
        strokes.append((points, closed))
    if not strokes:
        raise ValueError("Empty glyph")
    return {"codepoint": cp, "width": 30.0, "strokes": strokes}


def merge_static(paths, target, expected, family="Panorama Gothic Seal Individual"):
    """Merge CFF OTF chunks, retaining cubic outlines and one set of blanks."""
    return merge_cff_chunks(paths, target, expected, family, "Regular", 400)


def build(
    svg_dir,
    output,
    family="Panorama Gothic Seal Individual",
    chunk_size=64,
    woff2=True,
    fontforge_executable=DEFAULT_FONTFORGE,
):
    svg_dir, output = Path(svg_dir), Path(output)
    if not 1 <= chunk_size <= 64:
        raise ValueError("Chunk size must be 1..64")
    ff_version = fontforge_version(fontforge_executable)
    manifest = json.loads((svg_dir / "manifest.json").read_bytes())
    rows = manifest["glyphs"]
    if not rows:
        raise ValueError("Empty SVG manifest")
    cps = [codepoint_number(row["codepoint"]) for row in rows]
    if cps != sorted(set(cps)):
        raise ValueError("Manifest must have unique sorted codepoints")
    expected = {cp: f"u{cp:05X}" for cp in cps}
    output.mkdir(parents=True, exist_ok=True)
    # Avoid leaving the previous standalone TrueType output beside the OTF.
    (output / "Regular.ttf").unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix=".svg-build-", dir=output) as temporary:
        temporary = Path(temporary)
        paths = []
        for start in range(0, len(rows), chunk_size):
            sources = []
            selected = rows[start:start + chunk_size]
            for row, cp in zip(selected, cps[start:start + chunk_size]):
                path = svg_dir / f"U{cp:05X}.svg"
                if digest(path) != row["svg_sha256"]:
                    raise ValueError(
                        f"SVG hash mismatch: {path.name}; refresh manifest after intentional edits"
                    )
                source = read_svg(path)
                if source["codepoint"] != cp:
                    raise ValueError("Manifest/codepoint mismatch")
                sources.append(source)
            chunk_dir = temporary / f"chunk-{start:05}"
            generated = build_fontforge(
                sources,
                chunk_dir,
                family,
                [{"style": "Regular", "weight": 400, "stroke_width": 30.0}],
                executable=fontforge_executable,
            )
            paths.extend(generated)

        target = temporary / "Regular.otf"
        merge_static(paths, target, expected, family)
        files = {"Regular.otf": digest(target)}
        if woff2:
            save_webfont(target, temporary / "Regular.woff2", "woff2")
            files["Regular.woff2"] = digest(temporary / "Regular.woff2")

        backend_files = (
            Path(__file__),
            Path(__file__).with_name("fontforge_bridge.py"),
            Path(__file__).with_name("fontforge_backend.py"),
            Path(__file__).with_name("centerline_geometry.py"),
            Path(__file__).with_name("bezier_fit.py"),
            Path(__file__).with_name("cff_font.py"),
        )
        report = {
            "schema_version": 2,
            "glyph_count": len(rows),
            "family": family,
            "units_per_em": FONT_UNITS_PER_EM,
            "advance": FONT_UNITS_PER_EM,
            "chunk_size": chunk_size,
            "fonttools": fontTools.__version__,
            "fontforge_version": ff_version,
            "backend": "FontForge circular stroke expansion",
            "outline_format": "CFF cubic OTF",
            "svg_manifest_sha256": digest(svg_dir / "manifest.json"),
            "code_sha256": {path.name: digest(path) for path in backend_files},
            "files": files,
        }
        for name in files:
            atomic(output / name, (temporary / name).read_bytes())
        atomic(output / "build-manifest.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def refresh(svg_dir):
    path = Path(svg_dir) / "manifest.json"
    data = json.loads(path.read_bytes())
    for row in data["glyphs"]:
        cp = codepoint_number(row["codepoint"])
        file = path.parent / f"U{cp:05X}.svg"
        read_svg(file)
        row["svg_sha256"] = digest(file)
    atomic(path, (json.dumps(data, indent=2) + "\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--svg-dir", type=Path, default=Path("svg"))
    parser.add_argument("--output", type=Path, default=Path("fonts"))
    parser.add_argument("--family", default="Panorama Gothic Seal Individual")
    parser.add_argument("--chunk-size", type=int, default=64)
    parser.add_argument("--refresh-manifest", action="store_true")
    parser.add_argument("--no-woff2", action="store_true")
    parser.add_argument("--fontforge", default=DEFAULT_FONTFORGE, help="FontForge executable")
    args = parser.parse_args()
    if args.refresh_manifest:
        refresh(args.svg_dir)
    else:
        print(json.dumps(
            build(args.svg_dir, args.output, args.family, args.chunk_size, not args.no_woff2, args.fontforge),
            indent=2,
        ))
