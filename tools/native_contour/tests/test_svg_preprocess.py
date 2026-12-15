import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location('svg_preprocess', Path(__file__).resolve().parents[1]/'tools/svg_preprocess.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def svg(cp, *paths):
    root = ET.Element(m.NS+'svg', {'viewBox':'0 0 1024 1024', 'data-codepoint':f'U+{cp:05X}', 'data-advance':'1024', 'data-schema':'seal-centerline-1'})
    group = ET.SubElement(root,m.NS+'g',m.GROUP)
    for i,d in enumerate(paths,1):
        ET.SubElement(group,m.NS+'path',{'id':f'stroke-{i}','d':d})
    return ET.tostring(root,encoding='utf-8')


class TestPreprocess(unittest.TestCase):
    def test_line(self):
        self.assertEqual(m.simplify([(0,0),(1,0.1),(2,0)],.4)[0],[0,2])
    def test_corner(self):
        self.assertEqual(m.simplify([(0,0),(1,1),(2,0)],.4)[0],[0,1,2])
    def test_reverse(self):
        self.assertEqual(m.simplify([(0,0),(2,0),(1,0)],.4)[0],[0,1,2])
    def test_loop(self):
        pts=[(0,0),(0,4),(4,4),(4,0),(0,0)]
        self.assertEqual(m.simplify(pts,10)[2],'loop-fallback')
    def test_open_seam(self):
        data=svg(0x3D000,'M 0 0 L 2 0.1 L 4 0 L 4 4 L 0 0')
        out,stats=m.preprocess(data,0x3D000,.4,normalize_closed_paths=False)
        self.assertTrue(stats[0]['endpoint_coincident'])
        self.assertFalse(stats[0]['svg_closed'])
        self.assertNotIn(' Z',ET.fromstring(out)[0][0].get('d'))
    def test_default_normalizes_open_seam(self):
        data=svg(0x3D000,'M 0 0 L 2 0.1 L 4 0 L 4 4 L 0 0')
        out,stats=m.preprocess(data,0x3D000,.4)
        self.assertEqual(ET.fromstring(out)[0][0].get('d'),'M 0 0 L 4 0 L 4 4 Z')
        self.assertEqual(stats[0]['points_after_rdp'],4)
        self.assertEqual(stats[0]['points_after'],3)
        self.assertTrue(stats[0]['closure_normalized'])
        self.assertTrue(stats[0]['svg_closed_after'])
        self.assertFalse(stats[0]['svg_closed'])

    def test_closure_only_counts_as_change(self):
        data=svg(0x3D000,'M 0 0 L 4 0 L 4 4 L 0 0')
        out,stats=m.preprocess(data,0x3D000,.4)
        self.assertNotEqual(out,data)
        self.assertEqual(stats[0]['status'],'unchanged')
        self.assertTrue(stats[0]['changed'])
        self.assertEqual(stats[0]['max_span_error'],0)

    def test_near_seam_remains_open(self):
        data=svg(0x3D000,'M 0 0 L 4 0 L 4 4 L 0 0.1')
        out,stats=m.preprocess(data,0x3D000,.4)
        self.assertFalse(stats[0]['svg_closed_after'])
        self.assertEqual(m.parse_path(ET.fromstring(out)[0][0].get('d'))[0][-1],(0,.1))

    def test_degenerate_loops_remain_open(self):
        for d in ('M 0 0 L 0 0','M 0 0 L 4 0 L 0 0','M 0 0 L 4 0 L 8 0 L 0 0'):
            with self.subTest(d=d):
                out,stats=m.preprocess(svg(0x3D000,d),0x3D000,.4)
                self.assertEqual(stats[0]['closure_status'],'skipped-degenerate')
                self.assertFalse(stats[0]['svg_closed_after'])

    def test_shared_seam_kept(self):
        data=svg(0x3D000,'M 0 0 L 4 0 L 4 4 L 0 0','M 0 0 L -5 0')
        out,stats=m.preprocess(data,0x3D000,.4)
        self.assertTrue(stats[0]['closure_normalized'])
        paths=list(ET.fromstring(out)[0])
        self.assertEqual(m.parse_path(paths[0].get('d'))[0][0],(0,0))
        self.assertEqual(paths[1].get('d'),'M 0 0 L -5 0')

    def test_existing_z_not_normalized(self):
        data=svg(0x3D000,'M 0 0 L 4 0 L 4 4 Z')
        out,stats=m.preprocess(data,0x3D000,.4)
        self.assertEqual(out,data)
        self.assertEqual(stats[0]['closure_status'],'already-explicit')

    def test_real_fixtures(self):
        expected={'U3D09F':{'stroke-15'},'U3D0E6':{'stroke-11','stroke-12'},
                  'U3D1BB':{'stroke-13'},'U3D060':{'stroke-19','stroke-20','stroke-21'}}
        for name,expected_ids in expected.items():
            with self.subTest(name=name):
                data=(Path(__file__).parent/'fixtures'/f'{name}.svg').read_bytes()
                cp=m.codepoint(name)
                old,_=m.preprocess(data,cp,.4,normalize_closed_paths=False)
                new,stats=m.preprocess(data,cp,.4)
                self.assertEqual({s['path_id'] for s in stats if s['closure_normalized']},expected_ids)
                self.assertEqual([p.get('id') for p in ET.fromstring(old)[0]], [p.get('id') for p in ET.fromstring(new)[0]])
                for a,b in zip(ET.fromstring(old)[0],ET.fromstring(new)[0]):
                    pa,_,ca=m.parse_path(a.get('d')); pb,_,cb=m.parse_path(b.get('d'))
                    if a.get('id') in expected_ids:
                        self.assertFalse(ca); self.assertTrue(cb)
                        self.assertEqual(pa,pb+[pb[0]])
                    else:
                        self.assertEqual(a.attrib,b.attrib)

    def test_report_closure_counts(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t); src=base/'src'; src.mkdir()
            (src/'U3D000.svg').write_bytes(svg(0x3D000,'M 0 0 L 4 0 L 4 4 L 0 0','M 0 0 L 4 0 L 0 0','M 0 0 L 4 0 L 4 4 Z'))
            report=m.run(src,base/'out')
            c=report['closure_normalization']
            self.assertEqual((c['implicitly_closed_paths'],c['normalized_paths'],c['skipped_degenerate_paths'],c['affected_glyphs'],c['explicitly_closed_paths_after']),(2,1,1,1,2))
            self.assertEqual(report['changed_glyphs'],1)
            self.assertEqual(report['closure_points_removed'],1)
            self.assertEqual(report['points_removed'],report['rdp_points_removed']+1)
            disabled=m.run(src,base/'disabled',normalize_closed_paths=False)
            self.assertEqual(disabled['closure_normalization']['disabled_paths'],2)
            self.assertEqual(disabled['closure_normalization']['normalized_paths'],0)

    def test_z_and_metadata(self):
        data=svg(0x3D000,'M 0 0 L 2 0.10 L 4 0 L 4 4 Z')
        out,stats=m.preprocess(data,0x3D000,.4)
        root=ET.fromstring(out)
        self.assertEqual(root.attrib,ET.fromstring(data).attrib)
        self.assertEqual(root[0].attrib,m.GROUP)
        self.assertEqual(root[0][0].get('d'),'M 0 0 L 4 0 L 4 4 Z')
    def test_shared_vertex(self):
        data=svg(0x3D000,'M 0 0 L 1 0.1 L 2 0','M 1 0.1 L 1 4')
        out,stats=m.preprocess(data,0x3D000,.4)
        self.assertEqual(stats[0]['points_after'],3)
        self.assertEqual(out,data)
    def test_single_point(self):
        data=svg(0x3D000,'M 0 0')
        self.assertEqual(m.preprocess(data,0x3D000,.4)[0],data)
    def test_reject_curve(self):
        with self.assertRaises(ValueError):
            m.parse_path('M 0 0 Q 1 2 3 4')
    def test_manifest_limit_and_source_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t); src=base/'src'; src.mkdir(); dst=base/'out'
            rows=[]
            for cp in [0x3D000,0x3D001]:
                data=svg(cp,'M 0 0 L 1 0.1 L 2 0')
                (src/f'U{cp:05X}.svg').write_bytes(data)
                rows.append({'codepoint':f'U+{cp:05X}','svg_sha256':m.sha(data),'authoring_source_sha256':'upstream'})
            manifest={'schema_version':1,'glyphs':rows}
            (src/'manifest.json').write_text(json.dumps(manifest))
            original={p.name:p.read_bytes() for p in src.iterdir()}
            report=m.run(src,dst,.4,1)
            self.assertFalse(report['full_input_processed'])
            self.assertEqual(report['processed_glyphs'],1)
            result=json.loads((dst/'manifest.json').read_bytes())
            self.assertEqual(len(result['glyphs']),1)
            self.assertEqual(result['glyphs'][0]['svg_sha256'],m.sha((dst/'U3D000.svg').read_bytes()))
            self.assertEqual(result['glyphs'][0]['authoring_source_sha256'],'upstream')
            self.assertEqual(original,{p.name:p.read_bytes() for p in src.iterdir()})
            with self.assertRaises(ValueError):m.run(src,dst)
    def test_bad_hash_no_partial_output(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t); src=base/'src'; src.mkdir(); dst=base/'out'
            (src/'U3D000.svg').write_bytes(svg(0x3D000,'M 0 0 L 1 0'))
            (src/'manifest.json').write_text(json.dumps({'glyphs':[{'codepoint':'U+3D000','svg_sha256':'bad'}]}))
            with self.assertRaises(ValueError):m.run(src,dst)
            self.assertFalse(dst.exists())
    def test_deterministic_svg(self):
        data=svg(0x3D000,'M 0 0 L 1 0.1 L 2 0')
        self.assertEqual(m.preprocess(data,0x3D000,.4),m.preprocess(data,0x3D000,.4))


if __name__ == '__main__': unittest.main()
