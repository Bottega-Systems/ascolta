"""
AudioForge - Settings Manager
Persistent configuration and preferences.
"""

import json
from pathlib import Path
from typing import Any, Dict, Optional
from dataclasses import dataclass, field, asdict
from enum import Enum


class ThemeMode(Enum):
    DARK = "dark"
    LIGHT = "light"
    SYSTEM = "system"


@dataclass
class AudioSettings:
    """Audio recording settings."""
    default_sample_rate: int = 44100
    default_channels: int = 2
    default_format: str = "wav"
    default_bit_depth: int = 24
    preferred_device_id: Optional[int] = None
    preferred_device_name: str = ""
    auto_normalize: bool = False
    normalize_target_db: float = -1.0
    auto_trim_silence: bool = False
    silence_threshold_db: float = -50.0


@dataclass
class UISettings:
    """User interface settings."""
    theme: str = "dark"
    window_width: int = 1200
    window_height: int = 800
    window_x: Optional[int] = None
    window_y: Optional[int] = None
    show_waveform: bool = True
    show_stereo_meter: bool = True
    compact_mode: bool = False


@dataclass
class LibrarySettings:
    """Recording library settings."""
    output_directory: str = "Recordings"
    filename_template: str = "{date}_{time}_{name}"
    organize_by_date: bool = True
    auto_open_folder: bool = False


@dataclass 
class HotkeySettings:
    """Keyboard shortcut settings."""
    start_stop: str = "F9"
    pause_resume: str = "F10"
    enable_global_hotkeys: bool = True


@dataclass
class Settings:
    """Complete application settings."""
    audio: AudioSettings = field(default_factory=AudioSettings)
    ui: UISettings = field(default_factory=UISettings)
    library: LibrarySettings = field(default_factory=LibrarySettings)
    hotkeys: HotkeySettings = field(default_factory=HotkeySettings)
    
    # Recent files
    recent_files: list = field(default_factory=list)
    max_recent_files: int = 20


class SettingsManager:
    """
    Manages application settings persistence.
    """
    
    DEFAULT_CONFIG_DIR = Path.home() / ".audioforge"
    CONFIG_FILENAME = "config.json"
    
    def __init__(self, config_dir: Optional[Path] = None):
        self.config_dir = config_dir or self.DEFAULT_CONFIG_DIR
        self.config_file = self.config_dir / self.CONFIG_FILENAME
        self._settings: Settings = Settings()
        
        # Ensure config directory exists
        self.config_dir.mkdir(parents=True, exist_ok=True)
        
        # Load existing settings
        self.load()
    
    @property
    def settings(self) -> Settings:
        return self._settings
    
    @property
    def audio(self) -> AudioSettings:
        return self._settings.audio
    
    @property
    def ui(self) -> UISettings:
        return self._settings.ui
    
    @property
    def library(self) -> LibrarySettings:
        return self._settings.library
    
    @property
    def hotkeys(self) -> HotkeySettings:
        return self._settings.hotkeys
    
    def load(self) -> bool:
        """Load settings from disk."""
        try:
            if self.config_file.exists():
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                
                self._settings = self._dict_to_settings(data)
                return True
        except Exception as e:
            print(f"Error loading settings: {e}")
        
        return False
    
    def save(self) -> bool:
        """Save settings to disk."""
        try:
            data = self._settings_to_dict(self._settings)
            
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
            
            return True
        except Exception as e:
            print(f"Error saving settings: {e}")
            return False
    
    def _settings_to_dict(self, settings: Settings) -> Dict[str, Any]:
        """Convert Settings to dictionary."""
        return {
            "audio": asdict(settings.audio),
            "ui": asdict(settings.ui),
            "library": asdict(settings.library),
            "hotkeys": asdict(settings.hotkeys),
            "recent_files": settings.recent_files,
            "max_recent_files": settings.max_recent_files
        }
    
    def _dict_to_settings(self, data: Dict[str, Any]) -> Settings:
        """Convert dictionary to Settings."""
        settings = Settings()
        
        if "audio" in data:
            for key, value in data["audio"].items():
                if hasattr(settings.audio, key):
                    setattr(settings.audio, key, value)
        
        if "ui" in data:
            for key, value in data["ui"].items():
                if hasattr(settings.ui, key):
                    setattr(settings.ui, key, value)
        
        if "library" in data:
            for key, value in data["library"].items():
                if hasattr(settings.library, key):
                    setattr(settings.library, key, value)
        
        if "hotkeys" in data:
            for key, value in data["hotkeys"].items():
                if hasattr(settings.hotkeys, key):
                    setattr(settings.hotkeys, key, value)
        
        if "recent_files" in data:
            settings.recent_files = data["recent_files"]
        
        if "max_recent_files" in data:
            settings.max_recent_files = data["max_recent_files"]
        
        return settings
    
    def reset_to_defaults(self):
        """Reset all settings to defaults."""
        self._settings = Settings()
        self.save()
    
    def add_recent_file(self, file_path: str):
        """Add a file to recent files list."""
        # Remove if already exists
        if file_path in self._settings.recent_files:
            self._settings.recent_files.remove(file_path)
        
        # Add to front
        self._settings.recent_files.insert(0, file_path)
        
        # Trim to max
        self._settings.recent_files = self._settings.recent_files[:self._settings.max_recent_files]
        
        self.save()
    
    def get_output_directory(self) -> Path:
        """Get the output directory path, creating if needed."""
        output_dir = Path(self._settings.library.output_directory)
        
        # If relative, make it relative to config dir
        if not output_dir.is_absolute():
            output_dir = self.config_dir / output_dir
        
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir
    
    def generate_filename(self, name: str = "recording", extension: str = ".wav") -> Path:
        """Generate a unique filename based on template."""
        from datetime import datetime
        
        now = datetime.now()
        
        filename = self._settings.library.filename_template.format(
            date=now.strftime("%Y-%m-%d"),
            time=now.strftime("%H-%M-%S"),
            name=name,
            year=now.strftime("%Y"),
            month=now.strftime("%m"),
            day=now.strftime("%d"),
            hour=now.strftime("%H"),
            minute=now.strftime("%M"),
            second=now.strftime("%S")
        )
        
        output_dir = self.get_output_directory()
        
        # Organize by date if enabled
        if self._settings.library.organize_by_date:
            date_dir = output_dir / now.strftime("%Y-%m-%d")
            date_dir.mkdir(parents=True, exist_ok=True)
            output_dir = date_dir
        
        # Ensure extension
        if not extension.startswith('.'):
            extension = f'.{extension}'
        
        filepath = output_dir / f"{filename}{extension}"
        
        # Handle duplicates
        counter = 1
        while filepath.exists():
            filepath = output_dir / f"{filename}_{counter}{extension}"
            counter += 1
        
        return filepath
