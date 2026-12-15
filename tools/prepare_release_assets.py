#!/usr/bin/env python3
"""Stage verified individual release assets directly; never create a Git payload.
Run from the source checkout used for builds or supply --source-root.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from native_contour.build_regular import (PROFILES, profile, stem, sha, read_json, write_json, need,
                                          source_codepoints, evaluate, font_identity)
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = [f'{s}.ttf' for s in ('Light','Regular','Medium','SemiBold','Bold','Variable')] + ['Regular.woff','Variable.woff']
NATIVE = [stem(w)+ext for w in PROFILES for ext in ('.ttf','.woff')]


def verify(path, row):
    need(path.is_file() and path.stat().st_size==row['bytes'] and sha(path)==row['sha256'], f'Asset identity mismatch: {path}')


def verified_rows(base, rows):
    result = {}
    for row in rows:
        name=row['name']; path=(base/name).resolve()
        need(path.is_relative_to(base.resolve()) and name not in result, f'Invalid asset path: {name}')
        verify(path,row); result[name]=row
    return result


def stage(normalized, native, output, tag, reason=None, source_root=ROOT):
    normalized,native,output = (p.resolve() for p in (normalized,native,output))
    need(not output.exists(), 'Release output already exists')
    need(re.fullmatch(r'v\d+\.\d+\.\d+',tag), 'Invalid release tag')
    need(not normalized.is_relative_to(output) and not native.is_relative_to(output), 'Release output cannot contain build artifact directories')
    commit = subprocess.check_output(['git','rev-parse','HEAD'],cwd=source_root,text=True).strip()
    committed = subprocess.check_output(['git','show',f'{commit}:svg/manifest.json'],cwd=source_root)
    source_hash = hashlib.sha256(committed).hexdigest()
    cps = source_codepoints(json.loads(committed))
    original_manifest=normalized/'build-manifest.json'
    original=read_json(original_manifest)
    prov=read_json(normalized/'normalized-build-provenance.json')
    m=read_json(native/'native-build-manifest.json')
    need(prov['source_commit']==m['source_commit']==commit, 'Both builds must be from the source checkout commit')
    need(prov['source_svg_manifest_sha256']==original['svg_manifest_sha256']==m['source_svg_manifest_sha256']==source_hash, 'Source SVG identity mismatch')
    need(prov['build_manifest_sha256']==sha(original_manifest), 'Normalized build manifest mismatch')
    need(original['glyph_count']==m['glyph_count']==len(cps), 'Wrong glyph count')
    need(m.get('schema_version')==2, 'Expected five-weight Native manifest schema 2')
    profiles = m['profiles']
    need([p['weight'] for p in profiles]==list(PROFILES), 'Expected all five Native weight profiles in order')
    for p in profiles:
        need((p['style'],p['pen_width'])==profile(p['weight']), 'Unexpected Native Contour profile')
    # Original artifact uploads only the release fonts and variable WOFFs, not every optional file.
    old_rows={r['name']:r for r in original['files']}
    need(len(old_rows)==len(original['files']), 'Duplicate normalized asset entry')
    for n in ORIGINAL: verify(normalized/n,old_rows[n])
    new_rows=verified_rows(native,m['files'])
    need(set(new_rows)==set(NATIVE), 'Unexpected native font set')
    report_rows=verified_rows(native,m['reports'])
    for n in ('svg/manifest.json','svg/preprocess-report.json'):
        need(n in report_rows, f'Missing native evidence: {n}')
    need(m['derived_svg_manifest_sha256']==report_rows['svg/manifest.json']['sha256'], 'Derived manifest identity mismatch')
    need(read_json(native/'svg/preprocess-report.json')['source_manifest_sha256']==source_hash,'Native preprocess provenance mismatch')
    needs_review=False
    for p in profiles:
        weight=p['weight']; prefix=stem(weight)+'.ttf'
        for ext in ('.timings.csv','.audit.csv','.audit.csv.json','.fill.csv','.fill.csv.json'):
            need(prefix+ext in report_rows, f'Missing native evidence: {prefix+ext}')
        quality=evaluate(native/(prefix+'.audit.csv'),native/(prefix+'.fill.csv'),cps,native/'svg/manifest.json',weight)
        need(quality==p['quality'] and quality['status']!='blocked',f'Native quality gate failed: {weight}')
        needs_review |= quality['status']=='needs-review'
        with TTFont(native/prefix) as ttf, TTFont(native/(stem(weight)+'.woff')) as woff:
            for font in (ttf,woff): font_identity(font,cps,weight)
            for table in ('glyf','loca','hmtx','cmap','hhea','OS/2','name'):
                need(ttf.getTableData(table)==woff.getTableData(table),f'Native WOFF mismatch: {weight} {table}')
    need(m['status']==('needs-review' if needs_review else 'passed'), 'Native aggregate quality mismatch')
    if needs_review:
        need(reason and reason.strip(), 'Review flagged glyphs, then supply --accept-native-review with a specific reason')
    # Preserve original release names; the five native static weights are separate assets.
    assets={f'Sealie-{n}':normalized/n for n in ORIGINAL}
    assets.update({n:native/n for n in NATIVE})
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.sealie-release-',dir=output.parent) as tmp:
        root=Path(tmp); payload=root/'assets'; payload.mkdir()
        for n in ('LICENSE-OFL.txt','OFL-1.1.txt'):
            license_path=root/n
            license_path.write_bytes(subprocess.check_output(['git','show',f'{commit}:{n}'],cwd=source_root))
            assets[n]=license_path
        evidence=root/'Sealie-NativeContour-build.json'
        write_json(evidence,{**m,'release_review':{'status':'accepted' if needs_review else 'not-required',
                                                   'reason':reason or '', 'source_commit':commit, 'release_tag':tag,
                                                   'native_manifest_sha256':sha(native/'native-build-manifest.json')}})
        assets[evidence.name]=evidence
        hashes=root/'font-hashes.json'
        write_json(hashes,{'schema_version':1,'source_svg_manifest_sha256':source_hash,'source_commit':commit,
                           'files':[dict(name=n,bytes=p.stat().st_size,sha256=sha(p)) for n,p in sorted(assets.items()) if n.endswith(('.ttf','.woff','.json'))]})
        assets[hashes.name]=hashes
        for n,p in sorted(assets.items()):
            need(p.is_file() and p.stat().st_size>0, f'Empty release asset: {n}')
            if n.endswith(('.ttf','.woff')):
                with p.open('rb') as f:
                    need(f.read(4)==(b'wOFF' if n.endswith('.woff') else b'\x00\x01\x00\x00'), f'Invalid font format: {n}')
            target=payload/n
            shutil.copyfile(p,target)
            need(sha(target)==sha(p), f'Copy integrity failure: {n}')
        payload.rename(output)
    print(f'Staged {len(assets)} individual release assets in {output}; no Git or release write performed.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--normalized-dir',type=Path,default=ROOT/'build')
    p.add_argument('--native-dir',type=Path,default=ROOT/'build/native-contour')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--release-tag',required=True)
    p.add_argument('--accept-native-review',metavar='REASON',help='Record manual acceptance of this exact native build (not a global waiver)')
    p.add_argument('--source-root',type=Path,default=ROOT,help='Shallow checkout of the exact build source commit')
    a=p.parse_args();stage(a.normalized_dir,a.native_dir,a.output,a.release_tag,a.accept_native_review,a.source_root.resolve())
