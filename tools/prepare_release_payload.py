#!/usr/bin/env python3
"""Stage both build routes for the existing verified draft-release upload workflow.
Does not create commits, push, or publish. Run from the source checkout used for builds.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from native_contour.build_regular import (STEM, sha, record, read_json, write_json, need,
                                          source_codepoints, evaluate, font_identity)
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = [f'{s}.ttf' for s in ('Light','Regular','Medium','SemiBold','Bold','Variable')] + ['Regular.woff','Variable.woff']
NATIVE = [STEM+'.ttf',STEM+'.woff']
CHUNK = 20*1024*1024


def verify(path, row):
    need(path.is_file() and path.stat().st_size==row['bytes'] and sha(path)==row['sha256'], f'Asset identity mismatch: {path}')


def verified_rows(base, rows):
    result = {}
    for row in rows:
        name=row['name']; path=(base/name).resolve()
        need(path.is_relative_to(base.resolve()) and name not in result, f'Invalid asset path: {name}')
        verify(path,row); result[name]=row
    return result


def stage(normalized, native, output, tag, reason=None):
    normalized,native,output = (p.resolve() for p in (normalized,native,output))
    need(not output.exists(), 'Payload output already exists')
    need(re.fullmatch(r'v\d+\.\d+\.\d+',tag), 'Invalid release tag')
    need(not output.is_relative_to(normalized) and not output.is_relative_to(native), 'Payload must be outside build artifact directories')
    commit = subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    committed = subprocess.check_output(['git','show',f'{commit}:svg/manifest.json'],cwd=ROOT)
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
    # Original artifact uploads only the release fonts and variable WOFFs, not every optional file.
    old_rows={r['name']:r for r in original['files']}
    for n in ORIGINAL: verify(normalized/n,old_rows[n])
    new_rows=verified_rows(native,m['files'])
    need(set(new_rows)==set(NATIVE), 'Unexpected native font set')
    report_rows=verified_rows(native,m['reports'])
    for n in ('svg/manifest.json','svg/preprocess-report.json',STEM+'.ttf.audit.csv',STEM+'.ttf.audit.csv.json',STEM+'.ttf.fill.csv',STEM+'.ttf.fill.csv.json'):
        need(n in report_rows, f'Missing native evidence: {n}')
    need(m['derived_svg_manifest_sha256']==report_rows['svg/manifest.json']['sha256'], 'Derived manifest identity mismatch')
    need(read_json(native/'svg/preprocess-report.json')['source_manifest_sha256']==source_hash,'Native preprocess provenance mismatch')
    quality=evaluate(native/(STEM+'.ttf.audit.csv'),native/(STEM+'.ttf.fill.csv'),cps,native/'svg/manifest.json')
    need(quality==m['quality'] and quality['status']!='blocked','Native quality gate failed')
    if quality['status']=='needs-review':
        need(reason and reason.strip(), 'Review flagged glyphs, then supply --accept-native-review with a specific reason')
    for n in NATIVE:
        with TTFont(native/n) as f: font_identity(f,cps)
    # Preserve existing release names; native Regular is a separate family and asset.
    assets={f'Sealie-{n}':normalized/n for n in ORIGINAL}
    assets.update({n:native/n for n in NATIVE})
    assets.update({n:ROOT/n for n in ('LICENSE-OFL.txt','OFL-1.1.txt')})
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.sealie-release-',dir=output.parent) as tmp:
        root=Path(tmp); payload=root/'payload'; payload.mkdir(); (payload/'parts').mkdir()
        evidence=root/'Sealie-NativeContour-build.json'
        write_json(evidence,{**m,'release_review':{'status':'accepted' if quality['status']=='needs-review' else 'not-required',
                                                   'reason':reason or '', 'source_commit':commit,
                                                   'native_manifest_sha256':sha(native/'native-build-manifest.json')}})
        assets[evidence.name]=evidence
        hashes=root/'font-hashes.json'
        write_json(hashes,{'schema_version':1,'source_svg_manifest_sha256':source_hash,'source_commit':commit,
                           'files':[dict(name=n,bytes=p.stat().st_size,sha256=sha(p)) for n,p in sorted(assets.items()) if n.endswith(('.ttf','.woff','.json'))]})
        assets[hashes.name]=hashes
        entries=[]
        for n,p in sorted(assets.items()):
            parts=[]; digest=hashlib.sha256(); size=0
            with p.open('rb') as f:
                for i,block in enumerate(iter(lambda:f.read(CHUNK),b'')):
                    part=payload/'parts'/f'{n}.{i:04d}'
                    part.write_bytes(block); parts.append(dict(file=part.relative_to(payload).as_posix(),bytes=len(block),sha256=hashlib.sha256(block).hexdigest()))
                    digest.update(block);size+=len(block)
            need(size>0,f'Empty release asset: {n}')
            entries.append(dict(name=n,bytes=size,sha256=digest.hexdigest(),parts=parts))
        write_json(payload/'asset-manifest.json',dict(schema_version=1,source_commit=commit,release_tag=tag,
                         source_svg_manifest_sha256=source_hash,assets=entries))
        payload.rename(output)
    print(f'Staged {len(entries)} exact assets in {output}; no Git or release write performed.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--normalized-dir',type=Path,default=ROOT/'build')
    p.add_argument('--native-dir',type=Path,default=ROOT/'build/native-contour')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--release-tag',required=True)
    p.add_argument('--accept-native-review',metavar='REASON',help='Record manual acceptance of this exact native build (not a global waiver)')
    a=p.parse_args();stage(a.normalized_dir,a.native_dir,a.output,a.release_tag,a.accept_native_review)
