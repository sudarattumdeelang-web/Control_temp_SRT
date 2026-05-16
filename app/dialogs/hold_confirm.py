"""Hold-to-confirm dialog used for danger actions (EMG, Reset)."""
from PyQt5 import QtCore, QtWidgets


class HoldToConfirmDialog(QtWidgets.QDialog):
    HOLD_MS = 3000

    def __init__(self, action_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Confirm {action_name}")
        self.setModal(True)
        self.setMinimumWidth(360)

        self._accepted = False
        self._elapsed = QtCore.QElapsedTimer()

        layout = QtWidgets.QVBoxLayout(self)
        lbl = QtWidgets.QLabel(
            f"🔒 {action_name}\nPress and hold the button for 3 seconds to continue."
        )
        lbl.setWordWrap(True)
        lbl.setStyleSheet("font-weight: bold; color: #991B1B;")
        layout.addWidget(lbl)

        self.progress = QtWidgets.QProgressBar()
        self.progress.setRange(0, self.HOLD_MS)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)

        self.btn_hold = QtWidgets.QPushButton("Hold 3s")
        self.btn_hold.setMinimumHeight(44)
        self.btn_hold.setStyleSheet(
            "background-color: #DC2626; color: white; font-weight: bold; "
            "border: 1px solid #991B1B; border-radius: 6px;"
        )
        self.btn_hold.pressed.connect(self._start_hold)
        self.btn_hold.released.connect(self._cancel_hold)
        layout.addWidget(self.btn_hold)

        btn_cancel = QtWidgets.QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        layout.addWidget(btn_cancel)

        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)

    def _start_hold(self):
        self.progress.setValue(0)
        self._elapsed.restart()
        self.btn_hold.setText("Holding... 3s")
        self.timer.start()

    def _cancel_hold(self):
        if self._accepted:
            return
        self.timer.stop()
        self.progress.setValue(0)
        self.btn_hold.setText("Hold 3s")

    def _tick(self):
        elapsed = self._elapsed.elapsed()
        self.progress.setValue(min(elapsed, self.HOLD_MS))
        remaining = max(0, (self.HOLD_MS - elapsed + 999) // 1000)
        self.btn_hold.setText(f"Holding... {remaining}s")
        if elapsed >= self.HOLD_MS:
            self._accepted = True
            self.timer.stop()
            self.accept()
