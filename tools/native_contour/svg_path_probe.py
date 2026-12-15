#!/usr/bin/env python3
"""Isolate SVG paths and time importOutlines. Diagnostic only."""
import argparse, copy, csv, tempfile, time
import xml.etree.ElementTree as ET
from pathlib import Path
from svg_spike_probe import NS, parse_path


def main():
    import fontforge
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('ids',nargs='*')
    p.add_argument('--accuracy',type=float,default=.25);p.add_argument('--no-simplify',action='store_true')
    p.add_argument('--report',type=Path)
    a=p.parse_args();root=ET.parse(a.source).getroot();group=root.find(NS+'g')
    if group is None: raise ValueError('Missing centerline group')
    ids=[n.get('id') for n in group]; missing=set(a.ids)-set(ids)
    if missing: raise ValueError(f'Unknown IDs: {missing}')
    report=a.report or a.source.with_suffix('.path-timings.csv')
    with tempfile.TemporaryDirectory() as tmp, report.open('w',encoding='utf-8-sig',newline='') as out:
        writer=csv.DictWriter(out,fieldnames=['path','points','seconds','status','bounds']);writer.writeheader()
        for i,node in enumerate(group):
            pid=ids[i]
            if a.ids and pid not in a.ids: continue
            isolated=copy.deepcopy(root);g=isolated.find(NS+'g');keep=g[i]
            for n in list(g):
                if n is not keep:g.remove(n)
            path=Path(tmp)/'stroke.svg';ET.ElementTree(isolated).write(path,encoding='utf-8',xml_declaration=True)
            font=fontforge.font();font.em=1024;font.ascent=800;font.descent=224
            glyph=font.createChar(0xE000)
            print(f'BEGIN {pid}',flush=True); t=time.perf_counter()
            row={'path':pid,'points':len(parse_path(node.get('d'))[0])}
            try:
                glyph.importOutlines(str(path),accuracy=a.accuracy,simplify=not a.no_simplify)
                row.update(status='OK',bounds=tuple(glyph.boundingBox()))
            except Exception as e:row.update(status=repr(e))
            finally:
                row['seconds']=time.perf_counter()-t; font.close()
            writer.writerow(row);out.flush();print(row,flush=True)
    print('Report:',report)

if __name__=='__main__':main()
