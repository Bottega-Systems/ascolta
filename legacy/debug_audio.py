import sounddevice as sd
import numpy as np
import time

def debug_inputs():
    print("Scanning all input devices for audio signal...")
    print("-" * 60)
    
    devices = sd.query_devices()
    found_active = False
    
    for i, dev in enumerate(devices):
        if dev['max_input_channels'] > 0:
            try:
                # Try to open stream and read a small chunk
                print(f"Testing Device {i}: {dev['name']} ({sd.query_hostapis(dev['hostapi'])['name']})")
                
                # Use a common sample rate
                sr = int(dev['default_samplerate'])
                
                with sd.InputStream(device=i, channels=1, samplerate=sr) as stream:
                    # Read 0.5 seconds
                    data, overflow = stream.read(int(sr * 0.5))
                    peak = np.max(np.abs(data))
                    
                    status = "ACTIVE SIGNAL!" if peak > 0.01 else "Silent"
                    print(f"  -> Result: {status} (Peak: {peak:.4f})")
                    
                    if peak > 0.01:
                        found_active = True
                        
            except Exception as e:
                print(f"  -> Error: Could not test device ({e})")
            
            print("-" * 60)

    if not found_active:
        print("\nSUMMARY: No active audio signal detected on ANY device.")
        print("Please check:")
        print("1. Windows Sound Settings -> Is the 'Line In' bar moving there?")
        print("2. Windows Privacy Settings -> Microphone -> Allow desktop apps to access your microphone.")
    else:
        print("\nSUMMARY: Found active devices! Use the ID of the 'ACTIVE SIGNAL' device in the recorder.")

if __name__ == "__main__":
    debug_inputs()
