"""One mixed seven-glyph CFF OTF roundtrip, chunk boundary and integrity regression."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from svg_font import build, read_svg, digest, merge_static


class Roundtrip(unittest.TestCase):
    @staticmethod
    def make_fontforge_chunk(
        path, codepoint=0x41, null_outline=False, nonmarkingreturn_width=341,
        units_per_em=1024,
    ):
        glyph_name = f"u{codepoint:05X}"
        order = [".notdef", ".null", "nonmarkingreturn", glyph_name]
        charstrings = {}
        for name in order:
            width = 0 if name == ".null" else (nonmarkingreturn_width if name == "nonmarkingreturn" else 1024)
            pen = T2CharStringPen(width, None, roundTolerance=0)
            if name == ".notdef" or name == glyph_name or (name == ".null" and null_outline):
                pen.moveTo((100, 0))
                pen.lineTo((100, 600))
                pen.lineTo((500, 600))
                pen.lineTo((500, 0))
                pen.closePath()
            charstrings[name] = pen.getCharString()

        builder = FontBuilder(units_per_em, isTTF=False)
        builder.setupGlyphOrder(order)
        builder.setupCharacterMap({codepoint: glyph_name})
        builder.setupCFF(
            "SealieTest-Regular",
            {"FullName": "Sealie Test Regular", "FamilyName": "Sealie Test", "Weight": "Regular"},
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
            "familyName": "Sealie Test",
            "styleName": "Regular",
            "uniqueFontIdentifier": "Sealie Test Regular",
            "fullName": "Sealie Test Regular",
            "psName": "SealieTest-Regular",
            "version": "Version 1.0",
        })
        builder.setupOS2(
            sTypoAscender=896,
            sTypoDescender=-192,
            usWinAscent=896,
            usWinDescent=192,
        )
        builder.setupPost(keepGlyphNames=True)
        builder.setupMaxp()
        builder.font["head"].fontRevision = 1.0
        builder.font["head"].created = builder.font["head"].modified = 3875126400
        builder.font.recalcTimestamp = False
        builder.font.save(path)

    def test_merge_static_rejects_non_1024_upem(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            first = temporary / "first.otf"
            merged = temporary / "merged.otf"
            self.make_fontforge_chunk(first, units_per_em=1088)
            with self.assertRaisesRegex(ValueError, "unexpected unitsPerEm: 1088"):
                merge_static([first], merged, {0x41: "u00041"})

    def test_merge_static_discards_duplicate_fontforge_reserved_blanks(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            first = temporary / "first.otf"
            second = temporary / "second.otf"
            merged = temporary / "merged.otf"
            self.make_fontforge_chunk(first, codepoint=0x41)
            self.make_fontforge_chunk(second, codepoint=0x42)

            expected = {0x41: "u00041", 0x42: "u00042"}
            merge_static([first, second], merged, expected)

            with TTFont(merged) as font:
                self.assertEqual(font.sfntVersion, "OTTO")
                self.assertIn("CFF ", font)
                self.assertNotIn("glyf", font)
                self.assertEqual(font["head"].unitsPerEm, 1024)
                self.assertEqual(font.getGlyphOrder(), [".notdef", "u00041", "u00042"])
                self.assertEqual(font.getBestCmap(), expected)

    def test_merge_static_rejects_nonempty_or_inconsistent_reserved_glyphs(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            first = temporary / "first.otf"
            second = temporary / "second.otf"
            merged = temporary / "merged.otf"
            self.make_fontforge_chunk(first, null_outline=True)
            with self.assertRaisesRegex(ValueError, r"non-empty FontForge reserved glyph: \.null"):
                merge_static([first], merged, {0x41: "u00041"})

            self.make_fontforge_chunk(first, codepoint=0x41)
            self.make_fontforge_chunk(second, codepoint=0x42, nonmarkingreturn_width=340)
            with self.assertRaisesRegex(ValueError, "reserved glyph metrics across chunks: nonmarkingreturn"):
                merge_static([first, second], merged, {0x41: "u00041", 0x42: "u00042"})

    def test_svg_digest_is_independent_of_windows_newline_conversion(self):
        source = ROOT / "tests/sample-svg/U3D000.svg"
        original = source.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            lf = temporary / "U3D000.svg"
            crlf = temporary / "U3D000-crlf.svg"
            cr = temporary / "U3D000-cr.svg"
            lf.write_bytes(original)
            crlf.write_bytes(original.replace(b"\n", b"\r\n"))
            cr.write_bytes(original.replace(b"\n", b"\r"))
            self.assertEqual(digest(lf), digest(crlf))
            self.assertEqual(digest(lf), digest(cr))
            crlf.write_bytes(crlf.read_bytes().replace(b"143.0", b"144.0"))
            self.assertNotEqual(digest(lf), digest(crlf))

    def test_mixed_roundtrip(self):
        svg = ROOT / "tests/sample-svg"
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            report = build(svg, temporary / "a", chunk_size=3)
            build(svg, temporary / "b", chunk_size=3)
            self.assertEqual(report["outline_format"], "CFF cubic OTF")
            self.assertTrue(report["fontforge_version"])
            self.assertEqual(digest(temporary / "a/Regular.otf"), digest(temporary / "b/Regular.otf"))
            self.assertEqual(digest(temporary / "a/Regular.woff2"), digest(temporary / "b/Regular.woff2"))
            with TTFont(temporary / "a/Regular.otf") as font:
                self.assertEqual(font.sfntVersion, "OTTO")
                self.assertIn("CFF ", font)
                self.assertNotIn("glyf", font)
                self.assertEqual(font["head"].unitsPerEm, 1024)
                self.assertEqual(font["OS/2"].usWeightClass, 400)
                expected = {
                    int(row["codepoint"][2:], 16): f"u{int(row['codepoint'][2:], 16):05X}"
                    for row in json.loads((svg / "manifest.json").read_text())["glyphs"]
                }
                self.assertEqual(font.getBestCmap(), expected)
                with TTFont(temporary / "a/Regular.woff2") as web:
                    self.assertEqual(web.getBestCmap(), expected)
                    self.assertIn("CFF ", web)
                    for name in font.getGlyphOrder():
                        left, right = RecordingPen(), RecordingPen()
                        font.getGlyphSet()[name].draw(left)
                        web.getGlyphSet()[name].draw(right)
                        self.assertEqual(left.value, right.value)
                        self.assertEqual(web["hmtx"][name], font["hmtx"][name])

                production = os.environ.get("SEAL_PRODUCTION_REGULAR_OTF")
                if production:
                    with TTFont(production, lazy=True) as old:
                        self.assertIn("CFF ", old)
                        for name in font.getGlyphOrder():
                            left, right = RecordingPen(), RecordingPen()
                            font.getGlyphSet()[name].draw(left)
                            old.getGlyphSet()[name].draw(right)
                            self.assertEqual(left.value, right.value, name)
                            self.assertEqual(font["hmtx"][name], old["hmtx"][name], name)

            edited = temporary / "edited"
            import shutil
            shutil.copytree(svg, edited)
            file = edited / "U3D000.svg"
            file.write_text(file.read_text().replace('30"', '31"'))
            with self.assertRaisesRegex(ValueError, "SVG hash mismatch"):
                build(edited, temporary / "bad")
            with self.assertRaisesRegex(ValueError, "Unsupported group"):
                read_svg(file)


if __name__ == "__main__":
    unittest.main()
