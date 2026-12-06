"""One mixed seven-glyph roundtrip, chunk boundary and integrity regression."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from svg_font import build, read_svg, raw_records, digest, merge_static


class Roundtrip(unittest.TestCase):
    @staticmethod
    def make_fontforge_chunk(
        path, codepoint=0x41, null_outline=False, nonmarkingreturn_width=341,
        units_per_em=1024,
    ):
        builder = FontBuilder(units_per_em, isTTF=True)
        glyph_name = f"u{codepoint:05X}"
        order = [".notdef", ".null", "nonmarkingreturn", glyph_name]
        builder.setupGlyphOrder(order)
        builder.setupCharacterMap({codepoint: glyph_name})
        glyphs = {}
        for name in order:
            pen = TTGlyphPen(None)
            if name in (".notdef", glyph_name) or (name == ".null" and null_outline):
                pen.moveTo((100, 0))
                pen.lineTo((100, 600))
                pen.lineTo((500, 600))
                pen.lineTo((500, 0))
                pen.closePath()
            glyphs[name] = pen.glyph()
        builder.setupGlyf(glyphs)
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
        builder.setupPost()
        builder.setupMaxp()
        builder.font["head"].fontRevision = 1.0
        builder.font.save(path)

    def test_merge_static_rejects_non_1024_upem(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            first = temporary / "first.ttf"
            merged = temporary / "merged.ttf"
            self.make_fontforge_chunk(first, units_per_em=1088)

            with self.assertRaisesRegex(ValueError, "unexpected unitsPerEm: 1088"):
                merge_static([first], merged, {0x41: "u00041"})

    def test_merge_static_discards_duplicate_fontforge_reserved_blanks(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            first = temporary / "first.ttf"
            second = temporary / "second.ttf"
            merged = temporary / "merged.ttf"
            self.make_fontforge_chunk(first, codepoint=0x41)
            self.make_fontforge_chunk(second, codepoint=0x42)

            expected = {0x41: "u00041", 0x42: "u00042"}
            merge_static([first, second], merged, expected)

            with TTFont(merged) as font:
                self.assertEqual(font["head"].unitsPerEm, 1024)
                self.assertEqual(font.getGlyphOrder(), [".notdef", "u00041", "u00042"])
                self.assertEqual(font.getBestCmap(), expected)

    def test_merge_static_rejects_nonempty_or_inconsistent_reserved_glyphs(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            first = temporary / "first.ttf"
            second = temporary / "second.ttf"
            merged = temporary / "merged.ttf"
            self.make_fontforge_chunk(first, null_outline=True)
            with self.assertRaisesRegex(ValueError, r"non-empty FontForge reserved glyph: \.null"):
                merge_static([first], merged, {0x41: "u00041"})

            self.make_fontforge_chunk(first, codepoint=0x41)
            self.make_fontforge_chunk(second, codepoint=0x42, nonmarkingreturn_width=340)
            with self.assertRaisesRegex(ValueError, "reserved glyph metrics across chunks: nonmarkingreturn"):
                merge_static(
                    [first, second], merged, {0x41: "u00041", 0x42: "u00042"}
                )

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

            changed = crlf.read_bytes().replace(b"143.0", b"144.0")
            crlf.write_bytes(changed)
            self.assertNotEqual(digest(lf), digest(crlf))

    def test_mixed_roundtrip(self):
        svg = ROOT / "tests/sample-svg"
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            report = build(svg, temporary / "a", chunk_size=3)
            build(svg, temporary / "b", chunk_size=3)
            self.assertEqual(report["backend"], "FontForge circular stroke expansion")
            self.assertTrue(report["fontforge_version"])
            self.assertEqual(digest(temporary / "a/Regular.ttf"), digest(temporary / "b/Regular.ttf"))
            self.assertEqual(digest(temporary / "a/Regular.woff2"), digest(temporary / "b/Regular.woff2"))
            with TTFont(temporary / "a/Regular.ttf") as font:
                self.assertEqual(font["head"].unitsPerEm, 1024)
                self.assertEqual(font["OS/2"].usWeightClass, 400)
                expected = {
                    int(row["codepoint"][2:], 16): f"u{int(row['codepoint'][2:], 16):05X}"
                    for row in json.loads((svg / "manifest.json").read_text())["glyphs"]
                }
                self.assertEqual(font.getBestCmap(), expected)
                with TTFont(temporary / "a/Regular.woff2") as web:
                    self.assertEqual(web.getBestCmap(), expected)
                    for name in font.getGlyphOrder():
                        self.assertEqual(
                            web["glyf"][name].getCoordinates(web["glyf"]),
                            font["glyf"][name].getCoordinates(font["glyf"]),
                        )
                        self.assertEqual(web["hmtx"][name], font["hmtx"][name])
                production = os.environ.get("SEAL_PRODUCTION_REGULAR")
                if production:
                    with TTFont(production, lazy=True) as old:
                        raw_records(old)
                        raw_records(font)
                        for name in font.getGlyphOrder():
                            font["glyf"][name].getCoordinates(font["glyf"])
                            old["glyf"][name].getCoordinates(old["glyf"])
                            self.assertEqual(
                                font["glyf"][name].compile(font["glyf"]),
                                old["glyf"][name].compile(old["glyf"]),
                                name,
                            )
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
