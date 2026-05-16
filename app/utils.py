from PyQt5 import QtCore, QtWidgets

DIGIT_TRANS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
THAI_DIGITS = frozenset("๐๑๒๓๔๕๖๗๘๙")
NUMERIC_LOCALE = QtCore.QLocale(QtCore.QLocale.English, QtCore.QLocale.UnitedStates)


def normalize_digits(value) -> str:
    return str(value).translate(DIGIT_TRANS)


def _strip_thai(text: str) -> str:
    return "".join(ch for ch in text if ch not in THAI_DIGITS)


class _ThaiDigitBlocker(QtCore.QObject):
    """Event filter that swallows key/IME events whose text contains Thai digits.

    Installed on a QLineEdit so the keystrokes never reach the widget — the user
    pressing ๑ simply produces no input.
    """

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QtCore.QEvent.KeyPress:
            text = event.text()
            if text and any(ch in THAI_DIGITS for ch in text):
                return True  # consume

        elif et == QtCore.QEvent.InputMethod:
            commit = event.commitString()
            preedit = event.preeditString()
            if (commit and any(ch in THAI_DIGITS for ch in commit)) or (
                preedit and any(ch in THAI_DIGITS for ch in preedit)
            ):
                return True

        return False


# A single shared filter instance is enough — QObject event filters are stateless here
# and Qt allows the same filter to be installed on many widgets.
_BLOCKER_INSTANCE = _ThaiDigitBlocker()


def block_thai_digits(widget):
    """Prevent Thai digits ๐-๙ from being typed into a QLineEdit / QSpinBox / QDoubleSpinBox.

    Also forces the numeric locale so QSpinBox/QDoubleSpinBox display Arabic digits
    regardless of the system locale, and strips any Thai digits already present
    in the initial value (e.g. loaded from an old config.ini).
    """
    if isinstance(widget, QtWidgets.QLineEdit):
        le = widget
    elif isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
        widget.setLocale(NUMERIC_LOCALE)
        le = widget.lineEdit()
    else:
        return

    le.setLocale(NUMERIC_LOCALE)
    le.installEventFilter(_BLOCKER_INSTANCE)

    # Defensive: clean any existing value (e.g. pasted programmatically before install)
    cleaned = _strip_thai(le.text())
    if cleaned != le.text():
        le.setText(cleaned)
