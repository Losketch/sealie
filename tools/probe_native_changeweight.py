#!/usr/bin/env python3
"""Build a small SVG-manifest slice to probe FontForge-native Change Weight."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from fontforge_bridge import DEFAULT_FONTFORGE, fontforge_version
from otf_builder import build_chunk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--svg-dir", type=Path, default=Path("svg"))
    parser.add_argument("--output", type=Path, default=Path("build-native-changeweight-probe"))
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
    version = fontforge_version(args.fontforge)
    report = build_chunk(
        rows,
        svg_dir,
        output,
        args.family,
        args.fontforge,
        version,
    )

    summary = {
        "result": "success",
        "glyph_count": len(rows),
        "first_codepoint": rows[0]["codepoint"],
        "last_codepoint": rows[-1]["codepoint"],
        "fontforge_version": version,
        "output_directory": str(output),
        "files": report["files"],
        "weight_derivation": report["weight_derivation"],
        "topology_policy": report["topology_policy"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
