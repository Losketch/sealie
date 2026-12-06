"""FontForge CFF OTF masters and CFF2 variable-font roundtrip."""
from pathlib import Path
import json
import shutil
import sys
import tempfile
import unittest

from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_normalized_fonts import build, WEIGHTS, STYLES


def outline_recording(font, name):
    pen = RecordingPen()
    font.getGlyphSet()[name].draw(pen)
    return pen.value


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
            self.assertEqual(first["stroke"], {
                "nib": "circular",
                "cap": "round",
                "join": "round",
                "accuracy": 0.05,
                "extrema": False,
                "simplify": False,
                "removeoverlap": "none",
            })
            self.assertEqual(first["pen_widths"], {
                "300": 23.5, "400": 30.0, "500": 36.5,
                "600": 43.0, "700": 49.5,
            })
            self.assertEqual(first["outline_format"], "CFF (static OTF) / CFF2 (variable OTF)")
            self.assertEqual(first["topology_policy"], "native FontForge output only; no post-hoc topology normalization; fail-fast")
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
                self.assertIn("CFF2", web)
                self.assertNotIn("glyf", web)
                self.assertEqual(
                    [(axis.axisTag, axis.minValue, axis.defaultValue, axis.maxValue)
                     for axis in web["fvar"].axes],
                    [("wght", 300, 400, 700)],
                )
            with TTFont(folder / "a/Variable.otf") as variable:
                self.assertEqual(variable["head"].unitsPerEm, 1024)
                self.assertEqual(len(variable["fvar"].instances), 5)
                self.assertIn("CFF2", variable)
                self.assertNotIn("glyf", variable)

            for weight, style in zip(WEIGHTS, STYLES):
                with (TTFont(folder / "a/Variable.otf") as variable,
                      TTFont(folder / "a" / (style + ".otf")) as master):
                    self.assertIn("CFF ", master)
                    self.assertNotIn("glyf", master)
                    self.assertEqual(master["head"].unitsPerEm, 1024)
                    instance = instantiateVariableFont(variable, {"wght": weight}, inplace=True)
                    self.assertEqual(instance.getBestCmap(), expected)
                    for name in master.getGlyphOrder():
                        self.assertEqual(
                            outline_recording(master, name),
                            outline_recording(instance, name),
                            (style, name),
                        )
                        self.assertEqual(instance["hmtx"][name][0], 1024)
                        self.assertLessEqual(
                            abs(instance["hmtx"][name][1] - master["hmtx"][name][1]), 1
                        )

            edited = folder / "edited"
            shutil.copytree(fixture, edited)
            path = edited / "U3D000.svg"
            path.write_text(path.read_text().replace("143.0", "144.0"))
            with self.assertRaisesRegex(ValueError, "Stale SVG manifest"):
                build(edited, folder / "bad", cache, chunk_size=3, workers=2)


if __name__ == "__main__":
    unittest.main()
