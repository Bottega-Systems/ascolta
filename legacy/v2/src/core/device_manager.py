"""
AudioForge - Device Manager
Handles audio device discovery and management.
"""

import sounddevice as sd
from typing import List, Dict, Any, Optional
from dataclasses import dataclass
from enum import Enum


class HostAPI(Enum):
    """Audio host APIs available on Windows."""
    MME = "MME"
    WASAPI = "Windows WASAPI"
    DIRECTSOUND = "Windows DirectSound"
    WDM_KS = "Windows WDM-KS"
    ASIO = "ASIO"
    UNKNOWN = "Unknown"


@dataclass
class AudioDevice:
    """Represents an audio input/output device."""
    id: int
    name: str
    host_api: str
    host_api_index: int
    max_input_channels: int
    max_output_channels: int
    default_sample_rate: float
    is_default_input: bool = False
    is_default_output: bool = False
    
    @property
    def is_input(self) -> bool:
        return self.max_input_channels > 0
    
    @property
    def is_output(self) -> bool:
        return self.max_output_channels > 0
    
    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.host_api})"
    
    @property
    def full_display_name(self) -> str:
        channels = f"In: {self.max_input_channels}"
        if self.max_output_channels > 0:
            channels += f", Out: {self.max_output_channels}"
        default = " ⭐" if self.is_default_input else ""
        return f"[{self.id}] {self.name} ({self.host_api}) - {channels}{default}"
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "host_api": self.host_api,
            "max_input_channels": self.max_input_channels,
            "max_output_channels": self.max_output_channels,
            "default_sample_rate": self.default_sample_rate,
            "is_default_input": self.is_default_input,
            "is_default_output": self.is_default_output
        }


class DeviceManager:
    """
    Manages audio device discovery, selection, and monitoring.
    """
    
    # Preferred host APIs in order of quality
    PREFERRED_APIS = ["Windows WASAPI", "ASIO", "Windows WDM-KS", "MME", "Windows DirectSound"]
    
    def __init__(self):
        self._devices: List[AudioDevice] = []
        self._host_apis: List[Dict[str, Any]] = []
        self._default_input_id: Optional[int] = None
        self._default_output_id: Optional[int] = None
        self.refresh()
    
    @property
    def devices(self) -> List[AudioDevice]:
        return self._devices
    
    @property
    def input_devices(self) -> List[AudioDevice]:
        return [d for d in self._devices if d.is_input]
    
    @property
    def output_devices(self) -> List[AudioDevice]:
        return [d for d in self._devices if d.is_output]
    
    @property
    def default_input(self) -> Optional[AudioDevice]:
        if self._default_input_id is not None:
            return self.get_device(self._default_input_id)
        return None
    
    def refresh(self):
        """Refresh the list of available devices."""
        self._devices.clear()
        self._host_apis.clear()
        
        try:
            # Get host APIs
            num_apis = sd.query_hostapis()
            if isinstance(num_apis, dict):
                self._host_apis = [num_apis]
            else:
                for i in range(len(num_apis)):
                    self._host_apis.append(sd.query_hostapis(i))
            
            # Get default devices
            defaults = sd.default.device
            self._default_input_id = defaults[0] if isinstance(defaults, (list, tuple)) else defaults
            self._default_output_id = defaults[1] if isinstance(defaults, (list, tuple)) else defaults
            
            # Get all devices
            devices = sd.query_devices()
            
            for i, dev in enumerate(devices):
                host_api_info = sd.query_hostapis(dev['hostapi'])
                
                device = AudioDevice(
                    id=i,
                    name=dev['name'],
                    host_api=host_api_info['name'],
                    host_api_index=dev['hostapi'],
                    max_input_channels=dev['max_input_channels'],
                    max_output_channels=dev['max_output_channels'],
                    default_sample_rate=dev['default_samplerate'],
                    is_default_input=(i == self._default_input_id),
                    is_default_output=(i == self._default_output_id)
                )
                self._devices.append(device)
                
        except Exception as e:
            print(f"Error refreshing devices: {e}")
    
    def get_device(self, device_id: int) -> Optional[AudioDevice]:
        """Get a device by ID."""
        for device in self._devices:
            if device.id == device_id:
                return device
        return None
    
    def get_device_by_name(self, name: str, partial_match: bool = True) -> Optional[AudioDevice]:
        """Find a device by name."""
        name_lower = name.lower()
        for device in self._devices:
            if partial_match:
                if name_lower in device.name.lower():
                    return device
            else:
                if device.name.lower() == name_lower:
                    return device
        return None
    
    def filter_devices(
        self,
        filter_text: str = "",
        input_only: bool = True,
        host_api: Optional[str] = None
    ) -> List[AudioDevice]:
        """Filter devices by various criteria."""
        devices = self._devices
        
        if input_only:
            devices = [d for d in devices if d.is_input]
        
        if host_api:
            devices = [d for d in devices if host_api.lower() in d.host_api.lower()]
        
        if filter_text:
            filter_lower = filter_text.lower()
            devices = [d for d in devices if filter_lower in d.name.lower() or filter_lower in d.host_api.lower()]
        
        return devices
    
    def get_recommended_device(self) -> Optional[AudioDevice]:
        """Get the recommended input device based on host API priority."""
        input_devices = self.input_devices
        
        if not input_devices:
            return None
        
        # Try to find a device with each preferred API
        for api in self.PREFERRED_APIS:
            for device in input_devices:
                if api.lower() in device.host_api.lower():
                    return device
        
        # Fall back to default input
        if self.default_input and self.default_input.is_input:
            return self.default_input
        
        # Fall back to first input device
        return input_devices[0] if input_devices else None
    
    def get_supported_sample_rates(self, device_id: int) -> List[int]:
        """Get supported sample rates for a device."""
        common_rates = [44100, 48000, 88200, 96000, 176400, 192000]
        supported = []
        
        device = self.get_device(device_id)
        if not device or not device.is_input:
            return [44100]
        
        for rate in common_rates:
            try:
                sd.check_input_settings(
                    device=device_id,
                    samplerate=rate,
                    channels=min(2, device.max_input_channels)
                )
                supported.append(rate)
            except Exception:
                pass
        
        return supported if supported else [44100]
    
    def get_device_info_string(self, device_id: int) -> str:
        """Get a formatted info string for a device."""
        device = self.get_device(device_id)
        if not device:
            return "Device not found"
        
        lines = [
            f"Name: {device.name}",
            f"Host API: {device.host_api}",
            f"Input Channels: {device.max_input_channels}",
            f"Output Channels: {device.max_output_channels}",
            f"Default Sample Rate: {device.default_sample_rate:.0f} Hz",
        ]
        
        if device.is_default_input:
            lines.append("★ Default Input Device")
        if device.is_default_output:
            lines.append("★ Default Output Device")
        
        return "\n".join(lines)
    
    @staticmethod
    def get_host_api_description(api_name: str) -> str:
        """Get a description of a host API."""
        descriptions = {
            "Windows WASAPI": "Windows Audio Session API - Low latency, high quality. Best for modern Windows.",
            "ASIO": "Audio Stream Input/Output - Professional low-latency. Requires ASIO driver.",
            "Windows WDM-KS": "Windows Driver Model Kernel Streaming - Very low latency.",
            "MME": "Multimedia Extensions - Legacy Windows API. Good compatibility.",
            "Windows DirectSound": "DirectX Sound - Gaming focused. Good compatibility."
        }
        return descriptions.get(api_name, "Unknown host API")
