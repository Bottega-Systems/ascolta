"""
AudioForge - Theme Configuration
Modern dark and light themes with color palettes.
"""

from dataclasses import dataclass
from typing import Dict, Any
from enum import Enum


class ThemeMode(Enum):
    DARK = "dark"
    LIGHT = "light"
    SYSTEM = "system"


@dataclass
class ColorPalette:
    """Color palette for UI theming."""
    # Primary colors
    primary: str
    primary_hover: str
    primary_dark: str
    
    # Background colors
    bg_primary: str
    bg_secondary: str
    bg_tertiary: str
    
    # Surface colors (cards, panels)
    surface: str
    surface_hover: str
    surface_border: str
    
    # Text colors
    text_primary: str
    text_secondary: str
    text_muted: str
    
    # Semantic colors
    success: str
    warning: str
    error: str
    info: str
    
    # Recording states
    recording: str
    recording_pulse: str
    paused: str
    
    # VU meter colors
    meter_low: str
    meter_mid: str
    meter_high: str
    meter_clip: str
    meter_bg: str
    
    # Waveform colors
    waveform_line: str
    waveform_fill: str
    waveform_bg: str
    
    # Scrollbar
    scrollbar: str
    scrollbar_hover: str


# Dark Theme - Modern Professional
DARK_PALETTE = ColorPalette(
    # Primary - Vibrant Blue
    primary="#3B82F6",
    primary_hover="#60A5FA",
    primary_dark="#2563EB",
    
    # Backgrounds
    bg_primary="#0F0F0F",
    bg_secondary="#171717",
    bg_tertiary="#1F1F1F",
    
    # Surfaces
    surface="#262626",
    surface_hover="#2E2E2E",
    surface_border="#3A3A3A",
    
    # Text
    text_primary="#FAFAFA",
    text_secondary="#A3A3A3",
    text_muted="#737373",
    
    # Semantic
    success="#22C55E",
    warning="#F59E0B",
    error="#EF4444",
    info="#3B82F6",
    
    # Recording
    recording="#EF4444",
    recording_pulse="#FCA5A5",
    paused="#F59E0B",
    
    # VU Meter
    meter_low="#22C55E",
    meter_mid="#F59E0B",
    meter_high="#EF4444",
    meter_clip="#DC2626",
    meter_bg="#262626",
    
    # Waveform (no alpha - Tkinter doesn't support it)
    waveform_line="#3B82F6",
    waveform_fill="#1E3A5F",
    waveform_bg="#1A1A1A",
    
    # Scrollbar
    scrollbar="#404040",
    scrollbar_hover="#525252"
)


# Light Theme - Soft, Easy on the Eyes
LIGHT_PALETTE = ColorPalette(
    # Primary - Softer Blue
    primary="#4F7EC9",
    primary_hover="#6B93D6",
    primary_dark="#3D6BB5",
    
    # Backgrounds - Warm off-white tones
    bg_primary="#F8F7F4",
    bg_secondary="#F3F2EF",
    bg_tertiary="#EDECEA",
    
    # Surfaces - Soft cream tones
    surface="#FDFCFA",
    surface_hover="#F5F4F1",
    surface_border="#E0DDD8",
    
    # Text - Softer blacks
    text_primary="#2D3142",
    text_secondary="#5C6178",
    text_muted="#9498A8",
    
    # Semantic - Muted versions
    success="#4A9B6E",
    warning="#C4923B",
    error="#C9544D",
    info="#4F7EC9",
    
    # Recording - Softer red
    recording="#C9544D",
    recording_pulse="#E08F8A",
    paused="#C4923B",
    
    # VU Meter - Muted colors
    meter_low="#4A9B6E",
    meter_mid="#C4923B",
    meter_high="#C9544D",
    meter_clip="#A63D37",
    meter_bg="#E8E6E1",
    
    # Waveform (no alpha - Tkinter doesn't support it)
    waveform_line="#4F7EC9",
    waveform_fill="#B8CBE4",
    waveform_bg="#F0EFEC",
    
    # Scrollbar
    scrollbar="#D4D1CC",
    scrollbar_hover="#B8B5B0"
)


def get_palette(mode: ThemeMode) -> ColorPalette:
    """Get the color palette for a theme mode."""
    if mode == ThemeMode.LIGHT:
        return LIGHT_PALETTE
    return DARK_PALETTE


# CustomTkinter theme configuration
def get_ctk_theme_colors(palette: ColorPalette) -> Dict[str, Any]:
    """Generate CustomTkinter color configuration from palette."""
    return {
        "CTk": {
            "fg_color": [palette.bg_primary, palette.bg_primary]
        },
        "CTkFrame": {
            "fg_color": [palette.surface, palette.surface],
            "border_color": [palette.surface_border, palette.surface_border]
        },
        "CTkButton": {
            "fg_color": [palette.primary, palette.primary],
            "hover_color": [palette.primary_hover, palette.primary_hover],
            "text_color": ["#FFFFFF", "#FFFFFF"],
            "border_color": [palette.primary, palette.primary]
        },
        "CTkLabel": {
            "text_color": [palette.text_primary, palette.text_primary]
        },
        "CTkEntry": {
            "fg_color": [palette.bg_tertiary, palette.bg_tertiary],
            "border_color": [palette.surface_border, palette.surface_border],
            "text_color": [palette.text_primary, palette.text_primary],
            "placeholder_text_color": [palette.text_muted, palette.text_muted]
        },
        "CTkComboBox": {
            "fg_color": [palette.bg_tertiary, palette.bg_tertiary],
            "border_color": [palette.surface_border, palette.surface_border],
            "button_color": [palette.primary, palette.primary],
            "button_hover_color": [palette.primary_hover, palette.primary_hover],
            "text_color": [palette.text_primary, palette.text_primary]
        },
        "CTkProgressBar": {
            "fg_color": [palette.meter_bg, palette.meter_bg],
            "progress_color": [palette.primary, palette.primary]
        },
        "CTkSlider": {
            "fg_color": [palette.meter_bg, palette.meter_bg],
            "progress_color": [palette.primary, palette.primary],
            "button_color": [palette.primary, palette.primary],
            "button_hover_color": [palette.primary_hover, palette.primary_hover]
        },
        "CTkSwitch": {
            "fg_color": [palette.surface_border, palette.surface_border],
            "progress_color": [palette.primary, palette.primary],
            "button_color": ["#FFFFFF", "#FFFFFF"],
            "button_hover_color": [palette.bg_tertiary, palette.bg_tertiary]
        },
        "CTkTextbox": {
            "fg_color": [palette.bg_tertiary, palette.bg_tertiary],
            "border_color": [palette.surface_border, palette.surface_border],
            "text_color": [palette.text_primary, palette.text_primary]
        },
        "CTkScrollbar": {
            "fg_color": "transparent",
            "button_color": [palette.scrollbar, palette.scrollbar],
            "button_hover_color": [palette.scrollbar_hover, palette.scrollbar_hover]
        },
        "CTkSegmentedButton": {
            "fg_color": [palette.bg_tertiary, palette.bg_tertiary],
            "selected_color": [palette.primary, palette.primary],
            "selected_hover_color": [palette.primary_hover, palette.primary_hover],
            "unselected_color": [palette.bg_tertiary, palette.bg_tertiary],
            "unselected_hover_color": [palette.surface_hover, palette.surface_hover],
            "text_color": [palette.text_primary, palette.text_primary],
            "text_color_disabled": [palette.text_muted, palette.text_muted]
        },
        "CTkTabview": {
            "fg_color": [palette.surface, palette.surface],
            "segmented_button_fg_color": [palette.bg_tertiary, palette.bg_tertiary],
            "segmented_button_selected_color": [palette.primary, palette.primary],
            "segmented_button_unselected_color": [palette.bg_tertiary, palette.bg_tertiary]
        },
        "CTkOptionMenu": {
            "fg_color": [palette.bg_tertiary, palette.bg_tertiary],
            "button_color": [palette.primary, palette.primary],
            "button_hover_color": [palette.primary_hover, palette.primary_hover],
            "text_color": [palette.text_primary, palette.text_primary]
        }
    }


# Font configurations
FONTS = {
    "heading_large": ("Segoe UI", 28, "bold"),
    "heading": ("Segoe UI", 20, "bold"),
    "subheading": ("Segoe UI", 16, "bold"),
    "body": ("Segoe UI", 14),
    "body_small": ("Segoe UI", 12),
    "caption": ("Segoe UI", 11),
    "mono": ("Consolas", 12),
    "mono_large": ("Consolas", 24),
    "timer": ("Consolas", 48, "bold"),
}
