"""
AudioForge - Core Audio Engine
Handles all audio recording operations with multi-format support.
"""

import sounddevice as sd
import soundfile as sf
import numpy as np
import threading
import queue
import time
from pathlib import Path
from typing import Optional, Callable, Dict, Any
from dataclasses import dataclass, field
from enum import Enum
import json


class RecordingState(Enum):
    IDLE = "idle"
    RECORDING = "recording"
    PAUSED = "paused"
    STOPPING = "stopping"


class AudioFormat(Enum):
    WAV = "wav"
    FLAC = "flac"
    OGG = "ogg"
    
    @property
    def extension(self) -> str:
        return f".{self.value}"
    
    @property
    def subtype(self) -> str:
        subtypes = {
            "wav": "PCM_24",
            "flac": "PCM_24",
            "ogg": "VORBIS"
        }
        return subtypes.get(self.value, "PCM_24")


@dataclass
class RecordingConfig:
    """Configuration for a recording session."""
    device_id: int
    sample_rate: int = 44100
    channels: int = 2
    format: AudioFormat = AudioFormat.WAV
    output_path: Path = field(default_factory=lambda: Path("output.wav"))
    bit_depth: int = 24
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "device_id": self.device_id,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format.value,
            "output_path": str(self.output_path),
            "bit_depth": self.bit_depth
        }


@dataclass
class RecordingStats:
    """Statistics for the current recording."""
    duration: float = 0.0
    peak_level: float = 0.0
    rms_level: float = 0.0
    samples_recorded: int = 0
    file_size: int = 0
    clipping_events: int = 0
    
    def reset(self):
        self.duration = 0.0
        self.peak_level = 0.0
        self.rms_level = 0.0
        self.samples_recorded = 0
        self.file_size = 0
        self.clipping_events = 0


class AudioEngine:
    """
    Core audio recording engine with support for multiple formats,
    real-time monitoring, and audio analysis.
    """
    
    CLIPPING_THRESHOLD = 0.99
    
    def __init__(self):
        self._state = RecordingState.IDLE
        self._config: Optional[RecordingConfig] = None
        self._stats = RecordingStats()
        
        # Threading
        self._audio_queue: queue.Queue = queue.Queue()
        self._recording_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        
        # Callbacks
        self._on_level_update: Optional[Callable[[float, float], None]] = None
        self._on_state_change: Optional[Callable[[RecordingState], None]] = None
        self._on_error: Optional[Callable[[str], None]] = None
        self._on_recording_complete: Optional[Callable[[Path, RecordingStats], None]] = None
        self._on_waveform_data: Optional[Callable[[np.ndarray], None]] = None
        
        # Monitoring
        self._monitor_enabled = False
        self._start_time: Optional[float] = None
        self._waveform_buffer: list = []
        self._waveform_buffer_size = 100  # Number of chunks to keep
        
    @property
    def state(self) -> RecordingState:
        return self._state
    
    @property
    def stats(self) -> RecordingStats:
        return self._stats
    
    @property
    def is_recording(self) -> bool:
        return self._state == RecordingState.RECORDING
    
    @property
    def is_paused(self) -> bool:
        return self._state == RecordingState.PAUSED
    
    def set_callbacks(
        self,
        on_level_update: Optional[Callable[[float, float], None]] = None,
        on_state_change: Optional[Callable[[RecordingState], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        on_recording_complete: Optional[Callable[[Path, RecordingStats], None]] = None,
        on_waveform_data: Optional[Callable[[np.ndarray], None]] = None
    ):
        """Set callback functions for engine events."""
        self._on_level_update = on_level_update
        self._on_state_change = on_state_change
        self._on_error = on_error
        self._on_recording_complete = on_recording_complete
        self._on_waveform_data = on_waveform_data
    
    def _set_state(self, new_state: RecordingState):
        """Update state and notify listeners."""
        self._state = new_state
        if self._on_state_change:
            self._on_state_change(new_state)
    
    def _emit_error(self, message: str):
        """Emit an error to listeners."""
        if self._on_error:
            self._on_error(message)
    
    def start_recording(self, config: RecordingConfig) -> bool:
        """Start a new recording session."""
        if self._state != RecordingState.IDLE:
            self._emit_error("Cannot start recording: Engine is not idle")
            return False
        
        self._config = config
        self._stats.reset()
        self._waveform_buffer.clear()
        self._audio_queue = queue.Queue()
        
        # Ensure output directory exists
        config.output_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Start recording thread
        self._recording_thread = threading.Thread(
            target=self._recording_loop,
            daemon=True
        )
        self._recording_thread.start()
        
        return True
    
    def stop_recording(self) -> bool:
        """Stop the current recording."""
        if self._state not in (RecordingState.RECORDING, RecordingState.PAUSED):
            return False
        
        self._set_state(RecordingState.STOPPING)
        return True
    
    def pause_recording(self) -> bool:
        """Pause the current recording."""
        if self._state != RecordingState.RECORDING:
            return False
        
        self._set_state(RecordingState.PAUSED)
        return True
    
    def resume_recording(self) -> bool:
        """Resume a paused recording."""
        if self._state != RecordingState.PAUSED:
            return False
        
        self._set_state(RecordingState.RECORDING)
        return True
    
    def _audio_callback(self, indata: np.ndarray, frames: int, time_info, status):
        """Callback function for audio input stream."""
        if status:
            print(f"Audio callback status: {status}")
        
        if self._state == RecordingState.PAUSED:
            return
        
        # Calculate levels
        if len(indata) > 0:
            peak = float(np.max(np.abs(indata)))
            rms = float(np.sqrt(np.mean(indata**2)))
            
            self._stats.peak_level = peak
            self._stats.rms_level = rms
            
            # Detect clipping
            if peak >= self.CLIPPING_THRESHOLD:
                self._stats.clipping_events += 1
            
            # Notify level update
            if self._on_level_update:
                self._on_level_update(peak, rms)
            
            # Store waveform data for visualization
            if self._on_waveform_data:
                # Downsample for visualization
                downsampled = indata[::4, 0] if indata.shape[1] > 0 else indata[::4]
                self._on_waveform_data(downsampled.copy())
        
        # Queue data for writing
        self._audio_queue.put(indata.copy())
    
    def _recording_loop(self):
        """Main recording thread loop."""
        config = self._config
        if not config:
            return
        
        try:
            self._set_state(RecordingState.RECORDING)
            self._start_time = time.time()
            
            # Determine subtype based on format
            subtype = config.format.subtype if config.format != AudioFormat.OGG else None
            
            with sf.SoundFile(
                str(config.output_path),
                mode='w',
                samplerate=config.sample_rate,
                channels=config.channels,
                subtype=subtype,
                format=config.format.value.upper() if config.format == AudioFormat.OGG else None
            ) as audio_file:
                
                with sd.InputStream(
                    samplerate=config.sample_rate,
                    device=config.device_id,
                    channels=config.channels,
                    callback=self._audio_callback,
                    blocksize=1024
                ):
                    while self._state in (RecordingState.RECORDING, RecordingState.PAUSED):
                        try:
                            data = self._audio_queue.get(timeout=0.1)
                            if self._state != RecordingState.PAUSED:
                                audio_file.write(data)
                                self._stats.samples_recorded += len(data)
                                self._stats.duration = (
                                    self._stats.samples_recorded / config.sample_rate
                                )
                        except queue.Empty:
                            pass
                    
                    # Drain remaining data
                    while not self._audio_queue.empty():
                        try:
                            data = self._audio_queue.get_nowait()
                            audio_file.write(data)
                            self._stats.samples_recorded += len(data)
                        except queue.Empty:
                            break
            
            # Get final file size
            self._stats.file_size = config.output_path.stat().st_size
            self._stats.duration = self._stats.samples_recorded / config.sample_rate
            
            # Notify completion
            if self._on_recording_complete:
                self._on_recording_complete(config.output_path, self._stats)
            
        except Exception as e:
            self._emit_error(f"Recording error: {str(e)}")
        
        finally:
            self._set_state(RecordingState.IDLE)
    
    def get_input_level(self, device_id: int, duration: float = 0.1) -> float:
        """Get current input level from a device (for monitoring)."""
        try:
            device_info = sd.query_devices(device_id)
            sr = int(device_info['default_samplerate'])
            channels = min(2, device_info['max_input_channels'])
            
            if channels == 0:
                return 0.0
            
            data = sd.rec(
                int(sr * duration),
                samplerate=sr,
                channels=channels,
                device=device_id,
                blocking=True
            )
            
            return float(np.max(np.abs(data)))
        except Exception:
            return 0.0
    
    def test_device(self, device_id: int, sample_rate: int = 44100) -> Dict[str, Any]:
        """Test if a device can be opened with specified settings."""
        result = {
            "success": False,
            "message": "",
            "peak_level": 0.0,
            "has_signal": False
        }
        
        try:
            device_info = sd.query_devices(device_id)
            channels = min(2, device_info['max_input_channels'])
            
            if channels == 0:
                result["message"] = "Device has no input channels"
                return result
            
            # Try to record a short sample
            data = sd.rec(
                int(sample_rate * 0.5),
                samplerate=sample_rate,
                channels=channels,
                device=device_id,
                blocking=True
            )
            
            peak = float(np.max(np.abs(data)))
            result["success"] = True
            result["peak_level"] = peak
            result["has_signal"] = peak > 0.01
            result["message"] = "Device working" + (" (signal detected)" if peak > 0.01 else " (no signal)")
            
        except Exception as e:
            result["message"] = str(e)
        
        return result
