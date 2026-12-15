#!/usr/bin/env python3
"""Independent static weight route: preprocess, FontForge stroke, audit, WOFF and manifest."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FAMILY = 'Sealie Native Contour'
sys.path.insert(0, str(HERE/'tools'))
from weight_profiles import PROFILES, profile


def stem(weight):
    return 'Sealie-NativeContour-'+profile(weight)[0]


STEM = stem(400) # legacy diagnostic callers
COUNT = 11328


def need(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def record(path, base):
    return dict(name=path.relative_to(base).as_posix(), bytes=path.stat().st_size, sha256=sha(path))


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')


def run(command, allowed=(0,)):
    command = list(map(str, command))
    print('+', subprocess.list2cmdline(command), flush=True)
    code = subprocess.run(command, check=False).returncode
    need(code in allowed, f'Command failed ({code}): {command}')
    return code


def source_codepoints(manifest):
    cps = [int(r['codepoint'][2:],16) for r in manifest['glyphs']]
    need(cps == list(range(0x3D000, 0x3FC40)), 'Expected complete 11,328-codepoint source manifest')
    return cps


def font_identity(font, cps, weight=400):
    need('glyf' in font and 'fvar' not in font and 'gvar' not in font, 'Expected static TrueType')
    need(set(font.getBestCmap()) == set(cps), 'Cmap mismatch')
    need(font['head'].unitsPerEm == 1024 and font['OS/2'].usWeightClass == weight, 'Unexpected UPM or weight')
    need(all(font['hmtx'][n][0] == 1024 for n in font.getBestCmap().values()), 'Advance mismatch')


def normalize_metadata(path, cps, weight=400):
    # Legacy RIBBI names distinguish non-Regular/non-Bold styles on Windows;
    # typographic family/subfamily group all five independent static weights.
    style, _ = profile(weight)
    ps = stem(weight)
    legacy_family = FAMILY if weight in (400,700) else FAMILY+' '+style
    legacy_style = 'Bold' if weight == 700 else 'Regular'
    temp = path.with_suffix('.metadata.ttf')
    with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as font:
        font_identity(font, cps, weight)
        glyphs = font.getTableData('glyf')
        os2, head = font['OS/2'], font['head']
        os2.fsSelection = (os2.fsSelection & ~((1<<0)|(1<<5)|(1<<6)|(1<<9))) | ((1<<5) if weight==700 else (1<<6))
        head.macStyle = (head.macStyle & ~3) | int(weight==700)
        for nid, value in {0:'Copyright 2026 ieb and Sealie contributors.',
                           1:legacy_family, 2:legacy_style, 4:FAMILY+' '+style,
                           6:ps, 13:'Licensed under the SIL Open Font License, Version 1.1.',
                           14:'https://openfontlicense.org/', 16:FAMILY, 17:style,
                           3:ps+';NativeContour-1.4.0;'+style}.items():
            for name in list(font['name'].names):
                if name.nameID == nid:
                    font['name'].setName(value, nid, name.platformID, name.platEncID, name.langID)
            font['name'].setName(value,nid,3,1,0x409)
        font.save(temp)
    with TTFont(temp, recalcBBoxes=False, recalcTimestamp=False) as font:
        font_identity(font, cps, weight)
        need(font.getTableData('glyf') == glyphs, 'Metadata update changed glyf data')
    temp.replace(path)


def make_woff(path, target, cps, weight=400):
    with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as font:
        font.flavor = 'woff'
        font.save(target)
    with TTFont(path, recalcBBoxes=False) as ttf, TTFont(target, recalcBBoxes=False) as woff:
        font_identity(woff, cps, weight)
        for tag in ('glyf','loca','hmtx','cmap','hhea','OS/2','name'):
            need(ttf.getTableData(tag) == woff.getTableData(tag), f'WOFF changed {tag}')


def evaluate(bounds_path, fill_path, cps, derived_manifest=None, weight=None):
    bounds = read_json(Path(str(bounds_path)+'.json'))
    fill = read_json(Path(str(fill_path)+'.json'))
    if weight is not None:
        for summary in (bounds,fill):
            need(summary.get('weight')==weight and summary.get('pen_width')==profile(weight)[1], 'Audit weight/pen profile mismatch')
    expected = {f'U+{cp:05X}' for cp in cps}
    need(not bounds['missing'] and not bounds['extra'] and not bounds['issues'], 'Structural bounds/metrics audit failure')
    with bounds_path.open(encoding='utf-8-sig',newline='') as f:
        rows = list(csv.DictReader(f))
    need(len(rows)==len(expected) and {r['glyph'] for r in rows}==expected, 'Incomplete bounds audit')
    digests = ({r['codepoint']:r['svg_sha256'] for r in read_json(derived_manifest)['glyphs']}
               if derived_manifest else None)
    if digests is not None:
        need(set(digests)==expected, 'Derived SVG coverage mismatch')
    for r in rows:
        if digests is not None:
            need(r['svg_sha256']==digests[r['glyph']], 'Bounds report SVG hash mismatch')
        need(r['status'] in ('OK','CHECK') and int(r['advance'])==1024, f"Structural audit failure: {r['glyph']}")
        stored = json.loads(r['stored_bounds'])
        need(len(stored)==4 and all(isinstance(v,(float,int)) and math.isfinite(v) for v in stored)
             and stored[1]>=-224 and stored[3]<=800, f"Invalid stored bounds: {r['glyph']}")
        need(math.isfinite(float(r['bounds_error'])), 'Non-finite curve bounds')
    with fill_path.open(encoding='utf-8-sig',newline='') as f:
        fr = list(csv.DictReader(f))
    need(len(fr)==len(expected) and {r['glyph'] for r in fr}==expected and fill['checked']==len(expected), 'Incomplete fill audit')
    for r in fr:
        if digests is not None:
            need(r['svg_sha256']==digests[r['glyph']], 'Fill report SVG hash mismatch')
        need(r['status'] in ('OK','CHECK'), f"Fill audit error: {r['glyph']}: {r.get('error')}")
        need(all(math.isfinite(float(r[k])) and float(r[k])>=0 for k in ('deep_extra_area','deep_missing_area','raw_difference_pct')), 'Invalid fill measure')
    # Keep original thresholds/reports. The 1000-unit area is a screening escalation, not topology proof.
    deep = [(r['glyph'],float(r['deep_extra_area'])+float(r['deep_missing_area'])) for r in fr]
    critical = [cp for cp,a in deep if a>=1000]
    review = [cp for cp,a in deep if a>=200]
    bounds_flags = [r['glyph'] for r in rows if r['status']=='CHECK']
    fill_flags = [r['glyph'] for r in fr if r['status']=='CHECK']
    need(set(bounds_flags)==set(bounds['flagged_glyphs']) and set(fill_flags)==set(fill['flagged']), 'Audit summary/CSV mismatch')
    return dict(status='blocked' if critical else ('needs-review' if bounds_flags or fill_flags else 'passed'),
                bounds_flags=bounds_flags, fill_flag_count=len(fill_flags), review_glyphs=review,
                critical_glyphs=critical, max_deep_area=max(a for _,a in deep),
                automatic_bounds_passed=bounds['passed'], automatic_fill_passed=fill['passed'])


def build(svg, out, fontforge, weights=(400,)):
    svg, out = svg.resolve(), out.resolve()
    source_manifest = svg/'manifest.json'
    cps = source_codepoints(read_json(source_manifest))
    source_hash = sha(source_manifest)
    commit = subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    need(not out.exists(), 'Use a fresh output directory (preserve prior build evidence)')
    out.mkdir(parents=True)
    derived = out/'svg'
    run([sys.executable,HERE/'tools/svg_preprocess.py','--input',svg,'--output',derived,'--tolerance','0.4'])
    need(read_json(derived/'preprocess-report.json')['source_manifest_sha256']==source_hash, 'Preprocess provenance mismatch')
    derived_hash = sha(derived/'manifest.json')
    reports = [derived/n for n in ('manifest.json','preprocess-report.json','preprocess-report.csv','preprocess-paths.csv')]
    files, profiles = [], []
    for weight in weights:
        style, width = profile(weight)
        ttf, woff = out/(stem(weight)+'.ttf'), out/(stem(weight)+'.woff')
        print(f'=== Native {style}: {weight}, pen {width} ===', flush=True)
        run([fontforge,'-script',HERE/'svg_to_ttf.py',derived,ttf,'--font-name',FAMILY,'--weight',weight])
        normalize_metadata(ttf, cps, weight)
        bounds, fill = Path(str(ttf)+'.audit.csv'), Path(str(ttf)+'.fill.csv')
        run([sys.executable,HERE/'tools/audit_font.py',derived,ttf,'--weight',weight],allowed=(0,2))
        run([sys.executable,HERE/'tools/audit_fill.py',derived,ttf,'--weight',weight],allowed=(0,2))
        quality = evaluate(bounds,fill,cps,derived/'manifest.json',weight)
        make_woff(ttf,woff,cps,weight)
        reports += [Path(str(ttf)+'.timings.csv'), bounds, Path(str(bounds)+'.json'), fill, Path(str(fill)+'.json')]
        files += [record(p,out) for p in (ttf,woff)]
        profiles.append(dict(weight=weight,style=style,pen_width=width,quality=quality))
        need(sha(source_manifest)==source_hash and sha(derived/'manifest.json')==derived_hash, 'Source manifest changed during build')
    status = 'blocked' if any(p['quality']['status']=='blocked' for p in profiles) else ('needs-review' if any(p['quality']['status']=='needs-review' for p in profiles) else 'passed')
    result = dict(schema_version=2, toolkit_version='1.4.0', source_commit=commit,
                  source_svg_manifest_sha256=source_hash, derived_svg_manifest_sha256=derived_hash,
                  glyph_count=len(cps), family=FAMILY, profiles=profiles, status=status,
                  metrics={'upm':1024,'ascent':800,'descent':224}, files=files,
                  reports=[record(p,out) for p in reports])
    write_json(out/'native-build-manifest.json',result)
    print(json.dumps(profiles,indent=2))
    need(status!='blocked','Critical fill screening flags: inspect artifact; release blocked')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--svg-dir',type=Path,default=ROOT/'svg')
    p.add_argument('--output',type=Path,default=ROOT/'build/native-contour')
    p.add_argument('--fontforge',default='fontforge',help='FontForge executable or extracted AppRun')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--weight',type=int,choices=tuple(PROFILES),default=400)
    group.add_argument('--all-weights',action='store_true')
    a=p.parse_args(); build(a.svg_dir,a.output,a.fontforge,tuple(PROFILES) if a.all_weights else (a.weight,))
