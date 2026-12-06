# Build Sealie from SVG sources

`svg/` contains the complete 11,328-codepoint font source. Reusable radicals live in `components/`. Each `Uxxxxx.svg` uses `viewBox="0 0 1024 1024"`, a fixed `data-advance="1024"`, the baseline-832 group transform and a 30-unit round pen. The SVG source remains the canonical editable geometry; the build never rewrites it.

## Output format

Sealie now uses OpenType CFF outlines rather than TrueType `glyf` outlines:

- Five static masters are emitted as `Light.otf`, `Regular.otf`, `Medium.otf`, `SemiBold.otf` and `Bold.otf`. Each is a CFF1 OTF and retains cubic Bézier outlines.
- `Variable.otf` is an OpenType variable font using CFF2 and the `wght` axis (300–700).
- `Regular.woff`, `Variable.woff` and the per-range variable WOFF subsets are web-delivery formats derived from those OTFs. `Regular.woff2` can be generated with `--woff2` by the standalone one-weight builder.
- There is no final `glyf`/`gvar` conversion and no `Cu2Qu` stage. CFF2 variation is assembled by FontTools `varLib` from the five compatible CFF masters.

All font files use 1024 UPM and 1024 advance width. FontForge's internal em metrics are 832 ascent + 192 descent; the existing hhea and OS/2 line metrics remain 896/-192. This distinction keeps the SVG grid, advance and font line metrics consistent without scaling the source outlines.

## Build

With Python 3.12 or newer and FontForge 2025-10-09, run from the repository root:

```sh
python -m pip install -r requirements.txt
fontforge -version
python -m unittest discover -s tests
python tools/build_normalized_fonts.py --svg-dir svg --output build --workers 2 --fontforge fontforge
```

The build creates the five static OTF masters, the CFF2 variable OTF, full WOFF files, per-range variable WOFF subsets, `variable.css` and `build-manifest.json`. The standalone `tools/svg_font.py` builder also writes a Regular WOFF2 by default; pass `--no-woff2` to omit it.

The build uses FontForge as the sole stroke-expansion engine. Python validates SVG data, fits the maintained M/L centerlines to cubic Bézier segments in memory, schedules chunks and assembles the fonts. The cubic fit uses a Schneider-style least-squares fitter; endpoints are exact, the source-vertex error target is 0.4 font units, and turns of 55 degrees or more remain explicit corners. Closed smooth loops use deterministic anchors. SVG files, their hashes and the component atlas are not rewritten.

FontForge expands each source stroke independently with a circular nib, round caps and round joins. Accuracy is 0.05; extrema and simplification are disabled, and no overlap union is performed. This preserves the independently authored strokes and avoids changing their geometry during the build.

## Variable topology

The five CFF masters are checked as cubic outlines. FontTools `varLib` builds CFF2 directly from those masters and rejects incompatible charstring topology. A topology mismatch is a hard error naming the affected glyph when the underlying CFF merge reports it. There is no alternate stroker, no per-glyph fallback and no quadratic conversion that can silently change node topology.

The final static OTFs are rebuilt deterministically from the CFF chunks. FontForge's repeated empty `.null` and `nonmarkingreturn` entries are checked and deduplicated; non-empty or metrically inconsistent reserved glyphs cause an error. `.notdef` must be identical across chunks. The output serializer fixes font timestamps and metadata so identical source, FontForge and FontTools versions produce byte-identical OTFs.

Chunks contain at most 64 glyphs, with up to four workers by default. Exact-input chunk caches are stored under the selected cache directory. The complete variable OTF is built from the merged five full-font CFF masters; per-chunk CFF2 variable OTFs provide the webfont subsets.

## Edit glyphs or shared radicals

Preserve the SVG wrapper: `viewBox="0 0 1024 1024"`, `data-advance="1024"`, the baseline-832 group transform, codepoint and round-stroke attributes. Paths accept explicit absolute `M`, `L` and terminal `Z`, with one path per stroke. Keep the current coordinate precision. Arbitrary transforms, filled shapes and other path commands are rejected.

After an intentional individual edit, refresh the manifest and rebuild:

```sh
python tools/svg_font.py --svg-dir svg --refresh-manifest
python tools/sync_components.py --check
python tools/build_normalized_fonts.py --svg-dir svg --output build --workers 2
```

For an assigned radical, edit its canonical SVG in `components/`, then run:

```sh
python tools/sync_components.py --apply
python tools/sync_components.py --check
python tools/build_normalized_fonts.py --svg-dir svg --output build --workers 2
```

Refreshing hashes records changed bytes, not visual approval. The build reads only unique codepoints listed in `svg/manifest.json`; missing or stale files fail. Historical authoring hashes preserve lineage, while `svg_sha256` binds the current source.

## Validation

Run:

```sh
python -m unittest discover -s tests
python tools/cleanup_caps.py --check
python tools/cleanup_centerlines.py --check
python tools/check_composition.py --check
```

The CFF tests validate static OTF chunk merging, reserved glyph handling, 1024 UPM/advance, deterministic serialization, CFF2 variable construction, named-weight instancing and rejection of incompatible cubic topology. The end-to-end tests additionally require FontForge 2025-10-09 and the repository's `tests/sample-svg` fixtures.

## Downloads and browser preview

The stable release provides the five static OTFs, the CFF2 variable OTF, Regular/variable WOFFs, hashes and licenses. The live specimen continues to load `fonts/variable.css` and the per-range WOFF subsets; the web delivery format does not change when the desktop font changes from TTF to OTF.
