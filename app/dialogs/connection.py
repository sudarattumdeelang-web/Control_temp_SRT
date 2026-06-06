"""Connection settings dialog (WAGO IP, register address, Arduino COM port)."""
import os
import re

from PyQt5 import QtWidgets

from app.utils import block_thai_digits, normalize_digits
from serial_port_finder import list_serial_ports


class ConnectionSetupDialog(QtWidgets.QDialog):
    def __init__(
        self,
        current_ip: str,
        current_addr: int,
        current_port: str,
        auto_open_enabled: bool = False,
        auto_open_target_path: str = "",
        monitor_btn=None,
        emg_btn=None,
        reset_btn=None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Connection Settings")
        self.setModal(True)
        self.setMinimumWidth(400)

        self.ip_address = current_ip
        self.temp_address = current_addr
        self.com_port = current_port
        self.auto_open_enabled = auto_open_enabled
        self.auto_open_target_path = auto_open_target_path

        # Borrowed from the main window — must reparent back before close
        self._borrowed = tuple(b for b in (monitor_btn, emg_btn, reset_btn) if b is not None)

        layout = QtWidgets.QVBoxLayout(self)

        form = QtWidgets.QFormLayout()
        form.setSpacing(10)

        self.edit_ip = QtWidgets.QLineEdit(current_ip)
        self.edit_ip.setPlaceholderText("e.g., 192.168.1.64")
        block_thai_digits(self.edit_ip)
        form.addRow("WAGO IP Address:", self.edit_ip)

        reg_widget = QtWidgets.QWidget()
        reg_layout = QtWidgets.QVBoxLayout(reg_widget)
        reg_layout.setContentsMargins(0, 0, 0, 0)
        reg_layout.setSpacing(4)

        reg_row = QtWidgets.QHBoxLayout()
        reg_row.setContentsMargins(0, 0, 0, 0)
        self.spin_addr = QtWidgets.QSpinBox()
        self.spin_addr.setRange(0, 999)
        block_thai_digits(self.spin_addr)
        self.spin_addr.setValue(current_addr)
        reg_row.addWidget(self.spin_addr, 1)

        self.btn_test_reg = QtWidgets.QPushButton("🔍 Test")
        self.btn_test_reg.setToolTip(
            "Read this register from the WAGO PLC and show the value — "
            "use it to find which channel the thermocouple is wired to."
        )
        self.btn_test_reg.clicked.connect(self._test_register)
        reg_row.addWidget(self.btn_test_reg)
        reg_layout.addLayout(reg_row)

        self.lbl_test_result = QtWidgets.QLabel("")
        self.lbl_test_result.setStyleSheet("color: #6B7280; font-size: 9pt;")
        self.lbl_test_result.setWordWrap(True)
        reg_layout.addWidget(self.lbl_test_result)

        form.addRow("Temperature Register:", reg_widget)

        com_widget = QtWidgets.QWidget()
        com_layout = QtWidgets.QVBoxLayout(com_widget)
        com_layout.setContentsMargins(0, 0, 0, 0)
        com_layout.setSpacing(4)

        self.combo_com = QtWidgets.QComboBox()
        self.combo_com.setEditable(True)
        self.combo_com.lineEdit().setPlaceholderText("e.g., COM3")
        block_thai_digits(self.combo_com.lineEdit())
        com_layout.addWidget(self.combo_com)

        self.btn_refresh_com = QtWidgets.QPushButton("⟳ Refresh COM ports")
        self.btn_refresh_com.clicked.connect(self._refresh_com_ports)
        com_layout.addWidget(self.btn_refresh_com)

        # Initial population, pre-selecting the current value if present
        self.combo_com.setEditText(current_port)
        self._refresh_com_ports()

        form.addRow("Arduino COM Port:", com_widget)

        layout.addLayout(form)

        self.chk_auto_open = QtWidgets.QCheckBox("Auto Open App")
        self.chk_auto_open.setChecked(auto_open_enabled)
        self.chk_auto_open.setToolTip(
            "Open this app at Windows startup and reopen it after closing."
        )
        layout.addWidget(self.chk_auto_open)

        self.lbl_error = QtWidgets.QLabel("")
        self.lbl_error.setStyleSheet("color: red; font-weight: bold;")
        self.lbl_error.setWordWrap(True)
        layout.addWidget(self.lbl_error)

        # Monitoring section — Start/Stop Monitoring button borrowed from MainWindow
        if monitor_btn is not None:
            mon_box = QtWidgets.QGroupBox("Monitoring")
            mon_layout = QtWidgets.QVBoxLayout(mon_box)
            mon_layout.addWidget(monitor_btn)
            layout.addWidget(mon_box)

        # Emergency Controls section — buttons borrowed from MainWindow
        emg_reset = tuple(b for b in (emg_btn, reset_btn) if b is not None)
        if emg_reset:
            emg_box = QtWidgets.QGroupBox("Emergency Controls")
            emg_layout = QtWidgets.QVBoxLayout(emg_box)
            for btn in emg_reset:
                emg_layout.addWidget(btn)
            layout.addWidget(emg_box)

        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        btns.accepted.connect(self.validate_and_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def done(self, result):
        """Hand borrowed buttons back to the main window before this dialog
        is destroyed — otherwise the buttons would be destroyed with it."""
        owner = self.parent()
        for btn in self._borrowed:
            btn.setParent(owner)
            btn.hide()
        super().done(result)

    def validate_and_accept(self):
        ip = normalize_digits(self.edit_ip.text()).strip()
        if not ip:
            self.lbl_error.setText("❌ IP Address cannot be empty")
            return

        ip_pattern = r'^(\d{1,3}\.){3}\d{1,3}$'
        if not re.match(ip_pattern, ip):
            self.lbl_error.setText("❌ Invalid IP format (use xxx.xxx.xxx.xxx)")
            return

        for octet in ip.split('.'):
            if int(octet) > 255:
                self.lbl_error.setText("❌ IP address octets must be 0-255")
                return

        raw = self.combo_com.currentText().strip()
        com = normalize_digits(raw.split("—")[0]).strip().upper()
        if not com:
            self.lbl_error.setText("❌ COM Port cannot be empty")
            return

        if not com.startswith("COM"):
            self.lbl_error.setText("❌ COM Port must start with 'COM' (e.g., COM3)")
            return

        auto_open_enabled = self.chk_auto_open.isChecked()
        if (
            auto_open_enabled
            and self.auto_open_target_path
            and not os.path.exists(self.auto_open_target_path)
        ):
            self.lbl_error.setText(
                "Auto Open App target not found:\n"
                f"{self.auto_open_target_path}"
            )
            return

        self.ip_address = ip
        self.temp_address = self.spin_addr.value()
        self.com_port = com
        self.auto_open_enabled = auto_open_enabled
        self.accept()

    def _test_register(self):
        """One-shot read of the currently-set Modbus register so the user can
        find which channel the thermocouple is wired to without leaving the
        dialog. Result is shown inline below the spinbox."""
        try:
            from pymodbus.client import ModbusTcpClient
        except ImportError:
            from pymodbus.client.sync import ModbusTcpClient

        ip = normalize_digits(self.edit_ip.text()).strip()
        if not re.match(r'^(\d{1,3}\.){3}\d{1,3}$', ip) or any(
            int(o) > 255 for o in ip.split('.')
        ):
            self._set_test_result(
                "❌ Fix the IP address above before testing.", "#DC2626"
            )
            return

        reg = self.spin_addr.value()
        self.btn_test_reg.setEnabled(False)
        self._set_test_result(f"⏳ Reading {ip} register {reg}…", "#6B7280")
        QtWidgets.QApplication.processEvents()

        client = ModbusTcpClient(ip, port=502, timeout=2)
        try:
            if not client.connect():
                self._set_test_result(
                    f"❌ Cannot connect to {ip}:502 (check IP / network)",
                    "#DC2626",
                )
                return
            rr = client.read_input_registers(address=reg, count=1, unit=1)
            if rr.isError():
                self._set_test_result(
                    f"❌ Modbus read error at register {reg}", "#DC2626"
                )
                return
            raw = rr.registers[0]
            if raw > 30000:
                self._set_test_result(
                    f"⚠ Reg {reg}: raw={raw} — looks like open circuit / no TC",
                    "#EA580C",
                )
            else:
                temp = raw / 10.0
                self._set_test_result(
                    f"✓ Reg {reg}: raw={raw} → {temp:.1f} °C", "#16A34A"
                )
        except Exception as e:
            self._set_test_result(f"❌ {e}", "#DC2626")
        finally:
            try:
                client.close()
            except Exception:
                pass
            self.btn_test_reg.setEnabled(True)

    def _set_test_result(self, text: str, color: str):
        self.lbl_test_result.setText(text)
        self.lbl_test_result.setStyleSheet(
            f"color: {color}; font-size: 9pt; font-weight: bold;"
        )

    def _refresh_com_ports(self):
        """Re-scan available serial ports and rebuild the combo, preserving
        the user's current selection if it still exists."""
        keep = self.combo_com.currentText().split("—")[0].strip().upper()
        self.combo_com.clear()

        target_idx = -1
        for p in list_serial_ports():
            label = p.device
            desc = (p.description or "").strip()
            if desc and desc.lower() != "n/a":
                label = f"{p.device} — {desc}"
            self.combo_com.addItem(label, p.device)
            if p.device.upper() == keep:
                target_idx = self.combo_com.count() - 1

        if target_idx >= 0:
            self.combo_com.setCurrentIndex(target_idx)
        elif keep:
            self.combo_com.setEditText(keep)
