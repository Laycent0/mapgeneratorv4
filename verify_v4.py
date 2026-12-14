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

# Ensure map3d_studio_v4 is importable
V4_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = V4_DIR.parent
sys.path.insert(0, str(V4_DIR))

from fastapi.testclient import TestClient

from app.export_3mf import build_3mf_bytes, build_preview_glb_bytes, build_stl_zip_bytes
from app.geo_processor import process_map_region
from app.main import app
from app.mesh_builder import (
    FILAMENT_META,
    NFC_COLLAR_TOP_Z_MM,
    NFC_COLLAR_WALL_MM,
    NFC_XY_CLEARANCE_MM,
    _backplate_width_mm,
    build_all_meshes,
)
from app.models import (
    FilamentColor,
    FontKey,
    FrameStyle,
    GenerateRequest,
    MapMode,
    MarkerStyle,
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
    key = (
        round(req.center_lat, 5),
        round(req.center_lon, 5),
        round(req.capture_size_m, 1),
        round(req.rotation_deg, 1),
        round(req.map_window_mm, 1),
        req.map_mode.value,
        req.marker_style.value,
        req.show_heart,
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


def check_8_nfc_pocket_watertight_and_clearances() -> str:
    loc = LOCATIONS["spb"]

    # 1. Auto-enable include_backplate when nfc_enabled=True and include_backplate=False
    req_auto = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        nfc_enabled=True,
        include_backplate=False,
    )
    assert req_auto.include_backplate is True, (
        "nfc_enabled=True with include_backplate=False did not auto-enable include_backplate"
    )

    # 2. Matrix check across diameters (20, 25, 30), icon mark (True/False),
    #    windows (90, 110, 130), and modes (PARKS_BLUE_WATER flange=2.8, CLASSIC_BW flange=2.0)
    matrix_cases = [
        (20.0, True, 90.0, MapMode.PARKS_BLUE_WATER),
        (25.0, True, 110.0, MapMode.PARKS_BLUE_WATER),
        (25.0, False, 110.0, MapMode.CLASSIC_BW),
        (30.0, True, 130.0, MapMode.PARKS_BLUE_WATER),
        (30.0, False, 90.0, MapMode.CLASSIC_BW),
        (20.0, False, 130.0, MapMode.CLASSIC_BW),
    ]

    min_clearance = 999.0
    for diam, icon_mark, win_mm, mode in matrix_cases:
        req = GenerateRequest(
            center_lat=loc["center_lat"],
            center_lon=loc["center_lon"],
            capture_size_m=loc["capture_size_m"],
            map_window_mm=win_mm,
            map_mode=mode,
            include_backplate=True,
            nfc_enabled=True,
            nfc_diameter_mm=diam,
            nfc_icon_mark=icon_mark,
        )
        bundle = build_all_meshes(req, get_map_2d(req))
        label = f"NFC(d={diam},icon={icon_mark},w={win_mm},{mode.value})"

        bp = next((p for p in bundle.parts if p.name == "Frame_Backplate"), None)
        assert bp is not None, f"{label}: missing Frame_Backplate"
        assert_mesh_valid(bp.mesh, f"{label}/Frame_Backplate")
        assert all(p.name != "NFC_Ghost" for p in bundle.parts), (
            f"{label}: NFC_Ghost must NEVER appear in bundle.parts"
        )

        # Verify outer XY extents and Z=0 chamfer remain exact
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

        # Verify collar top Z (2.20 mm) and vertical clearance >= 1.80 mm below Map_Tile bottom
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

    # 3. Preview GLB contains NFC_Ghost when nfc_enabled=True and excludes it when False
    req_on = GenerateRequest(
        center_lat=loc["center_lat"],
        center_lon=loc["center_lon"],
        capture_size_m=loc["capture_size_m"],
        map_mode=MapMode.PARKS_BLUE_WATER,
        frame_color=FilamentColor.BROWN,
        marker_color=FilamentColor.RED,
        nfc_enabled=True,
        nfc_diameter_mm=25.0,
        nfc_icon_mark=True,
    )
    bundle_on = build_all_meshes(req_on, get_map_2d(req_on))
    glb_on = build_preview_glb_bytes(bundle_on)
    gltf_on = _parse_glb_json(glb_on)
    nodes_on = {n.get("name") for n in gltf_on.get("nodes", [])}
    assert "NFC_Ghost" in nodes_on, f"NFC_Ghost missing from GLB nodes when nfc_enabled=True: {nodes_on}"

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

    # 4. .3mf and _PACK.zip NEVER contain NFC_Ghost, use strictly extruders 1..4,
    #    and guide includes Russian NFC instructions when nfc_enabled=True
    threemf_on = build_3mf_bytes(bundle_on)
    exts_on = _extract_3mf_extruders(threemf_on, "nfc_enabled.3mf")
    with zipfile.ZipFile(io.BytesIO(threemf_on), "r") as zf:
        for nm in zf.namelist():
            txt = zf.read(nm).decode("utf-8", errors="ignore")
            assert "NFC_Ghost" not in txt, f"NFC_Ghost leaked into 3MF ({nm})"

    pack_on = build_stl_zip_bytes(bundle_on, req_on)
    found_guide = False
    with zipfile.ZipFile(io.BytesIO(pack_on), "r") as zf:
        for nm in zf.namelist():
            assert "NFC_Ghost" not in nm, f"NFC_Ghost leaked into ZIP filename: {nm}"
            raw = zf.read(nm)
            if nm.lower().endswith(".3mf"):
                _extract_3mf_extruders(raw, f"nfc_pack/{nm}")
                with zipfile.ZipFile(io.BytesIO(raw), "r") as inner_zf:
                    for inm in inner_zf.namelist():
                        assert "NFC_Ghost" not in inner_zf.read(inm).decode("utf-8", errors="ignore"), (
                            f"NFC_Ghost leaked into {nm}/{inm}"
                        )
            elif nm == "ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt":
                found_guide = True
                guide = raw.decode("utf-8")
                assert "NFC" in guide, "Missing NFC section in print guide"
                assert "Ø 25 мм" in guide, "Missing NFC tag diameter in print guide"
                assert "25.8 мм" in guide, "Missing NFC slot diameter in print guide"
                assert "0.6 мм" in guide, "Missing 0.6 mm RF membrane note in print guide"
                assert "Frame_Backplate" in guide, "Missing Frame_Backplate mention in NFC guide"
                assert "NFC Tools" in guide, "Missing NFC Tools instruction in print guide"
                low_guide = guide.lower()
                for bad in FORBIDDEN_SUBSTRINGS:
                    assert bad not in low_guide, f"Forbidden string '{bad}' in NFC print guide"
    assert found_guide, "Missing ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt in NFC PACK.zip"

    return (
        f"All {len(matrix_cases)} NFC matrix cases watertight; auto-backplate OK; "
        f"min vertical clearance={min_clearance:.2f} mm (>=1.80 mm); "
        f"GLB NFC_Ghost toggled cleanly; 3MF/ZIP clean (extruders={sorted(exts_on)}) & Russian NFC guide verified"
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
