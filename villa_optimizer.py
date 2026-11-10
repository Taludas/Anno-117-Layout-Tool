"""
Anno 117 Layout Tool - Governor Villa / Officium placement optimizer.

Toolkit-neutral: works on an IslandModel the canvas builds from its terrain,
buildings and slots.  The rules are the game's (and the canvas') placement rules:

  * A Villa/Officium circle may not overlap another one; touching is allowed.
    Coverage is therefore additive: total = sum of the tiles in each circle.
  * A building reaches a tile/building when the centre lies inside the circle.
  * Footprints need free buildable land inside the island's own territory.

Placing the circles is a maximum-weight disc packing.  plan_officia seeds it with
hexagonal lattices (the densest packing) and improves the best one with large
neighbourhood search; suggest_villas then compares the Villa positions.

Coordinates are canvas grid units.  The canvas describes each building's orientations
on the chosen grid (90° or 45°) as Shapes; all positions of a building then lie on one
centre lattice (i + fx, j + fy).
"""
import math
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

VILLA_RADIUS = 36
OFFICIUM_RADIUS = 24
DEFAULT_MIN_COVER = 25
# What the statistics show per region: title, coverage_stats key
COVERAGE_ROWS = {
    'roman': [("Land", 'land'), ("Coast + harbour", 'coast'), ("Mountain slots", 'M'), ("River slots", 'R')],
    'celtic': [("Land", 'land'), ("Coast + harbour", 'coast'), ("Marsh", 'marsh'), ("Mountain slots", 'M')],
    'egypt': [("Land", 'land'), ("Coast + harbour", 'coast'), ("Riverbank", 'riverbank'),
              ("Mountain slots", 'M')],
}
SLOT_BONUS = 4000       # weight of a slot when plans aim at slots: more than any Officium's tiles
ELITE_COUNT = 3         # starting layouts plan_officia searches from
SEED_SHARE = 0.25       # part of its time plan_officia spends finding them


@dataclass
class Shape:
    """One orientation of a building: for lattice position (i, j) its centre is at
    (i + fx, j + fy), its anchor at (i + ax, j + ay), and it occupies tiles[n] + (i, j)."""
    rotation: int
    ax: float
    ay: float
    fx: float
    fy: float
    tiles: list


@dataclass
class IslandModel:
    land: np.ndarray            # bool (h, w): normal building land
    target: np.ndarray          # bool (h, w): the tiles coverage counts (land, riverbank or marsh)
    villa_ok: np.ndarray        # bool (h, w): tiles a Villa footprint may use
    officium_ok: np.ndarray     # bool (h, w): tiles an Officium footprint may use
    villa_shapes: list
    officium_shapes: list
    harbour: np.ndarray         # bool (h, w)
    coast: np.ndarray           # bool (h, w): land directly at the border to harbour tiles
    marsh: np.ndarray           # bool (h, w)
    riverbank: np.ndarray       # bool (h, w)
    slots: list = field(default_factory=list)      # (kind, fixed, centre x, centre y)
    kept: list = field(default_factory=list)       # (cx, cy, radius): circles that stay
    kept_cover: int = 0         # target tiles inside the kept circles

    @property
    def h(self) -> int:
        return self.land.shape[0]

    @property
    def w(self) -> int:
        return self.land.shape[1]


@dataclass
class Plan:
    villa_cover: int = 0
    officia: list = field(default_factory=list)    # (gx, gy, rotation, cx, cy, cover)
    officia_cover: int = 0
    kept_cover: int = 0

    @property
    def total(self) -> int:
        return self.villa_cover + self.officia_cover + self.kept_cover


@dataclass
class Suggestion:
    key: str
    label: str
    gx: float
    gy: float
    rotation: int
    cx: float
    cy: float
    metrics: dict
    plan: Optional[Plan] = None
    slot_kind: Optional[str] = None     # the plan aims at slots of this kind (plan_officia)


# ── Coverage maps ─────────────────────────────────────────────────────────────

def disc_cover(mask: np.ndarray, radius: float, fx: float, fy: float) -> np.ndarray:
    """Tiles of mask with their centre inside a circle, for every circle position:
    result[j, i] is for a circle centred on (i + fx, j + fy).  The result is one larger
    than mask in each direction."""
    h, w = mask.shape
    rows = np.zeros((h, w + 1), dtype=np.int32)
    rows[:, 1:] = np.cumsum(mask, axis=1)
    out_h, out_w = h + 1, w + 1
    out = np.zeros((out_h, out_w), dtype=np.int32)
    r2 = radius * radius
    columns = np.arange(out_w)
    for dy in range(-int(radius) - 2, int(radius) + 2):
        dist = dy + 0.5 - fy
        span2 = r2 - dist * dist
        if span2 < 0:
            continue
        span = math.sqrt(span2)
        lo = math.ceil(-span - 0.5 + fx)
        hi = math.floor(span - 0.5 + fx)
        col_lo = np.clip(columns + lo, 0, w)
        col_hi = np.clip(columns + hi + 1, 0, w)
        first = max(0, -dy)
        last = min(out_h, h - dy)
        if first < last:
            src = rows[first + dy:last + dy]
            out[first:last] += src[:, col_hi] - src[:, col_lo]
    return out


def _shape_fit(ok: np.ndarray, shape: Shape) -> np.ndarray:
    """Lattice positions (one larger than ok) where every tile of the shape is ok."""
    h, w = ok.shape
    rows = np.zeros((h, w + 1), dtype=np.int32)
    rows[:, 1:] = np.cumsum(ok, axis=1)
    out = np.zeros((h + 1, w + 1), dtype=np.int32)
    columns = np.arange(w + 1)
    by_row: dict = {}
    for dx, dy in shape.tiles:
        by_row.setdefault(dy, []).append(dx)
    for dy, dxs in by_row.items():
        first, last = max(0, -dy), min(h + 1, h - dy)
        if first >= last:
            continue
        col_lo = np.clip(columns + min(dxs), 0, w)
        col_hi = np.clip(columns + max(dxs) + 1, 0, w)
        src = rows[first + dy:last + dy]
        # tiles cut off by the map edge simply don't count, so the total falls short
        out[first:last] += src[:, col_hi] - src[:, col_lo]
    return out == len(shape.tiles)


def _fits(ok: np.ndarray, shapes: list) -> list:
    return [_shape_fit(ok, s) for s in shapes]


def _any_fit(fits: list) -> np.ndarray:
    return np.logical_or.reduce(fits)


def _choose_shape(shapes: list, fits: list, i: int, j: int) -> Shape:
    return next(s for s, fit in zip(shapes, fits) if fit[j, i])


def _outside_circles(circles, radius, shape, fx, fy) -> np.ndarray:
    """Positions whose circle of this radius overlaps none of the given circles."""
    ys, xs = np.ogrid[:shape[0], :shape[1]]
    ok = np.ones(shape, dtype=bool)
    for cx, cy, r in circles:
        limit = r + radius
        ok &= (xs + fx - cx) ** 2 + (ys + fy - cy) ** 2 >= limit * limit
    return ok


# ── Disc packing ──────────────────────────────────────────────────────────────

class _Packing:
    """Set of non-overlapping Officium circles on the corner lattice."""

    def __init__(self, weights: np.ndarray, rng: random.Random):
        self.weights = weights
        self.rng = rng
        self.h, self.w = weights.shape
        self.blocked = np.zeros(weights.shape, dtype=np.int16)
        self.discs: list = []
        self.total = 0
        # Two equal circles overlap below a centre distance of 2r; touching is fine.
        reach = 2 * OFFICIUM_RADIUS
        ax = np.arange(-reach + 1, reach)
        self.reach = reach - 1
        self.stamp = (ax[None, :] ** 2 + ax[:, None] ** 2 < reach * reach).astype(np.int16)

    def _stamp(self, i, j, sign):
        r = self.reach
        x0, x1 = max(0, i - r), min(self.w, i + r + 1)
        y0, y1 = max(0, j - r), min(self.h, j + r + 1)
        self.blocked[y0:y1, x0:x1] += sign * self.stamp[y0 - j + r:y1 - j + r, x0 - i + r:x1 - i + r]

    def add(self, i, j):
        self._stamp(i, j, 1)
        self.discs.append((i, j))
        self.total += int(self.weights[j, i])

    def remove(self, disc):
        i, j = disc
        self._stamp(i, j, -1)
        self.discs.remove(disc)
        self.total -= int(self.weights[j, i])

    def clear(self):
        self.blocked.fill(0)
        self.discs.clear()
        self.total = 0

    def best_near(self, i, j, reach):
        """Heaviest free position within reach of (i, j), or None."""
        x0, x1 = max(0, i - reach), min(self.w, i + reach + 1)
        y0, y1 = max(0, j - reach), min(self.h, j + reach + 1)
        if x0 >= x1 or y0 >= y1:
            return None
        win = self.weights[y0:y1, x0:x1] * (self.blocked[y0:y1, x0:x1] == 0)
        k = int(win.argmax())
        y, x = divmod(k, x1 - x0)
        return (x0 + x, y0 + y) if win[y, x] > 0 else None

    def fill(self, box=None, noise=0.0):
        """Add discs until none fits, preferring positions that touch what is
        already placed: a tight fit leaves the least unusable space behind."""
        x0, y0, x1, y1 = box if box else (0, 0, self.w, self.h)
        while True:
            free = self.blocked[y0:y1, x0:x1] == 0
            score = self.weights[y0:y1, x0:x1] * free
            if not score.any():
                return
            edge = np.zeros_like(free)
            edge[1:, :] |= ~free[:-1, :]
            edge[:-1, :] |= ~free[1:, :]
            edge[:, 1:] |= ~free[:, :-1]
            edge[:, :-1] |= ~free[:, 1:]
            score = score * (1.0 + 0.12 * edge)
            if noise:
                score = score * (1.0 + noise * np.random.default_rng(self.rng.getrandbits(32)).random(score.shape))
            k = int(score.argmax())
            y, x = divmod(k, x1 - x0)
            self.add(x0 + x, y0 + y)

    def seed_lattice(self, angle, phase_x, phase_y):
        """Hexagonal lattice of touching circles, each moved to the best free spot nearby."""
        spacing = 2 * OFFICIUM_RADIUS
        ax, ay = spacing * math.cos(angle), spacing * math.sin(angle)
        bx, by = spacing * math.cos(angle + math.pi / 3), spacing * math.sin(angle + math.pi / 3)
        n = int(max(self.w, self.h) / spacing) * 2 + 2
        points = []
        for u in range(-n, n + 1):
            for v in range(-n, n + 1):
                x, y = phase_x + u * ax + v * bx, phase_y + u * ay + v * by
                if 0 <= x < self.w and 0 <= y < self.h:
                    points.append((int(x), int(y)))
        points.sort(key=lambda p: -int(self.weights[p[1], p[0]]))
        for i, j in points:
            spot = self.best_near(i, j, 6)
            if spot:
                self.add(*spot)

    def settle(self, discs=None):
        """Move discs to the best position in reach of their current one."""
        for disc in list(discs if discs is not None else self.discs):
            if disc not in self.discs:
                continue
            self.remove(disc)
            spot = self.best_near(disc[0], disc[1], 10) or disc
            self.add(*spot)

    def load(self, discs):
        self.clear()
        for d in discs:
            self.add(*d)

    def improve(self, deadline, stop=None):
        """Large neighbourhood search: clear a few neighbouring discs and refill the
        hole differently.  Slightly worse results are accepted early on (annealing,
        coverage is a rugged landscape) and the search ends on the best one seen."""
        rng = self.rng
        start = time.perf_counter()
        span = max(1e-3, deadline - start)
        best, best_total = list(self.discs), self.total
        while not (stop and stop()):
            now = time.perf_counter()
            if now >= deadline:
                break
            if not self.discs:
                break
            temperature = 30.0 * max(0.0, 1.0 - (now - start) / (0.8 * span))
            ci, cj = rng.choice(self.discs)
            near = sorted(self.discs, key=lambda d: (d[0] - ci) ** 2 + (d[1] - cj) ** 2)
            removed = near[:rng.randint(1, 6)]
            before = self.total
            for d in removed:
                self.remove(d)
            margin = self.reach + 50
            x0, x1 = max(0, ci - margin), min(self.w, ci + margin + 1)
            y0, y1 = max(0, cj - margin), min(self.h, cj + margin + 1)
            keep = set(self.discs)
            self.fill((x0, y0, x1, y1), noise=rng.choice((0.0, 0.05, 0.15, 0.3)))
            self.settle([d for d in self.discs if d not in keep])
            delta = self.total - before
            if delta >= 0 or (temperature > 0 and rng.random() < math.exp(delta / temperature)):
                if self.total > best_total:
                    best, best_total = list(self.discs), self.total
            else:
                for d in [d for d in self.discs if d not in keep]:
                    self.remove(d)
                for d in removed:
                    self.add(*d)
        self.load(best)


def _slot_bonus_map(model: IslandModel, kind: str, circles: list, shape: tuple, fx: float, fy: float) -> np.ndarray:
    """For every Officium position: SLOT_BONUS per slot of this kind in its circle
    that the given circles don't reach yet.  Circles never overlap, so a slot is in
    at most one of them and slot coverage adds up like tile coverage; only the point
    where two circles touch is in both, so the bonus needs the slot strictly inside."""
    out = np.zeros(shape, dtype=np.int32)
    ys, xs = np.ogrid[:shape[0], :shape[1]]
    r2 = OFFICIUM_RADIUS * OFFICIUM_RADIUS
    for slot_kind, _fixed, sx, sy in model.slots:
        if slot_kind != kind or any(math.hypot(sx - x, sy - y) <= r for x, y, r in circles):
            continue
        out += SLOT_BONUS * ((xs + fx - sx) ** 2 + (ys + fy - sy) ** 2 < r2)
    return out


def slots_covered(model: IslandModel, kind: str, cx: float, cy: float, plan: Plan) -> int:
    """Slots of a kind inside any circle of a plan (its Villa, kept and new officia)."""
    circles = plan_circles(model, cx, cy, plan.officia)
    return sum(1 for slot_kind, _fixed, sx, sy in model.slots
               if slot_kind == kind and any(math.hypot(sx - x, sy - y) <= r for x, y, r in circles))


def plan_officia(model: IslandModel, villa_cx: float, villa_cy: float, budget: float = 3.0,
                 min_cover: int = DEFAULT_MIN_COVER, seed: int = 117,
                 stop: Callable[[], bool] = None, cover_map=None, fit=None,
                 start: Optional[Plan] = None, slot_kind: Optional[str] = None) -> Plan:
    """Best found Officium positions around a Villa at the given centre, within
    budget seconds.  cover_map/fit let repeated calls reuse the coverage maps; start
    continues from an earlier plan, so the result can't end up worse than it.
    slot_kind ('M' or 'R') puts reaching the most slots of that kind first and
    coverage second; an Officium that reaches a slot is never skipped for low cover."""
    begin = time.perf_counter()
    deadline = begin + budget
    shapes = model.officium_shapes
    fx, fy = shapes[0].fx, shapes[0].fy
    if cover_map is None:
        cover_map = disc_cover(model.target, OFFICIUM_RADIUS, fx, fy)
    fits = fit if fit is not None else _fits(model.officium_ok, shapes)
    circles = list(model.kept) + [(villa_cx, villa_cy, VILLA_RADIUS)]
    allowed = _any_fit(fits) & _outside_circles(circles, OFFICIUM_RADIUS, fits[0].shape, fx, fy)
    weights = cover_map * allowed
    weights[weights < max(1, min_cover)] = 0
    if slot_kind:
        weights = weights + _slot_bonus_map(model, slot_kind, circles, weights.shape, fx, fy) * allowed

    rng = random.Random(seed)
    packing = _Packing(weights, rng)
    # Starting points: lattices of varied angle and phase, plain greedy (can win on
    # narrow, stringy islands) and an earlier plan.  A share of the budget finds
    # them, the rest goes to searching from the most promising few.
    elites: list = []       # (total, discs)

    def consider():
        elites.append((packing.total, list(packing.discs)))
        elites.sort(key=lambda e: -e[0])
        del elites[ELITE_COUNT:]

    packing.fill()
    consider()
    if start is not None:
        usable = [(int(round(o[3] - fx)), int(round(o[4] - fy))) for o in start.officia]
        packing.load([d for d in usable if weights[d[1], d[0]] > 0])
        packing.fill()
        consider()
    seeds_until = begin + budget * SEED_SHARE
    tried = 0
    spacing = 2 * OFFICIUM_RADIUS
    while time.perf_counter() < seeds_until and not (stop and stop()):
        angle = tried * (math.pi / 3) / 7 if tried < 7 else rng.uniform(0, math.pi / 3)
        phase_x = spacing * 0.5 if tried < 7 else rng.uniform(0, spacing)
        phase_y = spacing * 0.5 if tried < 7 else rng.uniform(0, spacing)
        packing.clear()
        packing.seed_lattice(angle, phase_x, phase_y)
        packing.settle()
        packing.fill()
        consider()
        tried += 1

    results = []
    pending = elites[:ELITE_COUNT]
    for n, (_total, discs) in enumerate(pending):
        packing.load(discs)
        now = time.perf_counter()
        # the leader also gets what is left at the end, in a second round below
        packing.improve(now + max(0.0, deadline - now) * 0.7 / (len(pending) - n), stop)
        results.append((packing.total, list(packing.discs)))
    results.sort(key=lambda e: -e[0])
    packing.load(results[0][1])
    packing.improve(deadline, stop)
    packing.fill()

    plan = Plan(kept_cover=model.kept_cover)
    plan.villa_cover = _villa_cover_at(model, villa_cx, villa_cy)
    for i, j in sorted(packing.discs, key=lambda d: -int(weights[d[1], d[0]])):
        cover = int(cover_map[j, i])
        s = _choose_shape(shapes, fits, i, j)
        plan.officia.append((i + s.ax, j + s.ay, s.rotation, i + fx, j + fy, cover))
    plan.officia_cover = _union_cover(model, circles, plan.officia) - plan.villa_cover - plan.kept_cover
    return plan


def _union_cover(model: IslandModel, circles: list, officia: list) -> int:
    """Target tiles in all circles.  Exact where the sum isn't: touching circles can
    share the one tile whose centre is their contact point."""
    all_circles = list(circles) + [(o[3], o[4], OFFICIUM_RADIUS) for o in officia]
    return int(np.count_nonzero(model.target & _covered_mask((model.h, model.w), all_circles)))


def _villa_cover_at(model: IslandModel, cx: float, cy: float) -> int:
    ys, xs = np.ogrid[:model.h, :model.w]
    disc = (xs + 0.5 - cx) ** 2 + (ys + 0.5 - cy) ** 2 <= VILLA_RADIUS * VILLA_RADIUS
    return int(np.count_nonzero(model.target & disc))


# ── Villa suggestions ─────────────────────────────────────────────────────────

def slots_in_range(model: IslandModel, cx: float, cy: float, radius: float = VILLA_RADIUS) -> dict:
    """Slots of each kind whose building centre lies in a circle."""
    counts = {'M': 0, 'R': 0, 'S': 0}
    for kind, _fixed, sx, sy in model.slots:
        if math.hypot(sx - cx, sy - cy) <= radius:
            counts[kind] += 1
    return counts


def _covered_mask(shape: tuple, circles: list) -> np.ndarray:
    """Tiles with their centre inside any of the circles."""
    h, w = shape
    covered = np.zeros(shape, dtype=bool)
    for cx, cy, r in circles:
        x0, x1 = max(0, int(cx - r) - 1), min(w, int(cx + r) + 2)
        y0, y1 = max(0, int(cy - r) - 1), min(h, int(cy + r) + 2)
        ys, xs = np.ogrid[y0:y1, x0:x1]
        covered[y0:y1, x0:x1] |= (xs + 0.5 - cx) ** 2 + (ys + 0.5 - cy) ** 2 <= r * r
    return covered


def coverage_stats(model: IslandModel, circles: list) -> dict:
    """What a set of circles (cx, cy, radius) reaches: tiles per kind and slots per kind."""
    covered = _covered_mask((model.h, model.w), circles)
    stats = {'land': int(np.count_nonzero(model.land & covered)),
             'coast': int(np.count_nonzero((model.coast | model.harbour) & covered)),
             'marsh': int(np.count_nonzero(model.marsh & covered)),
             'riverbank': int(np.count_nonzero(model.riverbank & covered)),
             'M': 0, 'R': 0, 'S': 0}
    for kind, _fixed, sx, sy in model.slots:
        if any(math.hypot(sx - x, sy - y) <= r for x, y, r in circles):
            stats[kind] += 1
    return stats


def plan_circles(model: IslandModel, cx: float, cy: float, officia: list) -> list:
    """All circles of a plan: its Villa, the officia that stay and its new officia."""
    return ([(cx, cy, VILLA_RADIUS)] + list(model.kept)
            + [(o[3], o[4], OFFICIUM_RADIUS) for o in officia])


def _slot_count_maps(model: IslandModel) -> dict:
    """For every Villa position: slots in range per kind, as (all, fixed) arrays."""
    size = (model.h + 1, model.w + 1)
    fx, fy = model.villa_shapes[0].fx, model.villa_shapes[0].fy
    ys, xs = np.ogrid[:size[0], :size[1]]
    maps = {}
    r2 = VILLA_RADIUS * VILLA_RADIUS
    for kind, fixed, sx, sy in model.slots:
        total, fixed_map = maps.setdefault(kind, (np.zeros(size, dtype=np.int16), np.zeros(size, dtype=np.int16)))
        inside = (xs + fx - sx) ** 2 + (ys + fy - sy) ** 2 <= r2
        total += inside
        if fixed:
            fixed_map += inside
    return maps


def _spread_candidates(score: np.ndarray, count: int, spacing: int, floor: float) -> list:
    """Highest-scoring positions that are at least spacing apart."""
    score = score.astype(np.float64).copy()
    out = []
    ys, xs = np.ogrid[:score.shape[0], :score.shape[1]]
    while len(out) < count:
        k = int(score.argmax())
        j, i = divmod(k, score.shape[1])
        if score[j, i] <= floor:
            break
        out.append((i, j))
        score[(xs - i) ** 2 + (ys - j) ** 2 < spacing * spacing] = 0
    return out


def suggest_villas(model: IslandModel, budget: float = 8.0, min_cover: int = DEFAULT_MIN_COVER,
                   progress: Callable[[str, float], None] = None,
                   stop: Callable[[], bool] = None, coverage_label: str = "Best total coverage") -> list:
    """Villa positions by criterion, each with an estimated Officium layout.

    'coverage' is the only criterion judged by the final layout (the Villa with
    its officia); the others maximise one quantity in the Villa's own circle and
    use the land it covers to break ties.  Criteria nothing on this island can
    score are left out.
    """
    progress = progress or (lambda msg, frac: None)
    stop = stop or (lambda: False)
    progress("Measuring the island…", 0.0)
    shapes = model.villa_shapes
    vfx, vfy = shapes[0].fx, shapes[0].fy
    fits = _fits(model.villa_ok, shapes)
    allowed = _any_fit(fits) & _outside_circles(model.kept, VILLA_RADIUS, fits[0].shape, vfx, vfy)
    if not allowed.any():
        return []

    land_map = disc_cover(model.land, VILLA_RADIUS, vfx, vfy)
    coast_map = disc_cover(model.coast | model.harbour, VILLA_RADIUS, vfx, vfy)
    marsh_map = disc_cover(model.marsh, VILLA_RADIUS, vfx, vfy)
    riverbank_map = disc_cover(model.riverbank, VILLA_RADIUS, vfx, vfy)
    slot_maps = _slot_count_maps(model)
    ofx, ofy = model.officium_shapes[0].fx, model.officium_shapes[0].fy
    cover_map = disc_cover(model.target, OFFICIUM_RADIUS, ofx, ofy)
    target_map = disc_cover(model.target, VILLA_RADIUS, vfx, vfy)
    officium_fit = _fits(model.officium_ok, model.officium_shapes)

    def make(key, label, i, j) -> Suggestion:
        s = _choose_shape(shapes, fits, i, j)
        cx, cy = i + vfx, j + vfy
        counts = slots_in_range(model, cx, cy)
        return Suggestion(key, label, i + s.ax, j + s.ay, s.rotation, cx, cy, {
            'land': int(land_map[j, i]), 'coast': int(coast_map[j, i]),
            'marsh': int(marsh_map[j, i]), 'riverbank': int(riverbank_map[j, i]),
            'mountain': counts['M'], 'river': counts['R'],
        })

    def by_score(score) -> tuple:
        j, i = divmod(int((score * allowed).argmax()), score.shape[1])
        return i, j

    land_tiebreak = land_map.astype(np.int64)
    out = []
    for key, label, score in [
        ('mountain', "Most mountain slots (Villa)", 'M'),
        ('river', "Most river slots (Villa)", 'R'),
        ('coast', "Most coast + harbour tiles", coast_map),
        ('marsh', "Most marsh tiles", marsh_map),
        ('riverbank', "Most riverbank tiles", riverbank_map),
    ]:
        if isinstance(score, str):
            maps = slot_maps.get(score)
            if maps is None or not (maps[0] * allowed).any():
                continue
            # slots first, fixed slots (which always exist) next, then land
            ranking = maps[0].astype(np.int64) * 10_000_000 + maps[1].astype(np.int64) * 100_000 + land_tiebreak
        else:
            if not (score * allowed).any():
                continue
            ranking = score.astype(np.int64) * 100_000 + land_tiebreak
        out.append(make(key, label, *by_score(ranking)))

    # Final-coverage search: the fullest Villa circle isn't always the best start,
    # so compare well-spread candidates, then spend the rest on the leaders.
    floor = 0.45 * float((target_map * allowed).max())
    candidates = _spread_candidates(target_map * allowed, 24, 18, floor)
    start = time.perf_counter()
    search_time = budget * 0.55
    scored = []
    for n, (i, j) in enumerate(candidates):
        if stop():
            return []
        progress(f"Testing Villa positions… {n + 1} / {len(candidates)}",
                 0.05 + 0.55 * n / max(1, len(candidates)))
        share = max(0.03, (start + search_time - time.perf_counter()) / (len(candidates) - n))
        plan = plan_officia(model, i + vfx, j + vfy, share, min_cover, seed=n, stop=stop,
                            cover_map=cover_map, fit=officium_fit)
        scored.append((plan.total, i, j))
    scored.sort(reverse=True)

    leaders = scored[:3]
    best = None
    for n, (_t, i, j) in enumerate(leaders):
        if stop():
            return []
        progress("Refining the best Villa positions…", 0.6 + 0.2 * n / max(1, len(leaders)))
        plan = plan_officia(model, i + vfx, j + vfy, budget * 0.2 / max(1, len(leaders)), min_cover,
                            seed=100 + n, stop=stop, cover_map=cover_map, fit=officium_fit)
        if best is None or plan.total > best[0].total:
            best = (plan, i, j)
    if best:
        top = make('coverage', coverage_label, best[1], best[2])
        top.plan = best[0]
        out.insert(0, top)

    remaining = [s for s in out if s.plan is None]
    for n, s in enumerate(remaining):
        if stop():
            return []
        progress(f"Estimating officia… {n + 1} / {len(remaining)}", 0.8 + 0.1 * n / max(1, len(remaining)))
        s.plan = plan_officia(model, s.cx, s.cy, budget * 0.25 / max(1, len(remaining)), min_cover,
                              stop=stop, cover_map=cover_map, fit=officium_fit)

    # Whole plans with the most slots: the officia reach slots too, so try Villas
    # that cover well and Villas with many slots, each with officia aiming at slots.
    slot_kinds = [(kind, name) for kind, name in (('M', 'mountain'), ('R', 'river')) if kind in slot_maps]
    for k, (kind, name) in enumerate(slot_kinds):
        key, label = f'{name}_plan', f"Most {name} slots (whole plan)"
        villa_slots = slot_maps[kind][0].astype(np.int64) * 100_000 + land_tiebreak
        positions = [(i, j) for _t, i, j in scored[:4]]
        positions += [p for p in _spread_candidates(villa_slots * allowed, 4, 18, 0) if p not in positions]
        best = None
        for n, (i, j) in enumerate(positions):
            if stop():
                return []
            progress(f"Planning for {name} slots… {n + 1} / {len(positions)}",
                     0.9 + 0.1 * (k + n / len(positions)) / len(slot_kinds))
            cx, cy = i + vfx, j + vfy
            plan = plan_officia(model, cx, cy, budget * 0.1 / len(positions), min_cover, seed=200 + n,
                                stop=stop, cover_map=cover_map, fit=officium_fit, slot_kind=kind)
            score = (slots_covered(model, kind, cx, cy, plan), plan.total)
            if best is None or score > best[0]:
                best = (score, plan, i, j)
        if best is None:
            continue
        _score, plan, i, j = best
        plan = plan_officia(model, i + vfx, j + vfy, budget * 0.05, min_cover, seed=300, stop=stop,
                            cover_map=cover_map, fit=officium_fit, start=plan, slot_kind=kind)
        s = make(key, label, i, j)
        s.plan, s.slot_kind = plan, kind
        after = next((n for n, o in enumerate(out) if o.key == name), len(out) - 1)
        out.insert(after + 1, s)
    # A criterion's Villa can turn out to allow the best layout of all.
    if out and out[0].key == 'coverage':
        winner = max(out, key=lambda s: s.plan.total)
        if winner is not out[0]:
            out[0] = make('coverage', coverage_label, int(round(winner.cx - vfx)), int(round(winner.cy - vfy)))
            out[0].plan = winner.plan
    progress("Done", 1.0)
    return out
