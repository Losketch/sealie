"""Build deterministic static CFF OTF and variable CFF2 OTF fonts."""
from __future__ import annotations

from pathlib import Path

from fontTools.designspaceLib import (
    AxisDescriptor,
    DesignSpaceDocument,
    InstanceDescriptor,
    SourceDescriptor,
)
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont
from fontTools.varLib import build as build_varlib

FONT_UNITS_PER_EM = 1024
FONT_ASCENT = 896
FONT_DESCENT = -192
FONT_CREATED = 3875126400
FONT_REVISION = 1.4
RESERVED_GLYPHS = frozenset((".null", "nonmarkingreturn"))
WEIGHTS = (300, 400, 500, 600, 700)
STYLES = ("Light", "Regular", "Medium", "SemiBold", "Bold")
WIDTHS = (23.5, 30.0, 36.5, 43.0, 49.5)


def _record_glyph(glyph_set, name):
    pen = RecordingPen()
    glyph_set[name].draw(pen)
    return pen.value


def _glyph_bounds(glyph_set, name):
    pen = BoundsPen(glyph_set)
    glyph_set[name].draw(pen)
    return pen.bounds


def _is_empty_glyph(glyph_set, name):
    return _glyph_bounds(glyph_set, name) is None and not _record_glyph(glyph_set, name)


def _font_names(family: str, style: str):
    ps_family = "".join(c for c in family if c.isascii() and c.isalnum()) or "Sealie"
    ps_name = f"{ps_family}-{style}"
    return ps_name, {
        "copyright": "Copyright 2026 ieb and Sealie contributors.",
        "familyName": family,
        "styleName": style,
        "uniqueFontIdentifier": f"{ps_family};1.4.0;{style}",
        "fullName": f"{family} {style}",
        "psName": ps_name,
        "version": "Version 1.400; FontForge cubic centerlines",
        "description": "Small Seal rounded monoline; CFF cubic outlines.",
        "licenseDescription": "Licensed under the SIL Open Font License, Version 1.1.",
        "licenseInfoURL": "https://openfontlicense.org/",
        "typographicFamily": family,
        "typographicSubfamily": style,
    }


def _set_deterministic_metadata(font, weight: int):
    if "DSIG" in font:
        del font["DSIG"]
    head = font["head"]
    head.created = FONT_CREATED
    head.modified = FONT_CREATED
    head.fontRevision = FONT_REVISION
    head.macStyle = 1 if weight >= 700 else 0
    font.recalcTimestamp = False


def merge_cff_chunks(
    paths,
    target,
    expected,
    family="Sealie",
    style="Regular",
    weight=400,
):
    """Merge FontForge CFF OTF chunks into one deterministic static OTF.

    The merge copies cubic outlines through pens rather than concatenating CFF
    INDEX bytes, so each output CharString is bound to the destination font's
    PrivateDict and GlobalSubrs. FontForge's repeated empty .null and
    nonmarkingreturn glyphs are validated and omitted from the final font.
    """
    paths = [Path(path) for path in paths]
    target = Path(target)
    if not paths:
        raise ValueError("At least one CFF OTF chunk is required")

    cmap = {}
    charstrings = {}
    metrics = {}
    bounds = {}
    reserved_metrics = {}
    notdef_recording = None
    notdef_metric = None

    for path in paths:
        with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as source:
            if source.sfntVersion != "OTTO" or "CFF " not in source or "CFF2" in source:
                raise ValueError(f"Expected a static CFF OTF chunk: {path}")
            upem = source["head"].unitsPerEm
            if upem != FONT_UNITS_PER_EM:
                raise ValueError(
                    f"FontForge output has unexpected unitsPerEm: {upem} (expected 1024)"
                )
            glyph_set = source.getGlyphSet()
            source_cmap = source.getBestCmap()

            for name in RESERVED_GLYPHS:
                if name not in source.getGlyphOrder():
                    continue
                if not _is_empty_glyph(glyph_set, name):
                    raise ValueError("Unexpected non-empty FontForge reserved glyph: " + name)
                metric = source["hmtx"][name]
                previous = reserved_metrics.setdefault(name, metric)
                if previous != metric:
                    raise ValueError(
                        "Inconsistent FontForge reserved glyph metrics across chunks: " + name
                    )

            if ".notdef" not in source.getGlyphOrder():
                raise ValueError(f"FontForge chunk has no .notdef glyph: {path}")
            current_notdef = _record_glyph(glyph_set, ".notdef")
            current_notdef_metric = source["hmtx"][".notdef"]
            if notdef_recording is None:
                notdef_recording = current_notdef
                notdef_metric = current_notdef_metric
            elif current_notdef != notdef_recording or current_notdef_metric != notdef_metric:
                raise ValueError("FontForge generated inconsistent .notdef outlines across chunks")

            for cp, name in source_cmap.items():
                if cp in cmap:
                    raise ValueError(f"Duplicate codepoint U+{cp:04X} across chunks")
                if name in charstrings:
                    raise ValueError("Duplicate glyph across chunks: " + name)
                if name not in glyph_set:
                    raise ValueError("CFF cmap references missing glyph: " + name)
                advance, lsb = source["hmtx"][name]
                if advance != FONT_UNITS_PER_EM:
                    raise ValueError(
                        f"Unexpected advance for {name}: {advance} (expected 1024)"
                    )
                glyph_bounds = _glyph_bounds(glyph_set, name)
                if glyph_bounds is None:
                    raise ValueError("Empty FontForge glyph: " + name)
                x_min, y_min, x_max, y_max = glyph_bounds
                if (x_min < 0 or x_max > 1024 or y_min < -192 or y_max > 896):
                    raise ValueError("Glyph exceeds fixed em/line metrics: " + name)

                pen = T2CharStringPen(advance, None, roundTolerance=0)
                glyph_set[name].draw(pen)
                charstrings[name] = pen.getCharString()
                metrics[name] = (advance, lsb)
                bounds[name] = glyph_bounds
                cmap[cp] = name

    if cmap != expected:
        missing = sorted(set(expected) - set(cmap))
        extra = sorted(set(cmap) - set(expected))
        raise ValueError(f"Merged repertoire mismatch; missing={missing[:5]}, extra={extra[:5]}")

    order = [".notdef"] + [cmap[cp] for cp in sorted(cmap)]
    if set(charstrings) != set(order) - {".notdef"}:
        raise ValueError("Merged CFF glyph set differs from the SVG manifest")

    # Rebuild .notdef into the destination font, too.
    notdef_pen = T2CharStringPen(notdef_metric[0], None, roundTolerance=0)
    # The .notdef outline is available from the first chunk. Re-open only that
    # chunk so no source charstring or subroutine object leaks into the result.
    with TTFont(paths[0], recalcBBoxes=False, recalcTimestamp=False) as source:
        source.getGlyphSet()[".notdef"].draw(notdef_pen)
    charstrings[".notdef"] = notdef_pen.getCharString()
    metrics[".notdef"] = notdef_metric
    with TTFont(paths[0], recalcBBoxes=False, recalcTimestamp=False) as source:
        notdef_bounds = _glyph_bounds(source.getGlyphSet(), ".notdef")
    if notdef_bounds is not None:
        bounds[".notdef"] = notdef_bounds

    ps_name, name_strings = _font_names(family, style)
    fb = FontBuilder(FONT_UNITS_PER_EM, isTTF=False)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(expected)
    all_bounds = list(bounds.values())
    font_bbox = [
        round(min(b[0] for b in all_bounds)),
        round(min(b[1] for b in all_bounds)),
        round(max(b[2] for b in all_bounds)),
        round(max(b[3] for b in all_bounds)),
    ]
    fb.setupCFF(
        ps_name,
        {
            "FullName": f"{family} {style}",
            "FamilyName": family,
            "Weight": style,
            "FontBBox": font_bbox,
        },
        charstrings,
        {},
    )
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=FONT_ASCENT, descent=FONT_DESCENT, lineGap=0)
    selection = (1 << 5) if weight >= 700 else ((1 << 6) if weight == 400 else 0)
    fb.setupOS2(
        sTypoAscender=FONT_ASCENT,
        sTypoDescender=FONT_DESCENT,
        sTypoLineGap=0,
        usWinAscent=FONT_ASCENT,
        usWinDescent=-FONT_DESCENT,
        usWeightClass=int(weight),
        fsSelection=selection,
        sxHeight=512,
        sCapHeight=704,
    )
    fb.setupNameTable(name_strings)
    fb.setupPost(keepGlyphNames=True)
    fb.setupMaxp()

    font = fb.font
    head = font["head"]
    head.xMin, head.yMin, head.xMax, head.yMax = font_bbox
    font["CFF "].cff.topDictIndex[0].FontBBox = font_bbox

    hhea = font["hhea"]
    hhea.advanceWidthMax = max(advance for advance, _ in metrics.values())
    hhea.minLeftSideBearing = min(lsb for _, lsb in metrics.values())
    right_bearings = []
    extents = []
    for name, (advance, lsb) in metrics.items():
        glyph_bounds = bounds.get(name)
        if glyph_bounds is None:
            width = 0
        else:
            width = glyph_bounds[2] - glyph_bounds[0]
        right_bearings.append(advance - lsb - width)
        extents.append(lsb + width)
    hhea.minRightSideBearing = round(min(right_bearings))
    hhea.xMaxExtent = round(max(extents))

    os2 = font["OS/2"]
    os2.recalcUnicodeRanges(font)
    os2.recalcAvgCharWidth(font)
    os2.usFirstCharIndex = min(min(cmap), 65535)
    os2.usLastCharIndex = min(max(cmap), 65535)
    _set_deterministic_metadata(font, int(weight))

    target.parent.mkdir(parents=True, exist_ok=True)
    font.save(target)
    font.close()

    with TTFont(target, recalcBBoxes=False, recalcTimestamp=False) as check:
        if check.sfntVersion != "OTTO" or "CFF " not in check or "CFF2" in check:
            raise ValueError("Merged static font is not a CFF OTF")
        if check["head"].unitsPerEm != FONT_UNITS_PER_EM:
            raise ValueError("Merged static OTF has an invalid unitsPerEm")
        if check.getBestCmap() != expected or check.getGlyphOrder() != order:
            raise ValueError("Merged OTF cmap/glyph order mismatch")
        if check["hmtx"].metrics != metrics:
            raise ValueError("Merged OTF horizontal metrics mismatch")
    return target


def _glyph_topology(glyph_set, glyph_name):
    """Return the ordered CFF drawing operators without their coordinates."""
    pen = RecordingPen()
    glyph_set[glyph_name].draw(pen)
    return tuple(operator for operator, _arguments in pen.value)


def _first_topology_difference(reference, candidate):
    limit = max(len(reference), len(candidate))
    for index in range(limit):
        left = reference[index] if index < len(reference) else "<end>"
        right = candidate[index] if index < len(candidate) else "<end>"
        if left != right:
            return index, left, right
    return None


def validate_cff_master_topology(master_paths, expected_cmap, expected_order):
    """Fail early if native FontForge masters are not CFF2-interpolable.

    This is diagnostic only: it never inserts points, splits curves, rotates
    contours, or modifies any source master.
    """
    reference_path = Path(master_paths[STYLES.index("Regular")])
    with TTFont(reference_path, recalcBBoxes=False, recalcTimestamp=False) as reference_font:
        reference_set = reference_font.getGlyphSet()
        reference_signatures = {
            name: _glyph_topology(reference_set, name)
            for name in expected_order
            if name not in RESERVED_GLYPHS
        }

    codepoint_by_name = {name: cp for cp, name in expected_cmap.items()}
    for style, path in zip(STYLES, master_paths):
        if style == "Regular":
            continue
        with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as candidate_font:
            candidate_set = candidate_font.getGlyphSet()
            for name, reference_signature in reference_signatures.items():
                candidate_signature = _glyph_topology(candidate_set, name)
                difference = _first_topology_difference(
                    reference_signature, candidate_signature
                )
                if difference is None:
                    continue
                index, reference_operator, candidate_operator = difference
                codepoint = codepoint_by_name.get(name)
                label = f"U+{codepoint:05X}" if codepoint is not None else name
                raise ValueError(
                    "CFF2 native-master topology mismatch: "
                    f"{label} ({name}), Regular vs {style}, command index {index}: "
                    f"Regular={reference_operator}, {style}={candidate_operator}; "
                    "FontForge Change Weight did not produce compatible outlines"
                )


def build_variable_font(master_paths, target, family="Sealie"):
    """Build a CFF2 variable OTF from five compatible CFF1 OTF masters."""
    master_paths = [Path(path).resolve() for path in master_paths]
    if len(master_paths) != len(WEIGHTS):
        raise ValueError("A CFF2 variable font requires exactly five weight masters")

    expected_cmap = None
    expected_order = None
    reserved_reference = {}
    for style, path in zip(STYLES, master_paths):
        with TTFont(path, recalcBBoxes=False, recalcTimestamp=False) as master:
            if master.sfntVersion != "OTTO" or "CFF " not in master or "CFF2" in master:
                raise ValueError(f"Expected a static CFF OTF master: {path}")
            if master["head"].unitsPerEm != FONT_UNITS_PER_EM:
                raise ValueError(f"{style} master does not use 1024 UPM")
            cmap = master.getBestCmap()
            order = master.getGlyphOrder()
            if expected_cmap is None:
                expected_cmap, expected_order = cmap, order
            elif cmap != expected_cmap or order != expected_order:
                raise ValueError(f"CFF master cmap/glyph order mismatch: {style}")
            reserved = {}
            glyph_set = master.getGlyphSet()
            for name in RESERVED_GLYPHS:
                if name in order:
                    if not _is_empty_glyph(glyph_set, name):
                        raise ValueError("Unexpected non-empty FontForge reserved glyph: " + name)
                    reserved[name] = master["hmtx"][name]
                    previous = reserved_reference.setdefault(name, reserved[name])
                    if previous != reserved[name]:
                        raise ValueError(
                            "Inconsistent FontForge reserved glyph metrics across masters: " + name
                        )
            if ".notdef" in order and master["hmtx"][".notdef"][0] != FONT_UNITS_PER_EM:
                raise ValueError(f"Unexpected .notdef advance width in {style}")
            for name in order:
                if name in RESERVED_GLYPHS:
                    continue
                if master["hmtx"][name][0] != FONT_UNITS_PER_EM:
                    raise ValueError(f"Unexpected advance width in {style}: {name}")

    try:
        validate_cff_master_topology(master_paths, expected_cmap, expected_order)
    except Exception as exc:
        raise ValueError(f"CFF2 native-master topology validation failed: {exc}") from exc

    document = DesignSpaceDocument()
    axis = AxisDescriptor()
    axis.name = "Weight"
    axis.tag = "wght"
    axis.minimum = 300
    axis.default = 400
    axis.maximum = 700
    document.addAxis(axis)

    for weight, style, path in zip(WEIGHTS, STYLES, master_paths):
        source = SourceDescriptor()
        source.name = style
        source.path = str(path)
        source.location = {"Weight": weight}
        if weight == 400:
            source.copyInfo = True
            source.copyLib = True
            source.copyGroups = True
            source.copyFeatures = True
        document.addSource(source)

        instance = InstanceDescriptor()
        instance.name = f"{family} {style}"
        instance.familyName = family
        instance.styleName = style
        instance.postScriptFontName = f"Sealie-{style}"
        instance.location = {"Weight": weight}
        document.addInstance(instance)

    try:
        variable, _model, _master_files = build_varlib(document)
    except Exception as exc:
        raise ValueError(f"CFF2 variable-font topology/build failure: {exc}") from exc

    if "DSIG" in variable:
        del variable["DSIG"]
    if "CFF2" not in variable or "CFF " in variable or "glyf" in variable or "gvar" in variable:
        raise ValueError("FontTools did not produce a CFF2 OpenType variable font")
    if variable["head"].unitsPerEm != FONT_UNITS_PER_EM:
        raise ValueError("CFF2 variable font does not use 1024 UPM")
    if variable.getBestCmap() != expected_cmap or variable.getGlyphOrder() != expected_order:
        raise ValueError("CFF2 variable font repertoire/order mismatch")
    _set_deterministic_metadata(variable, 400)

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    variable.save(target)
    variable.close()

    with TTFont(target, recalcBBoxes=False, recalcTimestamp=False) as check:
        if "CFF2" not in check or "CFF " in check or check.sfntVersion != "OTTO":
            raise ValueError("Saved variable font is not CFF2 OTF")
        if check["head"].unitsPerEm != FONT_UNITS_PER_EM:
            raise ValueError("Saved variable OTF has an invalid UPM")
        if [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in check["fvar"].axes] != [
            ("wght", 300, 400, 700)
        ]:
            raise ValueError("Saved variable OTF has an unexpected weight axis")
    return target


def save_webfont(source, target, flavor="woff"):
    with TTFont(source, recalcBBoxes=False, recalcTimestamp=False) as font:
        if "DSIG" in font:
            del font["DSIG"]
        font.recalcTimestamp = False
        font.flavor = flavor
        font.save(target)
    with TTFont(source, recalcBBoxes=False, recalcTimestamp=False) as original, \
         TTFont(target, recalcBBoxes=False, recalcTimestamp=False) as check:
        if check.getBestCmap() != original.getBestCmap():
            raise ValueError(f"{flavor.upper()} cmap mismatch: {target}")
        if ("CFF2" in original) != ("CFF2" in check):
            raise ValueError(f"{flavor.upper()} outline flavor mismatch: {target}")
