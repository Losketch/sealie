#!/usr/bin/env python3
"""Standalone exact centerline SVG -> FontForge-expanded Regular TTF/WOFF2."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

import fontTools
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._g_l_y_f import Glyph

from centerline_geometry import codepoint_number
from fontforge_bridge import DEFAULT_FONTFORGE, build_fontforge, fontforge_version

NS = "{http://www.w3.org/2000/svg}"
TRANSFORM = "matrix(1 0 0 -1 0 832)"
FONTFORGE_RESERVED_GLYPHS = frozenset((".null", "nonmarkingreturn"))


def digest(path):
    """Hash SVG source independently of Git's Windows newline conversion.

    Manifests are generated from LF-normalized repository content. Git for
    Windows may check SVG files out with CRLF (core.autocrlf); normalize line
    endings before hashing so identical SVG source has the same digest on
    Windows, macOS and Linux. Non-SVG files retain byte-exact hashing.
    """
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


def raw_records(font):
    offsets = font["loca"].locations
    raw = font.getTableData("glyf")
    order = font.getGlyphOrder()
    return {name: raw[offsets[index]:offsets[index + 1]] for index, name in enumerate(order)}


def merge_static(paths, target, expected):
    """Retain serialized glyphs; never globally expand completed chunks."""
    first = TTFont(paths[0], recalcBBoxes=False, recalcTimestamp=False)
    for tag in ("glyf", "hmtx", "cmap", "maxp"):
        first[tag]
    if first["head"].unitsPerEm != 1024:
        raise ValueError(
            f"FontForge output has unexpected unitsPerEm: "
            f"{first['head'].unitsPerEm} (expected 1024)"
        )
    records, metrics, cmap, maximum, horizontal, bounds = {}, {}, {}, {}, {}, []
    reserved_metrics = {}
    for path in paths:
        with TTFont(path, lazy=True, recalcBBoxes=False, recalcTimestamp=False) as font:
            if font["head"].unitsPerEm != first["head"].unitsPerEm:
                raise ValueError(
                    f"Inconsistent unitsPerEm across FontForge chunks: "
                    f"{font['head'].unitsPerEm} != {first['head'].unitsPerEm}"
                )
            if "gvar" in font or "HVAR" in font:
                raise ValueError("Only static fonts supported")
            if font["hhea"].lineGap != first["hhea"].lineGap:
                raise ValueError("Inconsistent line gap")
            if font.getTableData("name") != first.getTableData("name"):
                raise ValueError("Inconsistent names")
            for name, raw in raw_records(font).items():
                if len(raw) >= 2 and struct.unpack(">h", raw[:2])[0] < 0:
                    raise ValueError("Composites unsupported")
                metric = font["hmtx"][name]
                if name in FONTFORGE_RESERVED_GLYPHS:
                    # FontForge reserves GID 1/2 for these auto-generated
                    # blanks in every independently generated TTF chunk.
                    # They are not part of the SVG manifest repertoire and are
                    # omitted from the merged font, but must remain blank and
                    # metrically consistent across chunks.
                    if raw:
                        raise ValueError(
                            "Unexpected non-empty FontForge reserved glyph: " + name
                        )
                    previous = reserved_metrics.setdefault(name, metric)
                    if previous != metric:
                        raise ValueError(
                            "Inconsistent FontForge reserved glyph metrics across chunks: "
                            + name
                        )
                    continue
                if name == ".notdef" and name in records:
                    # Keep the first chunk's single .notdef in the final font.
                    continue
                if name in records:
                    raise ValueError("Duplicate glyph across chunks: " + name)
                records[name], metrics[name] = raw, metric
            for cp, name in font.getBestCmap().items():
                if cp in cmap:
                    raise ValueError("Duplicate codepoint")
                cmap[cp] = name
            bounds.append([getattr(font["head"], key) for key in ("xMin", "yMin", "xMax", "yMax")])
            for key, value in vars(font["maxp"]).items():
                if key.startswith("max") and isinstance(value, int):
                    maximum[key] = max(maximum.get(key, 0), value)
            for key in ("advanceWidthMax", "minLeftSideBearing", "minRightSideBearing", "xMaxExtent", "ascent", "descent"):
                value = getattr(font["hhea"], key)
                horizontal[key] = (min if key.startswith("min") or key == "descent" else max)(
                    horizontal.get(key, value), value
                )

    if cmap != expected:
        raise ValueError("Merged cmap differs from SVG manifest")
    order = [".notdef"] + [cmap[cp] for cp in sorted(cmap)]
    if set(order) != set(records):
        raise ValueError("Unexpected glyphs")
    first.setGlyphOrder(order)
    first["glyf"].glyphOrder = order
    first["glyf"].glyphs = {name: Glyph(data=records[name]) for name in order}
    first["hmtx"].metrics = metrics
    first["maxp"].numGlyphs = len(order)
    for key, value in maximum.items():
        setattr(first["maxp"], key, value)
    for key, value in horizontal.items():
        setattr(first["hhea"], key, value)
    for index, key in enumerate(("xMin", "yMin", "xMax", "yMax")):
        setattr(first["head"], key, (min if index < 2 else max)(item[index] for item in bounds))
    for table in first["cmap"].tables:
        if table.isUnicode():
            table.ensureDecompiled()
            table.data = None
            table.cmap = {
                cp: name for cp, name in cmap.items()
                if table.format in (12, 13) or cp <= 65535
            }
    os2 = first["OS/2"]
    os2.sTypoAscender = horizontal["ascent"]
    os2.sTypoDescender = horizontal["descent"]
    os2.usWinAscent = horizontal["ascent"]
    os2.usWinDescent = -horizontal["descent"]
    os2.recalcUnicodeRanges(first)
    os2.recalcAvgCharWidth(first)
    os2.usFirstCharIndex = min(min(cmap), 65535)
    os2.usLastCharIndex = min(max(cmap), 65535)
    first["head"].created = first["head"].modified = 3875126400
    first["head"].fontRevision = 1.4
    first.recalcTimestamp = False
    first.save(target)
    first.close()

    with TTFont(target, lazy=True) as check:
        if (check.getBestCmap() != expected or check.getGlyphOrder() != order
                or check["hmtx"].metrics != metrics or raw_records(check) != records):
            raise ValueError("Serialized readback mismatch")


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

    with tempfile.TemporaryDirectory(prefix=".svg-build-", dir=output) as temporary:
        temporary = Path(temporary)
        paths = []
        for start in range(0, len(rows), chunk_size):
            sources = []
            for row, cp in zip(rows[start:start + chunk_size], cps[start:start + chunk_size]):
                path = svg_dir / f"U{cp:05X}.svg"
                if digest(path) != row["svg_sha256"]:
                    raise ValueError(f"SVG hash mismatch: {path.name}; refresh manifest after intentional edits")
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

        target = temporary / "Regular.ttf"
        merge_static(paths, target, expected)
        files = {"Regular.ttf": digest(target)}
        if woff2:
            with TTFont(target, recalcBBoxes=False, recalcTimestamp=False) as font:
                font.flavor = "woff2"
                font.save(temporary / "Regular.woff2")
            with TTFont(temporary / "Regular.woff2") as check:
                if check.getBestCmap() != expected:
                    raise ValueError("WOFF2 cmap mismatch")
            files["Regular.woff2"] = digest(temporary / "Regular.woff2")

        backend_files = (
            Path(__file__),
            Path(__file__).with_name("fontforge_bridge.py"),
            Path(__file__).with_name("fontforge_backend.py"),
            Path(__file__).with_name("centerline_geometry.py"),
            Path(__file__).with_name("bezier_fit.py"),
        )
        report = {
            "schema_version": 1,
            "glyph_count": len(rows),
            "family": family,
            "units_per_em": 1024,
            "weight": 400,
            "pen_width": 30,
            "chunk_size": chunk_size,
            "fonttools": fontTools.__version__,
            "fontforge_version": ff_version,
            "backend": "FontForge circular stroke expansion",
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
