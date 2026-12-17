"""Parametric watertight 3D mesh builder for MapFrame 3D Studio v4 (5 map modes, 6 filaments)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import trimesh
from shapely import remove_repeated_points, set_precision
from shapely.affinity import rotate as shapely_rotate
from shapely.affinity import scale as shapely_scale
from shapely.affinity import translate as shapely_translate
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union
from shapely.validation import make_valid

from .geo_processor import ProcessedMap2D
from .models import (
    MAX_FRAME_THRESHOLD_MM,
    FilamentColor,
    FrameStyle,
    GenerateRequest,
    MapMode,
    MarkerStyle,
    NfcPlacement,
    PartSummary,
)
from .text_3d import render_text_polygons, resolve_subtitle_font

LAYER_H = 0.20
FRAME_DEPTH_MM = 18.0
TEXT_HEIGHT_MM = 0.80
POCKET_CLEARANCE_MM = 0.42  # per side -> +0.84 mm total opening over flange (drop-in fit)
FLANGE_WIDTH_MM = 2.0  # per side -> +4.0 mm total over map_window_mm
POCKET_STOP_Z_MM = 7.0  # accommodates 2.0, 2.2, and 2.8 mm map tiles with spacer pads
CHAMFER_TOP_Z_MM = 9.4  # 12 layers x 0.20 = 2.4 mm 45-deg transition from pocket_w to w_win
BACK_RABBET_EXTRA_MM = 2.4  # +1.2 mm per side wider than pocket_w for flush backplate
BACKPLATE_CLEARANCE_TOTAL_MM = 0.50  # 0.25 mm per side clearance inside rabbet

NFC_MEMBRANE_MM = 0.60  # 3 layers x 0.20 mm -> 100% opaque + instant RF read even through thick MagSafe case
NFC_XY_CLEARANCE_MM = 0.80  # +0.40 mm per side -> drop-in fit for 20/25/30 mm stickers, anti-metal tags, and PVC coins
NFC_COLLAR_TOP_Z_MM = 2.20  # total pocket depth 1.60 mm (0.60..2.20), leaves >=1.80 mm clearance to Map_Tile in all 5 modes
NFC_COLLAR_WALL_MM = 2.20  # sturdy retaining collar around pocket
NFC_ICON_DEPTH_MM = 0.20  # 1-layer debossed contactless waves on outer rear face Z=0.0..0.20 (0.40 mm solid PLA above grooves)

NFC_FRONT_PLATE_THICK_MM = 0.80  # 4 layers x 0.20 mm -> flush with Z=18.0, 0.80 mm RF wall
NFC_FRONT_POCKET_DEPTH_MM = 1.20  # Z = 16.0..17.2 mm -> fits 0.3 mm sticker, 0.8 mm anti-metal, 1.0 mm PVC coin
NFC_FRONT_RABBET_Z0_MM = round(FRAME_DEPTH_MM - NFC_FRONT_PLATE_THICK_MM, 2)  # 17.20 mm
NFC_FRONT_POCKET_Z0_MM = round(NFC_FRONT_RABBET_Z0_MM - NFC_FRONT_POCKET_DEPTH_MM, 2)  # 16.00 mm
NFC_FRONT_PLATE_CLEARANCE_MM = 0.22  # per side -> 0.44 mm total drop-in gap

NFC_UNDER_HEART_POCKET_STOP_Z_MM = 8.0  # shifts map +1.0 mm closer to front face while keeping buildings (<=13.2 mm), pedestal (<=14.0 mm) & heart (<=18.0 mm) safely inside 18.0 mm frame
NFC_UNDER_HEART_FLOOR_Z_MM = 0.60  # 3 solid bottom layers (0.0..0.60, with 0.40/0.20 chamfer on layers 1-2)
NFC_UNDER_HEART_CAVITY_TOP_Z_MM = 1.60  # 1.00 mm = 5 layers tall hollow cavity -> PAUSE BEFORE LAYER 9 (Z = 1.60 mm)
NFC_UNDER_HEART_CEILING_TOP_Z_MM = 2.20  # 0.60 mm = 3 solid layers sealing the tag cleanly
NFC_UNDER_HEART_PAUSE_LAYER = 9

MARKER_PEDESTAL_RADIUS_MM = 2.70  # Ø 5.4 mm solid seating shoulder under marker
MARKER_PEDESTAL_MIN_H_MM = 3.20  # minimum stand-off over flat streets/squares/parks
MARKER_ROOF_CLEARANCE_MM = 0.80  # 4 layers (0.80 mm) clean air gap above tallest building under marker
MARKER_FOOTPRINT_XY_CLEARANCE_MM = 0.80  # XY tolerance around full marker silhouette for obstacle check

FILAMENT_META: Dict[FilamentColor, Tuple[str, str]] = {
    FilamentColor.BLACK: ("Чёрный PLA", "#18181b"),
    FilamentColor.WHITE: ("Белый PLA", "#f4f4f5"),
    FilamentColor.BROWN: ("Коричневый PLA (Орех)", "#4a2c18"),
    FilamentColor.EMERALD: ("Изумрудный PLA", "#0c6e58"),
    FilamentColor.BLUE: ("Голубой PLA", "#2b9ed8"),
    FilamentColor.RED: ("Красный PLA", "#d92027"),
}

_BASE_PREFERRED_SLOT: Dict[FilamentColor, int] = {
    FilamentColor.BLACK: 1,
    FilamentColor.WHITE: 2,
    FilamentColor.BLUE: 3,
    FilamentColor.RED: 3,
    FilamentColor.EMERALD: 4,
    FilamentColor.BROWN: 4,
}


def _frame_dims(
    map_window_mm: float,
    frame_style: FrameStyle,
    nfc_front: bool = False,
    nfc_diameter_mm: float = 25.0,
) -> Tuple[float, float, float, float, float, float]:
    """Return (side_bezel, top_bezel, bottom_bezel, w_out, h_out, cy_frame)."""
    is_max = map_window_mm >= MAX_FRAME_THRESHOLD_MM
    if frame_style == FrameStyle.SYMMETRIC_MINIMAL:
        # Standard 110: 127.0 x 138.0 x 18.0 mm; MAX 190: 220.0 x 230.0 x 18.0 mm
        side, top, bottom = (15.0, 20.0, 20.0) if is_max else (8.5, 14.0, 14.0)
    else:
        # GALLERY_MINIMAL: Standard 110: 126.0 x 144.0 x 18.0 mm; MAX 190: 220.0 x 244.0 x 18.0 mm
        side, top, bottom = (15.0, 16.0, 38.0) if is_max else (8.0, 10.0, 24.0)
    if nfc_front:
        bottom = max(bottom, round(nfc_diameter_mm + 6.0, 1))
    w_out = map_window_mm + side * 2.0
    h_out = map_window_mm + top + bottom
    cy_frame = (top - bottom) * 0.5
    return side, top, bottom, w_out, h_out, cy_frame


def _nfc_front_podium_metrics(
    map_window_mm: float,
    bottom_bezel: float,
    nfc_diameter_mm: float,
) -> Tuple[float, float, float, float]:
    """Return (y_c, w_rabbet, h_rabbet, r_pocket) for front bottom-podium NFC nameplate."""
    y_c = -(map_window_mm * 0.5) - (bottom_bezel * 0.5)
    w_rabbet = map_window_mm
    h_rabbet = round(nfc_diameter_mm + 2.20, 2)
    if map_window_mm >= MAX_FRAME_THRESHOLD_MM:
        h_rabbet = max(h_rabbet, round(bottom_bezel - 5.60, 2))
    r_pocket = (nfc_diameter_mm + NFC_XY_CLEARANCE_MM) * 0.5
    return y_c, w_rabbet, h_rabbet, r_pocket


def _backplate_width_mm(map_window_mm: float) -> float:
    pocket_w = map_window_mm + (FLANGE_WIDTH_MM + POCKET_CLEARANCE_MM) * 2.0
    back_rabbet_w = pocket_w + BACK_RABBET_EXTRA_MM
    return round(back_rabbet_w - BACKPLATE_CLEARANCE_TOTAL_MM, 2)


@dataclass
class BuiltPart:
    name: str
    display_name: str
    mesh: trimesh.Trimesh
    color_hex: str
    filament_name: str
    filament_color: FilamentColor
    extruder_slot: int  # strictly 1..4 for AMS Lite
    assembly: str  # "frame" | "backplate" | "nfc_plate" | "map" | "heart"
    infill_density_factor: float
    preview_offset: Tuple[float, float, float]


@dataclass
class BuildBundle:
    parts: List[BuiltPart]
    frame_outer_width_mm: float
    frame_outer_height_mm: float
    frame_depth_mm: float
    frame_cy_mm: float
    map_tile_mm: float
    backplate_mm: float
    ams_swaps: int
    unique_spools_count: int
    ams_note: str
    estimated_weight_g: float
    estimated_time_min: int
    fits_a1_bed: bool
    part_summaries: List[PartSummary]
    nfc_enabled: bool = False
    nfc_placement: str = "under_heart"
    nfc_diameter_mm: float = 25.0
    nfc_icon_mark: bool = True
    nfc_front_yc_mm: float = 0.0
    nfc_plate_h_mm: float = 0.0
    nfc_cx_mm: float = 0.0
    nfc_cy_mm: float = 0.0
    nfc_ghost_z_mm: float = 0.0
    nfc_pause_layer: Optional[int] = None
    nfc_pause_z_mm: Optional[float] = None
    nfc_slice_preview_z_mm: Optional[float] = None


def _extract_polys(geom: Any) -> List[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > 1e-5 else []
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if g.area > 1e-5]
    if isinstance(geom, GeometryCollection):
        out: List[Polygon] = []
        for g in geom.geoms:
            out.extend(_extract_polys(g))
        return out
    return []


def _clean_poly_geom(
    geom: Any, min_area: float = 0.02, simplify_tol: float = 0.0
) -> Optional[Any]:
    polys = [p for p in _extract_polys(geom) if p.area >= min_area]
    if not polys:
        return None
    merged = polys[0] if len(polys) == 1 else unary_union(polys)
    if simplify_tol > 0.0:
        merged = merged.simplify(simplify_tol, preserve_topology=True)
    if not merged.is_valid:
        merged = make_valid(merged)
    polys2 = [p for p in _extract_polys(merged) if p.area >= min_area]
    if not polys2:
        return None
    return polys2[0] if len(polys2) == 1 else MultiPolygon(polys2)


def extrude_shapely(geom: Any, z0: float, z1: float) -> Optional[trimesh.Trimesh]:
    """Extrude any valid Shapely Polygon/MultiPolygon from z0 to z1 as a watertight Trimesh."""
    height = round(z1 - z0, 4)
    if height <= 1e-4 or geom is None or geom.is_empty:
        return None
    polys = _extract_polys(geom)
    if not polys:
        return None

    meshes: List[trimesh.Trimesh] = []
    for p in polys:
        if not p.is_valid:
            p = make_valid(p)
        for sub in _extract_polys(p):
            try:
                clean_sub = remove_repeated_points(set_precision(sub, 1e-4), 1e-4)
                if not clean_sub.is_valid:
                    clean_sub = clean_sub.buffer(0)
                for cp in _extract_polys(clean_sub):
                    m = trimesh.creation.extrude_polygon(cp, height=height, engine="earcut")
                    if not m.is_watertight:
                        repaired = False
                        for eps in (1e-3, 5e-3):
                            cp2 = remove_repeated_points(
                                set_precision(cp.buffer(eps).buffer(-eps), 1e-3), 1e-3
                            )
                            sub_meshes: List[trimesh.Trimesh] = []
                            all_ok = True
                            for cp_sub in _extract_polys(cp2):
                                m2 = trimesh.creation.extrude_polygon(
                                    cp_sub, height=height, engine="earcut"
                                )
                                if len(m2.faces) > 0 and m2.is_watertight:
                                    if abs(z0) > 1e-6:
                                        m2.apply_translation([0.0, 0.0, z0])
                                    if not m2.is_winding_consistent:
                                        m2.fix_normals()
                                    sub_meshes.append(m2)
                                else:
                                    all_ok = False
                                    break
                            if all_ok and sub_meshes:
                                meshes.extend(sub_meshes)
                                repaired = True
                                break
                        if not repaired:
                            try:
                                m_tri = trimesh.creation.extrude_polygon(
                                    cp, height=height, engine="triangle"
                                )
                                if len(m_tri.faces) > 0 and m_tri.is_watertight:
                                    if abs(z0) > 1e-6:
                                        m_tri.apply_translation([0.0, 0.0, z0])
                                    if not m_tri.is_winding_consistent:
                                        m_tri.fix_normals()
                                    meshes.append(m_tri)
                            except Exception:
                                pass
                        continue
                    if len(m.faces) > 0:
                        if abs(z0) > 1e-6:
                            m.apply_translation([0.0, 0.0, z0])
                        if not m.is_winding_consistent:
                            m.fix_normals()
                        meshes.append(m)
            except Exception:
                try:
                    cleaned = remove_repeated_points(set_precision(sub.buffer(0), 1e-3), 1e-3)
                    for cp in _extract_polys(cleaned):
                        m = trimesh.creation.extrude_polygon(cp, height=height, engine="earcut")
                        if len(m.faces) > 0 and m.is_watertight:
                            if abs(z0) > 1e-6:
                                m.apply_translation([0.0, 0.0, z0])
                            if not m.is_winding_consistent:
                                m.fix_normals()
                            meshes.append(m)
                except Exception:
                    continue

    if not meshes:
        return None
    if len(meshes) == 1:
        return meshes[0]
    return trimesh.util.concatenate(meshes)


def _rounded_rect(w: float, h: float, r: float, cx: float = 0.0, cy: float = 0.0) -> Polygon:
    r = max(0.05, min(r, w * 0.45, h * 0.45))
    rect = box(-w * 0.5 + r, -h * 0.5 + r, w * 0.5 - r, h * 0.5 - r).buffer(r, quad_segs=8)
    if abs(cx) > 1e-6 or abs(cy) > 1e-6:
        rect = shapely_translate(rect, xoff=cx, yoff=cy)
    return rect


def _extrude_beveled_plate(tile_poly: Polygon, z_top: float) -> List[trimesh.Trimesh]:
    """Extrude base plate with 0.40 mm bottom elephant's-foot chamfer across first two 0.20 mm layers."""
    slabs: List[trimesh.Trimesh] = []
    for z0, z1, inset in ((0.0, 0.2, 0.40), (0.2, 0.4, 0.20), (0.4, z_top, 0.0)):
        if z1 <= z0 + 1e-4:
            continue
        p = tile_poly.buffer(-inset, join_style="round") if inset > 0.0 else tile_poly
        m = extrude_shapely(p, z0, z1)
        if m is not None:
            slabs.append(m)
    return slabs


def _extrude_beveled_plate_with_nfc_cavity(
    tile_poly: Polygon,
    z_top: float,
    nfc_cx: float,
    nfc_cy: float,
    r_pocket: float,
) -> List[trimesh.Trimesh]:
    """Extrude base plate with 0.40 mm bottom chamfer and internal hollow circular NFC cavity at Z=0.60..1.60."""
    cavity = Point(nfc_cx, nfc_cy).buffer(r_pocket, quad_segs=48)
    slabs: List[trimesh.Trimesh] = []
    specs = (
        (0.0, 0.20, tile_poly.buffer(-0.40, join_style="round")),
        (0.20, 0.40, tile_poly.buffer(-0.20, join_style="round")),
        (0.40, NFC_UNDER_HEART_FLOOR_Z_MM, tile_poly),
        (
            NFC_UNDER_HEART_FLOOR_Z_MM,
            NFC_UNDER_HEART_CAVITY_TOP_Z_MM,
            tile_poly.difference(cavity),
        ),
        (NFC_UNDER_HEART_CAVITY_TOP_Z_MM, z_top, tile_poly),
    )
    for z0, z1, poly in specs:
        if z1 <= z0 + 1e-4:
            continue
        m = extrude_shapely(poly, z0, z1)
        if m is not None:
            slabs.append(m)
    return slabs


def _build_frame_body(
    map_window_mm: float,
    frame_style: FrameStyle,
    nfc_front: bool = False,
    nfc_diameter_mm: float = 25.0,
    pocket_stop_z: float = POCKET_STOP_Z_MM,
) -> trimesh.Trimesh:
    """Build sleek 18 mm minimalist gallery frame with 2-stepped labyrinth rabbet, glue wells, nail slot & optional front NFC podium."""
    w_win = map_window_mm
    _, _, bottom_b, w_out, h_out, cy_frame = _frame_dims(
        w_win, frame_style, nfc_front=nfc_front, nfc_diameter_mm=nfc_diameter_mm
    )
    pocket_w = w_win + (FLANGE_WIDTH_MM + POCKET_CLEARANCE_MM) * 2.0
    back_rabbet_w = pocket_w + BACK_RABBET_EXTRA_MM
    half_p = pocket_w * 0.5
    half_rb = back_rabbet_w * 0.5

    outer = _rounded_rect(w_out, h_out, 0.8, cx=0.0, cy=cy_frame)
    rabbet = _rounded_rect(back_rabbet_w, back_rabbet_w, 0.7, cx=0.0, cy=0.0)
    pocket = _rounded_rect(pocket_w, pocket_w, 0.6, cx=0.0, cy=0.0)
    front_opening = _rounded_rect(w_win, w_win, 0.3, cx=0.0, cy=0.0)

    # Rear horizontal nail slot in top bezel safely above backplate rabbet (+half_rb)
    is_max = w_win >= MAX_FRAME_THRESHOLD_MM
    if is_max:
        y_slot_c = half_rb + 5.0
        slot_half_x = 14.0
        slot_entry = box(-slot_half_x, y_slot_c - 1.3, slot_half_x, y_slot_c + 1.3)
        slot_wide = box(-slot_half_x, y_slot_c - 1.7, slot_half_x, y_slot_c + 1.9)
        slot_wide_half_y0 = 1.8
    else:
        y_slot_c = half_rb + 3.15
        slot_half_x = 8.0
        slot_entry = box(-slot_half_x, y_slot_c - 1.1, slot_half_x, y_slot_c + 1.1)
        slot_wide = box(-slot_half_x, y_slot_c - 1.5, slot_half_x, y_slot_c + 1.7)
        slot_wide_half_y0 = 1.6

    # 4 corner glue micro-wells inside rear pocket for B-7000 / hot glue points
    glue_wells = unary_union(
        [
            Point(sx * half_p, sy * half_p).buffer(2.2, quad_segs=10)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
        ]
    ).intersection(outer.buffer(-2.0))
    pocket_with_wells = unary_union([pocket, glue_wells])

    slabs: List[trimesh.Trimesh] = []

    def add_slab(poly: Any, z0: float, z1: float) -> None:
        m = extrude_shapely(poly, z0, z1)
        if m is not None:
            slabs.append(m)

    # 1. Z = 0.0 .. 1.4: flush backplate rabbet + nail slot entry
    add_slab(outer.difference(unary_union([rabbet, slot_entry])), 0.0, 1.4)

    # 2. Z = 1.4 .. 2.6 (6 layers x 0.20): 45-deg inward transition from back_rabbet_w to pocket_w + slot_wide
    n_rabbet_steps = 6
    z_rb = 1.4
    for i in range(n_rabbet_steps):
        t = (i + 1) / n_rabbet_steps
        cur_w = back_rabbet_w - t * (back_rabbet_w - pocket_w)
        cur_r = 0.7 - t * 0.1
        hole = _rounded_rect(cur_w, cur_w, cur_r, cx=0.0, cy=0.0)
        add_slab(outer.difference(unary_union([hole, slot_wide])), z_rb, round(z_rb + LAYER_H, 2))
        z_rb = round(z_rb + LAYER_H, 2)

    # 3. Z = 2.6 .. 2.8: pocket + nail-head undercut slot_wide
    add_slab(outer.difference(unary_union([pocket, slot_wide])), 2.6, 2.8)

    # 4. Z = 2.8 .. 3.8 (5 layers x 0.20): support-free stepped 45-deg closure of slot_wide over pocket
    z_kh = 2.8
    slot_wide_mid = y_slot_c + 0.1
    for step_idx in range(5):
        half_y = slot_wide_half_y0 - (step_idx + 1) * 0.32
        if half_y > 0.25:
            slot_step = box(-slot_half_x, slot_wide_mid - half_y, slot_half_x, slot_wide_mid + half_y)
            cut = unary_union([pocket, slot_step])
        else:
            cut = pocket
        add_slab(outer.difference(cut), z_kh, round(z_kh + LAYER_H, 2))
        z_kh = round(z_kh + LAYER_H, 2)

    # 5. Z = 3.8 .. 5.2: corner glue micro-well band
    add_slab(outer.difference(pocket_with_wells), 3.8, 5.2)

    # 6. Z = 5.2 .. pocket_stop_z: clean drop-in pocket walls
    chamfer_top_z = round(pocket_stop_z + 2.4, 2)
    add_slab(outer.difference(pocket), 5.2, pocket_stop_z)

    # 7. Z = pocket_stop_z .. chamfer_top_z (12 layers x 0.20): support-free 45-deg transition from pocket_w to w_win
    n_chamfer = int(round((chamfer_top_z - pocket_stop_z) / LAYER_H))
    z_c = pocket_stop_z
    for i in range(n_chamfer):
        t = (i + 1) / n_chamfer
        cur_w = pocket_w - t * (pocket_w - w_win)
        cur_r = 0.6 - t * 0.3
        hole = _rounded_rect(cur_w, cur_w, cur_r, cx=0.0, cy=0.0)
        add_slab(outer.difference(hole), z_c, round(z_c + LAYER_H, 2))
        z_c = round(z_c + LAYER_H, 2)

    # 8. Z = chamfer_top_z .. 18.0: front shadowbox walls (with optional front-podium NFC pocket + rabbet)
    if not nfc_front:
        add_slab(outer.difference(front_opening), chamfer_top_z, FRAME_DEPTH_MM)
    else:
        y_c, w_rabbet, h_rabbet, r_pocket = _nfc_front_podium_metrics(
            w_win, bottom_b, nfc_diameter_mm
        )
        front_pocket = Point(0.0, y_c).buffer(r_pocket, quad_segs=48)
        front_rabbet = _rounded_rect(w_rabbet, h_rabbet, 1.2, cx=0.0, cy=y_c)
        add_slab(outer.difference(front_opening), chamfer_top_z, NFC_FRONT_POCKET_Z0_MM)
        add_slab(
            outer.difference(unary_union([front_opening, front_pocket])),
            NFC_FRONT_POCKET_Z0_MM,
            NFC_FRONT_RABBET_Z0_MM,
        )
        add_slab(
            outer.difference(unary_union([front_opening, front_rabbet])),
            NFC_FRONT_RABBET_Z0_MM,
            FRAME_DEPTH_MM,
        )

    return trimesh.util.concatenate(slabs)


def _nfc_front_icon_2d(cx: float, cy: float) -> Polygon | MultiPolygon:
    """Build front-facing (non-mirrored) subtle contactless waves •))) for right side of Frame_NFC_Plate."""
    ox = cx - 2.6
    dot = Point(ox, cy).buffer(0.65, quad_segs=24)
    arcs: List[Polygon] = []
    angles_rad = np.radians(np.linspace(-42.0, 42.0, 21))
    for radius in (2.2, 3.9, 5.6):
        pts = [(ox + radius * math.cos(a), cy + radius * math.sin(a)) for a in angles_rad]
        arcs.append(LineString(pts).buffer(0.36, cap_style="round", quad_segs=12))
    return unary_union([dot, *arcs])


def _build_nfc_front_plate(
    map_window_mm: float,
    bottom_bezel: float,
    nfc_diameter_mm: float,
) -> trimesh.Trimesh:
    """Build flush front podium NFC nameplate (Z = 0.0..0.80 mm) with hidden bottom elephant-foot chamfer."""
    y_c, w_rabbet, h_rabbet, _ = _nfc_front_podium_metrics(
        map_window_mm, bottom_bezel, nfc_diameter_mm
    )
    w_plate = round(w_rabbet - NFC_FRONT_PLATE_CLEARANCE_MM * 2.0, 2)
    h_plate = round(h_rabbet - NFC_FRONT_PLATE_CLEARANCE_MM * 2.0, 2)
    plate_poly = _rounded_rect(w_plate, h_plate, 1.0, cx=0.0, cy=y_c)

    slabs: List[trimesh.Trimesh] = []
    for z0, z1, inset in (
        (0.0, 0.20, 0.30),
        (0.20, 0.40, 0.15),
        (0.40, NFC_FRONT_PLATE_THICK_MM, 0.0),
    ):
        p = plate_poly.buffer(-inset, join_style="round") if inset > 0.0 else plate_poly
        m = extrude_shapely(p, z0, z1)
        if m is not None:
            slabs.append(m)
    return trimesh.util.concatenate(slabs)


def _nfc_icon_2d() -> Polygon | MultiPolygon:
    """Build 2D contactless NFC waves icon mirrored in X so rear (-Z) view reads left-to-right •)))."""
    cx, cy = 4.0, 0.0
    dot = Point(cx, cy).buffer(0.95, quad_segs=24)
    arcs: List[Polygon] = []
    angles_rad = np.radians(np.linspace(136.0, 224.0, 25))
    for radius in (3.2, 5.8, 8.4):
        pts = [(cx + radius * math.cos(a), cy + radius * math.sin(a)) for a in angles_rad]
        arcs.append(LineString(pts).buffer(0.45, cap_style="round", quad_segs=12))
    return unary_union([dot, *arcs])


def _build_frame_backplate(
    map_window_mm: float,
    flange_thickness_mm: float,
    nfc_enabled: bool = False,
    nfc_diameter_mm: float = 25.0,
    nfc_icon_mark: bool = True,
    pocket_stop_z: float = POCKET_STOP_Z_MM,
) -> trimesh.Trimesh:
    """Build flush rear backplate with 0.40 mm elephant-foot chamfer, optional NFC pocket, and 4 spacer pads."""
    bp_w = _backplate_width_mm(map_window_mm)
    bp_poly = _rounded_rect(bp_w, bp_w, 0.6, cx=0.0, cy=0.0)

    slabs: List[trimesh.Trimesh] = []

    if not nfc_enabled:
        slabs.extend(_extrude_beveled_plate(bp_poly, 1.4))
    else:
        r_pocket = (nfc_diameter_mm + NFC_XY_CLEARANCE_MM) * 0.5
        nfc_pocket = Point(0.0, 0.0).buffer(r_pocket, quad_segs=48)

        # Slab 1 (Z = 0.0 .. 0.20): 0.40 mm chamfered bottom + optional 1-layer debossed NFC icon
        p1 = bp_poly.buffer(-0.40, join_style="round")
        if nfc_icon_mark:
            p1 = p1.difference(_nfc_icon_2d())
        m1 = extrude_shapely(p1, 0.0, NFC_ICON_DEPTH_MM)
        if m1 is not None:
            slabs.append(m1)

        # Slab 2 (Z = 0.20 .. 0.40): 0.20 mm chamfered solid layer
        p2 = bp_poly.buffer(-0.20, join_style="round")
        m2 = extrude_shapely(p2, NFC_ICON_DEPTH_MM, 0.40)
        if m2 is not None:
            slabs.append(m2)

        # Slab 3 (Z = 0.40 .. 0.60): full-width solid layer completing 0.60 mm RF membrane
        m3 = extrude_shapely(bp_poly, 0.40, NFC_MEMBRANE_MM)
        if m3 is not None:
            slabs.append(m3)

        # Slab 4 (Z = 0.60 .. 1.40): recessed circular NFC pocket in plate thickness
        m4 = extrude_shapely(bp_poly.difference(nfc_pocket), NFC_MEMBRANE_MM, 1.40)
        if m4 is not None:
            slabs.append(m4)

        # Slab 5 (Z = 1.40 .. 2.20): raised retaining collar with 4.0 mm pry/alignment notch at -Y
        collar_outer = Point(0.0, 0.0).buffer(r_pocket + NFC_COLLAR_WALL_MM, quad_segs=48)
        pry_notch = box(-2.0, -(r_pocket + NFC_COLLAR_WALL_MM + 0.5), 2.0, -(r_pocket - 0.5))
        collar_poly = collar_outer.difference(nfc_pocket).difference(pry_notch)
        m5 = extrude_shapely(collar_poly, 1.40, NFC_COLLAR_TOP_Z_MM)
        if m5 is not None:
            slabs.append(m5)

    # Slab 6 (Z = 1.40 .. pad_top): internal tile spacer pads (4 corners; +4 mid-edge for MAX)
    pad_top = round(pocket_stop_z - flange_thickness_mm - 0.2, 2)
    if pad_top > 1.4 + 1e-4:
        offset = map_window_mm * 0.42
        is_max = map_window_mm >= MAX_FRAME_THRESHOLD_MM
        pad_r = 3.5 if is_max else 3.0
        pad_centers = [
            (sx * offset, sy * offset)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
        ]
        if is_max:
            pad_centers.extend(
                [
                    (0.0, offset),
                    (0.0, -offset),
                    (offset, 0.0),
                    (-offset, 0.0),
                ]
            )
        pads = unary_union(
            [Point(px, py).buffer(pad_r, quad_segs=20) for px, py in pad_centers]
        )
        m_pads = extrude_shapely(pads, 1.4, pad_top)
        if m_pads is not None:
            slabs.append(m_pads)

    return trimesh.util.concatenate(slabs)


def _build_frame_text(
    req: GenerateRequest,
    map_window_mm: float,
    nfc_front: bool = False,
) -> Tuple[Optional[trimesh.Trimesh], Optional[trimesh.Trimesh]]:
    """Build crisp embossed bezel text (Z=18.0..18.8) and optional front NFC nameplate text (Z=0.80..1.60)."""
    _, top_b, bottom_b, w_out, _, _ = _frame_dims(
        map_window_mm,
        req.frame_style,
        nfc_front=nfc_front,
        nfc_diameter_mm=req.nfc_diameter_mm,
    )
    is_max = map_window_mm >= MAX_FRAME_THRESHOLD_MM
    half_w = map_window_mm * 0.5
    max_w = (w_out - 24.0) if is_max else (w_out - 14.0)
    sub_font = resolve_subtitle_font(req.font_key, req.subtitle_font_key)
    text_polys: List[Any] = []
    plate_polys: List[Any] = []

    if not nfc_front:
        if req.frame_style == FrameStyle.GALLERY_MINIMAL:
            top_target, top_max = (9.6, 12.4) if is_max else (6.4, 8.4)
            bot_target, bot_max = (6.4, 8.6) if is_max else (4.5, 6.2)
            top_poly = render_text_polygons(
                req.top_text,
                req.font_key,
                max_width_mm=max_w,
                target_height_mm=top_target,
                stroke_boost_mm=0.05,
                max_height_mm=top_max,
            )
            if top_poly is not None:
                y_top = -half_w - (13.0 if is_max else 8.6)
                text_polys.append(shapely_translate(top_poly, xoff=0.0, yoff=y_top))

            bot_poly = render_text_polygons(
                req.bottom_text,
                sub_font,
                max_width_mm=max_w,
                target_height_mm=bot_target,
                stroke_boost_mm=0.06,
                max_height_mm=bot_max,
            )
            if bot_poly is not None:
                y_bot = -half_w - (28.0 if is_max else 17.6)
                text_polys.append(shapely_translate(bot_poly, xoff=0.0, yoff=y_bot))

            if top_poly is not None and bot_poly is not None:
                if is_max:
                    y_div = -half_w - 21.0
                    rule = box(-24.0, y_div - 0.50, 24.0, y_div + 0.50)
                else:
                    y_div = -half_w - 13.5
                    rule = box(-14.0, y_div - 0.42, 14.0, y_div + 0.42)
                text_polys.append(rule)
        else:
            top_target, top_max = (9.4, 13.0) if is_max else (6.6, 9.4)
            bot_target, bot_max = (7.0, 10.6) if is_max else (5.2, 8.2)
            top_poly = render_text_polygons(
                req.top_text,
                req.font_key,
                max_width_mm=max_w,
                target_height_mm=top_target,
                stroke_boost_mm=0.05,
                max_height_mm=top_max,
            )
            if top_poly is not None:
                y_top = half_w + (top_b * 0.5)
                text_polys.append(shapely_translate(top_poly, xoff=0.0, yoff=y_top))

            bot_poly = render_text_polygons(
                req.bottom_text,
                sub_font,
                max_width_mm=max_w,
                target_height_mm=bot_target,
                stroke_boost_mm=0.06,
                max_height_mm=bot_max,
            )
            if bot_poly is not None:
                y_bot = -half_w - (bottom_b * 0.5)
                text_polys.append(shapely_translate(bot_poly, xoff=0.0, yoff=y_bot))
    else:
        y_c, w_rabbet, _, _ = _nfc_front_podium_metrics(
            map_window_mm, bottom_b, req.nfc_diameter_mm
        )
        w_plate = round(w_rabbet - NFC_FRONT_PLATE_CLEARANCE_MM * 2.0, 2)
        if is_max:
            max_w_plate = (w_plate - 30.0) if req.nfc_icon_mark else (w_plate - 16.0)
            x_icon = w_plate * 0.5 - 9.0
        else:
            max_w_plate = (w_plate - 24.0) if req.nfc_icon_mark else (w_plate - 10.0)
            x_icon = w_plate * 0.5 - 6.8

        if req.frame_style == FrameStyle.GALLERY_MINIMAL:
            top_target, top_max = (8.6, 11.2) if is_max else (6.4, 8.4)
            bot_target, bot_max = (5.8, 7.8) if is_max else (4.5, 6.2)
            top_poly = render_text_polygons(
                req.top_text,
                req.font_key,
                max_width_mm=max_w_plate,
                target_height_mm=top_target,
                stroke_boost_mm=0.05,
                max_height_mm=top_max,
            )
            if top_poly is not None:
                plate_polys.append(
                    shapely_translate(top_poly, xoff=0.0, yoff=y_c + (6.4 if is_max else 4.4))
                )

            bot_poly = render_text_polygons(
                req.bottom_text,
                sub_font,
                max_width_mm=max_w_plate,
                target_height_mm=bot_target,
                stroke_boost_mm=0.06,
                max_height_mm=bot_max,
            )
            if bot_poly is not None:
                plate_polys.append(
                    shapely_translate(bot_poly, xoff=0.0, yoff=y_c - (7.2 if is_max else 4.6))
                )

            if top_poly is not None and bot_poly is not None:
                if is_max:
                    y_div = y_c - 0.8
                    plate_polys.append(box(-22.0, y_div - 0.45, 22.0, y_div + 0.45))
                else:
                    y_div = y_c - 0.5
                    plate_polys.append(box(-14.0, y_div - 0.42, 14.0, y_div + 0.42))

            if req.nfc_icon_mark:
                plate_polys.append(_nfc_front_icon_2d(x_icon, y_c))
        else:
            top_target, top_max = (9.4, 13.0) if is_max else (6.6, 9.4)
            bot_target, bot_max = (7.0, 10.6) if is_max else (5.2, 8.2)
            top_poly = render_text_polygons(
                req.top_text,
                req.font_key,
                max_width_mm=max_w,
                target_height_mm=top_target,
                stroke_boost_mm=0.05,
                max_height_mm=top_max,
            )
            if top_poly is not None:
                y_top = half_w + (top_b * 0.5)
                text_polys.append(shapely_translate(top_poly, xoff=0.0, yoff=y_top))

            bot_poly = render_text_polygons(
                req.bottom_text,
                sub_font,
                max_width_mm=max_w_plate,
                target_height_mm=bot_target,
                stroke_boost_mm=0.06,
                max_height_mm=bot_max,
            )
            if bot_poly is not None:
                plate_polys.append(shapely_translate(bot_poly, xoff=0.0, yoff=y_c))

            if req.nfc_icon_mark:
                plate_polys.append(_nfc_front_icon_2d(x_icon, y_c))

    frame_text_mesh = (
        extrude_shapely(unary_union(text_polys), FRAME_DEPTH_MM, FRAME_DEPTH_MM + TEXT_HEIGHT_MM)
        if text_polys
        else None
    )
    nfc_plate_text_mesh = (
        extrude_shapely(
            unary_union(plate_polys),
            NFC_FRONT_PLATE_THICK_MM,
            round(NFC_FRONT_PLATE_THICK_MM + TEXT_HEIGHT_MM, 2),
        )
        if plate_polys
        else None
    )
    return frame_text_mesh, nfc_plate_text_mesh


def _water_wave_pattern(water_geom: Any, half_span: float) -> Optional[Any]:
    """Generate clean +45-deg diagonal ripple ribs inside water areas."""
    if water_geom is None or water_geom.is_empty:
        return None
    inner_water = water_geom.buffer(-0.25)
    if inner_water.is_empty:
        return None
    diag = half_span * 1.6
    is_large = half_span >= 80.0
    spacing = 3.6 if is_large else 2.6
    rib_half_w = 0.48 if is_large else 0.38
    lines = []
    x = -diag
    while x <= diag:
        lines.append(LineString([(x, -diag), (x, diag)]))
        x += spacing
    grid = unary_union(lines).buffer(rib_half_w, cap_style="flat")
    grid_rot = shapely_rotate(grid, 45.0, origin=(0.0, 0.0))
    ribs = grid_rot.intersection(inner_water)
    return _clean_poly_geom(ribs, min_area=0.08)


def _park_texture_pattern(
    parks_geom: Any, woods_geom: Any, half_span: float
) -> Optional[Any]:
    """Generate crisp -45-deg architectural botanical hatch ribs inside woods (or parks if no woods)."""
    is_large = half_span >= 80.0
    if woods_geom is not None and not woods_geom.is_empty:
        target = woods_geom.buffer(-0.20)
        spacing = 4.6 if is_large else 3.4
        rib_half_w = 0.40 if is_large else 0.325
    elif parks_geom is not None and not parks_geom.is_empty:
        target = parks_geom.buffer(-0.20)
        spacing = 5.8 if is_large else 4.5
        rib_half_w = 0.35 if is_large else 0.275
    else:
        return None

    if target.is_empty:
        return None

    diag = half_span * 1.6
    lines = []
    x = -diag
    while x <= diag:
        lines.append(LineString([(x, -diag), (x, diag)]))
        x += spacing
    grid = unary_union(lines).buffer(rib_half_w, cap_style="flat")
    grid_rot = shapely_rotate(grid, -45.0, origin=(0.0, 0.0))
    ribs = grid_rot.intersection(target)
    return _clean_poly_geom(ribs, min_area=0.08)


def _heart_polygon_2d(width_mm: float) -> Polygon:
    """Parametric smooth heart curve normalized to width_mm and centered on its inscribed core."""
    ts = np.linspace(0.0, 2.0 * math.pi, 160, endpoint=False)
    xs = 16.0 * np.power(np.sin(ts), 3)
    ys = (
        13.0 * np.cos(ts)
        - 5.0 * np.cos(2.0 * ts)
        - 2.0 * np.cos(3.0 * ts)
        - np.cos(4.0 * ts)
    )
    poly = Polygon(zip(xs.tolist(), ys.tolist()))
    minx, miny, maxx, maxy = poly.bounds
    cur_w = maxx - minx
    scale_f = width_mm / cur_w
    poly = shapely_scale(poly, xfact=scale_f, yfact=scale_f, origin=(0.0, 0.0))
    c = poly.centroid
    # Shift +0.131*width in Y so (0, 0) sits at the heart's maximum inscribed circle center,
    # keeping the Dia 3.08 mm socket bore & Dia 3.50 mm entry chamfer fully enclosed with sturdy
    # printable walls (>= 0.86 mm) and hiding the pedestal across all sizes (10..24 mm).
    poly = shapely_translate(poly, xoff=-c.x, yoff=-c.y + width_mm * 0.131)
    return poly


def _marker_footprint_2d(
    marker_size_mm: float, marker_style: MarkerStyle, hx: float = 0.0, hy: float = 0.0
) -> Polygon:
    """Return 2D marker outer silhouette centered on (hx, hy)."""
    if marker_style == MarkerStyle.PIN_MINIMAL:
        shape = Point(0.0, 0.0).buffer(marker_size_mm * 0.44, quad_segs=36)
    else:
        shape = _heart_polygon_2d(marker_size_mm)
    if abs(hx) > 1e-6 or abs(hy) > 1e-6:
        shape = shapely_translate(shape, xoff=hx, yoff=hy)
    return shape


def _crush_rib_cross_section(hx: float, hy: float) -> Polygon:
    """3-crush-rib peg profile: Dia 2.96 mm core + 3 radial ribs reaching r=1.61 mm (Dia 3.22 mm)."""
    core = Point(hx, hy).buffer(1.48, quad_segs=24)
    ribs = []
    for deg in (0.0, 120.0, 240.0):
        rad = math.radians(deg)
        tx = hx + 1.23 * math.cos(rad)
        ty = hy + 1.23 * math.sin(rad)
        ribs.append(LineString([(hx, hy), (tx, ty)]).buffer(0.38, quad_segs=8))
    return unary_union([core, *ribs])


def _build_marker_pin(marker_size_mm: float, marker_style: MarkerStyle) -> trimesh.Trimesh:
    """Build minimalist marker pin (Z = 0..4.0 mm) with elephant-foot entry chamfer & Dia 3.08 mm bore."""
    base_shape = _marker_footprint_2d(marker_size_mm, marker_style)

    slabs: List[trimesh.Trimesh] = []

    def add_slab(poly: Any, z0: float, z1: float) -> None:
        m = extrude_shapely(poly, z0, z1)
        if m is not None:
            slabs.append(m)

    # Z = 0.0 .. 0.2: bottom entry chamfer (Dia 3.50 mm) against first-layer squish
    add_slab(base_shape.difference(Point(0.0, 0.0).buffer(1.75, quad_segs=24)), 0.0, 0.2)

    # Z = 0.2 .. 2.6: precision Dia 3.08 mm press-fit bore
    add_slab(base_shape.difference(Point(0.0, 0.0).buffer(1.54, quad_segs=24)), 0.2, 2.6)

    # Z = 2.6 .. 3.4: 4 stepped 45-deg layers closing socket ceiling cleanly without supports
    z_cur = 2.6
    for r_hole in (1.22, 0.90, 0.58, 0.26):
        hole_p = Point(0.0, 0.0).buffer(r_hole, quad_segs=18)
        add_slab(base_shape.difference(hole_p), z_cur, round(z_cur + LAYER_H, 2))
        z_cur = round(z_cur + LAYER_H, 2)

    # Z = 3.4 .. 4.0: crisp 3-layer 45-deg edge bevel leaving a flat modern ironable top face
    for idx, ins in enumerate((0.20, 0.40, 0.60)):
        top_p = base_shape.buffer(-ins, join_style="round")
        if top_p.is_empty or top_p.area < 0.8:
            break
        if marker_style == MarkerStyle.PIN_MINIMAL and idx >= 1:
            r_outer_g = max(2.4, marker_size_mm * 0.22)
            r_inner_g = max(1.5, marker_size_mm * 0.14)
            ring = Point(0.0, 0.0).buffer(r_outer_g, quad_segs=28).difference(
                Point(0.0, 0.0).buffer(r_inner_g, quad_segs=24)
            )
            top_p = top_p.difference(ring)
        add_slab(top_p, z_cur, round(z_cur + LAYER_H, 2))
        z_cur = round(z_cur + LAYER_H, 2)

    return trimesh.util.concatenate(slabs)


def _assign_ams_slots(
    parts: List[BuiltPart],
    exclude_marker_from_3mf: bool,
    has_marker: bool,
) -> Tuple[int, str]:
    """Assign AMS Lite slots strictly in 1..4 per plate with zero same-plate slot collisions."""
    printable_parts = [
        p for p in parts if not (exclude_marker_from_3mf and p.assembly == "heart")
    ]
    active_colors: Set[FilamentColor] = {p.filament_color for p in printable_parts}
    unique_spools = len(active_colors)

    priority_order = [
        FilamentColor.BLACK,
        FilamentColor.WHITE,
        FilamentColor.BLUE,
        FilamentColor.EMERALD,
        FilamentColor.RED,
        FilamentColor.BROWN,
    ]

    if unique_spools <= 4:
        color_to_slot: Dict[FilamentColor, int] = {}
        used_slots: Set[int] = set()
        for col in priority_order:
            if col in active_colors:
                pref = _BASE_PREFERRED_SLOT[col]
                if pref not in used_slots:
                    color_to_slot[col] = pref
                    used_slots.add(pref)
        free_slots = [s for s in (1, 2, 3, 4) if s not in used_slots]
        for col in priority_order:
            if col in active_colors and col not in color_to_slot:
                slot = free_slots.pop(0)
                color_to_slot[col] = slot
                used_slots.add(slot)

        for p in parts:
            if p.filament_color in color_to_slot:
                p.extruder_slot = color_to_slot[p.filament_color]
            else:
                p.extruder_slot = _BASE_PREFERRED_SLOT[p.filament_color]

        if exclude_marker_from_3mf and has_marker:
            ams_note = (
                f"AMS Lite ({unique_spools} цв.): помещается в 4 слота без перестановки катушек "
                "(метка исключена из .3MF)"
            )
        else:
            ams_note = (
                f"AMS Lite ({unique_spools} цв.): помещается в 4 слота без перестановки катушек"
            )
        return unique_spools, ams_note

    # 5 or 6 colors total: allocate per-plate so EVERY individual plate uses strictly slots 1..4
    # with zero same-plate color conflicts.
    map_parts = [p for p in printable_parts if p.assembly == "map"]
    frame_parts = [p for p in printable_parts if p.assembly in ("frame", "backplate", "nfc_plate")]
    heart_parts = [p for p in printable_parts if p.assembly == "heart"]

    # 1) Map plate colors (at most 4: BLACK, WHITE, BLUE, EMERALD)
    map_slot_by_color: Dict[FilamentColor, int] = {}
    used_map_slots: Set[int] = set()
    map_colors = {p.filament_color for p in map_parts}
    for col in priority_order:
        if col in map_colors:
            pref = _BASE_PREFERRED_SLOT[col]
            if pref not in used_map_slots:
                map_slot_by_color[col] = pref
                used_map_slots.add(pref)
    free_map = [s for s in (1, 2, 3, 4) if s not in used_map_slots]
    for col in priority_order:
        if col in map_colors and col not in map_slot_by_color:
            s = free_map.pop(0)
            map_slot_by_color[col] = s
            used_map_slots.add(s)
    for p in map_parts:
        p.extruder_slot = map_slot_by_color[p.filament_color]

    # 2) Frame + Backplate colors (at most 2: frame_color, text_color)
    frame_slot_by_color: Dict[FilamentColor, int] = {}
    used_frame_slots: Set[int] = set()
    frame_colors_ordered: List[FilamentColor] = []
    for p in frame_parts:
        if p.filament_color not in frame_colors_ordered:
            frame_colors_ordered.append(p.filament_color)

    # First reuse map slots where possible so fewer swaps are needed
    for col in frame_colors_ordered:
        if col in map_slot_by_color and map_slot_by_color[col] not in used_frame_slots:
            frame_slot_by_color[col] = map_slot_by_color[col]
            used_frame_slots.add(frame_slot_by_color[col])
    # Assign remaining frame colors to slots not yet used on the frame plate
    for col in frame_colors_ordered:
        if col not in frame_slot_by_color:
            pref = _BASE_PREFERRED_SLOT[col]
            if pref not in used_frame_slots:
                chosen = pref
            else:
                unused_globally = [
                    s for s in (4, 3, 1, 2) if s not in used_frame_slots and s not in used_map_slots
                ]
                unused_frame = [s for s in (4, 3, 1, 2) if s not in used_frame_slots]
                chosen = unused_globally[0] if unused_globally else unused_frame[0]
            frame_slot_by_color[col] = chosen
            used_frame_slots.add(chosen)
    for p in frame_parts:
        p.extruder_slot = frame_slot_by_color[p.filament_color]

    # 3) Marker pin plate (1 color)
    for p in parts:
        if p.assembly == "heart":
            if p.filament_color in map_slot_by_color:
                p.extruder_slot = map_slot_by_color[p.filament_color]
            elif p.filament_color in frame_slot_by_color:
                p.extruder_slot = frame_slot_by_color[p.filament_color]
            else:
                p.extruder_slot = _BASE_PREFERRED_SLOT[p.filament_color]

    # Build concise Russian swap hint for AMS Lite (4 slots)
    swaps_hint_parts: List[str] = []
    for col, slot in frame_slot_by_color.items():
        if col not in map_slot_by_color:
            swaps_hint_parts.append(f"слот {slot} ({FILAMENT_META[col][0]})")
    if heart_parts:
        hc = heart_parts[0].filament_color
        if hc not in map_slot_by_color and hc not in frame_slot_by_color:
            swaps_hint_parts.append(f"слот {heart_parts[0].extruder_slot} ({FILAMENT_META[hc][0]})")

    marker_color_exclusive = bool(
        heart_parts
        and heart_parts[0].filament_color not in map_slot_by_color
        and heart_parts[0].filament_color not in frame_slot_by_color
    )
    if has_marker and not exclude_marker_from_3mf and unique_spools == 5 and marker_color_exclusive:
        ams_note = (
            f"AMS Lite ({unique_spools} цв.): печатайте пластинами из .ZIP "
            "(либо скройте метку из .3MF, чтобы уложиться в 4 слота)"
        )
    else:
        detail = ", ".join(swaps_hint_parts) if swaps_hint_parts else "между пластинами"
        ams_note = (
            f"AMS Lite ({unique_spools} цв.): печатайте отдельными пластинами из .ZIP "
            f"(перестановка катушки: {detail})"
        )
    return unique_spools, ams_note


def build_all_meshes(req: GenerateRequest, map_2d: ProcessedMap2D) -> BuildBundle:
    """Construct all printable watertight meshes, preview offsets, AMS slots, and print estimates."""
    nfc_under_heart = bool(req.nfc_enabled and req.nfc_placement == NfcPlacement.UNDER_HEART)
    nfc_front = bool(req.nfc_enabled and req.nfc_placement == NfcPlacement.FRONT)
    nfc_back = bool(req.nfc_enabled and req.nfc_placement == NfcPlacement.BACK)

    pocket_stop_z = NFC_UNDER_HEART_POCKET_STOP_Z_MM if nfc_under_heart else POCKET_STOP_Z_MM

    if req.map_mode == MapMode.PARKS_BLUE_WATER:
        z_shift = 1.20 if nfc_under_heart else 0.0
        flange_thickness = round(2.8 + z_shift, 2)
        relief_base_z = flange_thickness
        map_swaps = 3
    elif req.map_mode in (MapMode.BLUE_RIVERS, MapMode.EMERALD_RIVERS, MapMode.EMERALD_PARKS):
        z_shift = 1.20 if nfc_under_heart else 0.0
        flange_thickness = round(2.2 + z_shift, 2)
        relief_base_z = flange_thickness
        map_swaps = 2
    else:
        z_shift = 1.00 if nfc_under_heart else 0.0
        flange_thickness = round(2.0 + z_shift, 2)
        relief_base_z = flange_thickness
        map_swaps = 1

    map_tile_mm = req.map_window_mm + FLANGE_WIDTH_MM * 2.0
    backplate_mm = _backplate_width_mm(req.map_window_mm)
    _, _, bottom_b, w_out, h_out, cy_frame = _frame_dims(
        req.map_window_mm,
        req.frame_style,
        nfc_front=nfc_front,
        nfc_diameter_mm=req.nfc_diameter_mm,
    )
    if nfc_front:
        nfc_front_yc_raw, _, nfc_plate_h_mm, _ = _nfc_front_podium_metrics(
            req.map_window_mm, bottom_b, req.nfc_diameter_mm
        )
        nfc_front_yc_mm = round(nfc_front_yc_raw, 2)
    else:
        nfc_front_yc_mm = 0.0
        nfc_plate_h_mm = 0.0

    r_pocket = (req.nfc_diameter_mm + NFC_XY_CLEARANCE_MM) * 0.5
    nfc_cx = 0.0
    nfc_cy = 0.0
    if nfc_under_heart:
        target_hx, target_hy = map_2d.heart_xy_mm if map_2d.heart_xy_mm is not None else (0.0, 0.0)
        max_off = max(0.0, map_tile_mm * 0.5 - r_pocket - 2.4)
        nfc_cx = round(max(-max_off, min(max_off, float(target_hx))), 3)
        nfc_cy = round(max(-max_off, min(max_off, float(target_hy))), 3)

    parts: List[BuiltPart] = []

    def add_part(
        name: str,
        display_name: str,
        mesh: trimesh.Trimesh,
        fcolor: FilamentColor,
        assembly: str,
        infill_factor: float,
        preview_offset: Tuple[float, float, float],
    ) -> None:
        fname, fhex = FILAMENT_META[fcolor]
        parts.append(
            BuiltPart(
                name=name,
                display_name=display_name,
                mesh=mesh,
                color_hex=fhex,
                filament_name=fname,
                filament_color=fcolor,
                extruder_slot=_BASE_PREFERRED_SLOT[fcolor],
                assembly=assembly,
                infill_density_factor=infill_factor,
                preview_offset=preview_offset,
            )
        )

    # 1. Shadowbox Frame Body
    frame_mesh = _build_frame_body(
        req.map_window_mm,
        req.frame_style,
        nfc_front=nfc_front,
        nfc_diameter_mm=req.nfc_diameter_mm,
        pocket_stop_z=pocket_stop_z,
    )
    add_part(
        name="Frame_Body",
        display_name="Рамка-короб",
        mesh=frame_mesh,
        fcolor=req.frame_color,
        assembly="frame",
        infill_factor=0.34,
        preview_offset=(0.0, 0.0, 0.0),
    )

    # 2. Frame Text & Optional Front NFC Podium Nameplate
    text_mesh, nfc_plate_text_mesh = _build_frame_text(
        req, req.map_window_mm, nfc_front=nfc_front
    )
    if text_mesh is not None:
        add_part(
            name="Frame_Text",
            display_name="Надпись на рамке",
            mesh=text_mesh,
            fcolor=req.text_color,
            assembly="frame",
            infill_factor=0.95,
            preview_offset=(0.0, 0.0, 0.0),
        )

    if nfc_front:
        nfc_plate_mesh = _build_nfc_front_plate(
            req.map_window_mm, bottom_b, req.nfc_diameter_mm
        )
        add_part(
            name="Frame_NFC_Plate",
            display_name="Плашка NFC (лицевая)",
            mesh=nfc_plate_mesh,
            fcolor=req.frame_color,
            assembly="nfc_plate",
            infill_factor=0.95,
            preview_offset=(0.0, 0.0, NFC_FRONT_RABBET_Z0_MM),
        )
        if nfc_plate_text_mesh is not None:
            add_part(
                name="Frame_NFC_Text",
                display_name="Надпись и значок NFC",
                mesh=nfc_plate_text_mesh,
                fcolor=req.text_color,
                assembly="nfc_plate",
                infill_factor=0.95,
                preview_offset=(0.0, 0.0, NFC_FRONT_RABBET_Z0_MM),
            )

    # 3. Flush Rear Frame Backplate
    if req.include_backplate:
        bp_mesh = _build_frame_backplate(
            req.map_window_mm,
            flange_thickness,
            nfc_enabled=nfc_back,
            nfc_diameter_mm=req.nfc_diameter_mm,
            nfc_icon_mark=req.nfc_icon_mark,
            pocket_stop_z=pocket_stop_z,
        )
        add_part(
            name="Frame_Backplate",
            display_name="Задняя крышка",
            mesh=bp_mesh,
            fcolor=req.frame_color,
            assembly="backplate",
            infill_factor=0.85,
            preview_offset=(0.0, 0.0, 0.0),
        )

    # 4. Precompute Relief Footprints BEFORE building Map Base / Masks
    ped_poly = None
    marker_clearance_poly = None
    if map_2d.heart_xy_mm is not None:
        hx, hy = map_2d.heart_xy_mm
        ped_r = min(MARKER_PEDESTAL_RADIUS_MM, max(1.85, req.heart_size_mm * 0.21))
        ped_poly = Point(hx, hy).buffer(ped_r, quad_segs=24)
        marker_fp = _marker_footprint_2d(req.heart_size_mm, req.marker_style, hx=hx, hy=hy)
        marker_clearance_poly = unary_union(
            [
                marker_fp.buffer(MARKER_FOOTPRINT_XY_CLEARANCE_MM, quad_segs=16),
                ped_poly.buffer(0.50, quad_segs=16),
            ]
        )

    buildings_union = (
        unary_union([poly for poly, _ in map_2d.buildings])
        if map_2d.buildings
        else None
    )
    road_parts = [g for g in (map_2d.roads, map_2d.bridges) if g is not None]
    roads_all_raw = unary_union(road_parts) if road_parts else None

    relief_footprints = [
        g for g in (roads_all_raw, buildings_union, ped_poly) if g is not None and not g.is_empty
    ]

    # Hidden dark supports under white alleys/buildings/pedestal sitting inside parks
    park_supports = None
    if map_2d.parks is not None and relief_footprints:
        ps_raw = unary_union(relief_footprints).buffer(-0.04).intersection(map_2d.parks)
        park_supports = _clean_poly_geom(ps_raw, min_area=0.05, simplify_tol=0.05)

    # Bridge decks & marker pedestal support over water so nothing prints floating in air
    water_supports_list: List[Any] = []
    if map_2d.bridges is not None and map_2d.water is not None:
        bd = _clean_poly_geom(
            map_2d.bridges.buffer(0.22).intersection(map_2d.water),
            min_area=0.05,
            simplify_tol=0.05,
        )
        if bd is not None:
            water_supports_list.append(bd)
    if ped_poly is not None and map_2d.water is not None:
        pw = _clean_poly_geom(
            ped_poly.buffer(-0.04).intersection(map_2d.water),
            min_area=0.05,
            simplify_tol=0.05,
        )
        if pw is not None:
            water_supports_list.append(pw)
    bridge_deck = unary_union(water_supports_list) if water_supports_list else None

    tile_poly = _rounded_rect(map_tile_mm, map_tile_mm, 0.6)
    half_win = req.map_window_mm * 0.5
    water_ribs = _water_wave_pattern(map_2d.water, half_win)
    if water_ribs is not None and bridge_deck is not None:
        water_ribs = _clean_poly_geom(
            water_ribs.difference(bridge_deck), min_area=0.06, simplify_tol=0.04
        )

    park_ribs = _park_texture_pattern(map_2d.parks, map_2d.woods, half_win)
    if park_ribs is not None and park_supports is not None:
        park_ribs = _clean_poly_geom(
            park_ribs.difference(park_supports), min_area=0.06, simplify_tol=0.04
        )

    map_preview_z = round(pocket_stop_z - flange_thickness, 2)

    def _make_base_plate(z_top: float) -> List[trimesh.Trimesh]:
        if nfc_under_heart:
            return _extrude_beveled_plate_with_nfc_cavity(
                tile_poly, z_top, nfc_cx, nfc_cy, r_pocket
            )
        return _extrude_beveled_plate(tile_poly, z_top)

    # 5. Map Tile Base / Land Mask per MapMode (ZERO same-layer color mixing!)
    if req.map_mode in (MapMode.BLUE_RIVERS, MapMode.EMERALD_RIVERS):
        water_color = (
            FilamentColor.BLUE if req.map_mode == MapMode.BLUE_RIVERS else FilamentColor.EMERALD
        )
        water_label = (
            "Подложка воды (Голубой)"
            if req.map_mode == MapMode.BLUE_RIVERS
            else "Подложка воды (Изумруд)"
        )
        land_outer = (
            _clean_poly_geom(tile_poly.difference(map_2d.water), min_area=0.05, simplify_tol=0.04)
            if map_2d.water is not None
            else tile_poly
        )

        # 0.0..(1.0+z_shift) beveled plate + (1.0+z_shift)..(1.4+z_shift) (land backing + bridge backing + water wave ribs)
        z_b1 = round(1.0 + z_shift, 2)
        z_b2 = round(1.4 + z_shift, 2)
        z_b3 = round(2.2 + z_shift, 2)
        wb_slabs: List[trimesh.Trimesh] = _make_base_plate(z_b1)
        for geom_part in (land_outer, bridge_deck, water_ribs):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_b1, z_b2)
                if m_part is not None:
                    wb_slabs.append(m_part)
        wb_mesh = trimesh.util.concatenate(wb_slabs)
        add_part(
            name="Map_Water_Base",
            display_name=water_label,
            mesh=wb_mesh,
            fcolor=water_color,
            assembly="map",
            infill_factor=0.88,
            preview_offset=(0.0, 0.0, map_preview_z),
        )

        # (1.4+z_shift)..(2.2+z_shift) Black Land Mask (land + bridge decks)
        lm_slabs: List[trimesh.Trimesh] = []
        for geom_part in (land_outer, bridge_deck):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_b2, z_b3)
                if m_part is not None:
                    lm_slabs.append(m_part)
        if lm_slabs:
            lm_mesh = trimesh.util.concatenate(lm_slabs)
            add_part(
                name="Map_Land_Mask",
                display_name="Суша и мосты (Чёрный)",
                mesh=lm_mesh,
                fcolor=FilamentColor.BLACK,
                assembly="map",
                infill_factor=0.92,
                preview_offset=(0.0, 0.0, map_preview_z),
            )

    elif req.map_mode == MapMode.EMERALD_PARKS:
        urban_outer = (
            _clean_poly_geom(tile_poly.difference(map_2d.parks), min_area=0.05, simplify_tol=0.04)
            if map_2d.parks is not None
            else tile_poly
        )

        # 0.0..(1.0+z_shift) beveled plate + (1.0+z_shift)..(1.4+z_shift) (urban backing + park_supports backing + botanical ribs)
        z_p1 = round(1.0 + z_shift, 2)
        z_p2 = round(1.4 + z_shift, 2)
        z_p3 = round(1.8 + z_shift, 2)
        z_p4 = round(2.0 + z_shift, 2)
        z_p5 = round(2.2 + z_shift, 2)
        pb_slabs: List[trimesh.Trimesh] = _make_base_plate(z_p1)
        for geom_part in (urban_outer, park_supports, park_ribs):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_p1, z_p2)
                if m_part is not None:
                    pb_slabs.append(m_part)
        pb_mesh = trimesh.util.concatenate(pb_slabs)
        add_part(
            name="Map_Park_Base",
            display_name="Подложка парков (Изумруд)",
            mesh=pb_mesh,
            fcolor=FilamentColor.EMERALD,
            assembly="map",
            infill_factor=0.88,
            preview_offset=(0.0, 0.0, map_preview_z),
        )

        # (1.4+z_shift)..(2.2+z_shift) Black urban ground + park_supports + recessed dark water / waves
        lm_slabs = []
        if map_2d.water is not None:
            urban_dry_clean = (
                _clean_poly_geom(
                    urban_outer.difference(map_2d.water), min_area=0.05, simplify_tol=0.04
                )
                if urban_outer is not None
                else None
            )
            for geom_part in (urban_dry_clean, park_supports, bridge_deck):
                if geom_part is not None:
                    m_part = extrude_shapely(geom_part, z_p2, z_p5)
                    if m_part is not None:
                        lm_slabs.append(m_part)

            water_net = (
                map_2d.water.difference(bridge_deck) if bridge_deck is not None else map_2d.water
            )
            water_net_clean = _clean_poly_geom(water_net, min_area=0.05, simplify_tol=0.04)
            if water_net_clean is not None:
                m_wn = extrude_shapely(water_net_clean, z_p2, z_p3)
                if m_wn is not None:
                    lm_slabs.append(m_wn)
            if water_ribs is not None:
                m_wr = extrude_shapely(water_ribs, z_p3, z_p4)
                if m_wr is not None:
                    lm_slabs.append(m_wr)
        else:
            for geom_part in (urban_outer, park_supports):
                if geom_part is not None:
                    m_part = extrude_shapely(geom_part, z_p2, z_p5)
                    if m_part is not None:
                        lm_slabs.append(m_part)

        if lm_slabs:
            lm_mesh = trimesh.util.concatenate(lm_slabs)
            add_part(
                name="Map_Land_Mask",
                display_name="Город и водоёмы (Чёрный)",
                mesh=lm_mesh,
                fcolor=FilamentColor.BLACK,
                assembly="map",
                infill_factor=0.92,
                preview_offset=(0.0, 0.0, map_preview_z),
            )

    elif req.map_mode == MapMode.PARKS_BLUE_WATER:
        # 4-Color Combo (Blue -> Emerald -> Black -> White), strictly 3 height-based AMS swaps!
        land_outer = (
            _clean_poly_geom(tile_poly.difference(map_2d.water), min_area=0.05, simplify_tol=0.04)
            if map_2d.water is not None
            else tile_poly
        )
        urban_raw = land_outer
        if map_2d.parks is not None and urban_raw is not None:
            urban_raw = urban_raw.difference(map_2d.parks)
        urban_outer = _clean_poly_geom(urban_raw, min_area=0.05, simplify_tol=0.04)

        z_c1 = round(1.0 + z_shift, 2)
        z_c2 = round(1.4 + z_shift, 2)
        z_c3 = round(1.8 + z_shift, 2)
        z_c4 = round(2.0 + z_shift, 2)
        z_c5 = round(2.8 + z_shift, 2)

        # Band 1: Z = 0.0 .. (1.4+z_shift) (100% BLUE)
        wb_slabs = _make_base_plate(z_c1)
        for geom_part in (land_outer, bridge_deck, water_ribs):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_c1, z_c2)
                if m_part is not None:
                    wb_slabs.append(m_part)
        wb_mesh = trimesh.util.concatenate(wb_slabs)
        add_part(
            name="Map_Water_Base",
            display_name="Подложка воды (Голубой)",
            mesh=wb_mesh,
            fcolor=FilamentColor.BLUE,
            assembly="map",
            infill_factor=0.88,
            preview_offset=(0.0, 0.0, map_preview_z),
        )

        # Band 2: Z = (1.4+z_shift) .. (2.0+z_shift) (100% EMERALD)
        pm_slabs: List[trimesh.Trimesh] = []
        for geom_part in (land_outer, bridge_deck):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_c2, z_c3)
                if m_part is not None:
                    pm_slabs.append(m_part)
        for geom_part in (urban_outer, park_supports, bridge_deck, park_ribs):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_c3, z_c4)
                if m_part is not None:
                    pm_slabs.append(m_part)
        if pm_slabs:
            pm_mesh = trimesh.util.concatenate(pm_slabs)
            add_part(
                name="Map_Park_Mask",
                display_name="Парки и зелень (Изумруд)",
                mesh=pm_mesh,
                fcolor=FilamentColor.EMERALD,
                assembly="map",
                infill_factor=0.90,
                preview_offset=(0.0, 0.0, map_preview_z),
            )

        # Band 3: Z = (2.0+z_shift) .. (2.8+z_shift) (100% BLACK)
        lm_slabs = []
        for geom_part in (urban_outer, park_supports, bridge_deck):
            if geom_part is not None:
                m_part = extrude_shapely(geom_part, z_c4, z_c5)
                if m_part is not None:
                    lm_slabs.append(m_part)
        if lm_slabs:
            lm_mesh = trimesh.util.concatenate(lm_slabs)
            add_part(
                name="Map_Land_Mask",
                display_name="Суша и мосты (Чёрный)",
                mesh=lm_mesh,
                fcolor=FilamentColor.BLACK,
                assembly="map",
                infill_factor=0.92,
                preview_offset=(0.0, 0.0, map_preview_z),
            )

    else:
        # CLASSIC_BW: 2-color Map Base (Black) with recessed water waves + recessed textured parks
        # All Z heights strictly quantized to 0.20 mm print layers.
        base_slabs: List[trimesh.Trimesh] = []
        z_bw1 = round(1.2 + z_shift, 2)
        z_bw_pk = round(1.4 + z_shift, 2)
        z_bw_wr = round(1.6 + z_shift, 2)
        z_bw_pr = round(1.6 + z_shift, 2)
        z_bw_top = round(2.0 + z_shift, 2)
        if map_2d.water is not None or map_2d.parks is not None:
            base_slabs.extend(_make_base_plate(z_bw1))
            urban_land = tile_poly
            if map_2d.water is not None:
                urban_land = urban_land.difference(map_2d.water)
            if map_2d.parks is not None:
                urban_land = urban_land.difference(map_2d.parks)
            urban_clean = _clean_poly_geom(urban_land, min_area=0.05, simplify_tol=0.04)
            for geom_part in (urban_clean, bridge_deck, park_supports):
                if geom_part is not None:
                    m_part = extrude_shapely(geom_part, z_bw1, z_bw_top)
                    if m_part is not None:
                        base_slabs.append(m_part)

            if water_ribs is not None:
                m_ribs = extrude_shapely(water_ribs, z_bw1, z_bw_wr)
                if m_ribs is not None:
                    base_slabs.append(m_ribs)

            if map_2d.parks is not None:
                parks_net = (
                    map_2d.parks.difference(park_supports)
                    if park_supports is not None
                    else map_2d.parks
                )
                parks_net_clean = _clean_poly_geom(parks_net, min_area=0.05, simplify_tol=0.04)
                if parks_net_clean is not None:
                    m_pk = extrude_shapely(parks_net_clean, z_bw1, z_bw_pk)
                    if m_pk is not None:
                        base_slabs.append(m_pk)
                if park_ribs is not None:
                    m_pr = extrude_shapely(park_ribs, z_bw_pk, z_bw_pr)
                    if m_pr is not None:
                        base_slabs.append(m_pr)
        else:
            base_slabs.extend(_make_base_plate(z_bw_top))

        base_mesh = trimesh.util.concatenate(base_slabs)
        add_part(
            name="Map_Base",
            display_name="Подложка карты",
            mesh=base_mesh,
            fcolor=FilamentColor.BLACK,
            assembly="map",
            infill_factor=0.88,
            preview_offset=(0.0, 0.0, map_preview_z),
        )

    # 6. Map Relief (White: Buildings + Roads/Alleys + Marker Pedestal & Crush-Rib Peg)
    relief_meshes: List[trimesh.Trimesh] = []
    occupied_union = None
    pedestal_top_z = round(relief_base_z + MARKER_PEDESTAL_MIN_H_MM, 2)
    peg_mesh: Optional[trimesh.Trimesh] = None

    if map_2d.heart_xy_mm is not None and ped_poly is not None:
        hx, hy = map_2d.heart_xy_mm
        check_zone = marker_clearance_poly if marker_clearance_poly is not None else ped_poly
        max_under_h = MARKER_PEDESTAL_MIN_H_MM
        for b_poly, b_h in map_2d.buildings:
            if b_poly.intersects(check_zone):
                max_under_h = max(max_under_h, b_h + MARKER_ROOF_CLEARANCE_MM)
        # Quantize upward to 0.20 mm layer step; NEVER clamp below any building under the marker!
        max_under_h = round(math.ceil((max_under_h - 1e-6) / LAYER_H) * LAYER_H, 2)
        pedestal_top_z = round(relief_base_z + max_under_h, 2)
        m_ped = extrude_shapely(ped_poly, relief_base_z, pedestal_top_z)
        if m_ped is not None:
            relief_meshes.append(m_ped)
            occupied_union = ped_poly

        # Crush-rib peg rising 2.8 mm above pedestal_top_z
        peg_slabs = []
        rib_prof = _crush_rib_cross_section(hx, hy)
        p1 = extrude_shapely(rib_prof, pedestal_top_z, pedestal_top_z + 2.2)
        p2 = extrude_shapely(
            Point(hx, hy).buffer(1.42, quad_segs=18), pedestal_top_z + 2.2, pedestal_top_z + 2.4
        )
        p3 = extrude_shapely(
            Point(hx, hy).buffer(1.26, quad_segs=16), pedestal_top_z + 2.4, pedestal_top_z + 2.6
        )
        p4 = extrude_shapely(
            Point(hx, hy).buffer(1.08, quad_segs=16), pedestal_top_z + 2.6, pedestal_top_z + 2.8
        )
        for p in (p1, p2, p3, p4):
            if p is not None:
                peg_slabs.append(p)
        if peg_slabs:
            peg_mesh = trimesh.util.concatenate(peg_slabs)

    # Group buildings by quantized relief height (descending)
    buckets: Dict[float, List[Any]] = {}
    for poly, h_mm in map_2d.buildings:
        top_z = round(relief_base_z + h_mm, 2)
        buckets.setdefault(top_z, []).append(poly)

    for top_z in sorted(buckets.keys(), reverse=True):
        grp = unary_union(buckets[top_z])
        if occupied_union is not None:
            grp = grp.difference(occupied_union)
        if grp.is_empty:
            continue
        m_b = extrude_shapely(grp, relief_base_z, top_z)
        if m_b is not None:
            relief_meshes.append(m_b)
            occupied_union = grp if occupied_union is None else unary_union([occupied_union, grp])

    # Roads, Alleys & Bridges at relief_base_z .. relief_base_z + 0.80 mm (4 crisp white layers)
    if roads_all_raw is not None:
        roads_net = (
            roads_all_raw.difference(occupied_union) if occupied_union is not None else roads_all_raw
        )
        if not roads_net.is_empty:
            m_r = extrude_shapely(roads_net, relief_base_z, round(relief_base_z + 0.80, 2))
            if m_r is not None:
                relief_meshes.append(m_r)

    if peg_mesh is not None:
        relief_meshes.append(peg_mesh)

    if relief_meshes:
        relief_mesh = trimesh.util.concatenate(relief_meshes)
        add_part(
            name="Map_Relief",
            display_name="Улицы и здания (Белый)",
            mesh=relief_mesh,
            fcolor=FilamentColor.WHITE,
            assembly="map",
            infill_factor=0.68,
            preview_offset=(0.0, 0.0, map_preview_z),
        )

    # 7. Marker Pin (Heart or Minimal Pin)
    has_marker = map_2d.heart_xy_mm is not None
    if has_marker and map_2d.heart_xy_mm is not None:
        hx, hy = map_2d.heart_xy_mm
        heart_mesh = _build_marker_pin(req.heart_size_mm, req.marker_style)
        marker_label = (
            "Метка-пин" if req.marker_style == MarkerStyle.PIN_MINIMAL else "Сердечко-пин"
        )
        add_part(
            name="Heart_Pin",
            display_name=marker_label,
            mesh=heart_mesh,
            fcolor=req.marker_color,
            assembly="heart",
            infill_factor=0.85,
            preview_offset=(hx, hy, round(map_preview_z + pedestal_top_z, 2)),
        )

    # 8. Smart AMS Lite 4-slot assignment (strictly 1..4)
    unique_spools_count, ams_note = _assign_ams_slots(
        parts,
        exclude_marker_from_3mf=req.exclude_marker_from_3mf,
        has_marker=has_marker,
    )

    # 9. Realistic filament weight & Bambu A1 print-time estimates (PLA 1.24 g/cm3)
    total_weight_g = 0.0
    summaries: List[PartSummary] = []
    for part in parts:
        vol_cm3 = abs(float(part.mesh.volume)) / 1000.0
        w_g = round(vol_cm3 * 1.24 * part.infill_density_factor, 1)
        total_weight_g += w_g
        summaries.append(
            PartSummary(
                name=part.name,
                display_name=part.display_name,
                color_hex=part.color_hex,
                filament_name=part.filament_name,
                extruder_slot=part.extruder_slot,
                weight_g=w_g,
                faces=int(len(part.mesh.faces)),
            )
        )

    frame_swaps = 1 if (text_mesh is not None and req.text_color != req.frame_color) else 0
    plate_swaps = (
        1 if (nfc_plate_text_mesh is not None and req.text_color != req.frame_color) else 0
    )
    actual_map_parts = [p for p in parts if p.assembly == "map"]
    actual_map_swaps = max(0, len(actual_map_parts) - 1)
    ams_swaps = frame_swaps + plate_swaps + actual_map_swaps
    purge_g = round(ams_swaps * 0.55, 1)
    total_weight_g = round(total_weight_g + purge_g, 1)
    estimated_time_min = int(round(total_weight_g * 1.15 + 15 + ams_swaps * 2))
    fits_a1_bed = (w_out <= 250.0) and (h_out <= 250.0)

    if nfc_under_heart:
        nfc_ghost_z_mm = round(map_preview_z + 0.875, 3)
        nfc_pause_layer: Optional[int] = NFC_UNDER_HEART_PAUSE_LAYER
        nfc_pause_z_mm: Optional[float] = NFC_UNDER_HEART_CAVITY_TOP_Z_MM
        nfc_slice_preview_z_mm: Optional[float] = round(map_preview_z + 1.15, 2)
    elif nfc_front:
        nfc_ghost_z_mm = 16.275
        nfc_pause_layer = None
        nfc_pause_z_mm = None
        nfc_slice_preview_z_mm = None
    elif nfc_back:
        nfc_ghost_z_mm = 0.875
        nfc_pause_layer = None
        nfc_pause_z_mm = None
        nfc_slice_preview_z_mm = None
    else:
        nfc_ghost_z_mm = 0.0
        nfc_pause_layer = None
        nfc_pause_z_mm = None
        nfc_slice_preview_z_mm = None

    return BuildBundle(
        parts=parts,
        frame_outer_width_mm=round(w_out, 2),
        frame_outer_height_mm=round(h_out, 2),
        frame_depth_mm=FRAME_DEPTH_MM,
        frame_cy_mm=round(cy_frame, 2),
        map_tile_mm=round(map_tile_mm, 2),
        backplate_mm=backplate_mm,
        ams_swaps=ams_swaps,
        unique_spools_count=unique_spools_count,
        ams_note=ams_note,
        estimated_weight_g=total_weight_g,
        estimated_time_min=estimated_time_min,
        fits_a1_bed=fits_a1_bed,
        part_summaries=summaries,
        nfc_enabled=req.nfc_enabled,
        nfc_placement=req.nfc_placement.value,
        nfc_diameter_mm=req.nfc_diameter_mm,
        nfc_icon_mark=req.nfc_icon_mark,
        nfc_front_yc_mm=nfc_front_yc_mm,
        nfc_plate_h_mm=nfc_plate_h_mm,
        nfc_cx_mm=nfc_cx,
        nfc_cy_mm=nfc_cy,
        nfc_ghost_z_mm=nfc_ghost_z_mm,
        nfc_pause_layer=nfc_pause_layer,
        nfc_pause_z_mm=nfc_pause_z_mm,
        nfc_slice_preview_z_mm=nfc_slice_preview_z_mm,
    )
