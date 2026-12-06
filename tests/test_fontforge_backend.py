"""Tests for direct FontForge Stroke generation and fixed em metrics."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class FakeContour:
    def __init__(self):
        self.commands = []
        self.closed = False

    def moveTo(self, x, y):
        self.commands.append(("moveTo", (x, y)))

    def lineTo(self, x, y):
        self.commands.append(("lineTo", (x, y)))

    def cubicTo(self, control_1, control_2, endpoint):
        self.commands.append(("cubicTo", control_1, control_2, endpoint))

    def dup(self):
        duplicate = FakeContour()
        duplicate.commands = list(self.commands)
        duplicate.closed = self.closed
        return duplicate


class FakeLayer:
    def __init__(self):
        self.contours = []
        self.stroke_call = None
        self.direction_corrected = False

    def __iadd__(self, item):
        if isinstance(item, FakeLayer):
            self.contours.extend(item.contours)
        else:
            self.contours.append(item)
        return self

    def stroke(self, *args, **kwargs):
        self.stroke_call = (args, kwargs)
        self.contours = [FakeContour()]

    def correctDirection(self):
        self.direction_corrected = True

    def __iter__(self):
        return iter(self.contours)


class FakeGlyph:
    def __init__(self):
        self.width = 0
        self.layer = None
        self.layer_index = None

    def setLayer(self, layer, index):
        self.layer = layer
        self.layer_index = index


class FakeFont:
    def __init__(self):
        self.ascent = 800
        self.descent = 200
        self.created_glyphs = []
        self.generated_path = None
        self.closed = False

    @property
    def em(self):
        return self.ascent + self.descent

    @em.setter
    def em(self, new_em):
        old_em = self.ascent + self.descent
        old_descent = self.descent
        self.descent = round(int(new_em) * old_descent / old_em)
        self.ascent = int(new_em) - self.descent

    def createChar(self, _codepoint, _name):
        glyph = FakeGlyph()
        self.created_glyphs.append(glyph)
        return glyph

    def generate(self, path, flags=()):
        self.generated_path = Path(path)
        self.generated_path.write_bytes(b"fake-cff-otf")
        self.generation_flags = flags

    def close(self):
        self.closed = True


class FontForgeBackendTests(unittest.TestCase):
    @staticmethod
    def load_backend():
        fake_fontforge = types.ModuleType("fontforge")
        fake_fontforge.font = FakeFont
        fake_fontforge.layer = lambda *_args: FakeLayer()
        fake_fontforge.contour = lambda *_args: FakeContour()
        fake_fontforge.version = lambda: "FakeFontForge"
        path = ROOT / "tools" / "fontforge_backend.py"
        spec = importlib.util.spec_from_file_location("fontforge_backend_test", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"fontforge": fake_fontforge}):
            spec.loader.exec_module(module)
        return module

    def test_internal_ascent_and_descent_sum_to_fixed_1024_upm(self):
        backend = self.load_backend()
        font = backend.configure_font("Sealie", "Regular", 400, 1024, 896, 192)
        self.assertEqual(font.em, 1024)
        self.assertEqual((font.ascent, font.descent), (832, 192))
        self.assertEqual((font.hhea_ascent, font.hhea_descent), (896, -192))
        self.assertEqual((font.os2_typoascent, font.os2_typodescent), (896, -192))

    def test_backend_rejects_non_1024_em_input(self):
        backend = self.load_backend()
        with self.assertRaisesRegex(ValueError, "requires unitsPerEm 1024"):
            backend.configure_font("Sealie", "Regular", 400, 1088, 896, 192)

    def test_stroke_uses_native_non_union_settings(self):
        backend = self.load_backend()
        layer = backend.stroked_path({
            "start": [10, 20],
            "segments": [
                {"kind": "line", "end": [30, 40]},
                {
                    "kind": "cubic",
                    "control_1": [40, 50],
                    "control_2": [50, 60],
                    "end": [70, 80],
                },
            ],
            "closed": False,
        }, 30.0)
        args, kwargs = layer.stroke_call
        self.assertEqual(args, ("circular", 30.0))
        self.assertEqual(kwargs, {
            "cap": "round",
            "join": "round",
            "accuracy": 0.05,
            "extrema": False,
            "simplify": False,
            "removeoverlap": "none",
        })
        self.assertTrue(layer.direction_corrected)

    def test_each_source_stroke_is_retained_as_a_separate_contour(self):
        backend = self.load_backend()
        glyph = FakeGlyph()
        stroke = {
            "start": [0, 0],
            "segments": [{"kind": "line", "end": [10, 10]}],
            "closed": False,
        }
        backend.set_glyph_outline(glyph, [stroke, stroke], 30.0)
        self.assertEqual(glyph.layer_index, 1)
        self.assertEqual(glyph.width, 1024)
        self.assertEqual(len(glyph.layer.contours), 2)

    def test_build_master_generates_otf_from_the_requested_stroke_width(self):
        backend = self.load_backend()
        payload = {
            "family": "Sealie",
            "units_per_em": 1024,
            "ascent": 896,
            "descent": 192,
            "glyphs": [{
                "codepoint": 0x3D000,
                "name": "u3D000",
                "strokes": [{
                    "start": [0, 0],
                    "segments": [{"kind": "line", "end": [20, 20]}],
                    "closed": False,
                }],
            }],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = backend.build_master(
                payload,
                {"style": "Light", "weight": 300, "stroke_width": 23.5},
                Path(directory),
            )
            self.assertEqual(output.name, "Light.otf")
            self.assertTrue(output.is_file())
            self.assertEqual(output.read_bytes(), b"fake-cff-otf")


if __name__ == "__main__":
    unittest.main()
