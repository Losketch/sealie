# Build five static weights with Native Contour

Native Contour is the second, independent build route in the repository, using the v1.5.0 multi-weight and glyph-sharding extension of the validated Regular v1.3.1 toolkit. It is included in the normal Build font from SVG workflow and in the verified draft-release asset workflow. The original variable route, all five compatible static masters, and the variable website remain unchanged. Native Contour is an additional five-weight static family, not a replacement for any compatible master.

## Build from the repository root

Use FontForge 20251009 (source commit `c41bdb922285f35defd1e1385adfd13bde1ab32a`, the version used for the earlier full-library test). The native builder uses FontForge's embedded Python and the standard library. The preprocessor and independent audits use normal Python 3.11 or newer. On Windows, use a FontForge executable with Python scripting support available on PATH.

```sh
python -m pip install -r requirements.txt
python -m pip install fonttools numpy scipy pycairo
python tools/sync_components.py --check
python tools/native_contour/tools/svg_preprocess.py --input svg --output build/native-contour/svg --tolerance 0.4
fontforge -script tools/native_contour/svg_to_ttf.py build/native-contour/svg build/native-contour/Regular.ttf --font-name "Sealie Native Contour"
```

The preprocessor creates a separate derived SVG directory with updated SHA-256 entries, path reports, and explicit Z closure for eligible exact loops. It never edits the maintained source or shared components. Use a fresh derived directory after upstream source changes; the preprocessor refuses an existing output directory (even an empty one). Do not point the upstream variable build at the derived directory.

For a quick sample, append `--limit 500` to the FontForge command and use a separate output such as `build/native-contour/Regular-sample.ttf`. The builder also supports repeated `--codepoint`, `--accuracy`, `--no-retry`, `--no-simplify`, `--trace-strokes`, and all other v1.3.1 flags. See `--help` for details. `--overwrite` is required to replace a font or its timing report.

The distinct family name in the example avoids collisions with the upstream installed family `Sealie`. Use `--font-name Sealie` only if deliberately making an alternative Regular of that family; do not install both Regular files together.

## Geometry and metrics

The preserved toolkit uses RDP tolerance 0.4, explicit M/L/Z, a circular pen of width 30 at Regular, round caps and joins, accuracy 1.0, simplification enabled, extrema insertion disabled, and `removeoverlap="contour"`. Each source stroke is expanded separately and its true curve bounds are checked before assembling the glyph. The existing adaptive accuracy retry and timing report are retained. There is no compatible-master construction, interpolation, or cross-stroke Boolean union in this route.

The toolkit retains the previously tested metric profile: 1024 UPM/advance, ascent 800, descent 224, baseline transform 832 (font y = source y - 32), zero line gap and USE_TYPO_METRICS. The upstream route uses 896/-192 and its own font metadata. The Native and normalized families are alternatives, not metric-identical replacements or interchangeable masters. All five Native weights share one preprocessed SVG directory. `--weight` selects 300/400/500/600/700 with pen widths 23.5/30/36.5/43/49.5. The source SVG retains its canonical 30-unit wrapper; pen width is a build parameter, not a source edit. Both audit tools infer the profile from OS/2 or accept `--weight` and reject a mismatch.

## Audit and acceptance

```sh
python tools/native_contour/tools/audit_font.py build/native-contour/svg build/native-contour/Regular.ttf
python tools/native_contour/tools/audit_fill.py build/native-contour/svg build/native-contour/Regular.ttf
```

For a subset font, pass the same `--limit` or repeated `--codepoint` arguments to both audits. The timing CSV, bounds CSV/JSON and fill CSV/JSON are written alongside the font. Use `--scale 3` on the fill audit for targeted review. A `CHECK` is a review flag, not a proof of damaged topology. The audit exit code and original thresholds are unchanged. Record any manually accepted deviations separately rather than silently suppressing them.

On the earlier local source snapshot, v1.3.1 built all 11,328 glyphs; one automatic bounds flag (U+3EBEC) and remaining small fill deviations were accepted by the user after visual review. That decision does not establish acceptance of later source revisions. Re-run the audits for the current checkout.

## Tests and diagnostic tools

```sh
python -m unittest discover -s tools/native_contour/tests -v
```

The toolkit and its historical probes are isolated under `tools/native_contour/`, including its original documentation, probes and test fixtures. The historical quick-start in its README assumes that directory as the working directory; use the repository-root commands above for integration. The historical test log is not a test result for a new checkout. The unit tests do not run the native FontForge engine; real font generation requires FontForge.

The original source manifest, original outline algorithm and tracked font binaries are unchanged. The original sources and included SVG fixtures are subject to the repository's SIL Open Font License 1.1. The complete workflow uses the additional pinned requirements file.


## Integrated build (recommended)

```sh
python -m pip install -r requirements.txt -r tools/native_contour/requirements.txt
python tools/sync_components.py --check
python tools/build_fonts.py --route all --svg-dir svg --output build
```

Use `--route normalized` or `--route native` to run only one route. `--fontforge PATH` selects the executable. Install Cairo on the host (on Ubuntu, `libcairo2`); the Native Contour requirements use cairocffi. The CI pins the official Linux FontForge 20251009 AppImage and verifies its SHA-256 before extracting it (no FUSE needed). Use a fresh `build/native-contour` directory for each integrated build. `tools/build_fonts.py --route native` runs all five weights with up to two weight-level workers and two glyph-level FontForge processes per active weight by default. Set `--native-workers 1` for serial weight execution or `--native-workers 5` to build all five weights concurrently; set `--glyph-workers 1` to disable intra-weight process parallelism or increase it according to CPU and RAM. `--glyph-shards` controls the number of SFD shards per weight and defaults to twice `--glyph-workers`. The original `--workers` flag only controls Normalized chunks. The standalone `build_regular.py --all-weights --workers N --glyph-workers M` uses the same bounded nested scheduler. Preprocessing runs once; a contiguous weighted partitioner balances estimated glyph cost while preserving Unicode order; it uses prior per-glyph timing history when available and SVG file size as the cold-start estimate. Preserving range order also keeps merged SFD glyph IDs in ascending Unicode order. Each FontForge process builds a disjoint subset into native SFD; a final FontForge process merges the SFD shards and generates one TTF. A failed shard prevents merge, and a failed weight prevents the final manifest from being written. For an isolated full single-weight diagnostic use `python tools/native_contour/build_regular.py --svg-dir svg --output build/native-bold --weight 700`; that single-weight manifest cannot be released. The existing diagnostic commands above remain available.

For example, to run a single local weight with four FontForge processes and eight balanced shards:

```sh
python tools/native_contour/build_regular.py --svg-dir svg --prepared-dir build/native-prepared --weight 600 --output build/native-semibold --glyph-workers 4 --glyph-shards 8
```

`--glyph-workers` limits concurrently running FontForge processes; `--glyph-shards` controls how finely the glyph set is split. SFD shards are intermediate files and are removed after the merge attempt or shard failure. Per-shard timing CSVs and the shard plan remain under `shards/weight-<weight>/` for diagnosis. The direct low-level `svg_to_ttf.py` command remains a single-process diagnostic path; use `build_regular.py` or `build_fonts.py` for sharded parallel generation.

The integrated native route creates five `Sealie-NativeContour-{Light,Regular,Medium,SemiBold,Bold}.ttf` and five lossless WOFFs, `native-build-manifest.json`, the derived SVG manifest, combined per-glyph timing reports and per-shard diagnostic timing/plan files. RIBBI and typographic name/license records and weight flags are filled without changing glyf bytes; WOFF geometry/metrics tables are checked against TTF. The original route additionally records `normalized-build-provenance.json`. The build workflow uploads `Sealie-SmallSeal-normalized` and `Sealie-NativeContour-static` separately, including build/audit evidence, so the existing artifact layout remains stable. The Pages workflow continues to use the original variable subsets.

## CI matrix and artifact assembly

`native-preprocess` validates sources, runs tests, and produces `Sealie-NativeContour-prepared` (a tar of the derived SVGs and their provenance). Five independent `native-weight` matrix jobs (`300`, `400`, `500`, `600`, `700`, `max-parallel: 5`, `fail-fast: false`) download that exact artifact. Each weight Runner launches two pinned FontForge processes at a time across four contiguous weighted SFD shards, then merges the shards, audits the final font and creates the corresponding WOFF. Each uploads a distinct `Sealie-NativeContour-weight-<weight>` artifact. A failed matrix job can be rerun without intentionally cancelling successful siblings. The `native-static` assembly job runs only after all five succeed, checks weight/pen profiles, the prepared manifest identity, source commit, report/file hashes, font identities and quality evidence, and writes the existing schema-2 `native-build-manifest.json`. Assembly does not run FontForge or recompute preprocessing. The final `Sealie-NativeContour-static` artifact preserves the release workflow's existing path and asset contract. Intermediate artifacts are temporary Actions storage; no fonts or derived SVGs are committed to Git.

For a local staged build (fresh directories required):

```sh
python tools/native_contour/build_regular.py --svg-dir svg --output build/native-prepared --prepare-only
# Repeat for weights 300, 400, 500, 600, 700 in separate processes, changing the weight and directory:
python tools/native_contour/build_regular.py --svg-dir svg --prepared-dir build/native-prepared --weight 300 --output build/native-weights/Sealie-NativeContour-weight-300 --glyph-workers 2 --glyph-shards 4
python tools/native_contour/build_regular.py --svg-dir svg --prepared-dir build/native-prepared --assemble-from build/native-weights --output build/native-contour
```

## Review and verified draft release

The weight-aware audit scripts retain their 2/3-unit bounds tolerances and 4-square-unit deep-fill threshold are unchanged. Exit code 2 is interpreted using the generated CSV/JSON, not treated as unconditional success. Missing glyphs, metric/advance problems, audit errors, and critical deep-fill differences (>=1000 square units) block the integrated build/release. Lesser flags are reported as `needs-review`; the >=200 square-unit subset is listed for priority review. This is a screening policy, not a topology proof. Review all five current weight reports, not the historical Windows Regular approval. The additional weights require fresh native FontForge validation. No prior glyph exceptions are hardcoded.

After the Normalized job and the Native matrix/assembly jobs succeed, review the Native Contour audit reports from the same **Build font from SVG** run on `main`. Create a draft release whose target is the exact build source commit (or use an existing tag pointing to that commit). In Actions, dispatch **Publish font release assets** on `main` with `build_run_id` (the numeric run ID in the URL), `release_tag`, and `accept_native_review` if needed. The workflow downloads both artifacts from that run, verifies the source commit and manifests, rechecks audit evidence, and attaches all 22 individual assets to the draft. It never commits, pushes, or creates a `release-assets-*` branch. The draft remains unpublished until you publish it manually. Artifact expiration may require a new build.

For a local alternative, extract both artifacts into their original `build/` paths and use a shallow checkout of the exact source commit:

```sh
python tools/prepare_release_assets.py --normalized-dir build --native-dir build/native-contour --output build/release-assets --release-tag v1.4.1 --accept-native-review "Reviewed the current artifact; remaining flags accepted after visual inspection"
gh release upload v1.4.1 build/release-assets/* --clobber
```

The tag and reason are examples. Check that the release is a draft and targets the build commit before a manual upload; prefer the workflow which enforces both. Omit the review argument when no review flags exist. The output contains only individual fonts, hashes, build evidence and licenses, not chunked Git payloads. Keep it ignored under `build/`; never commit generated assets. The original font names and all five Native weight asset names are unchanged. No full Git history is required.
