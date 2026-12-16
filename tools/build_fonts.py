#!/usr/bin/env python3
"""Repository build entrypoint; original compatible route plus independent native static weights."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--route',choices=('all','normalized','native'),default='all')
    p.add_argument('--svg-dir',type=Path,default=ROOT/'svg')
    p.add_argument('--output',type=Path,default=ROOT/'build')
    p.add_argument('--workers',type=int,default=2)
    p.add_argument('--native-workers',type=int,choices=range(1,6),default=2,help='Maximum parallel Native weight builds')
    p.add_argument('--glyph-workers',type=int,choices=range(1,9),default=2,help='Maximum FontForge processes inside each Native weight')
    p.add_argument('--glyph-shards',type=int,choices=range(1,65),help='Glyph shards per weight (default: 2 per glyph worker)')
    p.add_argument('--woff2',action='store_true',help='Original normalized route only')
    p.add_argument('--fontforge',default='fontforge')
    a = p.parse_args()
    svg, out = a.svg_dir.resolve(), a.output.resolve()
    def run(script, *args):
        subprocess.run([sys.executable,str(ROOT/'tools'/script),*map(str,args)],cwd=ROOT,check=True)
    if a.route in ('all','normalized'):
        source = (svg/'manifest.json').read_bytes()
        commit = subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
        flags = ['--woff2'] if a.woff2 else []
        # Do not leave a stale provenance record if an existing output build fails.
        marker = out/'normalized-build-provenance.json'
        marker.unlink(missing_ok=True)
        run('build_normalized_fonts.py','--svg-dir',svg,'--output',out,'--workers',a.workers,*flags)
        manifest = out/'build-manifest.json'
        digest = hashlib.sha256(source).hexdigest()
        if (svg/'manifest.json').read_bytes()!=source or json.loads(manifest.read_bytes())['svg_manifest_sha256']!=digest:
            raise ValueError('Normalized source manifest mismatch')
        marker.write_text(json.dumps(dict(source_commit=commit,source_svg_manifest_sha256=digest,
                                         build_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest()),indent=2)+'\n',encoding='utf-8')
    if a.route in ('all','native'):
        native_args=['--svg-dir',svg,'--output',out/'native-contour','--fontforge',a.fontforge,
                     '--all-weights','--workers',a.native_workers,'--glyph-workers',a.glyph_workers]
        if a.glyph_shards is not None:
            native_args += ['--glyph-shards',a.glyph_shards]
        run('native_contour/build_regular.py',*native_args)


if __name__=='__main__':
    main()
