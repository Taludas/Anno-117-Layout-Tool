"""
stamps.py – Read and write Anno 117 construction stamps.

The game keeps stamps in  Documents/Anno 117 - Pax Romana/stamps/Region <X>/*.json.
Each file holds {"Version": 1, "Stamps": [...]}; an entry without PipetteData
whose FolderName is empty defines a folder, entries with FolderName = <folder>
belong to it, and a file with a single PipetteData entry is a top-level stamp.

PipetteData = base64( zlib(FileDB v3) + zlib(empty) + u32 size ), see pack_pipette.  The FileDB document is handled in
FileDBReader's raw hex mode (no interpreter), so float formatting never depends
on the system locale:

  PipetteData
    StampVersion                    int32 (1)
    BuildingInfo/None*              Pos (2×float, relative to DragRectCenter,
                                    omitted = 0 0), Dir/value/None/None (int32
                                    step8), GUID, Variation, ComplexOwnerID (u64)
    MeshGraphData
      Edges/MeshGraphCount          u64 (6)
      Edges/Edges[6]/None*          guid, PosMin, PosMax (2×int32, world ×2)
      TileCount, AABB (4×int32 world), DeleteRect, IgnoreEdges,
      DragRectCenter (2×float world)
    Polygons/None*                  GUID, SubTileGrid/GridOriginWS (2×int32),
                                    SubTileGrid/Grid/grid/x (bits per row),
                                    y (rows), bits; RelativePos (2×float),
                                    IsDiagonal, ComplexOwnerID, CreateRect
    DragRectCenter                  2×float world

World coordinates are converted with the savegame importer's own functions on a
synthetic, unrotated island template, so stamps and savegames share one
convention.  Edge list slots seen in game stamps: 0 = streets (incl. bridges),
1 = aqueducts, 2 = walls/palisades with their gates (a 1×3 gate is a 2-step
edge), 3 = water channels, 4 = hedges (and ornamental garden walls).
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import savegame_parser as sp
from data_manager import _is_linear_piece

STAMP_ENTRY_GUIDS = {180662: 'Roman', 180663: 'Celtic', 180664: 'Egyptian'}
REGION_FOLDERS = {'Roman': 'Region Roman', 'Celtic': 'Region Celtic',
                  'Egyptian': 'Region Egyptian'}
REGION_GUIDS = {'Roman': 3225, 'Celtic': 6626, 'Egyptian': 149678}

STAMP_ICON = 'data/ui/fhd/base/icon_content/stamp/icon_3d_construction_category_stamp.png'
STAMP_ADD_ICON = 'data/ui/fhd/base/icon_content/stamp/icon_2d_stamp_add.png'
STAMP_FOLDER_ICON = 'data/ui/fhd/base/icon_content/stamp/icon_2d_stamp_create_new_folder.png'

_MESH_GRAPH_SLOTS = 6
_STREET_SLOT = 0
_AQUEDUCT_SLOT = 1
# Game stamps store aqueduct edges under the raised-arch (MaxGround) GUID; the
# game drops edges written with the ground-level segment GUID the tool uses.
_EXPORT_GUID = {v: k for k, v in sp.GUID_REMAP.items() if k in (81354, 82038, 149793)}
_WALL_SLOT = 2
_CHANNEL_SLOT = 3
_HEDGE_SLOT = 4


def default_stamps_dir() -> Path:
    user = os.environ.get('USERPROFILE', os.path.expanduser('~'))
    return Path(user) / 'Documents' / 'Anno 117 - Pax Romana' / 'stamps'


# ── Library ───────────────────────────────────────────────────────────────────

@dataclass
class StampEntry:
    name: str
    folder: str
    region: str
    icon_guid: int
    pipette: str
    source: Path
    creation_time: int = 0


@dataclass
class StampFolder:
    name: str
    icon_guid: int
    source: Optional[Path]
    stamps: list = field(default_factory=list)


def load_library(stamps_dir: Optional[Path] = None) -> dict[str, list]:
    """Return {region: [StampFolder | StampEntry, ...]} – folders first, then
    top-level stamps, both sorted by name."""
    stamps_dir = Path(stamps_dir or default_stamps_dir())
    out: dict[str, list] = {}
    for region, folder_name in REGION_FOLDERS.items():
        folders: dict[str, StampFolder] = {}
        loose: list[StampEntry] = []
        region_dir = stamps_dir / folder_name
        for f in sorted(region_dir.rglob('*.json')) if region_dir.is_dir() else []:
            try:
                doc = json.loads(f.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            for st in doc.get('Stamps', []):
                name = str(st.get('Name', ''))
                folder = str(st.get('FolderName', '') or '')
                pipette = st.get('PipetteData') or ''
                icon = int(st.get('IconGUID') or 0)
                if not pipette:
                    if not folder:
                        fo = folders.setdefault(name, StampFolder(name, icon, f))
                        fo.icon_guid, fo.source = icon, f
                    continue
                entry = StampEntry(name, folder, region, icon, pipette, f,
                                   int(st.get('CreationTime') or 0))
                if folder:
                    folders.setdefault(folder, StampFolder(folder, icon, None)).stamps.append(entry)
                else:
                    loose.append(entry)
        out[region] = (sorted(folders.values(), key=lambda x: x.name.lower())
                       + sorted(loose, key=lambda x: x.name.lower()))
    return out


# ── FileDB helpers ────────────────────────────────────────────────────────────

def _run_fdb(fdb_exe: Path, args: list, cwd: Path) -> None:
    subprocess.run([str(fdb_exe)] + args, cwd=str(cwd), capture_output=True,
                   text=True, errors='replace', timeout=120,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _filedb_to_xml(data: bytes, fdb_exe: Path) -> ET.Element:
    tmp = Path(tempfile.mkdtemp(prefix='anno117_stamp_'))
    try:
        (tmp / 'stamp.bin').write_bytes(data)
        _run_fdb(fdb_exe, ['decompress', '-f', 'stamp.bin', '-y'], tmp)
        xml_path = tmp / 'stamp.xml'
        if not xml_path.exists():
            raise ValueError('FileDBReader could not decode the stamp')
        return ET.parse(xml_path).getroot()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _xml_to_filedb(xml_text: str, fdb_exe: Path) -> bytes:
    tmp = Path(tempfile.mkdtemp(prefix='anno117_stamp_'))
    try:
        (tmp / 'stamp.xml').write_text(xml_text, encoding='utf-8')
        _run_fdb(fdb_exe, ['compress', '-f', 'stamp.xml', '-c', '3', '-o', 'bin', '-y'], tmp)
        out = tmp / 'stamp.bin'
        if not out.exists():
            raise ValueError('FileDBReader could not encode the stamp')
        return _game_dictionary_order(out.read_bytes())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── FileDB name dictionaries in the game's order ─────────────────────────────
#
# A FileDB v3 file ends with two name dictionaries (tags, attributes):
#   u32 count | u16 ids[count] | NUL-terminated names[count]
# The game rejects stamps whose dictionaries are not listed in its own order,
# even though ids and content are identical (verified in game).  Its order is
# the iteration order of an MSVC std::unordered_map<std::string, id>: names
# inserted in id order, FNV-1a-32 hash, 8 buckets growing ×8 (×2 from 512)
# right before an insert would exceed the bucket count, and new or rehashed
# nodes placed at the front of their bucket.  Reproduces all 26 dictionaries
# of the game-made stamps and accountdata.a8s.

def _fnv1a32(data: bytes) -> int:
    h = 0x811C9DC5
    for c in data:
        h = ((h ^ c) * 0x01000193) & 0xFFFFFFFF
    return h


def _msvc_map_order(entries: list) -> list:
    """entries: (id, name) in insertion (= id) order → iteration order."""
    order: list = []          # (hash, entry)
    buckets = 8

    def place(item):
        b = item[0] & (buckets - 1)
        for k, it in enumerate(order):
            if it[0] & (buckets - 1) == b:
                order.insert(k, item)          # front of its bucket
                return
        order.append(item)                     # empty bucket: end of the list

    for entry in entries:
        if len(order) + 1 > buckets:
            buckets = buckets * 8 if buckets < 512 else buckets * 2
            old = order[:]
            order.clear()
            for it in old:
                place(it)
        place((_fnv1a32(entry[1].encode('utf-8')), entry))
    return [e for _h, e in order]


def _game_dictionary_order(raw: bytes) -> bytes:
    """Rewrite both name dictionaries of a FileDB v3 file in the game's order."""
    data = bytearray(raw)
    tags_off, attr_off = struct.unpack('<II', raw[-16:-8])
    for off, end in ((tags_off, attr_off), (attr_off, len(raw) - 16)):
        n = struct.unpack('<I', raw[off:off + 4])[0]
        ids = struct.unpack(f'<{n}H', raw[off + 4: off + 4 + 2 * n])
        names_blob = raw[off + 4 + 2 * n:end]
        names = names_blob.split(b'\0')[:n]
        entries = sorted(zip(ids, (x.decode('utf-8') for x in names)))
        ordered = _msvc_map_order(entries)
        section = (struct.pack('<I', n) + struct.pack(f'<{n}H', *(i for i, _ in ordered))
                   + b''.join(nm.encode('utf-8') + b'\0' for _, nm in ordered))
        section += names_blob[len(section) - 4 - 2 * n:]        # keep any trailing padding
        data[off:end] = section
    return bytes(data)


def _ints(h: Optional[str], fmt: str = 'i') -> list:
    if not h:
        return []
    b = bytes.fromhex(h.strip())
    size = struct.calcsize(fmt)
    return list(struct.unpack('<%d%s' % (len(b) // size, fmt), b[:len(b) // size * size]))


def _hx(fmt: str, *vals) -> str:
    return struct.pack('<' + fmt, *vals).hex().upper()


# ── Decoding ──────────────────────────────────────────────────────────────────

@dataclass
class StampData:
    buildings: list   # (guid, wx, 0.0, wz, dir_rad, is_blueprint, owner_id)
    edges: list       # (guid, x1, z1, x2, z2) world units
    polygons: list    # (guid, ox, oy, bits, rows, cols, owner_id)
    center: tuple     # DragRectCenter (x, z)


def decode_stamp(pipette_b64: str, fdb_exe: Path) -> StampData:
    root = _filedb_to_xml(zlib.decompress(base64.b64decode(pipette_b64)), fdb_exe)
    pd = root.find('PipetteData')
    if pd is None:
        raise ValueError('not a stamp (PipetteData missing)')
    center = tuple(_ints(pd.findtext('DragRectCenter'), 'f')
                   or _ints(pd.findtext('MeshGraphData/DragRectCenter'), 'f') or (0.0, 0.0))

    buildings = []
    for n in pd.findall('BuildingInfo/None'):
        guid = (_ints(n.findtext('GUID')) or [0])[0]
        if not guid:
            continue
        pos = _ints(n.findtext('Pos'), 'f') or [0.0, 0.0]
        step8 = (_ints(n.findtext('Dir/value/None/None')) or [0])[0]
        owner = (_ints(n.findtext('ComplexOwnerID'), 'Q') or [0])[0]
        bp = bool((_ints(n.findtext('IsBluePrint'), 'B') or [0])[0])
        buildings.append((guid, center[0] + pos[0], 0.0, center[1] + pos[1],
                          step8 * math.pi / 4, bp, owner))

    edges = []
    for n in pd.findall('MeshGraphData/Edges/Edges/None'):
        guid = (_ints(n.findtext('guid')) or [0])[0]
        p1, p2 = _ints(n.findtext('PosMin')), _ints(n.findtext('PosMax'))
        if guid and len(p1) == 2 and len(p2) == 2:
            edges.append((guid, p1[0] / 2.0, p1[1] / 2.0, p2[0] / 2.0, p2[1] / 2.0))

    polygons = []
    for n in pd.findall('Polygons/None'):
        guid = (_ints(n.findtext('GUID')) or [0])[0]
        origin = _ints(n.findtext('SubTileGrid/GridOriginWS'))
        bits_x = (_ints(n.findtext('SubTileGrid/Grid/grid/x')) or [0])[0]
        rows = (_ints(n.findtext('SubTileGrid/Grid/grid/y')) or [0])[0]
        bits = bytes.fromhex((n.findtext('SubTileGrid/Grid/grid/bits') or '').strip())
        owner = (_ints(n.findtext('ComplexOwnerID'), 'Q') or [0])[0]
        if guid and len(origin) == 2 and rows > 0 and bits:
            polygons.append((guid, origin[0], origin[1], bits, rows, bits_x // 4, owner))
    return StampData(buildings, edges, polygons, center)


def stamp_to_imports(data: StampData, dm) -> list:
    """Convert decoded stamp data to savegame-style BuildingImport records."""
    xs = [b[1] for b in data.buildings] + [e[1] for e in data.edges] + [e[3] for e in data.edges] \
        + [p[1] for p in data.polygons] + [p[1] + p[5] for p in data.polygons] + [data.center[0]]
    zs = [b[3] for b in data.buildings] + [e[2] for e in data.edges] + [e[4] for e in data.edges] \
        + [p[2] for p in data.polygons] + [p[2] + p[4] for p in data.polygons] + [data.center[1]]
    pad = 32
    x0, z0 = int(math.floor(min(xs))) - pad, int(math.floor(min(zs))) - pad
    size = int(math.ceil(max(max(xs) - x0, max(zs) - z0))) + pad
    tmpl = {'name': 'stamp', 'x': x0, 'z': z0, 'w': size, 'h': size, 'rot': 0}

    # A farm and its modules share a ComplexOwnerID: link modules and field
    # polygons to the farm (the building of the group that has modules).
    out = []
    owner_pos: dict[int, tuple] = {}
    module_of: list = []                 # (BuildingImport, owner id) of modules
    for b in data.buildings:
        conv = sp._convert_to_grid([b[:6]], tmpl, dm)
        if not conv:
            continue
        out.extend(conv)
        if b[6]:
            bd = dm.get_building(sp.GUID_REMAP.get(b[0], b[0]))
            if bd is not None and (bd.module_guid or bd.additional_module_guid):
                owner_pos[b[6]] = (conv[0].col, conv[0].row)
            else:
                module_of.append((conv[0], b[6]))
    for imp, owner in module_of:
        pos = owner_pos.get(owner)
        if pos is not None:
            imp.parent_col, imp.parent_row = pos
    out += sp._convert_roads_to_grid(data.edges, tmpl, dm, building_imports=list(out))
    for p in data.polygons:
        tiles = sp._convert_polygon_tiles([p[:6]], tmpl, dm)
        pos = owner_pos.get(p[6])
        for t in tiles:
            if pos is not None:
                t.parent_col, t.parent_row = pos
        out.extend(tiles)
    return out


# ── Encoding ──────────────────────────────────────────────────────────────────

# Export frame: the selection is placed around world (1100..2000, 1100..2000).
# The game discards stamps whose coordinates lie outside a real map (they go up
# to ~2560); game-made stamps sit around 1000-1500.
_EXPORT_ORIGIN = 1024     # world position of canvas (0, 0) in exported stamps
_EXPORT_SIZE = 1024


def _export_tmpl(shift: tuple) -> dict:
    return {'name': 'stamp', 'x': _EXPORT_ORIGIN, 'z': _EXPORT_ORIGIN,
            'w': _EXPORT_SIZE, 'h': _EXPORT_SIZE, 'rot': 0, 'shift': shift}


def _building_world(pb, bd, tmpl, dm) -> Optional[tuple]:
    """Invert _convert_to_grid numerically: the forward conversion is a pure
    translation in world space, so a couple of correction steps converge."""
    sx, sz = tmpl['shift']
    col_t, row_t = pb.grid_x + sx, pb.grid_y + sz
    raw8 = (8 - int(round(pb.rotation / 45))) % 8
    w, h = (bd.height, bd.width) if raw8 in (2, 6) else (bd.width, bd.height)
    wx = tmpl['x'] + col_t + w / 2
    wz = tmpl['z'] + tmpl['h'] - row_t - h / 2
    for _ in range(4):
        conv = sp._convert_to_grid([(bd.guid, wx, 0.0, wz, raw8 * math.pi / 4, False)], tmpl, dm)
        if not conv:
            return None
        dc, dr = col_t - conv[0].col, row_t - conv[0].row
        if abs(dc) < 1e-6 and abs(dr) < 1e-6:
            break
        wx += dc
        wz -= dr
    if raw8 % 2 == 0:
        # Orthogonal positions are rounded to the tile grid on import, so a
        # whole half-tile range maps to one canvas cell.  Pick the candidate in
        # the middle of that range - it is the value the game itself stores.
        def same(x, z):
            c = sp._convert_to_grid([(bd.guid, x, 0.0, z, raw8 * math.pi / 4, False)], tmpl, dm)
            return bool(c) and abs(c[0].col - col_t) < 1e-6 and abs(c[0].row - row_t) < 1e-6
        for cx in (wx, wx - 0.5, wx + 0.5):
            for cz in (wz, wz - 0.5, wz + 0.5):
                if all(same(cx + ex, cz + ez) for ex in (-0.25, 0, 0.25) for ez in (-0.25, 0, 0.25)):
                    return cx, cz, raw8
    return wx, wz, raw8


def _tile_raw_center(pb, tmpl) -> tuple:
    """World ×2 centre of a road tile, the inverse of _convert_roads_to_grid."""
    sx, sz = tmpl['shift']
    c, r = pb.grid_x + sx, pb.grid_y + sz
    tl_z = tmpl['z'] + tmpl['h']
    if pb.rotation % 90:          # 2×2 bbox, NW corner one tile from the node
        # Game nodes are tile centres; layouts drawn before the canvas enforced
        # that may hold diagonal tiles on tile corners - snap them the same way
        # the canvas now does (centre → floor + 0.5).
        cx, cy = math.floor(c + 1) + 0.5, math.floor(r + 1) + 0.5
        return round(2 * (tmpl['x'] + cx)), round(2 * (tl_z - cy))
    return round(2 * (tmpl['x'] + c) + 1), round(2 * (tl_z - r) - 1)


def _reroute_sharp_turns(tiles: dict, adj: dict) -> None:
    """Aqueducts, channels, walls and hedges may only turn by 45° or 90° at a
    node (verified on game-made aqueducts; streets are exempt).  Where a
    straight neighbour O and a diagonal neighbour D of a tile P are only 45°
    apart - a 135° turn - the game routes through a spacer instead: drop P–D
    and link D to O (90° at O, then 45° into the diagonal).  P stays as a
    short stub on O."""
    def diag_vec(p, q):
        return p[0] != q[0] and p[1] != q[1]
    for _ in range(4 * len(tiles)):
        fixed = False
        for p in tiles:
            ns = list(adj[p])
            for d in ns:
                if not diag_vec(p, d):
                    continue
                for o in ns:
                    if o == d or diag_vec(p, o):
                        continue
                    v1 = (d[0] - p[0], d[1] - p[1])
                    v2 = (o[0] - p[0], o[1] - p[1])
                    if v1[0] * v2[0] + v1[1] * v2[1] > 0:      # 45° apart → 135° turn
                        adj[p].discard(d); adj[d].discard(p)
                        adj[o].add(d); adj[d].add(o)
                        fixed = True
                        break
                if fixed:
                    break
            if fixed:
                break
        if not fixed:
            return


def _edges_for_tiles(tiles: dict, avoid_sharp: bool = False) -> list:
    """tiles: raw centre -> (guid, diagonal).  Connect neighbours of the same
    network and merge straight runs, splitting them at junctions."""
    # Candidate links between neighbouring tiles of the same network.
    cand = []
    for p, (g, diag) in tiles.items():
        for dx, dz in ((2, 0), (0, 2), (2, 2), (2, -2)):
            q = (p[0] + dx, p[1] + dz)
            if q not in tiles or tiles[q][0] != g:
                continue
            # A diagonal step needs a diagonal tile on at least one end (a
            # diagonal run ends on the node of the straight run it joins) -
            # or two straight squares touching only at the corner: a staircase
            # step, nothing beside both of them joins them otherwise.
            if dx and dz and not (diag or tiles[q][1]):
                side1, side2 = (p[0] + dx, p[1]), (p[0], p[1] + dz)
                if (side1 in tiles and tiles[side1][0] == g) or (side2 in tiles and tiles[side2][0] == g):
                    continue
            cand.append((p, q, (dx, dz)))
    cset = {(p, q) for p, q, _d in cand} | {(q, p) for p, q, _d in cand}

    def straight_through(p, q, d):
        # the link continues a line through p or through q
        return (((p[0] - d[0], p[1] - d[1]), p) in cset) or ((q, (q[0] + d[0], q[1] + d[1])) in cset)

    def near(a, b, limit=3):
        # a and b already joined within `limit` steps?
        frontier, seen = {a}, {a}
        for _ in range(limit):
            frontier = {n for f in frontier for n in adj[f]} - seen
            if b in frontier:
                return True
            seen |= frontier
        return False

    # Straight-through links first, turns afterwards.  A turn that would close
    # a ring of up to four tiles where diagonal pieces are involved is left
    # out: the game never stores such rings and discards a whole aqueduct
    # network containing one.  Plain 2×2 blocks of straight tiles stay intact.
    adj: dict = {p: set() for p in tiles}
    cand.sort(key=lambda c: 0 if straight_through(*c) else 1)
    for p, q, d in cand:
        involves_diag = tiles[p][1] or tiles[q][1]
        if involves_diag and not straight_through(p, q, d) and near(p, q):
            continue
        adj[p].add(q)
        adj[q].add(p)

    if avoid_sharp:
        _reroute_sharp_turns(tiles, adj)

    def direction(a, b):
        return ((b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1]))

    def is_through(p):
        n = list(adj[p])
        if len(n) != 2:
            return False
        d1, d2 = direction(p, n[0]), direction(p, n[1])
        return d1 == (-d2[0], -d2[1])

    used, edges = set(), []
    for p in tiles:
        for q in adj[p]:
            if (p, q) in used:
                continue
            d = direction(p, q)
            start, end = p, q
            used.update({(p, q), (q, p)})
            while is_through(end):
                nxt = (end[0] + 2 * d[0] if d[0] else end[0], end[1] + 2 * d[1] if d[1] else end[1])
                if nxt not in adj[end] or (end, nxt) in used:
                    break
                used.update({(end, nxt), (nxt, end)})
                end = nxt
            while is_through(start):
                prv = (start[0] - 2 * d[0] if d[0] else start[0], start[1] - 2 * d[1] if d[1] else start[1])
                if prv not in adj[start] or (start, prv) in used:
                    break
                used.update({(start, prv), (prv, start)})
                start = prv
            a, b = sorted((start, end))
            edges.append((tiles[p][0], a, b))
    for p in tiles:                       # lone tiles: zero-length edge
        if not adj[p]:
            edges.append((tiles[p][0], p, p))
    return edges


def build_stamp_xml(pbs: list, dm) -> tuple[str, int]:
    """Build the raw-hex FileDB XML for a selection of PlacedBuildings.
    Returns (xml_text, icon_guid)."""
    from canvas_widget import _is_road_like, _is_field_tile

    min_c = min(math.floor(pb.grid_x) for pb in pbs)
    min_r = min(math.floor(pb.grid_y) for pb in pbs)
    tmpl = _export_tmpl((64 - min_c, 64 - min_r))
    by_id = {pb.instance_id: pb for pb in pbs}

    # A farm and every module of it (fields, ponds, pastures, dovecote, silo)
    # share one ComplexOwnerID, as in the game's own stamps (high dword 0x4741).
    owner_ids: dict[int, int] = {}
    def owner_of(pid):
        if pid not in owner_ids:
            owner_ids[pid] = (0x4741 << 32) + 0x100 + len(owner_ids)
        return owner_ids[pid]
    has_modules = {pb.parent_id for pb in pbs if pb.parent_id in by_id}

    blds, fields = [], {}
    net_tiles: dict[int, dict] = {_STREET_SLOT: {}, _AQUEDUCT_SLOT: {}, _WALL_SLOT: {}, _CHANNEL_SLOT: {},
                                  _HEDGE_SLOT: {}}
    gate_edges: list = []
    icon_guid, icon_area = 0, -1
    for pb in pbs:
        bd = dm.get_building(pb.guid)
        # only 1x1 field tiles become field polygons; larger cultivation modules
        # (Lotus Ponds) are buildings like pastures
        is_field = bool(pb.nibble) or (pb.parent_id is not None and bd is not None
                                       and _is_field_tile(bd))
        if is_field:
            if pb.parent_id in by_id:
                fields.setdefault(pb.parent_id, []).append(pb)
            elif pb.parent_id is None and pb.nibble:
                fields.setdefault(('free', pb.guid), []).append(pb)   # e.g. quay polygons
            continue
        if bd is None:
            continue
        is_defense = bd.get_category_english() == 'Defensive Building'
        if _is_linear_piece(bd) and bd.width == 1 and bd.height == 1:
            name = bd.get_name('english')
            slot = (_STREET_SLOT if 'Road' in bd.get_category_english()
                    else _AQUEDUCT_SLOT if name == 'Aqueduct'
                    else _CHANNEL_SLOT if name == 'Water Channel'
                    else _WALL_SLOT if is_defense
                    else _HEDGE_SLOT if not _is_road_like(bd) else None)
            if slot is not None:
                net_tiles[slot].setdefault(pb.guid, {})[_tile_raw_center(pb, tmpl)] =                     (pb.guid, bool(pb.rotation % 90))
            continue
        # Other farm modules (pastures, ponds, dovecotes, silos) are ordinary
        # stamp buildings - the game does not rebuild them from the farm.
        wpos = _building_world(pb, bd, tmpl, dm)
        if wpos is None:
            continue
        if is_defense and bd.width == 1 and bd.height > 1:
            # Gate: an edge of the wall network along its long side
            wx, wz, raw8 = wpos
            half = (bd.height - 1) / 2
            if raw8 % 2:
                # Diagonal gates span two diagonal steps (centre on a tile
                # centre) or one step (centre on a tile corner) in the game.
                if abs(wx - round(wx)) < 0.25 and abs(wz - round(wz)) < 0.25:
                    wx, wz, half = float(round(wx)), float(round(wz)), half / 2
                else:
                    wx, wz = math.floor(wx) + 0.5, math.floor(wz) + 0.5
            a = raw8 * math.pi / 4
            ux, uz = -math.sin(a), math.cos(a)
            m = max(abs(ux), abs(uz))          # network steps are (1,0) or (1,1)
            ex, ez = round(ux / m) * half, round(uz / m) * half
            p1 = (round(2 * (wx - ex)), round(2 * (wz - ez)))
            p2 = (round(2 * (wx + ex)), round(2 * (wz + ez)))
            a_, b_ = sorted((p1, p2))
            gate_edges.append((pb.guid, a_, b_))
            continue
        blds.append((pb, bd, wpos))
        if bd.width * bd.height > icon_area:
            icon_guid, icon_area = pb.guid, bd.width * bd.height

    # Field polygons: world cell (X, Z) = (x + col, tl_z - 1 - row)
    sx, sz = tmpl['shift']
    tl_z = tmpl['z'] + tmpl['h']
    # Diagonal network tiles as the game will place them (centred on tile
    # centres, see _tile_raw_center); field triangles under them are dropped,
    # as the game would drop the whole field tile.
    from canvas_widget import CanvasWidget
    diamonds: dict = {}
    for pb in pbs:
        nbd = dm.get_building(pb.guid)
        if (pb.rotation % 90 and nbd is not None and _is_linear_piece(nbd)
                and nbd.get_name('english') != 'Aqueduct'):        # arches span fields
            cx, cy = math.floor(pb.grid_x + 1) + 0.5, math.floor(pb.grid_y + 1) + 0.5
            diamonds.setdefault((math.floor(cx), math.floor(cy)), []).append(
                [cx, cy - 1, cx + 1, cy, cx, cy + 1, cx - 1, cy])

    def trim(t, nib: int) -> int:
        tx, ty = math.floor(t.grid_x), math.floor(t.grid_y)
        near = [d for dx in (-1, 0, 1) for dy in (-1, 0, 1) for d in diamonds.get((tx + dx, ty + dy), ())]
        if not near:
            return nib
        keep = 0
        for bit, tri in CanvasWidget._NIBBLE_TRIANGLES.items():
            if nib & bit:
                pts = [v for fx, fy in tri for v in (t.grid_x + fx * 0.5, t.grid_y + fy * 0.5)]
                if not any(CanvasWidget._polys_overlap(pts, d) for d in near):
                    keep |= bit
        return keep

    polys = []
    for pid, tiles in fields.items():
        cells = {}
        for t in tiles:
            canvas_nib = trim(t, t.nibble or 0xF)
            if not canvas_nib:
                continue
            X = tmpl['x'] + round(t.grid_x + sx)
            Z = tl_z - 1 - round(t.grid_y + sz)
            nib = sp._transform_nibble(canvas_nib, 0)
            cells[(X, Z)] = cells.get((X, Z), 0) | nib
        if not cells:
            continue
        ox, oy = min(c[0] for c in cells), min(c[1] for c in cells)
        cols = max(c[0] for c in cells) - ox + 1
        rows = max(c[1] for c in cells) - oy + 1
        stride = (cols * 4 + 31) // 32 * 4
        bits = bytearray(stride * rows)
        for (X, Z), nib in cells.items():
            i = (Z - oy) * stride * 2 + (X - ox)
            bits[i // 2] |= (nib & 0xF) << (4 * (i % 2))
        owner = 0 if isinstance(pid, tuple) else owner_of(pid)
        diagonal = any(n != 0xF for n in cells.values())   # field cut along 45° edges
        polys.append((tiles[0].guid, ox, oy, cols, rows, bytes(bits), owner, diagonal))

    # One graph per network type: where e.g. dirt and paved roads meet, the
    # junction node belongs to both (as in the game's own stamps).
    slot_edges = {slot: [e for t in by_guid.values()
                         for e in _edges_for_tiles(t, avoid_sharp=slot != _STREET_SLOT)]
                  for slot, by_guid in net_tiles.items()}
    slot_edges[_WALL_SLOT] = slot_edges.get(_WALL_SLOT, []) + gate_edges
    edges = [e for es in slot_edges.values() for e in es]

    # Bounds + drag centre
    xs, zs = [], []
    for pb, bd, (wx, wz, raw8) in blds:
        w, h = (bd.height, bd.width) if raw8 in (2, 6) else (bd.width, bd.height)
        xs += [wx - w / 2, wx + w / 2]
        zs += [wz - h / 2, wz + h / 2]
    for _g, a, b in edges:
        xs += [a[0] / 2 - 0.5, b[0] / 2 + 0.5]
        zs += [a[1] / 2 - 0.5, b[1] / 2 + 0.5]
    for _g, ox, oy, cols, rows, _b, _o, _d in polys:
        xs += [ox, ox + cols]
        zs += [oy, oy + rows]
    if not xs:
        raise ValueError('nothing in the selection can be stored in a stamp')
    aabb = [math.floor(min(xs)), math.floor(min(zs)), math.ceil(max(xs)), math.ceil(max(zs))]
    cx, cz = (aabb[0] + aabb[2]) / 2, (aabb[1] + aabb[3]) / 2

    L = ['<Content>', '  <PipetteData>', f'    <StampVersion>{_hx("i", 1)}</StampVersion>',
         '    <BuildingInfo>']
    for pb, bd, (wx, wz, raw8) in blds:
        owner = (owner_of(pb.parent_id) if pb.parent_id in by_id
                 else owner_of(pb.instance_id) if pb.instance_id in has_modules or pb.instance_id in fields
                 else 0)
        L.append('      <None>')
        if abs(wx - cx) > 1e-6 or abs(wz - cz) > 1e-6:     # the game omits Pos 0 0
            L.append(f'        <Pos>{_hx("ff", wx - cx, wz - cz)}</Pos>')
        L += ['        <Dir>', '          <value>', '            <None>',
              f'              <None>{_hx("i", raw8)}</None>',
              '            </None>', '          </value>', '        </Dir>',
              f'        <GUID>{_hx("i", pb.guid)}</GUID>',
              f'        <ComplexOwnerID>{_hx("Q", owner)}</ComplexOwnerID>',
              '      </None>']
    L += ['    </BuildingInfo>', '    <MeshGraphData>', '      <Edges>',
          f'        <MeshGraphCount>{_hx("Q", _MESH_GRAPH_SLOTS)}</MeshGraphCount>']
    for slot in range(_MESH_GRAPH_SLOTS):
        if not slot_edges.get(slot):
            L.append('        <Edges />')
            continue
        L.append('        <Edges>')
        for g, a, b in slot_edges[slot]:
            g = _EXPORT_GUID.get(g, g)
            L += ['          <None>', f'            <guid>{_hx("i", g)}</guid>',
                  f'            <PosMin>{_hx("ii", *a)}</PosMin>',
                  f'            <PosMax>{_hx("ii", *b)}</PosMax>', '          </None>']
        L.append('        </Edges>')
    L += ['      </Edges>',
          f'      <TileCount>{_hx("I", len({p for by_guid in net_tiles.values() for t in by_guid.values() for p in t}))}</TileCount>',
          f'      <AABB>{_hx("iiii", *aabb)}</AABB>',
          '      <DeleteRect />', '      <IgnoreEdges />',
          f'      <DragRectCenter>{_hx("ff", cx, cz)}</DragRectCenter>',
          '    </MeshGraphData>']
    if polys:
        L.append('    <Polygons>')
        for g, ox, oy, cols, rows, bits, owner, diagonal in polys:
            L += ['      <None>', f'        <GUID>{_hx("i", g)}</GUID>',
                  '        <SubTileGrid>',
                  f'          <GridOriginWS>{_hx("ii", ox, oy)}</GridOriginWS>',
                  '          <Grid>', '            <grid>',
                  f'              <x>{_hx("i", cols * 4)}</x>',
                  f'              <y>{_hx("i", rows)}</y>',
                  f'              <bits>{bits.hex().upper()}</bits>',
                  '            </grid>', '          </Grid>', '        </SubTileGrid>',
                  f'        <RelativePos>{_hx("ff", ox - cx, oy - cz)}</RelativePos>']
            if diagonal:
                L.append(f'        <IsDiagonal>{_hx("B", 1)}</IsDiagonal>')
            L += [f'        <ComplexOwnerID>{_hx("Q", owner)}</ComplexOwnerID>',
                  '        <CreateRect>', '          <Rect>',
                  f'            <index>{_hx("Q", 0)}</index>',
                  f'            <value>{_hx("iiii", ox, oy, ox + cols, oy + rows)}</value>',
                  '          </Rect>', '        </CreateRect>', '      </None>']
        L.append('    </Polygons>')
    else:
        L.append('    <Polygons />')
    L += [f'    <DragRectCenter>{_hx("ff", cx, cz)}</DragRectCenter>',
          '  </PipetteData>', '</Content>', '']
    return '\n'.join(L), icon_guid


# The game's PipetteData is  zlib(data) + zlib(empty) + u32 uncompressed size.
# The empty stream (78DA 0300 00000001) is left over from how the game finishes
# compression; stamps without this trailer are deleted by the game on load.
_EMPTY_ZLIB_STREAM = bytes.fromhex('78DA030000000001')


def pack_pipette(raw: bytes) -> str:
    """FileDB bytes → PipetteData in the game's exact container format."""
    blob = zlib.compress(raw, 9) + _EMPTY_ZLIB_STREAM + struct.pack('<I', len(raw))
    return base64.b64encode(blob).decode('ascii')


def encode_stamp(pbs: list, dm, fdb_exe: Path) -> tuple[str, int]:
    """Return (PipetteData base64, icon guid) for a selection."""
    xml_text, icon = build_stamp_xml(pbs, dm)
    raw = _xml_to_filedb(xml_text, fdb_exe)
    return pack_pipette(raw), icon


# ── Writing stamp files ───────────────────────────────────────────────────────

def _safe_filename(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip().rstrip('.')
    return s or 'stamp'


def backup_dir() -> Path:
    from config import SETTINGS_DIR
    return Path(SETTINGS_DIR) / 'stamp_backups'


def save_stamp(region: str, name: str, folder: Optional[str], pipette: str, icon_guid: int,
               stamps_dir: Optional[Path] = None, library: Optional[dict] = None) -> Path:
    """Write a new stamp.  folder=None/'' → top-level stamp file.  An existing
    folder gets the stamp appended to the file that defines it (a backup of the
    original goes to backup_dir()); a new folder gets its own file."""
    stamps_dir = Path(stamps_dir or default_stamps_dir())
    region_dir = stamps_dir / REGION_FOLDERS[region]
    region_dir.mkdir(parents=True, exist_ok=True)
    region_guid = REGION_GUIDS[region]
    now = int(time.time())
    entry = {'Name': name, 'FolderName': folder or '', 'RegionGUID': region_guid,
             'PipetteData': pipette, 'IconGUID': icon_guid, 'CreationTime': now}

    target: Optional[Path] = None
    if folder and library is not None:
        for it in library.get(region, []):
            if isinstance(it, StampFolder) and it.name == folder and it.source:
                target = Path(it.source)
                break
    if target is not None and target.exists():
        doc = json.loads(target.read_text(encoding='utf-8'))
        bdir = backup_dir()
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, bdir / f'{target.stem}_{now}{target.suffix}')
        doc.setdefault('Stamps', []).append(entry)
    else:
        stamps = [entry]
        if folder:
            stamps.insert(0, {'Name': folder, 'FolderName': '', 'RegionGUID': region_guid,
                              'PipetteData': '', 'IconGUID': icon_guid, 'CreationTime': now})
        doc = {'Version': 1, 'Stamps': stamps}
        base = _safe_filename((folder or name).lower())
        target = region_dir / f'{base}.json'
        i = 2
        while target.exists():
            target = region_dir / f'{base} {i}.json'
            i += 1
    target.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding='utf-8')
    return target
