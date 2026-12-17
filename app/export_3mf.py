"""Exporters for Bambu Studio .3mf (multi-color component assemblies), .zip STL/plate pack, and .glb preview (v4)."""

from __future__ import annotations

import io
import zipfile
from typing import Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape

import trimesh

from .mesh_builder import BuildBundle, BuiltPart
from .models import MAX_FRAME_THRESHOLD_MM, GenerateRequest, MapMode, NfcPlacement

_MAP_MODE_LABELS = {
    MapMode.CLASSIC_BW: "Классика Ч/Б",
    MapMode.BLUE_RIVERS: "Голубая вода",
    MapMode.EMERALD_RIVERS: "Изумрудная вода",
    MapMode.EMERALD_PARKS: "Изумрудные парки",
    MapMode.PARKS_BLUE_WATER: "Парки + Голубая вода",
}


def _hex_to_rgba_list(hex_str: str) -> List[int]:
    h = hex_str.lstrip("#")
    return [int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255]


def _hex_to_3mf_color(hex_str: str) -> str:
    h = hex_str.lstrip("#").upper()
    return f"#{h}FF"


def _xml_attr(val: str) -> str:
    return escape(val, entities={'"': "&quot;"})


def build_preview_glb_bytes(bundle: BuildBundle) -> bytes:
    """Build binary GLB with realistic filament PBR colors in assembled Shadowbox pose for Three.js."""
    scene = trimesh.Scene()
    for part in bundle.parts:
        m = part.mesh.copy()
        ox, oy, oz = part.preview_offset
        if abs(ox) > 1e-6 or abs(oy) > 1e-6 or abs(oz) > 1e-6:
            m.apply_translation([ox, oy, oz])
        rgba = _hex_to_rgba_list(part.color_hex)
        low_hex = part.color_hex.lower()
        if low_hex in ("#18181b", "#1e1f22"):
            rough = 0.62
        elif low_hex == "#2b9ed8":
            rough = 0.36
        else:
            rough = 0.42
        mat = trimesh.visual.material.PBRMaterial(
            name=part.name,
            baseColorFactor=rgba,
            roughnessFactor=rough,
            metallicFactor=0.04,
        )
        m.visual = trimesh.visual.TextureVisuals(material=mat)
        scene.add_geometry(m, node_name=part.name, geom_name=part.name)

    if bundle.nfc_enabled:
        ghost_mesh = trimesh.creation.cylinder(
            radius=bundle.nfc_diameter_mm * 0.5,
            height=0.45,
            sections=48,
        )
        if bundle.nfc_placement == "under_heart":
            ghost_mesh.apply_translation(
                [bundle.nfc_cx_mm, bundle.nfc_cy_mm, bundle.nfc_ghost_z_mm]
            )
        elif bundle.nfc_placement == "front":
            ghost_mesh.apply_translation([0.0, bundle.nfc_front_yc_mm, 16.275])
        else:
            ghost_mesh.apply_translation([0.0, 0.0, 0.875])
        ghost_mat = trimesh.visual.material.PBRMaterial(
            name="NFC_Ghost",
            baseColorFactor=[0, 174, 66, 170],
            roughnessFactor=0.30,
            metallicFactor=0.15,
            alphaMode="BLEND",
        )
        ghost_mesh.visual = trimesh.visual.TextureVisuals(material=ghost_mat)
        scene.add_geometry(ghost_mesh, node_name="NFC_Ghost", geom_name="NFC_Ghost")

    data = scene.export(file_type="glb")
    return data if isinstance(data, bytes) else bytes(data)


def _compute_plate_transforms(
    bundle: BuildBundle,
    include_assemblies: Optional[Set[str]] = None,
) -> Dict[str, Tuple[float, float, float]]:
    """Compute non-overlapping Bambu A1 (256x256 mm) build-plate XYZ centers for all assemblies."""
    w_frame = bundle.frame_outer_width_mm
    h_frame = bundle.frame_outer_height_mm
    w_map = bundle.map_tile_mm
    bp_w = bundle.backplate_mm
    cy_frame = bundle.frame_cy_mm

    if include_assemblies is not None:
        if include_assemblies == {"map"}:
            return {"map": (128.0, 128.0, 0.0)}
        if include_assemblies == {"heart"}:
            return {"heart": (128.0, 128.0, 0.0)}
        if include_assemblies == {"backplate"}:
            return {"backplate": (128.0, 128.0, 0.0)}
        if include_assemblies == {"nfc_plate"}:
            return {"nfc_plate": (128.0, round(128.0 - bundle.nfc_front_yc_mm, 2), 0.0)}
        if include_assemblies == {"frame"}:
            return {"frame": (128.0, round(128.0 - cy_frame, 2), 0.0)}
        if include_assemblies == {"frame", "backplate"}:
            # Require >= 4 mm bed gap + >= 3 mm outer margins on 256x256 mm Bambu A1 bed
            if w_frame + bp_w <= 246.0 and h_frame <= 248.0 and bp_w <= 248.0:
                gap = max(4.0, (256.0 - w_frame - bp_w) / 3.0)
                frame_x = round(gap + w_frame * 0.5, 2)
                bp_x = round(frame_x + w_frame * 0.5 + gap + bp_w * 0.5, 2)
                frame_y = round(128.0 - cy_frame, 2)
                return {
                    "frame": (frame_x, frame_y, 0.0),
                    "backplate": (bp_x, 128.0, 0.0),
                }
            bp_x = round(128.0 + w_frame * 0.5 + bp_w * 0.5 + 12.0, 2)
            return {
                "frame": (128.0, round(128.0 - cy_frame, 2), 0.0),
                "backplate": (bp_x, 128.0, 0.0),
            }

    if w_frame <= 130.0 and w_map <= 116.0 and bp_w <= 119.0:
        frame_y = max(82.0, round(h_frame * 0.5 + 3.0, 2))
        frame_pos = (67.0, round(frame_y - cy_frame, 2), 0.0)
        map_pos = (195.0, 195.0, 0.0)
        backplate_pos = (195.0, 66.0, 0.0)
        heart_y = 178.0 if frame_y <= 82.0 else round(frame_y + h_frame * 0.5 + 14.0, 2)
        heart_pos = (67.0, heart_y, 0.0)
        nfc_plate_pos = (67.0, round(224.0 - bundle.nfc_front_yc_mm, 2), 0.0)
    else:
        frame_pos = (128.0, round(128.0 - cy_frame, 2), 0.0)
        map_x = round(128.0 + w_frame * 0.5 + w_map * 0.5 + 14.0, 2)
        bp_x = round(map_x + w_map * 0.5 + bp_w * 0.5 + 14.0, 2)
        map_pos = (map_x, 128.0, 0.0)
        backplate_pos = (bp_x, 128.0, 0.0)
        heart_pos = (map_x, round(128.0 + w_map * 0.5 + 22.0, 2), 0.0)
        plate_h = bundle.nfc_plate_h_mm or (bundle.nfc_diameter_mm + 2.2)
        plate_cy = round(128.0 - w_map * 0.5 - plate_h * 0.5 - 12.0, 2)
        nfc_plate_pos = (map_x, round(plate_cy - bundle.nfc_front_yc_mm, 2), 0.0)

    return {
        "frame": frame_pos,
        "backplate": backplate_pos,
        "nfc_plate": nfc_plate_pos,
        "map": map_pos,
        "heart": heart_pos,
    }


def _mesh_to_3mf_xml_lines(
    mesh: trimesh.Trimesh, obj_id: int, name: str, mat_idx: int
) -> List[str]:
    verts = mesh.vertices
    faces = mesh.faces
    lines: List[str] = [
        f'    <object id="{obj_id}" name="{_xml_attr(name)}" type="model" pid="1" pindex="{mat_idx}">',
        "      <mesh>",
        "        <vertices>",
    ]
    v_lines = [
        f'          <vertex x="{v[0]:.4f}" y="{v[1]:.4f}" z="{v[2]:.4f}"/>' for v in verts
    ]
    lines.extend(v_lines)
    lines.append("        </vertices>")
    lines.append("        <triangles>")
    f_lines = [
        f'          <triangle v1="{int(f[0])}" v2="{int(f[1])}" v3="{int(f[2])}"/>'
        for f in faces
    ]
    lines.extend(f_lines)
    lines.extend(
        [
            "        </triangles>",
            "      </mesh>",
            "    </object>",
        ]
    )
    return lines


def build_3mf_bytes(
    bundle: BuildBundle,
    include_assemblies: Optional[Set[str]] = None,
    exclude_marker: bool = False,
) -> bytes:
    """Create a Bambu-Studio-ready .3mf ZIP with grouped assemblies and AMS extruder slot config."""
    selected_parts = [
        p
        for p in bundle.parts
        if (not (exclude_marker and p.assembly == "heart"))
        and (include_assemblies is None or p.assembly in include_assemblies)
    ]

    active_asm_keys = {p.assembly for p in selected_parts}
    eff_subset = active_asm_keys if include_assemblies is not None else None
    plate_pos = _compute_plate_transforms(bundle, include_assemblies=eff_subset)

    materials: List[Tuple[str, str]] = []
    mat_index_by_key: Dict[Tuple[str, str], int] = {}
    for p in selected_parts:
        key = (p.filament_name, p.color_hex)
        if key not in mat_index_by_key:
            mat_index_by_key[key] = len(materials)
            materials.append(key)

    model_lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">',
        '  <metadata name="Application">MapFrame3DStudioV4</metadata>',
        '  <metadata name="Designer">MapFrame3DStudioV4</metadata>',
        "  <resources>",
        '    <basematerials id="1">',
    ]
    for m_name, m_hex in materials:
        model_lines.append(
            f'      <base name="{_xml_attr(m_name)}" displaycolor="{_hex_to_3mf_color(m_hex)}"/>'
        )
    model_lines.append("    </basematerials>")

    assemblies: Dict[str, List[Tuple[int, BuiltPart]]] = {
        "frame": [],
        "backplate": [],
        "nfc_plate": [],
        "map": [],
        "heart": [],
    }
    next_id = 2
    for p in selected_parts:
        pid = next_id
        next_id += 1
        mat_idx = mat_index_by_key[(p.filament_name, p.color_hex)]
        model_lines.extend(_mesh_to_3mf_xml_lines(p.mesh, pid, p.name, mat_idx))
        assemblies.setdefault(p.assembly, []).append((pid, p))

    assembly_titles = {
        "frame": "Shadowbox_Frame",
        "backplate": "Frame_Backplate",
        "nfc_plate": "NFC_Nameplate",
        "map": "Map_Tile",
        "heart": "Heart_Pin",
    }
    build_items: List[Tuple[int, str]] = []
    config_lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<config>",
    ]

    for asm_key in ("frame", "backplate", "nfc_plate", "map", "heart"):
        items = assemblies.get(asm_key, [])
        if not items:
            continue
        asm_id = next_id
        next_id += 1
        asm_title = assembly_titles[asm_key]
        primary_slot = items[0][1].extruder_slot

        model_lines.append(f'    <object id="{asm_id}" name="{asm_title}" type="model">')
        model_lines.append("      <components>")
        for child_id, _ in items:
            model_lines.append(f'        <component objectid="{child_id}"/>')
        model_lines.append("      </components>")
        model_lines.append("    </object>")

        px, py, pz = plate_pos.get(asm_key, (128.0, 128.0, 0.0))
        transform = f"1 0 0 0 1 0 0 0 1 {px:.3f} {py:.3f} {pz:.3f}"
        build_items.append((asm_id, transform))

        config_lines.append(f'  <object id="{asm_id}">')
        config_lines.append(f'    <metadata key="name" value="{asm_title}"/>')
        config_lines.append(f'    <metadata key="extruder" value="{primary_slot}"/>')
        for child_id, part in items:
            config_lines.append(f'    <part id="{child_id}" subtype="normal_part">')
            config_lines.append(f'      <metadata key="name" value="{_xml_attr(part.name)}"/>')
            config_lines.append(f'      <metadata key="extruder" value="{part.extruder_slot}"/>')
            config_lines.append("    </part>")
        config_lines.append("  </object>")

    config_lines.append("</config>")

    model_lines.append("  </resources>")
    model_lines.append("  <build>")
    for oid, tf in build_items:
        model_lines.append(f'    <item objectid="{oid}" transform="{tf}"/>')
    model_lines.append("  </build>")
    model_lines.append("</model>")

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="model" ContentType="application/vnd.ms-printing.3dmodel.xml"/>\n'
        '  <Default Extension="config" ContentType="application/vnd.ms-printing.3dmodel.config"/>\n'
        "</Types>\n"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        "</Relationships>\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
        zf.writestr("_rels/.rels", rels_xml.encode("utf-8"))
        zf.writestr("3D/3dmodel.model", "\n".join(model_lines).encode("utf-8"))
        zf.writestr("Metadata/model_settings.config", "\n".join(config_lines).encode("utf-8"))
    return buf.getvalue()


def _format_plate_slots(parts: List[BuiltPart]) -> List[str]:
    lines: List[str] = []
    for p in parts:
        lines.append(f"   - {p.name} ({p.display_name}): Слот {p.extruder_slot} — {p.filament_name}")
    return lines


def build_stl_zip_bytes(bundle: BuildBundle, req: GenerateRequest) -> bytes:
    """Create a production ZIP with individual watertight STLs, per-plate .3mf files, and Bambu A1 guide."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # 1. Individual watertight STL files
        for part in bundle.parts:
            stl_bytes = part.mesh.export(file_type="stl")
            if isinstance(stl_bytes, str):
                stl_bytes = stl_bytes.encode("utf-8")
            zf.writestr(f"{part.name}.stl", stl_bytes)

        # 2. Ready-to-print separate Bambu Studio plate .3mf files
        frame_parts = [p for p in bundle.parts if p.assembly == "frame"]
        backplate_parts = [p for p in bundle.parts if p.assembly == "backplate"]
        plate1_parts = frame_parts + backplate_parts
        split_plate1 = bool(
            frame_parts
            and backplate_parts
            and (bundle.frame_outer_width_mm + bundle.backplate_mm > 246.0)
        )
        if split_plate1:
            zf.writestr(
                "01a_Рамка.3mf",
                build_3mf_bytes(bundle, include_assemblies={"frame"}),
            )
            zf.writestr(
                "01b_Крышка.3mf",
                build_3mf_bytes(bundle, include_assemblies={"backplate"}),
            )
        elif plate1_parts:
            p1_bytes = build_3mf_bytes(bundle, include_assemblies={"frame", "backplate"})
            zf.writestr("01_Рамка_и_Крышка.3mf", p1_bytes)

        plate2_parts = [p for p in bundle.parts if p.assembly == "map"]
        if plate2_parts:
            p2_bytes = build_3mf_bytes(bundle, include_assemblies={"map"})
            zf.writestr("02_Карта.3mf", p2_bytes)

        plate3_parts = [p for p in bundle.parts if p.assembly == "heart"]
        has_plate3 = bool(plate3_parts) and not req.exclude_marker_from_3mf
        if has_plate3:
            p3_bytes = build_3mf_bytes(bundle, include_assemblies={"heart"})
            zf.writestr("03_Метка.3mf", p3_bytes)

        plate4_parts = [p for p in bundle.parts if p.assembly == "nfc_plate"]
        if plate4_parts:
            p4_bytes = build_3mf_bytes(bundle, include_assemblies={"nfc_plate"})
            zf.writestr("04_Плашка_NFC.3mf", p4_bytes)

        # 3. Russian Bambu A1 + AMS Lite guide (no pricing)
        mode_label = _MAP_MODE_LABELS.get(req.map_mode, req.map_mode.value)
        guide_lines = [
            "=== ИНСТРУКЦИЯ ДЛЯ ПЕЧАТИ НА BAMBU LAB A1 + AMS LITE (v4) ===",
            "",
            f"Режим карты: {mode_label}",
            f"Координаты центра: {req.center_lat:.5f}, {req.center_lon:.5f}",
            f"Габариты рамки: {bundle.frame_outer_width_mm} x {bundle.frame_outer_height_mm} x {bundle.frame_depth_mm} мм",
            f"Плитка карты: {bundle.map_tile_mm} x {bundle.map_tile_mm} мм",
            f"Задняя крышка: {'Да (' + str(bundle.backplate_mm) + ' x ' + str(bundle.backplate_mm) + ' мм)' if req.include_backplate else 'Нет'}",
            f"Оценочный расход пластика: ~{bundle.estimated_weight_g} г (~{bundle.estimated_time_min} мин на A1)",
            f"Смен цвета AMS (всего): {bundle.ams_swaps}",
            f"Уникальных катушек: {bundle.unique_spools_count}",
            f"Статус AMS Lite: {bundle.ams_note}",
            "",
            "--- ГОТОВЫЕ ПЛАСТИНЫ .3MF (ОТКРЫВАЙТЕ ПО ОЧЕРЕДИ В BAMBU STUDIO) ---",
        ]

        if split_plate1:
            guide_lines.append("Пластина 1a — 01a_Рамка.3mf (разделено для свободной посадки на стол 256×256 мм):")
            guide_lines.extend(_format_plate_slots(frame_parts))
            guide_lines.append("Пластина 1b — 01b_Крышка.3mf:")
            guide_lines.extend(_format_plate_slots(backplate_parts))
        elif plate1_parts:
            guide_lines.append("Пластина 1 — 01_Рамка_и_Крышка.3mf:")
            guide_lines.extend(_format_plate_slots(plate1_parts))
        if plate2_parts:
            guide_lines.append("Пластина 2 — 02_Карта.3mf:")
            guide_lines.extend(_format_plate_slots(plate2_parts))
        if has_plate3:
            guide_lines.append("Пластина 3 — 03_Метка.3mf:")
            guide_lines.extend(_format_plate_slots(plate3_parts))
        elif plate3_parts and req.exclude_marker_from_3mf:
            guide_lines.append(
                "Пластина 3 — Метка исключена из .3MF (отдельный файл Heart_Pin.stl приложен в архиве)."
            )
        if plate4_parts:
            p4_colors = len({p.filament_color for p in plate4_parts})
            p4_swap_label = "1 смена цвета" if p4_colors > 1 else "без смен цвета"
            guide_lines.append(f"Пластина 4 — 04_Плашка_NFC.3mf (~7 мин печати, {p4_swap_label}):")
            guide_lines.extend(_format_plate_slots(plate4_parts))

        guide_lines.extend(
            [
                "",
                "--- РЕКОМЕНДУЕМЫЕ НАСТРОЙКИ СЛАЙСЕРА (BAMBU STUDIO) ---",
                "1. Сопло: 0.4 мм, Высота слоя: 0.20 мм (Standard @BBL A1).",
                "2. Поддержки (Supports): ОТКЛЮЧИТЬ (все нависания 45 градусов и ступенька крышки уже заложены в модель).",
                "3. Чтобы не было тонких белых нитей между домами: включите 'Avoid crossing wall'",
                "   (Избегать пересечения стенок) и снизьте температуру белого PLA до 205–210°C.",
                "4. Заполнение (Sparse Infill): 12% Gyroid для рамки, 15% для карты.",
                "5. Стенки (Wall loops): 3 стенки для рамки, 2–3 для карты.",
                "6. Ориентация: НЕ ПОВОРАЧИВАТЬ! Все детали уже лежат лицом вверх на Z=0.",
                "",
                "--- СПИСОК ВСЕХ ДЕТАЛЕЙ И ВЕС ---",
            ]
        )
        for ps in bundle.part_summaries:
            guide_lines.append(
                f"   - {ps.name}: Слот {ps.extruder_slot} ({ps.filament_name}) ~{ps.weight_g} г"
            )

        if req.map_window_mm >= MAX_FRAME_THRESHOLD_MM:
            guide_lines.extend(
                [
                    "",
                    "--- РЕКОМЕНДАЦИИ ДЛЯ ФОРМАТА «РАМКА МАКС» (ВЕСЬ СТОЛ BAMBU A1) ---",
                    f"1. Формат МАКС ({bundle.frame_outer_width_mm} × {bundle.frame_outer_height_mm} мм) занимает почти весь стол 256×256 мм —",
                    "   печатайте детали отдельными пластинами .3mf из этого архива (.ZIP): 01a_Рамка.3mf, 01b_Крышка.3mf, 02_Карта.3mf.",
                    "2. Перед печатью обезжирьте PEI-стол и отключите боковой обдув на первых 3 слоях,",
                    f"   чтобы избежать подъёма углов рамки и плитки {bundle.map_tile_mm:.0f}×{bundle.map_tile_mm:.0f} мм.",
                    "3. Усиленный задний паз шириной 28 мм рассчитан на гвоздик или саморез Ø 3–4 мм (шляпка до 8 мм).",
                ]
            )

        has_marker_part = bool(plate3_parts)
        assembly_lines = [
            "",
            "--- СБОРКА ПОСЛЕ ПЕЧАТИ ---",
            "1. Вложите плитку карты с ЗАДНЕЙ стороны рамки до упора (снизу карты уже снята",
            "   фаска 0.4 мм от слоновьей ноги, зазор 0.42 мм на сторону).",
            "2. При желании капните немного клея B-7000 или термоклея в 4 угловых кармана.",
        ]
        step_n = 3
        if req.include_backplate:
            assembly_lines.extend(
                [
                    f"{step_n}. Закройте заднюю сторону крышкой Frame_Backplate заподлицо (внутренние упоры",
                    "   бережно прижмут карту внутри, а зазор 0.25 мм на сторону даст аккуратную посадку).",
                ]
            )
            step_n += 1
        if has_marker_part:
            assembly_lines.append(
                f"{step_n}. Плотно насадите метку-пин на штырёк с рёбрами-фиксаторами (при необходимости — капля гель-клея)."
            )
            step_n += 1
        assembly_lines.append(f"{step_n}. Повесьте рамку за встроенный задний паз под гвоздик.")
        guide_lines.extend(assembly_lines)

        if req.nfc_enabled:
            slot_d = req.nfc_diameter_mm + 0.8
            if req.nfc_placement == NfcPlacement.UNDER_HEART:
                loc_heading = "ПРЯМО ПОД СЕРДЕЧКОМ" if has_marker_part else "В ЦЕНТРЕ КАРТЫ"
                loc_pocket_desc = "под сердечком" if has_marker_part else "в центре карты"
                loc_scan_target = "прямо к сердечку" if has_marker_part else "к центру карты"
                guide_lines.extend(
                    [
                        "",
                        f"--- ВСТРОЕННЫЙ КАРМАН ПОД NFC-МЕТКУ МЕЖДУ СЛОЯМИ КАРТЫ ({loc_heading}) ---",
                        f"Параметры кармана: метка Ø {req.nfc_diameter_mm:.0f} мм, диаметр посадочного гнезда {slot_d:.1f} мм,",
                        "глубина полости 1.0 мм (5 слоёв: Z = 0.60..1.60 мм), дно 0.6 мм (3 слоя), верхнее перекрытие 0.6 мм (3 слоя).",
                        "Заранее запишите на NFC-метку нужную ссылку, плейлист, фото или сообщение (например, через NFC Tools).",
                        "Пошаговая инструкция по вклейке метки в Bambu Studio:",
                        "1. Откройте пластину 02_Карта.3mf (высота слоя 0.20 мм, поддержки выключены).",
                        f"2. В режиме «Предпросмотр» (Preview) наведите правый ползунок слоёв на Слой 9 (Z = 1.60 мм) — это первый слой перекрытия круглого кармана {loc_pocket_desc}.",
                        "3. Нажмите ПКМ на значок + на ползунке → «Добавить паузу» (Add Pause).",
                        f"4. Запустите печать. Когда Bambu A1 остановится перед 9-м слоем, аккуратно вклейте записанную NFC-метку (Ø {req.nfc_diameter_mm:.0f} мм) внутрь открытого круглого кармана (глубина 1.0 мм — сопло метку не заденет!) и нажмите Продолжить (Resume).",
                        f"5. Принтер запечатает метку внутри карты {loc_pocket_desc}! Для сканирования поднесите телефон (верхний край iPhone или спинку Android) {loc_scan_target} с лицевой стороны.",
                    ]
                )
            elif req.nfc_placement == NfcPlacement.FRONT:
                icon_note = (
                    "к нижней плашке (ориентир — рельефный значок волн NFC справа)!"
                    if req.nfc_icon_mark
                    else "к центру нижней плашки с надписью!"
                )
                guide_lines.extend(
                    [
                        "",
                        "--- ВСТРОЕННЫЙ ЛИЦЕВОЙ КАРМАН ПОД NFC-МЕТКУ (ПОДИУМ С ЛИЦЕВОЙ СТОРОНЫ) ---",
                        f"Параметры кармана: метка Ø {req.nfc_diameter_mm:.0f} мм, диаметр посадочного гнезда {slot_d:.1f} мм,",
                        "глубина кармана 1.2 мм (подходят тонкие стикеры 0.3 мм, антиметаллические метки 0.8 мм и PVC-монеты 1.0 мм),",
                        "толщина передней радиопрозрачной стенки плашки Frame_NFC_Plate — 0.8 мм (4 слоя по 0.20 мм).",
                        "Поддержки (Supports) и пауза печати НЕ требуются! Плашка печатается отдельно из файла 04_Плашка_NFC.3mf",
                        "за ~7 минут с 1 сменой цвета (а корпус рамки Frame_Body в стиле Галерея печатается вообще без смен цвета).",
                        "Пошаговая установка NFC-метки:",
                        "1. Сначала запишите на NFC-метку нужную ссылку, плейлист, фото или сообщение (например, через приложение NFC Tools).",
                        "2. Вложите или вклейте NFC-метку в круглый карман на нижнем подиуме лицевой стороны рамки Frame_Body.",
                        "3. Закройте карман заподлицо плашкой с надписью Frame_NFC_Plate (из файла 04_Плашка_NFC.3mf) — при желании",
                        "   нанесите 2–4 микрокапли клея B-7000 по краям посадочной ступеньки.",
                        f"4. NFC сканируется мгновенно прямо с ЛИЦЕВОЙ стороны (со стороны сердечка): поднесите верхний край iPhone или центр Android {icon_note}",
                    ]
                )
            else:
                icon_note = (
                    "к выгравированному значку волн NFC на задней стороне рамки!"
                    if req.nfc_icon_mark
                    else "к центру задней стороны крышки рамки!"
                )
                guide_lines.extend(
                    [
                        "",
                        "--- ВСТРОЕННЫЙ КАРМАН ПОД NFC-МЕТКУ (НА ЗАДНЕЙ КРЫШКЕ) ---",
                        f"Параметры кармана: метка Ø {req.nfc_diameter_mm:.0f} мм, диаметр посадочного гнезда {slot_d:.1f} мм,",
                        "глубина кармана 1.6 мм, толщина радиопрозрачной стенки 0.6 мм (3 слоя по 0.20 мм).",
                        "Поддержки (Supports) и пауза печати НЕ требуются — карман печатается чисто и сразу готов к установке.",
                        "Пошаговая установка NFC-метки:",
                        "1. Сначала запишите на NFC-метку нужную ссылку, плейлист, фото или сообщение (например, через приложение NFC Tools).",
                        "2. Перед закрытием рамки вклейте или вложите NFC-метку в круглый карман на ВНУТРЕННЕЙ стороне",
                        "   крышки Frame_Backplate (клеевой стороной к тонкой стенке 0.6 мм; внизу бортика есть выемка для удобного извлечения).",
                        f"3. Для считывания поднесите верхний край iPhone (рядом с камерой) или центр задней панели Android {icon_note}",
                    ]
                )
        zf.writestr("ИНСТРУКЦИЯ_ПЕЧАТИ_BAMBU_A1.txt", "\n".join(guide_lines).encode("utf-8"))

    return buf.getvalue()
