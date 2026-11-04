"""
Anno 117 Layout Tool - Depot optimizer.

Toolkit-neutral: packs as many Depots (11×4, in either orthogonal rotation) as possible
into every harbour area of an island, optionally behind a line of Trading Piers (6×6) along
the sea side.  The canvas supplies which tiles are free; existing buildings stay and count.  A harbour area is at most a few thousand tiles, so each one is
searched separately: lattices of every offset as starting points, then large
neighbourhood search, stopping early once the area can't hold more.

Coordinates are grid tiles.  A Depot is (x, y, width, height) until it is handed back as
an anchor and a rotation.
"""
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

DEPOT_LONG, DEPOT_SHORT = 11, 4
DEPOT_AREA = DEPOT_LONG * DEPOT_SHORT
PIER_SIZE = 6
_SHAPES = ((DEPOT_LONG, DEPOT_SHORT), (DEPOT_SHORT, DEPOT_LONG))


@dataclass
class HarbourArea:
    index: int
    x0: int                         # window of the area in island tiles
    y0: int
    free: np.ndarray                # bool: tiles a Depot may use (window)
    harbour: np.ndarray             # bool: harbour tiles (window)
    coast: np.ndarray               # bool: coast tiles (window)
    sea: np.ndarray                 # bool: open sea, the window plus one tile on every side
    tiles: int                      # harbour tiles of the area
    existing: int = 0               # Depots already standing in it
    depots: list = field(default_factory=list)      # (gx, gy, rotation) of the plan
    piers: list = field(default_factory=list)       # (gx, gy, rotation) of the plan
    limit: int = 0                  # no packing of this area can beat this
    centre: tuple = (0.0, 0.0)


def _integral(mask: np.ndarray) -> np.ndarray:
    out = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), dtype=np.int32)
    out[1:, 1:] = np.cumsum(np.cumsum(mask, axis=0), axis=1)
    return out


def _rect_sum(integral: np.ndarray, w: int, h: int) -> np.ndarray:
    """Sum under a w×h rectangle for every anchor position."""
    return integral[h:, w:] - integral[:-h, w:] - integral[h:, :-w] + integral[:-h, :-w]


class _Packer:
    def __init__(self, free: np.ndarray, harbour: np.ndarray, rng: random.Random,
                 shapes: tuple = _SHAPES, allowed: Optional[np.ndarray] = None):
        self.rng = rng
        self.shapes = shapes
        self.h, self.w = free.shape
        self.free = free.copy()         # shrinks as Depots are placed
        self.fits = {}
        harbour_sum = _integral(harbour)
        free_sum = _integral(free)
        for w, h in shapes:
            if w > self.w or h > self.h:
                self.fits[(w, h)] = np.zeros((0, 0), dtype=bool)
                continue
            # at least one harbour tile: a Depot belongs to the harbour, not on the beach
            self.fits[(w, h)] = (_rect_sum(free_sum, w, h) == w * h) & (_rect_sum(harbour_sum, w, h) > 0)
            if allowed is not None:
                self.fits[(w, h)] &= allowed
        self.rects: list = []

    def usable_tiles(self) -> int:
        """Tiles at least one Depot position can reach: the true room of the area."""
        reach = np.zeros((self.h, self.w), dtype=bool)
        for (w, h), fit in self.fits.items():
            for y, x in zip(*np.nonzero(fit)):
                reach[y:y + h, x:x + w] = True
        return int(np.count_nonzero(reach))

    def place(self, rect):
        x, y, w, h = rect
        self.free[y:y + h, x:x + w] = False
        self.rects.append(rect)

    def remove(self, rect):
        x, y, w, h = rect
        self.free[y:y + h, x:x + w] = True
        self.rects.remove(rect)

    def clear(self):
        for rect in list(self.rects):
            self.remove(rect)

    def load(self, rects):
        self.clear()
        for rect in rects:
            self.place(rect)

    def _free_positions(self, w, h, box=None):
        """Anchors where a Depot fits right now, as a bool array, within box if given."""
        fit = self.fits[(w, h)]
        if fit.size == 0:
            return None
        integral = _integral(self.free)
        now = fit & (_rect_sum(integral, w, h) == w * h)
        if box:
            x0, y0, x1, y1 = box
            limit = np.zeros_like(now)
            limit[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
            now &= limit
        return now

    def fill(self, box=None, noise=0.0):
        """Add Depots until none fits, tightest first: most of the border against
        something, which leaves the least unusable space behind."""
        while True:
            best, best_score = None, -1.0
            blocked = _integral(~self.free)
            for w, h in self.shapes:
                now = self._free_positions(w, h, box)
                if now is None or not now.any():
                    continue
                # Blocked tiles in the ring around the rectangle; the map edge counts.
                outer = np.pad(blocked, ((1, 1), (1, 1)), mode='edge')
                ring = (_rect_sum(outer, w + 2, h + 2)
                        if w + 2 <= outer.shape[1] - 1 and h + 2 <= outer.shape[0] - 1 else None)
                ys, xs = np.nonzero(now)
                if ring is None:
                    scores = np.zeros(len(ys))
                else:
                    scores = ring[np.minimum(ys, ring.shape[0] - 1), np.minimum(xs, ring.shape[1] - 1)].astype(float)
                if noise:
                    scores = scores * np.array([1.0 + noise * self.rng.random() for _ in range(len(scores))])
                k = int(scores.argmax())
                if scores[k] > best_score:
                    best_score, best = scores[k], (int(xs[k]), int(ys[k]), w, h)
            if best is None:
                return
            self.place(best)

    def seed_lattice(self, w, h, dx, dy):
        """A regular block of Depots in one rotation, then whatever else fits."""
        fit = self.fits[(w, h)]
        if fit.size:
            for y in range(dy, fit.shape[0], h):
                for x in range(dx, fit.shape[1], w):
                    if fit[y, x] and self.free[y:y + h, x:x + w].all():
                        self.place((x, y, w, h))
        self.fill()

    def improve(self, deadline, target, stop=None):
        """Clear a few neighbouring Depots and refill the hole differently; keep the
        result unless it got worse.  Ends once the area can't hold more."""
        best, best_count = list(self.rects), len(self.rects)
        while (best_count < target and self.rects and time.perf_counter() < deadline
               and not (stop and stop())):
            cx, cy, _w, _h = self.rng.choice(self.rects)
            near = sorted(self.rects, key=lambda r: abs(r[0] - cx) + abs(r[1] - cy))
            removed = near[:self.rng.randint(1, min(5, len(near)))]
            before = list(self.rects)
            for rect in removed:
                self.remove(rect)
            margin = 2 * DEPOT_LONG
            self.fill((cx - margin, cy - margin, cx + margin + 1, cy + margin + 1),
                      noise=self.rng.choice((0.0, 0.1, 0.3, 0.6)))
            self.fill()
            if len(self.rects) < len(before):
                self.load(before)
            elif len(self.rects) > best_count:
                best, best_count = list(self.rects), len(self.rects)
        self.load(best)


def _search(packer: _Packer, limit: int, budget: float, start: list, stop) -> list:
    """Best packing within budget seconds: every lattice offset as a starting point,
    then improve the best.  start continues from earlier rectangles."""
    begin = time.perf_counter()
    best = list(start)
    packer.load(best)
    packer.fill()
    if len(packer.rects) > len(best):
        best = list(packer.rects)
    offsets = [(w, h, dx, dy) for w, h in packer.shapes for dy in range(h) for dx in range(w)]
    packer.rng.shuffle(offsets)
    for w, h, dx, dy in offsets:
        if len(best) >= limit or time.perf_counter() >= begin + budget * 0.4 or (stop and stop()):
            break
        packer.clear()
        packer.seed_lattice(w, h, dx, dy)
        if len(packer.rects) > len(best):
            best = list(packer.rects)
    packer.load(best)
    packer.improve(begin + budget, limit, stop)
    return list(packer.rects)


def pack_area(area: HarbourArea, budget: float, seed: int = 117, start: Optional[list] = None,
              stop: Callable[[], bool] = None) -> None:
    """Fill area.depots with the best packing found within budget seconds, around
    area.piers.  start continues from an earlier result, so another run can't end up
    with fewer."""
    free = area.free.copy()
    for gx, gy, _rot in area.piers:
        x, y = int(gx) - area.x0, int(gy) - area.y0
        free[y:y + PIER_SIZE, x:x + PIER_SIZE] = False
    packer = _Packer(free, area.harbour, random.Random(seed))
    area.limit = packer.usable_tiles() // DEPOT_AREA
    rects = []
    for g in start or []:
        wide = g[2] % 180 == 0
        rect = (int(g[0]) - area.x0, int(g[1]) - area.y0,
                DEPOT_LONG if wide else DEPOT_SHORT, DEPOT_SHORT if wide else DEPOT_LONG)
        if free[rect[1]:rect[1] + rect[3], rect[0]:rect[0] + rect[2]].all():
            rects.append(rect)
    best = _search(packer, area.limit, budget, rects, stop)
    area.depots = [(float(x + area.x0), float(y + area.y0), 0 if w > h else 90) for x, y, w, h in best]


def _touches_sea(sea: np.ndarray, w: int, h: int) -> np.ndarray:
    """For each anchor of a w×h rectangle: sea directly next to one of its sides.  sea is
    one tile larger than the area on every side."""
    integral = _integral(sea)
    across = _rect_sum(integral, w + 2, h)[1:-1, :]     # left and right of it
    along = _rect_sum(integral, w, h + 2)[:, 1:-1]      # above and below it
    return across > 0, along > 0


def _pier_rotation(sea: np.ndarray, x: int, y: int) -> int:
    """A Trading Pier's water side follows its rotation: 0° east, 90° south, 180° west,
    270° north.  It faces the side with the most sea (x, y in area tiles)."""
    n = PIER_SIZE
    sides = {0: sea[y + 1:y + 1 + n, x + 1 + n].sum(), 90: sea[y + 1 + n, x + 1:x + 1 + n].sum(),
             180: sea[y + 1:y + 1 + n, x].sum(), 270: sea[y, x + 1:x + 1 + n].sum()}
    return max(sides, key=sides.get)


def pack_piers(area: HarbourArea, budget: float, seed: int = 117, start: Optional[list] = None,
               stop: Callable[[], bool] = None, needs_coast: bool = False) -> None:
    """Fill area.piers: as many Trading Piers as fit in a line along the harbour's sea
    side, each directly next to open sea.  needs_coast: also touching a coast tile."""
    n = PIER_SIZE
    h, w = area.free.shape
    if w < n or h < n:
        area.piers = []
        return
    across, along = _touches_sea(area.sea, n, n)
    allowed = across[:h - n + 1, :w - n + 1] | along[:h - n + 1, :w - n + 1]
    if needs_coast:
        allowed = allowed & (_rect_sum(_integral(area.coast), n, n) > 0)
    packer = _Packer(area.free, area.harbour, random.Random(seed), shapes=((n, n),), allowed=allowed)
    rects = [(int(g[0]) - area.x0, int(g[1]) - area.y0, n, n) for g in start or []]
    best = _search(packer, packer.usable_tiles() // (n * n), budget, rects, stop)
    area.piers = [(float(x + area.x0), float(y + area.y0), _pier_rotation(area.sea, x, y)) for x, y, _w, _h in best]


def plan_depots(areas: list, budget: float = 6.0, seed: int = 117,
                progress: Callable[[str, float], None] = None,
                stop: Callable[[], bool] = None, start: Optional[dict] = None,
                piers: bool = False, piers_need_coast: bool = False) -> list:
    """Pack every area; time is shared out by the room in each.  piers=True first lays a
    line of Trading Piers along the sea side.  start = {area index: (depots, piers)}."""
    progress = progress or (lambda msg, frac: None)
    room = sum(int(a.free.sum()) for a in areas) or 1
    for n, area in enumerate(areas):
        if stop and stop():
            break
        progress(f"Harbour area {n + 1} of {len(areas)}…", n / max(1, len(areas)))
        share = budget * int(area.free.sum()) / room
        old_depots, old_piers = (start or {}).get(area.index, ([], []))
        if piers:
            pack_piers(area, share * 0.3, seed + n, old_piers, stop, piers_need_coast)
            share *= 0.7
        pack_area(area, share, seed + n, old_depots, stop)
    progress("Done", 1.0)
    return areas


def sea_access_lost(water: np.ndarray, users: list) -> int:
    """How many buildings lose their way to the open sea.  water: bool, tiles ships can
    use once the plan is built.  users: for each building that needs the sea, the
    tiles around it.  The open sea is what connects to the map edge."""
    reached = np.zeros_like(water)
    reached[0, :] = water[0, :]
    reached[-1, :] = water[-1, :]
    reached[:, 0] = water[:, 0]
    reached[:, -1] = water[:, -1]
    while True:
        grown = reached.copy()
        grown[1:, :] |= reached[:-1, :]
        grown[:-1, :] |= reached[1:, :]
        grown[:, 1:] |= reached[:, :-1]
        grown[:, :-1] |= reached[:, 1:]
        grown &= water
        if (grown == reached).all():
            break
        reached = grown
    h, w = water.shape
    return sum(1 for ring in users
               if not any(0 <= y < h and 0 <= x < w and reached[y, x] for x, y in ring))
