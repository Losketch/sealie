"""Test profile propagation and actual synthetic TTF/WOFF metadata (no FontForge engine)."""
from pathlib import Path
import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_svg_to_ttf import FF
import native_stroke as native
import svg_to_ttf
from sealie_bounds import source_bounds
from weight_profiles import PROFILES
import build_regular as build
import audit_font
import audit_fill
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

SVG=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" data-codepoint="U+3D000" data-advance="1024" data-schema="seal-centerline-1"><g transform="matrix(1 0 0 -1 0 832)" fill="none" stroke="#000" stroke-width="30" stroke-linecap="round" stroke-linejoin="round"><path id="stroke-1" d="M 100 300 L 500 300" /></g></svg>'
CP=0x3D000

class Weights(unittest.TestCase):
    def test_native_widths_and_bounds(self):
        for w,(_,width) in PROFILES.items():
            with self.subTest(weight=w):
                strokes, ref=native.parse_strokes(SVG,CP,width)
                self.assertEqual(ref,(100-width/2,268-width/2,500+width/2,268+width/2))
                self.assertEqual(strokes[0].expected,ref)
                self.assertEqual(native.stroke_layer(FF,strokes[0]).calls[0],('circular',width))
                _, rows=native.build_layer(FF,strokes)
                self.assertEqual(rows[0]['error'],0)

    def test_fontforge_configuration(self):
        for w,(style,width) in PROFILES.items():
            f=SimpleNamespace();svg_to_ttf.configure_font(f,'Sealie Native Contour',w)
            self.assertEqual(f.os2_weight,w);self.assertEqual(f.weight,style)
            self.assertEqual((f.em,f.ascent,f.descent),(1024,800,224))

    def test_actual_font_audits_and_woff(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root=Path(tmp); (root/'U3D000.svg').write_bytes(SVG)
            areas=[]
            for w,(style,width) in PROFILES.items():
                path=root/(style+'.ttf'); woff=path.with_suffix('.woff')
                # Deliberately synthetic rectangle, not a real stroke engine result.
                fb=FontBuilder(1024,isTTF=True);fb.setupGlyphOrder(['.notdef','g']);fb.setupCharacterMap({CP:'g'})
                x0,y0,x1,y1=map(round,source_bounds(SVG,CP,width))
                pen=TTGlyphPen(None);pen.moveTo((x0,y0));pen.lineTo((x1,y0));pen.lineTo((x1,y1));pen.lineTo((x0,y1));pen.closePath()
                fb.setupGlyf({'.notdef':TTGlyphPen(None).glyph(),'g':pen.glyph()});fb.setupHorizontalMetrics({'.notdef':(1024,0),'g':(1024,x0)})
                fb.setupHorizontalHeader(ascent=800,descent=-224,lineGap=0)
                fb.setupNameTable({'familyName':'Fixture','styleName':style,'psName':'Fixture-'+style})
                fb.setupOS2(version=4,sTypoAscender=800,sTypoDescender=-224,sTypoLineGap=0,usWinAscent=800,usWinDescent=224,usWeightClass=w,fsSelection=128)
                fb.setupPost();fb.save(path)
                with TTFont(path) as f: original=f.getTableData('glyf')
                build.normalize_metadata(path,[CP],w);build.make_woff(path,woff,[CP],w)
                with TTFont(path) as f:
                    self.assertEqual(f.getTableData('glyf'),original);self.assertEqual(f['name'].getDebugName(16),build.FAMILY);self.assertEqual(f['name'].getDebugName(17),style)
                    self.assertEqual(f['name'].getDebugName(6),build.stem(w));self.assertEqual(f['OS/2'].usWeightClass,w)
                    self.assertEqual(bool(f['OS/2'].fsSelection & 32),w==700);self.assertEqual(bool(f['head'].macStyle & 1),w==700)
                report=audit_font.run(root,path,weight=w);self.assertTrue(report['passed']);self.assertEqual(report['pen_width'],width)
                with self.assertRaises(ValueError): audit_font.run(root,path,weight=700 if w!=700 else 400)
                with patch.object(sys,'argv',['audit_fill.py',str(root),str(path),'--weight',str(w)]):
                    self.assertIn(audit_fill.main(),(0,2))
                fill=json.loads(Path(str(path)+'.fill.csv.json').read_text());self.assertEqual((fill['weight'],fill['pen_width']),(w,width))
                with TTFont(path) as f:
                    gs=f.getGlyphSet(); result=audit_fill.compare(SVG,gs,'g',source_bounds(SVG,CP,width),scale=2,stroke_width=width)
                areas.append(result['reference_area'])
                build.evaluate(Path(str(path)+'.audit.csv'),Path(str(path)+'.fill.csv'),[CP],weight=w)
            self.assertEqual(areas,sorted(set(areas)))

    def test_build_all_preprocesses_once(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root=Path(tmp); svg=root/'svg';svg.mkdir();out=root/'out'
            (svg/'manifest.json').write_text('{}'); calls=[]
            def command(args, allowed=(0,)):
                args=list(map(str,args));calls.append(args)
                if 'svg_preprocess.py' in args[1]:
                    d=out/'svg';d.mkdir()
                    for name in ('manifest.json','preprocess-report.csv','preprocess-paths.csv'): (d/name).write_text('{}')
                    build.write_json(d/'preprocess-report.json',{'source_manifest_sha256':build.sha(svg/'manifest.json')})
                elif args[0]=='fake-fontforge' and Path(args[2]).name=='svg_to_ttf.py':
                    path=Path(args[4]);path.write_bytes(b'synthetic sfd')
                    Path(str(path)+'.timings.csv').write_text('glyph,import_s,status\nU+3D000,0.01,OK\n')
                elif args[0]=='fake-fontforge' and Path(args[2]).name=='merge_sfd.py':
                    path=Path(args[4]);path.write_bytes(b'test')
                else:
                    path=Path(args[3]);ext='.audit.csv' if 'audit_font.py' in args[1] else '.fill.csv'
                    for suffix in (ext,ext+'.json'): Path(str(path)+suffix).write_text('test')
            def woff(path,target,cps,weight): target.write_bytes(b'test')
            with patch.object(build,'source_codepoints',return_value=[CP]), patch.object(build,'run',side_effect=command), patch.object(build,'normalize_metadata'), patch.object(build,'make_woff',side_effect=woff), patch.object(build,'evaluate',return_value={'status':'passed'}), patch.object(build,'TTFont'), patch.object(build,'font_identity'):
                with patch.object(build,'partition_glyphs',return_value=([[CP]],[1.0])):
                    build.build(svg,out,'fake-fontforge',tuple(PROFILES),glyph_workers=1,glyph_shards=1)
            self.assertEqual(sum('svg_preprocess.py' in a[1] for a in calls),1)
            self.assertEqual([int(a[a.index('--weight')+1]) for a in calls if a[0]=='fake-fontforge' and Path(a[2]).name=='svg_to_ttf.py'],list(PROFILES))
            result=build.read_json(out/'native-build-manifest.json')
            self.assertEqual([p['weight'] for p in result['profiles']],list(PROFILES))
            self.assertEqual([p['weight'] for p in result['glyph_parallelism']],list(PROFILES))
            self.assertEqual(len(result['files']),10)
            self.assertEqual(len(result['reports']),29)

    def test_reject_audit_profile_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'a.csv';q=Path(tmp)/'f.csv'
            for f in (p,q): Path(str(f)+'.json').write_text(json.dumps(dict(weight=400,pen_width=30)))
            with self.assertRaisesRegex(ValueError,'profile mismatch'): build.evaluate(p,q,[CP],weight=700)

if __name__=='__main__': unittest.main()
