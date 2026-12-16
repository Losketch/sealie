"""Direct release staging: no chunk files or Git writes; audit policy retained."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import prepare_release_assets as release
from native_contour.build_regular import record, sha, write_json


class DirectRelease(unittest.TestCase):
    def test_build_json_writer_uses_lf(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'manifest.json'
            write_json(path, {'glyphs': []})
            data = path.read_bytes()
            self.assertTrue(data.endswith(b'\n'))
            self.assertNotIn(b'\r', data)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source, self.old, self.native = (root/n for n in ('source','normalized','native'))
        for p in (self.source, self.old, self.native): p.mkdir()
        (self.source/'svg').mkdir()
        self.cp = 'U+3D000'
        self.derived = {'glyphs':[{'codepoint':self.cp,'svg_sha256':'a'*64}]}
        write_json(self.source/'svg/manifest.json', self.derived)
        for n in ('LICENSE-OFL.txt','OFL-1.1.txt'): (self.source/n).write_text('test license\n')
        def git(*args): return subprocess.check_output(['git',*args], cwd=self.source, text=True).strip()
        git('init','-q'); git('add','.'); git('-c','user.name=Test','-c','user.email=test@example.org','commit','-qm','fixture')
        self.commit = git('rev-parse','HEAD')
        self.source_hash = sha(self.source/'svg/manifest.json')
        shallow=root/'shallow'
        subprocess.run(['git','clone','-q','--depth','1',self.source.as_uri(),str(shallow)],check=True)
        self.source=shallow
        self.assertEqual(git('rev-parse','--is-shallow-repository'),'true')
        self.out = root/'publish'
        for base, names in ((self.old,release.ORIGINAL),(self.native,release.NATIVE)):
            for n in names: (base/n).write_bytes((b'wOFF' if n.endswith('.woff') else b'\x00\x01\x00\x00') + b'test fixture')
        manifest = self.old/'build-manifest.json'
        write_json(manifest,dict(glyph_count=1,svg_manifest_sha256=self.source_hash,files=[record(self.old/n,self.old) for n in release.ORIGINAL]))
        write_json(self.old/'normalized-build-provenance.json',dict(source_commit=self.commit,source_svg_manifest_sha256=self.source_hash,build_manifest_sha256=sha(manifest)))
        (self.native/'svg').mkdir()
        write_json(self.native/'svg/manifest.json',self.derived)
        write_json(self.native/'svg/preprocess-report.json',dict(source_manifest_sha256=self.source_hash))
        names=['svg/manifest.json','svg/preprocess-report.json',*[release.stem(w)+'.ttf.'+n for w in release.PROFILES for n in ('timings.csv','audit.csv','audit.csv.json','fill.csv','fill.csv.json')]]
        for n in names[2:]: (self.native/n).write_text('test audit fixture')
        self.quality={'status':'needs-review','critical_glyphs':[]}
        self.m=dict(source_commit=self.commit,source_svg_manifest_sha256=self.source_hash,derived_svg_manifest_sha256=sha(self.native/'svg/manifest.json'),glyph_count=1,schema_version=2,status='needs-review',profiles=[dict(weight=w,style=style,pen_width=width,quality=self.quality) for w,(style,width) in release.PROFILES.items()],files=[record(self.native/n,self.native) for n in release.NATIVE],reports=[record(self.native/n,self.native) for n in names])
        self.save_manifest()
        # Unit-test staging, not actual font/audit computation (covered separately).
        for name, kwargs in [('source_codepoints',{'return_value':[0x3D000]}),('evaluate',{'side_effect':lambda *a:self.quality}),('TTFont',{}),('font_identity',{})]:
            obj=patch.object(release,name,**kwargs); obj.start(); self.addCleanup(obj.stop)

    def save_manifest(self): write_json(self.native/'native-build-manifest.json',self.m)

    def stage(self, reason='Reviewed current fixture'):
        release.stage(self.old,self.native,self.out,'v1.4.1',reason,self.source)

    def test_direct_files_and_hashes(self):
        self.stage()
        expected={f'Sealie-{n}' for n in release.ORIGINAL}|set(release.NATIVE)|{'Sealie-NativeContour-build.json','font-hashes.json','LICENSE-OFL.txt','OFL-1.1.txt'}
        self.assertEqual({p.name for p in self.out.iterdir()},expected)
        self.assertTrue(all(p.is_file() for p in self.out.iterdir()))
        hashes=json.loads((self.out/'font-hashes.json').read_text())
        self.assertEqual(hashes['source_commit'],self.commit)
        for row in hashes['files']: release.verify(self.out/row['name'],row)
        review=json.loads((self.out/'Sealie-NativeContour-build.json').read_text())['release_review']
        self.assertEqual(review['release_tag'],'v1.4.1')
        self.assertEqual(review['status'],'accepted')
        self.assertEqual(subprocess.check_output(['git','status','--porcelain'],cwd=self.source),b'')

    def test_missing_review(self):
        with self.assertRaisesRegex(ValueError,'Review flagged'): self.stage('')
        self.assertFalse(self.out.exists())

    def test_wrong_commit(self):
        self.m['source_commit']='f'*40; self.save_manifest()
        with self.assertRaisesRegex(ValueError,'source checkout commit'): self.stage()

    def test_changed_font(self):
        (self.native/release.NATIVE[0]).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'Asset identity mismatch'): self.stage()

    def test_blocked(self):
        self.quality['status']='blocked'; self.save_manifest()
        with self.assertRaisesRegex(ValueError,'quality gate failed'): self.stage()

    def test_missing_weight(self):
        self.m['profiles'].pop(); self.save_manifest()
        with self.assertRaisesRegex(ValueError,'all five Native'): self.stage()

    def test_wrong_width(self):
        self.m['profiles'][0]['pen_width']=30; self.save_manifest()
        with self.assertRaisesRegex(ValueError,'Unexpected Native Contour profile'): self.stage()

    def test_missing_weight_report(self):
        self.m['reports']=[r for r in self.m['reports'] if r['name']!=release.stem(700)+'.ttf.fill.csv']; self.save_manifest()
        with self.assertRaisesRegex(ValueError,'Missing native evidence'): self.stage()

    def test_invalid_format(self):
        n=release.ORIGINAL[0]; (self.old/n).write_bytes(b'bad format')
        p=self.old/'build-manifest.json'; m=json.loads(p.read_text()); m['files'][0]=record(self.old/n,self.old);write_json(p,m)
        q=self.old/'normalized-build-provenance.json'; prov=json.loads(q.read_text());prov['build_manifest_sha256']=sha(p);write_json(q,prov)
        with self.assertRaisesRegex(ValueError,'Invalid font format'): self.stage()
        self.assertFalse(self.out.exists())

if __name__=='__main__': unittest.main()
