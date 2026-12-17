"""Comprehensive automated QA & verification suite for MapFrame 3D Studio v4."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Set

import numpy as np
import trimesh

# Ensure map3d_studio_v4 is importable
V4_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = V4_DIR.parent
sys.path.insert(0, str(V4_DIR))

from fastapi.testclient import TestClient

from app.export_3mf import (
    _compute_plate_transforms,
    build_3mf_bytes,
    build_preview_glb_bytes,
    build_stl_zip_bytes,
)
from app.geo_processor import process_map_region
from app.main import app
from app.mesh_builder import (
    FILAMENT_META,
    FRAME_DEPTH_MM,
    MARKER_FOOTPRINT_XY_CLEARANCE_MM,
    MARKER_ROOF_CLEARANCE_MM,
    NFC_COLLAR_TOP_Z_MM,
    NFC_COLLAR_WALL_MM,
    NFC_FRONT_PLATE_THICK_MM,
    NFC_FRONT_RABBET_Z0_MM,
    NFC_UNDER_HEART_CAVITY_TOP_Z_MM,
    NFC_UNDER_HEART_FLOOR_Z_MM,
    NFC_UNDER_HEART_PAUSE_LAYER,
    NFC_UNDER_HEART_POCKET_STOP_Z_MM,
    NFC_XY_CLEARANCE_MM,
    TEXT_HEIGHT_MM,
    _backplate_width_mm,
    _marker_footprint_2d,
    _rounded_rect,
    build_all_meshes,
)
from app.models import (
    FilamentColor,
    FontKey,
    FrameStyle,
    GenerateRequest,
    MapMode,
    MarkerStyle,
    NfcPlacement,
    PreviewStats,
)

LOCATIONS = {
    "gorky_park": {
        "name": "Парк Горького",
        "center_lat": 55.7298,
        "center_lon": 37.6012,
        "capture_size_m": 800.0,
        "top_text": "ПАРК ГОРЬКОГО",
        "bottom_text": "55°43'47\" N • 37°36'04\" E",
    },
    "spb": {
        "name": "Санкт-Петербург",
        "center_lat": 59.9398,
        "center_lon": 30.3146,
        "capture_size_m": 650.0,
        "top_text": "САНКТ-ПЕТЕРБУРГ",
        "bottom_text": "59°56'23\" N • 30°18'52\" E",
    },
}

EXPECTED_COLORS: Dict[FilamentColor, str] = {
    FilamentColor.BLACK: "#18181b",
    FilamentColor.WHITE: "#f4f4f5",
    FilamentColor.BROWN: "#4a2c18",
    FilamentColor.EMERALD: "#0c6e58",
    FilamentColor.BLUE: "#2b9ed8",
    FilamentColor.RED: "#d92027",
}

FORBIDDEN_SUBSTRINGS = [
    "leaflet",
    "cartocdn",
    "себестоимость",
    "estimated_cost_rub",
    "₽",
]

# Pre-cache processed map_2d per (location, map_window_mm) to speed up repeated geometry tests
_MAP_CACHE: Dict[tuple, Any] = {}


def get_map_2d(req: GenerateRequest):
    nfc_uh = bool(req.nfc_enabled and req.nfc_placement == NfcPlacement.UNDER_HEART)
    key = (
        round(req.center_lat, 5),
        round(req.center_lon, 5),
        round(req.capture_size_m, 1),
        round(req.rotation_deg, 1),
        round(req.map_window_mm, 1),
        round(req.building_height_mult, 2),
        req.map_mode.value,
        req.marker_style.value,
        req.show_heart,
        round(req.heart_lat, 5) if req.heart_lat is not None else None,
        round(req.heart_lon, 5) if req.heart_lon is not None else None,
        round(req.heart_size_mm, 1),
        nfc_uh,
    )
    if key not in _MAP_CACHE:
        _MAP_CACHE[key] = process_map_region(req)
    return _MAP_CACHE[key]


def assert_mesh_valid(mesh, label: str) -> None:
    assert mesh is not None, f"{label}: mesh is None"
    assert len(mesh.vertices) > 0, f"{label}: empty vertices"
    assert len(mesh.faces) > 0, f"{label}: empty faces"
    assert np.isfinite(mesh.vertices).all(), f"{label}: non-finite vertices"
    assert mesh.is_watertight, f"{label}: mesh is NOT watertight"
    assert mesh.is_winding_consistent, f"{label}: mesh winding is NOT consistent"


def check_1_old_dirs_untouched() -> str:
    old_dirs = [
        WORKSPACE_ROOT / "map3d_generator",
        WORKSPACE_ROOT / "map3d_generator_v1",
        WORKSPACE_ROOT / "не прям удачно",
    ]
    details = []
    for d in old_dirs:
        assert d.exists() and d.is_dir(), f"Old directory missing: {d}"
        entries = list(d.iterdir())
        assert len(entries) > 0, f"Old directory is empty: {d}"
        details.append(f"{d.name} ({len(entries)} entries)")

    # Verify key files in map3d_generator still exist
    assert (WORKSPACE_ROOT / "map3d_generator" / "app" / "main.py").exists()
    assert (WORKSPACE_ROOT / "map3d_generator" / "static" / "index.html").exists()

    # Verify v4 launcher & deploy files exist
    assert (WORKSPACE_ROOT / "Запустить_Map3D_v4.bat").exists(), "Missing Запустить_Map3D_v4.bat"
    for fn in ("requirements.txt", "vercel.json", ".gitignore", ".vercelignore"):
        assert (V4_DIR / fn).exists(), f"Missing map3d_studio_v4/{fn}"

    return "Old dirs intact: " + ", ".join(details)


def check_2_forbidden_strings_and_assets() -> str:
    # Check PreviewStats schema has no cost fields
    stats_fields = set(PreviewStats.model_fields.keys())
    for bad in ("estimated_cost_rub", "cost_rub", "price_rub"):
        assert bad not in stats_fields, f"Forbidden field in PreviewStats: {bad}"
    for req_phys in ("scale_ratio", "two_story_mm", "street_width_mm", "fits_a1_bed"):
        assert req_phys in stats_fields, f"Missing print_physics field in PreviewStats: {req_phys}"

    # Scan app/*.py and non-vendor static files (HTML, CSS, JS, style JSONs)
    files_to_scan: List[Path] = []
    files_to_scan.extend((V4_DIR / "app").glob("*.py"))
    for p in (V4_DIR / "static").rglob("*"):
        if not p.is_file():
            continue
        if "vendor" in p.parts:
            # Ensure no leaflet file was copied into vendor
            assert "leaflet" not in p.name.lower(), f"Forbidden vendor file: {p}"
            continue
        files_to_scan.append(p)

    assert len(files_to_scan) >= 10, f"Too few files scanned: {len(files_to_scan)}"
    for fp in files_to_scan:
        text = fp.read_text(encoding="utf-8", errors="ignore")
        low = text.lower()
        for bad in FORBIDDEN_SUBSTRINGS:
            assert bad not in low, f"Forbidden string '{bad}' found in {fp.relative_to(V4_DIR)}"

    # Check vendor files exist
    vendor_dir = V4_DIR / "static" / "vendor"
    required_vendors = [
        "maplibre-gl.js",
        "maplibre-gl.css",
        "three.module.min.js",
        "OrbitControls.js",
        "GLTFLoader.js",
        "BufferGeometryUtils.js",
    ]
    for vf in required_vendors:
        vp = vendor_dir / vf
        assert vp.exists() and vp.stat().st_size > 1000, f"Missing/tiny vendor asset: {vf}"

    # Validate earth-light.json and earth-dark.json
    styles_dir = V4_DIR / "static" / "styles"
    style_summary = []
    for sname in ("earth-light.json", "earth-dark.json"):
        sp = styles_dir / sname
        assert sp.exists(), f"Missing style JSON: {sp}"
        raw = sp.read_text(encoding="utf-8")
        assert "tiles.openfreemap.org" in raw, f"{sname} does not reference tiles.openfreemap.org"
        assert "🇺🇦" not in raw and "flag" not in raw.lower(), f"Unexpected flag in {sname}"
        data = json.loads(raw)
        assert data.get("version") == 8, f"{sname} invalid MapLibre style version"
        layers = data.get("layers", [])
        assert len(layers) > 5, f"{sname} has too few layers: {len(layers)}"
        has_extrusion = any(ly.get("type") == "fill-extrusion" for ly in layers)
        assert has_extrusion, f"{sname} missing fill-extrusion 3D building layer"
        style_summary.append(f"{sname} ({len(layers)} layers, 3D fill-extrusion)")

    return f"Scanned {len(files_to_scan)} files (0 forbidden strings); " + ", ".join(style_summary)


def check_3_all_5_map_modes() -> str:
    checked_meshes = 0
    mode_reports = []

    for loc_key, loc in LOCATIONS.items():
        for mode in MapMode:
            req = GenerateRequest(
                center_lat=loc["center_lat"],
                center_lon=loc["center_lon"],
                capture_size_m=loc["capture_size_m"],
                top_text=loc["top_text"],
                bottom_text=loc["bottom_text"],
                map_mode=mode,
                frame_color=FilamentColor.BLACK,
                text_color=FilamentColor.WHITE,
                marker_color=FilamentColor.RED,
                include_backplate=True,
            )
            map_2d = get_map_2d(req)
            bundle = build_all_meshes(req, map_2d)

            assert len(bundle.parts) >= 4, f"{loc_key}/{mode.value}: too few parts"
            for part in bundle.parts:
                assert_mesh_valid(part.mesh, f"{loc_key}/{mode.value}/{part.name}")
                assert part.extruder_slot in (1, 2, 3, 4), (
                    f"{loc_key}/{mode.value}/{part.name}: invalid slot {part.extruder_slot}"
                )
                checked_meshes += 1

            parts_by_name = {p.name: p for p in bundle.parts}
            map_parts = [p for p in bundle.parts if p.assembly == "map"]

            if mode == MapMode.BLUE_RIVERS:
                wb = parts_by_name.get("Map_Water_Base")
                assert wb is not None, f"{loc_key}/blue_rivers: missing Map_Water_Base"
                assert wb.color_hex.lower() == "#2b9ed8", (
                    f"{loc_key}/blue_rivers: expected #2b9ed8, got {wb.color_hex}"
                )
                assert wb.filament_color == FilamentColor.BLUE
                # Map tile swaps = distinct map parts - 1 (height-based bands)
                map_swaps = len(map_parts) - 1
                assert map_swaps <= 2, f"{loc_key}/blue_rivers: map swaps {map_swaps} > 2"

            if mode == MapMode.PARKS_BLUE_WATER:
                wb = parts_by_name.get("Map_Water_Base")
                pm = parts_by_name.get("Map_Park_Mask")
                lm = parts_by_name.get("Map_Land_Mask")
                rf = parts_by_name.get("Map_Relief")
                assert all(x is not None for x in (wb, pm, lm, rf)), (
                    f"{loc_key}/parks_blue_water: missing expected map layers, got {list(parts_by_name.keys())}"
                )
                assert wb.color_hex.lower() == "#2b9ed8", "Map_Water_Base must be Blue"
                assert pm.color_hex.lower() == "#0c6e58", "Map_Park_Mask must be Emerald"
                assert lm.color_hex.lower() == "#18181b", "Map_Land_Mask must be Black"
                assert rf.color_hex.lower() == "#f4f4f5", "Map_Relief must be White"

                # Check strictly non-overlapping Z bands!
                wb_z0, wb_z1 = wb.mesh.bounds[0][2], wb.mesh.bounds[1][2]
                pm_z0, pm_z1 = pm.mesh.bounds[0][2], pm.mesh.bounds[1][2]
                lm_z0, lm_z1 = lm.mesh.bounds[0][2], lm.mesh.bounds[1][2]
                rf_z0, rf_z1 = rf.mesh.bounds[0][2], rf.mesh.bounds[1][2]

                eps = 1e-3
                assert wb_z0 >= -eps and wb_z1 <= pm_z0 + eps, (
                    f"Water/Park Z overlap: [{wb_z0:.2f},{wb_z1:.2f}] vs [{pm_z0:.2f},{pm_z1:.2f}]"
                )
                assert pm_z1 <= lm_z0 + eps, (
                    f"Park/Land Z overlap: [{pm_z0:.2f},{pm_z1:.2f}] vs [{lm_z0:.2f},{lm_z1:.2f}]"
                )
                assert lm_z1 <= rf_z0 + eps, (
                    f"Land/Relief Z overlap: [{lm_z0:.2f},{lm_z1:.2f}] vs [{rf_z0:.2f},{rf_z1:.2f}]"
                )

                map_slots = {p.extruder_slot for p in map_parts}
                assert map_slots.issubset({1, 2, 3, 4}) and len(map_slots) <= 4, (
                    f"parks_blue_water map slots invalid: {map_slots}"
                )
                mode_reports.append(
                    f"{loc_key}/parks_blue_water Z=[{wb_z0:.1f}..{wb_z1:.1f}, "
                    f"{pm_z0:.1f}..{pm_z1:.1f}, {lm_z0:.1f}..{lm_z1:.1f}, {rf_z0:.1f}..{rf_z1:.1f}]"
                )

    return f"All 5 modes × 2 cities verified ({checked_meshes} watertight meshes); " + "; ".join(mode_reports)


def check_4_frame_dimensions_and_backplate() -> str:
    loc = LOCATIONS["spb"]

    # GALLERY_MINIMAL
    req_g = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        frame_style=FrameStyle.GALLERY_MINIMAL,
        frame_color=FilamentColor.BROWN,
        text_color=FilamentColor.WHITE,
        include_backplate=True,
        map_window_mm=110.0,
    )
    b_g = build_all_meshes(req_g, get_map_2d(req_g))
    assert (b_g.frame_outer_width_mm, b_g.frame_outer_height_mm, b_g.frame_depth_mm) == (
        126.0,
        144.0,
        18.0,
    ), f"GALLERY_MINIMAL stats mismatch: {b_g.frame_outer_width_mm}x{b_g.frame_outer_height_mm}x{b_g.frame_depth_mm}"

    fb_g = next(p for p in b_g.parts if p.name == "Frame_Body")
    ext_g = fb_g.mesh.extents
    assert abs(ext_g[0] - 126.0) < 0.05 and abs(ext_g[1] - 144.0) < 0.05 and abs(ext_g[2] - 18.0) < 0.05, (
        f"GALLERY_MINIMAL mesh extents mismatch: {ext_g}"
    )

    # Backplate check
    bp = next(p for p in b_g.parts if p.name == "Frame_Backplate")
    assert_mesh_valid(bp.mesh, "Frame_Backplate")
    assert bp.filament_color == FilamentColor.BROWN and bp.color_hex.lower() == "#4a2c18", (
        f"Backplate color mismatch: {bp.filament_color} / {bp.color_hex}"
    )
    bp_ext = bp.mesh.extents
    assert abs(bp_ext[0] - 116.74) < 0.05 and abs(bp_ext[1] - 116.74) < 0.05, (
        f"Frame_Backplate XY extents mismatch: {bp_ext[0]:.2f} x {bp_ext[1]:.2f}"
    )
    assert abs(b_g.backplate_mm - 116.74) < 0.02, f"bundle.backplate_mm={b_g.backplate_mm}"

    # Check Z=0 elephant-foot chamfer width ~115.94 mm
    z0_verts = bp.mesh.vertices[bp.mesh.vertices[:, 2] < 0.05]
    assert len(z0_verts) > 0, "Frame_Backplate has no Z=0 vertices"
    chamfer_x = float(z0_verts[:, 0].max() - z0_verts[:, 0].min())
    chamfer_y = float(z0_verts[:, 1].max() - z0_verts[:, 1].min())
    assert abs(chamfer_x - 115.94) < 0.10 and abs(chamfer_y - 115.94) < 0.10, (
        f"Frame_Backplate Z=0 chamfer mismatch: {chamfer_x:.2f} x {chamfer_y:.2f} (expected ~115.94)"
    )

    # Check flush seating in rear rabbet (preview_offset z should place backplate flush at Z=0)
    bp_preview_z_min = bp.mesh.bounds[0][2] + bp.preview_offset[2]
    assert abs(bp_preview_z_min - 0.0) < 0.10, (
        f"Frame_Backplate not flush at rear rabbet Z=0: z_min={bp_preview_z_min:.2f}"
    )

    # SYMMETRIC_MINIMAL
    req_s = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        frame_style=FrameStyle.SYMMETRIC_MINIMAL,
        frame_color=FilamentColor.BLACK,
        text_color=FilamentColor.WHITE,
        include_backplate=True,
        map_window_mm=110.0,
    )
    b_s = build_all_meshes(req_s, get_map_2d(req_s))
    assert (b_s.frame_outer_width_mm, b_s.frame_outer_height_mm, b_s.frame_depth_mm) == (
        127.0,
        138.0,
        18.0,
    ), f"SYMMETRIC_MINIMAL stats mismatch: {b_s.frame_outer_width_mm}x{b_s.frame_outer_height_mm}x{b_s.frame_depth_mm}"
    fb_s = next(p for p in b_s.parts if p.name == "Frame_Body")
    ext_s = fb_s.mesh.extents
    assert abs(ext_s[0] - 127.0) < 0.05 and abs(ext_s[1] - 138.0) < 0.05 and abs(ext_s[2] - 18.0) < 0.05, (
        f"SYMMETRIC_MINIMAL mesh extents mismatch: {ext_s}"
    )

    return (
        f"GALLERY={ext_g[0]:.1f}×{ext_g[1]:.1f}×{ext_g[2]:.1f}mm, "
        f"SYMMETRIC={ext_s[0]:.1f}×{ext_s[1]:.1f}×{ext_s[2]:.1f}mm, "
        f"Backplate={bp_ext[0]:.2f}×{bp_ext[1]:.2f}mm (Z=0 chamfer {chamfer_x:.2f}×{chamfer_y:.2f}mm, flush z={bp_preview_z_min:.2f})"
    )


def check_5_all_6_colors_and_9_fonts() -> str:
    # Check all 6 filament colors
    assert set(FilamentColor) == set(EXPECTED_COLORS.keys()), "FilamentColor enum mismatch"
    for fc, exp_hex in EXPECTED_COLORS.items():
        name, hex_val = FILAMENT_META[fc]
        assert hex_val.lower() == exp_hex, f"Color {fc}: expected {exp_hex}, got {hex_val}"
        assert len(name) > 2

    loc = LOCATIONS["spb"]
    # Verify each color renders cleanly on frame/marker
    for fc, exp_hex in EXPECTED_COLORS.items():
        txt_col = FilamentColor.BLACK if fc == FilamentColor.WHITE else FilamentColor.WHITE
        req = GenerateRequest(
            center_lat=loc["center_lat"],
            center_lon=loc["center_lon"],
            capture_size_m=loc["capture_size_m"],
            frame_color=fc,
            text_color=txt_col,
            marker_color=fc,
            include_backplate=True,
        )
        bundle = build_all_meshes(req, get_map_2d(req))
        fb = next(p for p in bundle.parts if p.name == "Frame_Body")
        bp = next(p for p in bundle.parts if p.name == "Frame_Backplate")
        hp = next(p for p in bundle.parts if p.name == "Heart_Pin")
        assert fb.color_hex.lower() == exp_hex
        assert bp.color_hex.lower() == exp_hex
        assert hp.color_hex.lower() == exp_hex

    # Check all 9 Cyrillic fonts via HTTP + watertight Frame_Text
    client = TestClient(app)
    assert len(list(FontKey)) == 9, f"Expected 9 FontKeys, got {len(list(FontKey))}"
    font_ok = 0
    for fk in FontKey:
        resp = client.get(f"/api/fonts/{fk.value}.ttf")
        assert resp.status_code == 200, f"GET /api/fonts/{fk.value}.ttf -> {resp.status_code}"
        assert len(resp.content) > 10_000, f"Font {fk.value} too small: {len(resp.content)} bytes"
        assert resp.content[:4] in (b"\x00\x01\x00\x00", b"OTTO", b"true"), (
            f"Font {fk.value} invalid TTF/OTF header: {resp.content[:4]!r}"
        )

        req = GenerateRequest(
            center_lat=loc["center_lat"],
            center_lon=loc["center_lon"],
            capture_size_m=loc["capture_size_m"],
            top_text="САНКТ-ПЕТЕРБУРГ",
            bottom_text="МОСКВА • 2026",
            font_key=fk,
            subtitle_font_key=fk,
        )
        bundle = build_all_meshes(req, get_map_2d(req))
        ft = next((p for p in bundle.parts if p.name == "Frame_Text"), None)
        assert ft is not None, f"Font {fk.value}: missing Frame_Text"
        assert_mesh_valid(ft.mesh, f"Frame_Text[{fk.value}]")
        font_ok += 1

    return f"All 6 filament colors verified; all {font_ok}/9 Cyrillic fonts 200 OK & watertight Frame_Text"


def _extract_3mf_extruders(threemf_bytes: bytes, label: str) -> Set[str]:
    assert threemf_bytes[:2] == b"PK", f"{label}: not a ZIP/3MF archive"
    extruders: Set[str] = set()
    with zipfile.ZipFile(io.BytesIO(threemf_bytes), "r") as zf:
        names = zf.namelist()
        assert "3D/3dmodel.model" in names, f"{label}: missing 3D/3dmodel.model"
        assert "Metadata/model_settings.config" in names, f"{label}: missing Metadata/model_settings.config"
        cfg_xml = zf.read("Metadata/model_settings.config").decode("utf-8")
        root = ET.fromstring(cfg_xml)
        for meta in root.iter("metadata"):
            if meta.attrib.get("key") == "extruder":
                val = meta.attrib.get("value", "")
                extruders.add(val)
        # Also verify no cost/ruble string inside any text/xml file in 3mf
        for nm in names:
            if nm.endswith((".xml", ".config", ".txt", ".model")):
                txt = zf.read(nm).decode("utf-8", errors="ignore").lower()
                for bad in ("себестоимость", "estimated_cost_rub", "₽"):
                    assert bad not in txt, f"{label}/{nm}: forbidden string '{bad}'"
    assert len(extruders) > 0, f"{label}: no extruder metadata entries found"
    assert extruders.issubset({"1", "2", "3", "4"}), (
        f"{label}: AMS Lite violation! Extruders found: {sorted(extruders)}"
    )
    assert "5" not in extruders and "6" not in extruders
    return extruders


def check_6_strict_ams_lite_4_slot_3mf_and_zip() -> str:
    # Worst-case 6-color request:
    # parks_blue_water (Blue, Emerald, Black, White) + Brown frame + Red marker = 6 distinct colors!
    loc = LOCATIONS["gorky_park"]
    req = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        top_text=loc["top_text"],
        bottom_text=loc["bottom_text"],
        map_mode=MapMode.PARKS_BLUE_WATER,
        frame_color=FilamentColor.BROWN,
        text_color=FilamentColor.WHITE,
        marker_color=FilamentColor.RED,
        include_backplate=True,
        exclude_marker_from_3mf=False,
    )
    bundle = build_all_meshes(req, get_map_2d(req))
    assert bundle.unique_spools_count == 6, f"Expected 6 unique spools, got {bundle.unique_spools_count}"

    # Main .3mf
    main_3mf = build_3mf_bytes(bundle, exclude_marker=False)
    main_ext = _extract_3mf_extruders(main_3mf, "main_6color.3mf")

    # _PACK.zip containing per-plate .3mf files, STLs, and print guide
    pack_zip = build_stl_zip_bytes(bundle, req)
    assert pack_zip[:2] == b"PK", "PACK.zip is not a ZIP"
    plate_3mfs_checked: List[str] = []
    stl_count = 0
    with zipfile.ZipFile(io.BytesIO(pack_zip), "r") as zf:
        for nm in zf.namelist():
            data = zf.read(nm)
            if nm.lower().endswith(".3mf"):
                exts = _extract_3mf_extruders(data, f"PACK.zip/{nm}")
                plate_3mfs_checked.append(f"{nm}:{sorted(exts)}")
            elif nm.lower().endswith(".stl"):
                stl_count += 1
                assert len(data) > 84, f"Empty STL in zip: {nm}"
            elif nm.lower().endswith(".txt"):
                guide_txt = data.decode("utf-8", errors="ignore").lower()
                for bad in ("себестоимость", "estimated_cost_rub", "₽"):
                    assert bad not in guide_txt, f"Forbidden string '{bad}' in {nm}"

    assert len(plate_3mfs_checked) >= 2, f"Expected >=2 per-plate .3mf in PACK.zip, got {plate_3mfs_checked}"
    assert stl_count >= 5, f"Expected >=5 STLs in PACK.zip, got {stl_count}"

    return (
        f"6-spool stress test PASS: main.3mf extruders={sorted(main_ext)}, "
        f"{len(plate_3mfs_checked)} per-plate .3mf ({', '.join(plate_3mfs_checked)}), {stl_count} STLs"
    )


def check_7_vercel_stateless_and_js_syntax() -> str:
    # 1. Node ESM syntax check on static/app.js
    js_path = V4_DIR / "static" / "app.js"
    node_proc = subprocess.run(
        ["node", "--input-type=module", "--check"],
        input=js_path.read_text(encoding="utf-8"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert node_proc.returncode == 0, f"node --check failed:\n{node_proc.stderr}"

    # 2. Subprocess VERCEL=1 stateless simulation
    # Use a fresh Python subprocess with VERCEL=1 so module-level CACHE_DIR logic runs under VERCEL=1!
    sim_code = r"""
import base64, json, os, sys
from pathlib import Path

os.environ["VERCEL"] = "1"
sys.path.insert(0, str(Path(sys.argv[1])))

from fastapi.testclient import TestClient
from app.main import app
from app import mvt_decoder

# Check cache dir under VERCEL=1 points to temp/tmp rather than read-only source tree
cache_str = str(mvt_decoder.TILE_CACHE_DIR).lower()
assert "tmp" in cache_str or "temp" in cache_str, f"VERCEL=1 TILE_CACHE_DIR not in tmp: {mvt_decoder.TILE_CACHE_DIR}"

client = TestClient(app)

r_idx = client.get("/")
assert r_idx.status_code == 200, f"GET / -> {r_idx.status_code}"
assert "no-cache" in r_idx.headers.get("cache-control", "").lower(), f"Missing Cache-Control: no-cache"

r_hlth = client.get("/api/health")
assert r_hlth.status_code == 200 and r_hlth.json().get("status") == "ok"

payload = {
    "center_lat": 55.7298,
    "center_lon": 37.6012,
    "capture_size_m": 800.0,
    "rotation_deg": 15.0,
    "frame_style": "gallery_minimal",
    "marker_style": "heart_modern",
    "map_mode": "parks_blue_water",
    "frame_color": "black",
    "text_color": "white",
    "marker_color": "red",
    "include_backplate": True,
    "exclude_marker_from_3mf": False,
    "font_key": "modern",
    "subtitle_font_key": None,
    "map_window_mm": 110.0,
    "building_height_mult": 1.0,
    "min_road_mm": 0.85,
    "include_minor_paths": True,
    "show_heart": True,
    "heart_lat": 55.7298,
    "heart_lon": 37.6012,
    "heart_size_mm": 14.0,
    "top_text": "ПАРК ГОРЬКОГО",
    "bottom_text": "55°43'47\" N • 37°36'04\" E",
}

LIMIT = int(4.5 * 1024 * 1024)

r_prev = client.post("/api/preview", json=payload)
assert r_prev.status_code == 200, f"POST /api/preview -> {r_prev.status_code}: {r_prev.text[:300]}"
prev_bytes = len(r_prev.content)
assert prev_bytes < LIMIT, f"/api/preview JSON too large: {prev_bytes}"
prev_json = r_prev.json()
assert "estimated_cost_rub" not in r_prev.text and "₽" not in r_prev.text
glb_b64 = prev_json.get("glb_base64")
assert glb_b64 and len(glb_b64) > 1000, "Missing glb_base64"
glb_raw = base64.b64decode(glb_b64)
assert glb_raw[:4] == b"glTF", f"Invalid GLB magic: {glb_raw[:4]!r}"

r_3mf = client.post("/api/export/3mf", json=payload)
assert r_3mf.status_code == 200, f"POST /api/export/3mf -> {r_3mf.status_code}"
assert r_3mf.content[:2] == b"PK", "3MF missing PK header"
assert len(r_3mf.content) < LIMIT, f"3MF too large: {len(r_3mf.content)}"

r_zip = client.post("/api/export/stl-zip", json=payload)
assert r_zip.status_code == 200, f"POST /api/export/stl-zip -> {r_zip.status_code}"
assert r_zip.content[:2] == b"PK", "STL-ZIP missing PK header"
assert len(r_zip.content) < LIMIT, f"STL-ZIP too large: {len(r_zip.content)}"

print(json.dumps({
    "cache_dir": str(mvt_decoder.TILE_CACHE_DIR),
    "preview_json_kb": round(prev_bytes / 1024, 1),
    "glb_kb": round(len(glb_raw) / 1024, 1),
    "threemf_kb": round(len(r_3mf.content) / 1024, 1),
    "stl_zip_kb": round(len(r_zip.content) / 1024, 1),
    "scale_ratio": prev_json["stats"]["scale_ratio"],
    "two_story_mm": prev_json["stats"]["two_story_mm"],
    "street_width_mm": prev_json["stats"]["street_width_mm"],
    "fits_a1_bed": prev_json["stats"]["fits_a1_bed"],
}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", sim_code, str(V4_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode == 0, (
        f"VERCEL=1 simulation failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    info = json.loads(proc.stdout.strip().splitlines()[-1])
    return (
        f"node --check PASS; VERCEL=1 cache={info['cache_dir']}, "
        f"/api/preview={info['preview_json_kb']} KB (GLB {info['glb_kb']} KB, glTF OK), "
        f"/api/export/3mf={info['threemf_kb']} KB (PK), "
        f"/api/export/stl-zip={info['stl_zip_kb']} KB (PK), "
        f"physics=(1:{info['scale_ratio']}, 2fl={info['two_story_mm']}mm, st={info['street_width_mm']}mm, bed={info['fits_a1_bed']})"
    )


def _parse_glb_json(glb_bytes: bytes) -> Dict[str, Any]:
    assert glb_bytes[:4] == b"glTF", f"Invalid GLB magic: {glb_bytes[:4]!r}"
    chunk_len, chunk_type = struct.unpack_from("<II", glb_bytes, 12)
    assert chunk_type == 0x4E4F534A, f"First GLB chunk is not JSON: {hex(chunk_type)}"
    return json.loads(glb_bytes[20 : 20 + chunk_len].decode("utf-8"))


def _check_all_in_one_bed_non_overlap(bundle, label: str) -> None:
    """Verify all assemblies placed on the all-in-one plate have zero XY bounding-box overlap."""
    transforms = _compute_plate_transforms(bundle)
    asm_boxes: Dict[str, tuple] = {}
    for part in bundle.parts:
        tx, ty, _ = transforms[part.assembly]
        b = part.mesh.bounds
        x0, y0 = float(b[0][0]) + tx, float(b[0][1]) + ty
        x1, y1 = float(b[1][0]) + tx, float(b[1][1]) + ty
        if part.assembly not in asm_boxes:
            asm_boxes[part.assembly] = (x0, y0, x1, y1)
        else:
            ox0, oy0, ox1, oy1 = asm_boxes[part.assembly]
            asm_boxes[part.assembly] = (min(ox0, x0), min(oy0, y0), max(ox1, x1), max(oy1, y1))

    keys = list(asm_boxes.keys())
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b_key = keys[i], keys[j]
            ax0, ay0, ax1, ay1 = asm_boxes[a]
            bx0, by0, bx1, by1 = asm_boxes[b_key]
            overlap_x = min(ax1, bx1) - max(ax0, bx0)
            overlap_y = min(ay1, by1) - max(ay0, by0)
            assert not (overlap_x > 0.0 and overlap_y > 0.0), (
                f"{label}: bed overlap between {a} {asm_boxes[a]} and {b_key} {asm_boxes[b_key]}"
            )


def check_8_nfc_pocket_watertight_and_clearances() -> str:
    loc = LOCATIONS["spb"]
    gorky = LOCATIONS["gorky_park"]

    # 1. Default placement is UNDER_HEART; validator ONLY forces include_backplate in BACK mode
    req_default = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        nfc_enabled=True,
        include_backplate=False,
    )
    assert req_default.nfc_placement == NfcPlacement.UNDER_HEART, (
        f"Expected default nfc_placement=UNDER_HEART, got {req_default.nfc_placement}"
    )
    assert req_default.include_backplate is False, (
        "nfc_placement=UNDER_HEART should NOT force include_backplate=True"
    )

    req_front_nobp = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        nfc_enabled=True,
        nfc_placement=NfcPlacement.FRONT,
        include_backplate=False,
    )
    assert req_front_nobp.include_backplate is False, (
        "nfc_placement=FRONT should NOT force include_backplate=True"
    )

    req_back_auto = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        nfc_enabled=True,
        nfc_placement=NfcPlacement.BACK,
        include_backplate=False,
    )
    assert req_back_auto.include_backplate is True, (
        "nfc_placement=BACK with include_backplate=False did not auto-enable include_backplate"
    )

    # 2. UNDER_HEART (NEW DEFAULT!) across ALL 5 MapModes, diameters 20/25/30 mm,
    #    both frame styles, and edge-clamped heart position
    uh_modes_tested = 0
    for mode in MapMode:
        use_loc = gorky if mode in (MapMode.EMERALD_PARKS, MapMode.PARKS_BLUE_WATER) else loc
        req_uh = GenerateRequest(
            center_lat=use_loc["center_lat"],
            center_lon=use_loc["center_lon"],
            capture_size_m=use_loc["capture_size_m"],
            top_text=use_loc["top_text"],
            bottom_text=use_loc["bottom_text"],
            map_mode=mode,
            frame_style=FrameStyle.GALLERY_MINIMAL,
            include_backplate=True,
            nfc_enabled=True,
            nfc_placement=NfcPlacement.UNDER_HEART,
            nfc_diameter_mm=25.0,
        )
        req_plain = req_uh.model_copy(update={"nfc_enabled": False})
        map_2d = get_map_2d(req_uh)
        b_uh = build_all_meshes(req_uh, map_2d)
        b_plain = build_all_meshes(req_plain, map_2d)
        label = f"NFC_UNDER_HEART({mode.value})"

        assert b_uh.nfc_placement == "under_heart"
        assert b_uh.nfc_pause_layer == NFC_UNDER_HEART_PAUSE_LAYER == 9, (
            f"{label}: nfc_pause_layer={b_uh.nfc_pause_layer} != 9"
        )
        assert b_uh.nfc_pause_z_mm == NFC_UNDER_HEART_CAVITY_TOP_Z_MM == 1.60, (
            f"{label}: nfc_pause_z_mm={b_uh.nfc_pause_z_mm} != 1.60"
        )
        assert (b_uh.frame_outer_width_mm, b_uh.frame_outer_height_mm, b_uh.frame_depth_mm) == (
            126.0,
            144.0,
            18.0,
        ), f"{label}: outer frame dims changed: {b_uh.frame_outer_width_mm}x{b_uh.frame_outer_height_mm}x{b_uh.frame_depth_mm}"
        assert b_uh.ams_swaps == b_plain.ams_swaps, (
            f"{label}: UNDER_HEART added extra AMS swaps ({b_uh.ams_swaps} vs {b_plain.ams_swaps})"
        )
        assert all(p.name != "NFC_Ghost" for p in b_uh.parts), (
            f"{label}: NFC_Ghost must NEVER appear in bundle.parts"
        )
        assert all(p.assembly != "nfc_plate" for p in b_uh.parts), (
            f"{label}: nfc_plate must not appear in UNDER_HEART mode"
        )

        for part in b_uh.parts:
            assert_mesh_valid(part.mesh, f"{label}/{part.name}")
            assert part.extruder_slot in (1, 2, 3, 4), (
                f"{label}/{part.name}: invalid slot {part.extruder_slot}"
            )

        parts_uh = {p.name: p for p in b_uh.parts}
        parts_plain = {p.name: p for p in b_plain.parts}

        # Frame_Body outer extents strictly 126 x 144 x 18
        fb_ext = parts_uh["Frame_Body"].mesh.extents
        assert abs(fb_ext[0] - 126.0) < 0.05 and abs(fb_ext[1] - 144.0) < 0.05 and abs(fb_ext[2] - 18.0) < 0.05, (
            f"{label}: Frame_Body extents {fb_ext} != 126x144x18"
        )

        # Heart_Pin top Z in assembled pose <= 18.05 mm (never protrudes past front bezel!)
        hp = parts_uh["Heart_Pin"]
        hp_top_z = float(hp.mesh.bounds[1][2]) + hp.preview_offset[2]
        assert hp_top_z <= FRAME_DEPTH_MM + 0.05, (
            f"{label}: Heart_Pin top Z={hp_top_z:.2f} protrudes past {FRAME_DEPTH_MM} mm bezel"
        )

        # Verify base mesh has genuine internal hollow cavity at Z=0.60..1.60 around (nfc_cx, nfc_cy)
        base_name = next(
            nm for nm in ("Map_Base", "Map_Water_Base", "Map_Park_Base") if nm in parts_uh
        )
        base_uh = parts_uh[base_name]
        base_plain = parts_plain[base_name]
        map_preview_z = base_uh.preview_offset[2]
        assert b_uh.nfc_slice_preview_z_mm is not None
        assert (
            map_preview_z + NFC_UNDER_HEART_FLOOR_Z_MM
            < b_uh.nfc_slice_preview_z_mm
            < map_preview_z + NFC_UNDER_HEART_CAVITY_TOP_Z_MM
        ), (
            f"{label}: nfc_slice_preview_z_mm={b_uh.nfc_slice_preview_z_mm} outside cavity "
            f"({map_preview_z + 0.60:.2f}..{map_preview_z + 1.60:.2f})"
        )

        # Exact volume reduction check vs solid plate of equal outer thickness
        z_shift = 1.00 if mode == MapMode.CLASSIC_BW else 1.20
        tile_area = _rounded_rect(b_uh.map_tile_mm, b_uh.map_tile_mm, 0.6).area
        r_pocket = (req_uh.nfc_diameter_mm + NFC_XY_CLEARANCE_MM) * 0.5
        expected_cav_vol = float(np.pi * (r_pocket ** 2) * (NFC_UNDER_HEART_CAVITY_TOP_Z_MM - NFC_UNDER_HEART_FLOOR_Z_MM))
        vol_solid_equiv = abs(float(base_plain.mesh.volume)) + tile_area * z_shift
        actual_cav_vol = vol_solid_equiv - abs(float(base_uh.mesh.volume))
        assert abs(actual_cav_vol - expected_cav_vol) < 12.0, (
            f"{label}: cavity volume reduction {actual_cav_vol:.1f} mm3 != expected {expected_cav_vol:.1f} mm3"
        )

        # Verify hollow interior at (nfc_cx, nfc_cy, 1.10) via ray / ring check
        verts = base_uh.mesh.vertices
        cavity_band_mask = (verts[:, 2] >= 0.59) & (verts[:, 2] <= 1.61)
        band_xy = verts[cavity_band_mask][:, :2]
        dists = np.hypot(band_xy[:, 0] - b_uh.nfc_cx_mm, band_xy[:, 1] - b_uh.nfc_cy_mm)
        ring_verts = dists[np.abs(dists - r_pocket) < 0.15]
        assert len(ring_verts) >= 48, (
            f"{label}: expected circular cavity wall vertices around ({b_uh.nfc_cx_mm},{b_uh.nfc_cy_mm}) r={r_pocket:.2f}, got {len(ring_verts)}"
        )

        # Verify spacer pads on Frame_Backplate stop cleanly below map_preview_z
        bp_uh = parts_uh["Frame_Backplate"]
        bp_top_z = float(bp_uh.mesh.bounds[1][2]) + bp_uh.preview_offset[2]
        assert abs((map_preview_z - bp_top_z) - 0.20) < 0.05, (
            f"{label}: backplate spacer pad gap {map_preview_z - bp_top_z:.2f} != 0.20 mm"
        )

        _check_all_in_one_bed_non_overlap(b_uh, label)
        uh_modes_tested += 1

    # Diameters 20/25/30 mm + edge-clamped heart position (near corner of map window!)
    uh_diam_cases = [
        (20.0, 59.9422, 30.3195, FrameStyle.GALLERY_MINIMAL),
        (25.0, 59.9424, 30.3199, FrameStyle.SYMMETRIC_MINIMAL),
        (30.0, 59.9372, 30.3092, FrameStyle.GALLERY_MINIMAL),
    ]
    for diam, h_lat, h_lon, fstyle in uh_diam_cases:
        req_edge = GenerateRequest(
            center_lat=loc["center_lat"],
            center_lon=loc["center_lon"],
            capture_size_m=loc["capture_size_m"],
            heart_lat=h_lat,
            heart_lon=h_lon,
            frame_style=fstyle,
            map_mode=MapMode.BLUE_RIVERS,
            nfc_enabled=True,
            nfc_placement=NfcPlacement.UNDER_HEART,
            nfc_diameter_mm=diam,
        )
        m2d_edge = process_map_region(req_edge)
        b_edge = build_all_meshes(req_edge, m2d_edge)
        label = f"NFC_UNDER_HEART_EDGE(d={diam},{fstyle.value})"
        for part in b_edge.parts:
            assert_mesh_valid(part.mesh, f"{label}/{part.name}")
        r_p = (diam + NFC_XY_CLEARANCE_MM) * 0.5
        max_off = max(0.0, b_edge.map_tile_mm * 0.5 - r_p - 2.4)
        assert abs(b_edge.nfc_cx_mm) <= max_off + 1e-3 and abs(b_edge.nfc_cy_mm) <= max_off + 1e-3, (
            f"{label}: cavity center ({b_edge.nfc_cx_mm},{b_edge.nfc_cy_mm}) exceeds max_off={max_off:.2f}"
        )
        # Verify edge heart actually triggered clamping on at least one axis
        assert m2d_edge.heart_xy_mm is not None
        hx, hy = m2d_edge.heart_xy_mm
        if abs(hx) > max_off + 0.5 or abs(hy) > max_off + 0.5:
            assert (
                abs(abs(b_edge.nfc_cx_mm) - max_off) < 0.02
                or abs(abs(b_edge.nfc_cy_mm) - max_off) < 0.02
            ), f"{label}: edge heart ({hx:.1f},{hy:.1f}) was not clamped to max_off={max_off:.2f}"
        hp_e = next(p for p in b_edge.parts if p.name == "Heart_Pin")
        assert float(hp_e.mesh.bounds[1][2]) + hp_e.preview_offset[2] <= FRAME_DEPTH_MM + 0.05

    # UNDER_HEART GLB preview, .3MF, _PACK.zip, and /api/preview stats check (6-color worst case!)
    req_uh_full = GenerateRequest(
        center_lat=gorky["center_lat"],
        center_lon=gorky["center_lon"],
        capture_size_m=gorky["capture_size_m"],
        top_text=gorky["top_text"],
        bottom_text=gorky["bottom_text"],
        map_mode=MapMode.PARKS_BLUE_WATER,
        frame_color=FilamentColor.BROWN,
        marker_color=FilamentColor.RED,
        nfc_enabled=True,
        nfc_placement=NfcPlacement.UNDER_HEART,
        nfc_diameter_mm=25.0,
    )
    b_uh_full = build_all_meshes(req_uh_full, get_map_2d(req_uh_full))
    glb_uh = build_preview_glb_bytes(b_uh_full)
    gltf_uh = _parse_glb_json(glb_uh)
    nodes_uh = {n.get("name") for n in gltf_uh.get("nodes", [])}
    assert "NFC_Ghost" in nodes_uh, f"NFC_Ghost missing from UNDER_HEART GLB nodes: {nodes_uh}"

    scene_uh = trimesh.load(io.BytesIO(glb_uh), file_type="glb")
    ghost_uh = scene_uh.geometry["NFC_Ghost"]
    gc = ghost_uh.centroid
    assert abs(float(gc[0]) - b_uh_full.nfc_cx_mm) < 0.05, (
        f"UNDER_HEART NFC_Ghost X={gc[0]:.2f} != {b_uh_full.nfc_cx_mm:.2f}"
    )
    assert abs(float(gc[1]) - b_uh_full.nfc_cy_mm) < 0.05, (
        f"UNDER_HEART NFC_Ghost Y={gc[1]:.2f} != {b_uh_full.nfc_cy_mm:.2f}"
    )
    assert abs(float(gc[2]) - b_uh_full.nfc_ghost_z_mm) < 0.05, (
        f"UNDER_HEART NFC_Ghost Z={gc[2]:.3f} != {b_uh_full.nfc_ghost_z_mm:.3f}"
    )

    threemf_uh = build_3mf_bytes(b_uh_full)
    exts_uh = _extract_3mf_extruders(threemf_uh, "nfc_under_heart.3mf")
    with zipfile.ZipFile(io.BytesIO(threemf_uh), "r") as zf:
        for nm in zf.namelist():
            txt = zf.read(nm).decode("utf-8", errors="ignore")
            assert "NFC_Ghost" not in txt, f"NFC_Ghost leaked into UNDER_HEART 3MF ({nm})"

    pack_uh = build_stl_zip_bytes(b_uh_full, req_uh_full)
    found_uh_guide = False
    with zipfile.ZipFile(io.BytesIO(pack_uh), "r") as zf:
        names_uh = zf.namelist()
        assert "04_Плашка_NFC.3mf" not in names_uh, (
            "04_Плашка_NFC.3mf must NOT be in UNDER_HEART ZIP"
        )
        for nm in names_uh:
            assert "NFC_Ghost" not in nm, f"NFC_Ghost leaked into UNDER_HEART ZIP filename: {nm}"
            raw = zf.read(nm)
            if nm.lower().endswith(".3mf"):
                _extract_3mf_extruders(raw, f"nfc_uh_pack/{nm}")
                with zipfile.ZipFile(io.BytesIO(raw), "r") as inner_zf:
                    for inm in inner_zf.namelist():
                        assert "NFC_Ghost" not in inner_zf.read(inm).decode("utf-8", errors="ignore"), (
                            f"NFC_Ghost leaked into {nm}/{inm}"
                        )
            elif nm == "ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt":
                found_uh_guide = True
                guide = raw.decode("utf-8")
                assert "02_Карта.3mf" in guide, "Missing 02_Карта.3mf in UNDER_HEART guide"
                assert "Слой 9" in guide and "1.60 мм" in guide, (
                    "Missing Layer 9 (Z = 1.60 mm) pause step in UNDER_HEART guide"
                )
                assert "Добавить паузу" in guide and "Add Pause" in guide, (
                    "Missing Add Pause instruction in UNDER_HEART guide"
                )
                assert "Ø 25 мм" in guide and "1.0 мм" in guide, (
                    "Missing NFC diameter/depth in UNDER_HEART guide"
                )
                assert "сердечку" in guide, "Missing heart scan guidance in UNDER_HEART guide"
                low_guide = guide.lower()
                for bad in FORBIDDEN_SUBSTRINGS:
                    assert bad not in low_guide, f"Forbidden string '{bad}' in UNDER_HEART guide"
    assert found_uh_guide, "Missing ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt in UNDER_HEART ZIP"

    # Verify /api/preview exposes nfc_pause_layer, nfc_pause_z_mm, nfc_slice_preview_z_mm
    client = TestClient(app)
    resp_uh = client.post("/api/preview", json=req_uh_full.model_dump(mode="json"))
    assert resp_uh.status_code == 200, f"POST /api/preview (UNDER_HEART) -> {resp_uh.status_code}"
    st_uh = resp_uh.json()["stats"]
    assert st_uh["nfc_pause_layer"] == 9, f"API nfc_pause_layer={st_uh['nfc_pause_layer']}"
    assert st_uh["nfc_pause_z_mm"] == 1.6, f"API nfc_pause_z_mm={st_uh['nfc_pause_z_mm']}"
    assert st_uh["nfc_slice_preview_z_mm"] == b_uh_full.nfc_slice_preview_z_mm, (
        f"API nfc_slice_preview_z_mm={st_uh['nfc_slice_preview_z_mm']} != {b_uh_full.nfc_slice_preview_z_mm}"
    )

    # 3. FRONT NFC matrix across diameters (20/25/30), styles (GALLERY/SYMMETRIC),
    #    icon mark (True/False), and windows (90/110/130)
    front_cases = [
        (20.0, FrameStyle.GALLERY_MINIMAL, True, 90.0),
        (25.0, FrameStyle.GALLERY_MINIMAL, True, 110.0),
        (25.0, FrameStyle.GALLERY_MINIMAL, False, 110.0),
        (30.0, FrameStyle.GALLERY_MINIMAL, True, 130.0),
        (20.0, FrameStyle.SYMMETRIC_MINIMAL, False, 90.0),
        (25.0, FrameStyle.SYMMETRIC_MINIMAL, True, 110.0),
        (30.0, FrameStyle.SYMMETRIC_MINIMAL, True, 130.0),
    ]

    for diam, fstyle, icon_mark, win_mm in front_cases:
        req = GenerateRequest(
            center_lat=loc["center_lat"],
            center_lon=loc["center_lon"],
            capture_size_m=loc["capture_size_m"],
            map_window_mm=win_mm,
            frame_style=fstyle,
            map_mode=MapMode.CLASSIC_BW,
            include_backplate=True,
            nfc_enabled=True,
            nfc_placement=NfcPlacement.FRONT,
            nfc_diameter_mm=diam,
            nfc_icon_mark=icon_mark,
        )
        bundle = build_all_meshes(req, get_map_2d(req))
        label = f"NFC_FRONT(d={diam},{fstyle.value},icon={icon_mark},w={win_mm})"

        assert bundle.nfc_placement == "front"
        assert bundle.nfc_front_yc_mm < -(win_mm * 0.5), f"{label}: invalid nfc_front_yc_mm"
        assert all(p.name != "NFC_Ghost" for p in bundle.parts), (
            f"{label}: NFC_Ghost must NEVER appear in bundle.parts"
        )

        for part in bundle.parts:
            assert_mesh_valid(part.mesh, f"{label}/{part.name}")
            assert part.extruder_slot in (1, 2, 3, 4), (
                f"{label}/{part.name}: invalid slot {part.extruder_slot}"
            )

        parts_by_name = {p.name: p for p in bundle.parts}
        assert "Frame_Body" in parts_by_name
        assert "Frame_NFC_Plate" in parts_by_name, f"{label}: missing Frame_NFC_Plate"
        assert "Frame_NFC_Text" in parts_by_name, f"{label}: missing Frame_NFC_Text"

        if fstyle == FrameStyle.GALLERY_MINIMAL:
            assert "Frame_Text" not in parts_by_name, (
                f"{label}: GALLERY_MINIMAL front NFC should put all text on Frame_NFC_Text (0 frame swaps)"
            )
        else:
            assert "Frame_Text" in parts_by_name, (
                f"{label}: SYMMETRIC_MINIMAL front NFC must keep top bezel Frame_Text"
            )

        plate = parts_by_name["Frame_NFC_Plate"]
        ptext = parts_by_name["Frame_NFC_Text"]

        # Verify flush plate geometry: local Z=0..0.80, preview_offset=(0,0,17.2) -> assembled Z=17.20..18.00
        assert plate.preview_offset == (0.0, 0.0, NFC_FRONT_RABBET_Z0_MM), (
            f"{label}: Frame_NFC_Plate preview_offset={plate.preview_offset} != (0,0,{NFC_FRONT_RABBET_Z0_MM})"
        )
        p_z0, p_z1 = float(plate.mesh.bounds[0][2]), float(plate.mesh.bounds[1][2])
        assert abs(p_z0 - 0.0) < 0.01 and abs(p_z1 - NFC_FRONT_PLATE_THICK_MM) < 0.01, (
            f"{label}: Frame_NFC_Plate local Z=[{p_z0:.3f},{p_z1:.3f}] != [0.00,{NFC_FRONT_PLATE_THICK_MM}]"
        )
        asm_p_z0 = p_z0 + plate.preview_offset[2]
        asm_p_z1 = p_z1 + plate.preview_offset[2]
        assert abs(asm_p_z0 - 17.20) < 0.01 and abs(asm_p_z1 - FRAME_DEPTH_MM) < 0.01, (
            f"{label}: Frame_NFC_Plate assembled Z=[{asm_p_z0:.2f},{asm_p_z1:.2f}] != [17.20,18.00]"
        )

        # Verify plate text sits at local Z=0.80..1.60 -> assembled Z=18.00..18.80
        assert ptext.preview_offset == (0.0, 0.0, NFC_FRONT_RABBET_Z0_MM), (
            f"{label}: Frame_NFC_Text preview_offset={ptext.preview_offset}"
        )
        t_z0, t_z1 = float(ptext.mesh.bounds[0][2]), float(ptext.mesh.bounds[1][2])
        assert abs(t_z0 - NFC_FRONT_PLATE_THICK_MM) < 0.01 and abs(
            t_z1 - (NFC_FRONT_PLATE_THICK_MM + TEXT_HEIGHT_MM)
        ) < 0.01, f"{label}: Frame_NFC_Text local Z=[{t_z0:.3f},{t_z1:.3f}] != [0.80,1.60]"
        asm_t_z0 = t_z0 + ptext.preview_offset[2]
        asm_t_z1 = t_z1 + ptext.preview_offset[2]
        assert abs(asm_t_z0 - 18.00) < 0.01 and abs(asm_t_z1 - 18.80) < 0.01, (
            f"{label}: Frame_NFC_Text assembled Z=[{asm_t_z0:.2f},{asm_t_z1:.2f}] != [18.00,18.80]"
        )

        # Verify backplate stays clean flat (no rear NFC collar at center) in front NFC mode
        bp_f = parts_by_name["Frame_Backplate"]
        bp_center_verts = bp_f.mesh.vertices[
            np.hypot(bp_f.mesh.vertices[:, 0], bp_f.mesh.vertices[:, 1]) <= 20.0
        ]
        assert len(bp_center_verts) == 0, (
            f"{label}: Backplate should have zero center NFC collar/pocket vertices in front mode "
            f"(got {len(bp_center_verts)})"
        )

        # Verify all-in-one plate layout has zero overlap
        _check_all_in_one_bed_non_overlap(bundle, label)

    # 3. FRONT NFC GLB preview, .3MF, and _PACK.zip checks (6-color worst case!)
    req_front_on = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        map_mode=MapMode.PARKS_BLUE_WATER,
        frame_color=FilamentColor.BROWN,
        marker_color=FilamentColor.RED,
        nfc_enabled=True,
        nfc_placement=NfcPlacement.FRONT,
        nfc_diameter_mm=25.0,
        nfc_icon_mark=True,
    )
    bundle_front_on = build_all_meshes(req_front_on, get_map_2d(req_front_on))
    glb_front_on = build_preview_glb_bytes(bundle_front_on)
    gltf_front_on = _parse_glb_json(glb_front_on)
    nodes_front_on = {n.get("name") for n in gltf_front_on.get("nodes", [])}
    assert "NFC_Ghost" in nodes_front_on, (
        f"NFC_Ghost missing from front-NFC GLB nodes: {nodes_front_on}"
    )

    scene_front = trimesh.load(io.BytesIO(glb_front_on), file_type="glb")
    ghost_front = scene_front.geometry["NFC_Ghost"]
    gf_z0, gf_z1 = float(ghost_front.bounds[0][2]), float(ghost_front.bounds[1][2])
    gf_yc = float(ghost_front.centroid[1])
    assert abs(gf_z0 - 16.05) < 0.02 and abs(gf_z1 - 16.50) < 0.02, (
        f"Front NFC_Ghost Z bounds [{gf_z0:.3f},{gf_z1:.3f}] != [16.05,16.50]"
    )
    assert abs(gf_yc - bundle_front_on.nfc_front_yc_mm) < 0.05, (
        f"Front NFC_Ghost Y={gf_yc:.2f} != nfc_front_yc_mm={bundle_front_on.nfc_front_yc_mm:.2f}"
    )

    req_off = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        map_mode=MapMode.CLASSIC_BW,
        nfc_enabled=False,
    )
    bundle_off = build_all_meshes(req_off, get_map_2d(req_off))
    glb_off = build_preview_glb_bytes(bundle_off)
    gltf_off = _parse_glb_json(glb_off)
    nodes_off = {n.get("name") for n in gltf_off.get("nodes", [])}
    assert "NFC_Ghost" not in nodes_off, (
        f"NFC_Ghost unexpectedly present in GLB when nfc_enabled=False: {nodes_off}"
    )

    # Front .3MF and _PACK.zip checks
    threemf_front = build_3mf_bytes(bundle_front_on)
    exts_front = _extract_3mf_extruders(threemf_front, "nfc_front.3mf")
    with zipfile.ZipFile(io.BytesIO(threemf_front), "r") as zf:
        for nm in zf.namelist():
            txt = zf.read(nm).decode("utf-8", errors="ignore")
            assert "NFC_Ghost" not in txt, f"NFC_Ghost leaked into front 3MF ({nm})"
        model_xml = zf.read("3D/3dmodel.model").decode("utf-8")
        assert 'name="NFC_Nameplate"' in model_xml, "Missing NFC_Nameplate assembly in front 3MF"

    pack_front = build_stl_zip_bytes(bundle_front_on, req_front_on)
    found_plate4 = False
    found_front_guide = False
    with zipfile.ZipFile(io.BytesIO(pack_front), "r") as zf:
        for nm in zf.namelist():
            assert "NFC_Ghost" not in nm, f"NFC_Ghost leaked into front ZIP filename: {nm}"
            raw = zf.read(nm)
            if nm == "04_Плашка_NFC.3mf":
                found_plate4 = True
            if nm.lower().endswith(".3mf"):
                _extract_3mf_extruders(raw, f"nfc_front_pack/{nm}")
                with zipfile.ZipFile(io.BytesIO(raw), "r") as inner_zf:
                    for inm in inner_zf.namelist():
                        assert "NFC_Ghost" not in inner_zf.read(inm).decode("utf-8", errors="ignore"), (
                            f"NFC_Ghost leaked into {nm}/{inm}"
                        )
            elif nm == "ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt":
                found_front_guide = True
                guide = raw.decode("utf-8")
                assert "04_Плашка_NFC.3mf" in guide, "Missing 04_Плашка_NFC.3mf in front NFC guide"
                assert "0.8 мм" in guide, "Missing 0.8 мм RF wall note in front NFC guide"
                assert "ЛИЦЕВОЙ" in guide, "Missing front-side scan note in front NFC guide"
                assert "Ø 25 мм" in guide, "Missing NFC diameter in front NFC guide"
                assert "25.8 мм" in guide, "Missing NFC slot diameter in front NFC guide"
                assert "NFC Tools" in guide, "Missing NFC Tools instruction in front NFC guide"
                low_guide = guide.lower()
                for bad in FORBIDDEN_SUBSTRINGS:
                    assert bad not in low_guide, f"Forbidden string '{bad}' in front NFC guide"
    assert found_plate4, "Missing 04_Плашка_NFC.3mf in front NFC PACK.zip"
    assert found_front_guide, "Missing ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt in front NFC PACK.zip"

    # 4. BACK NFC (secondary mode) matrix: watertightness, exact chamfer, >= 1.80 mm clearance
    back_cases = [
        (20.0, True, 90.0, MapMode.PARKS_BLUE_WATER),
        (25.0, True, 110.0, MapMode.PARKS_BLUE_WATER),
        (25.0, False, 110.0, MapMode.CLASSIC_BW),
        (30.0, True, 130.0, MapMode.PARKS_BLUE_WATER),
        (30.0, False, 90.0, MapMode.CLASSIC_BW),
        (20.0, False, 130.0, MapMode.CLASSIC_BW),
    ]

    min_clearance = 999.0
    for diam, icon_mark, win_mm, mode in back_cases:
        req = GenerateRequest(
            center_lat=loc["center_lat"],
            center_lon=loc["center_lon"],
            capture_size_m=loc["capture_size_m"],
            map_window_mm=win_mm,
            map_mode=mode,
            include_backplate=True,
            nfc_enabled=True,
            nfc_placement=NfcPlacement.BACK,
            nfc_diameter_mm=diam,
            nfc_icon_mark=icon_mark,
        )
        bundle = build_all_meshes(req, get_map_2d(req))
        label = f"NFC_BACK(d={diam},icon={icon_mark},w={win_mm},{mode.value})"

        bp = next((p for p in bundle.parts if p.name == "Frame_Backplate"), None)
        assert bp is not None, f"{label}: missing Frame_Backplate"
        assert_mesh_valid(bp.mesh, f"{label}/Frame_Backplate")
        assert all(p.name != "NFC_Ghost" for p in bundle.parts), (
            f"{label}: NFC_Ghost must NEVER appear in bundle.parts"
        )
        assert all(p.assembly != "nfc_plate" for p in bundle.parts), (
            f"{label}: nfc_plate must not appear in BACK mode"
        )

        expected_bp_w = _backplate_width_mm(win_mm)
        if abs(win_mm - 110.0) < 1e-4:
            assert abs(expected_bp_w - 116.74) < 0.01
        bp_ext = bp.mesh.extents
        assert abs(bp_ext[0] - expected_bp_w) < 0.05 and abs(bp_ext[1] - expected_bp_w) < 0.05, (
            f"{label}: backplate XY extents {bp_ext[0]:.2f}x{bp_ext[1]:.2f} != {expected_bp_w:.2f}"
        )

        z0_verts = bp.mesh.vertices[bp.mesh.vertices[:, 2] < 0.05]
        assert len(z0_verts) > 0, f"{label}: no Z=0 vertices"
        chamfer_x = float(z0_verts[:, 0].max() - z0_verts[:, 0].min())
        chamfer_y = float(z0_verts[:, 1].max() - z0_verts[:, 1].min())
        expected_chamfer = expected_bp_w - 0.80
        assert abs(chamfer_x - expected_chamfer) < 0.10 and abs(chamfer_y - expected_chamfer) < 0.10, (
            f"{label}: Z=0 chamfer {chamfer_x:.2f}x{chamfer_y:.2f} != {expected_chamfer:.2f}"
        )

        r_collar_outer = (diam + NFC_XY_CLEARANCE_MM) * 0.5 + NFC_COLLAR_WALL_MM
        verts = bp.mesh.vertices
        radii = np.hypot(verts[:, 0], verts[:, 1])
        collar_verts = verts[radii <= r_collar_outer + 0.5]
        collar_top_z = float(collar_verts[:, 2].max()) + bp.preview_offset[2]
        assert abs(collar_top_z - NFC_COLLAR_TOP_Z_MM) < 0.02, (
            f"{label}: collar top Z={collar_top_z:.3f} != {NFC_COLLAR_TOP_Z_MM}"
        )

        map_parts = [p for p in bundle.parts if p.assembly == "map"]
        map_bottom_z = min(float(p.mesh.bounds[0][2]) + p.preview_offset[2] for p in map_parts)
        assert map_bottom_z >= 4.20 - 1e-3, (
            f"{label}: Map_Tile bottom Z={map_bottom_z:.2f} < 4.20 mm"
        )
        clearance = map_bottom_z - collar_top_z
        assert clearance >= 1.80 - 1e-3, (
            f"{label}: vertical clearance {clearance:.2f} mm < 1.80 mm"
        )
        min_clearance = min(min_clearance, clearance)

    # Back NFC GLB + ZIP guide check
    req_back_on = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        map_mode=MapMode.PARKS_BLUE_WATER,
        frame_color=FilamentColor.BROWN,
        marker_color=FilamentColor.RED,
        nfc_enabled=True,
        nfc_placement=NfcPlacement.BACK,
        nfc_diameter_mm=25.0,
        nfc_icon_mark=True,
    )
    bundle_back_on = build_all_meshes(req_back_on, get_map_2d(req_back_on))
    glb_back_on = build_preview_glb_bytes(bundle_back_on)
    scene_back = trimesh.load(io.BytesIO(glb_back_on), file_type="glb")
    ghost_back = scene_back.geometry["NFC_Ghost"]
    gb_z0, gb_z1 = float(ghost_back.bounds[0][2]), float(ghost_back.bounds[1][2])
    assert abs(gb_z0 - 0.65) < 0.02 and abs(gb_z1 - 1.10) < 0.02, (
        f"Back NFC_Ghost Z bounds [{gb_z0:.3f},{gb_z1:.3f}] != [0.65,1.10]"
    )

    pack_back = build_stl_zip_bytes(bundle_back_on, req_back_on)
    with zipfile.ZipFile(io.BytesIO(pack_back), "r") as zf:
        names_back = zf.namelist()
        assert "04_Плашка_NFC.3mf" not in names_back, "04_Плашка_NFC.3mf must NOT be in BACK ZIP"
        guide_back = zf.read("ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt").decode("utf-8")
        assert "0.6 мм" in guide_back and "Frame_Backplate" in guide_back

    return (
        f"UNDER_HEART ({uh_modes_tested}/5 MapModes + 20/25/30mm edge-clamped: watertight cavity Z=0.6..1.6, "
        f"Layer 9 pause, 126×144×18 unchanged, Heart<=18.0mm, extruders={sorted(exts_uh)}) + "
        f"FRONT ({len(front_cases)} cases: flush 0.80mm plate Z=17.2..18.0, 04_Плашка_NFC.3mf, extruders={sorted(exts_front)}) + "
        f"BACK ({len(back_cases)} cases: min clearance={min_clearance:.2f} mm) PASS"
    )


def check_9_marker_pin_above_buildings_clearance() -> str:
    """Verify marker pin & pedestal ALWAYS clear every building under/near the marker silhouette."""
    from shapely.geometry import Point, box

    from app.geo_processor import LocalProjection, ProcessedMap2D

    # 1. Real Moscow city center with building_height_mult=2.0 (dense max-height buildings)
    #    Place the heart directly on the centroid of the tallest building near center!
    moscow_lat, moscow_lon = 55.7520, 37.6175
    base_req = GenerateRequest(
        center_lat=moscow_lat,
        center_lon=moscow_lon,
        capture_size_m=650.0,
        building_height_mult=2.0,
    )
    m2d_probe = process_map_region(base_req)
    assert len(m2d_probe.buildings) > 50, "Expected dense Moscow buildings"
    # Pick tallest building safely within the interior (|x|,|y| <= 32 mm so heart isn't edge-clamped)
    interior_bldgs = [
        (p, h)
        for p, h in m2d_probe.buildings
        if abs(p.centroid.x) <= 32.0 and abs(p.centroid.y) <= 32.0
    ]
    assert interior_bldgs, "No interior Moscow buildings found"
    tall_poly, _ = max(interior_bldgs, key=lambda x: (x[1], x[0].area))
    proj = LocalProjection(moscow_lat, moscow_lon, 650.0, 110.0, 0.0)
    h_lon, h_lat = proj.mm_to_lonlat(tall_poly.centroid.x, tall_poly.centroid.y)

    cases = [
        ("std_classic_14mm", MapMode.CLASSIC_BW, False, NfcPlacement.UNDER_HEART, 14.0, MarkerStyle.HEART_MODERN),
        ("std_combo_24mm", MapMode.PARKS_BLUE_WATER, False, NfcPlacement.UNDER_HEART, 24.0, MarkerStyle.HEART_MODERN),
        ("nfc_uh_classic_14mm", MapMode.CLASSIC_BW, True, NfcPlacement.UNDER_HEART, 14.0, MarkerStyle.HEART_MODERN),
        ("nfc_uh_combo_24mm", MapMode.PARKS_BLUE_WATER, True, NfcPlacement.UNDER_HEART, 24.0, MarkerStyle.HEART_MODERN),
        ("nfc_uh_pin_10mm", MapMode.BLUE_RIVERS, True, NfcPlacement.UNDER_HEART, 10.0, MarkerStyle.PIN_MINIMAL),
        ("std_heart_10mm", MapMode.CLASSIC_BW, False, NfcPlacement.UNDER_HEART, 10.0, MarkerStyle.HEART_MODERN),
    ]

    min_clearance_seen = 999.0
    max_heart_top_seen = 0.0
    for tag, mode, nfc_on, nfc_place, h_size, m_style in cases:
        req = GenerateRequest(
            center_lat=moscow_lat,
            center_lon=moscow_lon,
            capture_size_m=650.0,
            building_height_mult=2.0,
            map_mode=mode,
            nfc_enabled=nfc_on,
            nfc_placement=nfc_place,
            heart_lat=h_lat,
            heart_lon=h_lon,
            heart_size_mm=h_size,
            marker_style=m_style,
        )
        m2d = process_map_region(req)
        bundle = build_all_meshes(req, m2d)
        for part in bundle.parts:
            assert_mesh_valid(part.mesh, f"PinBldg/{tag}/{part.name}")

        parts_map = {p.name: p for p in bundle.parts}
        hp = parts_map["Heart_Pin"]
        relief = parts_map["Map_Relief"]
        hx, hy = m2d.heart_xy_mm
        marker_fp = _marker_footprint_2d(h_size, m_style, hx=hx, hy=hy)
        check_zone = marker_fp.buffer(MARKER_FOOTPRINT_XY_CLEARANCE_MM, quad_segs=16)

        max_bldg_h = max(
            (b_h for b_p, b_h in m2d.buildings if b_p.intersects(check_zone)),
            default=0.0,
        )
        assert max_bldg_h >= 4.0, f"{tag}: expected tall building under marker, got {max_bldg_h}"

        # Relief base Z is the lowest Z of Map_Relief (roads/buildings start at relief_base_z)
        relief_base_z = float(relief.mesh.bounds[0][2])
        map_preview_z = relief.preview_offset[2]
        tallest_bldg_asm_z = map_preview_z + relief_base_z + max_bldg_h
        heart_bot_asm_z = float(hp.mesh.bounds[0][2]) + hp.preview_offset[2]
        heart_top_asm_z = float(hp.mesh.bounds[1][2]) + hp.preview_offset[2]

        clearance = heart_bot_asm_z - tallest_bldg_asm_z
        assert clearance >= MARKER_ROOF_CLEARANCE_MM - 1e-2, (
            f"{tag}: Heart bottom Z={heart_bot_asm_z:.2f} only {clearance:.2f} mm above building Z={tallest_bldg_asm_z:.2f}"
        )
        assert heart_top_asm_z <= FRAME_DEPTH_MM + 0.05, (
            f"{tag}: Heart top Z={heart_top_asm_z:.2f} exceeds frame depth {FRAME_DEPTH_MM}"
        )

        # Verify crush-rib peg rises 2.80 mm above heart_bot_asm_z (i.e. >= 3.60 mm above building roof!)
        rv = relief.mesh.vertices
        peg_verts = rv[np.hypot(rv[:, 0] - hx, rv[:, 1] - hy) <= 1.70]
        assert len(peg_verts) > 0, f"{tag}: missing peg vertices at ({hx},{hy})"
        peg_top_asm_z = float(peg_verts[:, 2].max()) + map_preview_z
        assert abs((peg_top_asm_z - heart_bot_asm_z) - 2.80) < 0.05, (
            f"{tag}: peg protrudes {peg_top_asm_z - heart_bot_asm_z:.2f} mm above pedestal (expected 2.80 mm)"
        )
        assert peg_top_asm_z >= tallest_bldg_asm_z + 3.55, (
            f"{tag}: peg top Z={peg_top_asm_z:.2f} too close to building Z={tallest_bldg_asm_z:.2f}"
        )

        min_clearance_seen = min(min_clearance_seen, clearance)
        max_heart_top_seen = max(max_heart_top_seen, heart_top_asm_z)

    # 2. Synthetic adjacent-building stress test: pin at (0,0) in open street,
    #    tall 6.2 mm building starts at x = 4.0 mm (outside r=2.7 pedestal, INSIDE 14 mm heart!)
    adj_bldg = box(4.0, -5.0, 14.0, 5.0)
    synth_m2d = ProcessedMap2D(
        window_mm=110.0,
        water=None,
        parks=None,
        woods=None,
        roads=None,
        bridges=None,
        buildings=[(adj_bldg, 6.2)],
        heart_xy_mm=(0.0, 0.0),
        buildings_count=1,
        roads_count=0,
        has_water=False,
        has_parks=False,
        parks_area_pct=0.0,
        scale_ratio=5909,
        two_story_mm=3.2,
        street_width_mm=0.85,
        warnings=[],
    )
    synth_req = GenerateRequest(heart_size_mm=14.0, marker_style=MarkerStyle.HEART_MODERN)
    synth_bundle = build_all_meshes(synth_req, synth_m2d)
    for part in synth_bundle.parts:
        assert_mesh_valid(part.mesh, f"AdjBldg/{part.name}")
    s_parts = {p.name: p for p in synth_bundle.parts}
    s_hp = s_parts["Heart_Pin"]
    s_relief = s_parts["Map_Relief"]
    adj_bldg_asm_z = s_relief.preview_offset[2] + float(s_relief.mesh.bounds[0][2]) + 6.2
    adj_heart_bot_z = float(s_hp.mesh.bounds[0][2]) + s_hp.preview_offset[2]
    assert adj_heart_bot_z >= adj_bldg_asm_z + MARKER_ROOF_CLEARANCE_MM - 1e-2, (
        f"Adjacent building collision! heart_bot={adj_heart_bot_z:.2f}, bldg_top={adj_bldg_asm_z:.2f}"
    )

    # 3. Verify 10 mm small heart bore is completely enclosed with >= 0.85 mm printable wall
    small_h = _marker_footprint_2d(10.0, MarkerStyle.HEART_MODERN)
    min_wall_dist = small_h.exterior.distance(Point(0.0, 0.0))
    assert min_wall_dist - 1.75 >= 0.80, (
        f"10 mm heart chamfer wall too thin: {min_wall_dist - 1.75:.2f} mm (dist={min_wall_dist:.2f})"
    )
    bore_diff = small_h.difference(Point(0.0, 0.0).buffer(1.75, quad_segs=24))
    assert bore_diff.geom_type == "Polygon" and len(bore_diff.interiors) == 1, (
        f"10 mm heart entry chamfer broke through outer wall: {bore_diff.geom_type}"
    )

    # 4. Verify 130 mm large frame splits Plate 1 into 01a_Рамка.3mf + 01b_Крышка.3mf inside A1 256x256 bed
    req_130 = GenerateRequest(
        center_lat=LOCATIONS["spb"]["center_lat"],
        center_lon=LOCATIONS["spb"]["center_lon"],
        capture_size_m=650.0,
        map_window_mm=130.0,
        include_backplate=True,
    )
    b_130 = build_all_meshes(req_130, get_map_2d(req_130))
    zip_130 = build_stl_zip_bytes(b_130, req_130)
    with zipfile.ZipFile(io.BytesIO(zip_130), "r") as zf:
        n130 = set(zf.namelist())
        assert "01a_Рамка.3mf" in n130 and "01b_Крышка.3mf" in n130, (
            f"130 mm ZIP did not split oversized Plate 1: {sorted(n130)}"
        )
        assert "01_Рамка_и_Крышка.3mf" not in n130

    return (
        f"6 Moscow skyscraper cases + adjacent-building + 10 mm wall ({min_wall_dist - 1.75:.2f} mm) + 130 mm A1 plate split PASS: "
        f"min roof clearance={min_clearance_seen:.2f} mm, max Heart top={max_heart_top_seen:.2f} mm <= {FRAME_DEPTH_MM:.1f} mm"
    )


def _extract_3mf_bed_bounds(threemf_bytes: bytes, label: str) -> tuple[float, float, float, float]:
    """Parse 3D/3dmodel.model vertices + build item transforms and return (min_x, min_y, max_x, max_y)."""
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    with zipfile.ZipFile(io.BytesIO(threemf_bytes), "r") as zf:
        root = ET.fromstring(zf.read("3D/3dmodel.model").decode("utf-8"))

    obj_bounds: Dict[str, tuple[float, float, float, float]] = {}
    obj_components: Dict[str, List[str]] = {}
    for obj in root.findall(".//m:resources/m:object", ns):
        oid = obj.attrib["id"]
        mesh_el = obj.find("m:mesh", ns)
        if mesh_el is not None:
            xs = [float(v.attrib["x"]) for v in mesh_el.findall("m:vertices/m:vertex", ns)]
            ys = [float(v.attrib["y"]) for v in mesh_el.findall("m:vertices/m:vertex", ns)]
            assert xs and ys, f"{label}: object {oid} has empty vertices"
            obj_bounds[oid] = (min(xs), min(ys), max(xs), max(ys))
        else:
            comps = [c.attrib["objectid"] for c in obj.findall("m:components/m:component", ns)]
            obj_components[oid] = comps

    min_x, min_y = float("inf"), float("inf")
    max_x, max_y = float("-inf"), float("-inf")
    items = root.findall(".//m:build/m:item", ns)
    assert items, f"{label}: no <item> entries in <build>"
    for item in items:
        oid = item.attrib["objectid"]
        tf_vals = [float(x) for x in item.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0").split()]
        assert len(tf_vals) == 12, f"{label}: unexpected 3MF transform length {len(tf_vals)}"
        tx, ty = tf_vals[9], tf_vals[10]
        child_ids = obj_components.get(oid, [oid])
        for cid in child_ids:
            bx0, by0, bx1, by1 = obj_bounds[cid]
            min_x = min(min_x, bx0 + tx)
            min_y = min(min_y, by0 + ty)
            max_x = max(max_x, bx1 + tx)
            max_y = max(max_y, by1 + ty)
    return min_x, min_y, max_x, max_y


def check_10_max_frame_flagship() -> str:
    """Verify flagship MAX frame (190 mm window, full Bambu A1 bed) geometry, NFC, plates, pin & Vercel limits."""
    from app.geo_processor import LocalProjection

    spb = LOCATIONS["spb"]
    gorky = LOCATIONS["gorky_park"]

    # 1. Both frame styles at MAX size (190 mm): exact dims, watertightness, 28 mm nail slot, 8 backplate pads
    style_expected = [
        (FrameStyle.GALLERY_MINIMAL, 220.0, 244.0, -11.0),
        (FrameStyle.SYMMETRIC_MINIMAL, 220.0, 230.0, 0.0),
    ]
    for fstyle, exp_w, exp_h, exp_cy in style_expected:
        req = GenerateRequest(
            center_lat=spb["center_lat"],
            center_lon=spb["center_lon"],
            capture_size_m=900.0,
            map_window_mm=190.0,
            frame_style=fstyle,
            include_backplate=True,
            heart_size_mm=24.0,
        )
        bundle = build_all_meshes(req, get_map_2d(req))
        label = f"MAX({fstyle.value})"
        assert (bundle.frame_outer_width_mm, bundle.frame_outer_height_mm, bundle.frame_depth_mm) == (
            exp_w,
            exp_h,
            FRAME_DEPTH_MM,
        ), f"{label}: dims {bundle.frame_outer_width_mm}x{bundle.frame_outer_height_mm}x{bundle.frame_depth_mm} != {exp_w}x{exp_h}x{FRAME_DEPTH_MM}"
        assert abs(bundle.frame_cy_mm - exp_cy) < 0.01, f"{label}: cy={bundle.frame_cy_mm} != {exp_cy}"
        assert abs(bundle.map_tile_mm - 194.0) < 0.01, f"{label}: map_tile_mm={bundle.map_tile_mm}"
        assert abs(bundle.backplate_mm - 196.74) < 0.01, f"{label}: backplate_mm={bundle.backplate_mm}"
        assert bundle.fits_a1_bed is True, f"{label}: fits_a1_bed must be True"

        for part in bundle.parts:
            assert_mesh_valid(part.mesh, f"{label}/{part.name}")
            assert part.extruder_slot in (1, 2, 3, 4), f"{label}/{part.name}: bad slot {part.extruder_slot}"
            assert part.mesh.extents[0] <= 250.0 and part.mesh.extents[1] <= 250.0, (
                f"{label}/{part.name}: exceeds 250 mm ({part.mesh.extents[:2]})"
            )

        parts_map = {p.name: p for p in bundle.parts}
        fb_ext = parts_map["Frame_Body"].mesh.extents
        assert abs(fb_ext[0] - exp_w) < 0.05 and abs(fb_ext[1] - exp_h) < 0.05 and abs(fb_ext[2] - FRAME_DEPTH_MM) < 0.05, (
            f"{label}: Frame_Body extents {fb_ext} != {exp_w}x{exp_h}x{FRAME_DEPTH_MM}"
        )

        # Verify reinforced 28 mm rear nail slot at y_slot_c = 98.62 + 5.0 = 103.62
        fb_v = parts_map["Frame_Body"].mesh.vertices
        slot_v = fb_v[(fb_v[:, 2] <= 0.1) & (fb_v[:, 1] >= 102.0) & (fb_v[:, 1] <= 105.2)]
        assert len(slot_v) > 0, f"{label}: missing reinforced rear nail slot vertices"
        slot_span_x = float(slot_v[:, 0].max() - slot_v[:, 0].min())
        assert abs(slot_span_x - 28.0) < 0.2, f"{label}: nail slot width {slot_span_x:.2f} != 28.0 mm"

        # Verify 8 internal spacer pads on Frame_Backplate (4 corners + 4 mid-edges at offset=79.8 mm)
        bp_v = parts_map["Frame_Backplate"].mesh.vertices
        pad_top_v = bp_v[bp_v[:, 2] >= float(bp_v[:, 2].max()) - 0.05]
        off = 190.0 * 0.42
        for px, py in (
            (-off, -off), (off, -off), (-off, off), (off, off),
            (0.0, off), (0.0, -off), (off, 0.0), (-off, 0.0),
        ):
            near = np.hypot(pad_top_v[:, 0] - px, pad_top_v[:, 1] - py) <= 3.7
            assert int(near.sum()) >= 12, f"{label}: missing backplate spacer pad at ({px:.1f},{py:.1f})"

        _check_all_in_one_bed_non_overlap(bundle, label)

    # 2. All 3 NFC placements at MAX size: UNDER_HEART, FRONT (20/25/30 mm x both styles), BACK
    req_max_uh = GenerateRequest(
        center_lat=gorky["center_lat"],
        center_lon=gorky["center_lon"],
        capture_size_m=900.0,
        map_window_mm=190.0,
        frame_style=FrameStyle.GALLERY_MINIMAL,
        map_mode=MapMode.PARKS_BLUE_WATER,
        nfc_enabled=True,
        nfc_placement=NfcPlacement.UNDER_HEART,
        nfc_diameter_mm=25.0,
        include_backplate=True,
    )
    b_max_uh = build_all_meshes(req_max_uh, get_map_2d(req_max_uh))
    assert b_max_uh.fits_a1_bed is True
    assert (b_max_uh.frame_outer_width_mm, b_max_uh.frame_outer_height_mm) == (220.0, 244.0)
    assert b_max_uh.nfc_pause_layer == NFC_UNDER_HEART_PAUSE_LAYER == 9
    for part in b_max_uh.parts:
        assert_mesh_valid(part.mesh, f"MAX_NFC_UH/{part.name}")
        assert part.mesh.extents[0] <= 250.0 and part.mesh.extents[1] <= 250.0

    front_max_matrix = [
        (FrameStyle.GALLERY_MINIMAL, 20.0, 220.0, 244.0, 32.40),
        (FrameStyle.GALLERY_MINIMAL, 25.0, 220.0, 244.0, 32.40),
        (FrameStyle.GALLERY_MINIMAL, 30.0, 220.0, 244.0, 32.40),
        (FrameStyle.SYMMETRIC_MINIMAL, 20.0, 220.0, 236.0, 22.20),
        (FrameStyle.SYMMETRIC_MINIMAL, 25.0, 220.0, 241.0, 27.20),
        (FrameStyle.SYMMETRIC_MINIMAL, 30.0, 220.0, 246.0, 32.20),
    ]
    worst_sym_req = None
    worst_sym_bundle = None
    gal_front_req = None
    gal_front_bundle = None
    for fstyle, diam, exp_w, exp_h, exp_hrab in front_max_matrix:
        req_f = GenerateRequest(
            center_lat=gorky["center_lat"],
            center_lon=gorky["center_lon"],
            capture_size_m=900.0,
            map_window_mm=190.0,
            frame_style=fstyle,
            map_mode=MapMode.PARKS_BLUE_WATER,
            frame_color=FilamentColor.BROWN,
            marker_color=FilamentColor.RED,
            heart_size_mm=32.0,
            nfc_enabled=True,
            nfc_placement=NfcPlacement.FRONT,
            nfc_diameter_mm=diam,
            nfc_icon_mark=True,
            include_backplate=True,
        )
        b_f = build_all_meshes(req_f, get_map_2d(req_f))
        label = f"MAX_NFC_FRONT({fstyle.value},d={diam})"
        assert (b_f.frame_outer_width_mm, b_f.frame_outer_height_mm) == (exp_w, exp_h), (
            f"{label}: {b_f.frame_outer_width_mm}x{b_f.frame_outer_height_mm} != {exp_w}x{exp_h}"
        )
        assert abs(b_f.nfc_plate_h_mm - exp_hrab) < 0.01, (
            f"{label}: nfc_plate_h_mm={b_f.nfc_plate_h_mm} != {exp_hrab}"
        )
        assert b_f.fits_a1_bed is True
        for part in b_f.parts:
            assert_mesh_valid(part.mesh, f"{label}/{part.name}")
            assert part.extruder_slot in (1, 2, 3, 4)
            assert part.mesh.extents[0] <= 248.05 and part.mesh.extents[1] <= 248.05, (
                f"{label}/{part.name}: extents {part.mesh.extents[:2]} exceed 248 mm"
            )
        _check_all_in_one_bed_non_overlap(b_f, label)
        if fstyle == FrameStyle.SYMMETRIC_MINIMAL and diam == 30.0:
            worst_sym_req, worst_sym_bundle = req_f, b_f
        if fstyle == FrameStyle.GALLERY_MINIMAL and diam == 25.0:
            gal_front_req, gal_front_bundle = req_f, b_f

    req_max_back = GenerateRequest(
        center_lat=spb["center_lat"],
        center_lon=spb["center_lon"],
        capture_size_m=900.0,
        map_window_mm=190.0,
        map_mode=MapMode.PARKS_BLUE_WATER,
        nfc_enabled=True,
        nfc_placement=NfcPlacement.BACK,
        nfc_diameter_mm=30.0,
        nfc_icon_mark=True,
        include_backplate=True,
    )
    b_max_back = build_all_meshes(req_max_back, get_map_2d(req_max_back))
    assert b_max_back.fits_a1_bed is True
    for part in b_max_back.parts:
        assert_mesh_valid(part.mesh, f"MAX_NFC_BACK/{part.name}")
        assert part.mesh.extents[0] <= 250.0 and part.mesh.extents[1] <= 250.0
    map_bot_z = min(
        float(p.mesh.bounds[0][2]) + p.preview_offset[2]
        for p in b_max_back.parts
        if p.assembly == "map"
    )
    assert map_bot_z - NFC_COLLAR_TOP_Z_MM >= 1.80 - 1e-3

    # 3. Verify EVERY individual plate .3mf inside _PACK.zip sits strictly inside [4.0, 252.0] x [4.0, 252.0]
    min_bed_margin = 999.0
    plate_report: List[str] = []
    for pack_tag, p_req, p_bundle in (
        ("MAX_GAL_25", gal_front_req, gal_front_bundle),
        ("MAX_SYM_30", worst_sym_req, worst_sym_bundle),
    ):
        assert p_req is not None and p_bundle is not None
        pack_zip = build_stl_zip_bytes(p_bundle, p_req)
        with zipfile.ZipFile(io.BytesIO(pack_zip), "r") as zf:
            names = set(zf.namelist())
            expected_plates = {
                "01a_Рамка.3mf",
                "01b_Крышка.3mf",
                "02_Карта.3mf",
                "03_Метка.3mf",
                "04_Плашка_NFC.3mf",
            }
            assert expected_plates.issubset(names), f"{pack_tag}: missing plates {expected_plates - names}"
            assert "01_Рамка_и_Крышка.3mf" not in names, f"{pack_tag}: oversized Plate 1 must be split"

            for p_name in sorted(expected_plates):
                raw_3mf = zf.read(p_name)
                _extract_3mf_extruders(raw_3mf, f"{pack_tag}/{p_name}")
                x0, y0, x1, y1 = _extract_3mf_bed_bounds(raw_3mf, f"{pack_tag}/{p_name}")
                assert x0 >= 4.0 and y0 >= 4.0 and x1 <= 252.0 and y1 <= 252.0, (
                    f"{pack_tag}/{p_name}: bed bounds [{x0:.2f}..{x1:.2f}] x [{y0:.2f}..{y1:.2f}] "
                    "violate [4.0, 252.0] Bambu A1 safe bed zone"
                )
                margin = min(x0, y0, 256.0 - x1, 256.0 - y1)
                min_bed_margin = min(min_bed_margin, margin)
                if pack_tag == "MAX_SYM_30":
                    plate_report.append(f"{p_name}=[{x0:.1f}..{x1:.1f}]×[{y0:.1f}..{y1:.1f}]")

            guide = zf.read("ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt").decode("utf-8")
            assert "РАМКА МАКС" in guide and "PEI" in guide and "28 мм" in guide, (
                f"{pack_tag}: missing MAX print tips in guide"
            )
            low_g = guide.lower()
            for bad in FORBIDDEN_SUBSTRINGS:
                assert bad not in low_g, f"{pack_tag}: forbidden string '{bad}' in guide"

    # 4. Heart pin (max 32 mm) above tall Moscow buildings at MAX size (standard & UNDER_HEART NFC)
    moscow_lat, moscow_lon = 55.7520, 37.6175
    probe_req = GenerateRequest(
        center_lat=moscow_lat,
        center_lon=moscow_lon,
        capture_size_m=900.0,
        map_window_mm=190.0,
        building_height_mult=2.0,
    )
    m2d_probe = get_map_2d(probe_req)
    interior = [
        (p, h) for p, h in m2d_probe.buildings if abs(p.centroid.x) <= 55.0 and abs(p.centroid.y) <= 55.0
    ]
    assert interior, "No interior Moscow buildings at MAX size"
    tall_poly, _ = max(interior, key=lambda x: (x[1], x[0].area))
    proj = LocalProjection(moscow_lat, moscow_lon, 900.0, 190.0, 0.0)
    h_lon, h_lat = proj.mm_to_lonlat(tall_poly.centroid.x, tall_poly.centroid.y)

    min_pin_clear = 999.0
    max_pin_top = 0.0
    for nfc_on in (False, True):
        req_pin = GenerateRequest(
            center_lat=moscow_lat,
            center_lon=moscow_lon,
            capture_size_m=900.0,
            map_window_mm=190.0,
            building_height_mult=2.0,
            map_mode=MapMode.PARKS_BLUE_WATER,
            nfc_enabled=nfc_on,
            nfc_placement=NfcPlacement.UNDER_HEART,
            heart_lat=h_lat,
            heart_lon=h_lon,
            heart_size_mm=32.0,
            marker_style=MarkerStyle.HEART_MODERN,
        )
        m2d_pin = get_map_2d(req_pin)
        b_pin = build_all_meshes(req_pin, m2d_pin)
        for part in b_pin.parts:
            assert_mesh_valid(part.mesh, f"MAX_MOSCOW_PIN(nfc={nfc_on})/{part.name}")
        pm = {p.name: p for p in b_pin.parts}
        hp = pm["Heart_Pin"]
        relief = pm["Map_Relief"]
        hx, hy = m2d_pin.heart_xy_mm
        check_zone = _marker_footprint_2d(32.0, MarkerStyle.HEART_MODERN, hx=hx, hy=hy).buffer(
            MARKER_FOOTPRINT_XY_CLEARANCE_MM, quad_segs=16
        )
        max_bldg_h = max((h for p, h in m2d_pin.buildings if p.intersects(check_zone)), default=0.0)
        assert max_bldg_h >= 4.0, f"MAX Moscow pin: expected tall building, got {max_bldg_h}"
        tallest_z = relief.preview_offset[2] + float(relief.mesh.bounds[0][2]) + max_bldg_h
        heart_bot = float(hp.mesh.bounds[0][2]) + hp.preview_offset[2]
        heart_top = float(hp.mesh.bounds[1][2]) + hp.preview_offset[2]
        clear = heart_bot - tallest_z
        assert clear >= MARKER_ROOF_CLEARANCE_MM - 1e-2, (
            f"MAX Moscow pin clearance {clear:.2f} < {MARKER_ROOF_CLEARANCE_MM}"
        )
        assert heart_top <= FRAME_DEPTH_MM + 0.05, (
            f"MAX Moscow pin top {heart_top:.2f} > {FRAME_DEPTH_MM}"
        )
        min_pin_clear = min(min_pin_clear, clear)
        max_pin_top = max(max_pin_top, heart_top)

    # 5. Worst-case 2500 m Moscow panorama at MAX 190 mm via API (/api/preview, /api/export/3mf, /api/export/stl-zip < 4.5 MB)
    client = TestClient(app)
    vercel_limit = int(4.5 * 1024 * 1024)
    pano_payload = {
        "center_lat": moscow_lat,
        "center_lon": moscow_lon,
        "capture_size_m": 2500.0,
        "map_window_mm": 190.0,
        "frame_style": "gallery_minimal",
        "map_mode": "parks_blue_water",
        "frame_color": "black",
        "text_color": "white",
        "marker_color": "red",
        "heart_size_mm": 32.0,
        "nfc_enabled": True,
        "nfc_placement": "front",
        "nfc_diameter_mm": 25.0,
        "include_backplate": True,
        "top_text": "МОСКВА • ПАНОРАМА",
        "bottom_text": "55°45'07\" N • 37°37'03\" E",
    }
    r_prev = client.post("/api/preview", json=pano_payload)
    assert r_prev.status_code == 200, f"MAX /api/preview -> {r_prev.status_code}: {r_prev.text[:300]}"
    prev_kb = round(len(r_prev.content) / 1024, 1)
    assert len(r_prev.content) < vercel_limit, f"MAX /api/preview too large: {prev_kb} KB"
    prev_j = r_prev.json()
    assert prev_j["stats"]["fits_a1_bed"] is True
    assert prev_j["stats"]["frame_outer_width_mm"] == 220.0
    assert prev_j["stats"]["frame_outer_height_mm"] == 244.0
    glb_raw = base64.b64decode(prev_j["glb_base64"])
    assert glb_raw[:4] == b"glTF"

    r_3mf = client.post("/api/export/3mf", json=pano_payload)
    assert r_3mf.status_code == 200 and r_3mf.content[:2] == b"PK"
    assert len(r_3mf.content) < vercel_limit, f"MAX /api/export/3mf too large: {len(r_3mf.content)}"

    r_zip = client.post("/api/export/stl-zip", json=pano_payload)
    assert r_zip.status_code == 200 and r_zip.content[:2] == b"PK"
    assert len(r_zip.content) < vercel_limit, f"MAX /api/export/stl-zip too large: {len(r_zip.content)}"

    return (
        f"MAX 190mm PASS: Gallery 220×244 / Sym 220×230..246, 28mm slot + 8 pads, "
        f"NFC (UH/Front 20-30/Back), all 5 plates strictly inside [4,252] (min margin={min_bed_margin:.1f}mm), "
        f"Moscow 32mm heart clear={min_pin_clear:.2f}mm (top={max_pin_top:.2f}mm), "
        f"2500m pano API preview={prev_kb} KB / 3mf={round(len(r_3mf.content)/1024,1)} KB / zip={round(len(r_zip.content)/1024,1)} KB (<4.5 MB)"
    )


def main() -> int:
    checks = [
        ("1. Old directories & scaffold files", check_1_old_dirs_untouched),
        ("2. Zero forbidden strings & MapLibre assets", check_2_forbidden_strings_and_assets),
        ("3. All 5 MapModes × 2 cities watertight & Z-bands", check_3_all_5_map_modes),
        ("4. Proven frame dimensions & flush backplate", check_4_frame_dimensions_and_backplate),
        ("5. All 6 filament colors & 9 Cyrillic fonts", check_5_all_6_colors_and_9_fonts),
        ("6. Strict AMS Lite 4-slot .3mf & _PACK.zip", check_6_strict_ams_lite_4_slot_3mf_and_zip),
        ("7. VERCEL=1 stateless API & JS syntax", check_7_vercel_stateless_and_js_syntax),
        ("8. NFC tag pocket watertightness, clearances & exports", check_8_nfc_pocket_watertight_and_clearances),
        ("9. Heart pin clearance above buildings & 8 mm bore", check_9_marker_pin_above_buildings_clearance),
        ("10. Flagship MAX frame (190mm) A1 bed, NFC, pin & Vercel", check_10_max_frame_flagship),
    ]

    passed = 0
    failed = 0
    print("=" * 78)
    print("MapFrame 3D Studio v4 — Automated QA & Verification Suite")
    print("=" * 78)
    for title, fn in checks:
        try:
            summary = fn()
            passed += 1
            print(f"[PASS] {title}\n       {summary}")
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {title}\n       {type(exc).__name__}: {exc}")

    print("=" * 78)
    print(f"RESULT: {passed}/{len(checks)} checks passed, {failed} failed")
    print("=" * 78)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
