"""CFF OTF merge, CFF2 variable-font build and deterministic serialization."""
from pathlib import Path
import sys
import tempfile
import unittest

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from cff_font import build_variable_font, merge_cff_chunks, save_webfont
from otf_builder import remove_legacy_ttf_outputs
from svg_font import digest

WEIGHTS = [300, 400, 500, 600, 700]
STYLES = ["Light", "Regular", "Medium", "SemiBold", "Bold"]
EXPECTED = {0x3D000: "u3D000", 0x3D001: "u3D001"}


def make_chunk(path, codepoint, width, weight, style, *, upem=1024,
               null_outline=False, nonmarkingreturn_width=341, curved=False):
    glyph_name = f"u{codepoint:05X}"
    order = [".notdef", ".null", "nonmarkingreturn", glyph_name]
    charstrings = {}
    for name in order:
        advance = 0 if name == ".null" else (
            nonmarkingreturn_width if name == "nonmarkingreturn" else 1024
        )
        pen = T2CharStringPen(advance, None, roundTolerance=0)
        if name == ".notdef":
            pen.moveTo((160, 0))
            pen.lineTo((160, 640))
            pen.lineTo((640, 640))
            pen.lineTo((640, 0))
            pen.closePath()
        elif name == glyph_name or (name == ".null" and null_outline):
            pen.moveTo((100, 100))
            pen.lineTo((100, 600))
            if curved and name == glyph_name:
                pen.curveTo((width - 30, 600), (width, 300), (width, 100))
            else:
                pen.lineTo((width, 600))
                pen.lineTo((width, 100))
            pen.closePath()
        charstrings[name] = pen.getCharString()

    builder = FontBuilder(upem, isTTF=False)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({codepoint: glyph_name})
    builder.setupCFF(
        f"Sealie-{style}",
        {"FullName": f"Sealie {style}", "FamilyName": "Sealie", "Weight": style},
        charstrings,
        {},
    )
    builder.setupHorizontalMetrics({
        ".notdef": (1024, 0),
        ".null": (0, 0),
        "nonmarkingreturn": (nonmarkingreturn_width, 0),
        glyph_name: (1024, 0),
    })
    builder.setupHorizontalHeader(ascent=896, descent=-192, lineGap=0)
    builder.setupNameTable({
        "familyName": "Sealie",
        "styleName": style,
        "uniqueFontIdentifier": f"Sealie {style}",
        "fullName": f"Sealie {style}",
        "psName": f"Sealie-{style}",
        "version": "Version 1.0",
    })
    builder.setupOS2(
        sTypoAscender=896,
        sTypoDescender=-192,
        usWinAscent=896,
        usWinDescent=192,
        usWeightClass=weight,
    )
    builder.setupPost(keepGlyphNames=True)
    builder.setupMaxp()
    builder.font["head"].created = builder.font["head"].modified = 3875126400
    builder.font.recalcTimestamp = False
    builder.font.save(path)


def recording(font, name):
    pen = RecordingPen()
    font.getGlyphSet()[name].draw(pen)
    return pen.value


class CFFFontTests(unittest.TestCase):
    def test_merge_static_cff_chunks_and_repeatability(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first = folder / "chunk-a.otf"
            second = folder / "chunk-b.otf"
            self.make_chunks(first, second)
            a = folder / "Regular-a.otf"
            b = folder / "Regular-b.otf"
            merge_cff_chunks([first, second], a, EXPECTED, style="Regular", weight=400)
            merge_cff_chunks([first, second], b, EXPECTED, style="Regular", weight=400)
            self.assertEqual(digest(a), digest(b))
            with TTFont(a) as font:
                self.assertEqual(font.sfntVersion, "OTTO")
                self.assertIn("CFF ", font)
                self.assertNotIn("CFF2", font)
                self.assertNotIn("glyf", font)
                self.assertEqual(font["head"].unitsPerEm, 1024)
                self.assertEqual(font.getBestCmap(), EXPECTED)
                self.assertEqual(font.getGlyphOrder(), [".notdef", "u3D000", "u3D001"])
                self.assertEqual(font["hmtx"]["u3D000"][0], 1024)

    def test_reserved_glyph_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first, second = folder / "a.otf", folder / "b.otf"
            make_chunk(first, 0x3D000, 450, 400, "Regular", null_outline=True)
            with self.assertRaisesRegex(ValueError, r"non-empty FontForge reserved glyph: \.null"):
                merge_cff_chunks([first], folder / "bad.otf", {0x3D000: "u3D000"})

            make_chunk(first, 0x3D000, 450, 400, "Regular")
            make_chunk(second, 0x3D001, 480, 400, "Regular", nonmarkingreturn_width=340)
            with self.assertRaisesRegex(ValueError, "reserved glyph metrics across chunks: nonmarkingreturn"):
                merge_cff_chunks(
                    [first, second], folder / "bad.otf", EXPECTED, style="Regular", weight=400
                )

    def test_variable_cff2_instances_match_all_static_masters(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            masters = []
            for weight, style, width in zip(WEIGHTS, STYLES, [400, 450, 500, 550, 600]):
                first = folder / f"{style}-a.otf"
                second = folder / f"{style}-b.otf"
                make_chunk(first, 0x3D000, width, weight, style)
                make_chunk(second, 0x3D001, width + 30, weight, style)
                master = folder / f"{style}.otf"
                merge_cff_chunks([first, second], master, EXPECTED, style=style, weight=weight)
                masters.append(master)

            variable_path = folder / "Variable.otf"
            variable_repeat = folder / "Variable-repeat.otf"
            build_variable_font(masters, variable_path)
            build_variable_font(masters, variable_repeat)
            self.assertEqual(digest(variable_path), digest(variable_repeat))
            with TTFont(variable_path) as variable:
                self.assertEqual(variable.sfntVersion, "OTTO")
                self.assertIn("CFF2", variable)
                self.assertNotIn("CFF ", variable)
                self.assertNotIn("glyf", variable)
                self.assertEqual(variable["head"].unitsPerEm, 1024)
                self.assertEqual(len(variable["fvar"].instances), 5)

            for weight, master_path in zip(WEIGHTS, masters):
                with TTFont(variable_path) as variable, TTFont(master_path) as master:
                    instance = instantiateVariableFont(variable, {"wght": weight}, inplace=True)
                    self.assertEqual(instance.getBestCmap(), EXPECTED)
                    for name in master.getGlyphOrder():
                        self.assertEqual(recording(master, name), recording(instance, name))
                        self.assertEqual(instance["hmtx"][name][0], 1024)

            save_webfont(variable_path, folder / "Variable.woff", "woff")
            save_webfont(variable_path, folder / "Variable-repeat.woff", "woff")
            self.assertEqual(digest(folder / "Variable.woff"), digest(folder / "Variable-repeat.woff"))
            save_webfont(variable_path, folder / "Variable.woff2", "woff2")
            with TTFont(folder / "Variable.woff") as web:
                self.assertIn("CFF2", web)
            with TTFont(folder / "Variable.woff2") as web:
                self.assertIn("CFF2", web)

    def test_variable_cff2_accepts_fontforge_reserved_blank_glyphs(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            masters = []
            for weight, style, width in zip(WEIGHTS, STYLES, [400, 450, 500, 550, 600]):
                path = folder / f"{style}.otf"
                make_chunk(path, 0x3D000, width, weight, style)
                masters.append(path)
            variable_path = folder / "Variable.otf"
            build_variable_font(masters, variable_path)
            with TTFont(variable_path) as variable:
                self.assertIn("CFF2", variable)
                self.assertIn(".null", variable.getGlyphOrder())
                self.assertIn("nonmarkingreturn", variable.getGlyphOrder())

    def test_variable_cff2_rejects_incompatible_cubic_topology(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            masters = []
            for weight, style, width in zip(WEIGHTS, STYLES, [400, 450, 500, 550, 600]):
                first = folder / f"{style}-a.otf"
                second = folder / f"{style}-b.otf"
                make_chunk(first, 0x3D000, width, weight, style, curved=(style == "Bold"))
                make_chunk(second, 0x3D001, width + 30, weight, style)
                master = folder / f"{style}.otf"
                merge_cff_chunks([first, second], master, EXPECTED, style=style, weight=weight)
                masters.append(master)
            with self.assertRaisesRegex(ValueError, "CFF2 variable-font topology/build failure"):
                build_variable_font(masters, folder / "Variable.otf")

    def test_remove_only_known_legacy_ttf_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            legacy = [f"{style}.ttf" for style in STYLES] + ["Variable.ttf"]
            for name in legacy + ["custom.ttf", "Regular.otf"]:
                (folder / name).write_bytes(b"fixture")

            removed = remove_legacy_ttf_outputs(folder)

            self.assertEqual({path.name for path in removed}, set(legacy))
            self.assertTrue((folder / "custom.ttf").is_file())
            self.assertTrue((folder / "Regular.otf").is_file())

    def test_merge_rejects_non_1024_upm(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source = folder / "wrong-upm.otf"
            make_chunk(source, 0x3D000, 450, 400, "Regular", upem=1088)
            with self.assertRaisesRegex(ValueError, "unexpected unitsPerEm: 1088"):
                merge_cff_chunks([source], folder / "merged.otf", {0x3D000: "u3D000"})

    @staticmethod
    def make_chunks(first, second):
        make_chunk(first, 0x3D000, 450, 400, "Regular")
        make_chunk(second, 0x3D001, 480, 400, "Regular")


if __name__ == "__main__":
    unittest.main()
