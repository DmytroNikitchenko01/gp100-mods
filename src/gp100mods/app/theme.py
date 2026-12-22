"""One dark theme for the whole app, like an audio plugin (a QSS stylesheet). Small icons are drawn at start-up; the Inter
font (SIL Open Font License) ships in data/fonts."""
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton

C = dict(bg="#111318", card="#191c23", sidebar="#0b0d10", input="#0e1014", text="#e9ebf0", muted="#8d95a6",
         accent="#ff8c42", accent_hover="#ffa266", on_accent="#1a0f07", border="#272b35", button="#252a34",
         button_hover="#303643", raised="#20242d", warn="#f2c14e", danger="#ff6b6b", ok="#4fd18b", off="#3a404d", track="#2c313d")
# one colour per effect group, taken from the pedal's own effect pictures
FAMILY = ("#6ea8e8", "#ec7f72", "#e0ac52", "#a3b1bf", "#cf9366", "#85cc8a", "#55c6b1", "#a78be0", "#e796b4")


def family_color(i: int) -> str:
    return FAMILY[i] if 0 <= i < len(FAMILY) else C["muted"]


def make_assets(directory: Path) -> dict:
    """Draw the arrows once; returns {name: url usable inside QSS}."""
    directory.mkdir(parents=True, exist_ok=True)
    out = {}

    def paint(name, points, size=16):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C["on_accent"] if name == "check" else C["muted"]), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(*xy) for xy in points])
        p.end()
        path = directory / f"{name}.png"
        pm.save(str(path))
        out[name] = path.as_posix()

    paint("arrow", [(4, 6), (8, 10), (12, 6)])
    paint("check", [(4, 8.5), (7, 11.5), (12, 5)])
    paint("up", [(5, 10), (8, 7), (11, 10)])
    paint("down", [(5, 6), (8, 9), (11, 6)])
    return out


def stylesheet(a: dict) -> str:
    return f"""
* {{ font-family: "Inter", "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif; font-size: 13px; }}
QMainWindow, QWidget#root, QDialog {{ background: {C['bg']}; }}
QWidget {{ color: {C['text']}; }}
QLabel {{ background: transparent; }}
QLabel[muted="true"] {{ color: {C['muted']}; }}
QLabel[role="h1"] {{ font-size: 24px; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 17px; font-weight: 600; }}
QLabel[role="strong"] {{ font-weight: 600; }}
QLabel[role="small"] {{ color: {C['muted']}; font-size: 12px; }}
QLabel[role="caps"] {{ color: {C['muted']}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}

QWidget#sidebar {{ background: {C['sidebar']}; }}
QLabel#brand {{ font-size: 15px; font-weight: 700; }}
QPushButton[nav="true"] {{ background: transparent; border: none; border-left: 3px solid transparent; border-radius: 8px; padding: 10px 10px; text-align: left; color: {C['muted']}; font-weight: 600; }}
QPushButton[nav="true"]:hover {{ background: {C['card']}; color: {C['text']}; }}
QPushButton[nav="true"]:checked {{ background: {C['raised']}; border-left-color: {C['accent']}; color: {C['text']}; }}

QFrame#card {{ background: {C['card']}; border: 1px solid {C['border']}; border-radius: 12px; }}
QFrame#card[warn="true"] {{ border-color: #6b5524; background: #1f1b12; }}
QLabel#cardTitle {{ font-size: 11px; font-weight: 700; color: {C['muted']}; letter-spacing: 1px; }}
QFrame#expBox {{ background: {C['input']}; border: 1px solid {C['border']}; border-radius: 10px; }}
QFrame#divider {{ background: {C['border']}; border: none; max-height: 1px; min-height: 1px; }}

QPushButton {{ background: {C['button']}; border: 1px solid #333947; border-radius: 8px; padding: 8px 14px; color: {C['text']}; font-weight: 500; }}
QPushButton:hover {{ background: {C['button_hover']}; }}
QPushButton:disabled {{ color: #5b6272; background: #1c1f27; border-color: {C['border']}; }}
QPushButton[primary="true"] {{ background: {C['accent']}; border-color: {C['accent']}; color: {C['on_accent']}; font-weight: 700; font-size: 14px; padding: 11px 18px; }}
QPushButton[primary="true"]:hover {{ background: {C['accent_hover']}; }}
QPushButton[primary="true"]:disabled {{ background: #3a2b22; border-color: #3a2b22; color: #8c7364; }}
QPushButton:focus {{ border: 2px solid {C['accent']}; padding: 7px 13px; }}
QPushButton[primary="true"]:focus {{ border: 2px solid {C['text']}; padding: 10px 17px; }}
QPushButton[segment="true"] {{ background: {C['card']}; border-color: {C['border']}; color: {C['muted']}; font-weight: 600; padding: 9px 14px; }}
QPushButton[segment="true"]:hover {{ background: {C['raised']}; color: {C['text']}; }}
QPushButton[segment="true"]:checked {{ background: #33261d; border-color: {C['accent']}; color: {C['accent_hover']}; }}
QPushButton[nav="true"]:disabled {{ background: transparent; border-color: transparent; color: #5b6272; }}
QPushButton[nav="true"]:focus {{ border: 2px solid {C['accent']}; border-left-width: 3px; padding: 8px 8px 8px 10px; }}
QPushButton[link="true"] {{ background: transparent; border: none; color: {C['accent']}; padding: 2px 0; text-align: left; }}
QPushButton#updateLink {{ background: {C['raised']}; border: 1px solid {C['ok']}; border-radius: 8px; color: {C['ok']}; padding: 6px 8px; text-align: left; font-weight: 600; }}
QPushButton#updateLink:hover {{ background: {C['button_hover']}; }}
QPushButton[link="true"]:hover {{ color: {C['accent_hover']}; }}
QPushButton[link="true"]:focus {{ border: none; padding: 2px 0; text-decoration: underline; }}
QPushButton[fold="true"] {{ background: transparent; border: none; padding: 0; text-align: left; font-weight: 600; }}
QPushButton[fold="true"]:focus {{ border: none; padding: 0; color: {C['accent']}; }}
QPushButton[help="true"] {{ background: transparent; border: 1px solid {C['border']}; border-radius: 10px; min-width: 18px; max-width: 18px; min-height: 18px; max-height: 18px; padding: 0; color: {C['muted']}; font-size: 11px; font-weight: 700; }}
QPushButton[help="true"]:hover {{ color: {C['text']}; border-color: {C['muted']}; }}
QPushButton[help="true"]:focus {{ border: 1px solid {C['accent']}; padding: 0; color: {C['accent']}; }}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background: {C['input']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 6px 10px; min-height: 18px; selection-background-color: {C['accent']}; selection-color: {C['on_accent']}; }}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border-color: #414859; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border-color: {C['accent']}; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{ color: #5b6272; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url({a['arrow']}); width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{ background: {C['raised']}; border: 1px solid {C['border']}; selection-background-color: {C['button_hover']}; outline: none; padding: 4px; }}
QSpinBox, QDoubleSpinBox {{ padding: 0 24px 0 8px; min-height: 32px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 22px; border: none; background: transparent; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; border: none; background: transparent; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({a['up']}); width: 14px; height: 14px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({a['down']}); width: 14px; height: 14px; }}
QComboBox#effectTitle {{ font-size: 18px; font-weight: 700; padding: 7px 12px; }}
QLineEdit#presetName {{ background: transparent; border: 1px solid transparent; font-size: 24px; font-weight: 700; padding: 2px 6px; }}
QLineEdit#presetName:hover {{ border-color: {C['border']}; }}
QLineEdit#presetName:focus {{ border-color: {C['accent']}; background: {C['input']}; }}
QLabel#slotBadge {{ background: {C['raised']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 6px 9px; font-weight: 700; color: {C['accent']}; }}
QLabel#pill {{ background: {C['raised']}; border: 1px solid {C['border']}; border-radius: 13px; padding: 4px 12px; font-size: 12px; }}

QCheckBox {{ spacing: 10px; background: transparent; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; background: {C['input']}; border: 1px solid #414859; }}
QCheckBox::indicator:hover {{ border-color: {C['accent']}; }}
QCheckBox::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; image: url({a['check']}); }}

QRadioButton {{ spacing: 8px; background: transparent; font-weight: 600; }}
QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px; background: {C['input']}; border: 1px solid {C['muted']}; }}
QRadioButton::indicator:hover {{ border-color: {C['accent']}; }}
QRadioButton::indicator:checked {{ width: 8px; height: 8px; border: 5px solid {C['accent']}; background: {C['on_accent']}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:unchecked:focus {{ border: 2px solid {C['accent']}; width: 16px; height: 16px; }}

QSlider {{ background: transparent; min-height: 20px; }}
QSlider::groove:horizontal {{ border: none; background: {C['off']}; height: 4px; margin: 8px 0; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {C['accent']}; margin: 8px 0; border-radius: 2px; }}
QSlider::add-page:horizontal {{ background: transparent; }}
QSlider::handle:horizontal {{ width: 14px; margin: -5px 0; border-radius: 7px; background: {C['text']}; }}
QSlider::sub-page:horizontal:disabled {{ background: {C['off']}; }}

QProgressBar {{ background: {C['input']}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {C['accent']}; border-radius: 3px; }}

QPlainTextEdit {{ background: {C['input']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 8px; font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 12px; color: {C['muted']}; }}

QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 7px 8px; border-radius: 7px; }}
QListWidget::item:hover {{ background: {C['raised']}; }}
QListWidget::item:selected {{ background: #33261d; color: {C['accent_hover']}; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {C['off']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: {C['off']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::handle:disabled {{ background: transparent; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMenu {{ background: {C['raised']}; border: 1px solid {C['border']}; padding: 5px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {C['button_hover']}; }}
QMenu::item:disabled {{ color: {C['muted']}; }}
QMenu::separator {{ height: 1px; background: {C['border']}; margin: 5px 8px; }}
QToolTip {{ background: {C['raised']}; color: {C['text']}; border: 1px solid {C['border']}; padding: 6px 8px; }}
QMessageBox {{ background: {C['bg']}; }}
"""


def keyboard_focus(window):
    """Buttons take the focus from the Tab key only: their focus border is for people who use the keyboard, a click must not leave
    it behind."""
    for button in window.findChildren(QAbstractButton):
        if button.focusPolicy() == Qt.StrongFocus:
            button.setFocusPolicy(Qt.TabFocus)


def apply(app, assets_dir: Path):
    """Fusion style + dark palette (so no widget can fall back to light grey) + the stylesheet."""
    app.setStyle("Fusion")
    for f in sorted((Path(__file__).resolve().parent.parent / "data" / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    font = QFont("Inter")
    font.setPixelSize(13)
    app.setFont(font)
    pal = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "input"), (QPalette.AlternateBase, "card"), (QPalette.Button, "button"),
                      (QPalette.ToolTipBase, "raised")):
        pal.setColor(role, QColor(C[key]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.ToolTipText):
        pal.setColor(role, QColor(C["text"]))
    pal.setColor(QPalette.Highlight, QColor(C["accent"]))
    pal.setColor(QPalette.HighlightedText, QColor(C["on_accent"]))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(make_assets(assets_dir)))
