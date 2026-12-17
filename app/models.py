from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field, model_validator


class ColorScheme(str, Enum):
    """Legacy color scheme enum kept for backwards compatibility."""

    CLASSIC_BW = "classic_bw"
    WALNUT_BROWN = "walnut_brown"
    EMERALD_WATER = "emerald_water"


class FilamentColor(str, Enum):
    BLACK = "black"
    WHITE = "white"
    BROWN = "brown"
    EMERALD = "emerald"
    BLUE = "blue"
    RED = "red"


class MapMode(str, Enum):
    CLASSIC_BW = "classic_bw"
    BLUE_RIVERS = "blue_rivers"
    EMERALD_RIVERS = "emerald_rivers"
    EMERALD_PARKS = "emerald_parks"
    PARKS_BLUE_WATER = "parks_blue_water"


class FontKey(str, Enum):
    MODERN = "modern"
    OSWALD = "oswald"
    CLASSIC = "classic"
    COMFORTAA = "comfortaa"
    RUSSO = "russo"
    MONO = "mono"
    PACIFICO = "pacifico"
    CAVEAT = "caveat"
    ROMANTIC = "romantic"


class FrameStyle(str, Enum):
    GALLERY_MINIMAL = "gallery_minimal"
    SYMMETRIC_MINIMAL = "symmetric_minimal"


class MarkerStyle(str, Enum):
    HEART_MODERN = "heart_modern"
    PIN_MINIMAL = "pin_minimal"
    NONE = "none"


class NfcPlacement(str, Enum):
    UNDER_HEART = "under_heart"
    FRONT = "front"
    BACK = "back"


MAX_FRAME_THRESHOLD_MM = 160.0


class GenerateRequest(BaseModel):
    center_lat: float = Field(59.9398, ge=-85.0, le=85.0)
    center_lon: float = Field(30.3146, ge=-180.0, le=180.0)
    capture_size_m: float = Field(650.0, ge=250.0, le=2500.0)
    rotation_deg: float = Field(0.0, ge=-180.0, le=180.0)

    frame_style: FrameStyle = FrameStyle.GALLERY_MINIMAL
    marker_style: MarkerStyle = MarkerStyle.HEART_MODERN
    map_window_mm: float = Field(110.0, ge=90.0, le=200.0)
    building_height_mult: float = Field(1.0, ge=0.5, le=2.0)
    min_road_mm: float = Field(0.85, ge=0.6, le=2.0)
    include_minor_paths: bool = True

    show_heart: bool = True
    heart_lat: Optional[float] = Field(None, ge=-85.0, le=85.0)
    heart_lon: Optional[float] = Field(None, ge=-180.0, le=180.0)
    heart_size_mm: float = Field(14.0, ge=10.0, le=32.0)

    top_text: str = Field("САНКТ-ПЕТЕРБУРГ", max_length=60)
    bottom_text: str = Field("59°56'23\" N • 30°18'52\" E", max_length=60)
    font_key: FontKey = FontKey.MODERN
    subtitle_font_key: Optional[FontKey] = None

    map_mode: MapMode = MapMode.CLASSIC_BW
    frame_color: FilamentColor = FilamentColor.BLACK
    text_color: FilamentColor = FilamentColor.WHITE
    marker_color: FilamentColor = FilamentColor.RED
    include_backplate: bool = True
    exclude_marker_from_3mf: bool = False
    nfc_enabled: bool = False
    nfc_placement: NfcPlacement = NfcPlacement.UNDER_HEART
    nfc_diameter_mm: float = Field(25.0, ge=20.0, le=35.0)
    nfc_icon_mark: bool = True

    # Optional backwards-compatible field for legacy callers
    color_scheme: Optional[ColorScheme] = None

    @model_validator(mode="after")
    def _apply_legacy_color_scheme(self) -> "GenerateRequest":
        if self.color_scheme is not None:
            if (
                self.color_scheme == ColorScheme.WALNUT_BROWN
                and "frame_color" not in self.model_fields_set
            ):
                self.frame_color = FilamentColor.BROWN
            elif (
                self.color_scheme == ColorScheme.EMERALD_WATER
                and "map_mode" not in self.model_fields_set
            ):
                self.map_mode = MapMode.EMERALD_RIVERS
        if (
            self.nfc_enabled
            and self.nfc_placement == NfcPlacement.BACK
            and not self.include_backplate
        ):
            self.include_backplate = True
        return self


class PartSummary(BaseModel):
    name: str
    display_name: str
    color_hex: str
    filament_name: str
    extruder_slot: int
    weight_g: float
    faces: int


class PreviewStats(BaseModel):
    buildings_count: int
    roads_count: int
    has_water: bool
    has_parks: bool = False
    parks_area_pct: float = 0.0
    frame_outer_width_mm: float
    frame_outer_height_mm: float
    frame_depth_mm: float
    map_tile_mm: float
    estimated_weight_g: float
    estimated_time_min: int
    ams_swaps: int
    unique_spools_count: int = 3
    ams_note: str = ""
    scale_ratio: int
    two_story_mm: float
    street_width_mm: float
    fits_a1_bed: bool
    parts: List[PartSummary]
    warnings: List[str] = []
    nfc_pause_layer: Optional[int] = None
    nfc_pause_z_mm: Optional[float] = None
    nfc_slice_preview_z_mm: Optional[float] = None


class PreviewResponse(BaseModel):
    job_id: str
    stats: PreviewStats
    glb_url: str
    glb_base64: Optional[str] = None
    export_3mf_url: str
    export_stl_zip_url: str
