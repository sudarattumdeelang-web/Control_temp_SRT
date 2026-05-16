"""Admin login dialog."""
from PyQt5 import QtWidgets

from app.constants import ADMIN_USER, ADMIN_PASS


class LoginDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, message="Admin only\nEnter username / password"):
        super().__init__(parent)
        self.setWindowTitle("Admin Login")
        self.setModal(True)
        self.username = None

        layout = QtWidgets.QVBoxLayout(self)
        lbl_info = QtWidgets.QLabel(message)
        layout.addWidget(lbl_info)

        form = QtWidgets.QFormLayout()
        self.edit_user = QtWidgets.QLineEdit()
        self.edit_pass = QtWidgets.QLineEdit()
        self.edit_pass.setEchoMode(QtWidgets.QLineEdit.Password)
        form.addRow("Username:", self.edit_user)
        form.addRow("Password:", self.edit_pass)
        layout.addLayout(form)

        self.lbl_error = QtWidgets.QLabel("")
        self.lbl_error.setStyleSheet("color: red;")
        layout.addWidget(self.lbl_error)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.accepted.connect(self.check_login)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def check_login(self):
        u = self.edit_user.text().strip()
        p = self.edit_pass.text()

        if u == ADMIN_USER and p == ADMIN_PASS:
            self.username = u
            self.accept()
        else:
            self.lbl_error.setText("Invalid username or password")
