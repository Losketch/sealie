"""Glyph sharding, timing aggregation and FontForge SFD merge contracts."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_regular as build
import merge_sfd
import svg_to_ttf


class Partitioning(unittest.TestCase):
    def make_source(self, root, sizes):
        root.mkdir()
        glyphs=[]
        for cp,size in sizes.items():
            path=root/f'U{cp:05X}.svg'
            path.write_bytes(b'x'*size)
            glyphs.append({'codepoint':f'U+{cp:05X}'})
        build.write_json(root/'manifest.json',{'glyphs':sorted(glyphs,key=lambda row:row['codepoint'])})
        return root

    def test_weighted_contiguous_partition_is_complete_and_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=self.make_source(Path(tmp)/'svg',{
                0x3D000:100,0x3D001:90,0x3D002:80,
                0x3D003:70,0x3D004:60,0x3D005:50,
            })
            cps=list(range(0x3D000,0x3D006))
            shards,loads=build.partition_glyphs(root,cps,3)
            self.assertEqual(shards,build.partition_glyphs(root,cps,3)[0])
            self.assertEqual(sorted(cp for shard in shards for cp in shard),cps)
            self.assertEqual(len({cp for shard in shards for cp in shard}),len(cps))
            self.assertTrue(all(shards[i][-1]+1==shards[i+1][0] for i in range(len(shards)-1)))
            self.assertLess(max(loads)-min(loads),100)

    def test_history_timing_overrides_file_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=self.make_source(Path(tmp)/'svg',{0x3D000:10,0x3D001:100,0x3D002:20,0x3D003:30})
            history=Path(tmp)/'history.csv'
            history.write_text('glyph,import_s\nU+3D000,100\nU+3D001,1\nU+3D002,1\nU+3D003,1\n')
            shards,_=build.partition_glyphs(root,[0x3D000,0x3D001,0x3D002,0x3D003],2,history)
            self.assertIn(0x3D000,shards[0])
            self.assertNotIn(0x3D001,shards[0])

    def test_shard_workers_are_bounded_and_all_jobs_finish(self):
        import threading
        import time
        lock=threading.Lock();barrier=threading.Barrier(2)
        active=peak=0;completed=[]
        items=[dict(index=i,codepoints=[0x3D000+i]) for i in range(4)]
        def worker(item):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
            if item['index']<2: barrier.wait(timeout=5)
            time.sleep(.01)
            with lock:
                active-=1;completed.append(item['index'])
        failures=build.run_shard_jobs(items,2,worker)
        self.assertEqual(failures,[]);self.assertEqual(peak,2);self.assertEqual(sorted(completed),[0,1,2,3])

    def test_shard_failure_does_not_cancel_siblings(self):
        items=[dict(index=i,codepoints=[0x3D000+i]) for i in range(3)]
        completed=[]
        def worker(item):
            completed.append(item['index'])
            if item['index']==1: raise RuntimeError('fixture shard failure')
        failures=build.run_shard_jobs(items,2,worker)
        self.assertEqual(sorted(completed),[0,1,2])
        self.assertEqual([row['shard'] for row in failures],[1])
        self.assertIn('fixture shard failure',failures[0]['error'])

    def test_timing_merge_sorts_and_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a=root/'a.csv';b=root/'b.csv';out=root/'combined.csv'
            a.write_text('glyph,import_s\nU+3D001,0.2\n')
            b.write_text('glyph,import_s\nU+3D000,0.1\n')
            rows,cps=build.combine_shard_timings([a,b],out,[0x3D000,0x3D001])
            self.assertEqual(cps,[0x3D001,0x3D000])
            with out.open(encoding='utf-8-sig') as stream:
                self.assertEqual([r['glyph'] for r in csv.DictReader(stream)],['U+3D000','U+3D001'])
            b.write_text('glyph,import_s\nU+3D001,0.3\n')
            with self.assertRaisesRegex(ValueError,'Duplicate glyphs'):
                build.combine_shard_timings([a,b],out,[0x3D000,0x3D001])

    def test_failure_summary_counts_only_successful_glyphs(self):
        rows=[
            {'glyph':'U+3D000','status':'OK','error':''},
            {'glyph':'U+3D001','status':'ERROR','error':'open or empty output contour'},
        ]
        report=build.summarize_shard_failures(rows,[0x3D000,0x3D001,0x3D002])
        self.assertEqual(report['completed_glyphs'],1)
        self.assertEqual(report['reported_glyphs'],2)
        self.assertEqual(report['expected_glyphs'],3)
        self.assertEqual(report['failed_glyphs'],[{'glyph':'U+3D001','status':'ERROR','error':'open or empty output contour'}])
        self.assertEqual(report['missing_glyphs'],[0x3D002])

    def test_selection_file_accepts_integer_and_u_plus_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'selection.json'
            path.write_text(json.dumps({'codepoints':['U+3D000','3D001',249858]}))
            self.assertEqual(svg_to_ttf.selection_codepoints(path),[0x3D000,0x3D001,0x3D002])


class FakeGlyph:
    def __init__(self, cp, width=1024, name=None):
        self.unicode=cp
        self.width=width
        self.glyphname=name or (f'u{cp:05X}' if cp>=0 else '.notdef')


class FakeFont:
    def __init__(self, glyphs, catalog=None):
        self._glyphs=list(glyphs)
        self.catalog=catalog or {}
        self.em=1024;self.ascent=800;self.descent=224;self.closed=False;self.merged=[]
        self.close_error=None

    def glyphs(self):
        return iter(self._glyphs)

    def mergeFonts(self, source):
        self.merged.append(source)
        existing={g.unicode for g in self._glyphs}
        source_glyphs=source._glyphs if isinstance(source,FakeFont) else self.catalog[str(source)]
        for glyph in source_glyphs:
            if glyph.unicode not in existing:
                self._glyphs.append(glyph)
                existing.add(glyph.unicode)

    def generate(self, path):
        Path(path).write_bytes(b'fake-fontforge-ttf')

    def close(self):
        self.closed=True
        if self.close_error:
            raise RuntimeError(self.close_error)


class FakeFontForge:
    def __init__(self, base_path, base, catalog):
        self.base_path=str(base_path);self.base=base;self.catalog=catalog;self.font=None;self.opened=[]
        self.close_error=None

    def open(self, path):
        path=str(path);self.opened.append(path)
        if path!=self.base_path:
            raise AssertionError(f'Source shards must be merged by filename, not opened as Python font objects: {path}')
        self.font=FakeFont(self.base,self.catalog)
        self.font.close_error=self.close_error
        return self.font


class MergeSFD(unittest.TestCase):
    def test_merges_disjoint_shards_and_checks_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('a.sfd','b.sfd'):(root/name).write_text('fixture')
            expected=[0x3D000,0x3D001,0x3D002]
            manifest={'expected_codepoints':expected,'shards':[
                {'sfd':'a.sfd','codepoints':[0x3D000]},
                {'sfd':'b.sfd','codepoints':[0x3D001,0x3D002]},
            ]}
            path=root/'merge.json';build.write_json(path,manifest)
            catalog={str(root/'b.sfd'):[FakeGlyph(0x3D001),FakeGlyph(0x3D002)]}
            ff=FakeFontForge(root/'a.sfd',[FakeGlyph(-1),FakeGlyph(0x3D000)],catalog)
            output=root/'merged.ttf'
            self.assertEqual(merge_sfd.merge_and_generate(ff,path,output),3)
            self.assertTrue(output.is_file());self.assertEqual(ff.font.merged,[str(root/'b.sfd')]);self.assertEqual(ff.opened,[str(root/'a.sfd')]);self.assertTrue(ff.font.closed)

    def test_close_error_after_generate_is_nonfatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('a.sfd','b.sfd'):(root/name).write_text('fixture')
            expected=[0x3D000,0x3D001]
            manifest={'expected_codepoints':expected,'shards':[
                {'sfd':'a.sfd','codepoints':[0x3D000]},
                {'sfd':'b.sfd','codepoints':[0x3D001]},
            ]}
            path=root/'merge.json';build.write_json(path,manifest)
            catalog={str(root/'b.sfd'):[FakeGlyph(0x3D001)]}
            ff=FakeFontForge(root/'a.sfd',[FakeGlyph(-1),FakeGlyph(0x3D000)],catalog)
            ff.close_error='simulated FontViewClose cleanup error'
            output=root/'merged.ttf'
            self.assertEqual(merge_sfd.merge_and_generate(ff,path,output),2)
            self.assertTrue(output.is_file())

    def test_rejects_overlapping_assignments_before_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('a.sfd','b.sfd'):(root/name).write_text('fixture')
            path=root/'merge.json'
            build.write_json(path,{'expected_codepoints':[0x3D000,0x3D001],
                'shards':[{'sfd':'a.sfd','codepoints':[0x3D000]},
                          {'sfd':'b.sfd','codepoints':[0x3D000,0x3D001]}]})
            ff=FakeFontForge(root/'a.sfd',[],{});output=root/'merged.ttf'
            with self.assertRaisesRegex(ValueError,'incomplete or overlapping'):
                merge_sfd.merge_and_generate(ff,path,output)
            self.assertIsNone(ff.font);self.assertFalse(output.exists())

    def test_rejects_missing_merged_codepoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('a.sfd','b.sfd'):(root/name).write_text('fixture')
            path=root/'merge.json'
            build.write_json(path,{'expected_codepoints':[0x3D000,0x3D001],
                'shards':[{'sfd':'a.sfd','codepoints':[0x3D000]},
                          {'sfd':'b.sfd','codepoints':[0x3D001]}]})
            ff=FakeFontForge(root/'a.sfd',[FakeGlyph(-1),FakeGlyph(0x3D000)],{str(root/'b.sfd'):[]})
            with self.assertRaisesRegex(ValueError,'Shard cmap mismatch'):
                merge_sfd.merge_and_generate(ff,path,root/'merged.ttf')

    def test_rejects_wrong_advance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'a.sfd').write_text('fixture')
            path=root/'merge.json'
            build.write_json(path,{'expected_codepoints':[0x3D000],
                'shards':[{'sfd':'a.sfd','codepoints':[0x3D000]}]})
            ff=FakeFontForge(root/'a.sfd',[FakeGlyph(-1),FakeGlyph(0x3D000,900)],{})
            with self.assertRaisesRegex(ValueError,'advances differ'):
                merge_sfd.merge_and_generate(ff,path,root/'merged.ttf')


if __name__=='__main__':
    unittest.main()
