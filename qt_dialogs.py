"""
Anno 117 Layout Tool - Dialogs, Qt version
Language selector, island picker, file dialogs, external tool setup,
savegame import / island switcher, stamp export and the loading overlay.
"""
import os
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QObject, Signal, QTimer
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from config import (BG_MAIN, BG_SECTION, FG_MAIN, FG_DIM, FG_GOLD, FG_SEPARATOR, BORDER_COLOR, BORDER_GOLD,
                    FONT_TITLE, FONT_BOLD_SMALL, FONT_SMALL, FONT_XSMALL, SUPPORTED_LANGUAGES)
from qt_widgets import label, hline, qfont
from i18n import tr

LAYOUT_FILTER = tr("Anno 117 Layout (*.a117l);;JSON (*.json);;All files (*.*)")


def _gold_bar(height: int = 3) -> QFrame:
    return hline(BORDER_GOLD, height)


def _centre_on(dlg: QWidget, parent: Optional[QWidget]):
    dlg.adjustSize()
    if parent is not None and parent.isVisible():
        c = parent.frameGeometry().center()
    else:
        c = QApplication.primaryScreen().availableGeometry().center()
    dlg.move(c.x() - dlg.width() // 2, c.y() - dlg.height() // 2)


# ── Language ──────────────────────────────────────────────────────────────────

class LanguageDialog(QDialog):
    """Language selection (first run and Settings ▸ Change Language)."""

    def __init__(self, parent, initial_lang='english'):
        super().__init__(parent)
        self.setWindowTitle(tr("Anno 117 Layout Tool – Language"))
        self.setModal(True)
        self._result = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(_gold_bar())
        t = label("Anno 117 Layout Tool", FG_GOLD, FONT_TITLE)
        t.setAlignment(Qt.AlignCenter)
        t.setContentsMargins(0, 10, 0, 4)
        v.addWidget(t)
        s = label(tr("Select your in-game language:"), FG_MAIN, FONT_SMALL)
        s.setAlignment(Qt.AlignCenter)
        s.setContentsMargins(0, 0, 0, 4)
        v.addWidget(s)
        sep = QHBoxLayout()
        sep.setContentsMargins(20, 0, 20, 0)
        sep.addWidget(hline(FG_SEPARATOR))
        v.addLayout(sep)
        box = QFrame()
        box.setStyleSheet(f"QFrame {{ background: {BG_SECTION}; border: 1px solid {BORDER_COLOR}; }}"
                          f" QRadioButton {{ border: none; padding: 1px 0; }}")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 6, 24, 6)
        self._group = QButtonGroup(self)
        for key, display in SUPPORTED_LANGUAGES:
            rb = QRadioButton(display)
            rb.setProperty('lang', key)
            rb.setChecked(key == initial_lang)
            self._group.addButton(rb)
            bl.addWidget(rb)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(24, 12, 24, 12)
        wrap.addWidget(box)
        v.addLayout(wrap)
        ok = QPushButton(tr("Confirm"))
        ok.clicked.connect(self._on_ok)
        bw = QHBoxLayout()
        bw.setContentsMargins(0, 0, 0, 16)
        bw.addStretch(1)
        bw.addWidget(ok)
        bw.addStretch(1)
        v.addLayout(bw)
        v.addWidget(_gold_bar())
        self._initial = initial_lang
        _centre_on(self, None)

    def _on_ok(self):
        b = self._group.checkedButton()
        self._result = b.property('lang') if b else None
        self.accept()

    @classmethod
    def ask(cls, parent, initial_lang='english') -> str:
        dlg = cls(parent, initial_lang)
        dlg.exec()
        return dlg._result or initial_lang


# ── Island picker ─────────────────────────────────────────────────────────────

class IslandPickerDialog(QDialog):
    """Filterable island selector; returns the raw island key."""

    def __init__(self, parent, island_names: list):
        super().__init__(parent)
        self.setWindowTitle(tr("Load Island"))
        self.setModal(True)
        self._names = island_names
        self._result = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(_gold_bar())
        t = label(tr("Select Island"), FG_GOLD, FONT_TITLE)
        t.setAlignment(Qt.AlignCenter)
        t.setContentsMargins(0, 8, 0, 8)
        v.addWidget(t)
        body = QVBoxLayout()
        body.setContentsMargins(16, 4, 16, 6)
        row = QHBoxLayout()
        row.addWidget(label(tr("Filter:"), FG_DIM, FONT_SMALL))
        self._search = QLineEdit()
        self._search.textChanged.connect(self._refresh_list)
        row.addWidget(self._search, 1)
        body.addLayout(row)
        self._list = QListWidget()
        self._list.setMinimumSize(360, 380)
        self._list.itemDoubleClicked.connect(lambda _i: self._on_ok())
        body.addWidget(self._list)
        v.addLayout(body)
        br = QHBoxLayout()
        br.setContentsMargins(0, 6, 0, 14)
        br.addStretch(1)
        load = QPushButton(tr("Load"))
        load.clicked.connect(self._on_ok)
        cancel = QPushButton(tr("Cancel"))
        cancel.setStyleSheet(f"color: {FG_DIM};")
        cancel.clicked.connect(self.reject)
        br.addWidget(load)
        br.addWidget(cancel)
        br.addStretch(1)
        v.addLayout(br)
        v.addWidget(_gold_bar())
        self._refresh_list()
        self._search.setFocus()
        _centre_on(self, None)

    @staticmethod
    def _fmt(raw: str) -> str:
        """'l_anno117_colony01_moderate_01' → 'Colony01 Moderate 01'"""
        name = raw
        for prefix in ('l_anno117_', 'l_anno1800_', 'l_'):
            if name.lower().startswith(prefix):
                name = name[len(prefix):]
                break
        return name.replace('_', ' ').title()

    def _refresh_list(self):
        q = self._search.text().lower()
        self._filtered = [n for n in self._names if not q or q in n.lower() or q in self._fmt(n).lower()]
        self._list.clear()
        self._list.addItems(['  ' + self._fmt(n) for n in self._filtered])
        if self._filtered:
            self._list.setCurrentRow(0)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._on_ok()
        else:
            super().keyPressEvent(ev)

    def _on_ok(self):
        r = self._list.currentRow()
        if r < 0:
            return
        self._result = self._filtered[r]
        self.accept()

    @classmethod
    def ask(cls, parent, island_names: list) -> Optional[str]:
        dlg = cls(parent, island_names)
        dlg.exec()
        return dlg._result


# ── File dialogs ──────────────────────────────────────────────────────────────

def ask_save_layout(parent) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "Save Layout", "", LAYOUT_FILTER)
    if path and not os.path.splitext(path)[1]:
        path += '.a117l'
    return path or ''


def ask_load_layout(parent) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "Load Layout", "", LAYOUT_FILTER)
    return path or ''


def ask_export_png(parent) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "Export Layout as PNG", "",
                                          "PNG Image (*.png);;All files (*.*)")
    if path and not os.path.splitext(path)[1]:
        path += '.png'
    return path or ''


# ── Thread → UI bridge ────────────────────────────────────────────────────────

class _Bridge(QObject):
    """Runs callables on the UI thread (emitted from worker threads)."""
    call = Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(lambda fn: fn())


# ── External tools setup ──────────────────────────────────────────────────────

class ToolSetupDialog(QDialog):
    """Shown when RdaConsole / FileDBReader are missing (see tool_manager)."""

    def __init__(self, parent, settings: dict, initial_paths: dict, from_settings: bool = False):
        import tool_manager as tm
        super().__init__(parent)
        self._from_settings = from_settings
        self._tm = tm
        self._settings = settings
        self._paths = dict(initial_paths)
        self._cancel = threading.Event()
        self._bridge = _Bridge()
        self.setWindowTitle(tr("External Tools") if from_settings else tr("Anno Tools Setup"))
        self.setModal(True)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 14, 14, 14)
        if from_settings:
            v.addWidget(label(tr("External Tools"), FG_GOLD, ('Segoe UI', 11, 'bold')))
            v.addWidget(label(tr("Savegame import and stamps use these two command-line tools.\n"
                              "Use 'Locate…' to choose another copy."), FG_MAIN, ('Segoe UI', 10)))
        else:
            v.addWidget(label(tr("External Tools Required"), FG_GOLD, ('Segoe UI', 11, 'bold')))
            v.addWidget(label(tr("Savegame importing uses two small command-line tools.\n"
                              "They will be downloaded and stored automatically."), FG_MAIN, ('Segoe UI', 10)))
        if not tm._check_dotnet():
            warn = QFrame()
            warn.setStyleSheet("background: #3a1a00;")
            wl = QHBoxLayout(warn)
            wl.addWidget(label(tr("⚠  .NET 6+ runtime not detected.\n"
                               "   The tools require it to run.  Download it once from Microsoft."),
                               '#ffcc66', ('Segoe UI', 9)), 1)
            get = QPushButton(tr("Get .NET 8"))
            get.clicked.connect(lambda: __import__('webbrowser').open(tm.DOTNET_URL))
            wl.addWidget(get)
            v.addWidget(warn)
        box = QFrame()
        box.setStyleSheet(f"background: {BG_SECTION};")
        grid = QGridLayout(box)
        self._rows: dict = {}
        for i, (key, info) in enumerate(tm._TOOL_INFO.items()):
            st = label('', FG_MAIN, ('Segoe UI', 10))
            st.setFixedWidth(16)
            path_lbl = label('', '#8899aa', ('Segoe UI', 8))
            locate = QPushButton(tr('Locate…'))
            locate.clicked.connect(lambda _=False, k=key: self._locate_tool(k))
            grid.addWidget(st, i, 0)
            grid.addWidget(label(info['label'], FG_MAIN, ('Segoe UI', 10)), i, 1)
            grid.addWidget(path_lbl, i, 2)
            grid.addWidget(locate, i, 3)
            self._rows[key] = (st, path_lbl)
        grid.setColumnStretch(2, 1)
        v.addWidget(box)
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        v.addWidget(self._progress)
        self._prog_label = label('', '#8899aa', ('Segoe UI', 9))
        v.addWidget(self._prog_label)
        br = QHBoxLayout()
        self._dl_btn = QPushButton(tr('Download Both Automatically'))
        self._dl_btn.clicked.connect(self._start_download)
        self._cancel_btn = QPushButton(tr('Cancel Download'))
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self._cancel_download)
        self._ok_btn = QPushButton(tr('Close') if from_settings else tr('Continue'))
        self._ok_btn.clicked.connect(self.accept)
        br.addWidget(self._dl_btn)
        br.addWidget(self._cancel_btn)
        br.addStretch(1)
        br.addWidget(self._ok_btn)
        v.addLayout(br)
        self._refresh_ui()
        _centre_on(self, parent)

    def _ui(self, fn):
        self._bridge.call.emit(fn)

    def _refresh_ui(self):
        for key, (st, path_lbl) in self._rows.items():
            p = self._paths.get(key)
            st.setText('✓' if p else '✗')
            st.setStyleSheet(f"color: {'#44cc66' if p else '#cc4444'}; background: transparent;")
            path_lbl.setText(str(p) if p else tr('not found'))
        all_found = all(self._paths.values())
        self._ok_btn.setEnabled(all_found or self._from_settings)
        self._dl_btn.setEnabled(not all_found)

    def _locate_tool(self, key: str):
        info = self._tm._TOOL_INFO[key]
        path, _ = QFileDialog.getOpenFileName(self, f"Locate {info['exes'][0]}", 'C:/',
                                              "Executable (*.exe);;All files (*.*)")
        if path and os.path.isfile(path):
            self._paths[key] = Path(path)
            self._settings[info['setting']] = path
            self._refresh_ui()

    def _start_download(self):
        self._dl_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._cancel.clear()
        threading.Thread(target=self._download_worker, daemon=True).start()

    def _cancel_download(self):
        self._cancel.set()
        self._cancel_btn.setEnabled(False)
        self._prog_label.setText(tr('Download cancelled.'))

    def _set_label(self, text: str):
        self._ui(lambda: self._prog_label.setText(text))

    def _download_worker(self):
        tm = self._tm
        missing = [k for k, p in self._paths.items() if not p]
        n = len(missing)
        for i, key in enumerate(missing):
            if self._cancel.is_set():
                break
            info = tm._TOOL_INFO[key]
            self._set_label(tr(f'[{i+1}/{n}]  Fetching release info for {info["exes"][0]}…'))
            try:
                url = tm._fetch_download_url(info['api'], info.get('asset'))
                if not url:
                    self._set_label(tr(f'Error: no release asset found for {key}.'))
                    continue
                dest = tm.TOOL_DIR / info['subdir']
                self._set_label(tr(f'[{i+1}/{n}]  Downloading {info["exes"][0]}…'))

                def _prog(dl, tot, _i=i):
                    if tot > 0:
                        self._ui(lambda p=int(dl / tot * 100): self._progress.setValue(p))
                    self._ui(lambda k=dl // 1024: self._prog_label.setText(tr(f'[{_i+1}/{n}]  Downloading… {k} KB')))
                tm._download_and_extract(url, dest, progress_cb=_prog)
                found = tm._find_exe_in_dir(dest, info['exes'])
                if found:
                    self._paths[key] = found
                    self._settings[info['setting']] = str(found)
                    self._ui(self._refresh_ui)
                else:
                    self._set_label(tr(f'Warning: {info["exes"][0]} not found after extraction.\n'
                                    f'Please use "Locate…" to point to it manually.'))
            except Exception as exc:
                self._set_label(tr(f'Error downloading {key}: {exc}'))
        if not self._cancel.is_set():
            self._ui(lambda: self._progress.setValue(100))
            ok = all(self._paths.values())
            self._set_label(tr('Done!') if ok else tr('Download complete. Some tools still missing.'))
        self._ui(lambda: self._cancel_btn.setEnabled(False))


def ensure_tools(parent, settings: dict) -> Optional[dict]:
    """Both tool paths, opening the setup dialog if one is missing; None if
    the user closed it without completing the setup."""
    from tool_manager import get_tool_paths
    paths = get_tool_paths(settings)
    if all(paths.values()):
        return paths
    ToolSetupDialog(parent, settings, paths).exec()
    paths = get_tool_paths(settings)
    return paths if all(paths.values()) else None


# ── Savegame import / island switcher ─────────────────────────────────────────

def _fit_rows(lst: QListWidget, n: int, max_rows: int = 12):
    """Size a list to show all its rows (at least 3, scrolling beyond max_rows)."""
    row_h = lst.sizeHintForRow(0) if lst.count() else 24
    lst.setFixedHeight(max(3, min(n, max_rows)) * row_h + 2 * lst.frameWidth() + 6)


def _island_label(isl) -> str:
    bp = sum(1 for b in isl.buildings if b.is_blueprint)
    return tr(f"{isl.island_key}  –  {len(isl.buildings)} buildings") + (tr(f"  ({bp} bp)") if bp else "")


class _IslandListDialog(QDialog):
    def _base(self, title: str, subtitle: str):
        self.setWindowTitle(title)
        self.setModal(True)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 10, 16, 14)
        v.addWidget(label(title, FG_GOLD, ('Segoe UI', 12, 'bold')))
        v.addWidget(label(subtitle, FG_DIM, ('Segoe UI', 9)))
        return v

    def _buttons(self, v, load_text: str, on_load):
        br = QHBoxLayout()
        self._load_btn = QPushButton(load_text)
        self._load_btn.clicked.connect(on_load)
        self._close_btn = QPushButton(tr('Close'))
        self._close_btn.clicked.connect(self.reject)
        br.addWidget(self._load_btn)
        br.addStretch(1)
        br.addWidget(self._close_btn)
        v.addLayout(br)


class IslandSwitcherDialog(_IslandListDialog):
    """Island picker for a savegame that was already parsed."""

    def __init__(self, parent, islands: list, a8s_path: str, on_import=None):
        super().__init__(parent)
        self._islands, self._on_import = islands, on_import
        v = self._base(tr("Switch Savegame Island"), os.path.basename(a8s_path))
        self._list = QListWidget()
        self._list.addItems([_island_label(i) for i in islands])
        self._list.setCurrentRow(0)
        self._list.setMinimumWidth(460)
        _fit_rows(self._list, len(islands))
        self._list.itemDoubleClicked.connect(lambda _i: self._do_load())
        v.addWidget(self._list)
        self._buttons(v, tr('Load to Canvas'), self._do_load)
        _centre_on(self, parent)

    def _do_load(self):
        if not self._islands or self._on_import is None:
            return
        island = self._islands[max(0, self._list.currentRow())]
        self.accept()
        self._on_import(island)


class SavegameImportDialog(_IslandListDialog):
    """Parses the savegame on a background thread, then lists the islands."""

    def __init__(self, parent, a8s_path: str, tool_paths: dict, data_manager, on_import=None, on_parsed=None):
        super().__init__(parent)
        self._a8s, self._tools, self._dm = a8s_path, tool_paths, data_manager
        self._on_import, self._on_parsed = on_import, on_parsed
        self._islands: list = []
        self._bridge = _Bridge()
        v = self._base(tr("Import Savegame"), os.path.basename(a8s_path))
        self._status = label(tr("Starting…"), FG_MAIN, ('Segoe UI', 10))
        self._status.setWordWrap(True)
        self._status.setMinimumWidth(440)
        v.addWidget(self._status)
        self._bar = QProgressBar()
        self._bar.setRange(0, 0)          # busy
        v.addWidget(self._bar)
        self._list = QListWidget()
        self._list.itemDoubleClicked.connect(lambda _i: self._do_import())
        self._list.hide()
        v.addWidget(self._list)
        self._buttons(v, tr('Import to Canvas'), self._do_import)
        self._load_btn.setEnabled(False)
        self._close_btn.setEnabled(False)
        _centre_on(self, parent)
        QTimer.singleShot(200, self._start)

    def _start(self):
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        from savegame_parser import parse_savegame, ParseError
        try:
            islands = parse_savegame(Path(self._a8s), self._tools, self._dm,
                                     progress_cb=lambda m: self._bridge.call.emit(lambda: self._status.setText(m)))
            self._bridge.call.emit(lambda: self._on_success(islands))
        except ParseError as exc:
            self._bridge.call.emit(lambda m=str(exc): self._on_error(m))
        except Exception as exc:
            self._bridge.call.emit(lambda m=f"Unexpected error:\n{exc}": self._on_error(m))

    def _on_success(self, islands: list):
        self._islands = islands
        self._bar.setRange(0, 100)
        self._bar.setValue(100)
        if self._on_parsed:
            self._on_parsed(islands)
        if not islands:
            self._status.setText(tr("No player-owned islands found in this savegame."))
        else:
            self._status.setText(tr(f"Found {len(islands)} island(s). Select one and click 'Import to Canvas'."))
            self._list.addItems([_island_label(i) for i in islands])
            self._list.setCurrentRow(0)
            _fit_rows(self._list, len(islands))
            self._list.show()
            self._load_btn.setEnabled(self._on_import is not None)
        self._close_btn.setEnabled(True)
        _centre_on(self, self.parentWidget())

    def _on_error(self, msg: str):
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._status.setText(tr(f"Error: {msg[:300]}"))
        self._close_btn.setEnabled(True)

    def _do_import(self):
        if not self._islands or self._on_import is None:
            return
        island = self._islands[max(0, self._list.currentRow())]
        self.accept()
        self._on_import(island)

    def reject(self):
        if self._close_btn.isEnabled():     # not closeable while parsing
            super().reject()


class LoadingDialog(QDialog):
    """Small 'Loading island to canvas…' overlay with a phase text."""

    def __init__(self, parent):
        super().__init__(parent, Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
        self.setWindowTitle(tr("Loading Island"))
        self.setModal(True)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 16, 24, 16)
        v.addWidget(label(tr("Loading island to canvas…"), FG_GOLD, ('Segoe UI', 12, 'bold')))
        self._phase = label(tr("Preparing…"), FG_MAIN, ('Segoe UI', 9))
        self._phase.setMinimumWidth(320)
        v.addWidget(self._phase)
        bar = QProgressBar()
        bar.setRange(0, 0)
        v.addWidget(bar)
        _centre_on(self, parent)
        self.show()
        QApplication.processEvents()

    def phase(self, msg: str):
        self._phase.setText(msg)
        QApplication.processEvents()

    def progress(self, i: int, total: int):
        self.phase(tr(f"Placing buildings… {i} / {total}"))

    def reject(self):
        pass                                # not closeable


# ── Stamp export ──────────────────────────────────────────────────────────────

class StampExportDialog(QDialog):
    """Name a selection and write it into the game's stamp folder."""

    _NO_FOLDER = tr("(no folder – top level)")
    _NEW_FOLDER = tr("New folder…")

    def __init__(self, app, pbs: list):
        import stamps
        super().__init__(app)
        self._app, self._pbs = app, pbs
        self.setWindowTitle(tr("Save Selection as Stamp"))
        self.setModal(True)
        dm = app.canvas_widget.dm
        g = QGridLayout(self)
        g.setContentsMargins(16, 12, 16, 12)
        g.setVerticalSpacing(6)
        g.addWidget(label(tr("Save Selection as Stamp"), FG_GOLD, ('Segoe UI', 12, 'bold')), 0, 0, 1, 2)
        lbl = lambda t: label(t, FG_MAIN, ('Segoe UI', 9))
        g.addWidget(lbl(tr("Name")), 1, 0)
        self._name = QLineEdit()
        self._name.setMinimumWidth(280)
        g.addWidget(self._name, 1, 1)
        g.addWidget(lbl(tr("Region")), 2, 0)
        regions = list(stamps.REGION_FOLDERS)
        self._region = QComboBox()
        self._region.addItems(regions)
        cur = app.build_menu._current_region
        self._region.setCurrentText(cur if cur in regions else regions[0])
        g.addWidget(self._region, 2, 1)
        g.addWidget(lbl(tr("Folder")), 3, 0)
        self._folder = QComboBox()
        g.addWidget(self._folder, 3, 1)
        self._new_lbl = lbl(tr("New folder name"))
        self._new_folder = QLineEdit()
        g.addWidget(self._new_lbl, 4, 0)
        g.addWidget(self._new_folder, 4, 1)
        g.addWidget(lbl(tr("Icon")), 5, 0)
        counts: dict = {}
        for pb in pbs:
            bd = dm.get_building(pb.guid)
            if bd and pb.parent_id is None and not pb.nibble and 'Road' not in bd.get_category_english():
                counts[pb.guid] = counts.get(pb.guid, 0) + 1
        ranked = sorted(counts, key=lambda gd: (dm.get_building(gd).get_category_english() == 'Infrastructure Building',
                                                -counts[gd]))
        self._icons = {dm.get_building(gd).get_name(app.language): gd for gd in ranked}
        self._icon = QComboBox()
        self._icon.addItems(list(self._icons))
        g.addWidget(self._icon, 5, 1)
        note = label(tr("Anno 117 rewrites its stamp folder while it runs: close the game\n"
                     "before saving. New stamps show up in game after the next start."), FG_DIM, ('Segoe UI', 8))
        g.addWidget(note, 6, 0, 1, 2)
        br = QHBoxLayout()
        br.addStretch(1)
        save = QPushButton(tr("Save Stamp"))
        save.clicked.connect(self._save)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        br.addWidget(save)
        br.addWidget(cancel)
        g.addLayout(br, 7, 0, 1, 2)
        self._region.currentTextChanged.connect(lambda _t: self._fill_folders())
        self._folder.currentTextChanged.connect(lambda _t: self._toggle_new())
        self._fill_folders()
        save.setDefault(True)
        _centre_on(self, app)

    def _fill_folders(self):
        import stamps
        folders = [it.name for it in self._app.get_stamp_library().get(self._region.currentText(), [])
                   if isinstance(it, stamps.StampFolder)]
        cur = self._folder.currentText()
        self._folder.blockSignals(True)
        self._folder.clear()
        self._folder.addItems([self._NO_FOLDER] + folders + [self._NEW_FOLDER])
        self._folder.setCurrentText(cur if cur in folders + [self._NEW_FOLDER] else self._NO_FOLDER)
        self._folder.blockSignals(False)
        self._toggle_new()

    def _toggle_new(self):
        on = self._folder.currentText() == self._NEW_FOLDER
        self._new_lbl.setVisible(on)
        self._new_folder.setVisible(on)
        if on:
            self._new_folder.setFocus()
        self.adjustSize()

    def _save(self):
        import stamps
        name = self._name.text().strip()
        if not name:
            QMessageBox.warning(self, tr("Save as Stamp"), tr("Please enter a name."))
            return
        folder = self._folder.currentText()
        if folder == self._NEW_FOLDER:
            folder = self._new_folder.text().strip()
            if not folder:
                QMessageBox.warning(self, tr("Save as Stamp"), tr("Please enter a folder name."))
                return
        elif folder == self._NO_FOLDER:
            folder = ''
        cw = self._app.canvas_widget
        dm = cw.dm
        over = []
        for pb in self._pbs:
            fbd = dm.get_building(pb.guid)
            if fbd and fbd.module_limit and pb.parent_id is None:
                area = cw.module_area(pb.instance_id, fbd)
                cut = cw.field_cut_off(pb)
                limit = cw.effective_module_limit(fbd)
                if area > limit + 1e-9:
                    over.append(f"{fbd.get_name(self._app.language)}: {area:g} / {limit}")
                if cut > 1e-9:
                    over.append(tr(f"{fbd.get_name(self._app.language)}: {cut:g} tiles only touch the field at a corner"))
        if over and QMessageBox.question(
                self, "Save as Stamp",
                "The game will drop field tiles of these farms when the stamp is placed "
                "(over the module limit, or not joined to the farm edge to edge):\n\n" + "\n".join(over) +
                "\n\nSave anyway?") != QMessageBox.Yes:
            return
        fdb = self._app._fdb_exe()
        if fdb is None:
            return
        try:
            pipette, auto_icon = stamps.encode_stamp(self._pbs, dm, fdb)
            icon = self._icons.get(self._icon.currentText(), auto_icon)
            path = stamps.save_stamp(self._region.currentText(), name, folder, pipette, icon,
                                     library=self._app.get_stamp_library())
        except Exception as exc:
            QMessageBox.critical(self, tr("Save as Stamp"), tr(f"Could not save the stamp:\n{exc}"))
            return
        self._app.get_stamp_library(reload=True)
        self._app.build_menu.refresh_stamps()
        self.accept()
        QMessageBox.information(self._app, tr("Save as Stamp"), tr(f"Stamp '{name}' saved to\n{path}\n\n"
                                "It appears in game after the next start."))
