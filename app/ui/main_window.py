"""Temperature Dashboard main window.

Contains the top-level QMainWindow that wires together the WAGO reader,
the Arduino relay controller, the dashboard widgets and the config dialogs.
"""
import os
import sys
import time
import subprocess
import configparser
from collections import deque
from datetime import datetime

from PyQt5 import QtCore, QtGui, QtWidgets
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

from serial_port_finder import find_serial_port

from app import auto_open
from app.constants import ADMIN_PASS, ADMIN_USER, CONFIG_FILE, LEGACY_ROOT_CONFIG_FILE
from app.utils import normalize_digits
from app.workers.wago_reader import WagoReader
from app.workers.arduino_relay import ArduinoRelay
from app.dialogs.login import LoginDialog
from app.dialogs.hold_confirm import HoldToConfirmDialog
from app.dialogs.connection import ConnectionSetupDialog
from app.dialogs.config_dialogs import OverTempDialog, OffsetDialog, LogPathDialog
from app.ui.theme import INDUSTRIAL_QSS


class MainWindow(QtWidgets.QMainWindow):
    emergency_changed = QtCore.pyqtSignal(int)
    buzzer_command = QtCore.pyqtSignal(str)
    emg_sequence_signal = QtCore.pyqtSignal()
    full_reset_signal = QtCore.pyqtSignal()

    PAGE_WIDTH_SEC = 3600.0  # 1 hour per page (epoch-aligned)
    # Fail-safe: if the WAGO is connected but no valid temperature has arrived
    # for this many seconds (TC broken/unplugged or stuck), treat it as a
    # sensor fault and run the emergency sequence. Tunable.
    SENSOR_STALE_SECS = 3.0

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Control temp SRT")
        self.resize(1000, 650)

        self.load_config()

        # Runtime state
        self.emergency_state = 0
        self.over_temp_active = False
        # Sensor (TC) fault state
        self.sensor_fault_active = False       # reader currently reports open-circuit
        self._fault_emergency_active = False   # a TC fault triggered the emergency seq
        self._last_valid_temp_ts = time.time() # last time a valid temperature arrived
        self._temp_label_faulted = False       # temp label currently shows "TC FAULT"
        self.sensor_watchdog = None
        # Protection is DISARMED until the operator presses "Start Monitoring".
        # While disarmed the app never trips the relay (over-temp / TC-fault) —
        # this prevents nuisance trips during installation / configuration.
        self._monitoring_armed = False
        self.last_admin_user = None
        self.admin_session_user = None
        self.emergency_unlocked = False
        self.emg_manual_lock = False
        self.buzzer_triggered = False
        self.relay_delay_active = False
        self.manual_relay_active = False
        self.manual_relay_timer = None
        self.countdown_timer = None
        self.countdown_seconds = 0

        self.flash_timer = None
        self.flash_state = False
        self.status_flash_timer = None
        self.status_flash_state = False

        self.log_file = None
        self._log_date = None  # YYYY-MM-DD currently being written
        self._last_temp_log_second = None

        # Graph data buffer (absolute Unix timestamps)
        self.data = deque()
        self.max_window_secs = 24 * 60 * 60  # 24-hour rolling window
        self.start_time = time.time()
        self.max_page_index_seen = -1
        self.min_page_index_seen = -1

        self.wago_thread = None
        self.relay_thread = None

        self.init_log_for_today()
        self.build_ui()
        self.setStyleSheet(INDUSTRIAL_QSS)

        # Determine Arduino COM port (auto-detect with fallback)
        auto_port = find_serial_port()
        if auto_port:
            self.active_relay_port = auto_port
            print(f"[UI] Arduino auto-detected on {auto_port}")
        else:
            self.active_relay_port = self.relay_port
            print(f"[UI] Arduino auto-detect failed; falling back to config port {self.relay_port}")

        print("=========================================")
        print(f"   STARTING SYSTEM WITH CONFIG:")
        print(f"   WAGO IP: {self.wago_ip}")
        print(f"   WAGO Address: {self.wago_addr}")
        print(f"   Arduino Port: {self.active_relay_port}")
        print("=========================================")

        self._start_threads()
        self._refresh_conn_label()  # re-render so endpoint details use active_relay_port
        if self.auto_open_enabled:
            self._apply_auto_open_runtime(True, show_error=False)

    def _start_threads(self):
        self.wago_thread = WagoReader(
            wago_ip=self.wago_ip,
            temp_address=self.wago_addr,
        )
        self.wago_thread.new_temp.connect(self.handle_new_temp)
        self.wago_thread.connection_status.connect(self.update_connection_status)
        self.wago_thread.sensor_fault.connect(self.handle_sensor_fault)
        self.wago_thread.start()

        # Watchdog: periodically check whether valid temperatures have gone
        # stale while the PLC is still connected (TC broken / out-of-range).
        self.sensor_watchdog = QtCore.QTimer(self)
        self.sensor_watchdog.timeout.connect(self._check_sensor_watchdog)
        self.sensor_watchdog.start(1000)

        self.relay_thread = ArduinoRelay(port=self.active_relay_port, baud=115200)
        self.relay_thread.connection_status.connect(self.update_relay_status)
        self.emergency_changed.connect(self.relay_thread.request_emergency)
        self.buzzer_command.connect(self.relay_thread.request_buzzer)
        self.emg_sequence_signal.connect(self.relay_thread.request_emergency_sequence)
        self.full_reset_signal.connect(self.relay_thread.request_full_reset)
        self.relay_thread.start()

    # ------------------------------------------------------------------
    # Config (config.ini)
    # ------------------------------------------------------------------
    def _config_load_path(self) -> str:
        """Prefer the app-local config, with one migration from legacy root config."""
        if not LEGACY_ROOT_CONFIG_FILE or not os.path.exists(LEGACY_ROOT_CONFIG_FILE):
            return CONFIG_FILE
        if not os.path.exists(CONFIG_FILE):
            return LEGACY_ROOT_CONFIG_FILE

        try:
            if os.path.getmtime(LEGACY_ROOT_CONFIG_FILE) > os.path.getmtime(CONFIG_FILE):
                return LEGACY_ROOT_CONFIG_FILE
        except OSError:
            pass

        try:
            legacy = configparser.ConfigParser()
            current = configparser.ConfigParser()
            legacy.read(LEGACY_ROOT_CONFIG_FILE)
            current.read(CONFIG_FILE)
            legacy_auto = legacy.getboolean('APP', 'auto_open', fallback=False)
            current_auto = current.getboolean('APP', 'auto_open', fallback=False)
            if legacy_auto and not current_auto:
                return LEGACY_ROOT_CONFIG_FILE
        except Exception:
            pass
        return CONFIG_FILE

    def load_config(self):
        # Defaults if config.ini is missing
        self.wago_ip = "192.168.1.64"
        self.wago_addr = 27
        self.relay_port = "COM3"
        self.over_temp_threshold = 420.0
        self.temp_offset = 0.0
        self.log_dir = "C:/Temp_Log"
        self.auto_open_enabled = False

        config = configparser.ConfigParser()
        load_path = self._config_load_path()
        if os.path.exists(load_path):
            try:
                config.read(load_path)
                if 'WAGO' in config:
                    self.wago_ip = normalize_digits(config['WAGO'].get('ip_address', self.wago_ip))
                    self.wago_addr = int(normalize_digits(config['WAGO'].get('temp_register', str(self.wago_addr))))

                if 'RELAY' in config:
                    self.relay_port = normalize_digits(config['RELAY'].get('com_port', self.relay_port))

                if 'ALARM' in config:
                    self.over_temp_threshold = float(normalize_digits(config['ALARM'].get('threshold', str(self.over_temp_threshold))))
                    self.temp_offset = float(normalize_digits(config['ALARM'].get('offset', str(self.temp_offset))))

                if 'LOG' in config:
                    self.log_dir = config['LOG'].get('directory', self.log_dir)

                if 'APP' in config:
                    self.auto_open_enabled = config['APP'].getboolean(
                        'auto_open',
                        fallback=self.auto_open_enabled,
                    )

                print(f"[Config] Loaded '{load_path}' successfully.")
                if os.path.abspath(load_path) != os.path.abspath(CONFIG_FILE):
                    print(f"[Config] Migrating legacy config to '{CONFIG_FILE}'.")
                    self.save_current_config()
            except Exception as e:
                print(f"[Config Error] อ่านไฟล์ผิดพลาด: {e}")
        else:
            print(f"[Config] ไม่พบไฟล์ '{CONFIG_FILE}' ใช้ค่าเริ่มต้นแทน")
            self.save_current_config()

    def save_current_config(self):
        config = configparser.ConfigParser()
        config['WAGO'] = {
            'ip_address': normalize_digits(self.wago_ip),
            'temp_register': normalize_digits(self.wago_addr),
        }
        config['RELAY'] = {'com_port': normalize_digits(self.relay_port)}
        config['ALARM'] = {
            'threshold': normalize_digits(self.over_temp_threshold),
            'offset': normalize_digits(self.temp_offset),
        }
        config['LOG'] = {'directory': self.log_dir}
        config['APP'] = {'auto_open': str(bool(self.auto_open_enabled)).lower()}

        try:
            config_dir = os.path.dirname(CONFIG_FILE)
            if config_dir:
                os.makedirs(config_dir, exist_ok=True)
            with open(CONFIG_FILE, 'w') as f:
                config.write(f)
            print("[Config] Saved changes to file.")
        except Exception as e:
            print(f"[Config Save Error] {e}")

    def _apply_auto_open_runtime(self, enabled: bool, show_error: bool = True) -> bool:
        try:
            auto_open.set_auto_open_enabled(
                enabled,
                target_pid=os.getpid() if enabled else None,
            )
            print(f"[Auto Open] {'Enabled' if enabled else 'Disabled'}")
            return True
        except auto_open.AutoOpenError as e:
            if show_error:
                QtWidgets.QMessageBox.warning(self, "Auto Open App", str(e))
            else:
                print(f"[Auto Open Error] {e}")
            return False
        except Exception as e:
            if show_error:
                QtWidgets.QMessageBox.warning(self, "Auto Open App", f"Cannot update Auto Open App:\n{e}")
            else:
                print(f"[Auto Open Error] {e}")
            return False

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def build_ui(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)

        main_layout = QtWidgets.QVBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        # Build control box first so btn_admin_login exists for the info bar
        control_box = self._build_control_box()

        # Info bar
        info_layout = QtWidgets.QHBoxLayout()
        self.lbl_conn_status = QtWidgets.QLabel()
        self.lbl_conn_status.setTextFormat(QtCore.Qt.RichText)
        self.lbl_conn_status.setStyleSheet(
            "color: #111827; font-weight: bold; font-size: 10pt;"
        )
        info_layout.addWidget(self.lbl_conn_status)
        info_layout.addStretch()
        info_layout.addWidget(self.btn_admin_login)
        main_layout.addLayout(info_layout)

        self._wago_connected = False
        self._relay_connected = False
        self._refresh_conn_label()

        # Top row
        top_layout = QtWidgets.QHBoxLayout()
        main_layout.addLayout(top_layout, 1)
        top_layout.addWidget(self._build_temp_box(), 3)
        top_layout.addWidget(self._build_status_box(), 2)
        top_layout.addWidget(control_box, 2)

        # Graph
        main_layout.addWidget(self._build_graph_box(), 3)

    def _build_temp_box(self) -> QtWidgets.QGroupBox:
        temp_box = QtWidgets.QGroupBox("Current Temperature")
        temp_layout = QtWidgets.QVBoxLayout(temp_box)

        self.lbl_temp = QtWidgets.QLabel("No Signal")
        f_temp = QtGui.QFont()
        f_temp.setPointSize(72)
        f_temp.setBold(True)
        self.lbl_temp.setFont(f_temp)
        self.lbl_temp.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_temp.setStyleSheet("color: #1D4ED8; font-size: 72pt; font-weight: 800;")
        self.lbl_temp.setMinimumHeight(200)
        temp_layout.addWidget(self.lbl_temp)
        return temp_box

    def _build_status_box(self) -> QtWidgets.QGroupBox:
        status_box = QtWidgets.QGroupBox("Status")
        status_layout = QtWidgets.QVBoxLayout(status_box)

        self.lbl_status = QtWidgets.QLabel("STANDBY")
        f_st = QtGui.QFont()
        f_st.setPointSize(50)
        f_st.setBold(True)
        self.lbl_status.setFont(f_st)
        self.lbl_status.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_status.setStyleSheet("color: #6B7280; font-weight: bold;")
        status_layout.addWidget(self.lbl_status)

        self.lbl_threshold = QtWidgets.QLabel(f"Over Temp Threshold: {self.over_temp_threshold:.1f} °C")
        self.lbl_threshold.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_threshold.setStyleSheet("font-size: 14pt;")
        status_layout.addWidget(self.lbl_threshold)

        self.lbl_offset = QtWidgets.QLabel(f"Offset: {self.temp_offset:+.2f} °C")
        self.lbl_offset.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_offset.setStyleSheet("font-size: 14pt;")
        status_layout.addWidget(self.lbl_offset)

        self.lbl_log_path = QtWidgets.QLabel(f"Log Path: {self.log_dir}")
        self.lbl_log_path.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_log_path.setStyleSheet("font-size: 12pt; color: #6B7280;")
        status_layout.addWidget(self.lbl_log_path)
        return status_box

    def _build_control_box(self) -> QtWidgets.QGroupBox:
        right_box = QtWidgets.QGroupBox("Control")
        right_layout = QtWidgets.QVBoxLayout(right_box)

        self.btn_admin_login = QtWidgets.QPushButton("Login")
        self.lbl_admin_session = QtWidgets.QLabel("Admin: locked")
        self.lbl_admin_session.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_admin_session.setStyleSheet("font-size: 9pt; color: #6B7280;")

        self.btn_monitor = QtWidgets.QPushButton("▶ Start Monitoring")
        self.btn_cfg_connection = QtWidgets.QPushButton("Edit Connection Settings")
        self.btn_cfg_over = QtWidgets.QPushButton("Config Over Temp")
        self.btn_cfg_offset = QtWidgets.QPushButton("Config Offset")
        self.btn_cfg_logpath = QtWidgets.QPushButton("Config Log Path")
        self.btn_emg_toggle = QtWidgets.QPushButton("🔒 EMG MANUAL: OFF")
        self.btn_reset = QtWidgets.QPushButton("🔒 Reset")
        self.btn_open_log = QtWidgets.QPushButton("Open Log Folder")

        for b in (
            self.btn_monitor,
            self.btn_cfg_connection,
            self.btn_cfg_over,
            self.btn_cfg_offset,
            self.btn_cfg_logpath,
            self.btn_emg_toggle,
            self.btn_reset,
            self.btn_open_log,
        ):
            b.setMinimumHeight(44)

        # btn_admin_login lives in the info bar, not the control panel.
        self.btn_admin_login.setFixedWidth(120)
        self.btn_admin_login.setStyleSheet(self._LOGIN_BTN_STYLE)

        right_layout.setSpacing(10)
        right_layout.setContentsMargins(10, 10, 10, 10)
        right_layout.addWidget(self.lbl_admin_session)
        right_layout.addWidget(self.btn_cfg_connection)
        right_layout.addWidget(self.btn_cfg_over)
        right_layout.addWidget(self.btn_cfg_offset)
        right_layout.addWidget(self.btn_cfg_logpath)
        right_layout.addWidget(self.btn_open_log)
        right_layout.addStretch()
        # btn_monitor, btn_emg_toggle and btn_reset are intentionally NOT added
        # here. They live in MainWindow as orphan widgets and are reparented into
        # the Connection Settings dialog while it is open (see open_connection_settings
        # and ConnectionSetupDialog.done).
        self.btn_monitor.hide()
        self.btn_emg_toggle.hide()
        self.btn_reset.hide()

        self.btn_monitor.clicked.connect(self.toggle_monitoring)
        self.btn_admin_login.clicked.connect(self._handle_admin_button_click)
        self.btn_cfg_connection.clicked.connect(self.open_connection_settings)
        self.btn_cfg_over.clicked.connect(self.open_overtemp_config)
        self.btn_cfg_offset.clicked.connect(self.open_offset_config)
        self.btn_cfg_logpath.clicked.connect(self.open_logpath_config)
        self.btn_emg_toggle.clicked.connect(self.manual_emergency_toggle)
        self.btn_reset.clicked.connect(self.reset_system)
        self.btn_open_log.clicked.connect(self.open_log_folder)

        self._apply_admin_state(False)
        self._apply_emergency_state()
        self._refresh_monitor_button()
        return right_box

    def _apply_admin_state(self, logged_in: bool):
        """Enable / dim the config buttons based on admin login state."""
        for btn in (
            self.btn_cfg_connection,
            self.btn_cfg_over,
            self.btn_cfg_offset,
            self.btn_cfg_logpath,
        ):
            btn.setEnabled(logged_in)
            btn.setToolTip("" if logged_in else "Admin login required")

    def _apply_emergency_state(self):
        """Apply EMG MANUAL + Reset visual / enabled state based on the
        current 3-stage authorization flags.

        Stage 0 (no admin login)  -> disabled, tooltip
        Stage 1 (admin logged in) -> enabled, dim style + tooltip
                                     (clicking opens the unlock dialog)
        Stage 2 (emergency unlocked) -> enabled, theme defaults
        """
        for btn in (self.btn_emg_toggle, self.btn_reset):
            if self.emergency_unlocked:
                btn.setEnabled(True)
                btn.setStyleSheet("")
                btn.setToolTip("")
            elif self.admin_session_user:
                btn.setEnabled(True)
                btn.setStyleSheet(
                    "color: #9CA3AF; background-color: #E5E7EB; "
                    "border: 1px solid #D1D5DB; border-radius: 6px;"
                )
                btn.setToolTip("Admin login required")
            else:
                btn.setEnabled(False)
                btn.setStyleSheet("")
                btn.setToolTip("Admin login required")

    # ------------------------------------------------------------------
    # Monitoring arm / disarm (Start/Stop Monitoring)
    # ------------------------------------------------------------------
    def _refresh_monitor_button(self):
        """Update the Start/Stop Monitoring button text + colour from armed state."""
        if self._monitoring_armed:
            self.btn_monitor.setText("■ Stop Monitoring")
            self.btn_monitor.setStyleSheet(
                "background-color: #DC2626; color: white; font-weight: bold; "
                "border: none; border-radius: 6px;"
            )
            self.btn_monitor.setToolTip("Monitoring active — click to stop (admin)")
        else:
            self.btn_monitor.setText("▶ Start Monitoring")
            self.btn_monitor.setStyleSheet(
                "background-color: #16A34A; color: white; font-weight: bold; "
                "border: none; border-radius: 6px;"
            )
            self.btn_monitor.setToolTip("Protection is OFF — click to start monitoring")

    def _show_standby(self):
        """Show a calm STANDBY status (used while protection is disarmed)."""
        if self._temp_label_faulted:
            self._temp_label_faulted = False
            self.lbl_temp.setStyleSheet("color: #1D4ED8; font-size: 72pt; font-weight: 800;")
        self.lbl_status.setText("STANDBY")
        self.lbl_status.setStyleSheet("color: #6B7280; font-weight: bold; font-size: 50pt;")

    def toggle_monitoring(self):
        if self._monitoring_armed:
            self._disarm_monitoring()
        else:
            self._arm_monitoring()

    def _arm_monitoring(self):
        """Arm protection. Only allowed when the WAGO is connected and a valid
        temperature is currently flowing, so we never arm straight into a fault."""
        healthy = (
            self._wago_connected
            and not self.sensor_fault_active
            and (time.time() - self._last_valid_temp_ts) <= self.SENSOR_STALE_SECS
        )
        if not healthy:
            QtWidgets.QMessageBox.warning(
                self,
                "Start Monitoring",
                "ยังไม่มีค่าอุณหภูมิที่ถูกต้องจาก WAGO\n"
                "ตรวจสอบการเชื่อมต่อ PLC และสาย TC ให้พร้อมก่อนเริ่มเฝ้าระวัง",
            )
            return

        self._monitoring_armed = True
        self._last_valid_temp_ts = time.time()  # fresh grace period
        self._log_text(f"{self._now_log_prefix()} MONITORING ARMED")
        self._refresh_monitor_button()
        self.lbl_status.setText("NORMAL")
        self.lbl_status.setStyleSheet("color: #16A34A; font-weight: bold; font-size: 50pt;")

    def _disarm_monitoring(self):
        """Disarm protection (admin-gated). Refused while an emergency is active
        so the operator must Reset first."""
        if not self.admin_session_user:
            QtWidgets.QMessageBox.warning(
                self, "Stop Monitoring", "ต้อง admin login ก่อนหยุดเฝ้าระวัง"
            )
            return
        if self.buzzer_triggered or self.manual_relay_active or self._fault_emergency_active:
            QtWidgets.QMessageBox.warning(
                self,
                "Stop Monitoring",
                "มีภาวะฉุกเฉินค้างอยู่ — กด Reset ก่อนจึงจะหยุดเฝ้าระวังได้",
            )
            return
        reply = QtWidgets.QMessageBox.question(
            self,
            "Stop Monitoring",
            "หยุดเฝ้าระวัง?\nเครื่องจะไม่ถูกป้องกัน over-temp / TC fault อีกต่อไป",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if reply != QtWidgets.QMessageBox.Yes:
            return

        self._monitoring_armed = False
        self._log_text(f"{self._now_log_prefix()} MONITORING DISARMED")
        self._refresh_monitor_button()
        self._show_standby()

    def _build_graph_box(self) -> QtWidgets.QGroupBox:
        graph_box = QtWidgets.QGroupBox("Temperature Trend (Real-time, Paged)")
        graph_layout = QtWidgets.QVBoxLayout(graph_box)

        ctrl_layout = QtWidgets.QHBoxLayout()
        ctrl_layout.addWidget(QtWidgets.QLabel("Page:"))

        self.page_combo = QtWidgets.QComboBox()
        self.page_combo.addItem("Realtime (Current)", -1)
        self.page_combo.currentIndexChanged.connect(self.update_graph)
        ctrl_layout.addWidget(self.page_combo)
        ctrl_layout.addStretch()

        self.lbl_page_range = QtWidgets.QLabel(
            self._page_label(int(time.time() // self.PAGE_WIDTH_SEC))
        )
        ctrl_layout.addWidget(self.lbl_page_range)
        graph_layout.addLayout(ctrl_layout)

        # Matplotlib figure
        self.fig = Figure(figsize=(6, 3), tight_layout=False)
        self.ax = self.fig.add_subplot(111)
        self.fig.subplots_adjust(left=0.08, right=0.98, top=0.92, bottom=0.15)

        self.ax.set_title("Temperature Realtime", fontsize=10, fontweight="bold", color="black")
        self.ax.set_xlabel("Seconds within hour", fontsize=10, color="black")
        self.ax.set_ylabel("Temperature (°C)", fontsize=10, color="black")
        self.ax.set_xlim(0, 3600)
        self.ax.set_ylim(0, 500)
        self.ax.set_xticks(list(range(0, 3601, 600)))
        self.ax.set_yticks(list(range(0, 501, 100)))
        self.ax.grid(True, linestyle="-", alpha=0.5)

        (self.curve_line,) = self.ax.plot([], [], color="#2563EB", linewidth=2)
        (self.threshold_line,) = self.ax.plot(
            [0, 3600], [self.over_temp_threshold] * 2,
            color="#EF4444", linewidth=2, linestyle="--",
        )
        self.th_label = self.ax.text(
            3600, self.over_temp_threshold,
            self._threshold_label_text(),
            color="#EF4444", ha="right", va="bottom", fontsize=10,
        )

        self.canvas = FigureCanvas(self.fig)
        self.canvas.setMinimumHeight(260)
        graph_layout.addWidget(self.canvas, 1)
        return graph_box

    # ------------------------------------------------------------------
    # Logging (CSV)
    # ------------------------------------------------------------------
    def _ensure_log_dir(self):
        try:
            os.makedirs(self.log_dir, exist_ok=True)
        except Exception as e:
            print("[LOG PATH ERROR]", e)

    def init_log_for_today(self):
        """Open (or rotate to) today's text log file. Format is plain text:
        one line per event with `YYYY-MM-DD HH:MM:SS ...` prefix."""
        self._ensure_log_dir()
        date_str = datetime.now().strftime("%Y-%m-%d")
        self.log_filename = os.path.join(self.log_dir, f"temp_log_{date_str}.txt")
        try:
            self.log_file = open(self.log_filename, "a", encoding="utf-8")
            self._log_date = date_str
        except Exception as e:
            print(f"[Log Init Error] {e}")
            self.log_file = None
            self._log_date = None

    def _log_text(self, line: str):
        """Append a line to today's text log file. Rotates the file when the
        wall-clock date changes (so each calendar day gets its own file)."""
        today = datetime.now().strftime("%Y-%m-%d")
        if self.log_file is None or self._log_date != today:
            if self.log_file is not None:
                try:
                    self.log_file.close()
                except Exception:
                    pass
                self.log_file = None
            self.init_log_for_today()
            if self.log_file is None:
                return
        try:
            self.log_file.write(line + "\n")
            self.log_file.flush()
        except Exception as e:
            print(f"[Log Write Error] {e}")

    def _now_log_prefix(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def log_overtemp_event(self, temp_raw: float, temp_adj: float):
        self._log_text(
            f"{self._now_log_prefix()} ALERT {temp_adj:.1f} C "
            f"threshold={self.over_temp_threshold:.1f} C raw={temp_raw:.1f} C"
        )

    def log_config_change(self, user: str, old_th: float, new_th: float, old_off: float, new_off: float):
        self._log_text(
            f"{self._now_log_prefix()} CONFIG by {user} "
            f"threshold {old_th:.1f}->{new_th:.1f} "
            f"offset {old_off:+.2f}->{new_off:+.2f}"
        )

    def log_temperature_sample(self, timestamp: float, temp_adj: float):
        current_second = int(timestamp)
        if self._last_temp_log_second == current_second:
            return

        self._last_temp_log_second = current_second
        self._log_text(
            f"{datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S')} "
            f"{temp_adj:.1f} C"
        )

    # ------------------------------------------------------------------
    # Connection status
    # ------------------------------------------------------------------
    def _refresh_conn_label(self):
        def dot(connected: bool) -> str:
            color = "#16A34A" if connected else "#DC2626"
            return f'<span style="color: {color}; font-size: 14pt;">●</span>'

        def status_html(connected: bool) -> str:
            if connected:
                return "ONLINE"
            return '<span style="color: #DC2626;">OFFLINE</span>'

        def detail(text: str) -> str:
            return f'<span style="color: #6B7280; font-weight: normal;">{text}</span>'

        wago_part = (
            f"{dot(self._wago_connected)} PLC WAGO: {status_html(self._wago_connected)}"
        )
        if self._wago_connected:
            wago_part += f"  {detail(f'{self.wago_ip} | Reg: {self.wago_addr}')}"

        ard_port = getattr(self, "active_relay_port", None) or self.relay_port
        ard_part = (
            f"{dot(self._relay_connected)} Arduino: {status_html(self._relay_connected)}"
        )
        if self._relay_connected:
            ard_part += f"  {detail(ard_port)}"

        self.lbl_conn_status.setText(f"{wago_part} &nbsp;&nbsp; {ard_part}")

    @QtCore.pyqtSlot(bool)
    def update_connection_status(self, connected):
        was_connected = getattr(self, "_wago_connected", False)
        self._wago_connected = connected
        if connected and not was_connected:
            # Fresh grace period on (re)connect so the watchdog does not trip
            # before the first reading arrives.
            self._last_valid_temp_ts = time.time()
        if not connected:
            self.lbl_temp.setText("No Signal")
            # Flip status to OFFLINE only when no alarm is currently displayed
            if self.lbl_status.text() == "NORMAL":
                self.lbl_status.setText("OFFLINE")
                self.lbl_status.setStyleSheet(
                    "color: #DC2626; font-weight: bold; font-size: 50pt;"
                )
        self._refresh_conn_label()

    @QtCore.pyqtSlot(bool)
    def update_relay_status(self, connected):
        self._relay_connected = connected
        self._refresh_conn_label()

    # ------------------------------------------------------------------
    # Temperature handling (auto emergency logic)
    # ------------------------------------------------------------------
    @QtCore.pyqtSlot(float)
    def handle_new_temp(self, temp_raw: float):
        now_ts = time.time()
        self._last_valid_temp_ts = now_ts  # valid reading -> not stale
        temp_adj = temp_raw + self.temp_offset

        self.lbl_temp.setText(f"{temp_adj:.1f} °C")
        if self._temp_label_faulted:
            # A valid reading arrived after a fault display -> restore normal color
            self._temp_label_faulted = False
            self.lbl_temp.setStyleSheet("color: #1D4ED8; font-size: 72pt; font-weight: 800;")

        # WAGO still updates about every 0.2s; normal temp log is once per second.
        self.log_temperature_sample(now_ts, temp_adj)

        # If a TC fault tripped the emergency, a valid reading means recovery.
        # Drive recovery here (not the normal over/under logic) so the fault
        # flag is cleared consistently and we don't leave it stuck.
        if self._fault_emergency_active:
            self._recover_sensor_fault_if_active()
            self._append_graph_data(now_ts, temp_adj)
            self.update_graph()
            return

        # If manual EMG is locked, just log data — do not run auto logic
        if self.emg_manual_lock:
            self._append_graph_data(now_ts, temp_adj)
            self.update_graph()
            return

        # Protection disarmed -> show STANDBY, never run auto over-temp / trip logic
        if not self._monitoring_armed:
            self._show_standby()
            self._append_graph_data(now_ts, temp_adj)
            self.update_graph()
            return

        if temp_adj >= self.over_temp_threshold:
            self._on_over_temp(temp_raw, temp_adj)
        else:
            self._on_under_temp(temp_adj)

        self._append_graph_data(now_ts, temp_adj)
        self.update_graph()

    def _start_status_flash(self):
        """Start the orange status-label flashing (no-op if already running)."""
        if not self.status_flash_timer or not self.status_flash_timer.isActive():
            self.status_flash_state = False
            self.status_flash_timer = QtCore.QTimer()
            self.status_flash_timer.timeout.connect(self._flash_status_label)
            self.status_flash_timer.start(250)

    def _start_emergency_sequence(self, log_msg: str):
        """Shared 'buzzer 10s -> relay ON' trigger used by both the
        over-temperature path and the sensor-fault (TC broken) path.

        Sets the emergency flags, sends 'R' to the Arduino, logs the reason and
        starts the 10s UI countdown. The caller owns its own re-entry guard
        (over_temp_active / _fault_emergency_active) and sets the status label
        text + flashing before calling this."""
        # Defense-in-depth: never drive the relay while protection is disarmed.
        if not self._monitoring_armed:
            return
        self.buzzer_triggered = True
        self.emergency_state = 1
        self.manual_relay_active = False  # Will be True after 10s

        self._log_text(f"{self._now_log_prefix()} {log_msg}")
        print(log_msg)

        # Send 'R' to Arduino: emergency sequence
        self.emg_sequence_signal.emit()

        # UI countdown timer (10s) for display only
        self.relay_delay_active = True
        self.countdown_seconds = 10
        self.auto_countdown_timer = QtCore.QTimer()
        self.auto_countdown_timer.timeout.connect(self._auto_countdown_tick)
        self.auto_countdown_timer.start(1000)

    def _on_over_temp(self, temp_raw: float, temp_adj: float):
        if self.over_temp_active:
            return

        self.over_temp_active = True
        self.lbl_status.setText("OVER TEMPERATURE")
        self.lbl_status.setStyleSheet("color: #DC2626; font-weight: bold; font-size: 36pt;")
        self.log_overtemp_event(temp_raw, temp_adj)

        # Start status flashing (orange warning)
        self._start_status_flash()

        # Trigger emergency sequence (only once per over-temp event)
        if self.buzzer_triggered:
            return

        log_msg = (
            f"AUTO EMERGENCY temp={temp_adj:.1f} C "
            f"threshold={self.over_temp_threshold:.1f} C buzzer 10s then relay ON"
        )
        self._start_emergency_sequence(log_msg)

    def _on_under_temp(self, temp_adj: float):
        if self.relay_delay_active and self.buzzer_triggered and not self.manual_relay_active:
            # Still in 10s countdown AND temp dropped below threshold -> AUTO CANCEL
            print(
                f"[Auto Cancel] Temp {temp_adj:.1f}°C < "
                f"Threshold {self.over_temp_threshold:.1f}°C -> Cancel emergency"
            )

            self.full_reset_signal.emit()

            if hasattr(self, 'auto_countdown_timer') and self.auto_countdown_timer and self.auto_countdown_timer.isActive():
                self.auto_countdown_timer.stop()
                self.auto_countdown_timer = None

            if self.status_flash_timer and self.status_flash_timer.isActive():
                self.status_flash_timer.stop()
                self.status_flash_timer = None

            # Reset state so it can re-trigger if temp rises again
            self.buzzer_triggered = False
            self.emergency_state = 0
            self.relay_delay_active = False
            self.over_temp_active = False

            self.lbl_status.setText("NORMAL")
            self.lbl_status.setStyleSheet("color: #16A34A; font-weight: bold; font-size: 50pt;")
        elif not self.buzzer_triggered:
            # No emergency was triggered, show NORMAL
            self.lbl_status.setText("NORMAL")
            self.lbl_status.setStyleSheet("color: #16A34A; font-weight: bold; font-size: 50pt;")
            self.over_temp_active = False
        else:
            # Relay already latched -> only Reset button can turn off
            self.over_temp_active = False

    def _auto_countdown_tick(self):
        """UI countdown for auto emergency display only (Arduino handles actual timing)."""
        self.countdown_seconds -= 1
        if self.countdown_seconds > 0:
            self.lbl_status.setText(f"EMERGENCY: {self.countdown_seconds}s")
        else:
            if hasattr(self, 'auto_countdown_timer') and self.auto_countdown_timer:
                self.auto_countdown_timer.stop()
                self.auto_countdown_timer = None
            self.relay_delay_active = False
            self.manual_relay_active = True
            self.lbl_status.setText("!!RELAY ACTIVE!!")
            self.lbl_status.setStyleSheet("color: #B91C1C; font-weight: bold; font-size: 36pt;")
            if self.status_flash_timer and self.status_flash_timer.isActive():
                self.status_flash_timer.stop()
                self.status_flash_timer = None
            print("[Auto Emergency] Relay activated by Arduino after 10-second buzzer")

    # ------------------------------------------------------------------
    # Sensor (TC) fault handling — fail-safe for broken / unplugged TC
    # ------------------------------------------------------------------
    @QtCore.pyqtSlot(bool)
    def handle_sensor_fault(self, is_fault: bool):
        """Reader reports an open-circuit reading (TC broken/unplugged) or that
        a healthy reading has resumed. This only updates the display — the
        actual relay trip is decided by the watchdog (so a brief spike that
        recovers within SENSOR_STALE_SECS does not trip the machine)."""
        self.sensor_fault_active = is_fault
        if not is_fault:
            return
        if not self._monitoring_armed:
            # During setup/standby show a calm indicator, NOT a red alarm
            self.lbl_temp.setText("No TC")
            self.lbl_temp.setStyleSheet("color: #6B7280; font-size: 72pt; font-weight: 800;")
            self._temp_label_faulted = True  # a valid reading later restores blue
            self.lbl_status.setText("STANDBY")
            self.lbl_status.setStyleSheet("color: #6B7280; font-weight: bold; font-size: 50pt;")
            return
        if not self._fault_emergency_active:
            # Replace the frozen number with a clear fault indicator
            self.lbl_temp.setText("TC FAULT")
            self.lbl_temp.setStyleSheet("color: #DC2626; font-size: 72pt; font-weight: 800;")
            self._temp_label_faulted = True

    def _check_sensor_watchdog(self):
        """Runs once per second. Trips the emergency sequence when the PLC is
        connected but no valid temperature has arrived for SENSOR_STALE_SECS.

        Gated on _wago_connected so a full comms loss shows OFFLINE only and
        does NOT trip the relay (by design)."""
        if not self._monitoring_armed:
            return  # protection disarmed -> never trip (e.g. during setup)
        if not self._wago_connected:
            return
        if self.emg_manual_lock:
            return
        # Watchdog only TRIPS on staleness. Recovery (valid data resumed) is
        # driven by handle_new_temp so the fault flag clears consistently.
        if (time.time() - self._last_valid_temp_ts) > self.SENSOR_STALE_SECS:
            self._enter_sensor_fault()

    def _enter_sensor_fault(self):
        """Treat 'no valid temperature' as a danger state and run the same
        buzzer-10s -> relay sequence as an over-temperature event."""
        if self._fault_emergency_active:
            return

        self._fault_emergency_active = True
        self.lbl_temp.setText("TC FAULT")
        self.lbl_temp.setStyleSheet("color: #DC2626; font-size: 72pt; font-weight: 800;")
        self._temp_label_faulted = True
        self.lbl_status.setText("SENSOR FAULT")
        self.lbl_status.setStyleSheet("color: #DC2626; font-weight: bold; font-size: 36pt;")
        self._start_status_flash()

        log_msg = (
            f"SENSOR FAULT (TC open circuit / no valid reading > "
            f"{self.SENSOR_STALE_SECS:.0f}s) buzzer 10s then relay ON"
        )
        self._start_emergency_sequence(log_msg)

    def _recover_sensor_fault_if_active(self):
        """Valid temperatures have resumed. If a TC fault was tripped and we are
        still inside the 10s buzzer window, auto-cancel (mirrors _on_under_temp).
        If the relay has already latched, leave it — only Reset clears it."""
        if not self._fault_emergency_active:
            return

        if self.relay_delay_active and self.buzzer_triggered and not self.manual_relay_active:
            print("[Auto Cancel] TC reading restored during countdown -> Cancel emergency")
            self._log_text(
                f"{self._now_log_prefix()} SENSOR FAULT cleared during countdown - auto cancel"
            )
            self.full_reset_signal.emit()

            if getattr(self, 'auto_countdown_timer', None) and self.auto_countdown_timer.isActive():
                self.auto_countdown_timer.stop()
                self.auto_countdown_timer = None
            if self.status_flash_timer and self.status_flash_timer.isActive():
                self.status_flash_timer.stop()
                self.status_flash_timer = None

            self._fault_emergency_active = False
            self.buzzer_triggered = False
            self.emergency_state = 0
            self.relay_delay_active = False
            self.over_temp_active = False

            self.lbl_status.setText("NORMAL")
            self.lbl_status.setStyleSheet("color: #16A34A; font-weight: bold; font-size: 50pt;")
        # else: relay latched — wait for admin Reset (handled by reset_system)

    # ------------------------------------------------------------------
    # Graph buffer + display
    # ------------------------------------------------------------------
    def _append_graph_data(self, ts: float, temp: float):
        """Append a sample to the rolling buffer. `ts` is an absolute Unix
        timestamp; page index is derived as `int(ts // PAGE_WIDTH_SEC)` so it
        becomes 'epoch hour' aligned to the host clock."""
        self.data.append((ts, temp))

        cutoff = ts - self.max_window_secs
        while self.data and self.data[0][0] < cutoff:
            self.data.popleft()

        new_page_idx = int(ts // self.PAGE_WIDTH_SEC)
        new_min_idx = int(self.data[0][0] // self.PAGE_WIDTH_SEC)
        changed = (
            new_page_idx != self.max_page_index_seen
            or new_min_idx != self.min_page_index_seen
        )
        self.max_page_index_seen = new_page_idx
        self.min_page_index_seen = new_min_idx
        if changed:
            self._refresh_page_combo()

    def _page_label(self, page_idx: int) -> str:
        start_dt = datetime.fromtimestamp(page_idx * self.PAGE_WIDTH_SEC)
        end_dt = datetime.fromtimestamp((page_idx + 1) * self.PAGE_WIDTH_SEC)
        # Show date once if start/end fall on the same day
        if start_dt.date() == end_dt.date():
            return f"{start_dt.strftime('%Y-%m-%d %H:%M')}–{end_dt.strftime('%H:%M')}"
        return f"{start_dt.strftime('%m-%d %H:%M')}–{end_dt.strftime('%m-%d %H:%M')}"

    def _refresh_page_combo(self):
        current_page = self.current_page_index()

        self.page_combo.blockSignals(True)
        self.page_combo.clear()
        self.page_combo.addItem("Realtime (Current)", -1)
        if self.min_page_index_seen >= 0 and self.max_page_index_seen >= 0:
            for i in range(self.min_page_index_seen, self.max_page_index_seen + 1):
                self.page_combo.addItem(self._page_label(i), i)
        if current_page == -1:
            self.page_combo.setCurrentIndex(0)
        else:
            # Re-select the same page if it's still in the (rolling) window
            for slot in range(self.page_combo.count()):
                if self.page_combo.itemData(slot, QtCore.Qt.UserRole) == current_page:
                    self.page_combo.setCurrentIndex(slot)
                    break
            else:
                self.page_combo.setCurrentIndex(0)
        self.page_combo.blockSignals(False)

    def current_page_index(self) -> int:
        idx = self.page_combo.currentIndex()
        if idx <= 0:
            return -1
        data = self.page_combo.itemData(idx, QtCore.Qt.UserRole)
        return int(data) if data is not None else -1

    def update_graph(self):
        if not self.data:
            return

        last_t = self.data[-1][0]

        page_idx = self.current_page_index()
        if page_idx == -1:
            page_idx = int(last_t // self.PAGE_WIDTH_SEC)

        start = page_idx * self.PAGE_WIDTH_SEC
        end = (page_idx + 1) * self.PAGE_WIDTH_SEC

        subset = [(t, v) for (t, v) in self.data if start <= t < end]
        if not subset:
            self.curve_line.set_data([], [])
        else:
            xs, ys = zip(*subset)
            xs_rel = [x - start for x in xs]
            self.curve_line.set_data(xs_rel, ys)

        self.ax.set_xlim(0, 3600)
        self.ax.set_ylim(0, 500)

        self.lbl_page_range.setText(self._page_label(page_idx))

        self.ax.set_xticks(list(range(0, 3601, 600)))
        self.ax.set_yticks(list(range(0, 501, 100)))

        self._update_threshold_line()

    def _update_threshold_line(self):
        """Refresh the dashed threshold line + label on the graph. Safe to
        call even when self.data is empty — only touches threshold artists.

        The line spans the full x-axis (0 .. PAGE_WIDTH_SEC) so it reaches the
        right edge, and its y tracks the current over-temp threshold."""
        x_end = self.PAGE_WIDTH_SEC
        self.threshold_line.set_data([0, x_end], [self.over_temp_threshold] * 2)
        self.th_label.set_text(self._threshold_label_text())
        self.th_label.set_position((x_end, self.over_temp_threshold))
        self.canvas.draw_idle()

    def _threshold_label_text(self) -> str:
        return f"TH {self.over_temp_threshold:.1f} °C"

    # ------------------------------------------------------------------
    # Admin login / authorization
    # ------------------------------------------------------------------
    def _handle_admin_button_click(self):
        """Single click handler — dispatches to login or logout based on state."""
        if self.admin_session_user:
            self.logout_admin_session()
        else:
            self.login_admin_session()

    # Soft pastel cues so the Login/Logout button reads at a glance:
    # green = logged out (safe to press), orange = currently logged in.
    # Hover/pressed states deepen the shade so the operator gets clear
    # tactile feedback that the click landed.
    _LOGIN_BTN_STYLE = """
        QPushButton {
            background-color: #BBF7D0;
            color: #064E3B;
            font-weight: bold;
            border: 2px solid #000000;
            border-radius: 6px;
        }
        QPushButton:hover  { background-color: #86EFAC; }
        QPushButton:pressed {
            background-color: #4ADE80;
            padding-top: 2px;
        }
    """
    _LOGOUT_BTN_STYLE = """
        QPushButton {
            background-color: #FED7AA;
            color: #7C2D12;
            font-weight: bold;
            border: 2px solid #000000;
            border-radius: 6px;
        }
        QPushButton:hover  { background-color: #FDBA74; }
        QPushButton:pressed {
            background-color: #FB923C;
            padding-top: 2px;
        }
    """

    def _set_admin_button_logged_in(self):
        self.btn_admin_login.setText("Logout")
        self.btn_admin_login.setEnabled(True)
        self.btn_admin_login.setStyleSheet(self._LOGOUT_BTN_STYLE)

    def _set_admin_button_logged_out(self):
        self.btn_admin_login.setText("Login")
        self.btn_admin_login.setEnabled(True)
        self.btn_admin_login.setStyleSheet(self._LOGIN_BTN_STYLE)

    def login_admin_session(self):
        """Stage 0 → Stage 1 transition: open the modal LoginDialog and, on
        success, unlock the four config buttons. EMG / Reset stay locked
        until a separate unlock (see _unlock_emergency)."""
        login = LoginDialog(self, message="Admin Login\nEnter username / password")
        if login.exec_() != QtWidgets.QDialog.Accepted:
            return

        username = login.username or "unknown"
        self.admin_session_user = username
        self.last_admin_user = username
        self._refresh_admin_label()
        self._set_admin_button_logged_in()
        self._apply_admin_state(True)
        self._apply_emergency_state()  # stage 0 → stage 1: now clickable but dim

    def logout_admin_session(self):
        """Clear admin session and revert UI to Stage 0. Physical alarm /
        relay state is intentionally NOT touched — a latched relay must be
        cleared by logging back in and pressing Reset."""
        self.admin_session_user = None
        self.emergency_unlocked = False
        self._set_admin_button_logged_out()
        self._refresh_admin_label()
        self._apply_admin_state(False)
        self._apply_emergency_state()

    def _unlock_emergency(self) -> bool:
        """Stage 1/0 → Stage 2 transition: prompt for credentials and, on
        success, unlock both EMG MANUAL and Reset together."""
        login = LoginDialog(
            self, message="Unlock Emergency Controls\nEnter username / password"
        )
        if login.exec_() != QtWidgets.QDialog.Accepted:
            return False

        username = login.username or "unknown"
        # Treat unlocking emergency as also being logged in
        if not self.admin_session_user:
            self.admin_session_user = username
            self._set_admin_button_logged_in()
            self._apply_admin_state(True)
        self.last_admin_user = username
        self.emergency_unlocked = True
        self._apply_emergency_state()
        self._refresh_admin_label()
        return True

    def _refresh_admin_label(self):
        if not self.admin_session_user:
            self.lbl_admin_session.setText("Admin: locked")
            self.lbl_admin_session.setStyleSheet("font-size: 9pt; color: #6B7280;")
            return
        suffix = " + EMG" if self.emergency_unlocked else ""
        self.lbl_admin_session.setText(f"Admin: {self.admin_session_user}{suffix}")
        self.lbl_admin_session.setStyleSheet(
            "font-size: 9pt; color: #047857; font-weight: bold;"
        )

    def ensure_config_login(self) -> bool:
        """Last-line check before opening a config dialog. With the new flow
        the config buttons are already disabled until Stage 1, so this should
        only be reached when admin_session_user is set — return True directly."""
        if self.admin_session_user:
            return True
        # Fallback: prompt for login (e.g. if a config button is invoked
        # programmatically before the user logged in)
        self.login_admin_session()
        return self.admin_session_user is not None

    # ------------------------------------------------------------------
    # Manual emergency / reset
    # ------------------------------------------------------------------
    def manual_emergency_toggle(self):
        """EMG MANUAL button handler - ON ONLY. OFF is via Reset button."""
        if self.emg_manual_lock:
            return
        # Stage 0/1 → Stage 2: clicking the locked button only triggers the
        # unlock dialog. The user clicks again to actually fire the sequence.
        if not self.emergency_unlocked:
            self._unlock_emergency()
            return
        # Stage 2: still gate on the 3-second hold for this dangerous action
        if HoldToConfirmDialog("EMG MANUAL", self).exec_() != QtWidgets.QDialog.Accepted:
            return

        self.emg_manual_lock = True
        self.btn_emg_toggle.setEnabled(False)

        log_msg = (
            f"EMERGENCY MANUAL ACTIVATED by {self.last_admin_user or 'unknown'} "
            f"- Buzzer 10s then Relay ON (Arduino sequence)"
        )
        self._log_text(f"{self._now_log_prefix()} {log_msg}")
        print(log_msg)

        # Send 'R' to Arduino
        self.emg_sequence_signal.emit()

        self.emergency_state = 1
        self.manual_relay_active = False

        # UI countdown timer
        self.countdown_seconds = 10
        self.countdown_timer = QtCore.QTimer()
        self.countdown_timer.timeout.connect(self._update_countdown)
        self.countdown_timer.start(1000)

        # Schedule UI update after 10 seconds
        self.manual_relay_timer = QtCore.QTimer()
        self.manual_relay_timer.setSingleShot(True)
        self.manual_relay_timer.timeout.connect(self._activate_manual_emergency_relay)
        self.manual_relay_timer.start(10000)

        # Flashing effect
        self.flash_state = False
        self.flash_timer = QtCore.QTimer()
        self.flash_timer.timeout.connect(self._flash_button)
        self.flash_timer.start(500)

        self.lbl_status.setText("!!EMERGENCY!!")
        self.lbl_status.setStyleSheet("color: #B91C1C; font-weight: bold; font-size: 50pt;")
        self.btn_emg_toggle.setText(f"🔒 EMG MANUAL: {self.countdown_seconds}s")

        # Highlight Reset button so user knows where to stop
        self.btn_reset.setStyleSheet(
            "background-color: #2563EB; color: white; font-weight: bold; "
            "font-size: 10pt; border: 2px solid #1D4ED8; border-radius: 4px;"
        )
        self.btn_reset.setText("🔒 ⏹ Reset ")

    def _flash_button(self):
        """Flash EMG MANUAL button between red colors for danger warning."""
        self.flash_state = not self.flash_state
        if self.flash_state:
            self.btn_emg_toggle.setStyleSheet("background-color: #DC2626; color: white; font-weight: bold;")
        else:
            self.btn_emg_toggle.setStyleSheet("background-color: #991B1B; color: white; font-weight: bold;")

    def _flash_status_label(self):
        """Flash status label between orange colors for over temperature warning."""
        self.status_flash_state = not self.status_flash_state
        if self.status_flash_state:
            self.lbl_status.setStyleSheet("color: #EA580C; font-weight: bold; font-size: 36pt;")
        else:
            self.lbl_status.setStyleSheet("color: #C2410C; font-weight: bold; font-size: 36pt;")

    def _update_countdown(self):
        """Update countdown display on EMG MANUAL button."""
        self.countdown_seconds -= 1
        if self.countdown_seconds > 0:
            self.btn_emg_toggle.blockSignals(True)
            self.btn_emg_toggle.setText(f"🔒 EMG MANUAL: {self.countdown_seconds}s")
            self.btn_emg_toggle.blockSignals(False)
        else:
            if self.countdown_timer:
                self.countdown_timer.stop()
                self.countdown_timer = None

    def _activate_manual_emergency_relay(self):
        """UI update after 10-second countdown. Arduino has already activated relay."""
        if self.emergency_state == 1:
            self.manual_relay_active = True

            if self.countdown_timer and self.countdown_timer.isActive():
                self.countdown_timer.stop()
                self.countdown_timer = None

            if self.flash_timer and self.flash_timer.isActive():
                self.flash_timer.stop()
                self.flash_timer = None

            self.btn_emg_toggle.setStyleSheet("background-color: #DC2626; color: white; font-weight: bold;")
            self.btn_emg_toggle.setText("🔒 EMG MANUAL: ON")
            self.lbl_status.setText("!!RELAY ACTIVE!!")
            self.lbl_status.setStyleSheet("color: #B91C1C; font-weight: bold; font-size: 36pt;")
            print("[Relay] Manual emergency relay activated by Arduino - LATCHED ON")

    def reset_system(self):
        """Reset emergency system. Sends 'H' to Arduino: relay OFF + buzzer OFF."""
        # Stage 0/1 → Stage 2: clicking the locked Reset button just unlocks
        # both EMG + Reset; user clicks again to actually reset.
        if not self.emergency_unlocked:
            self._unlock_emergency()
            return

        self.emg_manual_lock = False
        self.manual_relay_active = False

        if self.emergency_state != 0:
            self.emergency_state = 0
            self.full_reset_signal.emit()

        # Stop all timers
        for attr in ("manual_relay_timer", "countdown_timer", "flash_timer", "status_flash_timer"):
            timer = getattr(self, attr, None)
            if timer and timer.isActive():
                timer.stop()
            setattr(self, attr, None)
        if hasattr(self, 'auto_countdown_timer') and self.auto_countdown_timer and self.auto_countdown_timer.isActive():
            self.auto_countdown_timer.stop()
            self.auto_countdown_timer = None

        # Re-enable EMG button
        self.btn_emg_toggle.setEnabled(True)
        self.btn_emg_toggle.setText("🔒 EMG MANUAL: OFF")
        self.btn_emg_toggle.setStyleSheet("")

        # Reset button back to normal
        self.btn_reset.setStyleSheet("")
        self.btn_reset.setText("🔒 Reset")

        self.over_temp_active = False
        self.buzzer_triggered = False
        self.relay_delay_active = False
        self._fault_emergency_active = False
        self.sensor_fault_active = False
        # Give the watchdog a fresh grace period so it doesn't immediately
        # re-trip if the TC is still being reconnected.
        self._last_valid_temp_ts = time.time()

        self.lbl_status.setText("NORMAL")
        self.lbl_status.setStyleSheet("color: #16A34A; font-weight: bold; font-size: 50pt;")

        self.data.clear()
        self.curve_line.set_data([], [])
        self._update_threshold_line()
        self.start_time = time.time()
        self.max_page_index_seen = -1
        self.min_page_index_seen = -1
        self.page_combo.clear()
        self.page_combo.addItem("Realtime (Current)", -1)
        self.lbl_page_range.setText(self._page_label(int(self.start_time // self.PAGE_WIDTH_SEC)))

    # ------------------------------------------------------------------
    # Over-temp popup (kept for compatibility, no longer auto-shown)
    # ------------------------------------------------------------------
    def show_overtemp_popup(self, temp_adj: float):
        popup = QtWidgets.QMessageBox(self)
        popup.setIcon(QtWidgets.QMessageBox.Warning)
        popup.setWindowTitle("OVER TEMPERATURE ALERT")
        popup.setText(
            f"<div style='font-size:22pt; color:#DC2626; font-weight:bold;'>"
            f"OVER TEMPERATURE!"
            f"</div>"
            f"<div style='font-size:14pt; margin-top:10px;'>"
            f"Current Temperature: <b>{temp_adj:.2f} °C</b><br>"
            f"Threshold: <b>{self.over_temp_threshold:.1f} °C</b>"
            f"</div>"
        )
        popup.setStandardButtons(QtWidgets.QMessageBox.Ok)
        popup.exec_()

    # ------------------------------------------------------------------
    # Config dialog handlers
    # ------------------------------------------------------------------
    def open_connection_settings(self):
        if not self.ensure_config_login():
            return

        # Make Start Monitoring + EMG/Reset visible inside the dialog
        # (they're hidden orphan widgets in the main window)
        self._refresh_monitor_button()
        self.btn_monitor.show()
        self.btn_emg_toggle.show()
        self.btn_reset.show()
        dlg = ConnectionSetupDialog(
            self.wago_ip,
            self.wago_addr,
            self.relay_port,
            auto_open_enabled=self.auto_open_enabled,
            auto_open_target_path=str(auto_open.target_exe_path()),
            monitor_btn=self.btn_monitor,
            emg_btn=self.btn_emg_toggle,
            reset_btn=self.btn_reset,
            parent=self,
        )
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            old_connection = (self.wago_ip, self.wago_addr, self.relay_port)
            old_auto_open = self.auto_open_enabled

            self.wago_ip = dlg.ip_address
            self.wago_addr = dlg.temp_address
            self.relay_port = dlg.com_port
            self.auto_open_enabled = dlg.auto_open_enabled

            self.save_current_config()
            if self.auto_open_enabled != old_auto_open:
                if not self._apply_auto_open_runtime(self.auto_open_enabled):
                    self.auto_open_enabled = old_auto_open
                    self.save_current_config()
                    return

            if (self.wago_ip, self.wago_addr, self.relay_port) != old_connection:
                msg = QtWidgets.QMessageBox(self)
                msg.setIcon(QtWidgets.QMessageBox.Information)
                msg.setWindowTitle("Restart Required")
                msg.setText(
                    "<div style='font-size:12pt;'>"
                    "<b>Connection settings updated successfully!</b><br><br>"
                    "Please <b>restart the application</b> for changes to take effect."
                    "</div>"
                )
                msg.exec_()
            elif self.auto_open_enabled != old_auto_open:
                QtWidgets.QMessageBox.information(
                    self,
                    "Auto Open App",
                    "Auto Open App setting updated successfully.",
                )

    def open_overtemp_config(self):
        if not self.ensure_config_login():
            return

        old_th = self.over_temp_threshold
        old_off = self.temp_offset

        dlg = OverTempDialog(self.over_temp_threshold, self)
        dlg.config_changed.connect(
            lambda new_th: self.apply_config(new_th, old_th, old_off, kind="threshold")
        )
        dlg.exec_()

    def open_offset_config(self):
        if not self.ensure_config_login():
            return

        old_th = self.over_temp_threshold
        old_off = self.temp_offset

        dlg = OffsetDialog(self.temp_offset, self)
        dlg.config_changed.connect(
            lambda new_off: self.apply_config(new_off, old_th, old_off, kind="offset")
        )
        dlg.exec_()

    def open_logpath_config(self):
        if not self.ensure_config_login():
            return

        dlg = LogPathDialog(self.log_dir, self)
        dlg.config_changed.connect(self.apply_log_path)
        dlg.exec_()

    def apply_config(self, value: float, old_th: float, old_off: float, kind: str):
        if kind == "threshold":
            new_th = value
            new_off = old_off
        else:
            new_th = old_th
            new_off = value

        self.over_temp_threshold = new_th
        self.temp_offset = new_off

        self.lbl_threshold.setText(f"Over Temp Threshold: {self.over_temp_threshold:.1f} °C")
        self.lbl_offset.setText(f"Offset: {self.temp_offset:+.2f} °C")

        user = self.last_admin_user or "unknown"
        self.log_config_change(user, old_th, new_th, old_off, new_off)

        self.save_current_config()
        self._update_threshold_line()
        self.update_graph()

    def apply_log_path(self, new_path: str):
        if self.log_file:
            self.log_file.close()
            self.log_file = None
            self._log_date = None

        self.log_dir = new_path
        self.lbl_log_path.setText(f"Log Path: {self.log_dir}")
        self.init_log_for_today()
        self.save_current_config()

    # ------------------------------------------------------------------
    # Log folder + window close
    # ------------------------------------------------------------------
    def open_log_folder(self):
        try:
            self._ensure_log_dir()
            path = os.path.abspath(self.log_dir)
            if sys.platform.startswith("win"):
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Open Log Folder", f"Cannot open log folder:\n{e}")

    def closeEvent(self, event):
        if self.auto_open_enabled:
            reply = QtWidgets.QMessageBox.question(
                self,
                "Auto Open App",
                "Auto Open App is enabled.\n\n"
                "If you close this window, the app will open again automatically.\n\n"
                "Close the app now?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No,
            )
            if reply != QtWidgets.QMessageBox.Yes:
                event.ignore()
                return
            if not self._apply_auto_open_runtime(True):
                event.ignore()
                return

        if self.sensor_watchdog is not None:
            self.sensor_watchdog.stop()

        if self.wago_thread is not None:
            self.wago_thread.stop()
            self.wago_thread.wait()

        if self.relay_thread is not None:
            self.relay_thread.stop()
            self.relay_thread.wait()

        if self.log_file:
            self.log_file.close()

        event.accept()
