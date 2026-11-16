"""
Anno 117 Layout Tool - Villa & Officia, Depot, Public Building, Drainage and Watering Planner dialogs (Qt).

Step 1 chooses the Villa position: the placed Villa, a position picked on the map or
one of the suggestions.  Step 2 calculates the officia around it.  The result stays a
preview on the canvas until it is applied.  The calculations run in a worker thread
(villa_optimizer.py); the dialog stays non-modal so the map can be used meanwhile.
"""
import math
import threading

import numpy as np
from depot_optimizer import plan_depots
from water_optimizer import CHANNEL_CAPACITY, DEFAULT_MIN_PER_PIECE, DEFAULT_MIN_SHARE as DEFAULT_WATER_SHARE
from water_optimizer import grow_channels, plan_basin_channels, plan_cisterns
from pb_optimizer import (DEFAULT_MIN_SHARE, GridSpec, best_offset, building_anchor, cell_polygon, cells_for_tiles,
                          evaluate, plan_public)
from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from config import FG_DIM, FG_GOLD, FG_MAIN
from canvas_widget import (AEG_AQUEDUCT as AQUEDUCT_GUID, AEG_CISTERN as CISTERN_GUID,
                           DRAINAGE_CHANNEL as DRAINAGE_GUID, NORIA as NORIA_GUID, WATER_CHANNEL as CHANNEL_GUID)
from qt_widgets import GoldCheckBox, label
from villa_optimizer import (COVERAGE_ROWS, DEFAULT_MIN_COVER, VILLA_RADIUS, Suggestion, coverage_stats,
                             plan_circles, plan_officia, slots_covered, slots_in_range, suggest_villas)

_LAND_PER_SECOND = 4000   # budgets scale with the island's land tiles
_ROW_HEIGHT = 24


def _budget(land_tiles: int, least: float, most: float) -> float:
    return max(least, min(most, land_tiles / _LAND_PER_SECOND))

_COLUMNS = ["Villa position", "Tile", "Total covered", "Officia"]


class _Signals(QObject):
    progress = Signal(int, object, float)
    suggestions = Signal(int, object)
    plan = Signal(int, object)


class VillaPlannerDialog(QDialog):
    def __init__(self, parent, canvas):
        super().__init__(parent)
        self.cw = canvas
        self.setWindowTitle("Villa & Officia Planner")
        self.setModal(False)
        self.setMinimumWidth(1120)
        self._rows: list = []           # Suggestion per table row
        self._model = None
        self._job = 0                   # results of older jobs are ignored
        self._cancel = threading.Event()
        self._plan = None               # final layout for the selected row
        self._signals = _Signals()
        self._signals.progress.connect(self._on_progress)
        self._signals.suggestions.connect(self._on_suggestions)
        self._signals.plan.connect(self._on_plan)

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)
        v.addWidget(label("Villa & Officia Planner", FG_GOLD, ('Segoe UI', 12, 'bold')))
        region_extra = {'celtic': 'marsh', 'egypt': 'riverbank'}.get(self.cw._island_name.split('_')[0].lower())
        v.addWidget(label(f"Island: {self.cw._island_name}", FG_DIM, ('Segoe UI', 9)))

        v.addWidget(label("1. Choose the position of the island's Villa", FG_MAIN, ('Segoe UI', 10, 'bold')))
        # whole plan (Villa alone) per column
        self._stats = COVERAGE_ROWS.get(self.cw._island_name.split('_')[0].lower(), COVERAGE_ROWS['roman'])
        columns = _COLUMNS + [title for title, _key in self._stats]
        v.addWidget(label("Coverage columns show the whole plan, with the Villa alone in brackets.",
                          FG_DIM, ('Segoe UI', 9)))
        self._table = QTableWidget(0, len(columns))
        self._table.setHorizontalHeaderLabels(columns)
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self._table.itemSelectionChanged.connect(self._on_row_selected)
        v.addWidget(self._table)

        row = QHBoxLayout()
        self._pick_btn = QPushButton("Pick Position on Map…")
        self._pick_btn.clicked.connect(self._pick_position)
        row.addWidget(self._pick_btn)
        self._keep_villa = GoldCheckBox("Keep placed Villa", color=FG_MAIN)
        self._keep_villa.setToolTip("Plan the officia around the Villa already on the map, "
                                    "without suggestions for other positions.")
        self._keep_villa.setChecked(True)
        self._keep_villa.toggled.connect(lambda _on: self._recalculate())
        row.addWidget(self._keep_villa)
        self._keep_officia = GoldCheckBox("Keep officia already placed", color=FG_MAIN)
        self._keep_officia.setChecked(True)
        self._keep_officia.toggled.connect(lambda _on: self._recalculate())
        row.addWidget(self._keep_officia)
        self._diagonal = GoldCheckBox("45° grid", color=FG_MAIN)
        self._diagonal.toggled.connect(lambda _on: self._recalculate())
        row.addWidget(self._diagonal)
        self._objective = None
        if region_extra:
            row.addWidget(label("Cover:", FG_MAIN, ('Segoe UI', 9)))
            self._objective = QComboBox()
            self._objective.addItem("All land tiles", 'land')
            self._objective.addItem(f"{region_extra.capitalize()} tiles", region_extra)
            self._objective.currentIndexChanged.connect(lambda _i: self._recalculate())
            row.addWidget(self._objective)
        row.addStretch(1)
        row.addWidget(label("Skip officia covering fewer than", FG_MAIN, ('Segoe UI', 9)))
        self._min_cover = QSpinBox()
        self._min_cover.setRange(1, 1500)
        self._min_cover.setValue(DEFAULT_MIN_COVER)
        row.addWidget(self._min_cover)
        row.addWidget(label("tiles", FG_MAIN, ('Segoe UI', 9)))
        v.addLayout(row)

        v.addWidget(label("2. Calculate the officia around it", FG_MAIN, ('Segoe UI', 10, 'bold')))
        row = QHBoxLayout()
        self._plan_btn = QPushButton("Calculate Officia")
        self._plan_btn.setEnabled(False)
        self._plan_btn.clicked.connect(self._calculate_plan)
        row.addWidget(self._plan_btn)
        self._result = label("", FG_MAIN, ('Segoe UI', 9))
        self._result.setWordWrap(True)
        row.addWidget(self._result, 1)
        v.addLayout(row)

        self._status = QLabel("")
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        v.addWidget(self._status)
        v.addWidget(self._bar)

        row = QHBoxLayout()
        row.addStretch(1)
        self._apply_btn = QPushButton("Apply to Layout")
        self._apply_btn.setEnabled(False)
        self._apply_btn.clicked.connect(self._apply)
        row.addWidget(self._apply_btn)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        v.addLayout(row)

        self._land_total = 0
        self._recalculate()

    # ── Model and suggestions ─────────────────────────────────────────────────

    def _placed_villa(self):
        villas, _officia = self.cw.planner_buildings()
        return villas[0] if villas else None

    def _build_model(self, keep_villa: bool):
        return self.cw.build_island_model(keep_villa=keep_villa, keep_officia=self._keep_officia.isChecked(),
                                          diagonal=self._diagonal.isChecked(), objective=self._objective_key())

    def _objective_key(self) -> str:
        return self._objective.currentData() if self._objective else 'land'

    def _recalculate(self):
        """(Re)start the suggestions for the current options."""
        self._cancel.set()
        self._cancel = threading.Event()
        self._job += 1
        job, cancel = self._job, self._cancel
        self._model = self._build_model(keep_villa=False)
        self._land_total = int(self._model.target.sum())
        self._rows = []
        self._plan = None
        self._apply_btn.setEnabled(False)
        self._result.setText("")
        self.cw.set_plan_preview(None)

        placed = self._placed_villa()
        self._keep_villa.setEnabled(placed is not None)
        keep_villa = placed is not None and self._keep_villa.isChecked()
        self._pick_btn.setEnabled(not keep_villa)
        if placed is not None:
            self._rows.append(self._manual_row("Placed Villa", placed.grid_x, placed.grid_y, placed.rotation))
        self._fill_table()
        if keep_villa:
            # The placed Villa is the base: no suggestions to wait for.
            self._table.selectRow(0)
            self._on_row_selected()
            self._status.setText("The placed Villa is the base. Calculate the officia around it.")
            self._bar.setValue(100)
            return

        model = self._model
        min_cover = self._min_cover.value()
        objective = self._objective_key()
        coverage_label = "Best total coverage" if objective == 'land' else f"Best {objective} coverage"

        def work():
            found = suggest_villas(
                model, _budget(self._land_total, 6.0, 16.0), min_cover,
                progress=lambda msg, frac: self._signals.progress.emit(job, msg, frac),
                stop=cancel.is_set, coverage_label=coverage_label)
            self._signals.suggestions.emit(job, found)
        threading.Thread(target=work, daemon=True).start()

    def _manual_row(self, title, gx, gy, rotation) -> Suggestion:
        bd = self.cw.dm.get_building(self.cw.planner_guids()[0])
        cx, cy = self.cw._building_center(bd, gx, gy, rotation)
        model = self._model
        counts = slots_in_range(model, cx, cy)
        ys, xs = np.ogrid[:model.h, :model.w]
        disc = (xs + 0.5 - cx) ** 2 + (ys + 0.5 - cy) ** 2 <= VILLA_RADIUS * VILLA_RADIUS
        return Suggestion('manual', title, gx, gy, rotation, cx, cy, {
            'land': int((model.land & disc).sum()), 'coast': int(((model.coast | model.harbour) & disc).sum()),
            'marsh': int((model.marsh & disc).sum()), 'riverbank': int((model.riverbank & disc).sum()),
            'mountain': counts['M'], 'river': counts['R'],
        })

    def _on_progress(self, job, msg, frac):
        if job == self._job:
            self._status.setText(msg)
            self._bar.setValue(int(frac * 100))

    def _on_suggestions(self, job, found):
        if job != self._job:
            return
        self._rows = [r for r in self._rows if r.key == 'manual'] + list(found)
        self._fill_table()
        self._status.setText("Choose a row, or pick a position on the map." if self._rows
                             else "No free spot for a Villa on this island.")
        self._bar.setValue(100)

    def _fill_table(self):
        selected = self._selected_row_object()
        self._table.blockSignals(True)
        self._table.setRowCount(len(self._rows))
        for r, s in enumerate(self._rows):
            self._set_cell(r, 0, s.label)
            self._set_cell(r, 1, f"{s.cx:.1f}, {s.cy:.1f}")
            if s.plan is not None:
                self._set_cell(r, 2, self._coverage_text(s.plan.total))
                self._set_cell(r, 3, str(len(s.plan.officia)))
            else:
                self._set_cell(r, 2, "–")
                self._set_cell(r, 3, "–")
            whole, villa = self._plan_stats(s, s.plan)
            for col, (_title, key) in enumerate(self._stats, len(_COLUMNS)):
                self._set_cell(r, col, f"{whole[key]} ({villa[key]})")
            if s is selected:
                self._table.selectRow(r)
        self._table.blockSignals(False)
        self._table.setFixedHeight(self._table.horizontalHeader().sizeHint().height() + 4
                                   + _ROW_HEIGHT * max(4, len(self._rows)))

    def _plan_stats(self, s: Suggestion, plan) -> tuple:
        """Coverage of the whole plan and of its Villa alone."""
        officia = plan.officia if plan else []
        return (coverage_stats(self._model, plan_circles(self._model, s.cx, s.cy, officia)),
                coverage_stats(self._model, [(s.cx, s.cy, VILLA_RADIUS)]))

    def _set_cell(self, row, col, text):
        item = QTableWidgetItem(text)
        if col:
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._table.setItem(row, col, item)

    def _coverage_text(self, total) -> str:
        pct = 100 * total / self._land_total if self._land_total else 0
        return f"{total} ({pct:.0f}%)"

    def _selected_row_object(self):
        rows = self._table.selectionModel().selectedRows() if self._table.selectionModel() else []
        return self._rows[rows[0].row()] if rows and rows[0].row() < len(self._rows) else None

    # ── Villa position ────────────────────────────────────────────────────────

    def _on_row_selected(self):
        s = self._selected_row_object()
        self._plan = None
        self._apply_btn.setEnabled(False)
        self._plan_btn.setEnabled(s is not None)
        self._result.setText("")
        if s is None:
            self.cw.set_plan_preview(None)
            return
        officia = s.plan.officia if s.plan else []
        self.cw.set_plan_preview({'villa': (s.gx, s.gy, s.rotation),
                                  'officia': [o[:3] for o in officia]})

    def _pick_position(self):
        """Hide the dialog while the user picks a position or a placed Villa on the map."""
        self.cw.set_plan_preview(None)
        self.hide()
        self.cw.start_villa_pick(self._on_picked, self._on_pick_cancelled)

    def _reshow(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_pick_cancelled(self):
        self._reshow()
        self._status.setText("No position picked.")
        self._on_row_selected()     # back to the preview of the selected row

    def _on_picked(self, gx, gy, rotation):
        self._reshow()
        placed = next((i for i, r in enumerate(self._rows) if r.label == "Placed Villa"
                       and (r.gx, r.gy, r.rotation % 360) == (gx, gy, rotation % 360)), None)
        if placed is not None:
            # The placed Villa was clicked: it is the base, as it stands.
            self._table.selectRow(placed)
            self._on_row_selected()
            self._status.setText("The placed Villa is the base. Calculate the officia around it.")
            return
        bd = self.cw.dm.get_building(self.cw.planner_guids()[0])
        cx, cy = self.cw._building_center(bd, gx, gy, rotation)
        refusal = None
        if any(math.hypot(cx - ox, cy - oy) < VILLA_RADIUS + r for ox, oy, r in self._model.kept):
            refusal = "That Villa's circle would overlap an officium that stays."
        elif not self.cw.planner_villa_fits(self._model, gx, gy, rotation):
            refusal = "A Villa can't stand there: too close to the coast, or on a slot, marsh or riverbank."
        if refusal:
            self._on_row_selected()     # back to the preview of the selected row
            self._status.setText(refusal)
            return
        self._rows = [r for r in self._rows if r.label != "Picked position"]
        row = self._manual_row("Picked position", gx, gy, rotation)
        self._rows.insert(0, row)
        self._fill_table()
        self._table.selectRow(0)
        self._on_row_selected()     # row 0 may have been selected already: no signal then
        self._status.setText("Calculate the officia around the picked position.")

    # ── Officia ───────────────────────────────────────────────────────────────

    def _calculate_plan(self):
        s = self._selected_row_object()
        if s is None:
            return
        self._cancel.set()
        self._cancel = threading.Event()
        self._job += 1
        job, cancel = self._job, self._cancel
        model = self._model
        min_cover = self._min_cover.value()
        self._plan_btn.setEnabled(False)
        self._apply_btn.setEnabled(False)
        self._status.setText("Calculating the officia… (again continues improving this layout)")
        self._bar.setRange(0, 0)

        def work():
            plan = plan_officia(model, s.cx, s.cy, _budget(self._land_total, 4.0, 15.0), min_cover,
                                seed=job, stop=cancel.is_set, start=s.plan, slot_kind=s.slot_kind)
            self._signals.plan.emit(job, (s, plan))
        threading.Thread(target=work, daemon=True).start()

    def _on_plan(self, job, result):
        if job != self._job:
            return
        s, plan = result
        self._bar.setRange(0, 100)
        self._bar.setValue(100)
        self._status.setText("Preview on the map. Apply to build it, or calculate again to keep improving it.")
        self._plan_btn.setEnabled(True)
        s.plan = plan
        self._plan = (s, plan)
        self._apply_btn.setEnabled(True)
        kept = f", kept officia {plan.kept_cover}" if plan.kept_cover else ""
        on_marsh = self.cw.planner_officia_on_marsh(plan.officia)
        slots = ""
        if s.slot_kind:
            name = {'M': 'mountain', 'R': 'river'}[s.slot_kind]
            slots = f"{slots_covered(self._model, s.slot_kind, s.cx, s.cy, plan)} {name} slots reached. "
        self._result.setText(
            f"{len(plan.officia)} new officia. {slots}Covered: {self._coverage_text(plan.total)} of "
            f"{self._land_total} {self._objective_key()} tiles "
            f"(Villa {plan.villa_cover}, new officia {plan.officia_cover}{kept})."
            + (f" {on_marsh} officia stand on marsh: drain it with canals first." if on_marsh else ""))
        self._fill_table()
        self.cw.set_plan_preview({'villa': (s.gx, s.gy, s.rotation),
                                  'officia': [o[:3] for o in plan.officia]})

    def _apply(self):
        if not self._plan:
            return
        s, plan = self._plan
        villas, officia = self.cw.planner_buildings()
        # A Villa that doesn't move stays the same building, with its items and effects.
        stays = any((p.grid_x, p.grid_y, p.rotation % 360) == (s.gx, s.gy, s.rotation % 360) for p in villas)
        replace = {p.instance_id for p in villas} if not stays else set()
        if not self._keep_officia.isChecked():
            replace |= {p.instance_id for p in officia}
        placed, refused = self.cw.apply_villa_plan(None if stays else (s.gx, s.gy, s.rotation),
                                                   [o[:3] for o in plan.officia], replace)
        self._plan = None
        self._apply_btn.setEnabled(False)
        if refused:
            QMessageBox.information(self, "Villa & Officia Planner",
                                    f"{refused} position(s) were refused by the placement rules.")
        self._recalculate()
        self._result.setText(f"Placed {placed} buildings."
                             + (f" {refused} refused by the placement rules." if refused else ""))

    def closeEvent(self, ev):
        self._cancel.set()
        self._job += 1
        self.cw.set_plan_preview(None)
        super().closeEvent(ev)


class _DepotSignals(QObject):
    progress = Signal(int, object, float)
    done = Signal(int, object)


class DepotPlannerDialog(QDialog):
    """Packs as many Depots as possible into each harbour area of the island."""

    def __init__(self, parent, canvas):
        super().__init__(parent)
        self.cw = canvas
        self.setWindowTitle("Depot Planner")
        self.setModal(False)
        self.setMinimumWidth(920)
        self._areas: list = []
        self._job = 0
        self._cancel = threading.Event()
        self._signals = _DepotSignals()
        self._signals.progress.connect(self._on_progress)
        self._signals.done.connect(self._on_done)

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)
        v.addWidget(label("Depot Planner", FG_GOLD, ('Segoe UI', 12, 'bold')))
        v.addWidget(label(f"Island: {self.cw._island_name}", FG_DIM, ('Segoe UI', 9)))
        v.addWidget(label("As many Depots as fit into each harbour area. Buildings on the map stay; Quays may lie under Depots.",
                          FG_DIM, ('Segoe UI', 9)))
        self._table = QTableWidget(0, 7)
        self._table.setHorizontalHeaderLabels(["Harbour area", "Centre", "Harbour tiles", "Existing Depots", "New Piers",
                                               "New Depots", "Most Depots possible"])
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)
        self._table.setSelectionMode(QAbstractItemView.NoSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        v.addWidget(self._table)
        row = QHBoxLayout()
        row.addWidget(label("Layout:", FG_MAIN, ('Segoe UI', 9)))
        self._layout = QComboBox()
        self._layout.addItem("Depots only", False)
        self._layout.addItem("Trading Piers at the sea, Depots behind", True)
        self._layout.currentIndexChanged.connect(lambda _i: self._calculate(fresh=True))
        row.addWidget(self._layout)
        self._use_coast = GoldCheckBox("Also use coast tiles", color=FG_MAIN)
        self._use_coast.setChecked(True)
        self._use_coast.toggled.connect(lambda _on: self._calculate(fresh=True))
        row.addWidget(self._use_coast)
        row.addStretch(1)
        self._again = QPushButton("Calculate Again")
        self._again.setToolTip("Keeps searching from the current result.")
        self._again.clicked.connect(lambda: self._calculate(fresh=False))
        row.addWidget(self._again)
        v.addLayout(row)
        self._result = label("", FG_MAIN, ('Segoe UI', 9))
        self._result.setWordWrap(True)
        v.addWidget(self._result)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        v.addWidget(self._bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self._apply_btn = QPushButton("Apply to Layout")
        self._apply_btn.setEnabled(False)
        self._apply_btn.clicked.connect(self._apply)
        row.addWidget(self._apply_btn)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        v.addLayout(row)
        self._calculate(fresh=True)

    def _calculate(self, fresh: bool):
        self._cancel.set()
        self._cancel = threading.Event()
        self._job += 1
        job, cancel = self._job, self._cancel
        if not self.cw.depot_planner_available():     # the island changed while this was open
            self._areas = []
            self._table.setRowCount(0)
            self._apply_btn.setEnabled(False)
            self.cw.set_plan_preview(None)
            self._result.setText("The Depot Planner isn't available on this island.")
            return
        start = {a.index: (a.depots, a.piers) for a in self._areas} if not fresh else None
        with_piers = self._layout.currentData()
        self._table.setColumnHidden(4, not with_piers)
        needs_coast = self.cw.piers_need_coast()
        areas = self.cw.build_harbour_areas(self._use_coast.isChecked())
        self._areas = []
        self._apply_btn.setEnabled(False)
        self._again.setEnabled(False)
        self.cw.set_plan_preview(None)
        self._result.setText("Calculating…")
        room = sum(int(a.free.sum()) for a in areas)
        budget = _budget(room, 3.0, 12.0)

        def work():
            plan_depots(areas, budget, seed=job, stop=cancel.is_set, start=start,
                        piers=with_piers, piers_need_coast=needs_coast,
                        progress=lambda msg, frac: self._signals.progress.emit(job, msg, frac))
            self._signals.done.emit(job, areas)
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, job, msg, frac):
        if job == self._job:
            self._result.setText(msg)
            self._bar.setValue(int(frac * 100))

    def _on_done(self, job, areas):
        if job != self._job:
            return
        self._areas = areas
        self._bar.setValue(100)
        self._again.setEnabled(True)
        self._table.setRowCount(len(areas))
        for r, a in enumerate(areas):
            cells = [f"Area {a.index}", f"{a.centre[0]:.0f}, {a.centre[1]:.0f}", str(a.tiles), str(a.existing),
                     str(len(a.piers)), str(len(a.depots)), str(a.limit)]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self._table.setItem(r, c, item)
        self._table.setFixedHeight(self._table.horizontalHeader().sizeHint().height() + 4
                                   + _ROW_HEIGHT * max(2, min(8, len(areas))))
        depots = [d for a in areas for d in a.depots]
        piers = [p for a in areas for p in a.piers]
        existing = sum(a.existing for a in areas)
        text = (f"{len(depots)} new Depots, {existing + len(depots)} in total. The game needs a Depot Permit for each."
                if areas else "This island has no harbour areas.")
        if self._layout.currentData() and areas:
            text = f"{len(piers)} Trading Piers. " + text
            if not piers and self.cw.piers_need_coast():
                text += " On Aegyptus a pier must touch the coast, and no spot here also touches the sea."
        cut_off = self.cw.depot_plan_cuts_off(depots, piers)
        if cut_off:
            text += f" Warning: this cuts {cut_off} harbour building(s) off from the open sea."
        self._result.setText(text)
        self._apply_btn.setEnabled(bool(depots or piers))
        self.cw.set_plan_preview({'villa': None, 'depots': depots, 'piers': piers})

    def _apply(self):
        depots = [d for a in self._areas for d in a.depots]
        piers = [p for a in self._areas for p in a.piers]
        placed, refused = self.cw.apply_depot_plan(depots, piers)
        self._calculate(fresh=True)
        self._result.setText(f"Placed {placed} buildings." + (f" {refused} refused by the placement rules." if refused else ""))

    def closeEvent(self, ev):
        self._cancel.set()
        self._job += 1
        self.cw.set_plan_preview(None)
        super().closeEvent(ev)


class _PublicSignals(QObject):
    progress = Signal(int, object, float)
    done = Signal(int, object)


class PublicPlannerDialog(QDialog):
    """Places public buildings on a helper street grid to reach as much housing as
    possible with as few buildings as possible (pb_optimizer.py)."""

    def __init__(self, parent, canvas):
        super().__init__(parent)
        self.cw = canvas
        self.setWindowTitle("Public Building Planner")
        self.setModal(False)
        self.setMinimumWidth(900)
        self._job = 0
        self._cancel = threading.Event()
        self._model = None
        self._spec = None
        self._plan = None
        self._signals = _PublicSignals()
        self._signals.progress.connect(self._on_progress)
        self._signals.done.connect(self._on_done)
        lang = getattr(self.cw.app, 'language', 'english')

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)
        v.addWidget(label("Public Building Planner", FG_GOLD, ('Segoe UI', 12, 'bold')))
        v.addWidget(label(f"Island: {self.cw._island_name}", FG_DIM, ('Segoe UI', 9)))
        intro = label("Public buildings reach houses along the streets. The planner lays helper streets around "
                      "empty house blocks on the free land and places the building on them, to reach as many "
                      "block tiles as possible with as few buildings as possible. Only the buildings are applied, "
                      "not the helper streets. Plan the buildings with the longest street range first: what you "
                      "apply blocks the next plan.", FG_DIM, ('Segoe UI', 9))
        intro.setWordWrap(True)
        v.addWidget(intro)

        v.addWidget(label("1. Helper streets", FG_MAIN, ('Segoe UI', 10, 'bold')))
        row = QHBoxLayout()
        saved = getattr(self.cw, '_public_grid', {}).get(self.cw._island_name)
        row.addWidget(label("House blocks:", FG_MAIN, ('Segoe UI', 9)))
        self._block_w = self._spin(row, 1, 60, saved[0] if saved else 6)
        row.addWidget(label("×", FG_MAIN, ('Segoe UI', 9)))
        self._block_l = self._spin(row, 1, 60, saved[1] if saved else 9)
        row.addWidget(label("tiles", FG_MAIN, ('Segoe UI', 9)))
        row.addSpacing(16)
        row.addWidget(label("Offset:", FG_MAIN, ('Segoe UI', 9)))
        self._ox = self._spin(row, 0, 60, saved[2] if saved else 0)
        self._oy = self._spin(row, 0, 60, saved[3] if saved else 0)
        align = QPushButton("Auto Align")
        align.setToolTip("Moves the grid so that the most complete blocks fit on the free land.")
        align.clicked.connect(lambda: self._grid_changed(align=True))
        row.addWidget(align)
        row.addSpacing(16)
        row.addWidget(label("Streets:", FG_MAIN, ('Segoe UI', 9)))
        self._paved = QComboBox()
        self._paved.addItem("Dirt", False)
        self._paved.addItem("Paved (1.5× reach)", True)
        if saved and saved[4]:
            self._paved.setCurrentIndex(1)
        self._paved.currentIndexChanged.connect(lambda _i: self._grid_changed())
        row.addWidget(self._paved)
        row.addSpacing(16)
        self._diagonal = GoldCheckBox("45° grid", color=FG_MAIN)
        self._diagonal.setToolTip("Plans streets, blocks and buildings on the 45° grid.")
        self._diagonal.setChecked(bool(saved and len(saved) > 5 and saved[5]))
        self._diagonal.toggled.connect(lambda _on: self._grid_changed(align=True))
        row.addWidget(self._diagonal)
        row.addStretch(1)
        v.addLayout(row)
        for spin in (self._block_w, self._block_l):
            spin.valueChanged.connect(lambda _v: self._grid_changed(align=True))
        for spin in (self._ox, self._oy):
            spin.valueChanged.connect(lambda _v: self._grid_changed())

        v.addWidget(label("2. Public building", FG_MAIN, ('Segoe UI', 10, 'bold')))
        row = QHBoxLayout()
        row.addWidget(label("Building:", FG_MAIN, ('Segoe UI', 9)))
        self._building = QComboBox()
        for guid, rng in self.cw.public_planner_buildings():
            self._building.addItem(f"{self.cw.dm.get_building_name(guid, lang)}  (street range {rng:g})", (guid, rng))
        self._building.currentIndexChanged.connect(lambda _i: self._building_changed())
        row.addWidget(self._building)
        row.addWidget(label("Street range:", FG_MAIN, ('Segoe UI', 9)))
        self._range = QSpinBox()
        self._range.setRange(1, 999)
        self._range.setToolTip("The building's street range. Raise it for range upgrades and items.")
        self._range.valueChanged.connect(lambda _v: self._grid_changed())
        row.addWidget(self._range)
        row.addStretch(1)
        row.addWidget(label("Each building must add at least", FG_MAIN, ('Segoe UI', 9)))
        self._min_share = self._spin(row, 1, 100, DEFAULT_MIN_SHARE)
        self._min_share.setSuffix(" %")
        self._min_share.setToolTip("…of what one building reaches on open ground. Higher: fewer buildings, "
                                   "hard-to-reach corners are given up. Lower: more buildings reach the last tiles.")
        row.addWidget(label("of a full reach", FG_MAIN, ('Segoe UI', 9)))
        v.addLayout(row)

        row = QHBoxLayout()
        self._calc_btn = QPushButton("Calculate")
        self._calc_btn.clicked.connect(lambda: self._calculate(fresh=True))
        row.addWidget(self._calc_btn)
        self._again_btn = QPushButton("Calculate Again")
        self._again_btn.setToolTip("Keeps improving the current result.")
        self._again_btn.setEnabled(False)
        self._again_btn.clicked.connect(lambda: self._calculate(fresh=False))
        row.addWidget(self._again_btn)
        self._result = label("", FG_MAIN, ('Segoe UI', 9))
        self._result.setWordWrap(True)
        row.addWidget(self._result, 1)
        v.addLayout(row)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["Building", "Position", "Tiles only it reaches", "Of a full reach"])
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)
        self._table.setSelectionMode(QAbstractItemView.NoSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self._table.setFixedHeight(self._table.horizontalHeader().sizeHint().height() + 4 + _ROW_HEIGHT * 6)
        v.addWidget(self._table)
        v.addWidget(label("Map preview: green = housing reached, red = not reached, brown = helper streets.",
                          FG_DIM, ('Segoe UI', 9)))
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        v.addWidget(self._bar)

        row = QHBoxLayout()
        row.addStretch(1)
        self._apply_btn = QPushButton("Apply to Layout")
        self._apply_btn.setEnabled(False)
        self._apply_btn.clicked.connect(self._apply)
        row.addWidget(self._apply_btn)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        v.addLayout(row)

        if self._building.count() == 0:
            self._calc_btn.setEnabled(False)
            self._result.setText("This region has no public buildings that reach by street range.")
            return
        self._building_changed(align=not saved)

    @staticmethod
    def _spin(row, low, high, value) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        row.addWidget(spin)
        return spin

    # ── Grid and preview ──────────────────────────────────────────────────────

    def _guid(self):
        data = self._building.currentData()
        return data[0] if data else None

    def _name(self) -> str:
        return self._building.currentText().split('  (')[0]

    def _building_changed(self, align=False):
        data = self._building.currentData()
        if not data:
            return
        self._range.blockSignals(True)
        self._range.setValue(int(math.ceil(data[1])))
        self._range.blockSignals(False)
        self._grid_changed(align=align)

    def _block_cells(self) -> tuple:
        """The house block size in planner cells (45° cells are smaller than tiles)."""
        diagonal = self._diagonal.isChecked()
        return (cells_for_tiles(self._block_w.value(), diagonal), cells_for_tiles(self._block_l.value(), diagonal))

    def _current_spec(self) -> GridSpec:
        bw, bl = self._block_cells()
        width = self._model.street_width
        return GridSpec(bw, bl, self._ox.value() % (bw + width), self._oy.value() % (bl + width),
                        bool(self._paved.currentData()))

    def _tiles(self, cells) -> str:
        """A cell count in map tiles (a 45° cell is half a tile)."""
        return f"{cells / 2:.0f}" if self._model is not None and self._model.diagonal else str(cells)

    def _grid_changed(self, align=False):
        """New options: stop a running calculation and show the grid with what the
        buildings already on the map reach."""
        self._cancel.set()
        self._job += 1
        guid = self._guid()
        if guid is None or self.cw.planner_guids() is None:
            return
        self._model = self.cw.build_street_model(guid, self._range.value(), self._diagonal.isChecked())
        if align:
            ox, oy = best_offset(self._model, *self._block_cells())
            for spin, val in ((self._ox, ox), (self._oy, oy)):
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
        self._spec = self._current_spec()
        self._remember_grid()
        self._plan = None
        self._apply_btn.setEnabled(False)
        self._again_btn.setEnabled(False)
        self._calc_btn.setEnabled(True)
        self._bar.setValue(0)
        self._table.setRowCount(0)
        base = evaluate(self._model, self._spec, [])
        self._show(base, guid)
        existing = len(self._model.sources)
        self._result.setText(
            (f"The {existing} placed already reach {self._pct(base.covered, base.total)} of the housing. "
             if existing else f"{self._tiles(base.total)} housing tiles along the helper streets. ")
            + "Press Calculate.")

    def _remember_grid(self):
        """The grid stays the same for the next building, also after closing the dialog."""
        grids = getattr(self.cw, '_public_grid', None)
        if grids is None:
            grids = self.cw._public_grid = {}
        s = self._spec
        grids[self.cw._island_name] = (self._block_w.value(), self._block_l.value(), s.ox, s.oy, s.paved,
                                       self._model.diagonal)

    def _pct(self, part, total) -> str:
        return f"{self._tiles(part)} of {self._tiles(total)} tiles ({100 * part / total:.0f}%)" if total else "0 tiles"

    def _show(self, plan, guid):
        model = self._model

        def polys(mask):
            return [cell_polygon(model, *r) for r in self.cw._mask_rects(mask)]
        self.cw.set_plan_preview({
            'villa': None,
            'streets': polys(plan.streets),
            'covered': polys(plan.covered_mask),
            'uncovered': polys(plan.housing_mask & ~plan.covered_mask),
            'public_guid': guid,
            'public': [(*building_anchor(model, i, j, fw, fh), rot) for rot, i, j, fw, fh in plan.buildings],
        })

    # ── Calculation ───────────────────────────────────────────────────────────

    def _calculate(self, fresh: bool):
        guid = self._guid()
        if guid is None or self._model is None:
            return
        self._cancel.set()
        self._cancel = threading.Event()
        self._job += 1
        job, cancel = self._job, self._cancel
        model, spec = self._model, self._spec
        start = self._plan.buildings if (self._plan and not fresh) else None
        min_share = self._min_share.value()
        housing = int(model.house_ok.sum()) // (2 if model.diagonal else 1)
        budget = _budget(housing, 4.0, 15.0) * (1.5 if model.diagonal else 1.0)
        self._calc_btn.setEnabled(False)
        self._again_btn.setEnabled(False)
        self._apply_btn.setEnabled(False)

        def work():
            plan = plan_public(model, spec, budget, min_share, seed=job, stop=cancel.is_set, start=start,
                               progress=lambda msg, frac: self._signals.progress.emit(job, msg, frac))
            self._signals.done.emit(job, (guid, plan))
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, job, msg, frac):
        if job == self._job:
            self._result.setText(msg)
            self._bar.setValue(int(frac * 100))

    def _on_done(self, job, result):
        if job != self._job:
            return
        guid, plan = result
        self._plan = plan
        self._bar.setValue(100)
        self._calc_btn.setEnabled(True)
        self._again_btn.setEnabled(bool(plan.buildings))
        self._apply_btn.setEnabled(bool(plan.buildings))
        name = self._name()
        self._table.setRowCount(len(plan.buildings))
        order = sorted(range(len(plan.buildings)), key=lambda i: -plan.gains[i])
        for r, i in enumerate(order):
            rot, ci, cj, fw, fh = plan.buildings[i]
            gx, gy = building_anchor(self._model, ci, cj, fw, fh)
            turned = rot not in (0, 45)
            share = f"{100 * plan.gains[i] / plan.full:.0f}%" if plan.full else "–"
            for c, text in enumerate((f"{name} {r + 1}", f"{gx:g}, {gy:g}" + (" (rotated)" if turned else ""),
                                      self._tiles(plan.gains[i]), share)):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self._table.setItem(r, c, item)
        existing = f" ({self._tiles(plan.existing)} by the ones already placed)" if self._model.sources else ""
        if plan.buildings:
            self._result.setText(f"{len(plan.buildings)} new: together they reach "
                                 f"{self._pct(plan.covered, plan.total)} of the housing{existing}. "
                                 "Preview on the map; apply it, or calculate again to keep improving it.")
        else:
            self._result.setText(f"No new {name} adds {self._min_share.value()}% of a full reach "
                                 f"({self._pct(plan.covered, plan.total)} reached{existing}).")
        self._show(plan, guid)

    def _apply(self):
        if not self._plan or not self._plan.buildings:
            return
        placed, refused = self.cw.apply_public_plan(self._guid(), self._model, self._plan.buildings)
        self._plan = None
        if refused:
            QMessageBox.information(self, "Public Building Planner",
                                    f"{refused} position(s) were refused by the placement rules.")
        # The next building in the list (shorter range) is planned around the ones just placed.
        nxt = self._building.currentIndex() + 1
        if nxt < self._building.count():
            self._building.setCurrentIndex(nxt)     # rebuilds the model through _building_changed
        else:
            self._grid_changed()
        self._result.setText(f"Placed {placed} buildings."
                             + (f" {refused} refused by the placement rules." if refused else "")
                             + (f" Next in the list: {self._name()}." if nxt < self._building.count() else ""))

    def closeEvent(self, ev):
        self._cancel.set()
        self._job += 1
        self.cw.set_plan_preview(None)
        super().closeEvent(ev)


def _log_error(exc) -> str:
    """Write the traceback to planner_errors.log in the settings folder (the exe has no
    console) and return a short text for the dialog."""
    import traceback
    text = f"{type(exc).__name__}: {exc}"
    try:
        import os
        from ui_common import SETTINGS_DIR
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        path = os.path.join(SETTINGS_DIR, 'planner_errors.log')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(''.join(traceback.format_exception(type(exc), exc, exc.__traceback__)) + '\n')
        text += f" (details in {path})"
    except Exception:
        pass
    return text


class _WaterSignals(QObject):
    progress = Signal(int, object, float)
    done = Signal(int, object)


# Channel capacity bonuses (assets.xml PipeCapacityUpgrade buffs)
# (Large Pumps, the second drainage tech, can't be researched in the game yet: left out.)
_DRAINAGE_TECHS = [("Raising Sluices (tech, +80)", 80)]
_WATERING_TECHS = [("Sobek: Life-Giving Waters (+20)", 20)]
_WISDOM_PER_LEVEL = 5      # Waterway Wisdom: a repeatable tech (IsRepeatable, no cap), +5 per research
_WATERING_ITEM = [("No specialist", 0), ("Thutmoses, Watcher of Waterways (+50)", 50),
                  ("Thutmoses, Watcher of Waterways, boosted (+100)", 100)]
_SHARE_DEFAULT = {'channels': 25, 'cisterns': 50}


class WaterPlannerDialog(QDialog):
    """Marsh drainage (Albion) and watering (Aegyptus) planner (water_optimizer.py)."""

    def __init__(self, parent, canvas, kind: str):
        super().__init__(parent)
        self.cw = canvas
        self.kind = kind
        drainage = kind == 'drainage'
        self._title = "Marsh Drainage Planner" if drainage else "Watering Planner"
        self.setWindowTitle(self._title)
        self.setModal(False)
        self.setMinimumWidth(900)
        self._job = 0
        self._cancel = threading.Event()
        self._result_plan = None        # (items, plan, grid)
        self._signals = _WaterSignals()
        self._signals.progress.connect(self._on_progress)
        self._signals.done.connect(self._on_done)
        saved = getattr(self.cw, '_water_settings', {}).get(kind, {})

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)
        v.addWidget(label(self._title, FG_GOLD, ('Segoe UI', 12, 'bold')))
        v.addWidget(label(f"Island: {self.cw._island_name}", FG_DIM, ('Segoe UI', 9)))
        if drainage:
            text = ("Drainage Channels drain the marsh within 8 tiles. A Sluice Gate on each marsh slot of the "
                    "island fills up to its channel limit; its channel leaves at the middle tile of a side. "
                    "Networks that touch each other add up their limits. The planner lays the channels to drain "
                    "as much marsh as possible.")
        else:
            text = ("Water Channels water the dry land within 8 tiles; a Water Basin on the coast fills up to its "
                    "channel limit, its channel leaving at the middle tile of a short side, and networks that "
                    "touch add up their limits. Aegyptian Cisterns water the dry land within 15 tiles; each needs "
                    "an aqueduct from a Noria on the coast (one Noria feeds five cisterns). Aqueduct heights are "
                    "not checked.")
        intro = label(text, FG_DIM, ('Segoe UI', 9))
        intro.setWordWrap(True)
        v.addWidget(intro)

        row = QHBoxLayout()
        self._method = None
        if not drainage:
            row.addWidget(label("Method:", FG_MAIN, ('Segoe UI', 9)))
            self._method = QComboBox()
            self._method.addItem("Water Channels from Water Basins", 'channels')
            self._method.addItem("Aegyptian Cisterns from Norias (aqueducts)", 'cisterns')
            if saved.get('method') == 'cisterns':
                self._method.setCurrentIndex(1)
            self._method.currentIndexChanged.connect(lambda _i: self._options_changed())
            row.addWidget(self._method)
            row.addSpacing(16)
        self._diagonal = GoldCheckBox("45° grid", color=FG_MAIN)
        self._diagonal.setToolTip("Channels and aqueducts on the 45° grid.")
        self._diagonal.setChecked(bool(saved.get('diagonal')))
        self._diagonal.toggled.connect(lambda _on: self._options_changed())
        row.addWidget(self._diagonal)
        row.addStretch(1)
        v.addLayout(row)

        v.addWidget(label("Channel limit (75 per source, plus techs and effects):", FG_MAIN,
                          ('Segoe UI', 10, 'bold')))
        row = QHBoxLayout()
        self._wisdom = None
        if not drainage:
            row.addWidget(label("Waterway Wisdom (tech):", FG_MAIN, ('Segoe UI', 9)))
            self._wisdom = QSpinBox()
            self._wisdom.setRange(0, 99)
            self._wisdom.setSuffix(" ×")
            self._wisdom.setValue(saved.get('wisdom', 0))
            self._wisdom.setToolTip(f"A repeatable research: how often you researched it "
                                    f"(+{_WISDOM_PER_LEVEL} channel pieces each time).")
            self._wisdom.valueChanged.connect(lambda _v: self._options_changed())
            row.addWidget(self._wisdom)
            row.addSpacing(8)
        self._techs = []
        for text, value in (_DRAINAGE_TECHS if drainage else _WATERING_TECHS):
            box = GoldCheckBox(text, color=FG_MAIN)
            box.setChecked(text in saved.get('techs', ()))
            box.toggled.connect(lambda _on: self._options_changed())
            row.addWidget(box)
            self._techs.append((box, value))
        self._item = None
        if not drainage:
            self._item = QComboBox()
            for text, value in _WATERING_ITEM:
                self._item.addItem(text, value)
            self._item.setCurrentIndex(saved.get('item', 0))
            self._item.setToolTip("Legendary specialist; his effect reaches the Water Basins in his radius. "
                                  "Counted for every Water Basin, as if each were in reach. Boosted when he "
                                  "likes the farmland flooded (the game's boost condition).")
            self._item.currentIndexChanged.connect(lambda _i: self._options_changed())
            row.addWidget(self._item)
        row.addWidget(label("Other:", FG_MAIN, ('Segoe UI', 9)))
        self._extra = QSpinBox()
        self._extra.setRange(0, 1000)
        self._extra.setValue(saved.get('extra', 0))
        self._extra.setToolTip("Further channel limit per source, e.g. from other items.")
        self._extra.valueChanged.connect(lambda _v: self._options_changed())
        row.addWidget(self._extra)
        row.addStretch(1)
        v.addLayout(row)
        self._capacity_label = label("", FG_DIM, ('Segoe UI', 9))
        v.addWidget(self._capacity_label)

        row = QHBoxLayout()
        row.addWidget(label("Each channel piece must add at least", FG_MAIN, ('Segoe UI', 9)))
        self._per_piece = QSpinBox()
        self._per_piece.setRange(1, 40)
        self._per_piece.setValue(saved.get('per_piece', DEFAULT_MIN_PER_PIECE))
        self._per_piece.setToolTip("New tiles per channel piece, on average along each extension. Higher: fewer "
                                   "pieces and no short side branches, hard-to-reach corners are left. A straight "
                                   "channel adds about 17 tiles per piece.")
        self._per_piece.valueChanged.connect(lambda _v: self._options_changed())
        row.addWidget(self._per_piece)
        row.addWidget(label("new " + ("marsh" if drainage else "dry land") + " tiles", FG_MAIN, ('Segoe UI', 9)))
        row.addStretch(1)
        v.addLayout(row)

        self._share = None
        if not drainage:
            row = QHBoxLayout()
            self._share_label = label("", FG_MAIN, ('Segoe UI', 9))
            row.addWidget(self._share_label)
            self._share = QSpinBox()
            self._share.setRange(1, 100)
            self._share.setSuffix(" %")
            self._shares = dict(_SHARE_DEFAULT, **saved.get('shares', {}))
            self._share.setValue(self._shares[self._method.currentData()])
            self._share_method = self._method.currentData()
            self._share.valueChanged.connect(lambda _v: self._options_changed())
            row.addWidget(self._share)
            self._share_tail = label("", FG_MAIN, ('Segoe UI', 9))
            row.addWidget(self._share_tail)
            row.addStretch(1)
            v.addLayout(row)
            row = QHBoxLayout()
            self._max_label = label("", FG_MAIN, ('Segoe UI', 9))
            row.addWidget(self._max_label)
            self._max_coastal = QSpinBox()
            self._max_coastal.setRange(0, 50)
            self._max_coastal.setSpecialValueText("no limit")
            self._max_coastal.setValue(saved.get('max_coastal', 0))
            self._max_coastal.setToolTip("At most this many new buildings on the coast; the plan then waters the "
                                         "most valuable land with them. Buildings already on the map don't count.")
            self._max_coastal.valueChanged.connect(lambda _v: self._options_changed())
            row.addWidget(self._max_coastal)
            row.addStretch(1)
            v.addLayout(row)

        row = QHBoxLayout()
        self._calc_btn = QPushButton("Calculate")
        self._calc_btn.clicked.connect(self._calculate)
        row.addWidget(self._calc_btn)
        self._result = label("", FG_MAIN, ('Segoe UI', 9))
        self._result.setWordWrap(True)
        row.addWidget(self._result, 1)
        v.addLayout(row)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["Network", "Sources", "Channel limit", "Pieces used"])
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)
        self._table.setSelectionMode(QAbstractItemView.NoSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setWordWrap(True)
        self._table.setFixedHeight(self._table.horizontalHeader().sizeHint().height() + 4 + _ROW_HEIGHT * 6)
        v.addWidget(self._table)
        v.addWidget(label("Map preview: green = " + ("drained" if drainage else "watered")
                          + ", red = not reached, blue = channels/aqueducts, gold = new buildings.",
                          FG_DIM, ('Segoe UI', 9)))
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        v.addWidget(self._bar)

        row = QHBoxLayout()
        row.addStretch(1)
        self._apply_btn = QPushButton("Apply to Layout")
        self._apply_btn.setEnabled(False)
        self._apply_btn.clicked.connect(self._apply)
        row.addWidget(self._apply_btn)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        v.addLayout(row)
        self._options_changed()

    # ── Options ───────────────────────────────────────────────────────────────

    def _bonus(self) -> int:
        bonus = sum(value for box, value in self._techs if box.isChecked()) + self._extra.value()
        if self._item is not None:
            bonus += self._item.currentData()
        if self._wisdom is not None:
            bonus += _WISDOM_PER_LEVEL * self._wisdom.value()
        return bonus

    def _method_key(self) -> str:
        return 'drainage' if self.kind == 'drainage' else self._method.currentData()

    def _options_changed(self):
        """New options: stop a running calculation and forget its result."""
        self._cancel.set()
        self._job += 1
        self._result_plan = None
        self._apply_btn.setEnabled(False)
        self._calc_btn.setEnabled(True)
        self._bar.setValue(0)
        self._table.setRowCount(0)
        self.cw.set_plan_preview(None)
        method = self._method_key()
        cisterns = method == 'cisterns'
        for box, _v in self._techs:
            box.setEnabled(not cisterns)
        if self._wisdom is not None:
            self._wisdom.setEnabled(not cisterns)
        if self._item is not None:
            self._item.setEnabled(not cisterns)
        self._extra.setEnabled(not cisterns)
        self._per_piece.setEnabled(not cisterns)
        if cisterns:
            self._capacity_label.setText("(not used by cisterns)")
        else:
            self._capacity_label.setText(f"= {CHANNEL_CAPACITY + self._bonus()} channel pieces per "
                                         + ("Sluice Gate" if self.kind == 'drainage' else "Water Basin")
                                         + "; networks that touch add up their limits.")
        if self._share is not None:
            # Each method keeps its own share.
            if self._share_method != method:
                self._shares[self._share_method] = self._share.value()
                self._share_method = method
                self._share.blockSignals(True)
                self._share.setValue(self._shares[method])
                self._share.blockSignals(False)
            self._shares[method] = self._share.value()
            self._share_label.setText("Each further " + ("cistern" if cisterns else "Water Basin")
                                      + " must add at least")
            self._max_label.setText("At most this many new " + ("Norias (5 cisterns each):" if cisterns
                                                                 else "Water Basins:"))
            self._share_tail.setText("of a full cistern's area" if cisterns else "of what the best Water Basin adds")
        settings = getattr(self.cw, '_water_settings', None)
        if settings is None:
            settings = self.cw._water_settings = {}
        settings[self.kind] = {
            'method': method, 'diagonal': self._diagonal.isChecked(), 'extra': self._extra.value(),
            'techs': [box.text() for box, _v in self._techs if box.isChecked()],
            'per_piece': self._per_piece.value(),
            'max_coastal': self._max_coastal.value() if self._share is not None else 0,
            'wisdom': self._wisdom.value() if self._wisdom is not None else 0,
            'item': self._item.currentIndex() if self._item is not None else 0,
            'shares': dict(self._shares) if self._share is not None else {}}
        self._result.setText("Press Calculate.")

    # ── Calculation ───────────────────────────────────────────────────────────

    def _calculate(self):
        if self.cw.water_planner_kind() != self.kind:
            self._result.setText("Load an " + ("Albion" if self.kind == 'drainage' else "Aegyptus") + " island first.")
            return
        self._cancel.set()
        self._cancel = threading.Event()
        self._job += 1
        job, cancel = self._job, self._cancel
        method = self._method_key()
        diagonal = self._diagonal.isChecked()
        bonus = self._bonus()
        share = self._share.value() if self._share is not None else DEFAULT_WATER_SHARE
        per_piece = self._per_piece.value()
        max_coastal = self._max_coastal.value() if self._share is not None else 0
        cw = self.cw
        self._calc_btn.setEnabled(False)
        self._apply_btn.setEnabled(False)
        self._result.setText("Preparing…")
        self._bar.setValue(0)
        # The models read the canvas: build them here, calculate in the thread.
        try:
            if method == 'drainage':
                problem = cw.drainage_problem(bonus, diagonal)
            elif method == 'channels':
                problem = cw.watering_channel_problem(bonus, diagonal)
                if not problem[1] and not problem[2]:
                    self._calc_btn.setEnabled(True)
                    self._result.setText("No free coast position for a Water Basin whose channel exit is free.")
                    return
            else:
                problem = cw.watering_cistern_problem(diagonal)
            land = int(problem[0].ok.sum()) if method != 'cisterns' else int(problem[1].sum())
        except Exception as exc:
            self._report_error(exc)
            return
        budget = _budget(land, 6.0, 25.0)

        def report(msg, frac):
            self._signals.progress.emit(job, msg, frac)

        def work():
            try:
                run()
            except Exception as exc:          # show it instead of leaving the dialog waiting
                self._signals.done.emit(job, ('error', None, _log_error(exc)))

        def run():
            if method == 'drainage':
                grid, sources, targets, covered, start = problem
                plan = grow_channels(grid, sources, targets, covered, budget=budget, stop=cancel.is_set,
                                     progress=report, min_per_piece=per_piece, start=start)
                plan.prebuilt = set(start.nodes)
            elif method == 'channels':
                grid, cands, fixed, targets, covered, start = problem
                plan = plan_basin_channels(grid, cands, fixed, targets, covered, share, budget=budget * 1.5,
                                           stop=cancel.is_set, progress=report, min_per_piece=per_piece,
                                           max_sources=max_coastal or 24, start=start)
                plan.prebuilt = set(start.nodes)
            else:
                targets, land_ok, grid, sites, existing, covered = problem
                plan = plan_cisterns(targets, land_ok, grid, sites, existing, covered, share, budget=budget,
                                     stop=cancel.is_set, progress=report, max_norias=max_coastal)
            self._signals.done.emit(job, (method, grid, plan))
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, job, msg, frac):
        if job == self._job:
            self._result.setText(msg)
            self._bar.setValue(int(frac * 100))

    def _report_error(self, exc):
        self._calc_btn.setEnabled(True)
        self._bar.setValue(0)
        self._result.setText(f"The calculation failed: {_log_error(exc)}")

    def _on_done(self, job, result):
        if job != self._job:
            return
        method, grid, plan = result
        cw = self.cw
        self._bar.setValue(100)
        self._calc_btn.setEnabled(True)
        if method == 'error':
            self._result.setText(f"The calculation failed: {plan}")
            return
        anchor = cw.water_node_anchor
        rows = []
        if method == 'cisterns':
            buildings = [(NORIA_GUID, gx, gy, rot) for gx, gy, rot in plan.norias]
            buildings += [(CISTERN_GUID, x, y, 0) for x, y in plan.cisterns]
            pieces = [(AQUEDUCT_GUID, *anchor(grid, n)) for n in plan.nodes]
            self._table.setColumnCount(3)
            self._table.setHorizontalHeaderLabels(["New building", "Position", "Note"])
            for gx, gy, _rot in plan.norias:
                rows.append(("Noria", f"{gx:g}, {gy:g}", "water for 5 cisterns"))
            for x, y in plan.cisterns:
                rows.append(("Aegyptian Cistern", f"{x}, {y}", ""))
            reached = (f"{len(plan.cisterns)} cisterns, {len(plan.norias)} new Norias and {len(plan.nodes)} aqueduct "
                       f"pieces water {self._pct(plan.covered, plan.total)} of the dry land.")
            if plan.dropped:
                reached += f" {plan.dropped} cistern(s) left out: no aqueduct could reach them."
        else:
            piece_guid = DRAINAGE_GUID if method == 'drainage' else CHANNEL_GUID
            used_sources = {i for net in plan.networks for i in net}
            buildings = [s.building for i, s in enumerate(plan.sources) if s.building and i in used_sources]
            # Channels already on the map stay as they are; only the new pieces are built.
            pieces = [(piece_guid, *anchor(grid, n)) for n in plan.nodes if n not in plan.prebuilt]
            source_name = "Sluice Gate" if method == 'drainage' else "Water Basin"
            self._table.setColumnCount(4)
            self._table.setHorizontalHeaderLabels(["Network", "Sources", "Channel limit", "Pieces used"])
            for k, members in enumerate(sorted(plan.networks, key=lambda m: -plan.used[m[0]])):
                cap = sum(plan.sources[i].capacity for i in members)
                names = ", ".join(("new " if plan.sources[i].building else "") + f"{source_name} {plan.sources[i].label}"
                                  for i in members)
                rows.append((f"Network {k + 1}", names, str(cap), str(plan.used[members[0]])))
            idle = [s for i, s in enumerate(plan.sources) if i not in used_sources and not s.building]
            what = "marsh" if method == 'drainage' else "dry land"
            new_sources = sum(1 for b in buildings)
            reached = (f"{len(pieces)} new channel pieces in {len(plan.networks)} network(s)"
                       + (f", {new_sources} new {source_name}s" if new_sources else "")
                       + f": {self._pct(plan.covered, plan.total)} of the {what} "
                       + ("drained." if method == 'drainage' else "watered."))
            unusable = [s for s in plan.sources if not s.exits]
            if method == 'drainage' and unusable:
                reached += f" {len(unusable)} gate(s) have no free tile at a side's middle."
            if idle and method == 'channels':
                reached += f" {len(idle)} placed Water Basin(s) unused."
        header = self._table.horizontalHeader()
        for c in range(self._table.columnCount()):
            header.setSectionResizeMode(c, QHeaderView.Stretch if c == 1 else QHeaderView.ResizeToContents)
        self._table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if c >= 2:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self._table.setItem(r, c, item)
        items = buildings + pieces
        self._result.setText(reached + (" Preview on the map; apply it, or change the options." if items
                                        else " Nothing new to build."))
        self._result_plan = items
        self._apply_btn.setEnabled(bool(items))

        def polys(mask):
            return [[x0, y0, x1, y0, x1, y1, x0, y1] for x0, y0, x1, y1 in cw._mask_rects(mask)]
        target = plan.target_mask
        self.cw.set_plan_preview({
            'villa': None,
            'covered': polys(plan.covered_mask),
            'uncovered': polys(target & ~plan.covered_mask),
            'pieces': pieces,
            'buildings': buildings,
        })

    def _pct(self, part, total) -> str:
        return f"{part} of {total} tiles ({100 * part / total:.0f}%)" if total else "0 tiles"

    def _apply(self):
        if not self._result_plan:
            return
        placed, refused = self.cw.apply_water_plan(self._result_plan)
        self._result_plan = None
        self._apply_btn.setEnabled(False)
        if refused:
            QMessageBox.information(self, self._title, f"{refused} position(s) were refused by the placement rules.")
        self._table.setRowCount(0)
        self._result.setText(f"Placed {placed} buildings and pieces."
                             + (f" {refused} refused by the placement rules." if refused else ""))

    def closeEvent(self, ev):
        self._cancel.set()
        self._job += 1
        self.cw.set_plan_preview(None)
        super().closeEvent(ev)
