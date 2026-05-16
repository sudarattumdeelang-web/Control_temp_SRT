"""Industrial-style stylesheet for the main window."""

INDUSTRIAL_QSS = """
QWidget {
    background-color: #E5E7EB;
    font-family: "Segoe UI", "Tahoma";
    font-size: 11pt;
}
QGroupBox {
    background-color: #F3F4F6;
    border: 1px solid #D1D5DB;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 16px;
}
QGroupBox:title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: #4B5563;
    font-weight: bold;
}
QLabel {
    color: #111827;
}
QPushButton {
    background-color: #D1D5DB;
    border-radius: 6px;
    padding: 6px 10px;
    border: 1px solid #9CA3AF;
}
QPushButton:hover {
    background-color: #E5E7EB;
}
QPushButton:pressed {
    background-color: #9CA3AF;
}
"""
