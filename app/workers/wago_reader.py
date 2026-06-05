"""WAGO 750-362 (Modbus TCP) thermocouple reader thread."""
import time

from PyQt5 import QtCore

try:
    from pymodbus.client import ModbusTcpClient
except ImportError:
    from pymodbus.client.sync import ModbusTcpClient


class WagoReader(QtCore.QThread):
    new_temp = QtCore.pyqtSignal(float)
    connection_status = QtCore.pyqtSignal(bool)
    # True  = open circuit / out-of-range reading (TC broken/unplugged)
    # False = healthy reading resumed
    sensor_fault = QtCore.pyqtSignal(bool)

    def __init__(self, wago_ip, temp_address):
        super().__init__()
        self.wago_ip = wago_ip
        self.temp_address = temp_address
        self.running = True
        self.client = None
        self._fault_emitted = False  # last sensor_fault state we emitted

    def connect_wago(self):
        try:
            print(f"[WAGO] Connecting to {self.wago_ip}...")
            self.client = ModbusTcpClient(self.wago_ip, port=502)
            if self.client.connect():
                print(f"[WAGO] Success! Connected to {self.wago_ip}")
                self.connection_status.emit(True)
                return True
            else:
                print(f"[WAGO] Connection Failed to {self.wago_ip}")
                self.connection_status.emit(False)
                return False
        except Exception as e:
            print(f"[WAGO Connect Error] {e}")
            self.connection_status.emit(False)
            return False

    def run(self):
        if not self.connect_wago():
            time.sleep(2)

        while self.running:
            try:
                if self.client and self.client.is_socket_open():
                    rr = self.client.read_input_registers(address=self.temp_address, count=1, unit=1)

                    if not rr.isError():
                        raw_val = rr.registers[0]
                        if raw_val > 30000:
                            # Open circuit / out-of-range (TC broken or unplugged).
                            # Do NOT emit new_temp — instead flag a sensor fault so
                            # the UI can treat "no valid reading" as a danger state.
                            if not self._fault_emitted:
                                self._fault_emitted = True
                                self.sensor_fault.emit(True)
                        else:
                            if self._fault_emitted:
                                self._fault_emitted = False
                                self.sensor_fault.emit(False)
                            real_temp = raw_val / 10.0
                            self.new_temp.emit(real_temp)
                    else:
                        print("[WAGO Read Error] Communication Error")
                        self.client.close()
                        self.connection_status.emit(False)
                else:
                    print(f"[WAGO] Reconnecting to {self.wago_ip}...")
                    self.connect_wago()
                    time.sleep(2)

                time.sleep(0.2)

            except Exception as e:
                print(f"[Loop Error] {e}")
                if self.client:
                    self.client.close()
                time.sleep(1)

        if self.client:
            self.client.close()
            print("[WAGO] Closed.")

    def stop(self):
        self.running = False
