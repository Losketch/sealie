import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_regular import evaluate, source_codepoints


class IntegrationPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cp = 'U+3D000'
        self.bounds = self.root/'bounds.csv'
        self.fill = self.root/'fill.csv'
        self.derived = self.root/'manifest.json'
        self.derived.write_text(json.dumps({'glyphs':[{'codepoint':self.cp,'svg_sha256':'a'*64}]}))

    def csv(self, path, row, summary):
        with path.open('w', newline='') as f:
            wr=csv.DictWriter(f, fieldnames=list(row)); wr.writeheader();wr.writerow(row)
        Path(str(path)+'.json').write_text(json.dumps(summary))

    def fixture(self, *, area=0, bounds='OK', advance=1024, fill_error=False, digest='a'*64):
        self.csv(self.bounds,dict(glyph=self.cp,status=bounds,advance=advance,stored_bounds='[0,0,1024,700]',bounds_error=0,svg_sha256=digest),
                 dict(missing=[],extra=[],issues=[],flagged_glyphs=[] if bounds=='OK' else [self.cp],passed=bounds=='OK'))
        status='ERROR' if fill_error else 'CHECK' if area>=4 else 'OK'
        self.csv(self.fill,dict(glyph=self.cp,status=status,deep_extra_area=area,deep_missing_area=0,raw_difference_pct=2,svg_sha256=digest),
                 dict(checked=1,flagged=[] if status=='OK' else [self.cp],passed=status=='OK'))

    def quality(self): return evaluate(self.bounds,self.fill,[0x3D000],self.derived)

    def test_clean(self):
        self.fixture(); self.assertEqual(self.quality()['status'],'passed')

    def test_review_preserved(self):
        self.fixture(area=220,bounds='CHECK'); q=self.quality()
        self.assertEqual(q['status'],'needs-review'); self.assertEqual(q['review_glyphs'],[self.cp]);self.assertFalse(q['automatic_bounds_passed'])

    def test_critical(self):
        self.fixture(area=1000);self.assertEqual(self.quality()['status'],'blocked')

    def test_advance_failure(self):
        self.fixture(advance=1000)
        with self.assertRaises(ValueError): self.quality()

    def test_fill_error(self):
        self.fixture(fill_error=True)
        with self.assertRaises(ValueError): self.quality()

    def test_hash_mismatch(self):
        self.fixture(digest='b'*64)
        with self.assertRaises(ValueError): self.quality()

    def test_repertoire(self):
        self.assertEqual(len(source_codepoints({'glyphs':[{'codepoint':f'U+{cp:X}'} for cp in range(0x3D000,0x3FC40)]})),11328)
        with self.assertRaises(ValueError): source_codepoints({'glyphs':[]})


if __name__=='__main__': unittest.main()
