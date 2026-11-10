"""
Anno 117 Layout Tool - Qt widgets and styling shared by the Qt UI
(icon buttons, tabs, checkboxes, tooltips, icon pixmaps, the app style sheet).
"""
from typing import Optional

from PySide6.QtCore import Qt, QPoint, QRect, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QWidget,
                               QSizePolicy)

from config import (BG_MAIN, BG_SECTION, BG_HOVER, BG_SELECTED, BG_ACTIVE, FG_MAIN, FG_DIM, FG_GOLD,
                    FG_SEPARATOR, BORDER_COLOR, BORDER_GOLD,
                    FONT_TITLE, FONT_HEADER, FONT_BODY, FONT_UI_BOLD, FONT_BOLD_SMALL, FONT_SMALL,
                    FONT_XSMALL)
from data_manager import BuildingData
from ui_common import (pil_icon_from_path, pil_building_icon, pil_foreign_building_icon)
from stamps import STAMP_ICON


# ── Fonts ─────────────────────────────────────────────────────────────────────

def qfont(spec) -> QFont:
    """QFont from a Tk font tuple such as ("Marcellus", 11, "bold")."""
    family, size, *style = spec
    f = QFont(family)
    f.setPointSizeF(size)
    style = ' '.join(style)
    f.setBold('bold' in style)
    f.setItalic('italic' in style)
    return f


def char_width(spec, chars: int) -> int:
    """Width of *chars* '0' characters in a font, like a Tk 'width=' option."""
    from PySide6.QtGui import QFontMetrics
    return QFontMetrics(qfont(spec)).horizontalAdvance('0') * chars


def css_font(spec) -> str:
    """Style-sheet font declaration for a Tk font tuple."""
    family, size, *style = spec
    style = ' '.join(style)
    return (f"font-family: '{family}'; font-size: {size}pt;"
            f" font-weight: {'bold' if 'bold' in style else 'normal'};"
            f" font-style: {'italic' if 'italic' in style else 'normal'};")


# ── Icon pixmaps ──────────────────────────────────────────────────────────────

_pixmaps: dict = {}


def pil_to_pixmap(img) -> QPixmap:
    img = img.convert('RGBA')
    q = QImage(img.tobytes('raw', 'RGBA'), img.width, img.height, QImage.Format_RGBA8888)
    return QPixmap.fromImage(q.copy())


def _pixmap(key, pil_img) -> Optional[QPixmap]:
    if pil_img is None:
        return None
    pm = _pixmaps.get(key)
    if pm is None:
        pm = _pixmaps[key] = pil_to_pixmap(pil_img)
    return pm


def icon_from_path(icon_path: str, size: int) -> Optional[QPixmap]:
    return _pixmap((icon_path, size), pil_icon_from_path(icon_path, size))


def building_icon(bd: BuildingData, size: int) -> Optional[QPixmap]:
    return _pixmap((f'_bld_{bd.guid}', size), pil_building_icon(bd, size))


def foreign_building_icon(bd: BuildingData, size: int, home: str) -> Optional[QPixmap]:
    return _pixmap((f'_foreign_{bd.guid}_{home}', size), pil_foreign_building_icon(bd, size, home))


def stamp_icon(icon_guid: int, dm, size: int) -> Optional[QPixmap]:
    """Icon of a stamp/stamp folder: its IconGUID building, else the stamp glyph."""
    bd = dm.get_building(icon_guid) if icon_guid else None
    return (building_icon(bd, size) if bd else None) or icon_from_path(STAMP_ICON, size)


def first_icon_in_items(items: list, dm, size: int) -> Optional[QPixmap]:
    """Recursively find the first usable icon from a (possibly nested) items list."""
    for it in items:
        t = it.get('type', 'building')
        if t == 'building':
            bd = dm.get_building(it.get('guid'))
            if bd:
                icon = building_icon(bd, size)
                if icon:
                    return icon
        elif t == 'production_chain':
            blds = it.get('buildings', [])
            if blds:
                tier0 = min(blds, key=lambda b: b.get('tier', 99))
                bd = dm.get_building(tier0.get('guid'))
                if bd:
                    icon = building_icon(bd, size)
                    if icon:
                        return icon
        elif t == 'category':
            icon = first_icon_in_items(it.get('items', []), dm, size)
            if icon:
                return icon
        elif t == 'stamp':
            return stamp_icon(it['stamp'].icon_guid, dm, size)
    return None


# ── Tooltip (shown immediately above the widget, like the Tk version) ────────

class _Tooltip(QLabel):
    _instance: Optional['_Tooltip'] = None

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet(f"background: {BG_SECTION}; color: {FG_GOLD}; border: 1px solid {BORDER_COLOR};"
                           f" padding: 3px 6px; {css_font(FONT_XSMALL)}")

    @classmethod
    def show_for(cls, widget: QWidget, text: str):
        if cls._instance is None:
            cls._instance = _Tooltip()
        tip = cls._instance
        tip.setText(text)
        tip.adjustSize()
        g = widget.mapToGlobal(QPoint(widget.width() // 2, 0))
        tip.move(g.x(), g.y() - 28)
        tip.show()
        tip.raise_()

    @classmethod
    def hide_tip(cls):
        if cls._instance is not None:
            cls._instance.hide()


# ── IconButton ────────────────────────────────────────────────────────────────

class IconButton(QWidget):
    """Square button with an icon (or text abbreviation), painted like the Tk
    version: dark ring, section-coloured tile with a light 1 px border, gold
    border on hover, gold border and bottom bar when selected."""

    def __init__(self, parent=None, size: int = 40, label: str = '', icon: Optional[QPixmap] = None,
                 tooltip: str = '', color: str = BG_SECTION, selected: bool = False, command=None,
                 has_popup: bool = False):
        super().__init__(parent)
        self.size_px = size
        self.label = label
        self.icon_img = icon
        self.tooltip = tooltip
        self.base_color = color
        self._selected = selected
        self._has_popup = has_popup
        self.command = command
        self._hover = False
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_Hover, True)

    def set_selected(self, val: bool):
        self._selected = val
        self.update()

    def paintEvent(self, _ev):
        s = self.size_px
        p = QPainter(self)
        p.fillRect(0, 0, s, s, QColor(BG_MAIN))
        if self._selected:
            bg, outline = BG_SELECTED, BORDER_GOLD
        elif self._hover:
            bg, outline = BG_HOVER, BORDER_GOLD
        else:
            bg, outline = self.base_color, BORDER_COLOR
        p.fillRect(1, 1, s - 2, s - 2, QColor(bg))
        p.setPen(QPen(QColor(outline), 1))
        p.drawRect(1, 1, s - 3, s - 3)
        if self.icon_img is not None and not self.icon_img.isNull():
            pm = self.icon_img
            p.drawPixmap((s - pm.width()) // 2, (s - pm.height()) // 2, pm)
        else:
            p.setPen(QColor(FG_GOLD if self._selected else FG_MAIN))
            p.setFont(qfont(FONT_XSMALL))
            p.drawText(QRect(0, 0, s, s), Qt.AlignCenter, (self.label[:3] if self.label else '?'))
        if self._selected:
            p.setPen(QPen(QColor(FG_GOLD), 1))
            p.drawRect(1, 1, s - 3, s - 3)
            p.fillRect(2, s - 4, s - 4, 3, QColor(FG_GOLD))
        p.end()

    def enterEvent(self, ev):
        if self.command:
            self._hover = True
            self.update()
            self.setCursor(Qt.PointingHandCursor)
        if self.tooltip:
            _Tooltip.show_for(self, self.tooltip)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        if self.command:
            self._hover = False
            self.update()
        _Tooltip.hide_tip()
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.command and self.rect().contains(ev.position().toPoint()):
            _Tooltip.hide_tip()
            self.command()


# ── MenuButton (text tab, optionally with an icon) ────────────────────────────

class MenuButton(QFrame):
    """Styled navigation tab: 1 px light border, gold frame and text when selected."""

    def __init__(self, parent=None, text: str = '', icon: Optional[QPixmap] = None, command=None,
                 wraplength: int = 0):
        super().__init__(parent)
        self._selected = False
        self._disabled = False
        self._hover = False
        self._compact = False
        self._command = command
        lay = QHBoxLayout(self)
        self._margins = (4 if icon is not None else 9, 4, 5 if icon is not None else 9, 4)
        lay.setContentsMargins(*self._margins)
        lay.setSpacing(3)
        self._icon_lbl = None
        if icon is not None:
            self._icon_lbl = QLabel()
            self._icon_lbl.setPixmap(icon)
            lay.addWidget(self._icon_lbl)
        self._lbl = QLabel(text)
        self._lbl.setFont(qfont(FONT_BOLD_SMALL))
        if wraplength and QFontMetrics(self._lbl.font()).horizontalAdvance(text) > wraplength:
            # wrap only text that doesn't fit, at the full available width
            self._lbl.setWordWrap(True)
            self._lbl.setFixedWidth(wraplength)
        lay.addWidget(self._lbl)
        self.setCursor(Qt.PointingHandCursor)
        self._restyle()

    def _restyle(self):
        if self._selected:
            frame, bg, fg, width = FG_GOLD, BG_SELECTED, FG_GOLD, 2
        elif self._hover and not self._disabled:
            frame, bg, fg, width = BORDER_GOLD, BG_HOVER, FG_GOLD, 1
        else:
            frame, bg, fg, width = BORDER_COLOR, BG_SECTION, FG_DIM if self._disabled else FG_MAIN, 1
        self.setStyleSheet(f"MenuButton {{ background: {bg}; border: {width}px solid {frame}; }}"
                           f" QLabel {{ background: transparent; color: {fg}; border: none; }}")

    def set_selected(self, val: bool):
        self._selected = val
        self._restyle()

    def set_disabled(self, val: bool):
        self._disabled = val
        self.setCursor(Qt.ArrowCursor if val else Qt.PointingHandCursor)
        self._restyle()

    def setText(self, text: str):
        self._lbl.setText(text)

    def set_compact(self, on: bool):
        """Icon only, the text as tooltip: for rows too narrow for every label."""
        on = on and self._icon_lbl is not None
        if on == self._compact:
            return
        self._compact = on
        self._lbl.setVisible(not on)
        self.setToolTip(self._lbl.text() if on else '')
        self.layout().setContentsMargins(*((5, 4, 5, 4) if on else self._margins))
        self.layout().invalidate()
        self.updateGeometry()

    def enterEvent(self, ev):
        self._hover = True
        if not self._selected:
            self._restyle()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        if not self._selected:
            self._restyle()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self._command and not self._disabled:
            QTimer.singleShot(0, self._command)


# ── Gold checkbox bound to a BoolVar ──────────────────────────────────────────

class GoldCheckBox(QCheckBox):
    """Checkbox with a gold box and gold text, optionally bound to a BoolVar."""

    def __init__(self, text: str, var=None, parent=None, font=FONT_SMALL, color: str = FG_GOLD):
        super().__init__(text, parent)
        self.setFont(qfont(font))
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(
            f"QCheckBox {{ color: {color}; spacing: 6px; background: transparent; }}"
            f" QCheckBox::indicator {{ width: 10px; height: 10px; border: 1px solid {FG_GOLD};"
            f" border-radius: 1px; background: transparent; }}"
            f" QCheckBox::indicator:checked {{ background: {FG_GOLD}; }}")
        self._var = var
        if var is not None:
            self.setChecked(var.get())
            self.toggled.connect(lambda on: var.get() != on and var.set(on))
            var.trace_add('write', lambda *_: self._sync())

    def _sync(self):
        try:
            if self.isChecked() != self._var.get():
                self.setChecked(self._var.get())
        except RuntimeError:        # widget already deleted (panel rebuilt)
            pass


def hline(color: str = FG_SEPARATOR, height: int = 1) -> QFrame:
    f = QFrame()
    f.setFixedHeight(height)
    f.setStyleSheet(f"background: {color}; border: none;")
    return f


def vline(color: str = BORDER_COLOR, width: int = 1) -> QFrame:
    f = QFrame()
    f.setFixedWidth(width)
    f.setStyleSheet(f"background: {color}; border: none;")
    return f


def label(text: str = '', fg: str = FG_MAIN, font=FONT_SMALL, bg: Optional[str] = None,
          wrap: int = 0) -> QLabel:
    lbl = QLabel(text)
    lbl.setFont(qfont(font))
    lbl.setStyleSheet(f"color: {fg}; background: {bg or 'transparent'};")
    if wrap:
        lbl.setWordWrap(True)
        lbl.setMaximumWidth(wrap)
    return lbl


# ── Application style sheet ───────────────────────────────────────────────────

APP_QSS = f"""
QMainWindow, QDialog {{ background: {BG_MAIN}; }}
QWidget {{ color: {FG_MAIN}; }}
QToolTip {{ background: {BG_SECTION}; color: {FG_GOLD}; border: 1px solid {BORDER_COLOR}; }}
QMenuBar {{ background: {BG_SECTION}; color: {FG_MAIN}; border-bottom: 1px solid {BORDER_COLOR}; }}
QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {BG_MAIN}; color: {FG_GOLD}; }}
QMenu {{ background: {BG_SECTION}; color: {FG_MAIN}; border: 1px solid {BORDER_GOLD}; }}
QMenu::item {{ padding: 5px 28px 5px 26px; }}
QMenu::item:selected {{ background: {BG_MAIN}; color: {FG_GOLD}; }}
QMenu::item:disabled {{ color: {FG_DIM}; }}
QMenu::separator {{ height: 1px; background: {BORDER_COLOR}; margin: 4px 8px; }}
QMenu::indicator {{ width: 10px; height: 10px; border: 1px solid {FG_GOLD}; left: 8px; }}
QMenu::indicator:checked {{ background: {FG_GOLD}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {BG_MAIN}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BG_ACTIVE}; border-radius: 4px; min-height: 24px; margin: 1px; }}
QScrollBar:horizontal {{ background: {BG_MAIN}; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {BG_ACTIVE}; border-radius: 4px; min-width: 24px; margin: 1px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QPushButton {{ background: {BG_SECTION}; color: {FG_GOLD}; border: 1px solid {BORDER_COLOR};
               padding: 5px 14px; {css_font(FONT_BOLD_SMALL)} }}
QPushButton:hover {{ background: {BG_HOVER}; border-color: {BORDER_GOLD}; }}
QPushButton:disabled {{ color: {FG_DIM}; border-color: {BORDER_COLOR}; }}
QLineEdit {{ background: {BG_SECTION}; color: {FG_MAIN}; border: 1px solid {BORDER_COLOR};
             padding: 3px 5px; selection-background-color: {BG_ACTIVE}; }}
QLineEdit:focus {{ border-color: {BORDER_GOLD}; }}
QComboBox {{ background: {BG_SECTION}; color: {FG_MAIN}; border: 1px solid {BORDER_COLOR}; padding: 3px 6px; }}
QComboBox:hover {{ border-color: {BORDER_GOLD}; }}
QComboBox QAbstractItemView {{ background: {BG_SECTION}; color: {FG_MAIN}; border: 1px solid {BORDER_GOLD};
                               selection-background-color: {BG_MAIN}; selection-color: {FG_GOLD}; }}
QListWidget {{ background: {BG_SECTION}; color: {FG_MAIN}; border: 1px solid {BORDER_COLOR}; outline: none; }}
QListWidget::item {{ padding: 2px 6px; }}
QListWidget::item:selected {{ background: {BG_HOVER}; color: {FG_GOLD}; }}
QTableWidget {{ background: {BG_SECTION}; color: {FG_MAIN}; gridline-color: {BORDER_COLOR};
                border: 1px solid {BORDER_COLOR}; outline: none; }}
QTableWidget::item {{ padding: 0 6px; }}
QTableWidget::item:selected {{ background: {BG_HOVER}; color: {FG_GOLD}; }}
QHeaderView {{ background: {BG_MAIN}; }}
QHeaderView::section {{ background: {BG_MAIN}; color: {FG_GOLD}; border: none;
                        border-right: 1px solid {BORDER_COLOR}; border-bottom: 1px solid {BORDER_COLOR};
                        padding: 3px 6px; {css_font(FONT_BOLD_SMALL)} }}
QSpinBox {{ background: {BG_SECTION}; color: {FG_MAIN}; border: 1px solid {BORDER_COLOR}; padding: 2px 4px;
            selection-background-color: {BG_ACTIVE}; }}
QSpinBox:focus {{ border-color: {BORDER_GOLD}; }}
QRadioButton {{ color: {FG_MAIN}; spacing: 8px; }}
QRadioButton::indicator {{ width: 10px; height: 10px; border: 1px solid {FG_GOLD}; border-radius: 6px; }}
QRadioButton::indicator:checked {{ background: {FG_GOLD}; }}
QProgressBar {{ background: {BG_SECTION}; border: 1px solid {BORDER_COLOR}; height: 10px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {FG_GOLD}; }}
QMessageBox {{ background: {BG_MAIN}; }}
QMessageBox QLabel {{ color: {FG_MAIN}; }}
"""
