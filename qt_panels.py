"""
Anno 117 Layout Tool - Info Panels, Qt version
Right-side layout info panel + top-right selected building info panel,
and the Tech / Item Effects windows opened from it.
"""
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from config import (BG_MAIN, BG_SECTION, FG_MAIN, FG_DIM, FG_GOLD, FG_SEPARATOR, BORDER_COLOR,
                    BORDER_GOLD, ACCENT_RED, FONT_HEADER, FONT_BOLD_SMALL, FONT_SMALL, FONT_XSMALL)
from data_manager import (get_data_manager, BuildingData, EMBANKMENT_VARIANTS, EMBANKMENT_NORMAL_OF,
                          EMBANKMENT_FREE_AREA, _get_45_grid_counts)
from ui_common import save_settings
from villa_optimizer import COVERAGE_ROWS
from qt_canvas import BoolVar
from qt_widgets import (MenuButton, GoldCheckBox, qfont, char_width, icon_from_path, label, hline)
from i18n import tr

PANEL_WIDTH = 220
_BTN_TEXT_W = 160     # widest button text in the building info panel before it wraps
_INFO_KEYS = ("GUID:", tr("Region:"), tr("Category:"), tr("Size (90°):"), tr("Size (45°):"), tr("Module:"), tr("Mod. Limit:"),
              tr("Cut off:"), tr("Mod. Radius:"), tr("Add. Module:"), tr("Add. Limit:"), tr("Radius:"), tr("Street Dist.:"),
              tr("Affected:"), tr("Free Tiles:"), tr("Needed:"))


def _key_width() -> int:
    """Width of the key column: the widest key label, plus a small gap."""
    from PySide6.QtGui import QFontMetrics
    fm = QFontMetrics(qfont(FONT_XSMALL))
    return max(fm.horizontalAdvance(k) for k in _INFO_KEYS) + 6


def _fmt_total(total: float) -> str:
    return f"{total:+.0f}" if total == int(total) else f"{total:+.2f}"


def _icon_label(path: str, size: int) -> Optional[QLabel]:
    pm = icon_from_path(path, size)
    if pm is None:
        return None
    lbl = QLabel()
    lbl.setPixmap(pm)
    lbl.setStyleSheet("background: transparent;")
    return lbl


def _row_widget(*widgets, indent: int = 0, spacing: int = 4, stretch: bool = True) -> QWidget:
    w = QWidget()
    w.setStyleSheet("background: transparent;")
    h = QHBoxLayout(w)
    h.setContentsMargins(indent, 0, 0, 0)
    h.setSpacing(spacing)
    for x in widgets:
        if x is not None:
            h.addWidget(x)
    if stretch:
        h.addStretch(1)
    return w


# --------------------------------------------------------------------------- #
#  Layout Info Panel (right side)
# --------------------------------------------------------------------------- #
class LayoutInfoPanel(QFrame):
    """Right-side panel: bounding box, footprint/efficiency, building list,
    construction and maintenance totals, effect bonuses."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.dm = get_data_manager()
        self.setFixedWidth(PANEL_WIDTH)
        self.setObjectName('layoutInfo')
        self.setStyleSheet(f"QFrame#layoutInfo {{ background: {BG_SECTION}; }}")
        self._build_ui()

    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        hdr = label(tr("Layout Info"), FG_GOLD, FONT_HEADER)
        hdr.setContentsMargins(8, 8, 8, 4)
        v.addWidget(hdr)
        v.addWidget(hline(BORDER_GOLD))

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(f"QScrollArea {{ background: {BG_SECTION}; border: none; }}")
        v.addWidget(self._scroll, 1)

        v.addWidget(hline(BORDER_GOLD))
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(8, 6, 8, 6)
        btn_row.setSpacing(4)
        self._del_btn = MenuButton(text=tr("Delete"), command=self._toggle_delete)
        btn_row.addWidget(self._del_btn)
        btn_row.addWidget(MenuButton(text=tr("Clear All"), command=self._clear_all))
        btn_row.addStretch(1)
        v.addLayout(btn_row)
        self._render_empty()

    def _new_content(self) -> QVBoxLayout:
        content = QWidget()
        content.setStyleSheet(f"background: {BG_SECTION};")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(8, 4, 4, 8)
        lay.setSpacing(1)
        old = self._scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self._scroll.setWidget(content)
        return lay

    def _toggle_delete(self):
        var = self.app.canvas_widget.delete_mode
        var.set(not var.get())
        self._del_btn.set_selected(var.get())
        if var.get():
            self.app.canvas_widget.cancel_build_mode()

    def _clear_all(self):
        if QMessageBox.question(self.app, "Clear Layout", "Remove all placed buildings?") == QMessageBox.Yes:
            self.app.canvas_widget.clear_all()

    def _render_empty(self):
        lay = self._new_content()
        lay.addWidget(label(tr("No buildings placed."), FG_DIM, FONT_SMALL))
        lay.addStretch(1)

    def update_stats(self, stats: dict):
        if stats['bbox_area'] == 0:
            self._render_empty()
            return
        lay = self._new_content()
        lang = getattr(self.app, 'language', 'english')

        def head(text):
            lay.addWidget(label(text, FG_GOLD, FONT_BOLD_SMALL))

        def sep():
            lay.addSpacing(8)
            lay.addWidget(hline(FG_SEPARATOR))
            lay.addSpacing(8)

        head(tr("Bounding Box"))
        lay.addWidget(label(tr(f"  {stats['bbox_w']} × {stats['bbox_h']} tiles"), FG_MAIN, FONT_SMALL))
        lay.addWidget(label(tr(f"  Area: {stats['bbox_area']} tiles"), FG_DIM, FONT_XSMALL))
        sep()

        head(tr("Footprint"))
        lay.addWidget(label(f"  {stats['compact_area']} tiles", FG_MAIN, FONT_SMALL))
        lay.addWidget(label(tr(f"  Efficiency: {stats['efficiency']:.1f}%"),
                            FG_GOLD if stats['efficiency'] >= 70 else FG_DIM, FONT_SMALL))
        bar = QFrame()
        bar.setFixedHeight(8)
        bar.setStyleSheet(f"background: {BG_MAIN};")
        fill = QFrame(bar)
        fill.setStyleSheet(f"background: {FG_GOLD};")
        pct = min(100.0, stats['efficiency']) / 100
        bar.resizeEvent = lambda e, f=fill, p=pct: f.setGeometry(0, 0, int(e.size().width() * p), 8)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(2, 2, 6, 2)
        wrap.addWidget(bar)
        lay.addLayout(wrap)
        sep()

        gov = stats.get('governor')
        if gov:
            self._governor_rows(lay, head, gov)
            sep()

        head(tr("Buildings"))
        counts = stats['building_counts']
        guids = stats.get('building_guids', {})
        if counts:
            for name, cnt in sorted(counts.items()):
                bd = self.dm.get_building(guids.get(name, -1))
                ic = _icon_label(bd.icon_path, 16) if bd else None
                cl = label(f"× {cnt}", FG_GOLD, FONT_XSMALL)
                cl.setFixedWidth(char_width(FONT_XSMALL, 6))
                cl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                nl = label(name, FG_MAIN, FONT_XSMALL)
                nl.setWordWrap(True)
                nl.setFixedWidth(104)
                lay.addWidget(_row_widget(ic, cl, nl, spacing=5))
        else:
            lay.addWidget(label("  -", FG_DIM, FONT_XSMALL))
        sep()

        def product_rows(title, data):
            head(title)
            if not data:
                lay.addWidget(label("  -", FG_DIM, FONT_XSMALL))
                return
            for pid, amt in sorted(data.items()):
                pd = self.dm.get_product(pid)
                pname = pd.get_name(lang) if pd else f'#{pid}'
                lay.addWidget(_row_widget(_icon_label(pd.icon_path if pd else '', 14),
                                          label(f"{amt}", FG_MAIN, FONT_XSMALL),
                                          label(pname, FG_DIM, FONT_XSMALL)))

        product_rows(tr("Construction Cost"), stats['total_construction'])
        sep()
        product_rows(tr("Maintenance"), stats['total_maintenance'])

        bonuses = stats.get('effect_bonuses', [])
        if bonuses:
            sep()
            head(tr("Effect Bonuses"))
            for b in bonuses:
                total = b['total']
                lay.addWidget(_row_widget(_icon_label(b['icon'], 14),
                                          label(_fmt_total(total), FG_GOLD if total >= 0 else '#e57373', FONT_XSMALL),
                                          label(b['attr'], FG_DIM, FONT_XSMALL)))
        lay.addStretch(1)

    @staticmethod
    def _governor_rows(lay, head, gov: dict):
        """What the placed Villa and officia cover, with the Villa alone in brackets."""
        head(tr("Item Coverage"))
        lay.addWidget(label(f"  {gov['villas']} {tr('Villa') if gov['villas'] == 1 else tr('Villas')}, "
                            f"{gov['officia']} {tr('Officium') if gov['officia'] == 1 else tr('Officia')}",
                            FG_DIM, FONT_XSMALL))
        whole, villa, totals = gov['whole'], gov['villa'], gov['totals']
        for title, key in COVERAGE_ROWS.get(gov['region'], COVERAGE_ROWS['roman']):
            if key != 'land' and not totals[key]:
                continue        # nothing of this kind on the island
            name = label(f"  {title}", FG_MAIN, FONT_XSMALL)
            name.setFixedWidth(112)
            value = label(f"{whole[key]}" + (f" ({villa[key]})" if villa else ""), FG_GOLD, FONT_XSMALL)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setFixedWidth(80)
            lay.addWidget(_row_widget(name, value, spacing=0))
        if totals['land']:
            lay.addWidget(label(tr(f"  {100 * whole['land'] / totals['land']:.0f}% of {totals['land']} land tiles"),
                                FG_DIM, FONT_XSMALL))
        if villa:
            lay.addWidget(label(tr("  Villa alone in brackets"), FG_DIM, FONT_XSMALL))


# --------------------------------------------------------------------------- #
#  Tech / Item Effects windows (opened from BuildingInfoPanel)
# --------------------------------------------------------------------------- #
_RARITY_COLORS = {
    'Common':    '#b0b0b0',
    'Rare':      '#5baaff',
    'Epic':      '#c060ff',
    'Legendary': '#f0a000',
    'Unique':    '#ff9944',
}


class _EffectsWindow(QDialog):
    """Modal list of checkable effects next to the building info panel."""

    def __init__(self, parent_panel, app, title: str, header: str, scroll: bool):
        super().__init__(app)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setStyleSheet(f"QDialog {{ background: {BG_SECTION}; }}")
        self._cw = app.canvas_widget
        self._app = app
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 8, 6, 6)
        v.setSpacing(4)
        h = label(header, FG_GOLD, FONT_BOLD_SMALL)
        h.setContentsMargins(4, 0, 0, 0)
        v.addWidget(h)
        v.addWidget(hline(BORDER_GOLD))
        body = QWidget()
        body.setStyleSheet(f"background: {BG_SECTION};")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(4, 2, 4, 2)
        self.body.setSpacing(2)
        if scroll:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setWidget(body)
            sa.setFixedSize(440, 440)
            v.addWidget(sa)
        else:
            v.addWidget(body)
        v.addWidget(hline(BORDER_GOLD))
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.accept)
        v.addWidget(close, 0, Qt.AlignHCenter)
        self._panel = parent_panel

    def showEvent(self, ev):
        """Next to the building info panel, kept inside the main window."""
        super().showEvent(ev)
        self.adjustSize()
        win = self.parentWidget().frameGeometry()
        tl = self._panel.mapToGlobal(self._panel.rect().topLeft())
        w, h = self.frameGeometry().width(), self.frameGeometry().height()
        x = tl.x() + self._panel.width() + 4
        if x + w > win.right():
            x = tl.x() - w - 4            # no room on the right: open to the left
        x = max(win.left(), min(x, win.right() - w))
        y = max(win.top(), min(tl.y(), win.bottom() - h))
        self.move(x, y)

    def desc(self, text: str, indent: int = 18, wrap: int = 320):
        if text:
            d = label(text, FG_DIM, FONT_XSMALL)
            d.setWordWrap(True)
            d.setFixedWidth(wrap)
            d.setContentsMargins(indent, 0, 0, 4)
            self.body.addWidget(d)


def _open_tech_popup(parent_panel, app, tech_effects, placed_building):
    lang = getattr(app, 'language', 'english')
    win = _EffectsWindow(parent_panel, app, tr("Tech Effects"), tr("Available Tech Effects"), scroll=False)
    cw = app.canvas_widget
    active = cw._active_tech_effects.setdefault(placed_building.instance_id, set())

    def toggle(guid, var):
        act = cw._active_tech_effects.setdefault(placed_building.instance_id, set())
        (act.add if var.get() else act.discard)(guid)
        cw._notify_selection()

    for effect in tech_effects:
        guid = effect.get('guid')
        name = (effect.get('name') or {}).get(lang) or (effect.get('name') or {}).get('english', f'#{guid}')
        desc = (effect.get('infoDescription') or {}).get(lang) or (effect.get('infoDescription') or {}).get('english', '')
        var = BoolVar(guid in active)
        win.body.addWidget(_row_widget(_icon_label(effect.get('icon', ''), 16),
                                       GoldCheckBox(name, var, font=FONT_SMALL)))
        win.desc(desc)
        var.trace_add('write', lambda *_, g=guid, v=var: toggle(g, v))
    win.exec()


def _open_item_popup(parent_panel, app, items, placed_building):
    lang = getattr(app, 'language', 'english')
    dm = get_data_manager()
    cw = app.canvas_widget
    win = _EffectsWindow(parent_panel, app, tr("Item Effects"), tr("Available Items"), scroll=True)
    pid = placed_building.instance_id
    active = cw._active_item_effects.setdefault(pid, set())
    active_boosts = cw._active_item_boosts.setdefault(pid, set())
    boost_vars: dict = {}

    def toggle(guid, var):
        act = cw._active_item_effects.setdefault(pid, set())
        if var.get():
            act.add(guid)
        else:
            act.discard(guid)
            # deactivating an item also deactivates its boost
            cw._active_item_boosts.get(pid, set()).discard(guid)
            bv = boost_vars.get(guid)
            if bv is not None:
                bv.set(False)
        cw._notify_selection()

    def toggle_boost(guid, var):
        ab = cw._active_item_boosts.setdefault(pid, set())
        (ab.add if var.get() else ab.discard)(guid)
        cw._notify_selection()

    def bonus_row(bonus, indent):
        suffix = ' /bldg.' if bonus.get('radius') else ''
        return _row_widget(_icon_label(bonus['icon'], 12),
                           label(f"{bonus['attr']}: {_fmt_total(bonus['total'])}{suffix}", FG_GOLD, FONT_XSMALL),
                           indent=indent, spacing=2)

    for item in items:
        guid = item.get('guid')
        name = (item.get('name') or {}).get(lang) or (item.get('name') or {}).get('english', f'#{guid}')
        desc = (item.get('infoDescription') or {}).get(lang) or (item.get('infoDescription') or {}).get('english', '')
        rarity = item.get('rarity', 'Common')
        var = BoolVar(guid in active)
        win.body.addWidget(_row_widget(_icon_label(item.get('icon', ''), 16),
                                       GoldCheckBox(name, var, font=FONT_SMALL),
                                       label(f'[{rarity}]', _RARITY_COLORS.get(rarity, FG_MAIN), FONT_XSMALL)))
        win.desc(desc, wrap=380)
        reg_bonuses, boost_bonuses = dm.get_item_effect_preview(guid)
        for bonus in reg_bonuses:
            win.body.addWidget(bonus_row(bonus, 18))
        if item.get('boostBuffs') and boost_bonuses:
            hint = (item.get('boostHint') or {}).get(lang) or (item.get('boostHint') or {}).get('english', '')
            bvar = BoolVar(guid in active_boosts)
            boost_vars[guid] = bvar
            hl = label(f'({hint})', FG_DIM, FONT_XSMALL) if hint else None
            if hl is not None:
                hl.setWordWrap(True)
                hl.setFixedWidth(260)
            win.body.addWidget(_row_widget(GoldCheckBox(tr("Boosted"), bvar, font=FONT_XSMALL), hl, indent=18))
            for bonus in boost_bonuses:
                win.body.addWidget(bonus_row(bonus, 34))
            bvar.trace_add('write', lambda *_, g=guid, v=bvar: toggle_boost(g, v))
        win.body.addSpacing(4)
        var.trace_add('write', lambda *_, g=guid, v=var: toggle(g, v))
    win.body.addStretch(1)
    win.exec()


# --------------------------------------------------------------------------- #
#  Building Info Panel (top-right overlay on canvas)
# --------------------------------------------------------------------------- #
class BuildingInfoPanel(QFrame):
    """Overlay panel in the top-right of the canvas showing info about the
    currently selected / hovered building."""

    def __init__(self, parent, app, width: int = 220, max_height: int = 450):
        super().__init__(parent)
        self.app = app
        self.dm = get_data_manager()
        self._width = width
        self._current_guid: Optional[int] = None
        self._apply_to_category_var = BoolVar(False)
        self._last_show_args: Optional[tuple] = None
        self.setObjectName('bldgInfo')
        self.setStyleSheet(f"QFrame#bldgInfo {{ background: {BG_SECTION}; border: 1px solid {BORDER_GOLD}; }}")
        self.setFixedWidth(width)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(f"QScrollArea {{ background: {BG_SECTION}; border: none; }}")
        outer.addWidget(self._scroll)
        self._render_placeholder()

    # ── layout helpers ──────────────────────────────────────────────────
    def _new_frame(self) -> QVBoxLayout:
        content = QWidget()
        content.setStyleSheet(f"background: {BG_SECTION};")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(1)
        old = self._scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self._scroll.setWidget(content)
        self._content = content
        return lay

    def place_in(self, host: QWidget):
        """Pin to the top-right of *host* (the canvas)."""
        self._host = host
        self._fit_height()

    def _fit_height(self):
        host = getattr(self, '_host', None)
        if host is None:
            return
        # Room down to the canvas' checkbox box (bottom right), else the canvas bottom.
        max_h = host.height() - 8
        overlay = getattr(getattr(self.app, 'canvas_widget', None), '_overlay_frame', None)
        if overlay is not None and overlay.isVisible() and overlay.y() > 120:
            max_h = overlay.y() - 4 - 6
        max_h = max(40, max_h)
        # Spread the entries over that room: 3 px between them, up to 9 px.
        lay = self._content.layout()
        gaps = max(1, lay.count() - 2)
        lay.setSpacing(3)
        lay.activate()
        needed = self._content.sizeHint().height() + 4
        spacing = int(min(9, max(3, 3 + (max_h - needed) / gaps)))
        lay.setSpacing(spacing)
        lay.activate()
        needed = self._content.sizeHint().height() + 4
        self.setFixedHeight(max(min(needed, max_h), 40))
        self.move(host.width() - self._width - 4, 4)
        self.raise_()

    def _render_placeholder(self):
        lay = self._new_frame()
        lay.addWidget(label(tr("Select a building"), FG_DIM, FONT_SMALL))
        QTimer.singleShot(1, self._fit_height)

    def clear(self):
        self._current_guid = None
        self._render_placeholder()

    def _pick_color(self, guid: int):
        bd = self.dm.get_building(guid)
        if not bd:
            return
        col = QColorDialog.getColor(QColor(self.dm.get_building_color(bd)), self.app, tr("Building Colour"))
        if not col.isValid():
            return
        self.dm.set_building_color(guid, col.name(), apply_to_category=self._apply_to_category_var.get())
        settings = getattr(self.app, 'settings', None)
        if settings is not None:
            settings['building_color_overrides'] = {str(g): c for g, c in self.dm.building_color_overrides.items()}
            settings['category_color_overrides'] = dict(self.dm.category_color_overrides)
            save_settings(settings)
        cw = getattr(self.app, 'canvas_widget', None)
        if cw:
            cw._redraw()
        if self._last_show_args:
            self.show_building(*self._last_show_args)

    def show_building(self, bd: Optional[BuildingData], rotation: int = 0, free_tiles: Optional[int] = None,
                      placed_building=None):
        if bd is None:
            self.clear()
            return
        self._current_guid = bd.guid
        self._last_show_args = (bd, rotation, free_tiles, placed_building)
        lang = getattr(self.app, 'language', 'english')
        f = self._new_frame()
        cw = getattr(self.app, 'canvas_widget', None)

        key_w = _key_width()

        def row(key, val, key_fg=FG_DIM, val_fg=FG_MAIN):
            k = label(key, key_fg, FONT_XSMALL)
            k.setFixedWidth(key_w)
            k.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            vl = label(val, val_fg, FONT_XSMALL)
            vl.setWordWrap(True)
            vl.setFixedWidth(184 - key_w)
            f.addWidget(_row_widget(k, vl))

        def cost_row(pid, amt, eff_amt=None):
            pd = self.dm.get_product(pid)
            pname = pd.get_name(lang) if pd else f'#{pid}'
            parts = [_icon_label(pd.icon_path if pd else '', 14)]
            if eff_amt is not None and abs(eff_amt - amt) > 0.01:
                eff_str = f"{eff_amt:.1f}" if eff_amt != int(eff_amt) else str(int(eff_amt))
                parts += [label(eff_str, FG_GOLD, FONT_XSMALL), label(f'({amt})', FG_DIM, FONT_XSMALL)]
            else:
                parts.append(label(str(amt), FG_MAIN, FONT_XSMALL))
            parts.append(label(pname, FG_DIM, FONT_XSMALL))
            f.addWidget(_row_widget(*parts, indent=14))

        def section(title, color=FG_SEPARATOR):
            f.addSpacing(8)
            f.addWidget(hline(color))
            f.addSpacing(4)
            f.addWidget(label(title, FG_GOLD, FONT_XSMALL))

        def button(text, command, disabled=False):
            b = MenuButton(text=text, command=command, wraplength=_BTN_TEXT_W)
            b.set_disabled(disabled)
            w = _row_widget(b, indent=8)
            w.layout().setContentsMargins(8, 2, 4, 0)
            f.addWidget(w)

        # Title
        t = label(bd.get_name(lang), FG_GOLD, FONT_BOLD_SMALL)
        t.setWordWrap(True)
        f.addWidget(t)

        # Colour picker + swatch + "apply to category"
        pick = label('🎨', FG_MAIN, FONT_XSMALL)
        pick.setCursor(Qt.PointingHandCursor)
        pick.mousePressEvent = lambda _e, g=bd.guid: self._pick_color(g)
        swatch = QFrame()
        swatch.setFixedSize(18, 18)
        swatch.setCursor(Qt.PointingHandCursor)
        swatch.setStyleSheet(f"background: {self.dm.get_building_color(bd)}; border: 1px solid {BORDER_COLOR};")
        swatch.mousePressEvent = lambda _e, g=bd.guid: self._pick_color(g)
        f.addWidget(_row_widget(pick, swatch, GoldCheckBox(tr("Apply to category"), self._apply_to_category_var,
                                                           font=FONT_XSMALL)))
        f.addSpacing(2)
        f.addWidget(hline(BORDER_GOLD))
        f.addSpacing(2)

        row("GUID:", str(bd.guid))
        row(tr("Region:"), ", ".join(bd.associated_regions))
        row(tr("Category:"), bd.get_category(lang))
        rot = rotation % 360
        if rot in (0, 90, 180, 270):
            row(tr("Size (90°):"), f"{bd.width} × {bd.height}" if rot in (0, 180) else f"{bd.height} × {bd.width}")
        else:
            nw45, nh45 = _get_45_grid_counts(bd, rotation)
            row(tr("Size (45°):"), f"{nw45} × {nh45}")

        # Module info + quick-build buttons
        if bd.module_guid:
            parent_iid = placed_building.instance_id if placed_building else None
            mod_bd = self.dm.get_building(bd.module_guid)
            mod_name = mod_bd.get_name(lang) if mod_bd else self.dm.get_building_name(bd.module_guid, lang)
            row(tr("Module:"), mod_name)
            if bd.module_limit:
                limit = cw.effective_module_limit(bd) if cw else bd.module_limit
                if cw and placed_building:
                    # Area, not tile count: half/quarter field tiles count 0.5/0.25.
                    # The game displays this rounded down.
                    placed = cw.module_area(placed_building.instance_id, bd)
                    done = placed >= limit - 1e-9
                    over = placed > limit + 1e-9
                    shown = f'{placed:g}' + (tr(f' (game: {int(placed)})') if placed % 1 else '')
                    row(tr("Mod. Limit:"), f"{'✓ ' if done and not over else ''}{shown}/{limit}",
                        val_fg='#e05050' if over else (FG_GOLD if done else FG_MAIN))
                    cut = cw.field_cut_off(placed_building)
                    if cut > 1e-9:
                        row(tr("Cut off:"), tr(f"{cut:g} (not edge-connected)"), val_fg='#e05050')
                else:
                    row(tr("Mod. Limit:"), str(limit))
            if bd.module_build_radius:
                row(tr("Mod. Radius:"), str(bd.module_build_radius))

            add_mod_bd = None
            add_placed = 0
            if bd.additional_module_guid:
                add_mod_bd = self.dm.get_building(bd.additional_module_guid)
                add_mod_name = add_mod_bd.get_name(lang) if add_mod_bd else f'#{bd.additional_module_guid}'
                row(tr("Add. Module:"), add_mod_name)
                if cw and placed_building:
                    add_placed = sum(1 for pm in cw.placed_buildings
                                     if pm.guid == bd.additional_module_guid
                                     and pm.parent_id == placed_building.instance_id)
                    row(tr("Add. Limit:"), f"{'✓ ' if add_placed >= 1 else ''}{add_placed}/1",
                        val_fg=FG_GOLD if add_placed >= 1 else FG_MAIN)
                else:
                    row(tr("Add. Limit:"), "1")

            def _build_module(g=bd.module_guid, piid=parent_iid, mbd=mod_bd):
                if cw:
                    cw.set_build_mode(g, module_parent_id=piid)
                    if mbd:
                        self.show_building(mbd, 0)
            button(tr(f"Module: {mod_name}"), _build_module)
            if bd.additional_module_guid:
                def _build_add(g=bd.additional_module_guid, piid=parent_iid, abd=add_mod_bd):
                    if cw:
                        cw.set_build_mode(g, module_parent_id=piid)
                        if abd:
                            self.show_building(abd, 0)
                # hard limit of 1 for the additional module
                button(tr(f"Module: {add_mod_name}"), _build_add,
                       disabled=bool(cw and placed_building and add_placed >= 1))

        if bd.radius and isinstance(bd.radius, dict):
            r_type = bd.radius.get('type', 'Radius')
            row(tr("Street Dist.:") if r_type == 'StreetDistance' else tr("Radius:"), str(bd.radius.get('value', '')))
            if cw:
                count = None
                in_range_guids = None
                iid = placed_building.instance_id if placed_building is not None else None
                active_tech = cw._active_tech_effects.get(iid, set()) if iid is not None else set()
                active_items_r = cw._active_item_effects.get(iid, set()) if iid is not None else set()
                active_boosts_r = cw._active_item_boosts.get(iid, set()) if iid is not None else set()
                if placed_building is not None:
                    count = cw.get_in_range_count(bd, placed_building.grid_x, placed_building.grid_y,
                                                  placed_building.rotation, exclude_id=iid,
                                                  active_tech_guids=active_tech)
                    if bd.functional_effects or bd.public_service_effect or active_tech or active_items_r:
                        in_range_guids = cw.get_in_range_guids(bd, placed_building.grid_x, placed_building.grid_y,
                                                               placed_building.rotation, exclude_id=iid,
                                                               active_tech_guids=active_tech)
                elif cw.build_mode_guid == bd.guid and cw._ghost_grid_pos is not None:
                    gx, gy = cw._ghost_grid_pos
                    count = cw.get_in_range_count(bd, gx, gy, cw.build_rotation)
                if count is not None:
                    row(tr("Affected:"), str(count), val_fg=FG_GOLD)
                if in_range_guids is not None:
                    by_scope = cw.get_in_range_guids_by_scope(
                        bd, placed_building.grid_x, placed_building.grid_y, placed_building.rotation,
                        exclude_id=placed_building.instance_id, active_tech_guids=active_tech)
                    for bonus in self.dm.compute_radius_bonuses(bd.guid, in_range_guids, active_tech,
                                                                active_items_r, active_boosts_r,
                                                                in_range_by_scope=by_scope):
                        f.addWidget(_row_widget(_icon_label(bonus['icon'], 14),
                                                label(f"{bonus['attr']}: {_fmt_total(bonus['total'])}",
                                                      FG_GOLD, FONT_XSMALL), indent=14))
                if placed_building is not None:
                    tech_effects = self.dm.get_available_tech_effects(bd.guid)
                    if tech_effects:
                        button(tr("Tech Effects"),
                               lambda te=tech_effects, pb=placed_building: _open_tech_popup(self, self.app, te, pb))

        # Item effects button + active item bonuses
        if placed_building is not None:
            items_avail = self.dm.get_available_items(bd.guid)
            if items_avail:
                active_items = cw._active_item_effects.get(placed_building.instance_id, set()) if cw else set()
                button(tr("Item Effects"),
                       lambda it=items_avail, pb=placed_building: _open_item_popup(self, self.app, it, pb))
                if active_items:
                    active_boosts = cw._active_item_boosts.get(placed_building.instance_id, set()) if cw else set()
                    for bonus in self.dm.compute_item_bonuses(bd.guid, active_items, active_boosts):
                        f.addWidget(_row_widget(_icon_label(bonus['icon'], 14),
                                                label(f"{bonus['attr']}: {_fmt_total(bonus['total'])}",
                                                      FG_GOLD, FONT_XSMALL), indent=14))

        # Free area productivity
        if bd.free_area_productivity and isinstance(bd.free_area_productivity, dict):
            inf_r = bd.free_area_productivity.get('influenceRadius', '')
            needed = bd.free_area_productivity.get('neededArea', 0)
            section(tr("Free Area (riverbank tiles only)") if bd.guid in EMBANKMENT_FREE_AREA else tr("Free Area"))
            row(tr("Radius:"), str(inf_r))
            if free_tiles is not None:
                if free_tiles >= needed:
                    row(tr("Free Tiles:"), f"✓  ({free_tiles}/{needed})", val_fg=FG_GOLD)
                else:
                    row(tr("Free Tiles:"), f"✗  {free_tiles}/{needed}", val_fg=ACCENT_RED)
            else:
                row(tr("Needed:"), str(needed))

        if bd.construction_costs:
            section(tr("Construction"))
            for cc in bd.construction_costs:
                cost_row(cc['product'], cc['amount'])

        if bd.maintenance_costs:
            section(tr("Maintenance"))
            maint_pct = workforce_pct = 0.0
            if placed_building and cw:
                ai = cw._active_item_effects.get(placed_building.instance_id, set())
                ab = cw._active_item_boosts.get(placed_building.instance_id, set())
                if ai:
                    mods = self.dm.get_item_maintenance_modifiers(ai, ab)
                    maint_pct, workforce_pct = mods['maint_pct'], mods['workforce_pct']
            for mc in bd.maintenance_costs:
                pid, base = mc['product'], mc['amount']
                if maint_pct or workforce_pct:
                    pd = self.dm.get_product(pid)
                    pct = workforce_pct if (pd is not None and pd.is_workforce) else maint_pct
                    cost_row(pid, base, eff_amt=base * (1 + pct / 100.0) if pct else base)
                else:
                    cost_row(pid, base)

        if bd.upgrade_guid and placed_building:
            upgrade_bd = self.dm.get_building(bd.upgrade_guid)
            upgrade_name = upgrade_bd.get_name(lang) if upgrade_bd else f'#{bd.upgrade_guid}'
            section(tr("Upgrade"), BORDER_GOLD)
            button(f"→ {upgrade_name}",
                   lambda piid=placed_building.instance_id, g=bd.upgrade_guid: cw and cw.upgrade_building(piid, g))

        # Riverbank / normal variant switch (Aegyptus farms and warehouses)
        other_guid = EMBANKMENT_VARIANTS.get(bd.guid) or EMBANKMENT_NORMAL_OF.get(bd.guid)
        if other_guid and placed_building:
            to_bank = bd.guid in EMBANKMENT_VARIANTS
            section(tr("Variant"), BORDER_GOLD)
            button(tr("→ Riverbank version") if to_bank else tr("→ Normal land version"),
                   lambda piid=placed_building.instance_id: cw and cw.swap_embankment_variant(piid))

        f.addStretch(1)
        QTimer.singleShot(1, self._fit_height)
