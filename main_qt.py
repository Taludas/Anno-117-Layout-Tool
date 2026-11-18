"""
Anno 117 Layout Tool (Qt user interface)
Standalone tool for creating build layouts for Anno 117 Pax Romana.
The canvas logic (placement, collision, fields, stamps, import) is the same
CanvasCore as in the Tk version; only the user interface is Qt.
"""
import json
import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QFontDatabase, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QMainWindow, QMessageBox, QVBoxLayout, QWidget)

import _version
from config import BORDER_GOLD, FONT_FILES, resource_path
from data_manager import get_data_manager
from ui_common import load_settings, save_settings
from qt_canvas import QtCanvasWidget, BoolVar
from config import FONT_SMALL
from qt_widgets import APP_QSS, hline, vline, qfont
from qt_build_menu import BuildMenu
from qt_panels import LayoutInfoPanel, BuildingInfoPanel
from qt_dialogs import (LanguageDialog, IslandPickerDialog, IslandSwitcherDialog, LoadingDialog,
                        SavegameImportDialog, StampExportDialog, ask_export_png, ask_load_layout,
                        ask_save_layout, ensure_tools)
from i18n import set_language, tr

APP_TITLE = "Anno 117 Layout Tool" + f' v{_version.__VERSION__}'
WINDOW_MIN_W = 1440
WINDOW_MIN_H = 900
BLDG_INFO_W = 220
BLDG_INFO_H = 450


class QtApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        ico = resource_path('data/ui/app_icon.ico')
        if not os.path.exists(ico):
            ico = resource_path('data/ui/app_icon.png')
        if os.path.exists(ico):
            self.setWindowIcon(QIcon(ico))
        self.setMinimumSize(WINDOW_MIN_W, WINDOW_MIN_H)

        # Load / init settings
        self.settings = load_settings()
        self.language: str = self.settings.get('language', 'english')
        set_language(self.language)
        self.export_include_info = BoolVar(self.settings.get('export_include_info', False))

        # Pre-load data
        self.dm = get_data_manager()
        self.dm.building_color_overrides = {
            int(g): c for g, c in self.settings.get('building_color_overrides', {}).items()}
        self.dm.category_color_overrides = dict(self.settings.get('category_color_overrides', {}))

        # First-run language selection
        if self.settings.get('first_run', True):
            lang = LanguageDialog.ask(self, self.language)
            self.language = lang
            set_language(lang)
            self.settings['language'] = lang
            self.settings['first_run'] = False
            save_settings(self.settings)

        self._planner = None
        self._depot_dialog = None
        self._public_dialog = None
        self._water_dialog = None
        self.dirty = False
        self._current_path = ''
        self._build_ui()
        self._build_menu_bar()
        self._setup_bindings()
        self.resize(1440, 900)
        QTimer.singleShot(100, self._on_startup)

    def mark_dirty(self):
        self.dirty = True

    def _confirm_discard_unsaved(self) -> bool:
        if not self.dirty:
            return True
        return QMessageBox.question(self, "Unsaved Changes",
                                    "The layout has unsaved changes. Discard them?") == QMessageBox.Yes

    def closeEvent(self, ev):
        if self._confirm_discard_unsaved():
            ev.accept()
        else:
            ev.ignore()

    # ------------------------------------------------------------------ #
    #  UI layout
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        #  ┌──────────────────────────────┬──────────┐
        #  │  Canvas (building info at    │  Layout  │
        #  │  the top right)              │  Info    │
        #  ├──────────────────────────────┤  panel   │
        #  │  Build menu                  │          │
        #  └──────────────────────────────┴──────────┘
        central = QWidget()
        self.setCentralWidget(central)
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        self._canvas_area = QWidget()
        v = QVBoxLayout(self._canvas_area)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.canvas_widget = QtCanvasWidget(self._canvas_area, self)
        v.addWidget(self.canvas_widget, 1)
        v.addWidget(hline(BORDER_GOLD))
        self.build_menu = BuildMenu(self._canvas_area, self, popup_host=self._canvas_area)
        v.addWidget(self.build_menu)
        h.addWidget(self._canvas_area, 1)
        h.addWidget(vline(BORDER_GOLD))
        self.info_panel = LayoutInfoPanel(central, self)
        h.addWidget(self.info_panel)

        # Building info overlay (top-right of the canvas)
        canvas = self.canvas_widget.canvas
        self.building_info_panel = BuildingInfoPanel(canvas, self, width=BLDG_INFO_W, max_height=BLDG_INFO_H)
        self.building_info_panel.place_in(canvas)
        canvas.bind('<Configure>', lambda e: self.building_info_panel._fit_height(), add='+')
        # right-click in the canvas closes the build menu popups
        canvas.bind('<ButtonPress-3>', lambda e: self.build_menu._close_all_popups(), add='+')

    # ------------------------------------------------------------------ #
    #  Menu bar
    # ------------------------------------------------------------------ #
    def _action(self, menu, text: str, command=None, accel: str = '', enabled: bool = True) -> QAction:
        # accelerators are shown only; the keys are bound by _setup_bindings / the canvas
        a = QAction(text + (f'\t{accel}' if accel else ''), self)
        if command:
            a.triggered.connect(lambda _=False: command())
        a.setEnabled(enabled)
        menu.addAction(a)
        return a

    def _check(self, menu, text: str, var: BoolVar, command=None) -> QAction:
        a = QAction(text, self)
        a.setCheckable(True)
        a.setChecked(var.get())

        def _toggled(on):
            if var.get() != on:
                var.set(on)
                if command:
                    command()
        a.toggled.connect(_toggled)
        var.trace_add('write', lambda *_: a.isChecked() != var.get() and a.setChecked(var.get()))
        menu.addAction(a)
        return a

    def _build_menu_bar(self):
        cw = self.canvas_widget
        mb = self.menuBar()

        m = mb.addMenu(tr("File"))
        self._action(m, tr("New Layout"), self._new_layout, "Ctrl+N")
        self._action(m, tr("Open Layout…"), self._open_layout, "Ctrl+O")
        self._action(m, tr("Save Layout"), self._save_layout, "Ctrl+S")
        self._action(m, tr("Save Layout As…"), self._save_layout_as)
        m.addSeparator()
        self._action(m, tr("Import Savegame…"), self._import_savegame, "Ctrl+G")
        self._switch_action = self._action(m, tr("Switch Savegame Island…"), self._switch_savegame_island,
                                           enabled=False)
        m.addSeparator()
        self._action(m, tr("Load Island…"), self._load_island, "Ctrl+I")
        self._action(m, tr("Clear Island"), self._clear_island)
        m.addSeparator()
        self._action(m, tr("Export as PNG…"), self._export_png)
        self._action(m, tr("Save Selection as Stamp…"), lambda: self.stamp_action('export'))
        m.addSeparator()
        self._action(m, tr("Exit"), self.close)

        m = mb.addMenu(tr("Edit"))
        self._action(m, tr("Undo"), cw.undo, "Ctrl+Z")
        self._action(m, tr("Redo"), cw.redo, "Ctrl+Y")
        m.addSeparator()
        self._action(m, tr("Select All"), lambda: cw._on_select_all(None), "Ctrl+A")
        self._action(m, tr("Delete Selected"), cw.delete_selected, "Delete")
        self._action(m, tr("Clear All"), cw.clear_all)
        m.addSeparator()
        self._action(m, tr("Rotate Layout 90° CW"), lambda: cw.rotate_layout(90), "PgDn")
        self._action(m, tr("Rotate Layout 90° CCW"), lambda: cw.rotate_layout(-90), "PgUp")

        m = mb.addMenu(tr("View"))
        self._action(m, tr("Fit Layout to View"), cw.fit_view, "Home")
        m.addSeparator()
        self._check(m, tr("Light Mode"), cw.light_mode, cw._redraw)
        self._check(m, tr("Show 45° Grid"), cw.show_45_grid, cw._redraw)
        self._check(m, tr("Show Building Slots"), cw.show_slots, cw._redraw)
        self._check(m, tr("Show Watered/Drained Area"), cw.show_water_area, cw._redraw)
        m.addSeparator()
        self._check(m, tr("Roads/Channels: Show Outline"), cw.road_show_outline, cw._redraw)
        self._check(m, tr("Roads/Channels: Show Icons"), cw.road_show_icon, cw._redraw)
        self._check(m, tr("Modules: Show Icons"), cw.module_show_icon, cw._redraw)
        m.addSeparator()
        self._check(m, tr("Roads/Channels: Straight Line Tool"), cw.line_mode)
        self._check(m, tr("Modules/Fields: Rectangle Fill Tool"), cw.module_rect_mode)
        m.addSeparator()
        self._check(m, tr("PNG Export: Include Info Panel"), self.export_include_info,
                    self._save_export_info_setting)

        m = mb.addMenu(tr("Island"))
        self._action(m, tr("Villa && Officia Planner…"), self._villa_planner)
        self._action(m, tr("Depot Planner…"), self._depot_planner)
        self._action(m, tr("Public Building Planner…"), self._public_planner)
        self._action(m, tr("Aqueduct Planner…"), self._aqueduct_planner)
        self._action(m, tr("Marsh Drainage Planner…"), lambda: self._water_planner('drainage'))
        self._action(m, tr("Watering Planner…"), lambda: self._water_planner('watering'))

        m = mb.addMenu(tr("Settings"))
        self._action(m, tr("Change Language…"), self._change_language)
        self._action(m, tr("External Tools…"), self._external_tools)
        m.addSeparator()
        self._action(m, tr("Reset Building Colours…"), self._reset_building_colors)

    def _setup_bindings(self):
        cw = self.canvas_widget
        for key, fn in [("Ctrl+N", self._new_layout), ("Ctrl+O", self._open_layout),
                        ("Ctrl+S", self._save_layout), ("Ctrl+G", self._import_savegame),
                        ("Ctrl+I", self._load_island), ("Escape", cw.cancel_build_mode),
                        ("Home", cw.fit_view), ("PgDown", lambda: cw.rotate_layout(90)),
                        ("PgUp", lambda: cw.rotate_layout(-90))]:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ApplicationShortcut)
            sc.activated.connect(fn)

    # ------------------------------------------------------------------ #
    #  File operations
    # ------------------------------------------------------------------ #
    def _new_layout(self):
        if QMessageBox.question(self, "New Layout",
                                "Create a new layout? Unsaved changes will be lost.") != QMessageBox.Yes:
            return
        self.canvas_widget.clear_all()
        self.canvas_widget.clear_island()
        self.canvas_widget._redraw()
        self._current_path = ''
        self.dirty = False
        self.setWindowTitle(APP_TITLE)

    def _open_layout(self):
        path = ask_load_layout(self)
        if not path:
            return
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            self.canvas_widget.load_layout_dict(data)
            self._current_path = path
            self.dirty = False
            self.setWindowTitle(f"{APP_TITLE} – {os.path.basename(path)}")
        except Exception as e:
            QMessageBox.critical(self, tr("Load Error"), tr(f"Failed to load layout:\n{e}"))

    def _save_layout(self):
        if not self._current_path:
            self._save_layout_as()
            return
        self._do_save(self._current_path)

    def _save_layout_as(self):
        path = ask_save_layout(self)
        if path:
            self._do_save(path)
            self._current_path = path
            self.setWindowTitle(f"{APP_TITLE} – {os.path.basename(path)}")

    def _do_save(self, path: str):
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(self.canvas_widget.get_layout_dict(), f, indent=2)
            self.dirty = False
        except Exception as e:
            QMessageBox.critical(self, tr("Save Error"), tr(f"Failed to save layout:\n{e}"))

    def _save_export_info_setting(self):
        self.settings['export_include_info'] = self.export_include_info.get()
        save_settings(self.settings)

    def _villa_planner(self):
        from qt_planner import VillaPlannerDialog
        cw = self.canvas_widget
        if not cw.planner_guids():
            QMessageBox.information(self, tr("Villa & Officia Planner"),
                                    tr("Load an island first (File ▸ Load Island or Import Savegame)."))
            return
        if cw._pick_callback is not None:
            cw.cancel_build_mode()      # the planner hidden for a pick comes back
        if self._planner is None or not self._planner.isVisible():
            self._planner = VillaPlannerDialog(self, cw)
        self._planner.show()
        self._planner.raise_()

    def _depot_planner(self):
        from qt_planner import DepotPlannerDialog
        cw = self.canvas_widget
        if not cw.depot_guid():
            QMessageBox.information(self, tr("Depot Planner"),
                                    tr("Load an island first (File ▸ Load Island or Import Savegame)."))
            return
        if not cw.depot_planner_available():
            QMessageBox.information(self, tr("Depot Planner"), tr("The Depot Planner isn't available on Aegyptus islands."))
            return
        if self._depot_dialog is None or not self._depot_dialog.isVisible():
            self._depot_dialog = DepotPlannerDialog(self, cw)
        self._depot_dialog.show()
        self._depot_dialog.raise_()

    def _public_planner(self):
        from qt_planner import PublicPlannerDialog
        cw = self.canvas_widget
        if not cw.planner_guids():
            QMessageBox.information(self, tr("Public Building Planner"),
                                    tr("Load an island first (File ▸ Load Island or Import Savegame)."))
            return
        if self._public_dialog is None or not self._public_dialog.isVisible():
            self._public_dialog = PublicPlannerDialog(self, cw)
        self._public_dialog.show()
        self._public_dialog.raise_()

    def _aqueduct_planner(self):
        """Latium / Albion: the Public Building Planner on the Aqueduct Cistern, which adds
        the aqueducts and Aqueduct Sources on mine slots to its plan."""
        from canvas_widget import ROMAN_AQUEDUCT_SETS
        from qt_planner import PublicPlannerDialog
        cw = self.canvas_widget
        if not cw.planner_guids():
            QMessageBox.information(self, tr("Aqueduct Planner"),
                                    tr("Load an island first (File ▸ Load Island or Import Savegame)."))
            return
        offered = {g for g, _r in cw.public_planner_buildings()}
        guid = next((g for g in ROMAN_AQUEDUCT_SETS if g in offered), None)
        if guid is None:
            QMessageBox.information(self, tr("Aqueduct Planner"),
                                    tr("The Aqueduct Planner works on Latium and Albion islands "
                                    "(on Aegyptus, use the Watering Planner)."))
            return
        if self._public_dialog is not None and self._public_dialog.isVisible():
            self._public_dialog.close()
        self._public_dialog = PublicPlannerDialog(self, cw, building=guid)
        self._public_dialog.show()
        self._public_dialog.raise_()

    def _water_planner(self, kind: str):
        from qt_planner import WaterPlannerDialog
        cw = self.canvas_widget
        title = tr("Marsh Drainage Planner") if kind == 'drainage' else tr("Watering Planner")
        if cw.water_planner_kind() is None:
            QMessageBox.information(self, title, tr("Load an island first (File ▸ Load Island or Import Savegame)."))
            return
        if cw.water_planner_kind() != kind:
            QMessageBox.information(self, title, tr("The Marsh Drainage Planner works on Albion islands, "
                                                 "the Watering Planner on Aegyptus islands."))
            return
        if self._water_dialog is None or not self._water_dialog.isVisible() or self._water_dialog.kind != kind:
            if self._water_dialog is not None:
                self._water_dialog.close()
            self._water_dialog = WaterPlannerDialog(self, cw, kind)
        self._water_dialog.show()
        self._water_dialog.raise_()

    def _export_png(self):
        path = ask_export_png(self)
        if path:
            stats = self.canvas_widget.get_layout_stats() if self.export_include_info.get() else None
            self.canvas_widget.export_png(path, include_info_stats=stats)

    def _load_island(self):
        names = self.dm.get_settable_island_names()
        if not names:
            QMessageBox.information(self, tr("Load Island"), tr("No island data found.\nRun extract_islands.py first."))
            return
        name = IslandPickerDialog.ask(self, names)
        if name:
            self.canvas_widget.load_island(name)
            self.dirty = True

    def _clear_island(self):
        self.canvas_widget.clear_island()
        self.canvas_widget._redraw()
        self.dirty = True

    # ── Stamps ──────────────────────────────────────────────────────────────
    def get_stamp_library(self, reload: bool = False) -> dict:
        import stamps
        if reload or getattr(self, '_stamp_library', None) is None:
            try:
                self._stamp_library = stamps.load_library()
            except OSError:
                self._stamp_library = {}
        return self._stamp_library

    def _fdb_exe(self):
        tools = ensure_tools(self, self.settings)
        if tools is None:
            return None
        save_settings(self.settings)
        return tools['FileDBReader']

    def place_stamp(self, entry) -> None:
        """Decode a game stamp and attach it to the cursor."""
        import stamps
        fdb = self._fdb_exe()
        if fdb is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            data = stamps.decode_stamp(entry.pipette, fdb)
            imports = stamps.stamp_to_imports(data, self.dm)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, tr("Stamp"), tr(f"Could not read stamp '{entry.name}':\n{exc}"))
            return
        QApplication.restoreOverrideCursor()
        self.build_menu._close_all_popups()
        if not self.canvas_widget.start_stamp_placement(imports):
            QMessageBox.information(self, tr("Stamp"), tr(f"Stamp '{entry.name}' contains nothing the layout tool knows."))

    def stamp_action(self, action: str) -> None:
        if action == 'reload':
            self.get_stamp_library(reload=True)
            self.build_menu._close_all_popups()
            self.build_menu.refresh_stamps()
        elif action == 'export':
            pbs = self.canvas_widget.get_selected_buildings()
            if not pbs:
                QMessageBox.information(self, tr("Save as Stamp"), tr("Select the buildings to store in the stamp first."))
                return
            self.build_menu._close_all_popups()
            StampExportDialog(self, pbs).exec()

    # ── Savegame import ─────────────────────────────────────────────────────
    def _import_savegame(self):
        tools = ensure_tools(self, self.settings)
        if tools is None:
            return
        save_settings(self.settings)
        user = os.environ.get('USERPROFILE', os.path.expanduser('~'))
        docs = os.path.join(user, 'Documents', 'Anno 117 - Pax Romana', 'accounts')
        init_dir = user
        if os.path.isdir(docs):
            # each account has its own sub-folder; pick the most recently modified one
            try:
                sub = max((e for e in os.scandir(docs) if e.is_dir()), key=lambda e: e.stat().st_mtime, default=None)
                init_dir = sub.path if sub else docs
            except OSError:
                init_dir = docs
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Open Anno 117 Savegame", init_dir,
                                              "Anno 117 Savegame (*.a8s);;All files (*.*)")
        if not path:
            return
        SavegameImportDialog(self, path, tools, self.dm, on_import=self._load_savegame_island,
                             on_parsed=lambda isl: self._on_savegame_parsed(isl, path)).exec()

    def _on_savegame_parsed(self, islands: list, path: str):
        self._savegame_islands = islands
        self._savegame_file = path
        self._switch_action.setEnabled(bool(islands))

    def _switch_savegame_island(self):
        islands = getattr(self, '_savegame_islands', None)
        if islands:
            IslandSwitcherDialog(self, islands, getattr(self, '_savegame_file', ''),
                                 on_import=self._load_savegame_island).exec()

    def _load_savegame_island(self, island) -> None:
        dlg = LoadingDialog(self)
        try:
            savegame = os.path.basename(getattr(self, '_savegame_file', '') or '')
            self.canvas_widget.import_savegame_island(
                island, tr(f"from savegame: {savegame}") if savegame else tr("from savegame"),
                phase=dlg.phase, progress=dlg.progress)
            self.dirty = True
        finally:
            dlg.hide()
            dlg.deleteLater()

    # ── Language / colours ──────────────────────────────────────────────────
    def _change_language(self):
        lang = LanguageDialog.ask(self, self.language)
        if lang != self.language:
            self.language = lang
            set_language(lang)
            self.settings['language'] = lang
            save_settings(self.settings)
            self.build_menu.update_language()
            self.canvas_widget._notify_selection()
            self.menuBar().clear()
            self._build_menu_bar()
            QMessageBox.information(self, tr("Change Language…").rstrip("…"),
                                    tr("Building names and the menus use the new language now. "
                                       "Restart the tool to show all its texts in it."))

    def _external_tools(self):
        """Show where RdaConsole / FileDBReader are taken from; locate or download them."""
        from tool_manager import get_tool_paths
        from qt_dialogs import ToolSetupDialog
        ToolSetupDialog(self, self.settings, get_tool_paths(self.settings), from_settings=True).exec()
        save_settings(self.settings)

    def _reset_building_colors(self):
        if not (self.dm.building_color_overrides or self.dm.category_color_overrides):
            QMessageBox.information(self, tr("Reset Building Colours"), tr("No custom building colours are set."))
            return
        if QMessageBox.question(self, "Reset Building Colours",
                                "Reset all custom building colours to their defaults?") != QMessageBox.Yes:
            return
        self.dm.building_color_overrides.clear()
        self.dm.category_color_overrides.clear()
        self.settings['building_color_overrides'] = {}
        self.settings['category_color_overrides'] = {}
        save_settings(self.settings)
        self.canvas_widget._redraw()
        self.canvas_widget._notify_selection()

    def _on_startup(self):
        self.canvas_widget._center_view()
        self.canvas_widget._redraw()
        self.setWindowTitle(APP_TITLE)


def main():
    app = QApplication(sys.argv)
    for f in FONT_FILES:
        QFontDatabase.addApplicationFont(resource_path(f))
    app.setFont(qfont(FONT_SMALL))
    app.setStyleSheet(APP_QSS)
    win = QtApp()
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
