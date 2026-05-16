"""Temperature Dashboard - Entry point.

WAGO 750-362 (Modbus TCP) for Thermocouple reading
Arduino-controlled Relay (with buzzer 10s -> relay latched sequence)
Compatible with pymodbus version 2.5.3

Code is organized under the `app/` package:
    app/constants.py            - shared constants (admin user, config path)
    app/utils.py                - Thai digit normalizer
    app/workers/wago_reader.py  - Modbus TCP reader thread (WagoReader)
    app/workers/arduino_relay.py- Serial relay controller thread (ArduinoRelay)
    app/dialogs/                - Login, hold-to-confirm, connection, config dialogs
    app/ui/main_window.py       - MainWindow (dashboard)
    app/ui/theme.py             - Qt stylesheet
"""
import sys

from app import auto_open


def _arg_value(name: str):
    try:
        return sys.argv[sys.argv.index(name) + 1]
    except (ValueError, IndexError):
        return None


def main():
    if auto_open.WATCHDOG_ARG in sys.argv:
        project_root = _arg_value(auto_open.PROJECT_ROOT_ARG)
        raw_pid = _arg_value(auto_open.WATCH_TARGET_PID_ARG)
        try:
            watch_target_pid = int(raw_pid) if raw_pid else None
        except ValueError:
            watch_target_pid = None
        sys.exit(
            auto_open.watchdog_main(
                project_root=project_root,
                watch_target_pid=watch_target_pid,
            )
        )

    from PyQt5 import QtCore, QtWidgets

    from app.utils import NUMERIC_LOCALE
    from app.ui.main_window import MainWindow

    QtCore.QLocale.setDefault(NUMERIC_LOCALE)
    app = QtWidgets.QApplication(sys.argv)
    w = MainWindow()
    w.showMaximized()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
