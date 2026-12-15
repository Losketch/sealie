# Build static Regular with Native Contour

Native Contour is the second, independent build route in the repository, using the validated v1.3.1 toolkit. It is included in the normal Build font from SVG workflow and in the verified draft-release asset workflow. The original variable route, all five compatible static masters, and the variable website remain unchanged. Native Contour Regular is an additional static family, not a replacement for the compatible Regular master.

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

The preserved toolkit uses RDP tolerance 0.4, explicit M/L/Z, a circular pen of width 30, round caps and joins, accuracy 1.0, simplification enabled, extrema insertion disabled, and `removeoverlap="contour"`. Each source stroke is expanded separately and its true curve bounds are checked before assembling the glyph. The existing adaptive accuracy retry and timing report are retained. There is no compatible-master construction, interpolation, or cross-stroke Boolean union in this route.

The toolkit retains the previously tested metric profile: 1024 UPM/advance, ascent 800, descent 224, baseline transform 832 (font y = source y - 32), zero line gap and USE_TYPO_METRICS. The upstream route uses 896/-192 and its own font metadata. These two Regular files are alternatives, not metric-identical replacements or interchangeable masters. The toolkit remains Regular-only; the other four independent Native Contour weights are not implemented by this patch.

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

The complete v1.3.1 toolkit is isolated under `tools/native_contour/`, including its original documentation, probes and test fixtures. The historical quick-start in its README assumes that directory as the working directory; use the repository-root commands above for integration. The historical test log is not a test result for a new checkout. The unit tests do not run the native FontForge engine; real font generation requires FontForge.

The original source manifest, original outline algorithm and tracked font binaries are unchanged. The original sources and included SVG fixtures are subject to the repository's SIL Open Font License 1.1. The complete workflow uses the additional pinned requirements file.


## Integrated build (recommended)

```sh
python -m pip install -r requirements.txt -r tools/native_contour/requirements.txt
python tools/sync_components.py --check
python tools/build_fonts.py --route all --svg-dir svg --output build
```

Use `--route normalized` or `--route native` to run only one route. `--fontforge PATH` selects the executable. Install Cairo on the host (on Ubuntu, `libcairo2`); the Native Contour requirements use cairocffi. The CI pins the official Linux FontForge 20251009 AppImage and verifies its SHA-256 before extracting it (no FUSE needed). Use a fresh `build/native-contour` directory for each integrated build. The existing diagnostic commands above remain available.

The integrated native route creates `Sealie-NativeContour-Regular.ttf`, a lossless WOFF, `native-build-manifest.json`, the derived SVG manifest, and all original audit and timing reports. Name/license records are filled without changing glyf bytes; WOFF geometry/metrics tables are checked against TTF. The original route additionally records `normalized-build-provenance.json`. The build workflow uploads `Sealie-SmallSeal-normalized` and `Sealie-NativeContour-Regular` separately, including build/audit evidence, so the existing artifact layout remains stable. The Pages workflow continues to use the original variable subsets.

## Review and verified draft release

The original audit scripts and their 2/3-unit bounds tolerances and 4-square-unit deep-fill threshold are unchanged. Exit code 2 is interpreted using the generated CSV/JSON, not treated as unconditional success. Missing glyphs, metric/advance problems, audit errors, and critical deep-fill differences (>=1000 square units) block the integrated build/release. Lesser flags are reported as `needs-review`; the >=200 square-unit subset is listed for priority review. This is a screening policy, not a topology proof. Review the current artifact, not the historical Windows approval. No prior glyph exceptions are hardcoded.

After both jobs succeed, review the Native Contour audit reports from the same **Build font from SVG** run on `main`. Create a draft release whose target is the exact build source commit (or use an existing tag pointing to that commit). In Actions, dispatch **Publish font release assets** on `main` with `build_run_id` (the numeric run ID in the URL), `release_tag`, and `accept_native_review` if needed. The workflow downloads both artifacts from that run, verifies the source commit and manifests, rechecks audit evidence, and attaches all 14 individual assets to the draft. It never commits, pushes, or creates a `release-assets-*` branch. The draft remains unpublished until you publish it manually. Artifact expiration may require a new build.

For a local alternative, extract both artifacts into their original `build/` paths and use a shallow checkout of the exact source commit:

```sh
python tools/prepare_release_assets.py --normalized-dir build --native-dir build/native-contour --output build/release-assets --release-tag v1.4.1 --accept-native-review "Reviewed the current artifact; remaining flags accepted after visual inspection"
gh release upload v1.4.1 build/release-assets/* --clobber
```

The tag and reason are examples. Check that the release is a draft and targets the build commit before a manual upload; prefer the workflow which enforces both. Omit the review argument when no review flags exist. The output contains only individual fonts, hashes, build evidence and licenses, not chunked Git payloads. Keep it ignored under `build/`; never commit generated assets. The original font names and distinct Native assets are unchanged. No full Git history is required.
