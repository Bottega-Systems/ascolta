"""
AudioForge - Audio Processor
Post-processing capabilities for recorded audio.
"""

import numpy as np
import soundfile as sf
from pathlib import Path
from typing import Optional, Tuple, Dict, Any
from dataclasses import dataclass
from enum import Enum
import threading


class NormalizationMode(Enum):
    PEAK = "peak"
    RMS = "rms"
    LUFS = "lufs"


@dataclass
class AudioMetadata:
    """Metadata for an audio file."""
    path: Path
    duration: float
    sample_rate: int
    channels: int
    format: str
    subtype: str
    file_size: int
    peak_level: float
    rms_level: float
    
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
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "duration": self.duration,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format,
            "subtype": self.subtype,
            "file_size": self.file_size,
            "peak_level": self.peak_level,
            "rms_level": self.rms_level
        }


class AudioProcessor:
    """
    Audio processing utilities for post-recording operations.
    """
    
    @staticmethod
    def analyze_file(file_path: Path) -> Optional[AudioMetadata]:
        """Analyze an audio file and return its metadata."""
        try:
            info = sf.info(str(file_path))
            data, sr = sf.read(str(file_path))
            
            # Calculate levels
            peak = float(np.max(np.abs(data)))
            rms = float(np.sqrt(np.mean(data**2)))
            
            return AudioMetadata(
                path=file_path,
                duration=info.duration,
                sample_rate=info.samplerate,
                channels=info.channels,
                format=info.format,
                subtype=info.subtype,
                file_size=file_path.stat().st_size,
                peak_level=peak,
                rms_level=rms
            )
        except Exception as e:
            print(f"Error analyzing file: {e}")
            return None
    
    @staticmethod
    def get_waveform_data(
        file_path: Path,
        num_points: int = 1000
    ) -> Optional[np.ndarray]:
        """
        Get downsampled waveform data for visualization.
        Returns a 1D array of peak values suitable for drawing.
        """
        try:
            data, sr = sf.read(str(file_path))
            
            # Convert to mono if stereo
            if len(data.shape) > 1:
                data = np.mean(data, axis=1)
            
            # Downsample to num_points
            if len(data) > num_points:
                chunk_size = len(data) // num_points
                # Get max absolute value for each chunk
                waveform = np.array([
                    np.max(np.abs(data[i:i+chunk_size]))
                    for i in range(0, len(data) - chunk_size, chunk_size)
                ])
                return waveform[:num_points]
            else:
                return np.abs(data)
                
        except Exception as e:
            print(f"Error getting waveform: {e}")
            return None
    
    @staticmethod
    def normalize(
        input_path: Path,
        output_path: Optional[Path] = None,
        target_level: float = -1.0,
        mode: NormalizationMode = NormalizationMode.PEAK
    ) -> Optional[Path]:
        """
        Normalize audio to a target level.
        
        Args:
            input_path: Source audio file
            output_path: Destination (if None, overwrites input)
            target_level: Target level in dB (e.g., -1.0 for -1dB)
            mode: Normalization mode (peak, rms, or lufs)
        
        Returns:
            Path to normalized file or None on error
        """
        try:
            data, sr = sf.read(str(input_path))
            info = sf.info(str(input_path))
            
            # Calculate current level
            if mode == NormalizationMode.PEAK:
                current_level = np.max(np.abs(data))
            elif mode == NormalizationMode.RMS:
                current_level = np.sqrt(np.mean(data**2))
            else:  # LUFS - simplified approximation
                current_level = np.sqrt(np.mean(data**2))
            
            if current_level == 0:
                return None
            
            # Calculate gain
            target_linear = 10 ** (target_level / 20)
            gain = target_linear / current_level
            
            # Apply gain
            normalized = data * gain
            
            # Clip to prevent overflow
            normalized = np.clip(normalized, -1.0, 1.0)
            
            # Write output
            out = output_path or input_path
            sf.write(str(out), normalized, sr, subtype=info.subtype)
            
            return out
            
        except Exception as e:
            print(f"Error normalizing: {e}")
            return None
    
    @staticmethod
    def trim_silence(
        input_path: Path,
        output_path: Optional[Path] = None,
        threshold_db: float = -50.0,
        min_silence_duration: float = 0.1
    ) -> Optional[Path]:
        """
        Trim silence from the beginning and end of audio.
        
        Args:
            input_path: Source audio file
            output_path: Destination (if None, overwrites input)
            threshold_db: Silence threshold in dB
            min_silence_duration: Minimum duration to consider as silence
        
        Returns:
            Path to trimmed file or None on error
        """
        try:
            data, sr = sf.read(str(input_path))
            info = sf.info(str(input_path))
            
            threshold = 10 ** (threshold_db / 20)
            min_samples = int(min_silence_duration * sr)
            
            # Convert to mono for analysis
            if len(data.shape) > 1:
                mono = np.mean(data, axis=1)
            else:
                mono = data
            
            # Find start (first non-silent sample)
            abs_data = np.abs(mono)
            above_threshold = abs_data > threshold
            
            # Find first True value
            start_idx = 0
            for i, val in enumerate(above_threshold):
                if val:
                    start_idx = max(0, i - min_samples)
                    break
            
            # Find end (last non-silent sample)
            end_idx = len(mono)
            for i in range(len(above_threshold) - 1, -1, -1):
                if above_threshold[i]:
                    end_idx = min(len(mono), i + min_samples)
                    break
            
            # Trim
            if len(data.shape) > 1:
                trimmed = data[start_idx:end_idx, :]
            else:
                trimmed = data[start_idx:end_idx]
            
            # Write output
            out = output_path or input_path
            sf.write(str(out), trimmed, sr, subtype=info.subtype)
            
            return out
            
        except Exception as e:
            print(f"Error trimming: {e}")
            return None
    
    @staticmethod
    def apply_fade(
        input_path: Path,
        output_path: Optional[Path] = None,
        fade_in_duration: float = 0.0,
        fade_out_duration: float = 0.0,
        fade_type: str = "linear"
    ) -> Optional[Path]:
        """
        Apply fade in/out to audio.
        
        Args:
            input_path: Source audio file
            output_path: Destination (if None, overwrites input)
            fade_in_duration: Fade in duration in seconds
            fade_out_duration: Fade out duration in seconds
            fade_type: "linear", "exponential", or "logarithmic"
        
        Returns:
            Path to processed file or None on error
        """
        try:
            data, sr = sf.read(str(input_path))
            info = sf.info(str(input_path))
            
            def create_fade_curve(length: int, fade_type: str, fade_in: bool) -> np.ndarray:
                if length == 0:
                    return np.array([])
                
                t = np.linspace(0, 1, length)
                
                if fade_type == "exponential":
                    curve = t ** 2
                elif fade_type == "logarithmic":
                    curve = np.sqrt(t)
                else:  # linear
                    curve = t
                
                if not fade_in:
                    curve = curve[::-1]
                
                return curve
            
            # Apply fade in
            if fade_in_duration > 0:
                fade_samples = int(fade_in_duration * sr)
                fade_curve = create_fade_curve(fade_samples, fade_type, True)
                
                if len(data.shape) > 1:
                    for ch in range(data.shape[1]):
                        data[:fade_samples, ch] *= fade_curve
                else:
                    data[:fade_samples] *= fade_curve
            
            # Apply fade out
            if fade_out_duration > 0:
                fade_samples = int(fade_out_duration * sr)
                fade_curve = create_fade_curve(fade_samples, fade_type, False)
                
                if len(data.shape) > 1:
                    for ch in range(data.shape[1]):
                        data[-fade_samples:, ch] *= fade_curve
                else:
                    data[-fade_samples:] *= fade_curve
            
            # Write output
            out = output_path or input_path
            sf.write(str(out), data, sr, subtype=info.subtype)
            
            return out
            
        except Exception as e:
            print(f"Error applying fade: {e}")
            return None
    
    @staticmethod
    def convert_format(
        input_path: Path,
        output_path: Path,
        sample_rate: Optional[int] = None
    ) -> Optional[Path]:
        """
        Convert audio to a different format.
        
        Args:
            input_path: Source audio file
            output_path: Destination with desired format extension
            sample_rate: Optional new sample rate
        
        Returns:
            Path to converted file or None on error
        """
        try:
            data, sr = sf.read(str(input_path))
            
            # Resample if needed
            if sample_rate and sample_rate != sr:
                # Simple resampling using linear interpolation
                # For production, use librosa or scipy for better quality
                duration = len(data) / sr
                new_length = int(duration * sample_rate)
                
                if len(data.shape) > 1:
                    resampled = np.zeros((new_length, data.shape[1]))
                    for ch in range(data.shape[1]):
                        resampled[:, ch] = np.interp(
                            np.linspace(0, len(data) - 1, new_length),
                            np.arange(len(data)),
                            data[:, ch]
                        )
                else:
                    resampled = np.interp(
                        np.linspace(0, len(data) - 1, new_length),
                        np.arange(len(data)),
                        data
                    )
                
                data = resampled
                sr = sample_rate
            
            # Determine subtype based on extension
            ext = output_path.suffix.lower()
            subtypes = {
                '.wav': 'PCM_24',
                '.flac': 'PCM_24',
                '.ogg': 'VORBIS'
            }
            subtype = subtypes.get(ext, 'PCM_16')
            
            sf.write(str(output_path), data, sr, subtype=subtype)
            
            return output_path
            
        except Exception as e:
            print(f"Error converting: {e}")
            return None
    
    @staticmethod
    def get_spectrum_data(
        file_path: Path,
        fft_size: int = 2048
    ) -> Optional[Tuple[np.ndarray, np.ndarray]]:
        """
        Get frequency spectrum data for visualization.
        
        Returns:
            Tuple of (frequencies, magnitudes) or None on error
        """
        try:
            data, sr = sf.read(str(file_path))
            
            # Convert to mono
            if len(data.shape) > 1:
                data = np.mean(data, axis=1)
            
            # Get middle section for analysis
            start = len(data) // 4
            end = start + fft_size
            segment = data[start:end]
            
            # Apply window
            window = np.hanning(len(segment))
            windowed = segment * window
            
            # FFT
            spectrum = np.fft.rfft(windowed)
            magnitudes = np.abs(spectrum) / len(segment)
            frequencies = np.fft.rfftfreq(len(segment), 1/sr)
            
            # Convert to dB
            magnitudes_db = 20 * np.log10(magnitudes + 1e-10)
            
            return frequencies, magnitudes_db
            
        except Exception as e:
            print(f"Error getting spectrum: {e}")
            return None
