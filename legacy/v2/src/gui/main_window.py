"""
AudioForge - Main Application Window
Modern professional audio recording interface.
"""

import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path
from typing import Optional
import threading
import time

from .theme import (
    ThemeMode, ColorPalette, FONTS,
    get_palette, DARK_PALETTE, LIGHT_PALETTE
)
from .widgets import (
    VUMeter, StereoVUMeter, WaveformDisplay,
    RecordingTimer, DeviceSelector, IconButton
)
from ..core.audio_engine import AudioEngine, RecordingConfig, AudioFormat, RecordingState
from ..core.device_manager import DeviceManager, AudioDevice
from ..core.audio_processor import AudioProcessor
from ..utils.settings import SettingsManager
from ..utils.library import RecordingLibrary


class MainWindow(ctk.CTk):
    """
    Main application window with modern UI.
    """
    
    APP_NAME = "AudioForge"
    VERSION = "2.0.0"
    
    def __init__(self):
        super().__init__()
        
        # Initialize managers
        self.settings_manager = SettingsManager()
        self.device_manager = DeviceManager()
        self.audio_engine = AudioEngine()
        self.library = RecordingLibrary(self.settings_manager.get_output_directory())
        
        # Theme
        self._theme_mode = ThemeMode.DARK if self.settings_manager.ui.theme == "dark" else ThemeMode.LIGHT
        self._palette = get_palette(self._theme_mode)
        
        # Window configuration
        self._setup_window()
        self._setup_theme()
        
        # Create UI
        self._create_ui()
        
        # Setup callbacks
        self._setup_callbacks()
        
        # Load devices
        self._refresh_devices()
        
        # Start update loop
        self._update_loop()
        
        # Bind keyboard shortcuts
        self._bind_shortcuts()
    
    def _setup_window(self):
        """Configure main window."""
        self.title(f"{self.APP_NAME}")
        
        # Size and position
        width = self.settings_manager.ui.window_width
        height = self.settings_manager.ui.window_height
        
        # Center on screen if no saved position
        if self.settings_manager.ui.window_x is None:
            screen_width = self.winfo_screenwidth()
            screen_height = self.winfo_screenheight()
            x = (screen_width - width) // 2
            y = (screen_height - height) // 2
        else:
            x = self.settings_manager.ui.window_x
            y = self.settings_manager.ui.window_y
        
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(900, 600)
        
        # DPI awareness
        try:
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
        except:
            pass
        
        # Protocol handlers
        self.protocol("WM_DELETE_WINDOW", self._on_close)
    
    def _setup_theme(self):
        """Setup CustomTkinter theme."""
        if self._theme_mode == ThemeMode.DARK:
            ctk.set_appearance_mode("dark")
        else:
            ctk.set_appearance_mode("light")
        
        self.configure(fg_color=self._palette.bg_primary)
    
    def _create_ui(self):
        """Create the main UI layout."""
        # Main container
        self.main_container = ctk.CTkFrame(self, fg_color="transparent")
        self.main_container.pack(fill="both", expand=True, padx=20, pady=20)
        
        # Header
        self._create_header()
        
        # Main content area
        self.content_frame = ctk.CTkFrame(
            self.main_container,
            fg_color="transparent"
        )
        self.content_frame.pack(fill="both", expand=True, pady=(15, 0))
        
        # Left panel (controls)
        self._create_left_panel()
        
        # Center panel (recording)
        self._create_center_panel()
        
        # Right panel (library)
        self._create_right_panel()
    
    def _create_header(self):
        """Create the header bar."""
        header = ctk.CTkFrame(
            self.main_container,
            fg_color="transparent",
            height=50
        )
        header.pack(fill="x")
        header.pack_propagate(False)
        
        # Logo/Title
        title_frame = ctk.CTkFrame(header, fg_color="transparent")
        title_frame.pack(side="left")
        
        logo_label = ctk.CTkLabel(
            title_frame,
            text="🎙️",
            font=("Segoe UI Emoji", 28)
        )
        logo_label.pack(side="left", padx=(0, 10))
        
        app_title = ctk.CTkLabel(
            title_frame,
            text=self.APP_NAME,
            font=FONTS["heading"],
            text_color=self._palette.text_primary
        )
        app_title.pack(side="left")
        
        version_label = ctk.CTkLabel(
            title_frame,
            text=f"v{self.VERSION}",
            font=FONTS["caption"],
            text_color=self._palette.text_muted
        )
        version_label.pack(side="left", padx=(8, 0), pady=(8, 0))
        
        # Right side controls
        controls_frame = ctk.CTkFrame(header, fg_color="transparent")
        controls_frame.pack(side="right")
        
        # Theme toggle
        self.theme_btn = ctk.CTkButton(
            controls_frame,
            text="🌙" if self._theme_mode == ThemeMode.DARK else "☀️",
            width=40,
            height=40,
            corner_radius=20,
            fg_color=self._palette.surface,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary,
            font=("Segoe UI Emoji", 16),
            command=self._toggle_theme
        )
        self.theme_btn.pack(side="left", padx=(0, 10))
        
        # Settings button
        settings_btn = ctk.CTkButton(
            controls_frame,
            text="⚙️",
            width=40,
            height=40,
            corner_radius=20,
            fg_color=self._palette.surface,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary,
            font=("Segoe UI Emoji", 16),
            command=self._open_settings
        )
        settings_btn.pack(side="left")
    
    def _create_left_panel(self):
        """Create the left control panel."""
        self.left_panel = ctk.CTkFrame(
            self.content_frame,
            fg_color=self._palette.surface,
            corner_radius=12,
            width=320
        )
        self.left_panel.pack(side="left", fill="y", padx=(0, 15))
        self.left_panel.pack_propagate(False)
        
        inner_frame = ctk.CTkFrame(self.left_panel, fg_color="transparent")
        inner_frame.pack(fill="both", expand=True, padx=15, pady=15)
        
        # Device Selection Section
        device_header = ctk.CTkLabel(
            inner_frame,
            text="Audio Input",
            font=FONTS["subheading"],
            text_color=self._palette.text_primary,
            anchor="w"
        )
        device_header.pack(fill="x", pady=(0, 10))
        
        self.device_selector = DeviceSelector(
            inner_frame,
            on_device_change=self._on_device_change,
            palette=self._palette
        )
        self.device_selector.pack(fill="x", pady=(0, 15))
        
        # Refresh button
        refresh_btn = ctk.CTkButton(
            inner_frame,
            text="↻ Refresh Devices",
            height=32,
            fg_color=self._palette.bg_tertiary,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_secondary,
            font=FONTS["body_small"],
            command=self._refresh_devices
        )
        refresh_btn.pack(fill="x", pady=(0, 20))
        
        # Separator
        separator = ctk.CTkFrame(inner_frame, height=1, fg_color=self._palette.surface_border)
        separator.pack(fill="x", pady=(0, 20))
        
        # Recording Settings Section
        settings_header = ctk.CTkLabel(
            inner_frame,
            text="Recording Settings",
            font=FONTS["subheading"],
            text_color=self._palette.text_primary,
            anchor="w"
        )
        settings_header.pack(fill="x", pady=(0, 10))
        
        # Sample Rate
        rate_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        rate_frame.pack(fill="x", pady=(0, 10))
        
        ctk.CTkLabel(
            rate_frame,
            text="Sample Rate",
            font=FONTS["body_small"],
            text_color=self._palette.text_secondary
        ).pack(side="left")
        
        self.sample_rate_var = ctk.StringVar(value="44100")
        self.sample_rate_menu = ctk.CTkOptionMenu(
            rate_frame,
            variable=self.sample_rate_var,
            values=["44100", "48000", "88200", "96000", "192000"],
            width=120,
            height=32,
            font=FONTS["body_small"]
        )
        self.sample_rate_menu.pack(side="right")
        
        # Format
        format_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        format_frame.pack(fill="x", pady=(0, 10))
        
        ctk.CTkLabel(
            format_frame,
            text="Format",
            font=FONTS["body_small"],
            text_color=self._palette.text_secondary
        ).pack(side="left")
        
        self.format_var = ctk.StringVar(value="WAV")
        self.format_menu = ctk.CTkOptionMenu(
            format_frame,
            variable=self.format_var,
            values=["WAV", "FLAC", "OGG"],
            width=120,
            height=32,
            font=FONTS["body_small"]
        )
        self.format_menu.pack(side="right")
        
        # Channels
        channels_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        channels_frame.pack(fill="x", pady=(0, 10))
        
        ctk.CTkLabel(
            channels_frame,
            text="Channels",
            font=FONTS["body_small"],
            text_color=self._palette.text_secondary
        ).pack(side="left")
        
        self.channels_var = ctk.StringVar(value="Stereo")
        self.channels_menu = ctk.CTkOptionMenu(
            channels_frame,
            variable=self.channels_var,
            values=["Mono", "Stereo"],
            width=120,
            height=32,
            font=FONTS["body_small"]
        )
        self.channels_menu.pack(side="right")
        
        # Separator
        separator2 = ctk.CTkFrame(inner_frame, height=1, fg_color=self._palette.surface_border)
        separator2.pack(fill="x", pady=20)
        
        # Output File
        output_header = ctk.CTkLabel(
            inner_frame,
            text="Output",
            font=FONTS["subheading"],
            text_color=self._palette.text_primary,
            anchor="w"
        )
        output_header.pack(fill="x", pady=(0, 10))
        
        # Recording name
        self.recording_name_var = ctk.StringVar(value="recording")
        self.recording_name_entry = ctk.CTkEntry(
            inner_frame,
            textvariable=self.recording_name_var,
            placeholder_text="Recording name...",
            height=36,
            font=FONTS["body"]
        )
        self.recording_name_entry.pack(fill="x", pady=(0, 10))
        
        # Output directory
        dir_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        dir_frame.pack(fill="x")
        
        self.output_dir_var = ctk.StringVar(
            value=str(self.settings_manager.get_output_directory())
        )
        
        self.output_dir_entry = ctk.CTkEntry(
            dir_frame,
            textvariable=self.output_dir_var,
            height=36,
            font=FONTS["body_small"],
            state="readonly"
        )
        self.output_dir_entry.pack(side="left", fill="x", expand=True, padx=(0, 5))
        
        browse_btn = ctk.CTkButton(
            dir_frame,
            text="📁",
            width=36,
            height=36,
            font=("Segoe UI Emoji", 14),
            command=self._browse_output_dir
        )
        browse_btn.pack(side="right")
    
    def _create_center_panel(self):
        """Create the center recording panel."""
        self.center_panel = ctk.CTkFrame(
            self.content_frame,
            fg_color=self._palette.surface,
            corner_radius=12
        )
        self.center_panel.pack(side="left", fill="both", expand=True, padx=(0, 15))
        
        inner_frame = ctk.CTkFrame(self.center_panel, fg_color="transparent")
        inner_frame.pack(fill="both", expand=True, padx=20, pady=20)
        
        # Timer Display
        self.timer = RecordingTimer(inner_frame, palette=self._palette)
        self.timer.pack(pady=(20, 30))
        
        # VU Meter
        meter_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        meter_frame.pack(fill="x", pady=(0, 20))
        
        ctk.CTkLabel(
            meter_frame,
            text="Input Level",
            font=FONTS["body_small"],
            text_color=self._palette.text_secondary
        ).pack(anchor="w", pady=(0, 5))
        
        self.vu_meter = StereoVUMeter(
            meter_frame,
            width=400,
            height=50,
            palette=self._palette
        )
        self.vu_meter.pack(fill="x")
        
        # Waveform Display
        waveform_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        waveform_frame.pack(fill="both", expand=True, pady=(0, 20))
        
        ctk.CTkLabel(
            waveform_frame,
            text="Waveform",
            font=FONTS["body_small"],
            text_color=self._palette.text_secondary
        ).pack(anchor="w", pady=(0, 5))
        
        self.waveform = WaveformDisplay(
            waveform_frame,
            width=400,
            height=120,
            palette=self._palette
        )
        self.waveform.pack(fill="both", expand=True)
        
        # Control Buttons
        controls_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        controls_frame.pack(pady=(0, 10))
        
        # Record button
        self.record_btn = ctk.CTkButton(
            controls_frame,
            text="⏺",
            width=80,
            height=80,
            corner_radius=40,
            fg_color=self._palette.recording,
            hover_color=self._palette.recording_pulse,
            text_color="#FFFFFF",
            font=("Segoe UI Emoji", 32),
            command=self._toggle_recording
        )
        self.record_btn.pack(side="left", padx=10)
        
        # Pause button
        self.pause_btn = ctk.CTkButton(
            controls_frame,
            text="⏸",
            width=60,
            height=60,
            corner_radius=30,
            fg_color=self._palette.surface_border,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary,
            font=("Segoe UI Emoji", 24),
            command=self._toggle_pause,
            state="disabled"
        )
        self.pause_btn.pack(side="left", padx=10)
        
        # Stop button
        self.stop_btn = ctk.CTkButton(
            controls_frame,
            text="⏹",
            width=60,
            height=60,
            corner_radius=30,
            fg_color=self._palette.surface_border,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary,
            font=("Segoe UI Emoji", 24),
            command=self._stop_recording,
            state="disabled"
        )
        self.stop_btn.pack(side="left", padx=10)
        
        # Keyboard shortcuts hint
        shortcut_label = ctk.CTkLabel(
            inner_frame,
            text="F9: Record/Stop  •  F10: Pause/Resume",
            font=FONTS["caption"],
            text_color=self._palette.text_muted
        )
        shortcut_label.pack()
    
    def _create_right_panel(self):
        """Create the right library panel."""
        self.right_panel = ctk.CTkFrame(
            self.content_frame,
            fg_color=self._palette.surface,
            corner_radius=12,
            width=320
        )
        self.right_panel.pack(side="right", fill="y")
        self.right_panel.pack_propagate(False)
        
        inner_frame = ctk.CTkFrame(self.right_panel, fg_color="transparent")
        inner_frame.pack(fill="both", expand=True, padx=15, pady=15)
        
        # Library Header
        header_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        header_frame.pack(fill="x", pady=(0, 10))
        
        ctk.CTkLabel(
            header_frame,
            text="Library",
            font=FONTS["subheading"],
            text_color=self._palette.text_primary
        ).pack(side="left")
        
        # Stats
        stats = self.library.get_stats()
        self.stats_label = ctk.CTkLabel(
            header_frame,
            text=f"{stats['total_recordings']} recordings",
            font=FONTS["caption"],
            text_color=self._palette.text_muted
        )
        self.stats_label.pack(side="right")
        
        # Search
        self.library_search_var = ctk.StringVar()
        self.library_search_var.trace_add("write", self._on_library_search)
        
        search_entry = ctk.CTkEntry(
            inner_frame,
            textvariable=self.library_search_var,
            placeholder_text="🔍 Search recordings...",
            height=36,
            font=FONTS["body_small"]
        )
        search_entry.pack(fill="x", pady=(0, 10))
        
        # Recordings List
        self.library_frame = ctk.CTkScrollableFrame(
            inner_frame,
            fg_color="transparent"
        )
        self.library_frame.pack(fill="both", expand=True)
        
        self._populate_library()
        
        # Actions
        actions_frame = ctk.CTkFrame(inner_frame, fg_color="transparent")
        actions_frame.pack(fill="x", pady=(10, 0))
        
        open_folder_btn = ctk.CTkButton(
            actions_frame,
            text="📂 Open Folder",
            height=32,
            fg_color=self._palette.bg_tertiary,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_secondary,
            font=FONTS["body_small"],
            command=self._open_recordings_folder
        )
        open_folder_btn.pack(fill="x")
    
    def _setup_callbacks(self):
        """Setup audio engine callbacks."""
        self.audio_engine.set_callbacks(
            on_level_update=self._on_level_update,
            on_state_change=self._on_state_change,
            on_error=self._on_error,
            on_recording_complete=self._on_recording_complete,
            on_waveform_data=self._on_waveform_data
        )
    
    def _bind_shortcuts(self):
        """Bind keyboard shortcuts."""
        self.bind("<F9>", lambda e: self._toggle_recording())
        self.bind("<F10>", lambda e: self._toggle_pause())
        self.bind("<Escape>", lambda e: self._stop_recording())
    
    def _refresh_devices(self):
        """Refresh the device list."""
        self.device_manager.refresh()
        
        devices = []
        for device in self.device_manager.input_devices:
            info = self.device_manager.get_device_info_string(device.id)
            devices.append((device.id, device.full_display_name, info))
        
        self.device_selector.set_devices(devices)
        
        # Try to select preferred device
        preferred = self.settings_manager.audio.preferred_device_name
        if preferred:
            device = self.device_manager.get_device_by_name(preferred)
            if device:
                self.device_selector.select_device(device.id)
        elif self.device_manager.default_input:
            self.device_selector.select_device(self.device_manager.default_input.id)
    
    def _on_device_change(self, device_id: int):
        """Handle device selection change."""
        device = self.device_manager.get_device(device_id)
        if device:
            # Save preference
            self.settings_manager.audio.preferred_device_id = device_id
            self.settings_manager.audio.preferred_device_name = device.name
            self.settings_manager.save()
    
    def _toggle_recording(self):
        """Toggle recording state."""
        if self.audio_engine.is_recording or self.audio_engine.is_paused:
            self._stop_recording()
        else:
            self._start_recording()
    
    def _start_recording(self):
        """Start a new recording."""
        device_id = self.device_selector.get_selected_id()
        if device_id is None:
            messagebox.showwarning("Warning", "Please select an audio device.")
            return
        
        # Generate filename
        name = self.recording_name_var.get() or "recording"
        format_str = self.format_var.get().lower()
        filepath = self.settings_manager.generate_filename(name, f".{format_str}")
        
        # Create config
        config = RecordingConfig(
            device_id=device_id,
            sample_rate=int(self.sample_rate_var.get()),
            channels=2 if self.channels_var.get() == "Stereo" else 1,
            format=AudioFormat(format_str),
            output_path=filepath
        )
        
        # Start recording
        if self.audio_engine.start_recording(config):
            self.waveform.clear()
            self._update_controls_state(recording=True)
    
    def _stop_recording(self):
        """Stop the current recording."""
        self.audio_engine.stop_recording()
    
    def _toggle_pause(self):
        """Toggle pause state."""
        if self.audio_engine.is_paused:
            self.audio_engine.resume_recording()
            self.pause_btn.configure(text="⏸")
            self.timer.set_paused(False)
        elif self.audio_engine.is_recording:
            self.audio_engine.pause_recording()
            self.pause_btn.configure(text="▶")
            self.timer.set_paused(True)
    
    def _update_controls_state(self, recording: bool):
        """Update control button states."""
        if recording:
            self.record_btn.configure(
                text="⏺",
                fg_color=self._palette.recording
            )
            self.pause_btn.configure(state="normal")
            self.stop_btn.configure(state="normal")
            self.device_selector.filter_entry.configure(state="disabled")
            self.device_selector.device_combo.configure(state="disabled")
            self.sample_rate_menu.configure(state="disabled")
            self.format_menu.configure(state="disabled")
            self.channels_menu.configure(state="disabled")
        else:
            self.record_btn.configure(
                text="⏺",
                fg_color=self._palette.recording
            )
            self.pause_btn.configure(state="disabled", text="⏸")
            self.stop_btn.configure(state="disabled")
            self.device_selector.filter_entry.configure(state="normal")
            self.device_selector.device_combo.configure(state="readonly")
            self.sample_rate_menu.configure(state="normal")
            self.format_menu.configure(state="normal")
            self.channels_menu.configure(state="normal")
    
    def _on_level_update(self, peak: float, rms: float):
        """Handle level update from audio engine."""
        # Use peak for both channels as approximation
        self.after(0, lambda: self.vu_meter.set_levels(peak, peak))
    
    def _on_state_change(self, state: RecordingState):
        """Handle state change from audio engine."""
        def update():
            if state == RecordingState.RECORDING:
                self.timer.set_recording(True)
                self._update_controls_state(recording=True)
            elif state == RecordingState.PAUSED:
                self.timer.set_paused(True)
            elif state == RecordingState.IDLE:
                self.timer.reset()
                self.vu_meter.reset()
                self._update_controls_state(recording=False)
        
        self.after(0, update)
    
    def _on_error(self, message: str):
        """Handle error from audio engine."""
        self.after(0, lambda: messagebox.showerror("Recording Error", message))
    
    def _on_recording_complete(self, filepath: Path, stats):
        """Handle recording completion."""
        def update():
            # Add to library
            self.library.add_entry(
                filepath=filepath,
                duration=stats.duration,
                sample_rate=int(self.sample_rate_var.get()),
                channels=2 if self.channels_var.get() == "Stereo" else 1,
                format=self.format_var.get().lower(),
                peak_level=stats.peak_level,
                rms_level=stats.rms_level
            )
            
            # Add to recent files
            self.settings_manager.add_recent_file(str(filepath))
            
            # Refresh library display
            self._populate_library()
            
            # Show success message
            size_str = f"{stats.file_size / 1024 / 1024:.2f} MB"
            duration_str = f"{stats.duration:.1f}s"
            messagebox.showinfo(
                "Recording Complete",
                f"Saved: {filepath.name}\n\nDuration: {duration_str}\nSize: {size_str}"
            )
        
        self.after(0, update)
    
    def _on_waveform_data(self, data):
        """Handle waveform data from audio engine."""
        self.after(0, lambda: self.waveform.add_data(data))
    
    def _update_loop(self):
        """Main update loop for UI refresh."""
        # Update timer if recording
        if self.audio_engine.is_recording or self.audio_engine.is_paused:
            stats = self.audio_engine.stats
            self.timer.set_time(stats.duration)
            self.timer.set_file_size(stats.samples_recorded * 4)  # Approximate
            self.timer.blink()
        
        # Schedule next update
        self.after(100, self._update_loop)
    
    def _populate_library(self):
        """Populate the library list."""
        # Clear existing
        for widget in self.library_frame.winfo_children():
            widget.destroy()
        
        # Get entries (filtered if search active)
        query = self.library_search_var.get()
        entries = self.library.search(query=query) if query else self.library.entries
        
        # Update stats
        stats = self.library.get_stats()
        self.stats_label.configure(text=f"{stats['total_recordings']} recordings")
        
        # Create entry widgets
        for entry in entries[:50]:  # Limit to 50 for performance
            self._create_library_entry(entry)
        
        if not entries:
            no_results = ctk.CTkLabel(
                self.library_frame,
                text="No recordings found",
                font=FONTS["body_small"],
                text_color=self._palette.text_muted
            )
            no_results.pack(pady=20)
    
    def _create_library_entry(self, entry):
        """Create a library entry widget."""
        frame = ctk.CTkFrame(
            self.library_frame,
            fg_color=self._palette.bg_tertiary,
            corner_radius=8,
            height=60
        )
        frame.pack(fill="x", pady=2)
        frame.pack_propagate(False)
        
        inner = ctk.CTkFrame(frame, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=10, pady=8)
        
        # Info
        info_frame = ctk.CTkFrame(inner, fg_color="transparent")
        info_frame.pack(side="left", fill="both", expand=True)
        
        name_label = ctk.CTkLabel(
            info_frame,
            text=entry.filename,
            font=FONTS["body_small"],
            text_color=self._palette.text_primary,
            anchor="w"
        )
        name_label.pack(fill="x")
        
        meta_text = f"{entry.duration_formatted} • {entry.file_size_formatted} • {entry.format.upper()}"
        meta_label = ctk.CTkLabel(
            info_frame,
            text=meta_text,
            font=FONTS["caption"],
            text_color=self._palette.text_muted,
            anchor="w"
        )
        meta_label.pack(fill="x")
        
        # Actions
        actions_frame = ctk.CTkFrame(inner, fg_color="transparent")
        actions_frame.pack(side="right")
        
        play_btn = ctk.CTkButton(
            actions_frame,
            text="▶",
            width=30,
            height=30,
            corner_radius=15,
            fg_color="transparent",
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_secondary,
            font=("Segoe UI Emoji", 12),
            command=lambda e=entry: self._play_recording(e)
        )
        play_btn.pack(side="left", padx=2)
    
    def _play_recording(self, entry):
        """Play a recording."""
        import os
        filepath = Path(entry.filepath)
        if filepath.exists():
            os.startfile(str(filepath))
        else:
            messagebox.showwarning("File Not Found", f"The file no longer exists:\n{entry.filepath}")
    
    def _on_library_search(self, *args):
        """Handle library search."""
        self._populate_library()
    
    def _open_recordings_folder(self):
        """Open the recordings folder in explorer."""
        import os
        output_dir = self.settings_manager.get_output_directory()
        os.startfile(str(output_dir))
    
    def _browse_output_dir(self):
        """Browse for output directory."""
        directory = filedialog.askdirectory(
            initialdir=self.output_dir_var.get(),
            title="Select Output Directory"
        )
        if directory:
            self.output_dir_var.set(directory)
            self.settings_manager.library.output_directory = directory
            self.settings_manager.save()
    
    def _toggle_theme(self):
        """Toggle between dark and light theme."""
        if self._theme_mode == ThemeMode.DARK:
            self._theme_mode = ThemeMode.LIGHT
            self._palette = LIGHT_PALETTE
            self.theme_btn.configure(text="☀️")
            self.settings_manager.ui.theme = "light"
        else:
            self._theme_mode = ThemeMode.DARK
            self._palette = DARK_PALETTE
            self.theme_btn.configure(text="🌙")
            self.settings_manager.ui.theme = "dark"
        
        self.settings_manager.save()
        self._apply_theme()
    
    def _apply_theme(self):
        """Apply theme to all widgets."""
        if self._theme_mode == ThemeMode.DARK:
            ctk.set_appearance_mode("dark")
        else:
            ctk.set_appearance_mode("light")
        
        self.configure(fg_color=self._palette.bg_primary)
        
        # Update panels
        for panel in [self.left_panel, self.center_panel, self.right_panel]:
            panel.configure(fg_color=self._palette.surface)
        
        # Update control buttons
        self.record_btn.configure(
            fg_color=self._palette.recording,
            hover_color=self._palette.recording_pulse
        )
        self.pause_btn.configure(
            fg_color=self._palette.surface_border,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary
        )
        self.stop_btn.configure(
            fg_color=self._palette.surface_border,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary
        )
        
        # Update theme button
        self.theme_btn.configure(
            fg_color=self._palette.surface,
            hover_color=self._palette.surface_hover,
            text_color=self._palette.text_primary
        )
        
        # Update widgets with palette
        self.timer.update_palette(self._palette)
        self.vu_meter.update_palette(self._palette)
        self.waveform.update_palette(self._palette)
        self.device_selector.update_palette(self._palette)
        
        # Refresh library
        self._populate_library()
    
    def _open_settings(self):
        """Open settings dialog."""
        SettingsDialog(self, self.settings_manager, self._palette)
    
    def _on_close(self):
        """Handle window close."""
        # Stop recording if active
        if self.audio_engine.is_recording:
            if not messagebox.askyesno(
                "Recording in Progress",
                "A recording is in progress. Stop and exit?"
            ):
                return
            self.audio_engine.stop_recording()
            time.sleep(0.5)  # Wait for file to save
        
        # Save window position
        self.settings_manager.ui.window_width = self.winfo_width()
        self.settings_manager.ui.window_height = self.winfo_height()
        self.settings_manager.ui.window_x = self.winfo_x()
        self.settings_manager.ui.window_y = self.winfo_y()
        self.settings_manager.save()
        
        self.destroy()


class SettingsDialog(ctk.CTkToplevel):
    """Settings dialog window."""
    
    def __init__(self, parent, settings_manager: SettingsManager, palette: ColorPalette):
        super().__init__(parent)
        
        self.settings_manager = settings_manager
        self.palette = palette
        
        self.title("Settings")
        self.geometry("500x600")
        self.resizable(False, False)
        
        # Center on parent
        self.transient(parent)
        self.grab_set()
        
        self._create_ui()
    
    def _create_ui(self):
        """Create settings UI."""
        main_frame = ctk.CTkFrame(self, fg_color="transparent")
        main_frame.pack(fill="both", expand=True, padx=20, pady=20)
        
        # Title
        ctk.CTkLabel(
            main_frame,
            text="Settings",
            font=FONTS["heading"],
            text_color=self.palette.text_primary
        ).pack(anchor="w", pady=(0, 20))
        
        # Tabs
        tabview = ctk.CTkTabview(main_frame)
        tabview.pack(fill="both", expand=True)
        
        # Audio tab
        audio_tab = tabview.add("Audio")
        self._create_audio_settings(audio_tab)
        
        # Library tab
        library_tab = tabview.add("Library")
        self._create_library_settings(library_tab)
        
        # Hotkeys tab
        hotkeys_tab = tabview.add("Hotkeys")
        self._create_hotkey_settings(hotkeys_tab)
        
        # About tab
        about_tab = tabview.add("About")
        self._create_about(about_tab)
        
        # Buttons
        btn_frame = ctk.CTkFrame(main_frame, fg_color="transparent")
        btn_frame.pack(fill="x", pady=(20, 0))
        
        ctk.CTkButton(
            btn_frame,
            text="Close",
            command=self.destroy,
            width=100
        ).pack(side="right")
    
    def _create_audio_settings(self, parent):
        """Create audio settings tab."""
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        settings = self.settings_manager.audio
        
        # Default sample rate
        ctk.CTkLabel(frame, text="Default Sample Rate", font=FONTS["body_small"]).pack(anchor="w", pady=(10, 5))
        rate_var = ctk.StringVar(value=str(settings.default_sample_rate))
        ctk.CTkOptionMenu(
            frame,
            variable=rate_var,
            values=["44100", "48000", "96000", "192000"]
        ).pack(fill="x")
        
        # Default format
        ctk.CTkLabel(frame, text="Default Format", font=FONTS["body_small"]).pack(anchor="w", pady=(15, 5))
        format_var = ctk.StringVar(value=settings.default_format.upper())
        ctk.CTkOptionMenu(
            frame,
            variable=format_var,
            values=["WAV", "FLAC", "OGG"]
        ).pack(fill="x")
        
        # Auto normalize
        ctk.CTkLabel(frame, text="Post-Processing", font=FONTS["body_small"]).pack(anchor="w", pady=(15, 5))
        normalize_var = ctk.BooleanVar(value=settings.auto_normalize)
        ctk.CTkSwitch(
            frame,
            text="Auto-normalize recordings",
            variable=normalize_var
        ).pack(anchor="w")
        
        trim_var = ctk.BooleanVar(value=settings.auto_trim_silence)
        ctk.CTkSwitch(
            frame,
            text="Auto-trim silence",
            variable=trim_var
        ).pack(anchor="w", pady=(5, 0))
    
    def _create_library_settings(self, parent):
        """Create library settings tab."""
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        settings = self.settings_manager.library
        
        # Filename template
        ctk.CTkLabel(frame, text="Filename Template", font=FONTS["body_small"]).pack(anchor="w", pady=(10, 5))
        template_var = ctk.StringVar(value=settings.filename_template)
        ctk.CTkEntry(frame, textvariable=template_var).pack(fill="x")
        
        ctk.CTkLabel(
            frame,
            text="Variables: {date}, {time}, {name}, {year}, {month}, {day}",
            font=FONTS["caption"],
            text_color=self.palette.text_muted
        ).pack(anchor="w")
        
        # Organize by date
        ctk.CTkLabel(frame, text="Organization", font=FONTS["body_small"]).pack(anchor="w", pady=(15, 5))
        organize_var = ctk.BooleanVar(value=settings.organize_by_date)
        ctk.CTkSwitch(
            frame,
            text="Organize recordings by date",
            variable=organize_var
        ).pack(anchor="w")
    
    def _create_hotkey_settings(self, parent):
        """Create hotkey settings tab."""
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        settings = self.settings_manager.hotkeys
        
        ctk.CTkLabel(frame, text="Keyboard Shortcuts", font=FONTS["body_small"]).pack(anchor="w", pady=(10, 5))
        
        # Start/Stop
        row1 = ctk.CTkFrame(frame, fg_color="transparent")
        row1.pack(fill="x", pady=5)
        ctk.CTkLabel(row1, text="Start/Stop Recording:", width=200, anchor="w").pack(side="left")
        ctk.CTkLabel(row1, text=settings.start_stop, font=FONTS["mono"]).pack(side="left")
        
        # Pause/Resume
        row2 = ctk.CTkFrame(frame, fg_color="transparent")
        row2.pack(fill="x", pady=5)
        ctk.CTkLabel(row2, text="Pause/Resume:", width=200, anchor="w").pack(side="left")
        ctk.CTkLabel(row2, text=settings.pause_resume, font=FONTS["mono"]).pack(side="left")
        
        # Global hotkeys
        ctk.CTkLabel(frame, text="Global Hotkeys", font=FONTS["body_small"]).pack(anchor="w", pady=(20, 5))
        global_var = ctk.BooleanVar(value=settings.enable_global_hotkeys)
        ctk.CTkSwitch(
            frame,
            text="Enable global hotkeys (works when minimized)",
            variable=global_var
        ).pack(anchor="w")
    
    def _create_about(self, parent):
        """Create about tab."""
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        # Logo
        ctk.CTkLabel(
            frame,
            text="🎙️",
            font=("Segoe UI Emoji", 64)
        ).pack(pady=(20, 10))
        
        ctk.CTkLabel(
            frame,
            text="AudioForge",
            font=FONTS["heading"]
        ).pack()
        
        ctk.CTkLabel(
            frame,
            text="Version 2.0.0",
            font=FONTS["body_small"],
            text_color=self.palette.text_secondary
        ).pack()
        
        ctk.CTkLabel(
            frame,
            text="\nProfessional Audio Recording\nfor Windows",
            font=FONTS["body"],
            text_color=self.palette.text_secondary
        ).pack(pady=20)
        
        ctk.CTkLabel(
            frame,
            text="Supports WAV, FLAC, and OGG formats\nwith real-time visualization",
            font=FONTS["caption"],
            text_color=self.palette.text_muted
        ).pack()
