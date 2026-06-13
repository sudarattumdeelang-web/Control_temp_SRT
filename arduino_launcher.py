import serial
import time
import psutil
import subprocess

COM_PORT  = "COM9"
BAUD_RATE = 115200
APP_NAME  = "Thermocouple_Temp.exe"
TASK_NAME = "SRT_Launch_App"

def is_app_running():
    for proc in psutil.process_iter(['name']):
        if proc.info['name'] == APP_NAME:
            return True
    return False

def launch_app():
    if not is_app_running():
        print(f"[INFO] Launching via Task Scheduler")
        subprocess.Popen(
            ['schtasks', '/run', '/tn', TASK_NAME],
            creationflags=subprocess.CREATE_NO_WINDOW
        )
    else:
        print(f"[INFO] {APP_NAME} already running")

def wait_for_ready():
    while True:
        try:
            with serial.Serial(COM_PORT, BAUD_RATE, timeout=0.1) as ser:
                print(f"[INFO] Connected to {COM_PORT} — waiting for READY...")
                while True:
                    line = ser.readline().decode(errors='ignore').strip()
                    if line:
                        print(f"[SERIAL] {line}")
                    if line == "READY":
                        launch_app()
                        print("[INFO] Released COM9 for app")
                        return
        except serial.SerialException:
            print(f"[WARN] Cannot open {COM_PORT}, retrying in 5s...")
            time.sleep(5)
        except Exception as e:
            print(f"[ERROR] {e}")
            time.sleep(5)

def main():
    while True:
        wait_for_ready()
        print("[INFO] Waiting for app to close...")
        while is_app_running():
            time.sleep(3)
        print("[INFO] App closed — listening for next Arduino restart...")
        time.sleep(2)

if __name__ == "__main__":
    main()
