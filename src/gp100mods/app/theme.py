"""The colour themes and the stylesheet (QSS) of the whole app. Small icons are drawn at start-up; the Inter font (SIL Open Font
License) ships in data/fonts."""
import re
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QLabel

# The colours in use. Everything that draws looks them up here while it draws, so a theme can change at any time (set_theme).
C: dict = {}
# one colour per effect group, taken from the pedal's own effect pictures
FAMILY: list = []


def mix(a: str, b: str, part: float) -> str:
    """`part` of colour b in colour a."""
    x, y = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(m + (n - m) * part):02x}" for m, n in zip(x, y))


def _palette(light: bool = False, **c) -> dict:
    """A whole palette from its main colours. The rest is mixed from them unless it is given."""
    bg, text, accent, card = c["bg"], c["text"], c["accent"], c["card"]
    rest = dict(
        accent_hover=mix(accent, "#000000" if light else "#ffffff", .16), border=mix(card, text, .10), button=mix(card, text, .07),
        button_hover=mix(card, text, .14), raised=mix(card, text, .05), off=mix(card, text, .22), track=mix(card, text, .13),
        soft=mix(card, accent, .16), ok_soft=mix(card, c["ok"], .16), warn_soft=mix(card, c["warn"], .08), warn_edge=mix(card, c["warn"], .45),
        button_border=mix(card, text, .15), edge_hover=mix(card, text, .28), disabled=mix(card, text, .38), disabled_bg=mix(card, text, .03),
        primary_off=mix(card, accent, .22), primary_off_text=mix(card, accent, .62), empty=mix(card, text, .32), led_off=mix(card, text, .36),
        knob_top=mix(card, text, .02 if light else .15), knob_bottom=mix(card, text, .12) if light else mix(bg, "#000000", .1),
        knob_edge=mix(card, text, .24), wood=mix(card, text, .06), string=mix(card, text, .45), fret=mix(card, text, .24))
    return {**rest, **c}


_DARK_FAMILY = ("#6ea8e8", "#ec7f72", "#e0ac52", "#a3b1bf", "#cf9366", "#85cc8a", "#55c6b1", "#a78be0", "#e796b4")
_LIGHT_FAMILY = ("#2f6fb5", "#bf4234", "#94650a", "#566675", "#94552a", "#33803a", "#127a68", "#6d4cb5", "#b0446f")
# id -> (name, palette, colours of the effect groups)
THEMES = {
    "stage": ("Stage", _palette(
        bg="#111318", card="#191c23", sidebar="#0b0d10", input="#0e1014", text="#e9ebf0", muted="#8d95a6", accent="#ff8c42",
        accent_hover="#ffa266", on_accent="#1a0f07", border="#272b35", button="#252a34", button_hover="#303643", raised="#20242d",
        warn="#f2c14e", danger="#ff6b6b", ok="#4fd18b", off="#3a404d", track="#2c313d", soft="#33261d", ok_soft="#17301f",
        warn_soft="#1f1b12", warn_edge="#6b5524", button_border="#333947", disabled="#5b6272", disabled_bg="#1c1f27",
        primary_off="#3a2b22", primary_off_text="#8c7364", edge_hover="#414859", empty="#4d5463", led_off="#5a5d66",
        knob_top="#303645", knob_bottom="#161920", knob_edge="#3a4152"), _DARK_FAMILY),
    "midnight": ("Midnight", _palette(
        bg="#0f1526", card="#172037", sidebar="#0a0f1c", input="#0c1222", text="#e7ecfa", muted="#93a0c2", accent="#8aa8ff",
        on_accent="#0a1130", warn="#f0c661", danger="#ff7a85", ok="#5ad6a0"), _DARK_FAMILY),
    "surf": ("Surf", _palette(
        bg="#0c1a1c", card="#12262a", sidebar="#081214", input="#0a1618", text="#e3f1ef", muted="#86a5a4", accent="#5ddcc0",
        on_accent="#04211b", warn="#f0c35a", danger="#ff7d70", ok="#8fdc7a"), _DARK_FAMILY),
    "velvet": ("Velvet", _palette(
        bg="#1a121d", card="#251a2a", sidebar="#120c15", input="#150e18", text="#f3e9f3", muted="#ab96ad", accent="#f08bb8",
        on_accent="#2b0a1a", warn="#f0c160", danger="#ff7468", ok="#7dd69a"), _DARK_FAMILY),
    "tweed": ("Tweed", _palette(
        light=True, bg="#efe4d0", card="#faf4e8", sidebar="#e2d3b8", input="#fffcf5", text="#33261a", muted="#735f49", accent="#a23a28",
        on_accent="#fff7ee", warn="#8f5c00", danger="#b3261e", ok="#3a7a35"), _LIGHT_FAMILY),
    "daylight": ("Daylight", _palette(
        light=True, bg="#f1f4f7", card="#ffffff", sidebar="#e3e9ef", input="#f7f9fb", text="#1b2430", muted="#5b6878", accent="#0b746d",
        on_accent="#ffffff", warn="#8a5b00", danger="#c02a2a", ok="#1f7f45"), _LIGHT_FAMILY),
}
DEFAULT_THEME = "stage"


class _Changed(QObject):
    signal = Signal()


changed = _Changed()                 # .signal: the colours are other ones now; for what keeps pictures it has drawn
_current, _directory, _round = DEFAULT_THEME, None, 0


def current() -> str:
    return _current


def is_light() -> bool:
    return QColor(C["bg"]).lightness() > 128


def _take(theme: str):
    global _current
    _current = theme if theme in THEMES else DEFAULT_THEME
    C.clear()
    C.update(THEMES[_current][1])
    FAMILY[:] = THEMES[_current][2]


_take(DEFAULT_THEME)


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

QWidget#sidebar, QWidget#soundbar {{ background: {C['sidebar']}; }}
QLabel#brand {{ font-size: 15px; font-weight: 700; }}

QFrame#card {{ background: {C['card']}; border: 1px solid {C['border']}; border-radius: 12px; }}
QFrame#card[choice="true"]:hover, QFrame#card[choice="true"]:focus {{ background: {C['raised']}; border-color: {C['edge_hover']}; }}
QFrame#card[choice="main"] {{ background: {C['soft']}; border-color: {C['accent']}; }}
QFrame#card[warn="true"] {{ border-color: {C['warn_edge']}; background: {C['warn_soft']}; }}
QLabel#cardTitle {{ font-size: 11px; font-weight: 700; color: {C['muted']}; letter-spacing: 1px; }}
QFrame#card[danger="true"] {{ border-color: {C['danger']}; }}
QFrame#card[danger="true"] QPushButton[fold="true"] {{ color: {C['danger']}; }}
QFrame#expBox {{ background: {C['input']}; border: 1px solid {C['border']}; border-radius: 10px; }}
QFrame#divider {{ background: {C['border']}; border: none; max-height: 1px; min-height: 1px; }}

QPushButton {{ background: {C['button']}; border: 1px solid {C['button_border']}; border-radius: 8px; padding: 8px 14px; color: {C['text']}; font-weight: 500; }}
QPushButton:hover {{ background: {C['button_hover']}; }}
QPushButton:disabled {{ color: {C['disabled']}; background: {C['disabled_bg']}; border-color: {C['border']}; }}
QPushButton[primary="true"] {{ background: {C['accent']}; border-color: {C['accent']}; color: {C['on_accent']}; font-weight: 700; padding: 8px 18px; }}
QPushButton[primary="true"]:hover {{ background: {C['accent_hover']}; }}
QPushButton[primary="true"]:disabled {{ background: {C['primary_off']}; border-color: {C['primary_off']}; color: {C['primary_off_text']}; }}
QPushButton[danger="true"] {{ color: {C['danger']}; border-color: {C['danger']}; font-weight: 600; }}
QPushButton[danger="true"]:hover {{ background: {C['danger']}; color: {C['card']}; }}
QPushButton[danger="true"]:disabled {{ color: {C['disabled']}; background: {C['disabled_bg']}; border-color: {C['border']}; }}
QPushButton:focus {{ border: 2px solid {C['accent']}; padding: 7px 13px; }}
QPushButton[primary="true"]:focus {{ border: 2px solid {C['text']}; padding: 7px 17px; }}
QPushButton[segment="true"] {{ background: {C['card']}; border-color: {C['border']}; color: {C['muted']}; font-weight: 600; padding: 9px 14px; }}
QPushButton[segment="true"]:hover {{ background: {C['raised']}; color: {C['text']}; }}
QPushButton[segment="true"]:checked {{ background: {C['soft']}; border-color: {C['accent']}; color: {C['accent_hover']}; }}
QPushButton[chip="true"] {{ background: transparent; border: 1px solid {C['border']}; color: {C['muted']}; font-weight: 600; padding: 5px 11px; border-radius: 14px; }}
QPushButton[chip="true"]:hover {{ color: {C['text']}; border-color: {C['edge_hover']}; }}
QPushButton[chip="true"]:checked {{ background: {C['soft']}; border-color: {C['accent']}; color: {C['text']}; }}
QPushButton[chip="true"]:enabled[step="true"] {{ color: {C['text']}; border-color: {C['edge_hover']}; }}
QPushButton[chip="true"]:enabled[step="true"]:checked {{ border-color: {C['accent']}; }}
QPushButton[chip="true"]:disabled {{ color: {C['empty']}; }}
QPushButton[chip="true"]:focus {{ border: 1px solid {C['text']}; padding: 5px 11px; }}
QPushButton[side="true"] {{ padding: 6px 7px; text-align: left; font-size: 12px; font-weight: 600; }}
QPushButton[side="true"]:checked {{ background: {C['soft']}; border-color: {C['accent']}; }}
QPushButton[side="true"]:checked:hover {{ background: {C['raised']}; }}
QPushButton[side="true"]:focus {{ border: 1px solid {C['text']}; padding: 6px 7px; }}
QWidget#soundbar QPushButton {{ min-height: 30px; max-height: 30px; padding: 0 11px; border-radius: 8px; font-size: 12px; font-weight: 600; }}
QWidget#soundbar QPushButton[side="true"] {{ padding: 0 7px; }}
QWidget#soundbar QPushButton:focus {{ border: 1px solid {C['text']}; }}
QWidget#soundbar QSpinBox {{ min-height: 30px; max-height: 30px; }}
QLabel[role="number"] {{ font-size: 24px; font-weight: 700; }}
QLabel[role="ask"] {{ font-size: 44px; font-weight: 700; color: {C['accent']}; }}
QPushButton[link="true"] {{ background: transparent; border: none; color: {C['accent']}; padding: 2px 0; text-align: left; }}
QPushButton#updateLink {{ background: {C['raised']}; border: 1px solid {C['ok']}; border-radius: 8px; color: {C['ok']}; padding: 6px 8px; text-align: left; font-weight: 600; }}
QPushButton#updateLink:hover {{ background: {C['button_hover']}; }}
QPushButton[link="true"]:hover {{ color: {C['accent_hover']}; }}
QPushButton[link="true"]:focus {{ border: none; padding: 2px 0; text-decoration: underline; }}
QPushButton[fold="true"] {{ background: transparent; border: none; padding: 0; text-align: left; font-weight: 600; }}
QPushButton[fold="true"][card="true"] {{ font-size: 11px; font-weight: 700; color: {C['muted']}; letter-spacing: 1px; }}
QPushButton[fold="true"][card="true"]:hover {{ color: {C['text']}; }}
QPushButton[fold="true"][card="true"]:focus {{ color: {C['accent']}; }}
QPushButton[fold="true"]:focus {{ border: none; padding: 0; color: {C['accent']}; }}
QPushButton[help="true"] {{ background: transparent; border: 1px solid {C['border']}; border-radius: 10px; min-width: 18px; max-width: 18px; min-height: 18px; max-height: 18px; padding: 0; color: {C['muted']}; font-size: 11px; font-weight: 700; }}
QPushButton[help="true"]:hover {{ color: {C['text']}; border-color: {C['muted']}; }}
QPushButton[help="true"]:focus {{ border: 1px solid {C['accent']}; padding: 0; color: {C['accent']}; }}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background: {C['input']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 6px 10px; min-height: 18px; selection-background-color: {C['accent']}; selection-color: {C['on_accent']}; }}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border-color: {C['edge_hover']}; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border-color: {C['accent']}; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{ color: {C['disabled']}; }}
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
QLabel#pill {{ background: {C['raised']}; border: 1px solid {C['border']}; border-radius: 12px; padding: 4px 12px; font-size: 12px; }}

QCheckBox {{ spacing: 10px; background: transparent; }}
QCheckBox::indicator, QListWidget::indicator {{ width: 18px; height: 18px; border-radius: 5px; background: {C['input']}; border: 1px solid {C['edge_hover']}; }}
QCheckBox::indicator:hover {{ border-color: {C['accent']}; }}
QCheckBox::indicator:checked, QListWidget::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; image: url({a['check']}); }}
QListWidget::indicator:checked:disabled {{ background: {C['off']}; border-color: {C['off']}; }}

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
QSlider::groove:vertical {{ border: none; background: {C['off']}; width: 4px; border-radius: 2px; }}
QSlider::add-page:vertical {{ background: {C['accent']}; width: 4px; border-radius: 2px; }}
QSlider::sub-page:vertical {{ background: transparent; }}
QSlider::handle:vertical {{ height: 14px; margin: 0 -5px; border-radius: 7px; background: {C['text']}; }}
QSlider::add-page:vertical:disabled {{ background: {C['off']}; }}
QFrame#line {{ background: {C['border']}; border: none; max-height: 1px; min-height: 1px; }}

QLabel#warning {{ color: {C['danger']}; }}
QTableWidget {{ background: {C['card']}; border: 1px solid {C['border']}; border-radius: 10px; padding: 4px; }}
QTableWidget::item {{ padding: 4px 10px; }}
QHeaderView, QHeaderView::section {{ background: transparent; border: none; color: {C['muted']}; font-size: 12px; padding: 5px 4px; }}

QProgressBar {{ background: {C['input']}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {C['accent']}; border-radius: 3px; }}

QPlainTextEdit {{ background: {C['input']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 8px; font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 12px; color: {C['muted']}; }}

QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 7px 8px; border-radius: 7px; }}
QListWidget::item:hover {{ background: {C['raised']}; }}
QListWidget::item:selected {{ background: {C['soft']}; color: {C['accent_hover']}; }}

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


def apply(app, assets_dir: Path, theme: str = DEFAULT_THEME):
    """Fusion style + our palette (so no widget can fall back to the system's colours) + the stylesheet."""
    global _directory
    _directory = Path(assets_dir)
    app.setStyle("Fusion")
    for f in sorted((Path(__file__).resolve().parent.parent / "data" / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    font = QFont("Inter")
    font.setPixelSize(13)
    font.setHintingPreference(QFont.PreferNoHinting)                  # Windows fits letters to whole pixels: tall and narrow at 13 px, round at 12
    app.setFont(font)
    _take(theme)
    _dress(app)


def _dress(app):
    global _round
    pal = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "input"), (QPalette.AlternateBase, "card"), (QPalette.Button, "button"),
                      (QPalette.ToolTipBase, "raised")):
        pal.setColor(role, QColor(C[key]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.ToolTipText):
        pal.setColor(role, QColor(C["text"]))
    pal.setColor(QPalette.Highlight, QColor(C["accent"]))
    pal.setColor(QPalette.HighlightedText, QColor(C["on_accent"]))
    app.setPalette(pal)
    _round += 1                                                       # Qt remembers pictures by their name: a new name every time
    app.setStyleSheet(stylesheet(make_assets(_directory / str(_round))))
    for name in ("QAbstractItemView", "QHeaderView", "QMenu", "QMenuBar", "QTipLabel", "QMessageBox"):
        app.setFont(app.font(), name)                                 # Windows has a font of its own for each of these, and sets it again meanwhile


def set_theme(app, theme: str):
    """Change the colours of the running app. Colours that a widget has written into its own style, text or attributes are exchanged
    there: they are looked up by their value in the old palette."""
    old = [*C.items()], [*FAMILY]
    _take(theme)
    swap = {value.lower(): C[key] for key, value in reversed(old[0])}
    swap.update({a.lower(): b for a, b in zip(old[1], FAMILY) if a.lower() not in swap})
    app.setStyleSheet("")                                             # with the old one in place every step below dresses all widgets again: 1 s

    def new(text: str) -> str:
        return re.sub(r"#[0-9a-fA-F]{6}\b", lambda m: swap.get(m[0].lower(), m[0]), text)

    for w in app.allWidgets():
        if "#" in w.styleSheet():
            w.setStyleSheet(new(w.styleSheet()))
        if isinstance(w, QLabel) and "color:#" in w.text().replace(" ", ""):
            w.setText(new(w.text()))
        for name in ("accent", "color"):
            value = w.__dict__.get(name)
            if isinstance(value, str) and value.startswith("#"):
                setattr(w, name, new(value))
    _dress(app)
    changed.signal.emit()
