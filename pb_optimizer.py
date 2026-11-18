"""
Anno 117 Layout Tool - public building coverage optimizer.

Public buildings (Market, Forum, Baths, …) reach houses along the streets, not by a
circle: from the streets touching the building, a search runs along the street network
until the building's street range is used up (paved and marble streets cost 2/3 of a
dirt street, see canvas_widget._road_street_distance_cost).  A house is supplied when a
street touching it is reached.

An empty island has no streets yet, so the planner first lays a helper grid of streets
around empty house blocks (block width × length) on the free land, joined with the
streets already on the map.  The public buildings are then placed on top of it, so that
they cover as much housing as possible with as few buildings as possible: a building has
to reach a set share of what a building reaches on open ground, so hard-to-reach corners
are given up rather than filled with buildings that reach little.  A building may stand
on helper streets: the game's streets would simply run around it.  Only the buildings
are applied to the layout, the helper grid isn't.

The search works on a square grid of cells:
  * 90° plans: the cells are the map tiles; a street piece is one tile.
  * 45° plans: the cells are the diamonds of the canvas' 45° grid, between the lines
    x + y = s and x - y = d (s, d integers): cell (i, j) is s = s0 + i, d = d0 + j.
    A street piece is 2 × 2 cells and a building nw × nh cells, as on the canvas.
Streets are labelled pieces; two pieces are connected where their cells share an edge.

Toolkit-neutral; arrays are (h, w) = (rows j / y, columns i / x).
"""
import heapq
import math
from collections import deque
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

DIRT_COST = 3            # street range units per piece: a dirt street uses a whole piece of range,
PAVED_COST = 2           # a paved/marble one 2/3 of it (1.5x the reach)
UNITS_PER_PIECE = 3
DEFAULT_MIN_SHARE = 25   # % of a full building's reach a further building must add
FULL_PERCENTILE = 90     # "a full building" reaches what 90% of the open positions don't exceed
ACCESS_MAX = 12          # cells an access street may run from a slot building to the street network


@dataclass
class SlotSite:
    """A position a slot building (Rock Tomb on a mountain slot) can take: fixed by the
    island, so the planner only chooses which slots to use."""
    key: tuple               # (rotation, i, j, fw, fh): its bounding cells, as in PublicPlan.buildings
    anchor: tuple            # canvas (grid_x, grid_y)
    cells: list              # the cells it stands on
    fixed: bool = True       # an always-spawning slot (False: the map generator may leave it out)


@dataclass
class StreetModel:
    pb_ok: np.ndarray        # bool (h, w): cells a public building may use
    road_ok: np.ndarray      # bool (h, w): cells a helper street may use
    house_ok: np.ndarray     # bool (h, w): cells counted as housing area
    streets: np.ndarray      # int32 (h, w): street piece of the streets on the map, -1 = none
    street_cost: dict        # piece -> range units
    shapes: list             # (rotation, footprint width, footprint height) in cells
    street_range: float      # the building's street range in pieces
    sources: list = field(default_factory=list)   # cell lists of the same buildings already on the map
    diagonal: bool = False   # cells are 45° diamonds (see the module doc)
    s0: int = 0              # 45°: s and d of cell (0, 0)
    d0: int = 0
    slots: Optional[list] = None   # SlotSite list: the building stands only on these (slot buildings)

    @property
    def h(self) -> int:
        return self.pb_ok.shape[0]

    @property
    def w(self) -> int:
        return self.pb_ok.shape[1]

    @property
    def street_width(self) -> int:
        return 2 if self.diagonal else 1


@dataclass
class GridSpec:
    block_w: int             # empty block between two street columns, in cells
    block_l: int             # empty block between two street rows, in cells
    ox: int = 0              # street columns start at x ≡ ox (mod block_w + street width)
    oy: int = 0
    paved: bool = False


@dataclass
class PublicPlan:
    buildings: list          # (rotation, i, j, fw, fh): first cell of each new building
    covered: int             # housing cells reached (new and existing buildings together)
    existing: int            # of those, reached by the buildings already on the map
    total: int               # housing cells next to the streets
    gains: list              # cells only each new building reaches
    full: int = 0            # what a building reaches on open ground (the share's 100%)
    covered_mask: np.ndarray = None
    housing_mask: np.ndarray = None
    streets: np.ndarray = None   # helper street cells left after the buildings took theirs


# ── Geometry helpers ─────────────────────────────────────────────────────────

def cells_for_tiles(tiles: int, diagonal: bool) -> int:
    """A length in map tiles as cells: 45° diamonds are 0.5·√2 wide, so a 3-tile house
    is 4 cells (canvas _snap_to_half_sqrt2_count); whole houses stay whole."""
    if not diagonal:
        return tiles
    return (tiles // 3) * 4 + round((tiles % 3) * math.sqrt(2))


def cell_polygon(model: StreetModel, i0, j0, i1, j1) -> list:
    """Canvas grid outline [x, y, …] of the cell rectangle [i0, i1) × [j0, j1)."""
    if not model.diagonal:
        return [i0, j0, i1, j0, i1, j1, i0, j1]
    out = []
    for i, j in ((i0, j0), (i1, j0), (i1, j1), (i0, j1)):
        s, d = model.s0 + i, model.d0 + j
        out += [(s + d) / 2, (s - d) / 2]
    return out


def building_anchor(model: StreetModel, i, j, fw, fh) -> tuple:
    """Canvas anchor (grid_x, grid_y) of a building occupying cells [i, i+fw) × [j, j+fh)."""
    for site in getattr(model, 'slots', None) or ():
        if site.key[1:] == (i, j, fw, fh):
            return site.anchor
    if not model.diagonal:
        return i, j
    cs = model.s0 + i + fw / 2
    cd = model.d0 + j + fh / 2
    half = (fw + fh) / 4
    return (cs + cd) / 2 - half, (cs - cd) / 2 - half


def _rect_sums(mask: np.ndarray, fh: int, fw: int) -> np.ndarray:
    """Number of True cells in every fh × fw window; result[j, i] for the first cell (i, j)."""
    s = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), dtype=np.int32)
    s[1:, 1:] = np.cumsum(np.cumsum(mask, axis=0, dtype=np.int32), axis=1)
    return s[fh:, fw:] - s[:-fh, fw:] - s[fh:, :-fw] + s[:-fh, :-fw]


def _axis_pieces(n: int, offset: int, block: int, width: int) -> tuple:
    """Along one axis: whether each index lies on a street line, and its piece number
    (the line's index and the piece within the line or the block between lines)."""
    period = block + width
    pos = np.arange(n) - offset
    line, inner = np.divmod(pos, period)
    on_line = inner < width
    sub = np.where(on_line, 0, 1 + (inner - width) // width)
    return on_line, line * (block + 1) + sub


def helper_streets(model: StreetModel, spec: GridSpec) -> np.ndarray:
    """The helper grid's street pieces (-1 = none), where the land is free and no
    street lies yet.  Pieces are street-width squares; crossings are one piece."""
    width = model.street_width
    col_on, col_piece = _axis_pieces(model.w, spec.ox, spec.block_w, width)
    row_on, row_piece = _axis_pieces(model.h, spec.oy, spec.block_l, width)
    on = (col_on[None, :] | row_on[:, None]) & model.road_ok & (model.streets < 0)
    # Every combination of a column piece and a row piece is one piece.
    key = (row_piece[:, None].astype(np.int64) - row_piece.min()) * (int(col_piece.max() - col_piece.min()) + 1) \
        + (col_piece[None, :] - col_piece.min())
    labels = np.full(on.shape, -1, dtype=np.int32)
    if on.any():
        _u, inverse = np.unique(key[on], return_inverse=True)
        labels[on] = inverse.astype(np.int32)
    return labels


def best_offset(model: StreetModel, block_w: int, block_l: int) -> tuple:
    """The grid offset with the most complete empty blocks (ties: most housing cells)."""
    width = model.street_width
    pw, pl = block_w + width, block_l + width
    if model.h < block_l or model.w < block_w:
        return 0, 0
    full = _rect_sums(model.house_ok, block_l, block_w) == block_w * block_l
    best, best_key = (0, 0), None
    for ox in range(pw):
        for oy in range(pl):
            blocks = int(full[(oy + width) % pl::pl, (ox + width) % pw::pw].sum())
            houses = int((model.house_ok & (helper_streets(model, GridSpec(block_w, block_l, ox, oy)) < 0)).sum())
            key = (blocks, houses)
            if best_key is None or key > best_key:
                best, best_key = (ox, oy), key
    return best


# ── Street network ───────────────────────────────────────────────────────────

def _scan(road: np.ndarray, houses: np.ndarray, ids: np.ndarray) -> tuple:
    """For every cell, the nearest street to its left in the same row, without crossing
    anything that is neither housing nor street: (street id or -1, distance)."""
    h, w = road.shape
    near = np.full((h, w), -1, dtype=np.int32)
    dist = np.full((h, w), np.inf)
    last_id = np.full(h, -1, dtype=np.int32)
    last_x = np.full(h, -np.inf)
    for x in range(w):
        on_road, on_house = road[:, x], houses[:, x]
        near[:, x] = np.where(on_house, last_id, -1)
        dist[:, x] = np.where(on_house & (last_id >= 0), x - last_x, np.inf)
        blocked = ~on_road & ~on_house
        last_id = np.where(on_road, ids[:, x], np.where(blocked, -1, last_id))
        last_x = np.where(on_road, x, last_x)
    return near, dist


class Network:
    """The street network (helper grid + streets on the map) and the housing cells each
    street serves.  A housing cell is served by its nearest street in a straight line
    within its block, the way a house in that spot would face the street."""

    def __init__(self, model: StreetModel, helper: np.ndarray, helper_cost: int):
        self.model = model
        self.helper_cost = helper_cost
        n_helper = int(helper.max()) + 1 if helper.size and helper.max() >= 0 else 0
        raw = np.where(model.streets >= 0, model.streets.astype(np.int64) + n_helper, helper)
        road = raw >= 0
        self.road = road
        h, w = road.shape
        ids = np.full((h, w), -1, dtype=np.int32)
        if road.any():
            used, inverse = np.unique(raw[road], return_inverse=True)
            ids[road] = inverse.astype(np.int32)
        else:
            used = np.zeros(0, dtype=np.int64)
        self.ids = ids
        n = len(used)
        self.n = n
        self.cost = [helper_cost if u < n_helper else int(model.street_cost.get(int(u - n_helper), DIRT_COST))
                     for u in used.tolist()]
        pairs = [(ids[:, :-1], ids[:, 1:]), (ids[:-1, :], ids[1:, :])]
        if not model.diagonal:
            # Two 1-tile streets touching only at a corner, with no street on either tile
            # beside both, are a staircase step: connected (canvas_widget._corner_step).
            nw, ne, sw, se = ids[:-1, :-1], ids[:-1, 1:], ids[1:, :-1], ids[1:, 1:]
            pairs.append((np.where((ne < 0) & (sw < 0), nw, -1), se))
            pairs.append((np.where((nw < 0) & (se < 0), ne, -1), sw))
        edges = []
        for a, b in pairs:
            both = (a >= 0) & (b >= 0) & (a != b)
            if both.any():
                edges.append(np.stack([a[both], b[both]], axis=1))
        adj = [[] for _ in range(n)]
        if edges:
            e = np.concatenate(edges)
            e = np.unique(np.sort(e, axis=1), axis=0)
            for u, v in e.tolist():
                adj[u].append(v)
                adj[v].append(u)
        self.adj = adj

        houses = model.house_ok & ~road
        scans = [_scan(road, houses, ids)]
        n_r, d_r = _scan(road[:, ::-1], houses[:, ::-1], ids[:, ::-1])
        scans.append((n_r[:, ::-1], d_r[:, ::-1]))
        n_u, d_u = _scan(road.T, houses.T, ids.T)
        scans.append((n_u.T, d_u.T))
        n_d, d_d = _scan(road[::-1].T, houses[::-1].T, ids[::-1].T)
        scans.append((n_d.T[::-1], d_d.T[::-1]))
        nearest = np.minimum.reduce([d for _n, d in scans])
        served = houses & np.isfinite(nearest)
        ty, tx = np.nonzero(served)
        self.tiles_y, self.tiles_x = ty, tx
        self.target_index = np.full((h, w), -1, dtype=np.int32)
        self.target_index[ty, tx] = np.arange(len(ty), dtype=np.int32)
        access = []
        for near, dist in scans:
            pick = near[ty, tx]
            ok = (pick >= 0) & (dist[ty, tx] == nearest[ty, tx])
            access.append(np.where(ok, pick, n))
        self.access = np.array(access, dtype=np.int32)    # access[k, t]: a nearest street of t (n = none)
        self.total = len(ty)

    def reach(self, starts, blocked: frozenset = frozenset(), extra: Optional[dict] = None) -> np.ndarray:
        """Streets within street range of the start streets (bool, length n + 1).  extra:
        range units already used before a start street (a slot building's access street)."""
        budget = int(round(self.model.street_range * UNITS_PER_PIECE))
        cost, adj = self.cost, self.adj
        dist = {}
        heap = []
        for s in starts:
            if s in blocked:
                continue
            c = cost[s] + (extra or {}).get(s, 0)
            if c <= budget and c < dist.get(s, budget + 1):
                dist[s] = c
                heap.append((c, s))
        heapq.heapify(heap)
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u]:
                continue
            for v in adj[u]:
                nd = d + cost[v]
                if nd <= budget and nd < dist.get(v, budget + 1) and v not in blocked:
                    dist[v] = nd
                    heapq.heappush(heap, (nd, v))
        out = np.zeros(self.n + 1, dtype=bool)
        if dist:
            out[np.fromiter(dist.keys(), dtype=np.int32, count=len(dist))] = True
        return out

    def covered_by(self, reached: np.ndarray) -> np.ndarray:
        """Indices of the housing cells the reached streets serve."""
        return np.flatnonzero(reached[self.access].any(axis=0))

    def streets_around(self, cells) -> list:
        """Street ids touching a footprint edge to edge."""
        cells = set(cells)
        h, w = self.ids.shape
        out = set()
        for x, y in cells:
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if (nx, ny) not in cells and 0 <= nx < w and 0 <= ny < h and self.ids[ny, nx] >= 0:
                    out.add(int(self.ids[ny, nx]))
        return sorted(out)

    def under(self, x, y, fw, fh) -> list:
        """Street ids (partly) under a footprint: the building takes them out."""
        part = self.ids[y:y + fh, x:x + fw]
        return np.unique(part[part >= 0]).tolist()

    def housing_under(self, x, y, fw, fh) -> np.ndarray:
        part = self.target_index[y:y + fh, x:x + fw]
        return part[part >= 0]

    def _at(self, grid, cells) -> np.ndarray:
        h, w = grid.shape
        pts = [(x, y) for x, y in cells if 0 <= x < w and 0 <= y < h]
        if not pts:
            return np.zeros(0, dtype=np.int32)
        xs, ys = np.array(pts).T
        part = grid[ys, xs]
        return np.unique(part[part >= 0])

    def under_cells(self, cells) -> list:
        return self._at(self.ids, cells).tolist()

    def housing_under_cells(self, cells) -> np.ndarray:
        return self._at(self.target_index, cells)

    def slot_access(self, cells, blocked: frozenset = frozenset()) -> tuple:
        """A slot building on the mountain needs a street to its edge: the nearest streets
        it reaches over free land, with the range units the access street uses
        ({street id: units}), and the access street's cells.  Empty if none is in reach."""
        model = self.model
        cellset = set(cells)
        h, w = self.ids.shape
        width = model.street_width
        steps, parent = {}, {}
        hits = {}                   # street id -> (free cells crossed, last free cell or None)
        queue = deque()

        def visit(x, y, k, prev):
            if (x, y) in cellset or not (0 <= x < w and 0 <= y < h):
                return
            sid = int(self.ids[y, x])
            if sid >= 0:
                if sid not in blocked and sid not in hits:
                    hits[sid] = (k, prev)
            elif model.road_ok[y, x] and (x, y) not in steps and k < ACCESS_MAX:
                steps[(x, y)] = k + 1
                parent[(x, y)] = prev
                queue.append((x, y))

        for x, y in cells:
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                visit(nx, ny, 0, None)
        while queue:
            x, y = queue.popleft()
            if hits and steps[(x, y)] > min(k for k, _p in hits.values()):
                break
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                visit(nx, ny, steps[(x, y)], (x, y))
        if not hits:
            return {}, []
        kmin = min(k for k, _p in hits.values())
        found = {sid: int(math.ceil(k / width)) * self.helper_cost for sid, (k, _p) in hits.items() if k == kmin}
        end = next(p for k, p in hits.values() if k == kmin)
        path = []
        while end is not None:
            path.append(end)
            end = parent.get(end)
        if path and width > 1:      # a 45° street is two cells wide
            path = sorted({(x + dx, y + dy) for x, y in path for dx in (0, 1) for dy in (0, 1)
                           if (x + dx, y + dy) not in cellset and 0 <= x + dx < w and 0 <= y + dy < h
                           and model.road_ok[y + dy, x + dx]})
        return found, path


def _rect_cells(x, y, fw, fh) -> list:
    return [(x + dx, y + dy) for dy in range(fh) for dx in range(fw)]


# ── Search ───────────────────────────────────────────────────────────────────

class _Candidate:
    __slots__ = ('rot', 'x', 'y', 'fw', 'fh', 'cover', 'under')

    def __init__(self, rot, x, y, fw, fh, cover, under):
        self.rot, self.x, self.y, self.fw, self.fh = rot, x, y, fw, fh
        self.cover = cover          # housing cell indices it reaches (not the ones under it)
        self.under = under          # housing cell indices under it

    def key(self):
        return self.rot, self.x, self.y

    def overlaps(self, other) -> bool:
        return (self.x < other.x + other.fw and other.x < self.x + self.fw
                and self.y < other.y + other.fh and other.y < self.y + self.fh)


class _Planner:
    def __init__(self, model: StreetModel, spec: GridSpec, net: Network):
        self.model, self.spec, self.net = model, spec, net
        self.cache = {}
        self.fits = {}
        for rot, fw, fh in model.shapes:
            if fh <= model.h and fw <= model.w:
                self.fits[rot] = (_rect_sums(model.pb_ok, fh, fw) == fw * fh, fw, fh)

    def fits_at(self, rot, x, y) -> bool:
        fit, _fw, _fh = self.fits[rot]
        return 0 <= y < fit.shape[0] and 0 <= x < fit.shape[1] and bool(fit[y, x])

    def candidate(self, rot, x, y) -> Optional[_Candidate]:
        key = (rot, x, y)
        if key in self.cache:
            return self.cache[key]
        cand = None
        if rot in self.fits and self.fits_at(rot, x, y):
            _fit, fw, fh = self.fits[rot]
            net = self.net
            starts = net.streets_around(_rect_cells(x, y, fw, fh))
            if starts:
                reached = net.reach(starts, frozenset(net.under(x, y, fw, fh)))
                under = net.housing_under(x, y, fw, fh)
                cover = np.setdiff1d(net.covered_by(reached), under, assume_unique=True)
                if len(cover):
                    cand = _Candidate(rot, x, y, fw, fh, cover, under)
        self.cache[key] = cand
        return cand

    def aligned_positions(self) -> list:
        """Footprints flush with a street line on each axis (both sides), every block."""
        spec, model = self.spec, self.model
        width = model.street_width
        pw, pl = spec.block_w + width, spec.block_l + width
        out = []
        for rot, (fit, fw, fh) in self.fits.items():
            xs, ys = set(), set()
            for k in range(-1, model.w // pw + 2):
                line = spec.ox + k * pw
                xs.update((line + width, line - fw))
            for k in range(-1, model.h // pl + 2):
                line = spec.oy + k * pl
                ys.update((line + width, line - fh))
            xs = sorted(x for x in xs if 0 <= x < fit.shape[1])
            ys = sorted(y for y in ys if 0 <= y < fit.shape[0])
            for y in ys:
                for x in xs:
                    if fit[y, x]:
                        out.append((rot, x, y))
        return out


def _gain(cand: _Candidate, counts: np.ndarray, taken: np.ndarray) -> int:
    """New housing cells a candidate adds: reached, not reached yet, not built over."""
    return int(np.count_nonzero((counts[cand.cover] == 0) & ~taken[cand.cover]))


def make_network(model: StreetModel, spec: GridSpec) -> Network:
    return Network(model, helper_streets(model, spec), PAVED_COST if spec.paved else DIRT_COST)


def plan_public(model: StreetModel, spec: GridSpec, budget: float = 6.0, min_share: float = DEFAULT_MIN_SHARE,
                seed: int = 0, stop: Callable[[], bool] = lambda: False,
                progress: Callable[[str, float], None] = lambda msg, frac: None,
                start: Optional[list] = None) -> PublicPlan:
    """Reach as much housing as possible with as few buildings as possible: every
    building must add at least min_share % of what a building reaches on open ground.
    start (a previous plan's buildings) continues improving it."""
    if getattr(model, 'slots', None) is not None:
        return plan_slots(model, spec, min_share, stop, progress)
    rng = random.Random(seed)
    t0 = time.monotonic()
    deadline = t0 + budget
    net = make_network(model, spec)
    planner = _Planner(model, spec, net)
    counts = np.zeros(net.total + 1, dtype=np.int32)     # buildings reaching each housing cell
    taken = np.zeros(net.total + 1, dtype=bool)          # housing cells under a new building

    existing = np.zeros(net.total, dtype=bool)
    for cells in model.sources:
        starts = net.streets_around(cells)
        if starts:
            existing[net.covered_by(net.reach(starts))] = True
    counts[np.flatnonzero(existing)] += 1      # like a building that never moves

    # 1. Every aligned position (as many as the time allows, in random order).
    positions = planner.aligned_positions()
    rng.shuffle(positions)
    pool = []
    share_end = t0 + budget * 0.5
    for k, pos in enumerate(positions):
        if stop():
            break
        if k % 20 == 0:
            progress(f"Measuring the street range of {len(positions)} positions…", 0.7 * k / max(1, len(positions)))
            if time.monotonic() > share_end and len(pool) >= 8:
                break
        cand = planner.candidate(*pos)
        if cand is not None:
            pool.append(cand)
    full = int(np.percentile([len(c.cover) for c in pool], FULL_PERCENTILE)) if pool else 0
    min_new = max(1, int(math.ceil(full * min_share / 100)))

    chosen = []

    def take(c):
        chosen.append(c)
        counts[c.cover] += 1
        taken[c.under] = True

    def drop(c):
        chosen.remove(c)
        counts[c.cover] -= 1
        taken[c.under] = False
        for other in chosen:      # cells still under another building stay taken
            taken[other.under] = True

    def own_gain(c) -> int:
        counts[c.cover] -= 1
        g = _gain(c, counts, taken)
        counts[c.cover] += 1
        return g

    for b in start or []:
        c = planner.candidate(b[0], b[1], b[2])
        if c is not None and not any(c.overlaps(o) for o in chosen):
            take(c)

    # 2. Greedy: the candidate adding the most new cells, until the gain gets too small.
    #    Gains only shrink as buildings are added, so stale heap entries are re-checked lazily.
    def greedy():
        heap = [(-len(c.cover), i) for i, c in enumerate(pool)]
        heapq.heapify(heap)
        while heap and not stop():
            _neg, i = heapq.heappop(heap)
            c = pool[i]
            if any(c.overlaps(o) for o in chosen):
                continue
            g = _gain(c, counts, taken)
            if heap and g < -heap[0][0]:
                heapq.heappush(heap, (-g, i))
                continue
            if g < min_new:
                break
            take(c)

    def relocate(c) -> bool:
        """Move c where it adds most given the others.  True if it moved."""
        drop(c)
        others = list(chosen)
        best, best_g = c, _gain(c, counts, taken)
        reach_x = max(spec.block_w, spec.block_l) + model.street_width
        tries = [(c.rot, c.x + dx, c.y + dy) for dx in range(-reach_x, reach_x + 1)
                 for dy in range(-reach_x, reach_x + 1) if (dx or dy) and rng.random() < 0.3]
        tries += [(rot, c.x, c.y) for rot in planner.fits if rot != c.rot]
        tries += [p.key() for p in rng.sample(pool, min(len(pool), 12))]
        for pos in tries:
            if time.monotonic() > deadline or stop():
                break
            alt = planner.candidate(*pos)
            if alt is None or any(alt.overlaps(o) for o in others):
                continue
            g = _gain(alt, counts, taken)
            if g > best_g:
                best, best_g = alt, g
        take(best)
        return best is not c

    greedy()
    progress("Improving the positions…", 0.75)

    # 3. Local search until the time is up: move each building where it adds most;
    #    drop the weakest if the others, moved, make it fall below the share (one
    #    building fewer reaching nearly as much); refill.
    rounds = 0
    while time.monotonic() < deadline and not stop():
        rounds += 1
        moved = False
        for c in list(chosen):
            if time.monotonic() > deadline or stop():
                break
            if c in chosen:
                moved |= relocate(c)
        for c in sorted(chosen, key=own_gain):
            if own_gain(c) < min_new:
                drop(c)
                moved = True
        before = len(chosen)
        greedy()
        moved |= len(chosen) != before
        # Try one building fewer: take out the weakest, let the others move into the gap.
        if len(chosen) > 1 and time.monotonic() < deadline:
            weakest = min(chosen, key=own_gain)
            snapshot = [(c.rot, c.x, c.y) for c in chosen]
            covered_before = int(np.count_nonzero((counts[:net.total] > 0) & ~taken[:net.total]))
            drop(weakest)
            for c in sorted(chosen, key=lambda c: (c.x - weakest.x) ** 2 + (c.y - weakest.y) ** 2)[:4]:
                if time.monotonic() > deadline or stop():
                    break
                if c in chosen:
                    relocate(c)
            covered_after = int(np.count_nonzero((counts[:net.total] > 0) & ~taken[:net.total]))
            if covered_before - covered_after >= min_new:
                # Not worth it: back to the layout before.
                for c in list(chosen):
                    drop(c)
                for key in snapshot:
                    take(planner.candidate(*key))
            else:
                moved = True
        progress("Improving the positions…", min(0.99, 0.75 + 0.25 * (time.monotonic() - t0) / budget))
        if not moved and rounds > 2:
            break

    # 4. Exact result (all buildings take their cells out of the streets at once); a
    #    building that adds too little there goes.
    plan = evaluate(model, spec, [(c.rot, c.x, c.y, c.fw, c.fh) for c in chosen], net)
    while plan.buildings and min(plan.gains) < min_new:
        weakest = plan.gains.index(min(plan.gains))
        plan = evaluate(model, spec, plan.buildings[:weakest] + plan.buildings[weakest + 1:], net)
    plan.full = full
    return plan


def _slot_site(model: StreetModel, b) -> Optional[SlotSite]:
    for site in getattr(model, 'slots', None) or ():
        if site.key[1:] == tuple(b[1:]):
            return site
    return None


def plan_slots(model: StreetModel, spec: GridSpec, min_share: float = DEFAULT_MIN_SHARE,
               stop: Callable[[], bool] = lambda: False,
               progress: Callable[[str, float], None] = lambda msg, frac: None) -> PublicPlan:
    """Slot buildings: which of the island's free slots to use so that they reach the most
    housing, each over a short access street to the helper grid.  A slot must add at
    least min_share % of what the best-placed slots reach.  Always-spawning (fixed) slots
    are used first; random slots only add what those can't reach (on a savegame island
    only its real slots are left, all fixed)."""
    net = make_network(model, spec)
    existing = np.zeros(net.total, dtype=bool)
    for cells in model.sources:
        starts = net.streets_around(cells)
        if starts:
            existing[net.covered_by(net.reach(starts))] = True
    pool = []
    for k, site in enumerate(model.slots):
        if stop():
            break
        progress(f"Measuring the street range of {len(model.slots)} positions…", 0.9 * k / max(1, len(model.slots)))
        blocked = frozenset(net.under_cells(site.cells))
        found, _path = net.slot_access(site.cells, blocked)
        if found:
            cover = np.setdiff1d(net.covered_by(net.reach(list(found), blocked, found)),
                                 net.housing_under_cells(site.cells), assume_unique=True)
            if len(cover):
                pool.append((site, cover))
    full = int(np.percentile([len(c) for _s, c in pool], FULL_PERCENTILE)) if pool else 0
    min_new = max(1, int(math.ceil(full * min_share / 100)))
    reached = existing.copy()
    chosen = []
    for fixed in (True, False):
        group = [(s, c) for s, c in pool if s.fixed == fixed]
        while group and not stop():
            gains = [int(np.count_nonzero(~reached[c])) for _s, c in group]
            best = int(np.argmax(gains))
            if gains[best] < min_new:
                break
            site, cover = group.pop(best)
            chosen.append(site)
            reached[cover] = True
    plan = evaluate(model, spec, [site.key for site in chosen], net)
    while plan.buildings and min(plan.gains) < min_new:
        weakest = plan.gains.index(min(plan.gains))
        plan = evaluate(model, spec, plan.buildings[:weakest] + plan.buildings[weakest + 1:], net)
    plan.full = full
    return plan


def evaluate(model: StreetModel, spec: GridSpec, buildings: list, net: Optional[Network] = None) -> PublicPlan:
    """Exact result of a plan: all new buildings take their cells out of the streets and
    the housing together, then each one's street range is measured."""
    if net is None:
        net = make_network(model, spec)
    blocked = set()
    under = np.zeros(net.total, dtype=bool)
    sites = [_slot_site(model, b) for b in buildings]
    for (_rot, x, y, fw, fh), site in zip(buildings, sites):
        if site is not None:
            blocked.update(net.under_cells(site.cells))
            under[net.housing_under_cells(site.cells)] = True
        else:
            blocked.update(net.under(x, y, fw, fh))
            under[net.housing_under(x, y, fw, fh)] = True
    blocked = frozenset(blocked)
    paths = []
    existing = np.zeros(net.total, dtype=bool)
    for cells in model.sources:
        starts = net.streets_around(cells)
        if starts:
            existing[net.covered_by(net.reach(starts, blocked))] = True
    per = []
    for (_rot, x, y, fw, fh), site in zip(buildings, sites):
        cov = np.zeros(net.total, dtype=bool)
        if site is not None:
            found, path = net.slot_access(site.cells, blocked)
            paths.append(path)
            if found:
                cov[net.covered_by(net.reach(list(found), blocked, found))] = True
        else:
            starts = net.streets_around(_rect_cells(x, y, fw, fh))
            cov[net.covered_by(net.reach(starts, blocked))] = True
        per.append(cov & ~under)
    existing &= ~under
    covered = existing.copy()
    for cov in per:
        covered |= cov
    gains = []
    for i, cov in enumerate(per):
        rest = existing.copy()
        for j, other in enumerate(per):
            if j != i:
                rest |= other
        gains.append(int((cov & ~rest).sum()))
    h, w = net.ids.shape
    covered_mask = np.zeros((h, w), dtype=bool)
    housing_mask = np.zeros((h, w), dtype=bool)
    housing_mask[net.tiles_y, net.tiles_x] = ~under
    covered_mask[net.tiles_y, net.tiles_x] = covered
    streets = helper_streets(model, spec) >= 0
    for (_rot, x, y, fw, fh), site in zip(buildings, sites):
        if site is None:
            streets[y:y + fh, x:x + fw] = False
    for path in paths:          # the slot buildings' access streets
        for x, y in path:
            streets[y, x] = True
    return PublicPlan(buildings=list(buildings), covered=int(covered.sum()), existing=int(existing.sum()),
                      total=int((~under).sum()), gains=gains, covered_mask=covered_mask,
                      housing_mask=housing_mask, streets=streets)
