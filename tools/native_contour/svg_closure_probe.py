#!/usr/bin/env python3
"""Reproduce the four closure/order regression variants using v1.0-style inputs."""
import argparse, copy
import xml.etree.ElementTree as ET
from pathlib import Path
from svg_spike_probe import NS, parse_path, serialize


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('input',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--glyph',action='append',default=[]);a=p.parse_args()
    glyphs=a.glyph or ['U3D09F','U3D0E6','U3D1BB']
    a.output.mkdir(parents=True,exist_ok=False)
    for stem in glyphs:
        root=ET.parse(a.input/(stem+'.svg')).getroot()
        for name,reorder,close in [('A-original',False,False),('B-reorder',True,False),('C-close',False,True),('D-reorder-close',True,True)]:
            clone=copy.deepcopy(root);group=clone.find(NS+'g');last=group[-1];pts,closed=parse_path(last.get('d'))
            if closed or len(pts)<4 or tuple(map(float,pts[0]))!=tuple(map(float,pts[-1])):
                raise ValueError(f'{stem}: expected nondegenerate implicit closure; use legacy preprocessed input')
            if close:last.set('d',serialize(pts[:-1],True))
            if reorder:group.remove(last);group.insert(0,last)
            out=a.output/name;out.mkdir(exist_ok=True);ET.ElementTree(clone).write(out/(stem+'.svg'),encoding='utf-8',xml_declaration=True)

if __name__=='__main__':main()
