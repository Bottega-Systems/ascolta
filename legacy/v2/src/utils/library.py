"""
AudioForge - Recording Library Manager
Manages recorded audio files with metadata.
"""

import json
import os
from pathlib import Path
from typing import List, Optional, Dict, Any
from dataclasses import dataclass, asdict, field
from datetime import datetime
import threading


@dataclass
class RecordingEntry:
    """A single recording in the library."""
    id: str
    filename: str
    filepath: str
    created_at: str
    duration: float = 0.0
    sample_rate: int = 44100
    channels: int = 2
    format: str = "wav"
    file_size: int = 0
    peak_level: float = 0.0
    rms_level: float = 0.0
    tags: List[str] = field(default_factory=list)
    notes: str = ""
    favorite: bool = False
    
    @property
    def duration_formatted(self) -> str:
        mins, secs = divmod(int(self.duration), 60)
        hours, mins = divmod(mins, 60)
        if hours > 0:
            return f"{hours:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"
    
    @property
    def file_size_formatted(self) -> str:
        size = self.file_size
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"
    
    @property
    def created_date(self) -> str:
        try:
            dt = datetime.fromisoformat(self.created_at)
            return dt.strftime("%Y-%m-%d")
        except:
            return self.created_at
    
    @property
    def created_time(self) -> str:
        try:
            dt = datetime.fromisoformat(self.created_at)
            return dt.strftime("%H:%M:%S")
        except:
            return ""
    
    @property
    def exists(self) -> bool:
        return Path(self.filepath).exists()
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'RecordingEntry':
        return cls(**data)


class RecordingLibrary:
    """
    Manages the recording library database.
    """
    
    LIBRARY_FILENAME = "library.json"
    
    def __init__(self, library_dir: Path):
        self.library_dir = library_dir
        self.library_file = library_dir / self.LIBRARY_FILENAME
        self._entries: Dict[str, RecordingEntry] = {}
        self._lock = threading.Lock()
        
        # Ensure directory exists
        library_dir.mkdir(parents=True, exist_ok=True)
        
        # Load existing library
        self.load()
    
    @property
    def entries(self) -> List[RecordingEntry]:
        """Get all entries sorted by creation date (newest first)."""
        with self._lock:
            sorted_entries = sorted(
                self._entries.values(),
                key=lambda e: e.created_at,
                reverse=True
            )
            return sorted_entries
    
    @property
    def count(self) -> int:
        return len(self._entries)
    
    @property
    def total_duration(self) -> float:
        return sum(e.duration for e in self._entries.values())
    
    @property
    def total_size(self) -> int:
        return sum(e.file_size for e in self._entries.values())
    
    def load(self) -> bool:
        """Load library from disk."""
        try:
            if self.library_file.exists():
                with open(self.library_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                
                with self._lock:
                    self._entries.clear()
                    for entry_data in data.get("entries", []):
                        try:
                            entry = RecordingEntry.from_dict(entry_data)
                            self._entries[entry.id] = entry
                        except Exception as e:
                            print(f"Error loading entry: {e}")
                
                return True
        except Exception as e:
            print(f"Error loading library: {e}")
        
        return False
    
    def save(self) -> bool:
        """Save library to disk."""
        try:
            with self._lock:
                data = {
                    "version": 1,
                    "entries": [e.to_dict() for e in self._entries.values()]
                }
            
            with open(self.library_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
            
            return True
        except Exception as e:
            print(f"Error saving library: {e}")
            return False
    
    def add_entry(
        self,
        filepath: Path,
        duration: float = 0.0,
        sample_rate: int = 44100,
        channels: int = 2,
        format: str = "wav",
        peak_level: float = 0.0,
        rms_level: float = 0.0
    ) -> RecordingEntry:
        """Add a new recording to the library."""
        import uuid
        
        entry = RecordingEntry(
            id=str(uuid.uuid4()),
            filename=filepath.name,
            filepath=str(filepath),
            created_at=datetime.now().isoformat(),
            duration=duration,
            sample_rate=sample_rate,
            channels=channels,
            format=format,
            file_size=filepath.stat().st_size if filepath.exists() else 0,
            peak_level=peak_level,
            rms_level=rms_level
        )
        
        with self._lock:
            self._entries[entry.id] = entry
        
        self.save()
        return entry
    
    def get_entry(self, entry_id: str) -> Optional[RecordingEntry]:
        """Get an entry by ID."""
        return self._entries.get(entry_id)
    
    def update_entry(self, entry: RecordingEntry):
        """Update an existing entry."""
        with self._lock:
            if entry.id in self._entries:
                self._entries[entry.id] = entry
        
        self.save()
    
    def delete_entry(self, entry_id: str, delete_file: bool = False) -> bool:
        """Delete an entry from the library."""
        with self._lock:
            if entry_id not in self._entries:
                return False
            
            entry = self._entries[entry_id]
            
            if delete_file:
                try:
                    filepath = Path(entry.filepath)
                    if filepath.exists():
                        filepath.unlink()
                except Exception as e:
                    print(f"Error deleting file: {e}")
            
            del self._entries[entry_id]
        
        self.save()
        return True
    
    def search(
        self,
        query: str = "",
        tags: Optional[List[str]] = None,
        favorites_only: bool = False,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None
    ) -> List[RecordingEntry]:
        """Search entries with filters."""
        results = []
        
        for entry in self._entries.values():
            # Text search
            if query:
                query_lower = query.lower()
                if not (
                    query_lower in entry.filename.lower() or
                    query_lower in entry.notes.lower() or
                    any(query_lower in tag.lower() for tag in entry.tags)
                ):
                    continue
            
            # Tag filter
            if tags:
                if not any(tag in entry.tags for tag in tags):
                    continue
            
            # Favorites filter
            if favorites_only and not entry.favorite:
                continue
            
            # Date range filter
            if date_from or date_to:
                try:
                    entry_date = datetime.fromisoformat(entry.created_at)
                    if date_from and entry_date < date_from:
                        continue
                    if date_to and entry_date > date_to:
                        continue
                except:
                    pass
            
            results.append(entry)
        
        # Sort by creation date
        results.sort(key=lambda e: e.created_at, reverse=True)
        return results
    
    def get_all_tags(self) -> List[str]:
        """Get all unique tags in the library."""
        tags = set()
        for entry in self._entries.values():
            tags.update(entry.tags)
        return sorted(tags)
    
    def cleanup_missing(self) -> int:
        """Remove entries for files that no longer exist."""
        missing_ids = []
        
        with self._lock:
            for entry_id, entry in self._entries.items():
                if not Path(entry.filepath).exists():
                    missing_ids.append(entry_id)
            
            for entry_id in missing_ids:
                del self._entries[entry_id]
        
        if missing_ids:
            self.save()
        
        return len(missing_ids)
    
    def scan_directory(self, directory: Optional[Path] = None) -> int:
        """Scan directory for audio files not in library."""
        scan_dir = directory or self.library_dir
        
        # Known audio extensions
        extensions = {'.wav', '.flac', '.ogg', '.mp3', '.m4a', '.aac'}
        
        # Get existing filepaths
        existing_paths = {entry.filepath for entry in self._entries.values()}
        
        added = 0
        
        for filepath in scan_dir.rglob("*"):
            if filepath.suffix.lower() in extensions:
                if str(filepath) not in existing_paths:
                    # Add to library
                    try:
                        self.add_entry(
                            filepath=filepath,
                            format=filepath.suffix[1:].lower()
                        )
                        added += 1
                    except Exception as e:
                        print(f"Error adding {filepath}: {e}")
        
        return added
    
    def get_stats(self) -> Dict[str, Any]:
        """Get library statistics."""
        total_duration = self.total_duration
        hours, remainder = divmod(int(total_duration), 3600)
        minutes, seconds = divmod(remainder, 60)
        
        return {
            "total_recordings": self.count,
            "total_duration": total_duration,
            "total_duration_formatted": f"{hours}h {minutes}m {seconds}s",
            "total_size": self.total_size,
            "total_size_formatted": self._format_size(self.total_size),
            "unique_tags": len(self.get_all_tags()),
            "favorites": len([e for e in self._entries.values() if e.favorite])
        }
    
    @staticmethod
    def _format_size(size: int) -> str:
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"
