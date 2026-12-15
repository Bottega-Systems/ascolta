import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import sounddevice as sd
import soundfile as sf
import numpy as np
import threading
import queue
import time
import sys

class AudioRecorderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Fiio K7 Audio Recorder")
        self.root.geometry("600x600")
        
        self.is_recording = False
        self.recording_thread = None
        self.q = queue.Queue()
        self.start_time = None
        
        # Variables
        self.selected_device = tk.StringVar()
        self.sample_rate = tk.StringVar(value="44100")
        self.filename = tk.StringVar(value="output.wav")
        self.status_var = tk.StringVar(value="Ready")
        self.time_var = tk.StringVar(value="00:00:00")
        self.filter_var = tk.StringVar()
        self.all_devices = []
        self.current_peak = 0.0
        self.callback_fired = False
        
        self.create_widgets()
        self.refresh_devices()

    def create_widgets(self):
        # Main container with padding
        main_frame = ttk.Frame(self.root, padding="20")
        main_frame.pack(fill="both", expand=True)

        # Device Selection
        frame_device = ttk.LabelFrame(main_frame, text="Audio Device", padding=10)
        frame_device.pack(fill="x", pady=(0, 10))
        
        # Filter
        frame_filter = ttk.Frame(frame_device)
        frame_filter.pack(fill="x", pady=(0, 5))
        ttk.Label(frame_filter, text="Filter:").pack(side="left", padx=(0, 5))
        entry_filter = ttk.Entry(frame_filter, textvariable=self.filter_var)
        entry_filter.pack(side="left", fill="x", expand=True)
        entry_filter.bind('<KeyRelease>', self.filter_devices)
        
        self.device_combo = ttk.Combobox(frame_device, textvariable=self.selected_device, state="readonly", width=70)
        self.device_combo.pack(fill="x", pady=5)
        
        btn_refresh = ttk.Button(frame_device, text="Refresh Devices", command=self.refresh_devices)
        btn_refresh.pack(anchor="e")

        # VU Meter
        frame_meter = ttk.Frame(main_frame)
        frame_meter.pack(fill="x", pady=(0, 10))
        ttk.Label(frame_meter, text="Input Level:").pack(side="left", padx=(0, 10))
        self.vu_meter = ttk.Progressbar(frame_meter, orient="horizontal", length=300, mode="determinate", maximum=100)
        self.vu_meter.pack(side="left", fill="x", expand=True)

        # Settings
        frame_settings = ttk.LabelFrame(main_frame, text="Settings", padding=10)
        frame_settings.pack(fill="x", pady=(0, 10))
        
        # Grid layout for settings
        frame_settings.columnconfigure(1, weight=1)
        
        # Sample Rate
        ttk.Label(frame_settings, text="Sample Rate:").grid(row=0, column=0, sticky="w", pady=5)
        rates = ["44100", "48000", "88200", "96000", "192000"]
        combo_rate = ttk.Combobox(frame_settings, textvariable=self.sample_rate, values=rates, width=10)
        combo_rate.grid(row=0, column=1, sticky="w", padx=10)
        
        # File Selection
        ttk.Label(frame_settings, text="Output File:").grid(row=1, column=0, sticky="w", pady=5)
        entry_file = ttk.Entry(frame_settings, textvariable=self.filename)
        entry_file.grid(row=1, column=1, sticky="ew", padx=10)
        btn_browse = ttk.Button(frame_settings, text="Browse...", command=self.browse_file)
        btn_browse.grid(row=1, column=2, padx=5)

        # Controls
        frame_controls = ttk.Frame(main_frame, padding=20)
        frame_controls.pack(fill="both", expand=True)
        
        self.btn_start = ttk.Button(frame_controls, text="Start Recording", command=self.start_recording)
        self.btn_start.pack(side="left", expand=True, fill="x", padx=5)
        
        self.btn_stop = ttk.Button(frame_controls, text="Stop Recording", command=self.stop_recording, state="disabled")
        self.btn_stop.pack(side="right", expand=True, fill="x", padx=5)
        
        # Status and Timer
        frame_status = ttk.Frame(main_frame)
        frame_status.pack(fill="x", pady=20)
        
        lbl_timer = ttk.Label(frame_status, textvariable=self.time_var, font=("Helvetica", 32))
        lbl_timer.pack(pady=10)
        
        lbl_status = ttk.Label(self.root, textvariable=self.status_var, relief="sunken", anchor="w", padding=5)
        lbl_status.pack(side="bottom", fill="x")

    def refresh_devices(self):
        try:
            devices = sd.query_devices()
            self.all_devices = []
            default_input = sd.default.device[0]
            
            for i, d in enumerate(devices):
                name = d['name']
                api = sd.query_hostapis(d['hostapi'])['name']
                inputs = d['max_input_channels']
                
                # Format: [ID] Name (API) - In: X
                label = f"[{i}] {name} ({api}) - In: {inputs}"
                self.all_devices.append(label)
            
            self.filter_devices()
            
            # Try to select default if in filtered list
            if self.all_devices and default_input < len(self.all_devices):
                 # This logic is a bit tricky with filtering, so we'll just select the first one if available
                 # or try to find the default one in the filtered list
                 pass

        except Exception as e:
            messagebox.showerror("Error", f"Could not list devices: {e}")

    def filter_devices(self, event=None):
        filter_text = self.filter_var.get().lower()
        filtered_list = [d for d in self.all_devices if filter_text in d.lower()]
        
        self.device_combo['values'] = filtered_list
        if filtered_list:
            self.device_combo.current(0)
        else:
            self.device_combo.set('')

    def browse_file(self):
        filename = filedialog.asksaveasfilename(
            defaultextension=".wav",
            filetypes=[("WAV files", "*.wav"), ("FLAC files", "*.flac"), ("All files", "*.*")],
            initialfile=self.filename.get()
        )
        if filename:
            self.filename.set(filename)

    def start_recording(self):
        if self.is_recording:
            return
            
        try:
            # Parse device ID
            selection = self.selected_device.get()
            if not selection:
                messagebox.showwarning("Warning", "Please select a device.")
                return
            
            device_id = int(selection.split(']')[0].strip('['))
            samplerate = int(self.sample_rate.get())
            filename = self.filename.get()
            
            # Check device capabilities
            try:
                dev_info = sd.query_devices(device_id)
                if dev_info['max_input_channels'] < 2:
                    msg = f"The selected device '{dev_info['name']}' has {dev_info['max_input_channels']} input channels.\n\n"
                    msg += "You cannot record from a device with 0 inputs.\n\n"
                    msg += "To record audio playing on your PC (Loopback):\n"
                    msg += "1. Look for a device named 'Stereo Mix' or similar.\n"
                    msg += "2. Or look for a WASAPI device specifically labeled 'Loopback' (if available).\n"
                    msg += "3. If neither appears, your current setup might not support direct loopback recording via this method."
                    
                    if not messagebox.askyesno("Warning", msg + "\n\nDo you want to try recording anyway?"):
                        return
            except Exception as e:
                print(f"Error checking device: {e}")

            if not filename:
                messagebox.showwarning("Warning", "Please specify a filename.")
                return

            # Setup Queue and Flag
            self.q = queue.Queue()
            self.is_recording = True
            self.callback_fired = False
            self.current_peak = 0.0
            
            # Update UI
            self.btn_start.config(state="disabled")
            self.btn_stop.config(state="normal")
            self.device_combo.config(state="disabled")
            self.status_var.set(f"Recording to {filename}...")
            self.start_time = time.time()
            
            # Start Thread
            self.recording_thread = threading.Thread(
                target=self.record_thread_func,
                args=(device_id, filename, samplerate)
            )
            self.recording_thread.daemon = True
            self.recording_thread.start()
            
            # Start Timer Update
            self.update_timer()
            
        except Exception as e:
            messagebox.showerror("Error", f"Could not start recording: {e}")
            self.is_recording = False
            self.btn_start.config(state="normal")
            self.device_combo.config(state="readonly")

    def stop_recording(self):
        if not self.is_recording:
            return
        
        self.is_recording = False
        self.status_var.set("Stopping... Saving file...")
        # Thread will finish when is_recording is False

    def record_thread_func(self, device_id, filename, samplerate):
        try:
            # Ensure filename has extension
            if not (filename.lower().endswith('.wav') or filename.lower().endswith('.flac')):
                filename += '.wav'

            with sf.SoundFile(filename, mode='w', samplerate=samplerate, channels=2) as file:
                # Try to open the stream
                try:
                    with sd.InputStream(samplerate=samplerate, device=device_id, channels=2, callback=self.audio_callback):
                        # Wait a moment to see if callback fires
                        start_wait = time.time()
                        while self.is_recording:
                            if not self.callback_fired:
                                if time.time() - start_wait > 2.0:
                                    raise Exception("Audio device started, but no data received (Timeout). Check device/sample rate.")
                            
                            try:
                                file.write(self.q.get(timeout=0.1))
                            except queue.Empty:
                                pass
                        
                        # Drain remaining data
                        while not self.q.empty():
                            try:
                                file.write(self.q.get_nowait())
                            except queue.Empty:
                                break
                except Exception as stream_err:
                    raise Exception(f"Audio Stream Error: {stream_err}")
                            
            self.root.after(0, lambda: self.recording_finished(filename))
            
        except Exception as e:
            err_msg = str(e)
            self.root.after(0, lambda: self.status_var.set(f"Error: {err_msg}"))
            self.root.after(0, lambda: messagebox.showerror("Recording Error", err_msg))
            self.root.after(0, lambda: self.recording_finished(None))

    def audio_callback(self, indata, frames, time, status):
        if status:
            print(status, file=sys.stderr)
        
        self.callback_fired = True
        # Calculate peak for VU meter (0.0 to 1.0)
        if len(indata) > 0:
            self.current_peak = np.max(np.abs(indata))
            
        self.q.put(indata.copy())

    def update_timer(self):
        if self.is_recording:
            elapsed = int(time.time() - self.start_time)
            formatted = time.strftime('%H:%M:%S', time.gmtime(elapsed))
            self.time_var.set(formatted)
            
            # Update VU Meter
            level = self.current_peak * 100
            self.vu_meter['value'] = level
            
            self.root.after(100, self.update_timer)

    def recording_finished(self, filename):
        self.is_recording = False
        self.btn_start.config(state="normal")
        self.btn_stop.config(state="disabled")
        self.device_combo.config(state="readonly")
        self.time_var.set("00:00:00")
        self.vu_meter['value'] = 0
        
        if filename:
            self.status_var.set(f"Saved: {filename}")
            messagebox.showinfo("Success", f"Recording saved to:\n{filename}")
        else:
            # If filename is None, it means an error occurred and was handled in the thread
            # The status var should have been updated or we can set it here
            if self.status_var.get().startswith("Recording..."):
                 self.status_var.set("Recording failed.")

    def record_thread_func(self, device_id, filename, samplerate):
        try:
            # Ensure filename has extension
            if not (filename.lower().endswith('.wav') or filename.lower().endswith('.flac')):
                filename += '.wav'

            with sf.SoundFile(filename, mode='w', samplerate=samplerate, channels=2) as file:
                with sd.InputStream(samplerate=samplerate, device=device_id, channels=2, callback=self.audio_callback):
                    while self.is_recording:
                        try:
                            file.write(self.q.get(timeout=0.1))
                        except queue.Empty:
                            pass
                    
                    # Drain remaining data
                    while not self.q.empty():
                        try:
                            file.write(self.q.get_nowait())
                        except queue.Empty:
                            break
                            
            self.root.after(0, lambda: self.recording_finished(filename))
            
        except Exception as e:
            err_msg = str(e)
            self.root.after(0, lambda: self.status_var.set(f"Error: {err_msg}"))
            self.root.after(0, lambda: messagebox.showerror("Recording Error", err_msg))
            self.root.after(0, lambda: self.recording_finished(None))

if __name__ == "__main__":
    root = tk.Tk()
    # Set theme if available (optional)
    try:
        # Try to make it look a bit native on Windows
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except:
        pass
        
    app = AudioRecorderGUI(root)
    root.mainloop()
