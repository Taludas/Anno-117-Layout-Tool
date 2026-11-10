"""
Anno 117 Layout Tool - Villa & Officia Planner dialog (Qt).

Step 1 chooses the Villa position: the placed Villa, a position picked on the map or
one of the suggestions.  Step 2 calculates the officia around it.  The result stays a
preview on the canvas until it is applied.  The calculations run in a worker thread
(villa_optimizer.py); the dialog stays non-modal so the map can be used meanwhile.
"""
import math
import threading

import numpy as np
from depot_optimizer import plan_depots
from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from config import FG_DIM, FG_GOLD, FG_MAIN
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
