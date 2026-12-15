import sounddevice as sd
import soundfile as sf
import numpy as np
import sys
import queue

def list_devices():
    print("Available Audio Devices:")
    devices = sd.query_devices()
    print(devices)
    
    # Helper to find WASAPI devices (best for Windows lossless)
    print("\n--- WASAPI Devices (Recommended for Lossless) ---")
    for i, d in enumerate(devices):
        if d['hostapi'] == sd.default.hostapi or 'WASAPI' in sd.query_hostapis(d['hostapi'])['name']:
             # This check might be complex, simpler to just look for the name in the list print above
             pass
    
    # Actually, the default print(devices) is quite good, but let's highlight that 
    # the user should look for their device name.


def record_audio(device_id, filename, samplerate=44100, channels=2):
    q = queue.Queue()

    def callback(indata, frames, time, status):
        """This is called (from a separate thread) for each audio block."""
        if status:
            print(status, file=sys.stderr)
        q.put(indata.copy())

    try:
        # Ensure filename has an extension
        if not (filename.lower().endswith('.wav') or filename.lower().endswith('.flac')):
            filename += '.wav'
            
        print(f"Recording to {filename} from device {device_id}...")
        print("Press Ctrl+C to stop recording.")
        
        # Open the file for writing
        # 'PCM_24' is a good default for lossless WAV, or 'FLOAT'
        # For FLAC, soundfile handles it automatically based on extension
        with sf.SoundFile(filename, mode='w', samplerate=samplerate, channels=channels) as file:
            with sd.InputStream(samplerate=samplerate, device=device_id, channels=channels, callback=callback):
                while True:
                    file.write(q.get())

    except KeyboardInterrupt:
        print("\nRecording finished: " + filename)
    except Exception as e:
        print(f"\nError: {e}")

if __name__ == "__main__":
    print("--- Audio Recorder ---")
    # List devices so user can choose
    try:
        list_devices()
    except Exception as e:
        print(f"Error listing devices: {e}")
        sys.exit(1)

    print("\n")
    
    try:
        device_input = input("Enter the Device ID for your Fiio K7 (look for MME or WASAPI input): ")
        if not device_input.strip():
            print("No device selected. Exiting.")
            sys.exit(0)
            
        device_id = int(device_input)
        
        # Check device capabilities
        try:
            dev_info = sd.query_devices(device_id)
            if dev_info['max_input_channels'] < 2:
                print(f"\nWarning: Device {device_id} ({dev_info['name']}) reports {dev_info['max_input_channels']} input channels.")
                if 'WASAPI' in sd.query_hostapis(dev_info['hostapi'])['name']:
                    print("This appears to be a WASAPI device. If it is an output device,")
                    print("recording *might* work as a 'Loopback' (recording what you hear),")
                    print("but usually you need to select the specific Loopback device if listed.")
                else:
                    print("Recording might fail if the device has no inputs.")
                print("Continuing anyway...\n")
        except Exception as e:
            print(f"Warning: Could not query device info: {e}")

        filename = input("Enter output filename (default: output.wav): ")
        if not filename.strip():
            filename = "output.wav"
            
        sr_input = input("Enter sample rate (default 44100): ")
        samplerate = int(sr_input) if sr_input.strip() else 44100
        
        record_audio(device_id, filename, samplerate)
        
    except ValueError:
        print("Invalid input. Please enter numbers for ID and sample rate.")
    except Exception as e:
        print(f"An error occurred: {e}")
