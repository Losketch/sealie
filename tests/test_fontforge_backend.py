"""Unit tests for the FontForge backend's fixed em-grid setup."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class FakeFont:
    def __init__(self):
        self.ascent = 800
        self.descent = 200

    @property
    def em(self):
        return self.ascent + self.descent

    @em.setter
    def em(self, new_em):
        old_em = self.ascent + self.descent
        old_descent = self.descent
        self.descent = round(int(new_em) * old_descent / old_em)
        self.ascent = int(new_em) - self.descent


class FontForgeBackendTests(unittest.TestCase):
    @staticmethod
    def load_backend():
        fake_fontforge = types.ModuleType("fontforge")
        fake_fontforge.font = FakeFont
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


if __name__ == "__main__":
    unittest.main()
