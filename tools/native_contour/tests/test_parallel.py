"""Bounded process supervision and distributed weight artifact contract (synthetic fonts)."""
from pathlib import Path
import contextlib
import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import build_regular as build
from test_weights import SVG, CP
from sealie_bounds import source_bounds
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen


class Scheduler(unittest.TestCase):
    def test_bounded_overlap_and_complete_weight_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); lock=threading.Lock(); barrier=threading.Barrier(2)
            active=peak=0; started=[]
            def worker(svg, prepared, out, ff, weight, **kwargs):
                nonlocal active,peak
                with lock:
                    active+=1;peak=max(peak,active);started.append(weight)
                    first=len(started)<=2
                if first: barrier.wait(timeout=5)
                time.sleep(.02)
                with lock: active-=1
            with patch.object(build,'prepare') as prep, patch.object(build,'build_weight',side_effect=worker), patch.object(build,'finish') as finish:
                build.build(root/'svg',root/'out','fontforge',tuple(build.PROFILES),workers=2)
                prep.assert_called_once();finish.assert_called_once()
            self.assertEqual(peak,2);self.assertEqual(sorted(started),list(build.PROFILES))

    def test_failure_never_finalizes_and_siblings_finish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);completed=[];lock=threading.Lock()
            def worker(svg, prepared, out, ff, weight, **kwargs):
                with lock: completed.append(weight)
                if weight==400: raise ValueError('fixture failure')
            with patch.object(build,'prepare'),patch.object(build,'build_weight',side_effect=worker),patch.object(build,'finish') as finish:
                with self.assertRaisesRegex(ValueError,'400.*fixture failure'):
                    build.build(root/'svg',root/'out','fontforge',tuple(build.PROFILES),workers=5)
                finish.assert_not_called()
            self.assertEqual(sorted(completed),list(build.PROFILES))

    def test_invalid_workers_and_duplicate_weights(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for weights,workers in [((400,),0),((400,),6),((400,400),2)]:
                with self.assertRaises(ValueError): build.build(root/'svg',root/'out','fontforge',weights,workers)
            self.assertFalse((root/'out').exists())


class MatrixAssembly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        cls.root=Path(cls.tmp.name);cls.svg=cls.root/'source';cls.svg.mkdir()
        path=cls.svg/'U3D000.svg';path.write_bytes(SVG)
        build.write_json(cls.svg/'manifest.json',{'glyphs':[{'codepoint':'U+3D000','svg_sha256':build.sha(path)}]})
        cls.prepared=cls.root/'prepared';cls.weights=cls.root/'weights';cls.weights.mkdir()
        actual_run=build.run
        def fake_ff(command,allowed=(0,)):
            args=list(map(str,command))
            if args[0]!='fake-fontforge': return actual_run(command,allowed)
            script=Path(args[2]).name
            if script=='svg_to_ttf.py':
                target=Path(args[4]);target.write_bytes(b'synthetic sfd')
                Path(str(target)+'.timings.csv').write_text('glyph,import_s,status\nU+3D000,0.01,OK\n')
                return 0
            if script=='merge_sfd.py':
                w=int(json.loads(Path(args[3]).read_text())['weight']) if 'weight' in json.loads(Path(args[3]).read_text()) else 400
                style,width=build.profile(w);target=Path(args[4])
                fb=FontBuilder(1024,isTTF=True);fb.setupGlyphOrder(['.notdef','g']);fb.setupCharacterMap({CP:'g'})
                x0,y0,x1,y1=map(round,source_bounds(SVG,CP,width))
                pen=TTGlyphPen(None);pen.moveTo((x0,y0));pen.lineTo((x1,y0));pen.lineTo((x1,y1));pen.lineTo((x0,y1));pen.closePath()
                fb.setupGlyf({'.notdef':TTGlyphPen(None).glyph(),'g':pen.glyph()});fb.setupHorizontalMetrics({'.notdef':(1024,0),'g':(1024,x0)})
                fb.setupHorizontalHeader(ascent=800,descent=-224,lineGap=0)
                fb.setupNameTable({'familyName':'Fixture','styleName':style,'psName':'Fixture-'+style})
                fb.setupOS2(version=4,sTypoAscender=800,sTypoDescender=-224,sTypoLineGap=0,usWinAscent=800,usWinDescent=224,usWeightClass=w,fsSelection=128)
                fb.setupPost();fb.save(target)
                return 0
            raise AssertionError(f'Unexpected fake FontForge script: {script}')
        with patch.object(build,'source_codepoints',return_value=[CP]),patch.object(build,'run',side_effect=fake_ff),contextlib.redirect_stdout(io.StringIO()):
            build.prepare(cls.svg,cls.prepared)
            for w in build.PROFILES: build.build_weight(cls.svg,cls.prepared,cls.weights/(build.ARTIFACT_PREFIX+str(w)),'fake-fontforge',w)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.work=Path(tmp.name)
        self.prep=self.work/'prepared';shutil.copytree(self.prepared,self.prep)
        self.dirs={w:self.work/str(w) for w in build.PROFILES}
        for w,d in self.dirs.items(): shutil.copytree(self.weights/(build.ARTIFACT_PREFIX+str(w)),d)
        self.out=self.work/'final'
        p=patch.object(build,'source_codepoints',return_value=[CP]);p.start();self.addCleanup(p.stop)

    def finish(self):
        with contextlib.redirect_stdout(io.StringIO()): return build.finish(self.svg,self.prep,self.out,self.dirs)

    def test_real_audit_and_font_artifact_assembly(self):
        m=self.finish();self.assertEqual([p['weight'] for p in m['profiles']],list(build.PROFILES))
        self.assertEqual(len(m['files']),10);self.assertEqual(len(m['reports']),29)
        self.assertEqual(m['schema_version'],2);self.assertEqual([r['weight'] for r in m['glyph_parallelism']],list(build.PROFILES));self.assertEqual(build.read_json(self.out/'native-build-manifest.json'),m)
        for row in m['files']+m['reports']: self.assertEqual(build.sha(self.out/row['name']),row['sha256'])
        self.assertFalse((self.out/'svg/U3D000.svg').exists())

    def test_missing_artifact(self):
        shutil.rmtree(self.dirs[700])
        with self.assertRaises(FileNotFoundError): self.finish()
        self.assertFalse((self.out/'native-build-manifest.json').exists())

    def test_mixed_preprocess_identity(self):
        p=self.dirs[500]/'weight-500.json';m=build.read_json(p);m['prepared_manifest_sha256']='0'*64;build.write_json(p,m)
        with self.assertRaisesRegex(ValueError,'preprocess identity mismatch'): self.finish()

    def test_tampered_font(self):
        p=self.dirs[600]/(build.stem(600)+'.ttf');p.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'Artifact identity mismatch'): self.finish()

    def test_wrong_profile(self):
        p=self.dirs[300]/'weight-300.json';m=build.read_json(p);m['profile']['pen_width']=30;build.write_json(p,m)
        with self.assertRaisesRegex(ValueError,'profile mismatch'): self.finish()

    def test_tampered_preprocessing_report(self):
        (self.prep/'svg/preprocess-paths.csv').write_text('changed')
        with self.assertRaisesRegex(ValueError,'Artifact identity mismatch'): self.finish()

    def test_quality_blocked(self):
        p=self.dirs[700]/'weight-700.json';m=build.read_json(p);m['profile']['quality']['status']='blocked';build.write_json(p,m)
        with self.assertRaisesRegex(ValueError,'quality gate failed'): self.finish()


if __name__=='__main__': unittest.main()
