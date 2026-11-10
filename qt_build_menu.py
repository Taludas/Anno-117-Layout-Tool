"""
Anno 117 Layout Tool - Build Menu (bottom bar), Qt version
In-game style:
  Row 1 (TOP):    Scrollable icon strip - one icon per item in the current selection.
  Row 2 (BOTTOM): Region tabs | Quick access | Materials | Infrastructure/Ornaments/Stamps | Tier tabs
Chain/category detail popovers appear above the icon strip.
"""
from typing import Callable, Optional

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget)

from config import (BG_MAIN, BG_SECTION, FG_DIM, FG_GOLD, BORDER_COLOR, BORDER_GOLD,
                    FONT_BOLD_SMALL, FONT_SMALL, FONT_XSMALL, REGION_DISPLAY, REGION_ICONS)
from data_manager import get_data_manager, BuildingData
from stamps import STAMP_ENTRY_GUIDS, STAMP_ICON, STAMP_ADD_ICON, STAMP_FOLDER_ICON, StampFolder
from ui_common import (QUICK_ACCESS, MATERIALS_ICON, INFRA_ICON, ORNAMENTS_ICON, loc, home_region,
                       parse_chain_tree, leaf_count, assign_rows)
from qt_widgets import (IconButton, MenuButton, qfont, icon_from_path, building_icon,
                        foreign_building_icon, stamp_icon, first_icon_in_items, vline, hline)

# ── Layout constants (same as the Tk build menu) ──────────────────────────────
ICON_STRIP_SIZE       = 40    # icon size in the base icon strip
DETAIL_ICON_SIZE      = 44    # icon size inside chain/category popups
DETAIL_ROW_H          = 72    # pixel height per chain-row
DETAIL_TITLE_H        = 38    # title label + separator + top/bottom padding
DETAIL_PAD_H          = 8     # bottom margin inside popup
DETAIL_CATEGORY_ROW_H = 72    # content height for category popups
DETAIL_CATEGORY_SCROLL_H = 16 # horizontal scrollbar height reserved in category popups
MENU_STRIP_H          = 76    # icon strip row
MENU_NAV_H            = 44    # navigation tabs row
NAV_ICON_SIZE  = 24   # icon size inside nav-bar tier buttons
QUICK_BTN_SIZE = 30   # quick-access / materials icon buttons in the nav bar
FIXED_BTN_SIZE = 34   # infrastructure / ornaments icon buttons

_CHAIN_COL_W  = 90    # building column width in chain popups
_CHAIN_ARROW_W = 24   # arrow column width


def _indicator(has_popup: bool) -> QLabel:
    """'▲' above icons that open a popup; an empty slot of the same height otherwise."""
    ind = QLabel('▲' if has_popup else '')
    f = qfont(('Segoe UI', 7))
    ind.setFont(f)
    ind.setAlignment(Qt.AlignHCenter | Qt.AlignBottom)
    ind.setFixedHeight(12)
    ind.setStyleSheet(f"color: {FG_GOLD}; background: transparent;")
    return ind


def _cell(button: QWidget, has_popup: bool, on_indicator=None) -> QWidget:
    """Wrapper with the indicator slot above the button, so all icons line up."""
    w = QWidget()
    w.setStyleSheet("background: transparent;")
    v = QVBoxLayout(w)
    v.setContentsMargins(2, 2, 2, 2)
    v.setSpacing(0)
    ind = _indicator(has_popup)
    if on_indicator is not None:
        ind.mousePressEvent = lambda e: on_indicator()
    v.addWidget(ind, 0, Qt.AlignHCenter)
    v.addWidget(button, 0, Qt.AlignHCenter)
    return w


# ─────────────────────────────────────────────────────────────────────────────
#  DetailPopup
# ─────────────────────────────────────────────────────────────────────────────
class DetailPopup(QFrame):
    """
    Popover showing chain or category detail.

    Production chain layout (grid, first branch at bottom):
        Tier N  →  Tier N-1  →  ...  →  Tier 0 (centred between its inputs)

    Category layout: icons left-to-right (scrolls horizontally).
      • building         → click selects it (on_select_building)
      • production_chain → end-product icon; click opens chain popup (on_open_item)
      • category         → category icon;    click drills into it   (on_open_item)
    """

    def __init__(self, parent, app, item: dict, lang: str, on_select_building: Callable,
                 on_open_item: Optional[Callable] = None, region: Optional[str] = None):
        super().__init__(parent)
        self.app = app
        self.item = item
        self.lang = lang
        self.region = region
        self.on_select_building = on_select_building
        self.on_open_item = on_open_item
        self.dm = get_data_manager()
        self.setObjectName('detailPopup')
        self.setStyleSheet(f"QFrame#detailPopup {{ background: {BG_SECTION}; border: 1px solid {BORDER_GOLD}; }}")
        self._content_w = 0
        self._build()

    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, 1)
        v.setSpacing(0)
        title = QLabel(self._title())
        title.setFont(qfont(FONT_BOLD_SMALL))
        title.setStyleSheet(f"color: {FG_GOLD}; background: transparent; padding: 6px 8px 2px 8px;")
        v.addWidget(title)
        sep = hline(BORDER_COLOR)
        sep.setContentsMargins(6, 0, 6, 0)
        v.addWidget(sep)

        t = self.item.get('type', 'building')
        if t == 'production_chain':
            area = QWidget()
            area.setStyleSheet("background: transparent;")
            self._build_chain(area)
            wrap = QHBoxLayout()
            wrap.setContentsMargins(4, 4, 4, 2)
            wrap.addWidget(area, 0, Qt.AlignLeft | Qt.AlignTop)
            wrap.addStretch(1)
            v.addLayout(wrap)
            v.addStretch(1)
        elif t == 'category':
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            sa.setStyleSheet("QScrollArea { background: transparent; border: none; }")
            inner = QWidget()
            inner.setStyleSheet("background: transparent;")
            h = QHBoxLayout(inner)
            h.setContentsMargins(4, 4, 4, 4)
            h.setSpacing(6)
            self._build_category(h)
            h.addStretch(1)
            sa.setWidget(inner)
            sa.viewport().setStyleSheet("background: transparent;")
            # mouse wheel scrolls the row sideways
            sa.wheelEvent = lambda e, _sa=sa: _sa.horizontalScrollBar().setValue(
                _sa.horizontalScrollBar().value() - e.angleDelta().y())
            v.addWidget(sa, 1)

    # ── chain layout (tree-aware multi-row grid, absolute placement) ─────────

    def _build_chain(self, area: QWidget):
        buildings = self.item.get('buildings', [])
        roots = parse_chain_tree(buildings) if buildings else []
        if not roots:
            return
        row_map = {}
        cur = 0
        for root in roots:
            assign_rows(root, cur, row_map)
            cur += leaf_count(root)
        n_rows = cur
        all_nodes = []

        def _collect(node):
            all_nodes.append(node)
            for c in node['inputs']:
                _collect(c)
        for root in roots:
            _collect(root)
        max_tier = max(n['tier'] for n in all_nodes)

        def col_x(tier) -> int:
            """Left x of the building column for a tier (higher tier = further left)."""
            k = max_tier - tier
            return k * (_CHAIN_COL_W + 8 + _CHAIN_ARROW_W)

        def desired_center(node) -> float:
            rs, re = row_map[id(node)]
            if not node['inputs']:
                return (rs + (re - rs) / 2) * DETAIL_ROW_H
            cs = [desired_center(i) for i in node['inputs']]
            return sum(cs) / len(cs)

        for node in all_nodes:
            bd = self.dm.get_building(node['guid'])
            cy = desired_center(node)
            x = col_x(node['tier']) + 4 + _CHAIN_COL_W // 2
            if bd:
                btn = self._building_button(area, bd)
            else:
                btn = IconButton(area, size=DETAIL_ICON_SIZE, icon=None, label='?', color=BG_MAIN)
                ph = QLabel(f'#{node["guid"]}', area)
                ph.setFont(qfont(FONT_XSMALL))
                ph.setStyleSheet(f"color: {FG_DIM}; background: transparent;")
                ph.adjustSize()
                ph.move(int(x - ph.width() / 2), int(cy + DETAIL_ICON_SIZE / 2 + 2))
            btn.move(int(x - DETAIL_ICON_SIZE / 2), int(cy - DETAIL_ICON_SIZE / 2))
            if node['tier'] != 0:
                rs, re = row_map[id(node)]
                arrow = QLabel('→', area)
                arrow.setFont(qfont(FONT_SMALL))
                arrow.setStyleSheet(f"color: {FG_GOLD}; background: transparent;")
                arrow.adjustSize()
                ax = col_x(node['tier']) + _CHAIN_COL_W + 8 + (_CHAIN_ARROW_W - arrow.width()) // 2
                ay = (rs + (re - rs) / 2) * DETAIL_ROW_H - arrow.height() / 2
                arrow.move(int(ax), int(ay))
        self._content_w = col_x(0) + _CHAIN_COL_W + 8
        area.setFixedSize(self._content_w, n_rows * DETAIL_ROW_H)

    # ── category layout (flat horizontal) ─────────────────────────────────

    def _build_category(self, h: QHBoxLayout):
        for sub in self.item.get('items', []):
            st = sub.get('type', 'building')
            if st in ('stamp', 'stamp_action'):
                h.addWidget(_cell(self._stamp_button(sub), False))
                continue
            if st == 'building':
                bd = self.dm.get_building(sub.get('guid'))
                if not bd:
                    continue
                h.addWidget(_cell(self._building_button(None, bd), False))
            elif st == 'production_chain':
                blds = sub.get('buildings', [])
                tier0 = min(blds, key=lambda b: b.get('tier', 99), default=None)
                bd = self.dm.get_building(tier0.get('guid')) if tier0 else None
                if not bd:
                    continue
                btn = IconButton(size=DETAIL_ICON_SIZE, icon=building_icon(bd, DETAIL_ICON_SIZE),
                                 tooltip=loc(sub.get('name', {}), self.lang), color=BG_SECTION)
                btn.command = lambda it=sub: self._drill(it)
                h.addWidget(_cell(btn, True, btn.command))
            elif st == 'category':
                icon = icon_from_path(sub.get('icon', ''), DETAIL_ICON_SIZE)
                if icon is None and sub.get('icon_guid'):
                    icon = stamp_icon(sub['icon_guid'], self.dm, DETAIL_ICON_SIZE)
                if icon is None:
                    icon = first_icon_in_items(sub.get('items', []), self.dm, DETAIL_ICON_SIZE)
                btn = IconButton(size=DETAIL_ICON_SIZE, icon=icon,
                                 tooltip=loc(sub.get('name', {}), self.lang), color=BG_SECTION)
                btn.command = lambda it=sub: self._drill(it)
                h.addWidget(_cell(btn, True, btn.command))

    # ── helpers ───────────────────────────────────────────────────────────

    def _stamp_button(self, sub: dict) -> IconButton:
        """A game stamp (click: attach it to the cursor) or a stamp action."""
        if sub['type'] == 'stamp':
            st = sub['stamp']
            return IconButton(size=DETAIL_ICON_SIZE, icon=stamp_icon(st.icon_guid, self.dm, DETAIL_ICON_SIZE),
                              tooltip=st.name, color=BG_SECTION,
                              command=lambda e=st: self.app.place_stamp(e))
        return IconButton(size=DETAIL_ICON_SIZE, icon=icon_from_path(sub.get('icon', ''), DETAIL_ICON_SIZE),
                          tooltip=loc(sub.get('name', ''), self.lang), color=BG_SECTION,
                          command=lambda a=sub['action']: self.app.stamp_action(a))

    def _building_button(self, parent, bd: BuildingData) -> IconButton:
        """Icon button for one building. Buildings native to another region than the
        active tab are greyed out with that region's badge and can't be selected."""
        name = bd.get_name(self.lang)
        home = home_region(bd, self.region)
        if home:
            return IconButton(parent, size=DETAIL_ICON_SIZE,
                              icon=foreign_building_icon(bd, DETAIL_ICON_SIZE, home),
                              tooltip=f"{name} — build in {REGION_DISPLAY.get(home, home)}",
                              color=BG_MAIN, command=None)
        cmd = (lambda g=bd.guid: self.on_select_building(g)) if bd.is_placeable() else (lambda: None)
        return IconButton(parent, size=DETAIL_ICON_SIZE, icon=building_icon(bd, DETAIL_ICON_SIZE),
                          tooltip=name, color=BG_SECTION, command=cmd)

    def _drill(self, item: dict):
        if self.on_open_item:
            self.on_open_item(item, self)

    def _title(self) -> str:
        return loc(self.item.get('name', {}), self.lang)

    def chain_rows(self) -> int:
        buildings = self.item.get('buildings', [])
        if not buildings:
            return 1
        return sum(leaf_count(r) for r in parse_chain_tree(buildings))

    def content_width(self) -> int:
        return self._content_w


# ─────────────────────────────────────────────────────────────────────────────
#  BuildMenu
# ─────────────────────────────────────────────────────────────────────────────
class BuildMenu(QWidget):
    """
    Two-row build menu bar matching the in-game style.
    Row 1 (TOP):    Scrollable icon strip.
    Row 2 (BOTTOM): Region tabs | Quick access | Materials | Infra/Ornaments/Stamps | Tier tabs
    Popups are placed on *popup_host* (the canvas area above the bar).
    """

    def __init__(self, parent, app, popup_host: QWidget):
        super().__init__(parent)
        self.app = app
        self.dm = get_data_manager()
        self._host = popup_host
        self._current_region: Optional[str] = None
        self._popup_stack: list = []        # (DetailPopup, item_id, (x, y, w, h))
        self._region_btns: dict = {}
        self._tier_btns: dict = {}
        self._tier_widths: dict = {}        # (region, language) -> tier row width with names
        self._fixed_btns: list = []
        self.setFixedHeight(MENU_STRIP_H + MENU_NAV_H + 2)
        self.setStyleSheet(f"background: {BG_SECTION};")
        self._build_ui()
        regions = self.dm.get_regions()
        if regions:
            self._select_region(regions[0])

    # ── UI construction ────────────────────────────────────────────────────
    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # Row 1: icon strip (scrolls sideways; scrollbar only when needed)
        self._strip_area = QScrollArea()
        self._strip_area.setFixedHeight(MENU_STRIP_H)
        self._strip_area.setWidgetResizable(True)
        self._strip_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._strip_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._strip_area.setStyleSheet(f"QScrollArea {{ background: {BG_SECTION}; border: none; }}")
        self._strip_inner = QWidget()
        self._strip_inner.setStyleSheet(f"background: {BG_SECTION};")
        self._strip_layout = QHBoxLayout(self._strip_inner)
        self._strip_layout.setContentsMargins(2, 0, 2, 0)
        self._strip_layout.setSpacing(0)
        self._strip_layout.addStretch(1)
        self._strip_area.setWidget(self._strip_inner)
        self._strip_area.wheelEvent = self._strip_wheel
        v.addWidget(self._strip_area)
        v.addWidget(hline(BORDER_COLOR))

        # Row 2: navigation
        nav = self._nav = QWidget()
        nav.setFixedHeight(MENU_NAV_H)
        nav.setStyleSheet(f"background: {BG_SECTION};")
        h = QHBoxLayout(nav)
        h.setContentsMargins(2, 4, 2, 4)
        h.setSpacing(2)
        for region in self.dm.get_regions():
            btn = MenuButton(text=REGION_DISPLAY.get(region, region),
                             icon=icon_from_path(REGION_ICONS.get(region, ''), NAV_ICON_SIZE - 4),
                             command=lambda r=region: self._select_region(r))
            h.addWidget(btn)
            self._region_btns[region] = btn
        h.addSpacing(1)
        h.addWidget(vline())
        self._quick = QHBoxLayout()
        self._quick.setContentsMargins(4, 0, 2, 0)
        self._quick.setSpacing(4)
        h.addLayout(self._quick)

        self._materials_btn = IconButton(size=QUICK_BTN_SIZE, icon=icon_from_path(MATERIALS_ICON, QUICK_BTN_SIZE),
                                         tooltip="Materials", command=self._show_materials)
        h.addWidget(self._materials_btn)
        h.addSpacing(2)
        h.addWidget(vline())
        self._infra_btn = IconButton(size=FIXED_BTN_SIZE, icon=icon_from_path(INFRA_ICON, FIXED_BTN_SIZE),
                                     tooltip="Infrastructure", command=self._show_infrastructure)
        self._ornaments_btn = IconButton(size=FIXED_BTN_SIZE, icon=icon_from_path(ORNAMENTS_ICON, FIXED_BTN_SIZE),
                                         tooltip="Ornaments", command=self._show_ornaments)
        self._stamps_btn = IconButton(size=FIXED_BTN_SIZE, icon=icon_from_path(STAMP_ICON, FIXED_BTN_SIZE),
                                      tooltip="Stamps", command=self._show_stamps)
        for b in (self._infra_btn, self._ornaments_btn, self._stamps_btn):
            h.addWidget(b)
        h.addWidget(vline())
        self._tier_row = QHBoxLayout()
        self._tier_row.setContentsMargins(2, 0, 0, 0)
        self._tier_row.setSpacing(2)
        h.addLayout(self._tier_row)
        h.addStretch(1)
        v.addWidget(nav)
        self._fixed_btns = [self._materials_btn, self._infra_btn, self._ornaments_btn, self._stamps_btn]

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, '_nav'):
            self._fit_nav()

    def _fit_nav(self):
        """Shorten the navigation row until it fits: first the region tabs show only
        their icons (names as tooltips) - in every region alike, if any region's tier
        row needs it, so they don't change when switching - then the tier tabs other
        than the selected one."""
        for btn in [*self._region_btns.values(), *self._tier_btns.values()]:
            btn.set_compact(False)
        lay = self._nav.layout()
        lay.invalidate()
        current = self._tier_row.sizeHint().width()
        widest = max([current] + [self._tier_row_width(r) for r in self._region_btns])
        if lay.sizeHint().width() - current + widest <= self.width():
            return
        for btn in self._region_btns.values():
            btn.set_compact(True)
        lay.invalidate()
        if lay.sizeHint().width() <= self.width():
            return
        for btn in self._tier_btns.values():
            btn.set_compact(not btn._selected)

    def _tier_row_width(self, region: str) -> int:
        """Width of a region's tier tabs with their names, measured once on hidden tabs."""
        key = (region, self.app.language)
        if key not in self._tier_widths:
            spacing = self._tier_row.spacing()
            margins = self._tier_row.contentsMargins()
            width = margins.left() + margins.right()
            for n, tier in enumerate(self.dm.get_tiers_for_region(region)):
                icon_path = tier.get('icon', '')
                btn = MenuButton(self._nav, text=self._loc(tier.get('name', {})),
                                 icon=icon_from_path(icon_path, NAV_ICON_SIZE) if icon_path else None)
                btn.hide()
                btn.ensurePolished()
                width += btn.sizeHint().width() + (spacing if n else 0)
                btn.deleteLater()
            self._tier_widths[key] = width
        return self._tier_widths[key]

    def _strip_wheel(self, ev):
        sb = self._strip_area.horizontalScrollBar()
        sb.setValue(sb.value() - ev.angleDelta().y())

    @staticmethod
    def _clear_layout(lay):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()        # gone at once, not only when the deletion runs
                w.deleteLater()
            elif it.layout() is not None:
                BuildMenu._clear_layout(it.layout())

    # ── Region / tier navigation ───────────────────────────────────────────
    def _select_region(self, region: str):
        for r, btn in self._region_btns.items():
            btn.set_selected(r == region)
        self._current_region = region
        self._close_all_popups()
        self._rebuild_tiers(region)

    def _rebuild_quick_buttons(self, region: str):
        self._clear_layout(self._quick)
        for entry in QUICK_ACCESS.get(region, []):
            cat_guid = entry.get('infra_cat_guid')
            if cat_guid is not None:
                infra = self.dm.get_menu_section(region, 'infrastructure')
                cat_item = next((c for c in infra.get('items', [])
                                 if c.get('guid') == cat_guid and c.get('type') == 'category'), None)
                if not cat_item:
                    continue
                btn = IconButton(size=QUICK_BTN_SIZE,
                                 icon=first_icon_in_items(cat_item.get('items', []), self.dm, QUICK_BTN_SIZE),
                                 tooltip=self._loc(cat_item.get('name', {})), has_popup=True)
                btn.command = lambda c=cat_item, w=btn: self._toggle_detail_popup(c, w)
                self._quick.addWidget(btn)
                continue
            bd = self.dm.get_building(entry.get('guid'))
            if not bd:
                continue
            self._quick.addWidget(IconButton(size=QUICK_BTN_SIZE, icon=building_icon(bd, QUICK_BTN_SIZE),
                                             tooltip=bd.get_name(self.app.language),
                                             command=lambda g=bd.guid: self._on_building_selected(g)))

    def _rebuild_tiers(self, region: str):
        self._rebuild_quick_buttons(region)
        self._clear_layout(self._tier_row)
        self._tier_btns.clear()
        for btn in self._fixed_btns:
            btn.set_selected(False)
        first = None
        for tier in self.dm.get_tiers_for_region(region):
            name = self._loc(tier.get('name', {}))
            icon_path = tier.get('icon', '')
            btn = MenuButton(text=name, icon=icon_from_path(icon_path, NAV_ICON_SIZE) if icon_path else None,
                             command=lambda t=tier, n=name: self._show_tier(t, n))
            self._tier_row.addWidget(btn)
            self._tier_btns[name] = btn
            if first is None:
                first = (tier, name)
        if first:
            self._show_tier(*first)

    def _show_tier(self, tier: dict, tier_name: str):
        for n, btn in self._tier_btns.items():
            btn.set_selected(n == tier_name)
        for btn in self._fixed_btns:
            btn.set_selected(False)
        # the selected tier keeps its name; new tabs only have their real size once styled
        QTimer.singleShot(0, self._fit_nav)
        self._close_all_popups()
        self._fill_strip(tier.get('items', []))

    # ── Fixed tab handlers ─────────────────────────────────────────────────
    def _show_infrastructure(self):
        self._activate_fixed(self._infra_btn)
        section = self.dm.get_menu_section(self._current_region or '', 'infrastructure')
        self._fill_strip([self._stamps_category(it)
                          if it.get('type') == 'building' and it.get('guid') in STAMP_ENTRY_GUIDS
                          else it for it in section.get('items', [])])

    def _stamps_category(self, entry: dict) -> dict:
        """Build the Stamps category from the game's stamp folder: one
        sub-category per stamp folder, top-level stamps, then the actions."""
        region = STAMP_ENTRY_GUIDS[entry['guid']]
        items: list = []
        for it in self.app.get_stamp_library().get(region, []):
            if isinstance(it, StampFolder):
                items.append({'type': 'category', 'name': it.name, 'icon_guid': it.icon_guid,
                              'items': [{'type': 'stamp', 'stamp': st} for st in it.stamps]})
            else:
                items.append({'type': 'stamp', 'stamp': it})
        items.append({'type': 'stamp_action', 'action': 'export', 'icon': STAMP_ADD_ICON,
                      'name': {'english': 'Save selection as stamp…',
                               'german': 'Auswahl als Stempel speichern…'}})
        items.append({'type': 'stamp_action', 'action': 'reload', 'icon': STAMP_FOLDER_ICON,
                      'name': {'english': 'Reload stamps from the game folder',
                               'german': 'Stempel aus dem Spielordner neu laden'}})
        return {'type': 'category', 'guid': entry['guid'], 'icon': STAMP_ICON,
                'name': entry.get('name', 'Stamps'), 'items': items}

    def refresh_stamps(self):
        """Re-show the Infrastructure/Stamps strip if it is open (after stamp changes)."""
        if self._stamps_btn._selected:
            self._show_stamps()
        elif self._infra_btn._selected:
            self._show_infrastructure()

    def _show_materials(self):
        self._activate_fixed(self._materials_btn)
        self._fill_strip(self.dm.get_menu_section(self._current_region or '', 'materials').get('items', []))

    def _show_ornaments(self):
        self._activate_fixed(self._ornaments_btn)
        self._fill_strip(self.dm.get_menu_section(self._current_region or '', 'ornaments').get('items', []))

    def _show_stamps(self):
        self._activate_fixed(self._stamps_btn)
        region = self._current_region or ''
        guid = next((g for g, r in STAMP_ENTRY_GUIDS.items() if r == region), None)
        if guid is None:
            self._fill_strip([])
            return
        section = self.dm.get_menu_section(region, 'infrastructure')
        entry = next((it for it in section.get('items', []) if it.get('guid') == guid),
                     {'guid': guid, 'name': {'english': 'Stamps', 'german': 'Stempel'}})
        self._fill_strip(self._stamps_category(entry)['items'])

    def _activate_fixed(self, active):
        for btn in self._tier_btns.values():
            btn.set_selected(False)
        for btn in self._fixed_btns:
            btn.set_selected(btn is active)
        self._close_all_popups()

    # ── Icon strip population ──────────────────────────────────────────────
    def _fill_strip(self, items: list):
        self._strip_area.horizontalScrollBar().setValue(0)
        self._clear_layout(self._strip_layout)
        for item in items:
            t = item.get('type', 'building')
            if t == 'building':
                self._add_building_icon(item)
            elif t == 'production_chain':
                self._add_chain_icon(item)
            elif t == 'category':
                self._add_category_icon(item)
            elif t in ('stamp', 'stamp_action'):
                self._add_stamp_icon(item)
        self._strip_layout.addStretch(1)

    def _add_building_icon(self, item: dict):
        guid = item.get('guid')
        bd = self.dm.get_building(guid)
        name = bd.get_name(self.app.language) if bd else f'#{guid}'
        if bd:
            btn = IconButton(size=ICON_STRIP_SIZE, icon=building_icon(bd, ICON_STRIP_SIZE), tooltip=name,
                             command=lambda g=guid: self._on_building_selected(g))
        else:
            btn = IconButton(size=ICON_STRIP_SIZE, icon=None, tooltip=name, color=BG_MAIN)
        self._strip_layout.addWidget(_cell(btn, False))

    def _add_stamp_icon(self, item: dict):
        if item['type'] == 'stamp':
            st = item['stamp']
            btn = IconButton(size=ICON_STRIP_SIZE, icon=stamp_icon(st.icon_guid, self.dm, ICON_STRIP_SIZE),
                             tooltip=st.name, command=lambda e=st: self.app.place_stamp(e))
        else:
            btn = IconButton(size=ICON_STRIP_SIZE, icon=icon_from_path(item.get('icon', ''), ICON_STRIP_SIZE),
                             tooltip=self._loc(item.get('name', '')),
                             command=lambda a=item['action']: self.app.stamp_action(a))
        self._strip_layout.addWidget(_cell(btn, False))

    def _add_chain_icon(self, item: dict):
        """Show the end-product (tier-0) icon for a production chain."""
        buildings = item.get('buildings', [])
        if not buildings:
            return
        bd = self.dm.get_building(min(buildings, key=lambda b: b.get('tier', 99)).get('guid'))
        if not bd:
            return
        btn = IconButton(size=ICON_STRIP_SIZE, icon=building_icon(bd, ICON_STRIP_SIZE),
                         tooltip=self._loc(item.get('name', {})) or bd.get_name(self.app.language))
        cell = _cell(btn, True, lambda: self._toggle_detail_popup(item, cell))
        btn.command = lambda: self._toggle_detail_popup(item, cell)
        self._strip_layout.addWidget(cell)

    def _add_category_icon(self, item: dict):
        """Show the category's own icon (from construction-menu 'icon' field)."""
        icon = icon_from_path(item.get('icon', ''), ICON_STRIP_SIZE)
        if icon is None:
            icon = first_icon_in_items(item.get('items', []), self.dm, ICON_STRIP_SIZE)
        btn = IconButton(size=ICON_STRIP_SIZE, icon=icon, tooltip=self._loc(item.get('name', {})))
        cell = _cell(btn, True, lambda: self._toggle_detail_popup(item, cell))
        btn.command = lambda: self._toggle_detail_popup(item, cell)
        self._strip_layout.addWidget(cell)

    # ── Detail popup stack ─────────────────────────────────────────────────
    def _toggle_detail_popup(self, item: dict, anchor: QWidget):
        """Open popup for item from the icon strip, or close it if already the base popup."""
        if self._popup_stack and self._popup_stack[0][1] == id(item):
            self._close_all_popups()
            return
        self._close_all_popups()
        self._open_popup_for_item(item, anchor=anchor, parent_entry=None)

    def _open_popup_for_item(self, item: dict, anchor: Optional[QWidget], parent_entry: Optional[tuple]):
        host = self._host
        popup = DetailPopup(host, self.app, item=item, lang=self.app.language,
                            on_select_building=self._on_building_selected,
                            on_open_item=self._on_open_item_from_popup,
                            region=self._current_region)
        host_w = host.width()
        if item.get('type') == 'production_chain':
            popup_h = DETAIL_TITLE_H + popup.chain_rows() * DETAIL_ROW_H + DETAIL_PAD_H
            popup_w = max(240, min(popup.content_width() + 20, host_w - 10))
        else:
            popup_h = DETAIL_TITLE_H + DETAIL_CATEGORY_ROW_H + DETAIL_CATEGORY_SCROLL_H + DETAIL_PAD_H
            popup_w = max(240, host_w - 10)

        if parent_entry is not None:
            _, _, (par_x, par_y, par_w, par_h) = parent_entry
            popup_bottom, bx, btn_w = par_y, par_x, par_w
        elif anchor is not None:
            top_left = anchor.mapTo(host, QPoint(0, 0))
            bx, btn_w = top_left.x(), anchor.width()
            popup_bottom = top_left.y() - 4
        else:
            popup_bottom, bx, btn_w = 0, 0, popup_w

        px = max(0, min(bx + btn_w // 2 - popup_w // 2, host_w - popup_w))
        py = max(0, popup_bottom - popup_h)
        popup.setGeometry(px, py, popup_w, popup_h)
        popup.show()
        popup.raise_()
        self._popup_stack.append((popup, id(item), (px, py, popup_w, popup_h)))

    def _on_open_item_from_popup(self, item: dict, parent_popup: DetailPopup):
        """A chain/category clicked inside an open popup: stack the new popup above it."""
        parent_idx = next((i for i, e in enumerate(self._popup_stack) if e[0] is parent_popup), None)
        if parent_idx is not None:
            while len(self._popup_stack) > parent_idx + 1:
                self._destroy_top()
        if self._popup_stack and self._popup_stack[-1][1] == id(item):
            self._destroy_top()
            return
        parent_entry = self._popup_stack[parent_idx] if parent_idx is not None else None
        self._open_popup_for_item(item, anchor=None, parent_entry=parent_entry)

    def _destroy_top(self):
        if self._popup_stack:
            popup = self._popup_stack.pop()[0]
            popup.hide()
            popup.deleteLater()

    def _close_all_popups(self):
        while self._popup_stack:
            self._destroy_top()

    # ── Building selection ─────────────────────────────────────────────────
    def _on_building_selected(self, guid: int):
        self.app.canvas_widget.set_build_mode(guid)
        bd = self.dm.get_building(guid)
        if bd and hasattr(self.app, 'building_info_panel'):
            self.app.building_info_panel.show_building(bd, 0)

    def _loc(self, name) -> str:
        return loc(name, getattr(self.app, 'language', 'english')) or ('?' if isinstance(name, dict) else '')

    def update_language(self):
        if self._current_region:
            self._select_region(self._current_region)
