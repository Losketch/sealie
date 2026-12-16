> **Repository integration (v1.5.1 static weights):** this is the historical v1.3.1 Regular documentation. `svg_to_ttf.py --weight 300|400|500|600|700` selects the pen width; default 400 preserves Regular. The independent audits infer the weight from OS/2 or accept `--weight`. See [the current build and release guide](../../docs/BUILD-STATIC-NATIVE.md) for the full five-weight route. Historical probes remain Regular-only.

# Sealie RDP Build Toolkit v1.3.1

Internal test release / 内部测试版。Only one build backend: native FontForge contour Stroke.

## Architecture

Original SVG → existing RDP preprocessor v1.1.0 → canonical M/L/Z source → one cubic FontForge layer per stroke → native Stroke → append outlines → TTF → independent bounds and raster fill audits.

- Defaults: `accuracy=1.0`, `simplify=True`, `extrema=False`, `removeoverlap="contour"`, circular nib, width 30, round cap/join. Exact settings from the accepted three-glyph probe. If all contour attempts fail for one glyph, the builder retries that whole glyph with `layer`; successful glyphs keep their own selected overlap mode. No cross-stroke boolean operation, `correctDirection`, extra simplification, or `repair_outline_spikes`.
- `svg_to_ttf.py` is the only main builder; no `--backend` switch and no `importOutlines()` fallback. Older probe scripts are diagnostic only, not a second build backend.
- Coordinate mapping: `x_font=x_source`, `y_font=y_source+800-832`. Match the probe's arithmetic order. Input schema and transform are strictly validated; only canonical `seal-centerline-1` M/L/Z, width 30, 1024 viewBox is supported. No cubic fitting, scaling, or new RDP.
- The existing preprocessor is byte-for-byte unchanged. Existing `build/svg-rdp04-closed` can be used directly.
- Per-stroke **true cubic curve bounds** and whole-glyph check, including finite points and closed output contours. Threshold remains 2 units. v1.3.0 incorrectly compared `layer.boundingBox()` (control-point bounds in FontForge 20251009) against the theoretical stroke bounds. v1.3.1 solves each cubic derivative for interior extrema without changing the geometry. The standard-library-only computation records `bounds_kind`, `expected_bounds`, `outward_error` and `inward_error` per stroke. Native Stroke parameters and the accuracy retry order are unchanged.
- The retry policy is **per glyph**: first rebuild the entire candidate at 1.0 → 0.5 → 0.25 → 0.1 (all Simplify True) → 0.25 with Simplify False using `contour`. Only if every contour attempt fails, rebuild the whole glyph from its source strokes using the same accuracy/simplify sequence with `layer`. Never mix contour and layer output within one glyph. If both overlap modes fail, do not generate or replace the target TTF. `--no-overlap-fallback` disables the automatic contour-to-layer stage; `--no-simplify` keeps every candidate unsimplified; `--no-retry` uses only the specified accuracy.
- Pure M-only open paths are skipped; drawn zero-length paths use FontForge's single-point round nib rather than a sequence of zero-length segments. This edge case is covered by mock tests only. All other centerlines retain their exact point order and closure.
- Fixed test metrics: UPM/advance 1024, ascent/descent 800/224, hhea and OS/2 line gap 0, USE_TYPO_METRICS true. Not a production multi-weight metrics decision.
- Timing CSV preserves import_s / import_mode / accuracy / simplify / attempt_count. Adds source_strokes, requested_removeoverlap, accepted removeoverlap, overlap_fallback, overlap_fallback_attempted, extrema and per-stroke records in attempts_json. Old cleanup column is removed. Native import_s includes local validation and all retries, including a whole-glyph contour-to-layer fallback; preflight parsing occurs before the total build timer. Compare wall-clock time separately if measuring end-to-end.
- Font output is written to a temporary sibling and replaced only after successful generation. Run post-generation audits separately; the builder does not automatically claim topology correctness or repair internal fill errors.

## Files

- `svg_to_ttf.py`: native-only static TTF builder.
- `tools/native_stroke.py`: source parsing, coordinate mapping, native stroke, per-stroke bounds.
- `tools/svg_preprocess.py`: unchanged RDP v1.1.0; `PREPROCESS.md` documents it.
- `tools/sealie_bounds.py`: schema, reference bounds, source hashes.
- `tools/audit_font.py`: independent static TTF cmap/bounds/advance/metrics audit.
- `tools/audit_fill.py`: existing Cairo/FontTools raster fill screening. Same scale/margin/threshold as prior version for comparable measurements.
- Root `*_probe.py`: historical standalone diagnostic scripts; optional and not used by the main builder. `svg_native_contour_probe.py` reproduces the last accepted experiment.
- `tests/fixtures`: 9 original SVG fixtures for preprocessing. `tests/native-fixtures`: 6 preprocessed historical glyphs for native input tests. Test fonts in this release are not generated with actual FontForge.

## Windows PowerShell quick start

Copy the toolkit contents into `sealienew`. FontForge 20251009 is the target. The main builder uses only FontForge and Python standard library. The independent audits run in normal Python:

```powershell
python -m pip install fonttools numpy scipy pycairo
fontforge -script svg_to_ttf.py --version
```

If needed (skip if already preprocessed):

```powershell
python tools/svg_preprocess.py --input svg --output build/svg-rdp04-closed --tolerance 0.4
```

### A. Seven historical cases (strict first attempt)

```powershell
$cps = 'U+3D060','U+3D14C','U+3D1BE','U+3D37F','U+3D66E','U+3D7F2','U+3D86E'
$cpArgs = @(); foreach ($cp in $cps) { $cpArgs += '--codepoint'; $cpArgs += $cp }
fontforge -script svg_to_ttf.py build/svg-rdp04-closed native-regression-v131.ttf --no-retry --trace-strokes @cpArgs
python tools/audit_font.py build/svg-rdp04-closed native-regression-v131.ttf @cpArgs
python tools/audit_fill.py build/svg-rdp04-closed native-regression-v131.ttf --scale 3 @cpArgs
```

If the strict test rejects a glyph, examine its per-stroke report, then rerun without `--no-retry` into a different file. A failed attempt is not a valid font.

### B. Same first 500 / 5000 as v1.2.0 (adaptive)

```powershell
fontforge -script svg_to_ttf.py build/svg-rdp04-closed you-native-500.ttf --limit 500
python tools/audit_font.py build/svg-rdp04-closed you-native-500.ttf --limit 500
python tools/audit_fill.py build/svg-rdp04-closed you-native-500.ttf --limit 500

fontforge -script svg_to_ttf.py build/svg-rdp04-closed you-native-5000.ttf --limit 5000
python tools/audit_font.py build/svg-rdp04-closed you-native-5000.ttf --limit 5000
python tools/audit_fill.py build/svg-rdp04-closed you-native-5000.ttf --limit 5000
```

The fill tool retains the sensitive default 4 units² threshold for comparison with prior reports; `CHECK` is a review flag, not proof of a broken glyph. Use `--min-deep-area 200` for prioritization only, `--scale 3` to recheck selected glyphs, and inspect small holes/spikes manually. Bounding boxes and raster masks cannot certify exact topology. There is no automatic fill-based retry or glyph replacement in this release. The full font must be validated again after any changes.

### C. Full set, only after regression/batch review

```powershell
fontforge -script svg_to_ttf.py build/svg-rdp04-closed you-native-all.ttf --trace-imports
python tools/audit_font.py build/svg-rdp04-closed you-native-all.ttf
python tools/audit_fill.py build/svg-rdp04-closed you-native-all.ttf
```

Use `--limit 0` or omit it for all input files. `--limit` and `--codepoint` are mutually exclusive. `--overwrite` is required to overwrite an existing output/report. `--accuracy 0.5`, `--no-simplify`, `--extrema`, `--remove-overlap layer|none` and `--no-overlap-fallback` are controlled-experiment options. The release default is `contour` with whole-glyph `layer` fallback only after all contour attempts fail. `--trace-strokes` identifies the stroke preceding a native warning. Avoid using old `--no-repair-spikes`, `--smooth-outline`, or `--backend` switches; they were intentionally removed/not implemented.

## Verification and known limitations

Run `python -m unittest discover -s tests -v`. 50 tests passed locally (20 preprocessor, 22 native/control logic, 8 curve-bounds tests, including 2,000 random cubics compared with FontTools). For the 40 strokes of the three accepted cases, the mock records verify exact equality of coordinates, closure, and Stroke arguments with the actual earlier probe script. This is a parameter/logic test, not a FontForge engine test. This environment lacks FontForge; actual native output, dot handling, corrected per-stroke check acceptance, performance and whole-font quality require testing on the user's FontForge 20251009. No full SVG dataset was available here. No remote repository was modified.
