"""Launch the FontForge CLI and serialize fitted centerlines for its script."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from bezier_fit import fit_polyline

DEFAULT_FONTFORGE = os.environ.get("SEAL_FONTFORGE", "fontforge")


def serialize_strokes(strokes: list[tuple[list[tuple[float, float]], bool]]) -> list[dict]:
    """Convert reviewed polylines to FontForge cubic-contour instructions."""
    result = []
    for points, closed in strokes:
        points = [(float(x), float(y)) for x, y in points]
        if not points:
            raise ValueError("A source stroke cannot be empty")
        if len(points) == 1 and closed:
            continue

        if len(points) == 1:
            if closed:
                continue
            # A tiny open segment becomes a round-capped dot in FontForge.
            x, y = points[0]
            segments = [(None, None, (x + 0.5, y))]
        else:
            segments = fit_polyline(points, closed=closed)

        commands = []
        for control_1, control_2, endpoint in segments:
            if control_1 is None:
                commands.append({"kind": "line", "end": list(endpoint)})
            else:
                commands.append({
                    "kind": "cubic",
                    "control_1": list(control_1),
                    "control_2": list(control_2),
                    "end": list(endpoint),
                })

        if not commands:
            continue
        result.append({
            "start": list(points[0]),
            "segments": commands,
            "closed": bool(closed),
        })
    return result


def serialize_sources(sources: list[dict]) -> list[dict]:
    glyphs = []
    for source in sources:
        codepoint = int(source["codepoint"])
        glyphs.append({
            "codepoint": codepoint,
            "name": f"u{codepoint:05X}",
            "strokes": serialize_strokes(source["strokes"]),
        })
    return glyphs


def fontforge_version(executable: str = DEFAULT_FONTFORGE) -> str:
    result = subprocess.run(
        [str(executable), "-version"],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return result.stdout.strip()


def build_fontforge(
    sources: list[dict],
    output_dir: Path,
    family: str,
    masters: list[dict],
    executable: str = DEFAULT_FONTFORGE,
) -> list[Path]:
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "family": family,
        "units_per_em": 1024,
        "ascent": 896,
        "descent": 192,
        "masters": masters,
        "glyphs": serialize_sources(sources),
    }
    input_path = output_dir / "fontforge-input.json"
    input_path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    script = Path(__file__).with_name("fontforge_backend.py").resolve()
    subprocess.run(
        [str(executable), "-script", str(script), str(input_path), str(output_dir)],
        check=True,
    )
    return [output_dir / f"{master['style']}.ttf" for master in masters]
