"""FontForge stroke expansion and mixed SVG→static/variable roundtrip."""
from pathlib import Path
import json
import shutil
import sys
import tempfile
import unittest

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_normalized_fonts import build, WEIGHTS, STYLES


class NormalizedFonts(unittest.TestCase):
    def test_roundtrip_and_cached_input_integrity(self):
        fixture = ROOT / "tests/sample-svg"
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            cache = folder / "cache"
            first = build(fixture, folder / "a", cache, chunk_size=3, workers=2)
            second = build(fixture, folder / "b", cache, chunk_size=3, workers=2)
            self.assertEqual(first["glyph_count"], 7)
            self.assertEqual(first["backend"], "FontForge circular stroke expansion")
            self.assertTrue(first["fontforge_version"])
            self.assertEqual(first["topology_policy"], "fail-fast; no fallback backend")
            self.assertEqual(
                {record["name"]: record["sha256"] for record in first["files"]},
                {record["name"]: record["sha256"] for record in second["files"]},
            )
            expected = {
                int(row["codepoint"][2:], 16): f"u{int(row['codepoint'][2:], 16):05X}"
                for row in json.loads((fixture / "manifest.json").read_text())["glyphs"]
            }
            with TTFont(folder / "a/Variable.woff") as web:
                self.assertEqual(web.getBestCmap(), expected)
                self.assertEqual(
                    [(axis.axisTag, axis.minValue, axis.defaultValue, axis.maxValue)
                     for axis in web["fvar"].axes],
                    [("wght", 300, 400, 700)],
                )
            for weight, style in zip(WEIGHTS, STYLES):
                with (TTFont(folder / "a/Variable.ttf") as variable,
                      TTFont(folder / "a" / (style + ".ttf")) as master):
                    instance = instantiateVariableFont(variable, {"wght": weight}, inplace=True)
                    self.assertEqual(instance.getBestCmap(), expected)
                    for name in master.getGlyphOrder():
                        direct = master["glyf"][name]
                        actual = instance["glyf"][name]
                        self.assertEqual(direct.endPtsOfContours, actual.endPtsOfContours)
                        self.assertEqual([value & 1 for value in direct.flags],
                                         [value & 1 for value in actual.flags])
                        maximum = max(
                            abs(a - b)
                            for point, other in zip(direct.coordinates, actual.coordinates)
                            for a, b in zip(point, other)
                        )
                        self.assertLessEqual(maximum, 1)
                        self.assertEqual(instance["hmtx"][name][0], 1024)
                        self.assertLessEqual(
                            abs(instance["hmtx"][name][1] - master["hmtx"][name][1]), 1
                        )
                        if weight == 400:
                            self.assertEqual(direct.coordinates, actual.coordinates)

            edited = folder / "edited"
            shutil.copytree(fixture, edited)
            path = edited / "U3D000.svg"
            path.write_text(path.read_text().replace("143.0", "144.0"))
            with self.assertRaisesRegex(ValueError, "Stale SVG manifest"):
                build(edited, folder / "bad", cache, chunk_size=3, workers=2)


if __name__ == "__main__":
    unittest.main()
