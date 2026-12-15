"""
AudioForge - Custom Widgets
Reusable UI components for the application.
"""

import customtkinter as ctk
import tkinter as tk
from tkinter import Canvas
from typing import Optional, Callable, List, Tuple
import numpy as np
import math
from .theme import ColorPalette, FONTS, get_palette, ThemeMode


class VUMeter(ctk.CTkFrame):
    """
    Professional VU meter with peak hold and gradient coloring.
    """
    
    def __init__(
        self,
        master,
        width: int = 300,
        height: int = 30,
        orientation: str = "horizontal",
        show_peak_hold: bool = True,
        palette: Optional[ColorPalette] = None,
        **kwargs
    ):
        self._canvas_ready = False
        
        self.width = width
        self.height = height
        self.orientation = orientation
        self.show_peak_hold = show_peak_hold
        self.palette = palette or get_palette(ThemeMode.DARK)
        
        self._level = 0.0
        self._peak = 0.0
        self._peak_hold_time = 0
        self._peak_decay_rate = 0.02
        
        super().__init__(master, **kwargs)
        
        # Create canvas
        self.canvas = Canvas(
            self,
            width=width,
            height=height,
            bg=self.palette.meter_bg,
            highlightthickness=0
        )
        self.canvas.pack(fill="both", expand=True)
        
        self._canvas_ready = True
        
        # Draw initial state
        self._redraw_meter()
    
    def _draw(self, no_color_updates: bool = False):
        """Override to prevent CTkFrame's _draw from causing issues."""
        if self._canvas_ready:
            self._redraw_meter()
    
    def _redraw_meter(self):
        """Redraw the meter (internal method)."""
        self.canvas.delete("all")
        
        w = self.width
        h = self.height
        padding = 2
        
        # Background
        self.canvas.create_rectangle(
            0, 0, w, h,
            fill=self.palette.meter_bg,
            outline=""
        )
        
        if self.orientation == "horizontal":
            # Level bar with gradient effect
            level_width = int((w - 2 * padding) * self._level)
            
            if level_width > 0:
                # Draw gradient segments
                segment_width = max(1, level_width // 20)
                for i in range(0, level_width, segment_width):
                    segment_level = i / (w - 2 * padding)
                    color = self._get_color_for_level(segment_level)
                    self.canvas.create_rectangle(
                        padding + i, padding,
                        padding + min(i + segment_width, level_width), h - padding,
                        fill=color,
                        outline=""
                    )
            
            # Peak hold indicator
            if self.show_peak_hold and self._peak > 0.01:
                peak_x = padding + int((w - 2 * padding) * self._peak)
                self.canvas.create_rectangle(
                    peak_x - 2, padding,
                    peak_x, h - padding,
                    fill=self._get_color_for_level(self._peak),
                    outline=""
                )
        
        else:  # Vertical
            level_height = int((h - 2 * padding) * self._level)
            
            if level_height > 0:
                segment_height = max(1, level_height // 20)
                for i in range(0, level_height, segment_height):
                    segment_level = i / (h - 2 * padding)
                    color = self._get_color_for_level(segment_level)
                    self.canvas.create_rectangle(
                        padding, h - padding - min(i + segment_height, level_height),
                        w - padding, h - padding - i,
                        fill=color,
                        outline=""
                    )
            
            # Peak hold indicator
            if self.show_peak_hold and self._peak > 0.01:
                peak_y = h - padding - int((h - 2 * padding) * self._peak)
                self.canvas.create_rectangle(
                    padding, peak_y,
                    w - padding, peak_y + 2,
                    fill=self._get_color_for_level(self._peak),
                    outline=""
                )
    
    def set_level(self, level: float):
        """Set the current level (0.0 to 1.0)."""
        self._level = max(0.0, min(1.0, level))
        
        # Update peak hold
        if self._level > self._peak:
            self._peak = self._level
            self._peak_hold_time = 30  # Hold for ~30 frames
        elif self._peak_hold_time > 0:
            self._peak_hold_time -= 1
        else:
            self._peak = max(self._level, self._peak - self._peak_decay_rate)
        
        self._redraw_meter()
    
    def reset(self):
        """Reset the meter."""
        self._level = 0.0
        self._peak = 0.0
        self._peak_hold_time = 0
        self._redraw_meter()
    
    def _get_color_for_level(self, level: float) -> str:
        """Get the appropriate color for a level value."""
        if level >= 0.95:
            return self.palette.meter_clip
        elif level >= 0.75:
            return self.palette.meter_high
        elif level >= 0.5:
            return self.palette.meter_mid
        return self.palette.meter_low
    
    def update_palette(self, palette: ColorPalette):
        """Update the color palette."""
        self.palette = palette
        self.canvas.configure(bg=palette.meter_bg)
        self._redraw_meter()


class StereoVUMeter(ctk.CTkFrame):
    """
    Stereo VU meter with left and right channels.
    """
    
    def __init__(
        self,
        master,
        width: int = 300,
        height: int = 60,
        palette: Optional[ColorPalette] = None,
        **kwargs
    ):
        super().__init__(master, **kwargs)
        
        self.palette = palette or get_palette(ThemeMode.DARK)
        self.configure(fg_color="transparent")
        
        # Labels
        label_frame = ctk.CTkFrame(self, fg_color="transparent")
        label_frame.pack(fill="x")
        
        self.left_label = ctk.CTkLabel(
            label_frame, text="L",
            font=FONTS["caption"],
            text_color=self.palette.text_secondary
        )
        self.left_label.pack(side="left", padx=(0, 5))
        
        self.db_label = ctk.CTkLabel(
            label_frame, text="-∞ dB",
            font=FONTS["mono"],
            text_color=self.palette.text_primary
        )
        self.db_label.pack(side="right")
        
        self.right_label = ctk.CTkLabel(
            label_frame, text="R",
            font=FONTS["caption"],
            text_color=self.palette.text_secondary
        )
        self.right_label.pack(side="right", padx=(0, 10))
        
        # Meters
        self.left_meter = VUMeter(
            self, width=width, height=height // 2 - 5,
            palette=self.palette
        )
        self.left_meter.pack(fill="x", pady=(2, 1))
        
        self.right_meter = VUMeter(
            self, width=width, height=height // 2 - 5,
            palette=self.palette
        )
        self.right_meter.pack(fill="x", pady=(1, 2))
    
    def set_levels(self, left: float, right: float):
        """Set levels for both channels."""
        self.left_meter.set_level(left)
        self.right_meter.set_level(right)
        
        # Update dB display
        max_level = max(left, right)
        if max_level > 0.0001:
            db = 20 * math.log10(max_level)
            self.db_label.configure(text=f"{db:+.1f} dB")
        else:
            self.db_label.configure(text="-∞ dB")
    
    def reset(self):
        """Reset both meters."""
        self.left_meter.reset()
        self.right_meter.reset()
        self.db_label.configure(text="-∞ dB")
    
    def update_palette(self, palette: ColorPalette):
        """Update the color palette."""
        self.palette = palette
        self.left_meter.update_palette(palette)
        self.right_meter.update_palette(palette)
        self.left_label.configure(text_color=palette.text_secondary)
        self.right_label.configure(text_color=palette.text_secondary)
        self.db_label.configure(text_color=palette.text_primary)


class WaveformDisplay(ctk.CTkFrame):
    """
    Real-time waveform visualization widget.
    """
    
    def __init__(
        self,
        master,
        width: int = 600,
        height: int = 150,
        palette: Optional[ColorPalette] = None,
        **kwargs
    ):
        self.display_width = width
        self.display_height = height
        self.palette = palette or get_palette(ThemeMode.DARK)
        
        self._waveform_data: List[float] = []
        self._max_points = width
        self._is_recording = False
        self._canvas_ready = False
        
        super().__init__(master, **kwargs)
        
        # Create canvas
        self.canvas = Canvas(
            self,
            width=width,
            height=height,
            bg=self.palette.waveform_bg,
            highlightthickness=0
        )
        self.canvas.pack(fill="both", expand=True)
        
        self._canvas_ready = True
        
        # Draw initial grid
        self._draw_grid()
    
    def _draw(self, no_color_updates: bool = False):
        """Override CTkFrame's _draw to prevent issues."""
        pass
    
    def _draw_grid(self):
        """Draw background grid."""
        self.canvas.delete("grid")
        
        w = self.display_width
        h = self.display_height
        
        # Horizontal center line
        self.canvas.create_line(
            0, h // 2, w, h // 2,
            fill=self.palette.surface_border,
            dash=(2, 4),
            tags="grid"
        )
        
        # Quarter lines
        for i in [0.25, 0.75]:
            y = int(h * i)
            self.canvas.create_line(
                0, y, w, y,
                fill=self.palette.surface_border,
                dash=(1, 6),
                tags="grid"
            )
        
        # Vertical time markers
        for i in range(0, w, w // 10):
            self.canvas.create_line(
                i, 0, i, h,
                fill=self.palette.surface_border,
                dash=(1, 6),
                tags="grid"
            )
    
    def add_data(self, data: np.ndarray):
        """Add new waveform data."""
        if len(data) == 0:
            return
        
        # Get peak value from new data
        peak = float(np.max(np.abs(data)))
        self._waveform_data.append(peak)
        
        # Trim to max points
        if len(self._waveform_data) > self._max_points:
            self._waveform_data = self._waveform_data[-self._max_points:]
        
        self._draw_waveform()
    
    def set_waveform(self, data: np.ndarray):
        """Set complete waveform data (for file display)."""
        if len(data) == 0:
            return
        
        # Resample to display width
        if len(data) > self._max_points:
            indices = np.linspace(0, len(data) - 1, self._max_points, dtype=int)
            self._waveform_data = [float(data[i]) for i in indices]
        else:
            self._waveform_data = [float(d) for d in data]
        
        self._draw_waveform()
    
    def _draw_waveform(self):
        """Draw the waveform."""
        if not self._canvas_ready:
            return
            
        self.canvas.delete("waveform")
        
        if not self._waveform_data or len(self._waveform_data) < 2:
            return
        
        w = self.display_width
        h = self.display_height
        center = h // 2
        
        try:
            # Create points for polygon
            points = []
            num_points = len(self._waveform_data)
            
            # Top half
            for i, val in enumerate(self._waveform_data):
                x = int((i / max(1, num_points - 1)) * w) if num_points > 1 else 0
                y = center - int(val * center * 0.9)
                points.append((x, y))
            
            # Bottom half (mirror)
            for i in range(num_points - 1, -1, -1):
                val = self._waveform_data[i]
                x = int((i / max(1, num_points - 1)) * w) if num_points > 1 else 0
                y = center + int(val * center * 0.9)
                points.append((x, y))
            
            if len(points) >= 4:
                # Draw filled polygon
                flat_points = [coord for point in points for coord in point]
                self.canvas.create_polygon(
                    flat_points,
                    fill=self.palette.waveform_fill,
                    outline=self.palette.waveform_line,
                    width=1,
                    tags="waveform"
                )
        except Exception as e:
            # Silently handle drawing errors
            pass
    
    def clear(self):
        """Clear the waveform display."""
        self._waveform_data.clear()
        self.canvas.delete("waveform")
        self._draw_grid()
    
    def set_recording(self, is_recording: bool):
        """Update recording state."""
        self._is_recording = is_recording
        if not is_recording:
            self._waveform_data.clear()
    
    def update_palette(self, palette: ColorPalette):
        """Update the color palette."""
        self.palette = palette
        self.canvas.configure(bg=palette.waveform_bg)
        self._draw_grid()
        self._draw_waveform()


class RecordingTimer(ctk.CTkFrame):
    """
    Large recording timer display with blinking indicator.
    """
    
    def __init__(
        self,
        master,
        palette: Optional[ColorPalette] = None,
        **kwargs
    ):
        super().__init__(master, **kwargs)
        
        self.palette = palette or get_palette(ThemeMode.DARK)
        self.configure(fg_color="transparent")
        
        self._time_seconds = 0
        self._is_recording = False
        self._is_paused = False
        self._blink_state = True
        
        # Recording indicator
        self.indicator_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.indicator_frame.pack(pady=(0, 5))
        
        self.indicator_dot = ctk.CTkLabel(
            self.indicator_frame,
            text="●",
            font=("Segoe UI", 24),
            text_color=self.palette.text_muted
        )
        self.indicator_dot.pack(side="left", padx=(0, 10))
        
        self.status_label = ctk.CTkLabel(
            self.indicator_frame,
            text="READY",
            font=FONTS["body"],
            text_color=self.palette.text_secondary
        )
        self.status_label.pack(side="left")
        
        # Timer display
        self.time_label = ctk.CTkLabel(
            self,
            text="00:00:00",
            font=FONTS["timer"],
            text_color=self.palette.text_primary
        )
        self.time_label.pack()
        
        # File size display
        self.size_label = ctk.CTkLabel(
            self,
            text="",
            font=FONTS["caption"],
            text_color=self.palette.text_muted
        )
        self.size_label.pack()
    
    def set_time(self, seconds: float):
        """Set the displayed time."""
        self._time_seconds = seconds
        hours, remainder = divmod(int(seconds), 3600)
        minutes, secs = divmod(remainder, 60)
        self.time_label.configure(text=f"{hours:02d}:{minutes:02d}:{secs:02d}")
    
    def set_file_size(self, size_bytes: int):
        """Set the displayed file size."""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size_bytes < 1024:
                self.size_label.configure(text=f"{size_bytes:.1f} {unit}")
                return
            size_bytes /= 1024
    
    def set_recording(self, is_recording: bool):
        """Update recording state."""
        self._is_recording = is_recording
        self._is_paused = False
        
        if is_recording:
            self.indicator_dot.configure(text_color=self.palette.recording)
            self.status_label.configure(text="RECORDING", text_color=self.palette.recording)
        else:
            self.indicator_dot.configure(text_color=self.palette.text_muted)
            self.status_label.configure(text="READY", text_color=self.palette.text_secondary)
            self.size_label.configure(text="")
    
    def set_paused(self, is_paused: bool):
        """Update paused state."""
        self._is_paused = is_paused
        
        if is_paused:
            self.indicator_dot.configure(text_color=self.palette.paused)
            self.status_label.configure(text="PAUSED", text_color=self.palette.paused)
    
    def blink(self):
        """Toggle blink state (call periodically)."""
        if self._is_recording and not self._is_paused:
            self._blink_state = not self._blink_state
            if self._blink_state:
                self.indicator_dot.configure(text_color=self.palette.recording)
            else:
                self.indicator_dot.configure(text_color=self.palette.recording_pulse)
    
    def reset(self):
        """Reset the timer."""
        self._time_seconds = 0
        self._is_recording = False
        self._is_paused = False
        self.time_label.configure(text="00:00:00")
        self.size_label.configure(text="")
        self.indicator_dot.configure(text_color=self.palette.text_muted)
        self.status_label.configure(text="READY", text_color=self.palette.text_secondary)
    
    def update_palette(self, palette: ColorPalette):
        """Update the color palette."""
        self.palette = palette
        self.time_label.configure(text_color=palette.text_primary)
        self.size_label.configure(text_color=palette.text_muted)
        
        if self._is_recording:
            self.set_recording(True)
        elif self._is_paused:
            self.set_paused(True)
        else:
            self.reset()


class DeviceSelector(ctk.CTkFrame):
    """
    Device selection widget with filtering and info display.
    """
    
    def __init__(
        self,
        master,
        on_device_change: Optional[Callable[[int], None]] = None,
        palette: Optional[ColorPalette] = None,
        **kwargs
    ):
        super().__init__(master, **kwargs)
        
        self.palette = palette or get_palette(ThemeMode.DARK)
        self.on_device_change = on_device_change
        self._devices: List[Tuple[int, str]] = []
        self._selected_id: Optional[int] = None
        
        self.configure(fg_color="transparent")
        
        # Filter entry
        filter_frame = ctk.CTkFrame(self, fg_color="transparent")
        filter_frame.pack(fill="x", pady=(0, 5))
        
        self.filter_var = ctk.StringVar()
        self.filter_var.trace_add("write", self._on_filter_change)
        
        ctk.CTkLabel(
            filter_frame, text="🔍",
            font=FONTS["body"]
        ).pack(side="left", padx=(0, 5))
        
        self.filter_entry = ctk.CTkEntry(
            filter_frame,
            textvariable=self.filter_var,
            placeholder_text="Filter devices...",
            height=32
        )
        self.filter_entry.pack(side="left", fill="x", expand=True)
        
        # Device dropdown
        self.device_var = ctk.StringVar()
        self.device_combo = ctk.CTkComboBox(
            self,
            variable=self.device_var,
            values=[],
            command=self._on_selection_change,
            height=36,
            state="readonly"
        )
        self.device_combo.pack(fill="x", pady=(0, 5))
        
        # Info frame
        self.info_frame = ctk.CTkFrame(self, fg_color=self.palette.bg_tertiary, corner_radius=8)
        self.info_frame.pack(fill="x")
        
        self.info_label = ctk.CTkLabel(
            self.info_frame,
            text="Select a device to see details",
            font=FONTS["caption"],
            text_color=self.palette.text_muted,
            justify="left",
            anchor="w"
        )
        self.info_label.pack(padx=10, pady=8, fill="x")
    
    def set_devices(self, devices: List[Tuple[int, str, str]]):
        """Set the list of devices. Each tuple is (id, display_name, info)."""
        self._devices = devices
        self._update_dropdown()
    
    def _update_dropdown(self):
        """Update dropdown based on filter."""
        filter_text = self.filter_var.get().lower()
        
        filtered = [
            (id, name, info) for id, name, info in self._devices
            if filter_text in name.lower()
        ]
        
        values = [name for _, name, _ in filtered]
        self.device_combo.configure(values=values)
        
        if values and not self.device_var.get():
            self.device_combo.set(values[0])
            self._on_selection_change(values[0])
        elif self.device_var.get() not in values and values:
            self.device_combo.set(values[0])
            self._on_selection_change(values[0])
    
    def _on_filter_change(self, *args):
        """Handle filter text change."""
        self._update_dropdown()
    
    def _on_selection_change(self, selection: str):
        """Handle device selection change."""
        for id, name, info in self._devices:
            if name == selection:
                self._selected_id = id
                self.info_label.configure(text=info)
                if self.on_device_change:
                    self.on_device_change(id)
                break
    
    def get_selected_id(self) -> Optional[int]:
        """Get the currently selected device ID."""
        return self._selected_id
    
    def select_device(self, device_id: int):
        """Select a device by ID."""
        for id, name, info in self._devices:
            if id == device_id:
                self.device_var.set(name)
                self._on_selection_change(name)
                break
    
    def update_palette(self, palette: ColorPalette):
        """Update the color palette."""
        self.palette = palette
        self.info_frame.configure(fg_color=palette.bg_tertiary)
        self.info_label.configure(text_color=palette.text_muted)


class IconButton(ctk.CTkButton):
    """
    Circular icon button with hover effects.
    """
    
    def __init__(
        self,
        master,
        icon: str,
        size: int = 50,
        primary: bool = False,
        palette: Optional[ColorPalette] = None,
        **kwargs
    ):
        self.palette = palette or get_palette(ThemeMode.DARK)
        self.primary = primary
        
        fg_color = self.palette.primary if primary else self.palette.surface
        hover_color = self.palette.primary_hover if primary else self.palette.surface_hover
        text_color = "#FFFFFF" if primary else self.palette.text_primary
        
        super().__init__(
            master,
            text=icon,
            width=size,
            height=size,
            corner_radius=size // 2,
            fg_color=fg_color,
            hover_color=hover_color,
            text_color=text_color,
            font=("Segoe UI Emoji", size // 2),
            **kwargs
        )
    
    def update_palette(self, palette: ColorPalette):
        """Update the color palette."""
        self.palette = palette
        fg_color = palette.primary if self.primary else palette.surface
        hover_color = palette.primary_hover if self.primary else palette.surface_hover
        text_color = "#FFFFFF" if self.primary else palette.text_primary
        
        self.configure(
            fg_color=fg_color,
            hover_color=hover_color,
            text_color=text_color
        )
