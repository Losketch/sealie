#!/usr/bin/env python3
"""Sealie diagnostic: isolate SVG import and native Stroke overlap handling.
Place in toolkit root. Diagnostic fonts include isolated strokes at PUA U+E000 onward.
Build with FontForge. Audit with normal Python (existing tools/audit_fill.py).
"""
import argparse, copy, csv, hashlib, json, math, sys, tempfile, time
from pathlib import Path
import xml.etree.ElementTree as ET
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))
CPS = (0x3D66E, 0x3D7F2, 0x3D86E)
NS = '{http://www.w3.org/2000/svg}'
ET.register_namespace('', NS[1:-1])
MODES = ('svg-whole-raw', 'svg-isolated-raw', 'native-layer', 'native-contour', 'native-none')

def xml_bytes(root):
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)

def single(root, index):
    r = copy.deepcopy(root)
    g = r[0]
    for i,node in reversed(list(enumerate(list(g)))):
        if i != index: g.remove(node)
    return xml_bytes(r)

def get_sources(directory):
    from sealie_bounds import selected_sources, read_reference
    result = []
    for cp,p,m in selected_sources(directory, 0, CPS)[0]:
        bounds,digest = read_reference(cp,p,m)
        result.append((cp,p,ET.parse(p).getroot(),bounds,digest))
    return result

def write_csv(path, rows):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields);w.writeheader();w.writerows(rows)

def native_stroke(ff, node, overlap, accuracy):
    from sealie_bounds import parse_path, ASCENT, SVG_BASELINE, GROUP
    pts,_,closed = parse_path(node.get('d'))
    layer = ff.layer(False)
    if len(pts)<2 and not closed:
        return layer
    c = ff.contour(False)
    c.moveTo(pts[0][0], pts[0][1]+ASCENT-SVG_BASELINE)
    for x,y in pts[1:]: c.lineTo(x,y+ASCENT-SVG_BASELINE)
    c.closed = closed
    layer += c
    layer.stroke('circular', float(GROUP['stroke-width']), cap='round', join='round',
                 accuracy=accuracy, extrema=False, simplify=False, removeoverlap=overlap)
    return layer

def build(a):
    import fontforge as ff
    from svg_to_ttf import configure_font
    from sealie_bounds import source_bounds, errors
    src = get_sources(a.svg_dir)
    out=a.output_dir;out.mkdir(parents=True,exist_ok=False)
    cases=[];pua=0xE000
    for cp,p,r,b,d in src:
        cases.append(dict(cp=cp, source_cp=cp, stroke='whole', index=None, sha256=d))
        for i,node in enumerate(r[0]):
            cases.append(dict(cp=pua,source_cp=cp,stroke=node.get('id'),index=i,sha256=d));pua+=1
    cfg=dict(accuracy=a.accuracy,modes=list(MODES),cases=cases)
    (out/'config.json').write_text(json.dumps(cfg,indent=2)+'\n',encoding='utf-8')
    rows=[];failed=False
    def record(mode,cp,stroke,g,ref,elapsed):
        layer=g.foreground;bounds=tuple(g.boundingBox()) if len(layer) else None
        err,outer,inner=errors(bounds,ref)
        row=dict(mode=mode,glyph=f'U+{cp:X}',stroke=stroke,seconds=elapsed,contours=len(layer),points=sum(len(c) for c in layer),quadratic=bool(layer.is_quadratic),bounds=bounds,expected=ref,bounds_error=err,outward_error=outer,inward_error=inner,status='MEASURED')
        rows.append(row)
        if not len(layer) or not all(math.isfinite(v) for v in bounds): raise ValueError('Empty/nonfinite stroke output')
        g.width=1024
    with tempfile.TemporaryDirectory(prefix='sealie-stroke-') as tmp:
        tmp=Path(tmp)
        for mode in MODES:
            f=ff.font()
            try:
                configure_font(f, 'Sealie Stroke '+mode)
                for cp,p,r,ref,digest in src:
                    g=f.createChar(cp);start=time.perf_counter()
                    print(f'BEGIN {mode} U+{cp:X}',flush=True)
                    if g.foreground.is_quadratic: raise ValueError('Probe requires cubic foreground; do not silently change curve order')
                    if mode=='svg-whole-raw':
                        g.importOutlines(str(p),accuracy=a.accuracy,simplify=False)
                    else:
                        combined=ff.layer(False)
                        for case in cases:
                            if case['source_cp']!=cp or case['index'] is None:continue
                            i=case['index'];data=single(r,i);node=r[0][i]
                            st=f.createChar(case['cp']);st_start=time.perf_counter()
                            print(f'  {case["stroke"]} (U+{case["cp"]:04X})',flush=True)
                            if mode=='svg-isolated-raw':
                                sp=tmp/'stroke.svg';sp.write_bytes(data)
                                st.importOutlines(str(sp),accuracy=a.accuracy,simplify=False)
                            else:
                                layer=native_stroke(ff,node,mode.removeprefix('native-'),a.accuracy)
                                st.setLayer(layer,1)
                            record(mode,cp,case['stroke'],st,source_bounds(data,cp),time.perf_counter()-st_start)
                            for c in st.foreground: combined += c.dup()
                        g.setLayer(combined,1)
                    record(mode,cp,'whole',g,ref,time.perf_counter()-start)
                f.generate(str(out/(mode+'.ttf')))
                print('Saved',out/(mode+'.ttf'),flush=True)
            except Exception as e:
                failed=True;rows.append(dict(mode=mode,status='ERROR',error=repr(e)))
                print('ERROR',mode,repr(e),flush=True)
            finally:
                f.close();write_csv(out/'probe.csv',rows)
    return int(failed)

def audit(a):
    from sealie_bounds import source_bounds, errors
    from audit_fill import compare
    from fontTools.ttLib import TTFont
    from fontTools.pens.boundsPen import BoundsPen
    out=a.output_dir;cfg=json.loads((out/'config.json').read_text(encoding='utf-8'))
    refs={cp:(p,r,b,d) for cp,p,r,b,d in get_sources(a.svg_dir)};rows=[]
    for mode in cfg['modes']:
        path=out/(mode+'.ttf')
        if not path.exists():rows.append(dict(mode=mode,status='MISSING_FONT'));continue
        with TTFont(path) as f:
            if f['head'].unitsPerEm!=1024 or 'glyf' not in f:raise ValueError('Unexpected font format')
            gs=f.getGlyphSet(); cmap=f.getBestCmap()
            for c in cfg['cases']:
                if mode=='svg-whole-raw' and c['index'] is not None:continue
                cp=c['source_cp'];p,r,b,d=refs[cp]
                if d!=c['sha256']:raise ValueError('SVG changed since build: '+str(p))
                data=p.read_bytes() if c['index'] is None else single(r,c['index'])
                ref=source_bounds(data,cp)
                row=dict(mode=mode,glyph=f'U+{cp:X}',stroke=c['stroke'],font_codepoint=f'U+{c["cp"]:X}',scale=a.scale,margin=a.margin);rows.append(row)
                try:
                    name=cmap[c['cp']]; coords,ends,_=f['glyf'][name].getCoordinates(f['glyf'])
                    pen=BoundsPen(gs);gs[name].draw(pen);err,outer,inner=errors(pen.bounds,ref)
                    row.update(ttf_points=len(coords),ttf_contours=len(ends),bounds=pen.bounds,bounds_error=err,outward_error=outer,inward_error=inner)
                    row.update(compare(data,gs,name,ref,a.scale,a.margin));row['deep_area']=row['deep_extra_area']+row['deep_missing_area'];row['status']='MEASURED'
                    print(mode,row['glyph'],row['stroke'],f'deep={row["deep_area"]:.2f} raw={row["raw_difference_pct"]:.3f}%',flush=True)
                except Exception as e:row.update(status='ERROR',error=repr(e));print('ERROR',row,flush=True)
        write_csv(out/'fill-comparison.csv',rows)
    write_csv(out/'fill-comparison.csv',rows)
    return int(any(r['status']!='MEASURED' for r in rows))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('svg_dir',type=Path);p.add_argument('output_dir',type=Path);p.add_argument('--accuracy',type=float,default=1.0);p.add_argument('--audit',action='store_true');p.add_argument('--scale',type=int,choices=(1,2,3,4),default=3);p.add_argument('--margin',type=float,default=3.)
    a=p.parse_args()
    if not math.isfinite(a.accuracy) or a.accuracy<=0 or not math.isfinite(a.margin) or a.margin<0:p.error('Invalid accuracy or margin')
    return audit(a) if a.audit else build(a)

if __name__=='__main__':raise SystemExit(main())
