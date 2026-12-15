#!/usr/bin/env python3
"""Audit generated static TTF against canonical Sealie SVG bounds (FontTools).
This is a bounds/coverage/metrics check, not a filled-region topology proof.
"""
import argparse
import csv
import json
import math
from pathlib import Path
from sealie_bounds import UPM, ASCENT, DESCENT, ADVANCE, codepoint, selected_sources, read_reference, errors


from weight_profiles import PROFILES, profile


def run(svg_dir, font_path, limit=0, codepoints=(), tolerance=3.0, report=None, weight=None):
    from fontTools.ttLib import TTFont
    from fontTools.pens.boundsPen import BoundsPen
    if not math.isfinite(tolerance) or tolerance<=0:
        raise ValueError('Invalid tolerance')
    sources,_=selected_sources(svg_dir,limit,codepoints)
    rows=[]; issues=[]
    with TTFont(font_path) as f:
        if 'fvar' in f:
            raise ValueError('Expected static font')
        actual_weight=f['OS/2'].usWeightClass
        weight=actual_weight if weight is None else weight
        if weight not in PROFILES or actual_weight != weight:
            raise ValueError('Font weight does not match requested profile')
        width=profile(weight)[1]
        refs=[(cp,p,*read_reference(cp,p,r,width)) for cp,p,r in sources]
        cmap=f.getBestCmap() or {}
        expected_cp={cp for cp, *_ in refs}
        missing=expected_cp-set(cmap); extra=set(cmap)-expected_cp
        if missing: issues.append(f'{len(missing)} missing codepoints')
        if extra: issues.append(f'{len(extra)} unexpected mapped codepoints')
        if 'glyf' not in f: raise ValueError('Expected TrueType glyf table')
        gs=f.getGlyphSet(); glyf=f['glyf']; hmtx=f['hmtx']
        for cp,p,ref,digest in refs:
            name=cmap.get(cp)
            row={'glyph':f'U+{cp:05X}','file':p.name,'glyph_name':name,'svg_sha256':digest,
                 'expected_bounds':json.dumps(ref),'actual_bounds':'','stored_bounds':'','bounds_error':'',
                 'outward_error':'','inward_error':'','advance':'','status':'MISSING' if name is None else 'OK'}
            if name is not None:
                pen=BoundsPen(gs); gs[name].draw(pen)
                g=glyf[name]; stored=tuple(getattr(g,k,None) for k in ('xMin','yMin','xMax','yMax'))
                e,o,i=errors(pen.bounds,ref); advance=hmtx[name][0]
                row.update(actual_bounds=json.dumps(pen.bounds),stored_bounds=json.dumps(stored),
                           bounds_error=e,outward_error=o,inward_error=i,advance=advance)
                # Stored glyf bounds contain control points, not only the true curve.
                # Treat stored bounds outside vertical metrics as an independent risk.
                if (e>tolerance or advance!=ADVANCE or any(v is None for v in stored) or
                    stored[1] < -DESCENT or stored[3] > ASCENT):
                    row['status']='CHECK'
            rows.append(row)
        metrics={'upm':f['head'].unitsPerEm,'head_bounds':[getattr(f['head'],k) for k in ('xMin','yMin','xMax','yMax')],
                 'hhea_ascent':f['hhea'].ascent,'hhea_descent':f['hhea'].descent,'hhea_linegap':f['hhea'].lineGap,
                 'typo_ascent':f['OS/2'].sTypoAscender,'typo_descent':f['OS/2'].sTypoDescender,'typo_linegap':f['OS/2'].sTypoLineGap,
                 'win_ascent':f['OS/2'].usWinAscent,'win_descent':f['OS/2'].usWinDescent,
                 'use_typo_metrics':bool(f['OS/2'].fsSelection & (1<<7))}
        expected_metrics={'upm':UPM,'hhea_ascent':ASCENT,'hhea_descent':-DESCENT,'hhea_linegap':0,
                          'typo_ascent':ASCENT,'typo_descent':-DESCENT,'typo_linegap':0,
                          'win_ascent':ASCENT,'win_descent':DESCENT,'use_typo_metrics':True}
        for k,v in expected_metrics.items():
            if metrics[k]!=v: issues.append(f'{k}: {metrics[k]} != {v}')
        if metrics['head_bounds'][1] < -DESCENT or metrics['head_bounds'][3] > ASCENT:
            issues.append('head bounds exceed fixed vertical metrics')
        # Check actual glyphs including unencoded glyphs (e.g. .notdef).
        for name in f.getGlyphOrder():
            g=glyf[name]
            if g.numberOfContours and (getattr(g,'yMin',-DESCENT)<-DESCENT or getattr(g,'yMax',ASCENT)>ASCENT):
                issues.append(f'{name}: stored vertical bounds exceed metrics')
    report=Path(report or (str(font_path)+'.audit.csv'))
    report.parent.mkdir(parents=True,exist_ok=True)
    with report.open('w',encoding='utf-8-sig',newline='') as fp:
        writer=csv.DictWriter(fp,fieldnames=list(rows[0])); writer.writeheader();writer.writerows(rows)
    bad=[r['glyph'] for r in rows if r['status']!='OK']
    summary={'font':str(font_path),'scope':'bounds, cmap, advance and fixed metrics; not fill or topology validation',
             'weight':weight,'pen_width':width,'expected_glyphs':len(rows),'bounds_ok':len(rows)-len(bad),'flagged_glyphs':bad,
             'missing':[f'U+{cp:05X}' for cp in sorted(missing)],'extra':[f'U+{cp:05X}' for cp in sorted(extra)],
             'metrics':metrics,'issues':issues,'passed':not bad and not issues}
    Path(str(report)+'.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('svg_dir',type=Path); p.add_argument('font',type=Path)
    p.add_argument('--limit',type=int,default=0);p.add_argument('--codepoint',type=codepoint,action='append',default=[])
    p.add_argument('--weight',type=int,choices=tuple(PROFILES),help='Defaults to font OS/2 weight class')
    p.add_argument('--bounds-tolerance',type=float,default=3.0);p.add_argument('--report',type=Path)
    a=p.parse_args()
    try: result=run(a.svg_dir,a.font,a.limit,a.codepoint,a.bounds_tolerance,a.report,a.weight)
    except Exception as e: p.exit(1,f'ERROR: {e}\n')
    if not result['passed']: p.exit(2,'Audit flagged issues; do not release.\n')

if __name__=='__main__':main()
