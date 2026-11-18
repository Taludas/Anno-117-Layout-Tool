"""
Anno 117 Layout Tool - marsh drainage (Albion) and watering (Aegyptus) optimizer.

Game rules (assets.xml, IrrigationConfig - Celtic / - Egypt, spread rule EulerDist):
  * Every canal tile (Drainage Channel, Water Channel) drains/waters the tiles within
    CANAL_SPREAD (8) of it (Source_Canal), its own tile included.
  * A source fills at most its PipeFillCapacity canal tiles (Sluice Gate and Water Basin:
    75, plus techs/items).  Connected networks add up their sources' capacities.
  * A channel leaves its source at the middle tile of a 3-tile side (user rule): the
    Sluice Gate (3×3) has four, the Water Basin (8×3) two (its ends).
  * The Aegyptian Cistern waters the tiles within CISTERN_SPREAD (15) of its footprint
    (Source_Building_Large) and needs RequiredAqueductWater 20 from an aqueduct; a Noria
    (on the coast) supplies WaterVolumeSupply 100, so it feeds five cisterns.

Channels and aqueducts run on a node grid (see NodeGrid): map tiles on the 90° grid,
2 × 2-cell diamond pieces of the canvas' 45° grid otherwise.  Nodes are 4-connected.

Toolkit-neutral (numpy); the canvas builds the grids and checks every placement.
"""
import heapq
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

CANAL_SPREAD = 8
CISTERN_SPREAD = 15
CHANNEL_CAPACITY = 75
NORIA_WATER = 100
CISTERN_WATER = 20
CISTERNS_PER_NORIA = NORIA_WATER // CISTERN_WATER
NORIA_COST = 12          # a new Noria weighs like this many aqueduct pieces when connecting
LAYER_CLASSES = ((0, 0), (1, 0), (0, 1), (1, 1))   # 45° piece classes, see NodeGrid
DEFAULT_MIN_SHARE = 25      # % of the best Water Basin's area each further one must add (cisterns: 50 in the dialog)
TURN_COST = 1.5             # a bend counts like this much extra channel when comparing extensions
NEAR_SEARCH = 24            # pieces a channel step looks ahead before searching its whole reach
OTHER_CLASS_GAP = 3         # 45°: cells kept free beside a channel for pieces of other classes
SAVED_PIECE_TILES = 4       # cisterns: an aqueduct piece saved by moving a cistern is worth this many watered tiles
DEFAULT_MIN_PER_PIECE = 6   # new tiles each channel piece must add on average (no redundant parallels)


# ── Areas ────────────────────────────────────────────────────────────────────

def disc_offsets(radius: float, corner: bool = False) -> list:
    """(dx, dy) of the tiles whose centre lies within radius of a reference point: the
    centre of tile (0, 0), or with corner=True the grid point (0, 0) (its top left corner)."""
    r = int(math.ceil(radius)) + 1
    out = []
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            ox, oy = (dx + 0.5, dy + 0.5) if corner else (dx, dy)
            if ox * ox + oy * oy <= radius * radius + 1e-9:
                out.append((dx, dy))
    return out


def shift_sum(mask: np.ndarray, offsets: list, out_shape: tuple = None, as_bool: bool = False) -> np.ndarray:
    """out[y, x] = Σ mask[y + dy, x + dx] over the offsets (outside the mask counts 0).
    out_shape may be one larger than mask (grid points instead of tiles)."""
    h, w = mask.shape
    oh, ow = out_shape or (h, w)
    pad = max(max(abs(dx), abs(dy)) for dx, dy in offsets) + 1
    big = np.zeros((h + 2 * pad + 1, w + 2 * pad + 1), dtype=bool if as_bool else np.int32)
    big[pad:pad + h, pad:pad + w] = mask
    out = np.zeros((oh, ow), dtype=bool if as_bool else np.int32)
    for dx, dy in offsets:
        part = big[pad + dy:pad + dy + oh, pad + dx:pad + dx + ow]
        if as_bool:
            out |= part
        else:
            out += part
    return out


def spread_from(shape: tuple, tile_seeds: np.ndarray = None, corner_seeds: np.ndarray = None,
                radius: float = CANAL_SPREAD) -> np.ndarray:
    """Tiles within radius of any seed: seeds on tile centres (h, w) and/or on grid points
    (h + 1, w + 1).  The inverse of shift_sum: spreading = summing over mirrored offsets."""
    h, w = shape
    out = np.zeros((h, w), dtype=bool)
    if tile_seeds is not None and tile_seeds.any():
        out |= shift_sum(tile_seeds, [(-dx, -dy) for dx, dy in disc_offsets(radius)], (h, w), as_bool=True)
    if corner_seeds is not None and corner_seeds.any():
        # point (X, Y) reaches tile (X + dx, Y + dy) -> tile (x, y) is reached from point (x - dx, y - dy)
        offs = disc_offsets(radius, corner=True)
        out |= shift_sum(corner_seeds, [(-dx, -dy) for dx, dy in offs], (h, w), as_bool=True)
    return out


# ── Node grid ────────────────────────────────────────────────────────────────

@dataclass
class NodeGrid:
    """Where channel/aqueduct pieces can go.  Node (a, b) is flat id b * nx + a.

    Occupancy is kept in the grid's own units: map tiles on the 90° grid, diamond cells
    on the 45° grid (a 45° building takes exactly its cells there, a 90° one every cell
    on its tiles).  Building footprints and exits are given as unit masks."""
    ok: np.ndarray           # bool (ny, nx): the piece may be built
    units: np.ndarray        # int32 (ny, nx, k): flat unit ids the piece occupies, -1 padding
    ref_x: np.ndarray        # int32 (ny, nx): spread reference: tile x, or grid point x if corner
    ref_y: np.ndarray
    corner: np.ndarray       # bool (ny, nx): the piece centre is a grid point, not a tile centre
    tile_shape: tuple        # (h, w) of the map tile grid
    unit_shape: tuple        # (h, w) of the unit grid
    unit_tiles: np.ndarray = None   # 45°: int32 (units, 2) the two tiles of each cell (-1 outside)
    diagonal: bool = False
    frame: tuple = None      # 45°: (s0, d0): layer k, piece (a, b) is cells (2a + pi, 2b + pj) + 2 × 2
    layer_ny: int = 0        # 45°: rows per layer; the four piece classes (pi, pj) are stacked
                             # (LAYER_CLASSES order) and only connect within a layer

    def copy(self) -> 'NodeGrid':
        g = NodeGrid(self.ok.copy(), self.units, self.ref_x, self.ref_y, self.corner, self.tile_shape,
                     self.unit_shape, self.unit_tiles, self.diagonal, self.frame, self.layer_ny)
        g._csr = getattr(self, '_csr', None)
        g._tile_csr = getattr(self, '_tile_csr', None)
        g._moves = getattr(self, '_moves', None)
        return g

    @property
    def ny(self):
        return self.ok.shape[0]

    @property
    def nx(self):
        return self.ok.shape[1]

    def move_table(self) -> list:
        """Per layer: the connected neighbours as (layer, db, da).  90°: the 4 tiles beside.
        45°: the 4 pieces of the same class sharing a whole edge, so a channel runs in
        straight lines like a street.  (Pieces of other classes offset by (2, 1) cells
        share half an edge, which the canvas accepts, but the result is a staircase:
        user, 2026-11-16 — not a connection.)"""
        table = getattr(self, '_moves', None)
        if table is None:
            if not self.layer_ny:
                table = [[(0, 0, 1), (0, 0, -1), (0, 1, 0), (0, -1, 0)]]
            else:
                cell_moves = [(2, 0), (-2, 0), (0, 2), (0, -2)]
                table = []
                for pi, pj in LAYER_CLASSES:
                    row = []
                    for di, dj in cell_moves:
                        qi, qj = (pi + di) % 2, (pj + dj) % 2
                        row.append((LAYER_CLASSES.index((qi, qj)), (pj + dj - qj) // 2, (pi + di - qi) // 2))
                    table.append(row)
            self._moves = table
        return table

    def neighbours(self, n: int):
        nx = self.nx
        lny = self.layer_ny or self.ny
        layer, rest = divmod(n, lny * nx)
        b, a = divmod(rest, nx)
        for lay, db, da in self.move_table()[layer]:
            b2, a2 = b + db, a + da
            if 0 <= b2 < lny and 0 <= a2 < nx:
                yield (lay * lny + b2) * nx + a2

    def to_units(self, tile_mask: np.ndarray) -> np.ndarray:
        """The units lying on any tile of the mask."""
        if self.unit_tiles is None:
            return tile_mask
        flat = np.concatenate([tile_mask.ravel(), [False]])
        return flat[self.unit_tiles].any(axis=-1).reshape(self.unit_shape)

    def touching(self, unit_mask: np.ndarray) -> np.ndarray:
        """bool (ny, nx): pieces on any unit of the mask."""
        flat = np.concatenate([unit_mask.ravel(), [False]])
        return flat[self.units].any(axis=-1)

    def block(self, tile_mask: np.ndarray):
        """Pieces on these tiles can't be built any more."""
        self.ok &= ~self.touching(self.to_units(tile_mask))

    def block_units(self, unit_mask: np.ndarray):
        self.ok &= ~self.touching(unit_mask)

    def access(self, footprint: np.ndarray, at: np.ndarray = None) -> list:
        """Free pieces that connect to a footprint (unit masks): on a unit of `at` (default:
        the units beside the footprint, edge to edge) and on none of the footprint itself."""
        if at is None:
            at = np.zeros_like(footprint)
            at[1:, :] |= footprint[:-1, :]
            at[:-1, :] |= footprint[1:, :]
            at[:, 1:] |= footprint[:, :-1]
            at[:, :-1] |= footprint[:, 1:]
            at &= ~footprint
        hit = self.touching(at) & ~self.touching(footprint) & self.ok
        return np.flatnonzero(hit.ravel()).tolist()

    def pieces_on(self, unit_ids) -> np.ndarray:
        """Pieces lying on any of these units."""
        if getattr(self, '_csr', None) is None:
            flat = self.units.reshape(-1, self.units.shape[-1])
            k = flat.shape[1]
            ids = flat.ravel()
            owner = np.repeat(np.arange(flat.shape[0]), k)
            keep = ids >= 0
            ids, owner = ids[keep], owner[keep]
            order = np.argsort(ids, kind='stable')
            self._csr = (ids[order], owner[order])
        ids, owner = self._csr
        unit_ids = np.asarray(unit_ids, dtype=ids.dtype)
        if not len(unit_ids):
            return np.zeros(0, dtype=np.int64)
        lo = np.searchsorted(ids, unit_ids, 'left')
        hi = np.searchsorted(ids, unit_ids, 'right')
        parts = [owner[a:b] for a, b in zip(lo, hi)]
        return np.unique(np.concatenate(parts)) if parts else np.zeros(0, dtype=np.int64)

    def units_of_tiles(self, tile_ids) -> np.ndarray:
        """Unit ids on these map tiles (the tiles themselves on the 90° grid)."""
        tile_ids = np.asarray(tile_ids, dtype=np.int64)
        if self.unit_tiles is None:
            return tile_ids
        if getattr(self, '_tile_csr', None) is None:
            ut = self.unit_tiles
            ids = ut.ravel()
            cells = np.repeat(np.arange(ut.shape[0]), ut.shape[1])
            keep = ids >= 0
            order = np.argsort(ids[keep], kind='stable')
            self._tile_csr = (ids[keep][order], cells[keep][order])
        ids, cells = self._tile_csr
        lo = np.searchsorted(ids, tile_ids, 'left')
        hi = np.searchsorted(ids, tile_ids, 'right')
        parts = [cells[a:b] for a, b in zip(lo, hi)]
        return np.unique(np.concatenate(parts)) if parts else np.zeros(0, dtype=np.int64)

    def access_tiles(self, tile_ids) -> list:
        """Free pieces beside a building given by its tile ids: on a tile next to it (edge
        to edge) and on none of its own tiles' units."""
        h, w = self.tile_shape
        fp = set(int(t) for t in tile_ids)
        ring = set()
        for t in fp:
            y, x = divmod(t, w)
            for nx_, ny_ in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx_ < w and 0 <= ny_ < h and ny_ * w + nx_ not in fp:
                    ring.add(ny_ * w + nx_)
        return self.access_ids(self.units_of_tiles(sorted(fp)), self.units_of_tiles(sorted(ring)))

    def access_ids(self, footprint_ids, at_ids) -> list:
        """access() for small unit id lists (fast for many candidate buildings)."""
        cand = self.pieces_on(at_ids)
        if not len(cand):
            return []
        cand = cand[self.ok.ravel()[cand]]
        units = self.units.reshape(-1, self.units.shape[-1])[cand]
        clash = np.isin(units, np.asarray(footprint_ids)).any(axis=-1)
        return cand[~clash].tolist()

    def node_units_mask(self, nodes) -> np.ndarray:
        h, w = self.unit_shape
        mask = np.zeros(h * w + 1, dtype=bool)
        if len(nodes):
            u = self.units.reshape(-1, self.units.shape[-1])[list(nodes)]
            mask[u.ravel()] = True
        mask[-1] = False
        return mask[:-1].reshape(h, w)

    def node_tiles_mask(self, nodes) -> np.ndarray:
        units = self.node_units_mask(nodes)
        if self.unit_tiles is None:
            return units
        h, w = self.tile_shape
        mask = np.zeros(h * w + 1, dtype=bool)
        mask[self.unit_tiles[units.ravel()].ravel()] = True
        mask[-1] = False
        return mask[:-1].reshape(h, w)


class _Cover:
    """Target tiles a piece reaches, and how many still uncovered tiles each piece would add."""

    def __init__(self, grid: NodeGrid, targets: np.ndarray, radius: float):
        self.grid, self.targets, self.radius = grid, targets, radius
        h, w = targets.shape
        self.h, self.w = h, w
        self.offs_tile = disc_offsets(radius)
        self.offs_corner = disc_offsets(radius, corner=True)
        self.uncovered = targets.copy()
        self.cache = {}
        self._gain = None

    def cover(self, n: int) -> np.ndarray:
        """Flat target tile ids within reach of piece n."""
        c = self.cache.get(n)
        if c is None:
            g = self.grid
            b, a = divmod(n, g.nx)
            x0, y0 = int(g.ref_x[b, a]), int(g.ref_y[b, a])
            offs = self.offs_corner if g.corner[b, a] else self.offs_tile
            xs = np.array([x0 + dx for dx, dy in offs])
            ys = np.array([y0 + dy for dx, dy in offs])
            inside = (xs >= 0) & (xs < self.w) & (ys >= 0) & (ys < self.h)
            xs, ys = xs[inside], ys[inside]
            keep = self.targets[ys, xs]
            c = (ys[keep] * self.w + xs[keep]).astype(np.int64)
            self.cache[n] = c
        return c

    def new_count(self, nodes) -> int:
        ids = [self.cover(n) for n in nodes]
        if not ids:
            return 0
        u = np.unique(np.concatenate(ids))
        return int(self.uncovered.ravel()[u].sum())

    def take(self, nodes):
        flat = self.uncovered.ravel()
        changed = []
        for n in nodes:
            c = self.cover(n)
            flat[c] = False
            changed.append(c)
        if self._gain is not None and changed:
            ids = np.concatenate(changed)
            if len(ids):
                ys, xs = np.divmod(ids, self.w)
                self._update(int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)

    def _sums(self, x0, y0, x1, y1):
        """tile and corner sums for the window [x0, x1) × [y0, y1) (tile) / +1 (corner)."""
        r = int(math.ceil(self.radius)) + 2
        wx0, wy0 = max(0, x0 - r), max(0, y0 - r)
        wx1, wy1 = min(self.w, x1 + r), min(self.h, y1 + r)
        part = self.uncovered[wy0:wy1, wx0:wx1]
        tile = shift_sum(part, self.offs_tile)
        corner = shift_sum(part, self.offs_corner, (part.shape[0] + 1, part.shape[1] + 1))
        return wx0, wy0, tile, corner

    def _update(self, x0, y0, x1, y1):
        """Recompute the sums where tiles in [x0, x1) × [y0, y1) changed."""
        r = int(math.ceil(self.radius)) + 1
        ax0, ay0 = max(0, x0 - r), max(0, y0 - r)
        ax1, ay1 = min(self.w, x1 + r), min(self.h, y1 + r)
        wx0, wy0, tile, corner = self._sums(ax0, ay0, ax1, ay1)
        self._tile[ay0:ay1, ax0:ax1] = tile[ay0 - wy0:ay1 - wy0, ax0 - wx0:ax1 - wx0]
        self._corner[ay0:ay1 + 1, ax0:ax1 + 1] = corner[ay0 - wy0:ay1 + 1 - wy0, ax0 - wx0:ax1 + 1 - wx0]
        g = self.grid
        sel = (g.ref_x >= ax0 - 1) & (g.ref_x <= ax1) & (g.ref_y >= ay0 - 1) & (g.ref_y <= ay1)
        self._gain[sel] = self._lookup()[sel]

    def _lookup(self) -> np.ndarray:
        g = self.grid
        rx = np.clip(g.ref_x, 0, self.w)
        ry = np.clip(g.ref_y, 0, self.h)
        t = self._tile[np.clip(ry, 0, self.h - 1), np.clip(rx, 0, self.w - 1)]
        c = self._corner[ry, rx]
        return np.where(g.corner, c, t)

    def gain(self) -> np.ndarray:
        """Uncovered target tiles each piece would reach on its own (ny, nx); pieces that
        can't be built get 0 at use (ok is checked by the caller)."""
        if self._gain is None:
            self._tile = shift_sum(self.uncovered, self.offs_tile)
            self._corner = shift_sum(self.uncovered, self.offs_corner, (self.h + 1, self.w + 1))
            self._gain = self._lookup()
        return self._gain


# ── Channel networks ─────────────────────────────────────────────────────────

@dataclass
class Source:
    capacity: int            # canal pieces this source fills
    exits: list              # flat piece ids where its channel may start
    label: str = ''
    building: tuple = None   # (guid, gx, gy, rot) to build with the plan, None if it stands already
    footprint: np.ndarray = None   # flat tile ids of the source building


@dataclass
class ChannelPlan:
    nodes: list              # flat piece ids of the channel
    sources: list            # Source per source, in plan order
    used: list               # pieces each source's network uses (merged networks: shared, shown once)
    networks: list           # lists of source indices joined into one network
    covered: int             # target tiles drained/watered (existing channels included)
    total: int               # target tiles
    covered_mask: np.ndarray = None
    target_mask: np.ndarray = None
    owner: dict = None       # piece -> source index of its network


class _Networks:
    def __init__(self, sources: list):
        self.parent = list(range(len(sources)))
        self.cap = [s.capacity for s in sources]
        self.used = [0] * len(sources)
        self.exits = [list(s.exits) for s in sources]
        self.exit_owner = {}
        for i, s in enumerate(sources):
            for e in s.exits:
                self.exit_owner.setdefault(e, []).append(i)
        self.connected = [False] * len(sources)   # its channel has started

    def root(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def remaining(self, r) -> int:
        return self.cap[r] - self.used[r]

    def merge(self, a, b) -> int:
        a, b = self.root(a), self.root(b)
        if a == b:
            return a
        self.parent[b] = a
        self.cap[a] += self.cap[b]
        self.used[a] += self.used[b]
        self.exits[a] += self.exits[b]
        return a


def _block_built(grid: NodeGrid, new: list, keep: set = frozenset()):
    """New pieces take their units.  On the 45° grid, pieces of the other classes within
    OTHER_CLASS_GAP cells of them go too: they can't join this channel, they would only
    run beside it and drain the same tiles.  Source exits in keep stay free."""
    if not new:
        return
    units = _units_of(grid, new)
    flat_ok = grid.ok.ravel()
    flat_ok[grid.pieces_on(units)] = False
    if not grid.layer_ny:
        return
    uh, uw = grid.unit_shape
    uy, ux = np.divmod(units, uw)
    g = OTHER_CLASS_GAP
    around = set()
    for dy in range(-g, g + 1):
        for dx in range(-g, g + 1):
            yy, xx = uy + dy, ux + dx
            ok = (yy >= 0) & (yy < uh) & (xx >= 0) & (xx < uw)
            around.update((yy[ok] * uw + xx[ok]).tolist())
    near = grid.pieces_on(sorted(around))
    layers = {(n // grid.nx) // grid.layer_ny for n in new}
    for n in near.tolist():
        if (n // grid.nx) // grid.layer_ny not in layers and n not in keep:
            flat_ok[n] = False


def _units_of(grid: NodeGrid, pieces) -> np.ndarray:
    u = grid.units.reshape(-1, grid.units.shape[-1])[list(pieces)].ravel()
    return u[u >= 0]


def grow_channels(grid: NodeGrid, sources: list, targets: np.ndarray, covered: np.ndarray = None,
                  radius: float = CANAL_SPREAD, budget: float = 10.0,
                  stop: Callable[[], bool] = lambda: False,
                  progress: Callable[[str, float], None] = lambda m, f: None,
                  start: Optional['ChannelPlan'] = None,
                  min_per_piece: float = DEFAULT_MIN_PER_PIECE) -> 'ChannelPlan':
    """Lay the channels from the sources so that they reach as many target tiles as
    possible within their capacities.  Each network grows by the path that adds the most
    new tiles per piece; a path may run into another network (or another source's exit),
    which joins them and adds up their capacities.  start: a plan whose sources are the
    first ones here; its channels stay and the new sources may extend them.  A path must
    add min_per_piece new tiles per piece on average: covering most with fewest pieces,
    capacity that would only run parallel to a channel stays unused."""
    t0 = time.monotonic()
    deadline = t0 + budget
    grid = grid.copy()
    cov = _Cover(grid, targets, radius)
    if covered is not None:
        cov.uncovered &= ~covered
    nets = _Networks(sources)
    owner = {}                       # built piece -> source index (any member of its network)
    order = []                       # built pieces in build order
    if start is not None:
        for members in start.networks:
            for m in members[1:]:
                nets.merge(members[0], m)
            for m in members:
                nets.connected[m] = True
        for n, src in start.owner.items():
            owner[n] = src
            nets.used[nets.root(src)] += 1
        order = list(start.nodes)
        cov.take(order)
        grid.block_units(grid.node_units_mask(order))
    total_cap = sum(s.capacity for s in sources)
    all_exits = {e for src in sources for e in src.exits}

    def bfs(r: int, limit: int):
        """0-1 search from network r: its pieces cost 0, other networks' pieces 0, new pieces 1."""
        dist, parent = {}, {}
        dq = deque()
        for n, s in owner.items():
            if nets.root(s) == r:
                dist[n] = 0
                parent[n] = -1
                dq.append(n)
        for e in nets.exits[r]:
            if e not in dist and grid.ok.flat[e] and e not in owner:
                dist[e] = 1
                parent[e] = -1
                dq.append(e)
        while dq:
            n = dq.popleft()
            d = dist[n]
            for m in grid.neighbours(n):
                if m in owner:
                    nd = d
                elif grid.ok.flat[m]:
                    nd = d + 1
                else:
                    continue
                if nd > limit or nd >= dist.get(m, limit + 1):
                    continue
                dist[m] = nd
                parent[m] = n
                if nd == d:
                    dq.appendleft(m)
                else:
                    dq.append(m)
        return dist, parent

    def path_of(n, parent):
        new, joined = [], set()
        while n != -1:
            if n in owner:
                joined.add(nets.root(owner[n]))
            else:
                new.append(n)
                for s in nets.exit_owner.get(n, ()):
                    joined.add(nets.root(s))
            n = parent[n]
        return new, joined

    def straighten(new: list) -> list:
        """The search returns one of many equally short paths, often a staircase.  Use
        one or two straight runs (an L) between the same ends instead when they are free:
        a channel then runs in straight lines like a street.  new: target first."""
        if len(new) < 3:
            return new
        lny = grid.layer_ny or grid.ny
        nx = grid.nx
        lt, rt = divmod(new[0], lny * nx)
        ls, rs = divmod(new[-1], lny * nx)
        if lt != ls:
            return new
        bt, at = divmod(rt, nx)
        bs, as_ = divmod(rs, nx)
        if abs(bt - bs) + abs(at - as_) != len(new) - 1:
            return new
        sa = 1 if at > as_ else -1
        sb = 1 if bt > bs else -1
        options = []
        for a_first in (True, False):
            cells = [(as_, bs)]
            a, b = as_, bs
            legs = ((True, False) if a_first else (False, True))
            for along_a in legs:
                while (a != at) if along_a else (b != bt):
                    if along_a:
                        a += sa
                    else:
                        b += sb
                    cells.append((a, b))
            nodes = [(lt * lny + b) * nx + a for a, b in cells]
            if all(grid.ok.flat[n] and n not in owner for n in nodes):
                options.append(nodes[::-1])
        best, best_g = new, cov.new_count(new)
        for nodes in options:
            g = cov.new_count(nodes)
            if g >= best_g:
                best, best_g = nodes, g
        return best

    lny_ = grid.layer_ny or grid.ny

    def cell(n):
        layer, rest = divmod(n, lny_ * grid.nx)
        b, a = divmod(rest, grid.nx)
        return layer, a, b

    def turns(seq) -> int:
        """Bends along a run of pieces (in build order)."""
        out, last = 0, None
        for p, q in zip(seq, seq[1:]):
            lp, ap, bp = cell(p)
            lq, aq, bq = cell(q)
            d = (aq - ap, bq - bp) if lp == lq else None
            if last is not None and d != last:
                out += 1
            last = d
        return out

    def best_path(r: int, limit: int):
        dist, parent = bfs(r, limit)
        gain = cov.gain().ravel()
        cands = [(gain[n] / d, n) for n, d in dist.items() if d > 0 and n not in owner and gain[n] > 0]
        if not cands:
            return None
        cands.sort(reverse=True)
        best = None
        for _score, n in cands[:30]:
            new, joined = path_of(n, parent)
            joined.add(r)
            room = sum(nets.remaining(j) for j in {nets.root(j) for j in joined})
            if not new or len(new) > room:
                continue
            if len(joined) == 1:
                new = straighten(new)
            g = cov.new_count(new)
            # Pieces with nothing to drain/water in reach only carry the water across
            # (riverbank, fertile ground, rock): they don't count against min_per_piece;
            # running over land that is already reached does.
            counted = sum(1 for p in new if len(cov.cover(p)))
            if g <= 0 or g < min_per_piece * counted:
                continue
            # Prefer straight runs: bends (also where the path leaves its piece) cost extra.
            seq = new[::-1]
            before = parent.get(seq[0], -1)
            if before != -1:
                seq = [before] + seq
                grand = parent.get(before, -1)
                if grand != -1:
                    seq = [grand] + seq
            key = (g / (len(new) + TURN_COST * turns(seq)), g)
            if best is None or key > best[0]:
                best = (key, new, joined)
        return best

    def step(r: int) -> bool:
        rem = nets.remaining(r)
        if rem <= 0:
            return False
        limit = rem + max((nets.remaining(nets.root(i)) for i in range(len(sources)) if nets.root(i) != r),
                          default=0)
        # A far target rarely beats a near extension on new tiles per piece: look near
        # first, the whole reach only when nothing near qualifies.
        best = best_path(r, min(limit, NEAR_SEARCH))
        if best is None and limit > NEAR_SEARCH:
            best = best_path(r, limit)
        if best is None:
            return False
        _key, new, joined = best
        root = r
        for j in joined:
            root = nets.merge(root, j)
        for j in joined:
            nets.connected[j] = True
        nets.connected[r] = True
        for n in reversed(new):
            owner[n] = root
            order.append(n)
        nets.used[root] += len(new)
        cov.take(new)
        _block_built(grid, new, all_exits)
        return True

    # Grow each network in turn (largest reach first), then let leftovers continue.
    idle = set()
    while time.monotonic() < deadline and not stop():
        roots = sorted({nets.root(i) for i in range(len(sources))} - idle,
                       key=lambda r: -nets.remaining(r))
        if not roots:
            break
        r = roots[0]
        if not step(r):
            idle.add(r)
        else:
            idle = {i for i in idle if nets.root(i) == i}
        progress(f"Laying channels: {len(order)} of {total_cap} pieces…",
                 min(0.99, max(len(order) / max(1, total_cap), (time.monotonic() - t0) / budget)))

    roots = {}
    for i in range(len(sources)):
        roots.setdefault(nets.root(i), []).append(i)
    networks = [members for members in roots.values() if any(nets.connected[m] for m in members)]
    used = [0] * len(sources)
    for r, members in roots.items():
        used[members[0]] = nets.used[r]
    covered_mask = targets & ~cov.uncovered
    return ChannelPlan(nodes=order, sources=list(sources), used=used, networks=networks,
                       covered=int(covered_mask.sum()), total=int(targets.sum()),
                       covered_mask=covered_mask, target_mask=targets, owner=dict(owner))


def _box_sum(mask: np.ndarray, r: int) -> np.ndarray:
    """Σ mask over the (2r+1)² square around every tile."""
    h, w = mask.shape
    s = np.zeros((h + 2 * r + 1, w + 2 * r + 1), dtype=np.int32)
    s[r + 1:r + 1 + h, r + 1:r + 1 + w] = mask
    s = np.cumsum(np.cumsum(s, axis=0), axis=1)
    k = 2 * r + 1
    return s[k:k + h, k:k + w] - s[:h, k:k + w] - s[k:k + h, :w] + s[:h, :w]


def _ids_mask(shape: tuple, ids) -> np.ndarray:
    m = np.zeros(shape, dtype=bool)
    m.ravel()[np.asarray(ids, dtype=np.int64)] = True
    return m


def plan_basin_channels(grid: NodeGrid, candidates: list, fixed: list, targets: np.ndarray,
                        covered: np.ndarray = None, min_share: float = DEFAULT_MIN_SHARE, budget: float = 20.0,
                        stop: Callable[[], bool] = lambda: False,
                        progress: Callable[[str, float], None] = lambda m, f: None,
                        max_sources: int = 24, min_per_piece: float = DEFAULT_MIN_PER_PIECE,
                        start: Optional[ChannelPlan] = None) -> ChannelPlan:
    """Water Basins on the coast and their channels: the Water Basins already on the map
    first, then one new basin at a time where its channel capacity waters most new tiles,
    while it adds at least min_share % of what the best one did.  A new basin's channels
    may run into the networks planned so far and extend them from there (joined networks
    add up their capacities), so the interior is reached from several basins."""
    t0 = time.monotonic()
    h, w = targets.shape
    base = (covered.copy() if covered is not None else np.zeros((h, w), dtype=bool)) & targets
    work = grid.copy()
    taken = np.zeros(h * w, dtype=bool)        # tiles of planned basins and channels
    if fixed:
        # The Water Basins on the map, continuing the channels they already have (start).
        state = grow_channels(work, list(fixed), targets, base, budget=budget * 0.15, stop=stop,
                              min_per_piece=min_per_piece, start=start)
    else:
        state = ChannelPlan(nodes=[], sources=[], used=[], networks=[], covered=int(base.sum()),
                            total=int(targets.sum()), covered_mask=base, target_mask=targets, owner={})
    cur = base | state.covered_mask
    taken[np.flatnonzero(work.node_tiles_mask(state.nodes))] = True
    work.block_units(work.node_units_mask(state.nodes))
    first = None
    sim_budget = 0.6
    while len(state.sources) - len(fixed) < max_sources and not stop() and time.monotonic() < t0 + budget * 0.95:
        near = _box_sum(targets & ~cur, 30)
        ranked = []
        for c in candidates:
            if c.footprint is None or taken[c.footprint].any():
                continue
            exits = [e for e in c.exits if work.ok.flat[e]]
            if not exits:
                continue
            b, a = divmod(exits[0], work.nx)
            x = int(np.clip(work.ref_x[b, a], 0, w - 1))
            y = int(np.clip(work.ref_y[b, a], 0, h - 1))
            ranked.append((int(near[y, x]), x, y, c, exits))
        ranked.sort(key=lambda r: -r[0])
        # Preview the most promising sites (spread apart) until five of them water
        # something: a site with much dry land nearby may still lead nowhere (a ridge in
        # between, no way past its first tile), then the next ones are tried.
        picks, tried, working = [], 0, 0
        best = None
        round_end = t0 + budget * 0.95
        for _score, x, y, c, exits in ranked:
            # Always try at least one site per round; the time limit stops the rest.
            if working >= 5 or tried >= 40 or stop() or (tried and time.monotonic() > round_end):
                break
            if any((x - px) ** 2 + (y - py) ** 2 < 15 ** 2 for px, py in picks):
                continue
            picks.append((x, y))
            tried += 1
            trial = work.copy()
            trial.block(_ids_mask((h, w), c.footprint))
            src = Source(c.capacity, [e for e in exits if trial.ok.flat[e]], c.label, c.building, c.footprint)
            if not src.exits:
                continue
            plan = grow_channels(trial, state.sources + [src], targets, cur,
                                 budget=max(0.2, min(sim_budget, round_end - time.monotonic())), stop=stop,
                                 start=state, min_per_piece=min_per_piece)
            gain = int((plan.covered_mask & ~cur).sum())
            if gain > 0:
                working += 1
            if best is None or gain > best[0]:
                best = (gain, src, plan, trial)
        if best is None or best[0] <= 0:
            break
        gain, src, plan, trial = best
        # The previews are short: grow the chosen basin's channels to the end.
        plan = grow_channels(trial, state.sources + [src], targets, cur,
                             budget=max(1.0, min(budget * 0.15, t0 + budget - time.monotonic())), stop=stop,
                             start=state, min_per_piece=min_per_piece)
        gain = int((plan.covered_mask & ~cur).sum())
        if first is None:
            first = gain
        elif gain < first * min_share / 100:
            break
        state = plan
        cur |= plan.covered_mask
        taken[src.footprint] = True
        taken[np.flatnonzero(work.node_tiles_mask(plan.nodes))] = True
        work.block(_ids_mask((h, w), src.footprint))
        work.block_units(work.node_units_mask(plan.nodes))
        progress(f"Placing Water Basins: {len(state.sources) - len(fixed)}…",
                 min(0.99, (time.monotonic() - t0) / budget))
    state.covered_mask = targets & cur
    state.covered = int(state.covered_mask.sum())
    return state


# ── Cisterns and aqueducts ───────────────────────────────────────────────────

@dataclass
class CisternPlan:
    cisterns: list           # (gx, gy, rot) of each cistern: at 0° on the 90° grid, at 45° beside the 45° lines
    norias: list             # (gx, gy, rot) of each new Noria
    nodes: list              # flat aqueduct piece ids
    covered: int
    total: int
    full: int = 0
    dropped: int = 0         # cisterns left out: no aqueduct could reach them
    covered_mask: np.ndarray = None
    target_mask: np.ndarray = None


def _footprint_kernel(size: int, radius: float) -> list:
    """Offsets (from a size × size footprint's top left tile) of the tiles within radius."""
    disc = disc_offsets(radius)
    out = set()
    for fx in range(size):
        for fy in range(size):
            for dx, dy in disc:
                out.add((fx + dx, fy + dy))
    return sorted(out)


def _fits(ok: np.ndarray, size: int) -> np.ndarray:
    """fit[y, x]: a size × size footprint at (x, y) lies on ok tiles only."""
    h, w = ok.shape
    s = np.zeros((h + 1, w + 1), dtype=np.int32)
    s[1:, 1:] = np.cumsum(np.cumsum(ok, axis=0, dtype=np.int32), axis=1)
    fit = np.zeros((h, w), dtype=bool)
    if h >= size and w >= size:
        fit[:h - size + 1, :w - size + 1] = (s[size:, size:] - s[:-size, size:] - s[size:, :-size]
                                             + s[:-size, :-size]) == size * size
    return fit


def _side_middle_tiles(x0: int, y0: int, w: int, h: int) -> list:
    """(x, y) of the tiles just outside the middle of each side of a w × h footprint:
    where an aqueduct may connect (user rule, as for the channel sources); an even side
    has two middle tiles."""
    def middles(n):
        return [n // 2] if n % 2 else [n // 2 - 1, n // 2]
    out = []
    for dx in middles(w):
        out += [(x0 + dx, y0 - 1), (x0 + dx, y0 + h)]
    for dy in middles(h):
        out += [(x0 - 1, y0 + dy), (x0 + w, y0 + dy)]
    return out


def _exit_pieces(grid: NodeGrid, tile_ids) -> list:
    """Free pieces at the middle of a building's sides (building given by its tile ids)."""
    h, w = grid.tile_shape
    tile_ids = np.asarray(tile_ids, dtype=np.int64)
    ys, xs = np.divmod(tile_ids, w)
    x0, y0 = int(xs.min()), int(ys.min())
    at = [ty * w + tx for tx, ty in _side_middle_tiles(x0, y0, int(xs.max()) - x0 + 1, int(ys.max()) - y0 + 1)
          if 0 <= tx < w and 0 <= ty < h]
    return grid.access_ids(grid.units_of_tiles(tile_ids), grid.units_of_tiles(at))


def _wave(grid: NodeGrid, seeds: dict, target: np.ndarray, passable: np.ndarray, cost: np.ndarray = None):
    """Wave over the pieces from seeds {level: [(piece, origin)]} until a target piece is
    reached; free pieces and `passable` ones (aqueducts already built) can be crossed.
    Entering a piece costs cost[piece] (default 1: a breadth-first wave).  Returns (found
    piece, parent moves, origins) of the cheapest target, or None."""
    layers = grid.ny // grid.layer_ny if grid.layer_ny else 1
    lny = grid.layer_ny or grid.ny
    shape3 = (layers, lny, grid.nx)
    walk = (grid.ok.ravel() | passable).reshape(shape3)
    big = np.iinfo(np.int32).max
    dist = np.full(shape3, big, dtype=np.int32)
    par = np.full(shape3, -1, dtype=np.int16)
    org = np.zeros(shape3, dtype=np.int32)
    dflat, oflat, pflat = dist.ravel(), org.ravel(), par.ravel()
    target3 = target.reshape(shape3)
    cost3 = None if cost is None else np.asarray(cost, dtype=np.int32).reshape(shape3)
    level = 0
    last_seed = max(seeds) if seeds else 0
    table = grid.move_table()
    while True:
        for n, o in seeds.get(level, ()):
            if dflat[n] > level:
                dflat[n] = level
                oflat[n] = o
                pflat[n] = -1
        front = dist == level
        if not front.any():
            if level >= last_seed and (cost3 is None or not ((dist > level) & (dist < big)).any()):
                return None
            level += 1
            continue
        hit = front & target3
        if hit.any():
            return int(np.flatnonzero(hit.ravel())[0]), pflat, oflat
        for src_layer, moves in enumerate(table):
            if not front[src_layer].any():
                continue
            for m, (lay, db, da) in enumerate(moves):
                dst = np.zeros((lny, grid.nx), dtype=bool)
                o_dst = np.zeros((lny, grid.nx), dtype=np.int32)
                ys = slice(max(0, db), lny + min(0, db))
                yd = slice(max(0, -db), lny + min(0, -db))
                xs = slice(max(0, da), grid.nx + min(0, da))
                xd = slice(max(0, -da), grid.nx + min(0, -da))
                dst[ys, xs] = front[src_layer, yd, xd]          # moving by (db, da) into layer lay
                o_dst[ys, xs] = org[src_layer, yd, xd]
                nd = level + 1 if cost3 is None else level + cost3[lay]
                new = dst & walk[lay] & (nd < dist[lay])
                dist[lay][new] = nd if cost3 is None else nd[new]
                par[lay][new] = src_layer * len(moves) + m
                org[lay][new] = o_dst[new]
        level += 1


def _trace(grid: NodeGrid, found: int, pflat: np.ndarray) -> list:
    """Pieces from the found one back to its seed."""
    path = [found]
    n = found
    table = grid.move_table()
    per = len(table[0])
    lny = grid.layer_ny or grid.ny
    while pflat[n] >= 0:
        src_layer, m = divmod(int(pflat[n]), per)
        _lay, db, da = table[src_layer][m]
        _l, rest = divmod(n, lny * grid.nx)
        b, a = divmod(rest, grid.nx)
        n = (src_layer * lny + b - db) * grid.nx + a - da
        path.append(n)
    return path


def plan_cisterns(targets: np.ndarray, cistern_ok: np.ndarray, grid: NodeGrid, norias: list,
                  existing_norias: list = (), covered: np.ndarray = None, min_share: float = 50,
                  budget: float = 10.0, stop: Callable[[], bool] = lambda: False,
                  progress: Callable[[str, float], None] = lambda m, f: None,
                  max_norias: int = 0, footprint45: Callable = None) -> CisternPlan:
    """max_norias: at most this many new Norias (0 = no limit); then only the cisterns
    they can feed are placed, where they water most.
    footprint45(gx, gy): the map tiles of a cistern at 45° with that anchor (45° grid; as
    the canvas counts them, so the watered area matches its overlay).
    Cisterns where they water most new target tiles (each must add min_share % of a
    full cistern's area; moved apart afterwards where that adds more), then one shared
    aqueduct network per area: the cisterns are joined to each other by the shortest
    connections, and each network gets as many Norias on the coast as its cisterns need.
    Aqueducts connect to cisterns and Norias only at the middle of a side.
    norias: candidate Norias [(gx, gy, rot, flat tile ids)], existing_norias: tile ids of
    the Norias on the map."""
    t0 = time.monotonic()
    h, w = targets.shape
    kernel = _footprint_kernel(3, CISTERN_SPREAD)
    free_target = targets.copy()
    if covered is not None:
        free_target &= ~covered
    full = len(kernel) - 9
    min_new = max(1, int(full * min_share / 100))
    kx = np.array([k[0] for k in kernel])
    ky = np.array([k[1] for k in kernel])

    def cover(x, y) -> np.ndarray:
        xs, ys = kx + x, ky + y
        ok = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
        xs, ys = xs[ok], ys[ok]
        keep = free_target[ys, xs]
        return ys[keep] * w + xs[keep]

    # 1. Cisterns: greedy, most new tiles first.
    counts = np.zeros(h * w, dtype=np.int32)       # cisterns reaching each target tile
    occupied = ~cistern_ok.copy()
    chosen = []
    progress("Placing cisterns…", 0.0)

    def best_in(x0, y0, x1, y1):
        """Best free position in the window (by new tiles), or None."""
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w - 2, x1), min(h - 2, y1)
        if x1 <= x0 or y1 <= y0:
            return None
        pad = 20
        sx0, sy0 = max(0, x0 - pad), max(0, y0 - pad)
        sx1, sy1 = min(w, x1 + pad + 3), min(h, y1 + pad + 3)
        open_t = (free_target & (counts.reshape(h, w) == 0))[sy0:sy1, sx0:sx1]
        gain = shift_sum(open_t, kernel)
        fit = _fits(~occupied[sy0:sy1, sx0:sx1], 3)
        sub = np.where(fit, gain, -1)[y0 - sy0:y1 - sy0, x0 - sx0:x1 - sx0]
        if sub.size == 0:
            return None
        j, i = np.unravel_index(int(np.argmax(sub)), sub.shape)
        if sub[j, i] < 0:
            return None
        return int(sub[j, i]), x0 + int(i), y0 + int(j)

    max_cisterns = CISTERNS_PER_NORIA * (max_norias + len(existing_norias)) if max_norias else None
    while not stop() and time.monotonic() < t0 + budget * 0.3:
        if max_cisterns is not None and len(chosen) >= max_cisterns:
            break
        best = best_in(0, 0, w, h)
        if best is None or best[0] < min_new:
            break
        _g, x, y = best
        chosen.append((x, y))
        counts[cover(x, y)] += 1
        occupied[y:y + 3, x:x + 3] = True
    # Move each cistern where it adds most given the others; drop the ones that add too little.
    for _round in range(2):
        moved = False
        for k, (x, y) in enumerate(list(chosen)):
            if stop() or time.monotonic() > t0 + budget * 0.4:
                break
            counts[cover(x, y)] -= 1
            occupied[y:y + 3, x:x + 3] = False
            here = int(((counts[cover(x, y)] == 0)).sum())
            best = best_in(x - 10, y - 10, x + 11, y + 11)
            if best is not None and best[0] > here:
                x, y = best[1], best[2]
                moved = True
            chosen[k] = (x, y)
            counts[cover(x, y)] += 1
            occupied[y:y + 3, x:x + 3] = True
        if not moved:
            break
    for k in sorted(range(len(chosen)), key=lambda k: int((counts[cover(*chosen[k])] == 1).sum())):
        x, y = chosen[k]
        if int((counts[cover(x, y)] == 1).sum()) < min_new:
            counts[cover(x, y)] -= 1
            occupied[y:y + 3, x:x + 3] = False
            chosen[k] = None
    chosen = [c for c in chosen if c is not None]
    progress(f"{len(chosen)} cisterns; laying the aqueducts…", 0.3)

    # 2. Aqueduct networks.  The lines join the cisterns' centres (the cisterns aren't in
    # the way yet), so they run straight; afterwards each cistern moves beside its line,
    # the line passing the middle of one of its sides (step 3; user, 2026-11-18: the
    # aqueduct shouldn't bend around the cisterns).
    grid = grid.copy()
    n_pieces = grid.ny * grid.nx
    taken = np.zeros(h * w, dtype=bool)          # tiles of cisterns, Norias and aqueducts
    centres = []
    for x, y in chosen:
        taken[[(y + dy) * w + x + dx for dy in range(3) for dx in range(3)]] = True
        on = grid.pieces_on(grid.units_of_tiles([(y + 1) * w + x + 1]))
        centres.append([int(q) for q in on if grid.ok.flat[q]])
    site_free = [not taken[c[3]].any() for c in norias]
    site_exits = {}
    built = np.zeros(n_pieces, dtype=bool)
    piece_net = {}
    nets = []                                    # dicts: pieces, cisterns, norias (new idx / -1-j existing), start

    def build(path, ni):
        new = [p for p in path if not built[p]]
        for p in new:
            built[p] = True
            piece_net[p] = ni
            nets[ni]['pieces'].add(p)
        if new:
            grid.block_units(grid.node_units_mask(new))
            tiles = grid.node_tiles_mask(new).ravel()
            taken[tiles] = True
            for k, c in enumerate(norias):
                if site_free[k] and taken[c[3]].any():
                    site_free[k] = False

    def merge_along(path, ni):
        """Networks the path ran through join network ni."""
        for p in path:
            other = piece_net.get(p)
            if other is not None and other != ni and nets[other]['alive']:
                o = nets[other]
                nets[ni]['pieces'] |= o['pieces']
                nets[ni]['cisterns'] += o['cisterns']
                nets[ni]['norias'] += o['norias']
                for q in o['pieces']:
                    piece_net[q] = ni
                o['alive'] = False

    def exits_of_site(k):
        if k not in site_exits:
            site_exits[k] = _exit_pieces(grid, norias[k][3])
        return site_exits[k]

    unconnected = [ci for ci in range(len(chosen)) if centres[ci]]
    while unconnected and not stop():
        ci0 = unconnected.pop(0)
        ni = len(nets)
        nets.append({'pieces': set(), 'cisterns': [ci0], 'norias': [], 'start': list(centres[ci0]), 'alive': True})
        while unconnected and not stop():
            net = nets[ni]
            seeds = {0: [(p, ni) for p in net['pieces']]}
            if not net['pieces']:
                seeds = {1: [(p, ni) for p in net['start'] if grid.ok.flat[p]]}
            target = np.zeros(n_pieces, dtype=bool)
            owner_of = {}
            for ci in unconnected:
                for p in centres[ci]:
                    if grid.ok.flat[p] or built[p]:
                        target[p] = True
                        owner_of.setdefault(p, ci)
            if not owner_of or not any(seeds.values()):
                break
            res = _wave(grid, seeds, target, built)
            if res is None:
                break
            found, pflat, _org = res
            path = _trace(grid, found, pflat)
            merge_along(path, ni)
            build(path, ni)
            ci = owner_of[found]
            unconnected.remove(ci)
            net['cisterns'].append(ci)
            progress(f"Joining cisterns: {len(chosen) - len(unconnected)} of {len(chosen)}…",
                     0.3 + 0.4 * (len(chosen) - len(unconnected)) / max(1, len(chosen)))

    # Norias: as many per network as its cisterns need.
    existing_exits = [_exit_pieces(grid, ids) for ids in existing_norias]
    existing_free = [True] * len(existing_norias)
    new_norias = []
    noria_tiles = np.zeros(h * w, dtype=bool)
    # The networks with the most cisterns get their Norias first (matters with max_norias).
    for ni in sorted(range(len(nets)), key=lambda k: -len(nets[k]['cisterns'])):
        net = nets[ni]
        while net['alive'] and len(net['cisterns']) > CISTERNS_PER_NORIA * len(net['norias']) and not stop():
            if max_norias and len(new_norias) >= max_norias and not any(existing_free):
                break
            target = np.zeros(n_pieces, dtype=bool)
            if net['pieces']:
                target[list(net['pieces'])] = True
            else:
                for p in net['start']:
                    if grid.ok.flat[p]:
                        target[p] = True
            seeds = {}
            for j, ex in enumerate(existing_exits):
                if existing_free[j]:
                    seeds.setdefault(0, []).extend((p, -1000000 - j) for p in ex if grid.ok.flat[p])
            if not (max_norias and len(new_norias) >= max_norias):
                for k in range(len(norias)):
                    if site_free[k]:
                        seeds.setdefault(NORIA_COST, []).extend((p, -1 - k) for p in exits_of_site(k)
                                                                if grid.ok.flat[p])
            res = _wave(grid, seeds, target, built) if seeds else None
            if res is None:
                break
            found, pflat, oflat = res
            path = _trace(grid, found, pflat)
            origin = int(oflat[path[-1]])
            merge_along(path, ni)
            if origin <= -1000000:
                existing_free[-1000000 - origin] = False
                net['norias'].append(origin)
            else:
                k = -1 - origin
                gx, gy, rot, ids = norias[k][:4]
                new_norias.append((gx, gy, rot))
                grid.block(_ids_mask((h, w), ids))
                taken[ids] = True
                noria_tiles[ids] = True
                site_free[k] = False
                for k2, c in enumerate(norias):
                    if site_free[k2] and taken[c[3]].any():
                        site_free[k2] = False
                net['norias'].append(len(new_norias) - 1)
            build(path, ni)
            progress(f"Norias: {len(new_norias)}…", min(0.99, 0.7 + 0.29 * (time.monotonic() - t0) / budget))

    # 3. Each cistern moves beside its own network's line: the line passes the middle of
    # one of its sides, preferably running along that side, where it waters most.  The
    # dead end leading to where the cistern stood (its spur) may be built over, so the
    # cistern sits beside the line instead of at the end of a bend.
    net_of = {ci: ni for ni, net in enumerate(nets) if net['alive'] for ci in net['cisterns']}
    noria_anchor = set()
    for j, ex in enumerate(existing_exits):
        if not existing_free[j]:
            noria_anchor.update(int(q) for q in ex if built[q])
    for k in range(len(norias)):
        if noria_tiles[norias[k][3]].all():
            noria_anchor.update(int(q) for q in exits_of_site(k) if built[q])
    tile_pieces = {}

    def pieces_at(t):
        if t not in tile_pieces:
            tile_pieces[t] = [int(q) for q in grid.pieces_on(grid.units_of_tiles([t]))]
        return tile_pieces[t]

    def spur(ci, protected):
        """The cistern's dead end, centre first: the pieces from its centre back to where
        the line goes on (a junction, or a piece another building needs)."""
        out = []
        start = [q for q in centres[ci] if built[q]]
        if len(start) != 1:
            return out
        q, prev = start[0], None
        while q not in protected:
            nbrs = [r for r in grid.neighbours(q) if built[r] and r != prev]
            if len(nbrs) > 1 or (prev is None and len(nbrs) != 1):
                break
            out.append(q)
            if not nbrs:
                break
            prev, q = q, nbrs[0]
        return out

    aq_tiles = grid.node_tiles_mask(np.flatnonzero(built).tolist()).ravel()
    def square(x, y):
        return np.array([(y + dy) * w + x + dx for dy in range(3) for dx in range(3)], dtype=np.int64)

    disc = np.array(disc_offsets(CISTERN_SPREAD), dtype=np.int64)
    cover_cache = {}

    def cover_tiles(gx, gy, ids):
        """Free target tiles a cistern on these tiles waters."""
        if (gx, gy) not in cover_cache:
            ys, xs = np.divmod(np.asarray(ids, dtype=np.int64), w)
            X = (xs[:, None] + disc[None, :, 0]).ravel()
            Y = (ys[:, None] + disc[None, :, 1]).ravel()
            ok = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
            t = np.unique(Y[ok] * w + X[ok])
            cover_cache[(gx, gy)] = t[free_target.ravel()[t]]
        return cover_cache[(gx, gy)]

    placed_at = [(x, y, 0, square(x, y)) for x, y in chosen]     # (gx, gy, rot, tile ids)
    exits = [[] for _ in chosen]
    done = set()
    if grid.diagonal:
        from types import SimpleNamespace
        from pb_optimizer import building_anchor
        s0, d0 = grid.frame
        hc, wc = grid.unit_shape
        lny, gnx = grid.layer_ny, grid.nx
        frame = SimpleNamespace(diagonal=True, s0=s0, d0=d0)
        okt = np.concatenate([cistern_ok.ravel() & ~noria_tiles, [False]])
        cell_ok = okt[grid.unit_tiles].all(axis=-1)              # both tiles of the cell
        unit_rows = grid.units.reshape(-1, grid.units.shape[-1])
        cist_units = [grid.units_of_tiles(ids) for _x, _y, _r, ids in placed_at]
        four = np.arange(4)

        def footprint(gx, gy, i0, j0):
            if footprint45 is not None:
                return np.asarray(footprint45(gx, gy), dtype=np.int64)
            cells = ((j0 + four)[:, None] * wc + (i0 + four)[None, :]).ravel()
            t = grid.unit_tiles[cells].ravel()
            return np.unique(t[t >= 0])

        def piece_id(layer, a_, b_):
            if 0 <= a_ < gnx and 0 <= b_ < lny:
                return (layer * lny + b_) * gnx + a_
            return None

    for ci in sorted(net_of):
        if stop():
            break
        x, y = chosen[ci]
        ni = net_of[ci]
        counts[cover(x, y)] -= 1
        protected = set(noria_anchor)
        for cj in net_of:
            if cj != ci:
                protected.update(exits[cj] if cj in done else centres[cj])
        chain = spur(ci, protected)
        rank = {q: k for k, q in enumerate(chain)}            # 0 = the centre piece
        rest = built.copy()
        if chain:
            rest[chain] = False

        def alive(q, cut):
            """Piece q belongs to network ni and stays joined to the rest of it."""
            return q is not None and built[q] and piece_net.get(q) == ni and rank.get(q, cut + 1) > cut

        best = None
        if not grid.diagonal:
            line_tiles = grid.node_tiles_mask(np.flatnonzero(rest).tolist()).ravel() if chain else aq_tiles
            chain_rank = np.full(h * w, -1, dtype=np.int32)
            for q in chain:
                t = np.flatnonzero(grid.node_tiles_mask([q]).ravel())
                chain_rank[t] = np.maximum(chain_rank[t], rank[q])
            chain_rank = chain_rank.reshape(h, w)
            occupied = ~cistern_ok | (line_tiles | noria_tiles).reshape(h, w)
            occ_flat = occupied.ravel()
            for cj, pos in enumerate(placed_at):
                if cj != ci and pos is not None:
                    occ_flat[pos[3]] = True

            def live(t, cut):
                """Tile t carries a piece of network ni that stays joined to the rest."""
                return bool(aq_tiles[t]) and any(alive(q, cut) for q in pieces_at(t))

            def link(xx, yy, cut):
                """(tiles of the side the line runs along, middle tile, spur pieces no
                longer needed) of the best side of a cistern at (xx, yy) that the line
                passes, or None."""
                found = None
                for (mx, my), outer in (((xx + 1, yy - 1), [(xx + d, yy - 1) for d in range(3)]),
                                        ((xx + 1, yy + 3), [(xx + d, yy + 3) for d in range(3)]),
                                        ((xx - 1, yy + 1), [(xx - 1, yy + d) for d in range(3)]),
                                        ((xx + 3, yy + 1), [(xx + 3, yy + d) for d in range(3)])):
                    if not (0 <= mx < w and 0 <= my < h) or not live(my * w + mx, cut):
                        continue
                    along = sum(1 for tx, ty in outer if 0 <= tx < w and 0 <= ty < h and live(ty * w + tx, cut))
                    saved = max(rank.get(q, len(chain)) for q in pieces_at(my * w + mx) if alive(q, cut))
                    if found is None or (along, saved) > found[:1] + found[2:]:
                        found = (along, pieces_at(my * w + mx), saved)
                return found

            for reach in (4, 8):
                for yy in range(max(0, y - reach), min(h - 3, y + reach) + 1):
                    for xx in range(max(0, x - reach), min(w - 3, x + reach) + 1):
                        if occupied[yy:yy + 3, xx:xx + 3].any():
                            continue
                        cut = int(chain_rank[yy:yy + 3, xx:xx + 3].max())
                        lk = link(xx, yy, cut)
                        if lk is None:
                            continue
                        ids = square(xx, yy)
                        gain = int((counts[cover(xx, yy)] == 0).sum())
                        key = (min(lk[0], 2), gain + SAVED_PIECE_TILES * lk[2], -abs(xx - x) - abs(yy - y))
                        if best is None or key > best[0]:
                            best = (key, (xx, yy, 0, ids), cover(xx, yy), lk[1], cut, None)
                if best is not None:
                    break
        else:
            # 45°: the cistern turns to 45° too and takes a 2 × 2 block of pieces of the
            # line's class, so the line runs straight along one of its sides.
            blocked_u = ~cell_ok | grid.node_units_mask(np.flatnonzero(rest).tolist()).ravel()
            for cj in range(len(placed_at)):
                if cj != ci and placed_at[cj] is not None:
                    blocked_u[cist_units[cj]] = True
            chain_rank = np.full(hc * wc, -1, dtype=np.int32)
            for q in chain:
                u = unit_rows[q]
                u = u[u >= 0]
                chain_rank[u] = np.maximum(chain_rank[u], rank[q])
            ox, oy = x + 1.5, y + 1.5
            near = []
            for q in nets[ni]['pieces']:
                if not built[q]:
                    continue
                layer, rest_q = divmod(q, lny * gnx)
                qb, qa = divmod(rest_q, gnx)
                pi, pj = LAYER_CLASSES[layer]
                cs, cd = s0 + 2 * qa + pi + 1, d0 + 2 * qb + pj + 1
                near.append((abs((cs + cd) / 2 - ox) + abs((cs - cd) / 2 - oy), layer, qa, qb))
            for reach in (6, 12):
                cands = set()
                for dist, layer, qa, qb in near:
                    if dist <= reach + 4:
                        for ca, cb in ((qa + 1, qb - 1), (qa + 1, qb), (qa - 2, qb - 1), (qa - 2, qb),
                                       (qa - 1, qb + 1), (qa, qb + 1), (qa - 1, qb - 2), (qa, qb - 2)):
                            cands.add((layer, ca, cb))
                for layer, ca, cb in cands:
                    pi, pj = LAYER_CLASSES[layer]
                    i0, j0 = 2 * ca + pi, 2 * cb + pj
                    if not (0 <= i0 and i0 + 4 <= wc and 0 <= j0 and j0 + 4 <= hc):
                        continue
                    cs, cd = s0 + i0 + 2, d0 + j0 + 2
                    dist = abs((cs + cd) / 2 - ox) + abs((cs - cd) / 2 - oy)
                    if dist > reach:
                        continue
                    cells = ((j0 + four)[:, None] * wc + (i0 + four)[None, :]).ravel()
                    if blocked_u[cells].any():
                        continue
                    cut = int(chain_rank[cells].max())
                    found = None
                    for side in (((ca - 1, cb), (ca - 1, cb + 1)), ((ca + 2, cb), (ca + 2, cb + 1)),
                                 ((ca, cb - 1), (ca + 1, cb - 1)), ((ca, cb + 2), (ca + 1, cb + 2))):
                        qs = [piece_id(layer, sa, sb) for sa, sb in side]
                        on = [q for q in qs if alive(q, cut)]
                        if not on:
                            continue
                        saved = max(rank.get(q, len(chain)) for q in on)
                        if found is None or (len(on), saved) > (found[0], found[2]):
                            found = (len(on), on, saved)
                    if found is None:
                        continue
                    gx, gy = building_anchor(frame, i0, j0, 4, 4)
                    ids = footprint(gx, gy, i0, j0)
                    if not len(ids) or not okt[ids].all():
                        continue
                    cov = cover_tiles(gx, gy, ids)
                    gain = int((counts[cov] == 0).sum())
                    key = (found[0], gain + SAVED_PIECE_TILES * found[2], -dist)
                    if best is None or key > best[0]:
                        best = (key, (gx, gy, 45, ids), cov, found[1], cut, cells)
                if best is not None:
                    break
        done.add(ci)
        if best is None:
            placed_at[ci] = None
            continue
        _key, pos, cov, link_pieces, cut, cells = best
        placed_at[ci] = pos
        if grid.diagonal:
            cist_units[ci] = cells
        counts[cov] += 1
        gone = [q for q in chain if rank[q] <= cut]
        if gone:
            built[gone] = False
            for q in gone:
                piece_net.pop(q, None)
                nets[ni]['pieces'].discard(q)
            aq_tiles = grid.node_tiles_mask(np.flatnonzero(built).tolist()).ravel()
        exits[ci] = [q for q in link_pieces if alive(q, cut)]

    # Cisterns a network has no water for drop out, then aqueduct branches leading nowhere.
    kept = set()
    for net in nets:
        if net['alive']:
            placed = [ci for ci in net['cisterns'] if placed_at[ci] is not None and exits[ci]]
            kept.update(placed[:CISTERNS_PER_NORIA * len(net['norias'])])
    anchors = set()
    for ci in kept:
        anchors.update(p for p in exits[ci] if built[p])
    for j, ex in enumerate(existing_exits):
        if not existing_free[j]:
            anchors.update(p for p in ex if built[p])
    for k in range(len(norias)):
        if noria_tiles[norias[k][3]].all():
            anchors.update(p for p in exits_of_site(k) if built[p])
    pieces = {p for p in np.flatnonzero(built).tolist()}
    changed = True
    while changed:
        changed = False
        for p in list(pieces):
            if p in anchors:
                continue
            if sum(1 for q in grid.neighbours(p) if q in pieces) <= 1:
                pieces.discard(p)
                changed = True
    kept_list = [placed_at[ci][:3] for ci in sorted(kept)]
    nodes = sorted(pieces)
    seeds_mask = np.zeros((h, w), dtype=bool)
    for ci in kept:
        seeds_mask.ravel()[placed_at[ci][3]] = True
    watered = spread_from((h, w), seeds_mask, radius=CISTERN_SPREAD)
    if covered is not None:
        watered |= covered
    blocked = seeds_mask | grid.node_tiles_mask(nodes) | noria_tiles.reshape(h, w)
    target_left = targets & ~blocked
    covered_mask = target_left & watered
    return CisternPlan(cisterns=kept_list, norias=new_norias, nodes=nodes, covered=int(covered_mask.sum()),
                       total=int(target_left.sum()), full=full, dropped=len(chosen) - len(kept),
                       covered_mask=covered_mask, target_mask=target_left)


# ── Aqueducts to given cisterns (Latium, Albion) ─────────────────────────────

ROMAN_SOURCE_WATER = 100        # Aqueduct Source (19691 / 29524) WaterVolumeSupply
ROMAN_CISTERN_WATER = 10        # Aqueduct Cistern (AqueductDistributor template) WaterConsumption
CISTERNS_PER_SOURCE = ROMAN_SOURCE_WATER // ROMAN_CISTERN_WATER
SOURCE_COST = 12                # a new Aqueduct Source weighs like this many (cost 1) pieces


@dataclass
class AqueductPlan:
    nodes: list              # flat aqueduct piece ids
    sources: list            # indices of the source sites built
    kept: list               # indices of the cisterns that get water
    dropped: int = 0         # cisterns left without water (no way to them, or no source left)


def connect_aqueducts(grid: NodeGrid, cistern_exits: list, sites: list, existing: list = (),
                      cost: np.ndarray = None, per_source: int = CISTERNS_PER_SOURCE, max_sources: int = 0,
                      stop: Callable[[], bool] = lambda: False,
                      progress: Callable[[str, float], None] = lambda m, f: None) -> AqueductPlan:
    """Join given cisterns by aqueducts into shared networks (cheapest connections first),
    then give each network as many sources as its cisterns need (per_source cisterns
    each): the sources already on the map (existing: their exit pieces) first, then new
    ones on free sites [(exit pieces)] (max_sources: at most this many new ones, 0 = no
    limit).  Cisterns no water reaches are left out, then branches leading nowhere.
    cost[piece]: what entering a piece costs (helper streets cheap, house blocks dear)."""
    t0 = time.monotonic()
    grid = grid.copy()
    n_pieces = grid.ny * grid.nx
    cost = np.ones(n_pieces, dtype=np.int32) if cost is None else np.asarray(cost, dtype=np.int32).ravel()
    built = np.zeros(n_pieces, dtype=bool)
    piece_net = {}
    nets = []

    def build(path, ni):
        new = [q for q in path if not built[q]]
        for q in new:
            built[q] = True
            piece_net[q] = ni
            nets[ni]['pieces'].add(q)
        if new:
            grid.block_units(grid.node_units_mask(new))

    def merge_along(path, ni):
        for q in path:
            other = piece_net.get(q)
            if other is not None and other != ni and nets[other]['alive']:
                o = nets[other]
                nets[ni]['pieces'] |= o['pieces']
                nets[ni]['cisterns'] += o['cisterns']
                nets[ni]['sources'] += o['sources']
                for r in o['pieces']:
                    piece_net[r] = ni
                o['alive'] = False

    def entry_seeds(pieces, origin):
        out = {}
        for q in pieces:
            if grid.ok.flat[q]:
                out.setdefault(int(cost[q]), []).append((q, origin))
        return out

    exits = [list(e) for e in cistern_exits]
    unconnected = [ci for ci in range(len(exits)) if exits[ci]]
    total = max(1, len(unconnected))
    while unconnected and not stop():
        ci0 = unconnected.pop(0)
        ni = len(nets)
        nets.append({'pieces': set(), 'cisterns': [ci0], 'sources': [], 'start': exits[ci0], 'alive': True})
        while unconnected and not stop():
            net = nets[ni]
            seeds = {0: [(q, ni) for q in net['pieces']]} if net['pieces'] else entry_seeds(net['start'], ni)
            target = np.zeros(n_pieces, dtype=bool)
            owner_of = {}
            for ci in unconnected:
                for q in exits[ci]:
                    if grid.ok.flat[q] or built[q]:
                        target[q] = True
                        owner_of.setdefault(q, ci)
            if not owner_of or not any(seeds.values()):
                break
            res = _wave(grid, seeds, target, built, cost)
            if res is None:
                break
            found, pflat, _org = res
            path = _trace(grid, found, pflat)
            merge_along(path, ni)
            build(path, ni)
            ci = owner_of[found]
            unconnected.remove(ci)
            net['cisterns'].append(ci)
            progress(f"Joining cisterns: {total - len(unconnected)} of {total}…",
                     0.6 * (total - len(unconnected)) / total)

    # Sources: as many per network as its cisterns need.
    existing_free = [True] * len(existing)
    site_free = [True] * len(sites)
    new_sources = []
    for ni in sorted(range(len(nets)), key=lambda k: -len(nets[k]['cisterns'])):
        net = nets[ni]
        while net['alive'] and len(net['cisterns']) > per_source * len(net['sources']) and not stop():
            limit = bool(max_sources) and len(new_sources) >= max_sources
            if limit and not any(existing_free):
                break
            target = np.zeros(n_pieces, dtype=bool)
            if net['pieces']:
                target[list(net['pieces'])] = True
            else:
                for q in net['start']:
                    if grid.ok.flat[q]:
                        target[q] = True
            seeds = {}
            for j, ex in enumerate(existing):
                if existing_free[j]:
                    for lv, items in entry_seeds(ex, -1000000 - j).items():
                        seeds.setdefault(lv, []).extend(items)
            if not limit:
                for k, ex in enumerate(sites):
                    if site_free[k]:
                        for lv, items in entry_seeds(ex, -1 - k).items():
                            seeds.setdefault(lv + SOURCE_COST, []).extend(items)
            res = _wave(grid, seeds, target, built, cost) if seeds else None
            if res is None:
                break
            found, pflat, oflat = res
            path = _trace(grid, found, pflat)
            origin = int(oflat[path[-1]])
            merge_along(path, ni)
            if origin <= -1000000:
                existing_free[-1000000 - origin] = False
                net['sources'].append(origin)
            else:
                k = -1 - origin
                site_free[k] = False
                new_sources.append(k)
                net['sources'].append(k)
            build(path, ni)
            progress(f"Aqueduct Sources: {len(new_sources)}…", min(0.99, 0.6 + 0.39 * (time.monotonic() - t0) / 30))

    kept = []
    for net in nets:
        if net['alive']:
            kept += net['cisterns'][:per_source * len(net['sources'])]
    anchors = set()
    for ci in kept:
        anchors.update(q for q in exits[ci] if built[q])
    for j, ex in enumerate(existing):
        if not existing_free[j]:
            anchors.update(q for q in ex if built[q])
    for k in new_sources:
        anchors.update(q for q in sites[k] if built[q])
    pieces = set(np.flatnonzero(built).tolist())
    changed = True
    while changed:
        changed = False
        for q in list(pieces):
            if q not in anchors and sum(1 for r in grid.neighbours(q) if r in pieces) <= 1:
                pieces.discard(q)
                changed = True
    return AqueductPlan(nodes=sorted(pieces), sources=sorted(new_sources), kept=sorted(kept),
                        dropped=len(exits) - len(kept))
