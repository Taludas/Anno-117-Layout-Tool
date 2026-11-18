#!/usr/bin/env python3
"""
Extract island tile data from Anno 117 .a7m files into data/island_data.json.

Pipeline per island:
  1. RdaConsole extracts gamedata.data from the .a7m archive.
  2. FileDBReader decompresses + interprets gamedata.data to XML using
     the Island_Gamedata.xml format file.
  3. This script parses the XML and classifies each tile using (when
     available) AreaIDs, the Water bitfield, the RiverGrid bitfield,
     and the IrrigationManager byte grid.

Tile byte values in the output:
  0 = TILE_SEA       - open sea / out of bounds
  1 = TILE_LAND      - non-buildable terrain (cliffs, mountains)
  2 = TILE_BUILDABLE - regular buildable land (dry land on Aegyptus islands)
  3 = TILE_HARBOUR   - buildable coastal water (harbour zone)
  4 = TILE_MARSH     - marsh / irrigation area (buildable, Albion)
  5 = TILE_RIVERBANK - Nile riverbank / embankment (buildable, Aegyptus)
  6 = TILE_FERTILE   - native fertile ground (buildable, Aegyptus)

Reference implementation:
  https://github.com/Just-Chaldea/anno-designer/blob/main/IslandOutlinesExtractor/Program.cs

Usage:
  python extract_islands.py [--island-dir PATH] [--output PATH] [--info-dir PATH]
  python extract_islands.py --info-only --info-dir PATH   # territories only
"""

import argparse
import base64
import json
import math
import os
import re
import shutil
import struct
import subprocess
import zlib
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from data_manager import SLOT_ASSETS

# ── Tool locations ────────────────────────────────────────────────────────────
RDA_CONSOLE   = r"C:\tools\RdaConsole.exe"
FILEDB_READER = r"C:\tools\FileDBReader.exe"
INTERPRETER   = r"C:\tools\FileFormats\Island_Gamedata.xml"


def _use_installed_tools() -> None:
    """Prefer the RdaConsole / FileDBReader the app's tool setup knows (Settings >
    External Tools); the C:/tools defaults stay as the fallback."""
    global RDA_CONSOLE, FILEDB_READER, INTERPRETER
    try:
        from ui_common import load_settings
        from tool_manager import get_tool_paths
        found = get_tool_paths(load_settings())
    except Exception:
        return
    if found.get('RdaConsole'):
        RDA_CONSOLE = str(found['RdaConsole'])
    if found.get('FileDBReader'):
        FILEDB_READER = str(found['FileDBReader'])
        fmt = Path(FILEDB_READER).parent / 'FileFormats' / 'Island_Gamedata.xml'
        if fmt.exists():
            INTERPRETER = str(fmt)

# ── Tile categories ───────────────────────────────────────────────────────────
TILE_SEA       = 0   # open sea / off-map
TILE_LAND      = 1   # non-buildable terrain (cliffs, mountains)
TILE_BUILDABLE = 2   # regular buildable land
TILE_HARBOUR   = 3   # buildable coastal water (harbour zone)
TILE_MARSH     = 4   # marsh / irrigation area (buildable, Albion)
TILE_RIVERBANK = 5   # Nile riverbank / embankment (buildable, Aegyptus)
TILE_FERTILE   = 6   # native fertile ground (buildable, Aegyptus)

# IrrigationManager static tile grid values on Aegyptus islands. On Albion the
# same grid marks marsh with value 10, so the meaning depends on the region.
_STATIC_RIVERBANK = 1
_STATIC_FERTILE   = 10


def _is_buildable_area(aid: int) -> bool:
    """AreaID 0x0000 = sea, 0x0001 = non-buildable. Every other ID with low byte
    0x01 is buildable land; the high bits only number the construction area on
    the island (0x2001 = area 1 … 0xE001 = area 7), so Aegyptus islands use
    0x6001/0x8001/0xA001/0xC001 as well as Latium/Albion's 0x2001/0x4001."""
    return aid != 0x0001 and (aid & 0xFF) == 0x01


# ── XML helpers ───────────────────────────────────────────────────────────────

def _le_uint16(hex_str: str) -> int:
    """Interpret a 2-byte little-endian hex string as an unsigned int.
    Used for fields the V1 interpreter leaves as raw hex (e.g. AreaIDs block x/y)."""
    raw = bytes.fromhex(hex_str.strip().zfill(4))
    return raw[0] | (raw[1] << 8)


def _parse_block_mode(text: str | None) -> int | None:
    """Map block <mode> text to its integer value.
    AreaIDs blocks use numeric text ('1', '2', …).
    m_StaticTileGrid blocks use boolean text ('True'/'False') because the
    V1 interpreter defines the mode field as a boolean."""
    if text is None:
        return None
    t = text.strip()
    if t.lower() == 'true':
        return 1
    if t.lower() == 'false':
        return 0
    try:
        return int(t)
    except ValueError:
        try:
            return int(t, 16)
        except ValueError:
            return None


def _bytes_from_text(text: str) -> bytes | None:
    """Parse raw byte data from FileDBReader XML text.

    Two formats appear in practice:
      • Space-separated decimal bytes  "1 0 255 31 ..."
        → produced when the interpreter knows the field type
      • Contiguous hex string          "0100FF1F..."
        → produced when the interpreter leaves the field as raw binary

    Distinguishing rule: if the text contains a space → decimal; otherwise hex.
    This is unambiguous because a valid hex string never needs spaces, and a
    decimal byte list always has spaces between values (except single-byte
    fields which are just "0"-"255" decimals, identical to their hex value).
    """
    t = text.strip()
    if not t:
        return None
    if ' ' in t:
        try:
            return bytes(int(p) for p in t.split())
        except ValueError:
            return None
    # No spaces → hex string
    try:
        return bytes.fromhex(t)
    except ValueError:
        # Last resort: single decimal integer (e.g. <default>0</default>)
        try:
            v = int(t)
            return bytes([v]) if 0 <= v <= 255 else None
        except ValueError:
            return None


_INVALID_XML_CHARS = re.compile(rb'&#x[0-8B-CE-Fb-ce-f];|&#x1[0-9A-Fa-f];')


def _load_xml(xml_path: Path):
    """Load FileDBReader XML, stripping illegal XML 1.0 control-char entities."""
    raw = _INVALID_XML_CHARS.sub(b'', xml_path.read_bytes())
    return ET.fromstring(raw.decode('utf-8', errors='replace'))


# ── Sparse block parsers ──────────────────────────────────────────────────────

def _parse_area_ids_raw(node, grid_w: int, grid_h: int) -> list:
    """
    Decode the AreaIDs sparse block structure.
    Returns a flat list of raw UInt16 AreaID values (row-major).
    Default value (unspecified tiles) is 0x0000 (sea).

    In the FileDBReader V1 output the x/y and values fields are raw hex
    byte strings (the interpreter doesn't know the types), so we use
    _le_uint16 / bytes.fromhex to decode them.
    """
    ids     = [0] * (grid_w * grid_h)
    block_w = block_h = 16

    for block in node.findall('block'):
        mode_text    = block.findtext('mode')
        x_text       = block.findtext('x')
        y_text       = block.findtext('y')
        values_text  = block.findtext('values')
        default_text = block.findtext('default')

        mode = _parse_block_mode(mode_text)

        if mode is not None:
            if mode == 1:               # dimension / start block
                if x_text: block_w = _le_uint16(x_text)
                if y_text: block_h = _le_uint16(y_text)
            elif mode == 2:             # default-fill block
                # Each mode-2 block carries its own <default> fill value
                fill_val = 0
                if default_text:
                    raw_d = _bytes_from_text(default_text)
                    if raw_d and len(raw_d) >= 2:
                        fill_val = raw_d[0] | (raw_d[1] << 8)
                if fill_val != 0:
                    bx = _le_uint16(x_text) if x_text else 0
                    by = _le_uint16(y_text) if y_text else 0
                    for dy in range(block_h):
                        for dx in range(block_w):
                            tx, ty = bx + dx, by + dy
                            if 0 <= tx < grid_w and 0 <= ty < grid_h:
                                ids[ty * grid_w + tx] = fill_val
            # mode 0 = end block: no action needed
            continue

        # Values block (no mode element)
        if values_text is None:
            continue

        bx  = _le_uint16(x_text) if x_text else 0
        by  = _le_uint16(y_text) if y_text else 0
        raw = _bytes_from_text(values_text)
        if not raw:
            continue
        count = block_w * block_h
        for i in range(count):
            off = i * 2
            if off + 2 > len(raw):
                break
            area_id = raw[off] | (raw[off + 1] << 8)
            tx = bx + (i % block_w)
            ty = by + (i // block_w)
            if 0 <= tx < grid_w and 0 <= ty < grid_h:
                ids[ty * grid_w + tx] = area_id

    return ids


def _parse_byte_blocks(node, grid_w: int, grid_h: int) -> bytearray | None:
    """
    Decode a sparse block structure with 1-byte values (m_StaticTileGrid).
    Like AreaIDs, x/y fields are raw little-endian hex — NOT decimal.
    Returns None if the node is missing.
    """
    if node is None:
        return None
    vals     = bytearray(grid_w * grid_h)
    block_w  = block_h  = 16
    fill_val = 0

    for block in node.findall('block'):
        mode_text    = block.findtext('mode')
        x_text       = block.findtext('x')
        y_text       = block.findtext('y')
        values_text  = block.findtext('values')
        default_text = block.findtext('default')

        mode = _parse_block_mode(mode_text)

        if mode is not None:
            if mode == 1:               # dimension / start block
                if x_text: block_w = _le_uint16(x_text)
                if y_text: block_h = _le_uint16(y_text)
                if default_text:
                    raw_d = _bytes_from_text(default_text)
                    fill_val = raw_d[0] if raw_d else 0
            elif mode == 2:             # default-fill block
                if fill_val != 0:
                    bx = _le_uint16(x_text) if x_text else 0
                    by = _le_uint16(y_text) if y_text else 0
                    for dy in range(block_h):
                        for dx in range(block_w):
                            tx, ty = bx + dx, by + dy
                            if 0 <= tx < grid_w and 0 <= ty < grid_h:
                                vals[ty * grid_w + tx] = fill_val
            continue

        if values_text is None:
            continue

        bx  = _le_uint16(x_text) if x_text else 0
        by  = _le_uint16(y_text) if y_text else 0
        raw = _bytes_from_text(values_text)
        if not raw:
            continue
        count = block_w * block_h
        for i in range(count):
            if i >= len(raw):
                break
            tx = bx + (i % block_w)
            ty = by + (i // block_w)
            if 0 <= tx < grid_w and 0 <= ty < grid_h:
                vals[ty * grid_w + tx] = raw[i]

    return vals


def _parse_bits(node, grid_w: int, grid_h: int,
                invert: bool = False) -> bytearray | None:
    """
    Decode a compact bitfield grid (WorldManager.Water / RiverGrid).

    XML format (from interpreted output):
      <Water>
        <x>512</x>
        <y>512</y>
        <bits>0 0 255 31 ...</bits>   ← space-separated decimal byte values
      </Water>

    C# BitArray layout: bit 0 of tile index j = (byte[j//8] >> (j%8)) & 1.
    With invert=True (Water grid): raw 0 → water=True, raw 1 → dry=True.
    Returns None if the node or data is missing / unparseable.
    """
    if node is None:
        return None

    def _int_child(tag):
        v = node.findtext(tag) or node.get(tag)
        try:
            return int(v.strip()) if v else None
        except ValueError:
            return None

    w = _int_child('x') or grid_w
    h = _int_child('y') or grid_h
    n = w * h

    bits_text = (node.findtext('bits') or node.get('bits') or '').strip()
    if not bits_text:
        return None

    raw = _bytes_from_text(bits_text)
    if not raw:
        return None

    result = bytearray(n)
    for byte_idx, byte_val in enumerate(raw):
        for bit_pos in range(8):
            arr_idx = byte_idx * 8 + bit_pos
            if arr_idx >= n:
                break
            bit = (byte_val >> bit_pos) & 1
            if invert:
                bit ^= 1
            result[arr_idx] = bit

    return result


# ── Tile classification ───────────────────────────────────────────────────────

def _classify_tiles(area_ids: list, water, river, irrig,
                    grid_w: int, grid_h: int, egypt: bool = False) -> bytearray:
    """
    Classify each tile following the C# reference logic:

      AreaID 0x0000             → sea
      AreaID 0x0001 + water     → sea   (deep sea misclassified as non-buildable)
      AreaID 0x0001 + dry       → land  (cliff / mountain)
      buildable AreaID + water  → harbour
      buildable AreaID + river  → land  (non-buildable river interior)
      buildable AreaID + dry    → buildable
      anything else             → land  (unknown, treat conservatively)

    The static tile grid is a secondary overlay on buildable tiles: on Albion
    any non-zero value is marsh; on Aegyptus (egypt=True) value 1 is riverbank
    and value 10 is native fertile ground.
    """
    tiles = bytearray(grid_w * grid_h)

    for i in range(grid_w * grid_h):
        aid = area_ids[i]
        is_wet   = bool(water[i])  if water  else False
        is_river = bool(river[i])  if river  else False

        if aid == 0x0000:
            tiles[i] = TILE_SEA
        elif aid == 0x0001:
            tiles[i] = TILE_SEA if is_wet else TILE_LAND
        elif _is_buildable_area(aid):
            if is_wet:
                tiles[i] = TILE_HARBOUR
            elif is_river:
                tiles[i] = TILE_LAND
            else:
                tiles[i] = TILE_BUILDABLE
        else:
            tiles[i] = TILE_LAND   # unknown AreaID → non-buildable

    # ── Marsh overlay ─────────────────────────────────────────────────────────
    # Marsh = any irrigated buildable tile. Coastal buildable tiles that sit
    # on open water are already classified as HARBOUR by the Water grid, so
    # there is no need to strip a sea-coast border here.
    if irrig is not None:
        for i in range(grid_w * grid_h):
            if tiles[i] != TILE_BUILDABLE or not irrig[i]:
                continue
            if not egypt:
                tiles[i] = TILE_MARSH
            elif irrig[i] == _STATIC_RIVERBANK:
                tiles[i] = TILE_RIVERBANK
            elif irrig[i] == _STATIC_FERTILE:
                tiles[i] = TILE_FERTILE

    return tiles


def _compute_quadrants(tiles: bytearray, grid_w: int, grid_h: int) -> bytearray:
    """
    Compute per-tile quadrant cut masks for diagonal 45° corners.

    Mirrors the C# IslandOutlinesExtractor logic exactly:
      - Every painted (non-sea/harbour) tile bevels against "empty" neighbours.
      - Sea and harbour tiles are treated as "empty canvas" for ALL tile types.
      - Marsh tiles additionally treat adjacent buildable tiles as "empty", so
        the interior marsh→buildable boundary also gets a bevel — but ONLY on the
        marsh side.  Buildable tiles never bevel against marsh, eliminating the
        double-cut that would otherwise create mismatched-colour triangles.
      - A bevel is only assigned when both open neighbours share the same type
        (mixed corners — e.g. north=sea, east=buildable — are left as 90° squares).

    Bit encoding (same as C# AnnoObject.TileQuadrants):
      1=W  2=S  4=E  8=N   (kept inner quarters, i.e. the non-cut half of the tile)
    """
    quads = bytearray(grid_w * grid_h)

    def get_type(tx, ty):
        if tx < 0 or ty < 0 or tx >= grid_w or ty >= grid_h:
            return TILE_SEA
        return tiles[ty * grid_w + tx]

    _coast = (TILE_SEA, TILE_HARBOUR)

    for ty in range(grid_h):
        for tx in range(grid_w):
            t = get_type(tx, ty)
            if t in _coast:
                continue   # sea/harbour are the "empty canvas" — they never bevel

            tn = get_type(tx,     ty - 1)
            ts = get_type(tx,     ty + 1)
            tw = get_type(tx - 1, ty    )
            te = get_type(tx + 1, ty    )

            # "open" = coast for all tiles; buildable is also open for marsh and land tiles.
            # This mirrors C#: marsh and land tiles are "painted" and bevel against
            # unpainted (buildable) neighbours.  Buildable tiles are unpainted so they
            # never bevel back → no double-cut at any interior boundary.
            interior = t in (TILE_MARSH, TILE_LAND, TILE_RIVERBANK, TILE_FERTILE)
            # The Nile riverbank also bevels against unbuildable land (on the
            # riverbank side, like marsh against buildable land): its fields
            # end on a 45° edge there.
            open_types = ((TILE_BUILDABLE, TILE_LAND) if t == TILE_RIVERBANK
                          else (TILE_BUILDABLE,) if interior else ())
            n = tn in _coast or tn in open_types
            s = ts in _coast or ts in open_types
            w = tw in _coast or tw in open_types
            e = te in _coast or te in open_types

            if (n ^ s) and (e ^ w):
                # Only cut when both open sides have the same neighbour type —
                # mixed corners (sea on one side, buildable on the other) are left square.
                if   n and e and tn == te: quads[ty * grid_w + tx] = 0b0011  # NE cut
                elif n and w and tn == tw: quads[ty * grid_w + tx] = 0b0110  # NW cut
                elif s and e and ts == te: quads[ty * grid_w + tx] = 0b1001  # SE cut
                elif s and w and ts == tw: quads[ty * grid_w + tx] = 0b1100  # SW cut

    return quads


# ── Single-island extraction ──────────────────────────────────────────────────

def _rotate_180(data) -> bytearray:
    """Rotate a row-major grid by 180°.

    Roman/Celtic .a7m grids start at the north-east corner (u runs west, v runs
    south), Aegyptus valley pieces at the south-west corner (u = X - Position.X,
    v = Z - Position.Z; verified against savegame buildings).  Aegyptus grids
    are rotated so every island in island_data.json shares the Roman
    convention that the canvas and the savegame importer rely on.
    """
    return bytearray(reversed(bytes(data)))


def is_south_origin(name: str) -> bool:
    return name.lower().startswith('egypt')


def extract_island(a7m_path: Path, work_dir: Path) -> dict | None:
    island_dir = work_dir / a7m_path.stem
    island_dir.mkdir(parents=True, exist_ok=True)

    # Step 1 – extract gamedata.data from the .a7m archive
    result = subprocess.run(
        [RDA_CONSOLE, 'extract',
         '-f', str(a7m_path),
         '-o', str(island_dir),
         '--filter', 'gamedata',
         '-y', '-n'],
        capture_output=True, text=True,
    )
    gamedata = island_dir / 'gamedata.data'
    if not gamedata.exists():
        print(f"    ERROR: gamedata.data not extracted — {result.stderr[:200]}")
        return None

    # Step 2 – decompress + interpret (run from island_dir so FileDBReader finds the file)
    result = subprocess.run(
        [FILEDB_READER, 'decompress',
         '-f', 'gamedata.data',
         '-i', INTERPRETER,
         '-y'],
        capture_output=True, text=True,
        cwd=str(island_dir),
    )
    xml_path = island_dir / 'gamedata.xml'
    if not xml_path.exists() or xml_path.stat().st_size == 0:
        print(f"    ERROR: gamedata.xml not produced — {result.stderr[:200]}")
        return None

    # Step 3 – parse XML
    try:
        root = _load_xml(xml_path)
    except ET.ParseError as exc:
        print(f"    ERROR: XML parse error — {exc}")
        return None

    # Grid dimensions
    ws_node = root.find('.//WorldSize')
    if ws_node is None or not (ws_node.text or '').strip():
        print("    ERROR: WorldSize not found")
        return None
    parts = ws_node.text.split()
    grid_w, grid_h = int(parts[0]), int(parts[1])

    # Playable area bounding box [x0, y0, x1, y1]
    pa_node = root.find('.//PlayableArea')
    if pa_node is not None and (pa_node.text or '').strip():
        playable = [int(v) for v in pa_node.text.split()]
    else:
        playable = [0, 0, grid_w, grid_h]

    # AreaIDs (always available)
    area_ids_node = root.find('.//AreaIDs')
    if area_ids_node is None:
        print("    ERROR: AreaIDs not found")
        return None
    area_ids = _parse_area_ids_raw(area_ids_node, grid_w, grid_h)

    # Optional grids (may not be present / parseable with the V1 interpreter)
    water_node = root.find('.//WorldManager/Water')
    if water_node is None:
        water_node = root.find('.//Water')
    river_node = root.find('.//WorldManager/RiverGrid')
    if river_node is None:
        river_node = root.find('.//RiverGrid')
    irrig_node = root.find('.//IrrigationManager/m_StaticTileGrid')
    if irrig_node is None:
        irrig_node = root.find('.//m_StaticTileGrid')

    # invert=True: in the raw bits 0=water, 1=dry; after invert: 1=water
    water = _parse_bits(water_node, grid_w, grid_h, invert=True)
    river = _parse_bits(river_node, grid_w, grid_h, invert=False)
    irrig = _parse_byte_blocks(irrig_node, grid_w, grid_h)

    found = []
    if water: found.append('water')
    if river: found.append('river')
    if irrig: found.append('irrigation')
    extra = f"  [{', '.join(found)}]" if found else '  [AreaIDs only]'

    # Step 4 – classify tiles
    egypt = is_south_origin(a7m_path.stem)
    tiles = _classify_tiles(area_ids, water, river, irrig, grid_w, grid_h, egypt=egypt)
    if egypt:
        tiles = _rotate_180(tiles)

    # Stats
    counts = {v: tiles.count(v) for v in (TILE_SEA, TILE_LAND, TILE_BUILDABLE,
                                           TILE_HARBOUR, TILE_MARSH,
                                           TILE_RIVERBANK, TILE_FERTILE)}
    overlay = (f"  riverbank={counts[TILE_RIVERBANK]}  fertile={counts[TILE_FERTILE]}"
               if egypt else f"  marsh={counts[TILE_MARSH]}")
    print(
        f"    {grid_w}x{grid_h}"
        f"  build={counts[TILE_BUILDABLE]}"
        f"  land={counts[TILE_LAND]}"
        f"  harbour={counts[TILE_HARBOUR]}"
        f"{overlay}"
        f"{extra}"
    )

    unknown_ids = {aid for aid in area_ids
                   if aid not in (0x0000, 0x0001) and not _is_buildable_area(aid)}
    if unknown_ids:
        print(f"    WARN: unknown AreaIDs: {[f'0x{a:04X}' for a in sorted(unknown_ids)]}")

    # Compute 45° diagonal cut masks and pack into tile bytes.
    # Lower nibble = tile type (0-4), upper nibble = quadrant mask (0=full).
    quads = _compute_quadrants(tiles, grid_w, grid_h)
    n_cuts = sum(1 for q in quads if q)
    print(f"    cuts={n_cuts}")
    packed = bytes((quads[i] << 4) | tiles[i] for i in range(grid_w * grid_h))

    return {
        'width':         grid_w,
        'height':        grid_h,
        'playable_area': playable,
        'tiles': base64.b64encode(packed).decode('ascii'),
    }


# ── Active territory (.a7minfo) ──────────────────────────────────────────────

def _le_int32s(hex_str: str) -> list[int]:
    raw = bytes.fromhex(hex_str.strip())
    return [int.from_bytes(raw[i:i + 4], 'little', signed=True)
            for i in range(0, len(raw) - 3, 4)]


def read_active_territory(info_path: Path, work_dir: Path) -> dict | None:
    """Decode the island's playable territory from its .a7minfo.

    Aegyptus pieces are jigsaw parts whose square maps overlap; only the
    ActiveMapRect / ActiveMapGrid part of each square belongs to the piece.
    Both use the raw .a7m grid frame (x = u, y = v); grid rows are LSB-first
    bitfields padded to 32 bits.  For south-origin islands the result is
    rotated like their tiles, so it is always in the stored-tile frame.
    """
    tmp = work_dir / '_info'
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / info_path.name
    shutil.copyfile(info_path, src)
    subprocess.run([FILEDB_READER, 'decompress', '-f', src.name, '-y'],
                   capture_output=True, text=True, cwd=str(tmp))
    xml_path = src.with_suffix('.xml')
    if not xml_path.exists():
        return None
    try:
        root = _load_xml(xml_path)
    except ET.ParseError:
        return None
    finally:
        xml_path.unlink(missing_ok=True)
        src.unlink(missing_ok=True)

    rect_node, size_node = root.find('.//ActiveMapRect'), root.find('.//MapSize')
    if rect_node is None or not (rect_node.text or '').strip():
        return None
    rotate = is_south_origin(info_path.stem)
    map_w, map_h = (_le_int32s(size_node.text) + [0, 0])[:2] if size_node is not None else (0, 0)
    x0, y0, x1, y1 = _le_int32s(rect_node.text)[:4]
    if rotate and map_w and map_h:
        x0, y0, x1, y1 = map_w - x1, map_h - y1, map_w - x0, map_h - y0
    out: dict = {'active_rect': [x0, y0, x1, y1]}
    grid = root.find('.//ActiveMapGrid')
    if grid is not None and map_w:
        gx = _le_int32s(grid.findtext('x', ''))
        gy = _le_int32s(grid.findtext('y', ''))
        bits = bytes.fromhex((grid.findtext('bits') or '').strip())
        if gx and gy and bits and gx[0] > 0:
            w, h = gx[0], gy[0]
            stride = (w + 31) // 32 * 4
            if rotate:
                cells = [bits[r * stride + c // 8] >> (c % 8) & 1
                         for r in range(h) for c in range(w)][::-1]
                packed = bytearray(stride * h)
                for i, on in enumerate(cells):
                    if on:
                        r, c = divmod(i, w)
                        packed[r * stride + c // 8] |= 1 << (c % 8)
                bits = bytes(packed)
            out['active_grid'] = {
                'w': gx[0], 'h': gy[0], 'cell': map_w // gx[0],
                'bits': base64.b64encode(bits).decode('ascii'),
            }
    return out


# ── Building slots (.a7minfo + gamedata) ─────────────────────────────────────

_RE_OBJECT_DIR = re.compile(
    r'<ID>(-?\d+)</ID>(?:(?!<ID>).){0,200}?<Position>[^<]*</Position>\s*<Direction>([^<]*)</Direction>',
    re.S)


def _gamedata_xml(a7m_path: Path, work_dir: Path) -> Path | None:
    """Unpack the island's gamedata.data to XML (cached in work_dir)."""
    island_dir = work_dir / a7m_path.stem
    island_dir.mkdir(parents=True, exist_ok=True)
    xml_path = island_dir / 'gamedata.xml'
    if xml_path.exists() and xml_path.stat().st_size:
        return xml_path
    subprocess.run([RDA_CONSOLE, 'extract', '-f', str(a7m_path), '-o', str(island_dir),
                    '--filter', 'gamedata', '-y', '-n'], capture_output=True, text=True)
    if not (island_dir / 'gamedata.data').exists():
        return None
    subprocess.run([FILEDB_READER, 'decompress', '-f', 'gamedata.data', '-i', INTERPRETER, '-y'],
                   capture_output=True, text=True, cwd=str(island_dir))
    return xml_path if xml_path.exists() and xml_path.stat().st_size else None


def read_slots(info_path: Path, a7m_path: Path, grid_w: int, grid_h: int,
               work_dir: Path) -> list:
    """Mountain/river/marsh slots of an island as [kind, fixed, u, v, degrees].

    The .a7minfo lists each slot's asset, object id and exact position
    (ObjectMetaInfo/RandomSlotObjects); the direction exists only on the object
    itself in gamedata.data.  Coordinates use the stored-tile frame: south-origin
    islands are rotated like their tiles, so all islands share one convention.
    """
    tmp = work_dir / '_info'
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / info_path.name
    shutil.copyfile(info_path, src)
    subprocess.run([FILEDB_READER, 'decompress', '-f', src.name, '-y'],
                   capture_output=True, text=True, cwd=str(tmp))
    xml_path = src.with_suffix('.xml')
    try:
        node = _load_xml(xml_path).find('.//RandomSlotObjects') if xml_path.exists() else None
    except ET.ParseError:
        node = None
    finally:
        xml_path.unlink(missing_ok=True)
        src.unlink(missing_ok=True)
    if node is None or not len(node):
        return []

    entries = []
    kids = list(node)
    for key, objs in zip(kids[::2], kids[1::2]):
        asset = int.from_bytes(bytes.fromhex(key.text.strip()), 'little')
        kind_fixed = SLOT_ASSETS.get(asset)
        if kind_fixed is None:
            print(f"    WARN: unknown slot asset {asset}")
            continue
        for obj in objs:
            oid = int.from_bytes(bytes.fromhex(obj.findtext('ObjectId')), 'little', signed=True)
            x, _, z = struct.unpack('<3f', bytes.fromhex(obj.findtext('Position')))
            entries.append((kind_fixed, oid, x, z))
    if not entries:
        return []

    gd = _gamedata_xml(a7m_path, work_dir) if a7m_path.exists() else None
    if gd is None:
        print("    WARN: no gamedata - slot directions unknown")
        return []
    text = gd.read_text(encoding='utf-8', errors='replace')
    directions = {int(m.group(1)): float(m.group(2).replace(',', '.'))
                  for m in _RE_OBJECT_DIR.finditer(text)}

    rotate = is_south_origin(info_path.stem)
    out = []
    for (kind, fixed), oid, x, z in entries:
        deg = math.degrees(directions.get(oid, 0.0)) % 360
        if rotate:
            x, z, deg = grid_w - x, grid_h - z, (deg + 180) % 360
        out.append([kind, int(fixed), round(x, 3), round(z, 3), round(deg, 1)])
    return out


# ── Coast tiles (terrain height) ─────────────────────────────────────────────

# The island files have no coast grid (SessionCoastManager is empty, also in savegames).
# Coast tiles follow from the terrain instead: land below a height limit near harbour
# tiles.  Heights are 1/64 world units; the Aegyptus shore plateau lies higher and runs
# far inland, which is what the distance limit separates.  Scored through the placement
# check on 47 savegame islands: 224 of 225 coastal and 6390 of 6396 normal buildings pass.
_COAST_HEIGHT_LIMIT = 64
_COAST_HEIGHT_LIMIT_SOUTH = 80
_COAST_MAX_DISTANCE = 5
_COAST_POCKET_MAX = 12      # tiles
_COAST_GAP_MAX = 3          # tiles

_RE_HEIGHTMAP = re.compile(
    r'<TerrainManager>.*?<HeightMap>\s*<Width>(\d+)</Width>\s*<Height>(\d+)</Height>\s*<HeightMap>([^<]*)</HeightMap>',
    re.S)


def _on_shore(coast: np.ndarray, harbour: np.ndarray) -> np.ndarray:
    """The coast tiles connected edge to edge to a harbour; low ground elsewhere is just
    low ground."""
    def grow(m):
        out = m.copy()
        out[1:, :] |= m[:-1, :]
        out[:-1, :] |= m[1:, :]
        out[:, 1:] |= m[:, :-1]
        out[:, :-1] |= m[:, 1:]
        return out
    reached = grow(harbour) & coast
    while True:
        more = grow(reached) & coast
        if (more == reached).all():
            return reached
        reached = more


def _close_coast_gaps(coast: np.ndarray, land: np.ndarray) -> np.ndarray:
    """Beach ridges reach the height limit with lower ground behind them, leaving a thin
    stripe of "normal" land inside the coast: land with coast on two opposite sides, at
    most _COAST_GAP_MAX tiles across, becomes coast."""
    def shifted(mask, dy, dx):
        out = np.zeros_like(mask)
        h, w = mask.shape
        out[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = \
            mask[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)]
        return out
    closed = coast.copy()
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        for before in range(1, _COAST_GAP_MAX + 1):
            for after in range(1, _COAST_GAP_MAX + 2 - before):
                closed |= land & shifted(coast, before * dy, before * dx) & shifted(coast, -after * dy, -after * dx)
    return closed


def _fill_coast_pockets(coast: np.ndarray, land: np.ndarray, harbour: np.ndarray) -> np.ndarray:
    """Terrain bumps leave small patches of land enclosed by coast: they become coast.
    Land only counts as enclosed with coast (or harbour) on every side."""
    h, w = coast.shape
    out = coast.copy()
    seen = coast | ~land
    for sy, sx in zip(*np.nonzero(~seen)):
        if seen[sy, sx]:
            continue
        seen[sy, sx] = True
        patch, stack = [], [(sy, sx)]
        enclosed = True
        while stack:
            y, x = stack.pop()
            patch.append((y, x))
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if not (0 <= ny < h and 0 <= nx < w):
                    enclosed = False
                elif not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
                elif not land[ny, nx] and not harbour[ny, nx]:
                    enclosed = False
        if enclosed and len(patch) <= _COAST_POCKET_MAX:
            for p in patch:
                out[p] = True
    return out


def read_coast(gd_xml: Path, tiles_b64: str, grid_w: int, grid_h: int, south: bool) -> str | None:
    """Coast mask in the stored-tile frame: zlib + base64 of one byte per tile."""
    m = _RE_HEIGHTMAP.search(gd_xml.read_text(encoding='utf-8', errors='replace'))
    if m is None:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    heights = np.array(m.group(3).split(), dtype=np.int32).reshape(h, w)
    heights[heights > 32767] -= 65536
    # Two samples per tile: the 3×3 samples of a tile share its edges with the neighbours.
    lowest = np.min(np.stack([heights[a::2, b::2][:grid_h, :grid_w] for a in (0, 1, 2) for b in (0, 1, 2)]), axis=0)
    if south:
        lowest = lowest[::-1, ::-1]
    tiles = (np.frombuffer(base64.b64decode(tiles_b64), dtype=np.uint8) & 0x0F).reshape(grid_h, grid_w)
    land = np.isin(tiles, (TILE_BUILDABLE, TILE_MARSH, TILE_FERTILE))

    near = tiles == TILE_HARBOUR
    ring = near
    for _ in range(_COAST_MAX_DISTANCE):
        grown = np.zeros_like(ring)
        grown[1:, :] |= ring[:-1, :]
        grown[:-1, :] |= ring[1:, :]
        grown[:, 1:] |= ring[:, :-1]
        grown[:, :-1] |= ring[:, 1:]
        ring = grown & ~near
        near = near | ring
    limit = _COAST_HEIGHT_LIMIT_SOUTH if south else _COAST_HEIGHT_LIMIT
    coast = land & near & (lowest < limit)
    coast = _close_coast_gaps(_on_shore(coast, tiles == TILE_HARBOUR), land)
    coast = _fill_coast_pockets(coast, land, tiles == TILE_HARBOUR)
    return base64.b64encode(zlib.compress(coast.astype(np.uint8).tobytes(), 9)).decode('ascii')


# ── Main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description='Extract Anno 117 island outlines.')
    parser.add_argument(
        '--island-dir', default=r'd:\117 mods\anno117-layouttool\island_files',
        help='Directory containing .a7m island files')
    parser.add_argument(
        '--output', default=r'd:\117 mods\anno117-layouttool\data\island_data.json',
        help='Output JSON file path')
    parser.add_argument(
        '--info-dir', default=None,
        help='Directory with the matching .a7minfo files (default: --island-dir)')
    parser.add_argument(
        '--info-only', action='store_true',
        help='Only (re)read the .a7minfo territories and slots into the existing output JSON')
    parser.add_argument(
        '--only', nargs='+', metavar='ISLAND', default=None,
        help='Re-extract only these islands (file names without .a7m) and update them in '
             'the existing output JSON; the other islands stay as they are')
    parser.add_argument(
        '--keep-tmp', action='store_true',
        help='Keep the temporary extraction directory for debugging')
    args = parser.parse_args()
    _use_installed_tools()

    island_dir  = Path(args.island_dir)
    output_path = Path(args.output)
    info_dir    = Path(args.info_dir) if args.info_dir else island_dir

    # The game's data tree nests .a7minfo files in per-island folders.
    info_files = {p.stem: p for p in info_dir.rglob('*.a7minfo')}

    def add_territory(name: str, data: dict) -> None:
        info = info_files.get(name)
        terr = read_active_territory(info, work_dir) if info else None
        for k in ('active_rect', 'active_grid', 'slots', 'coast'):
            data.pop(k, None)
        if terr:
            data.update(terr)
            print(f"    active_rect={terr['active_rect']}")
        slots = (read_slots(info, island_dir / f'{name}.a7m', data['width'], data['height'],
                            work_dir) if info else [])
        if slots:
            data['slots'] = slots
            print(f"    slots={len(slots)}")
        a7m = island_dir / f'{name}.a7m'
        gd = _gamedata_xml(a7m, work_dir) if a7m.exists() else None
        if gd is not None:
            coast = read_coast(gd, data['tiles'], data['width'], data['height'], is_south_origin(name))
            if coast:
                data['coast'] = coast
            shutil.rmtree(gd.parent, ignore_errors=True)

    if args.info_only:
        work_dir = Path(tempfile.mkdtemp(prefix='island_info_'))
        try:
            with open(output_path, encoding='utf-8') as f:
                payload = json.load(f)
            for name, data in payload['islands'].items():
                print(f"  {name}")
                add_territory(name, data)
            with open(output_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, separators=(',', ':'))
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        return

    a7m_files = sorted(island_dir.glob('*.a7m'))
    islands: dict = {}
    if args.only:
        wanted = set(args.only)
        missing = wanted - {p.stem for p in a7m_files}
        if missing:
            print(f"Not in {island_dir}: {', '.join(sorted(missing))}")
            sys.exit(1)
        a7m_files = [p for p in a7m_files if p.stem in wanted]
        if output_path.exists():
            with open(output_path, encoding='utf-8') as f:
                islands = json.load(f).get('islands', {})
    if not a7m_files:
        print(f"No .a7m files found in {island_dir}")
        sys.exit(1)

    print(f"Found {len(a7m_files)} island file(s) in {island_dir}")
    work_dir = Path(tempfile.mkdtemp(prefix='island_extract_'))
    print(f"Working directory: {work_dir}\n")

    ok = 0

    try:
        for a7m in a7m_files:
            print(f"  {a7m.name}")
            data = extract_island(a7m, work_dir)
            if data:
                add_territory(a7m.stem, data)
                islands[a7m.stem] = data
                ok += 1
            else:
                print(f"    SKIPPED")
                if args.only and a7m.stem in islands:
                    print(f"    (keeping the previous data of {a7m.stem})")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {'version': 3, 'islands': islands}
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, separators=(',', ':'))

        size_kb = output_path.stat().st_size // 1024
        print(f"\nDone: {ok}/{len(a7m_files)} islands -> {output_path} ({size_kb} KB)")

    finally:
        if args.keep_tmp:
            print(f"Kept tmp dir: {work_dir}")
        else:
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == '__main__':
    main()
