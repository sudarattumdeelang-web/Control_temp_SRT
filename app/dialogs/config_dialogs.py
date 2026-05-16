"""Small config dialogs: Over-temp threshold, offset, log path."""
from PyQt5 import QtCore, QtWidgets

from app.utils import block_thai_digits


class OverTempDialog(QtWidgets.QDialog):
    config_changed = QtCore.pyqtSignal(float)

    def __init__(self, current_threshold: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Config - Over Temperature")
        self.setModal(True)

        layout = QtWidgets.QVBoxLayout(self)
        lbl_th = QtWidgets.QLabel("Over Temp Threshold (°C):")
        layout.addWidget(lbl_th)

        self.spin_th = QtWidgets.QDoubleSpinBox()
        self.spin_th.setRange(-50.0, 800.0)
        self.spin_th.setDecimals(1)
        self.spin_th.setSingleStep(5.0)
        block_thai_digits(self.spin_th)
        self.spin_th.setValue(current_threshold)
        layout.addWidget(self.spin_th)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.accepted.connect(self.apply)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def apply(self):
        th = self.spin_th.value()
        self.config_changed.emit(th)
        self.accept()


class OffsetDialog(QtWidgets.QDialog):
    config_changed = QtCore.pyqtSignal(float)

    def __init__(self, current_offset: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Config - Offset")
        self.setModal(True)

        layout = QtWidgets.QVBoxLayout(self)
        lbl_off = QtWidgets.QLabel("Offset (°C):  (Measured + Offset = Real)")
        layout.addWidget(lbl_off)

        self.spin_off = QtWidgets.QDoubleSpinBox()
        self.spin_off.setRange(-50.0, 50.0)
        self.spin_off.setDecimals(2)
        self.spin_off.setSingleStep(0.1)
        block_thai_digits(self.spin_off)
        self.spin_off.setValue(current_offset)
        layout.addWidget(self.spin_off)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.accepted.connect(self.apply)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def apply(self):
        off = self.spin_off.value()
        self.config_changed.emit(off)
        self.accept()


class LogPathDialog(QtWidgets.QDialog):
    config_changed = QtCore.pyqtSignal(str)

    def __init__(self, current_path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Config - Log Path")
        self.setModal(True)

        layout = QtWidgets.QVBoxLayout(self)
        lbl = QtWidgets.QLabel("Select folder to store log files:")
        layout.addWidget(lbl)

        path_layout = QtWidgets.QHBoxLayout()
        self.edit_path = QtWidgets.QLineEdit(current_path)
        btn_browse = QtWidgets.QPushButton("Browse...")
        btn_browse.clicked.connect(self.browse)
        path_layout.addWidget(self.edit_path)
        path_layout.addWidget(btn_browse)
        layout.addLayout(path_layout)

        self.lbl_error = QtWidgets.QLabel("")
        self.lbl_error.setStyleSheet("color: red;")
        layout.addWidget(self.lbl_error)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.accepted.connect(self.apply)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Log Folder", self.edit_path.text() or "C:/")
        if folder:
            self.edit_path.setText(folder)

    def apply(self):
        path = self.edit_path.text().strip()
        if not path:
            self.lbl_error.setText("Path cannot be empty.")
            return
        self.config_changed.emit(path)
        self.accept()
