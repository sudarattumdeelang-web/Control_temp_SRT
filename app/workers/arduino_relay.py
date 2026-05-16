"""Arduino relay controller thread.

Sends single-char commands to Arduino firmware:
    'R' = Emergency sequence (buzzer 10s -> relay ON latched)
    'H' = Full reset (relay OFF + buzzer OFF + cancel sequence)
    'r' = Legacy: relays ON
    'h' = Legacy: relays OFF
    'b' = Buzzer ON (10s)
    's' = Buzzer STOP
"""
import time

import serial
from PyQt5 import QtCore


class ArduinoRelay(QtCore.QThread):
    connection_status = QtCore.pyqtSignal(bool)

    def __init__(self, port, baud=115200):
        super().__init__()
        self.port = port
        self.baud = baud
        self.running = True
        self.ser = None
        self.pending_emergency_state = None
        self.pending_buzzer_command = None
        self.pending_emg_sequence = False
        self.pending_full_reset = False

    def open_port(self) -> bool:
        if self.ser is not None and self.ser.is_open:
            return True
        if not self.port:
            return False
        try:
            self.ser = serial.Serial(self.port, self.baud, timeout=1)
            print(f"[Arduino] Connected to {self.ser.portstr}")
            self.connection_status.emit(True)
            return True
        except Exception as e:
            print(f"[Arduino Error] {e}")
            self.ser = None
            self.connection_status.emit(False)
            return False

    def _write(self, byte_cmd: bytes, label: str):
        if not self.open_port():
            print(f"[Arduino {label}] cannot open port")
            return
        try:
            self.ser.write(byte_cmd)
            self.ser.flush()
            print(f"[Arduino {label}] sent {byte_cmd!r}")
        except Exception as e:
            print(f"[Arduino {label} Write Error] {e}")

    def run(self):
        while self.running:
            if not self.open_port():
                time.sleep(1)
                continue

            try:
                if self.pending_emg_sequence:
                    self.pending_emg_sequence = False
                    self._write(b"R", "EMG SEQ")

                if self.pending_full_reset:
                    self.pending_full_reset = False
                    self._write(b"H", "FULL RESET")

                if self.pending_emergency_state is not None:
                    state = self.pending_emergency_state
                    self.pending_emergency_state = None
                    if state == 1:
                        self._write(b"r", "Emergency ON")
                    else:
                        self._write(b"h", "Emergency OFF")

                if self.pending_buzzer_command is not None:
                    cmd = self.pending_buzzer_command
                    self.pending_buzzer_command = None
                    self._write(cmd.encode(), f"Buzzer {cmd}")

                # Drain any incoming data so OS buffer doesn't fill up
                if self.ser.in_waiting:
                    try:
                        line = self.ser.readline().decode(errors="ignore").strip()
                        if line:
                            print(f"[Arduino RX] {line}")
                    except Exception:
                        pass

                time.sleep(0.05)

            except Exception as e:
                print(f"[Arduino Loop Error] {e}")
                if self.ser is not None:
                    try:
                        self.ser.close()
                    except Exception:
                        pass
                    self.ser = None
                self.connection_status.emit(False)
                time.sleep(1)

        if self.ser is not None and self.ser.is_open:
            self.ser.close()
            print("[Arduino] Closed.")

    def stop(self):
        self.running = False

    @QtCore.pyqtSlot(int)
    def request_emergency(self, state: int):
        self.pending_emergency_state = state

    @QtCore.pyqtSlot(str)
    def request_buzzer(self, command: str):
        self.pending_buzzer_command = command

    @QtCore.pyqtSlot()
    def request_emergency_sequence(self):
        self.pending_emg_sequence = True

    @QtCore.pyqtSlot()
    def request_full_reset(self):
        self.pending_full_reset = True
