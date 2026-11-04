"""
Anno 117 Layout Tool - toolkit-neutral UI helpers
Settings persistence, build-menu tables, production-chain tree parsing and
icon images (PIL), shared by the Tk and the Qt user interface.
"""
import json
import os
from typing import Optional

from config import SETTINGS_DIR, SETTINGS_FILE, REGION_ICONS, get_category_color, resource_path
from data_manager import BuildingData

try:
    from PIL import Image, ImageDraw, ImageEnhance
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False


# ── Settings ──────────────────────────────────────────────────────────────────

def load_settings() -> dict:
    """Load application settings from disk."""
    defaults = {
        'language': 'english',
        'first_run': True,
        'export_include_info': False,
        'building_color_overrides': {},
        'category_color_overrides': {},
        'light_mode': False,
        'show_45_grid': True,
        'road_show_outline': True,
        'road_show_icon': True,
        'module_show_icon': True,
        'line_mode': False,
        'module_rect_mode': False,
    }
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, encoding='utf-8') as f:
                data = json.load(f)
            defaults.update(data)
        except Exception:
            pass
    return defaults


def save_settings(settings: dict):
    """Persist application settings to disk."""
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
        json.dump(settings, f, indent=2)


# ── Build menu tables ─────────────────────────────────────────────────────────

# Quick-access entries keyed by region.
# Building entries: {'guid': int, 'label': str}
# Infrastructure-category entries: {'infra_cat_guid': int, 'label': str} - opens a popup.
QUICK_ACCESS = {
    'Roman':  [
        {'guid': 8541,  'label': 'Road'},
        {'guid': 23996, 'label': 'Paved Road'},
        {'guid': 77947, 'label': 'Marble Road'},
        {'guid': 3087,  'label': 'Res.'},
        {'guid': 3310,  'label': 'WH'},
        {'infra_cat_guid': 41370, 'label': 'Watch'},   # City Watch category
    ],
    'Celtic': [
        {'guid': 24355, 'label': 'Road'},
        {'guid': 24357, 'label': 'Paved Road'},
        {'guid': 77948, 'label': 'Marble Road'},
        {'guid': 6414,  'label': 'Res.'},
        {'guid': 7055,  'label': 'WH'},
        {'infra_cat_guid': 41341, 'label': 'Watch'},   # City Watch category
    ],
    'Egyptian': [
        {'guid': 150549, 'label': 'Road'},
        {'guid': 153325, 'label': 'Paved Road'},
        {'guid': 153326, 'label': 'Marble Road'},
        {'guid': 149684, 'label': 'Res.'},
        {'guid': 149842, 'label': 'WH'},
        {'infra_cat_guid': 152980, 'label': 'Watch'},   # City Watch category
    ],
}

MATERIALS_ICON = 'data/ui/fhd/base/icon_content/building/icon_3d_construction_category_materials.png'
INFRA_ICON = 'data/ui/fhd/base/icon_content/building/icon_3d_construction_main_group_construction.png'
ORNAMENTS_ICON = 'data/ui/fhd/base/icon_content/building/icon_3d_construction_main_group_ornaments.png'


def loc(name, lang: str) -> str:
    """Localised text of a {'english': …, 'german': …} name (or a plain string)."""
    if isinstance(name, dict):
        return name.get(lang) or name.get('english', '')
    return str(name)


def home_region(bd: BuildingData, current_region: Optional[str]) -> Optional[str]:
    """None if bd can be built in current_region, else the region it belongs to."""
    regions = bd.associated_regions or []
    if not current_region or not regions or current_region in regions:
        return None
    return regions[0]


# ── Production chain tree (post-order JSON → tree of input connections) ───────

def parse_chain_tree(buildings):
    """
    The buildings list is a post-order traversal of the production tree
    (leaves before parents, higher tier = deeper leaf).
    Recover the tree by stacking: when a node at tier T is processed,
    pop all stack nodes whose tier > T - those are its direct inputs.
    Returns a list of root nodes (typically just the tier-0 building).
    Each node is a dict with 'guid', 'tier', 'inputs', and 'parent' keys.
    """
    stack = []
    for b in buildings:
        node = {'guid': b.get('guid'), 'tier': b.get('tier', 0),
                'inputs': [], 'parent': None}
        inputs = []
        while stack and stack[-1]['tier'] > node['tier']:
            child = stack.pop()
            child['parent'] = node
            inputs.insert(0, child)   # preserve JSON order
        node['inputs'] = inputs
        stack.append(node)
    return stack   # remaining nodes are roots (usually just the tier-0 building)


def leaf_count(node) -> int:
    """Number of leaves in this subtree (= grid rows it occupies)."""
    if not node['inputs']:
        return 1
    return sum(leaf_count(c) for c in node['inputs'])


def assign_rows(node, start, out):
    """DFS row assignment: node occupies [start, start+leaf_count)."""
    lc = leaf_count(node)
    out[id(node)] = (start, start + lc)
    cur = start
    for child in node['inputs']:
        assign_rows(child, cur, out)
        cur += leaf_count(child)


# ── Icon images (PIL) ─────────────────────────────────────────────────────────

_pil_cache: dict = {}


def _hex_to_rgb(h: str) -> tuple:
    h = h.lstrip('#')
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def pil_icon_from_path(icon_path: str, size: int):
    """RGBA PIL image of an icon file, resized to size×size (cached), or None."""
    if not PIL_AVAILABLE or not icon_path:
        return None
    key = (icon_path, size)
    if key in _pil_cache:
        return _pil_cache[key]
    full = resource_path(icon_path)
    img = None
    try:
        if os.path.exists(full):
            img = Image.open(full).convert('RGBA').resize((size, size), Image.LANCZOS)
    except Exception:
        img = None
    _pil_cache[key] = img
    return img


def pil_building_icon(bd: BuildingData, size: int):
    """Building icon, or a category-coloured tile with a 2-letter abbreviation."""
    if not PIL_AVAILABLE:
        return None
    if bd.icon_path:
        img = pil_icon_from_path(bd.icon_path, size)
        if img:
            return img
    key = (f'_fallback_{bd.guid}', size)
    if key in _pil_cache:
        return _pil_cache[key]
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    r, g, b = _hex_to_rgb(get_category_color(bd.get_category_english()))
    draw.rectangle([1, 1, size - 2, size - 2], fill=(r, g, b, 200), outline=(200, 200, 200, 120), width=1)
    try:
        draw.text((size // 2, size // 2), bd.get_name('english')[:2].upper(),
                  fill=(255, 255, 255, 220), anchor='mm')
    except Exception:
        pass
    _pil_cache[key] = img
    return img


def pil_foreign_building_icon(bd: BuildingData, size: int, home: str):
    """Greyed-out building icon with the home region's glyph in the lower-right
    corner, for buildings in a chain that must be built in another region."""
    if not PIL_AVAILABLE:
        return None
    key = (f'_foreign_{bd.guid}_{home}', size)
    if key in _pil_cache:
        return _pil_cache[key]
    base = None
    if bd.icon_path and os.path.exists(resource_path(bd.icon_path)):
        try:
            base = Image.open(resource_path(bd.icon_path)).convert('RGBA').resize(
                (size, size), Image.LANCZOS)
        except Exception:
            base = None
    if base is None:
        base = Image.new('RGBA', (size, size), (90, 90, 90, 200))
    alpha = base.getchannel('A')
    grey = ImageEnhance.Brightness(base.convert('L').convert('RGB')).enhance(0.55).convert('RGBA')
    grey.putalpha(alpha.point(lambda a: a * 3 // 4))
    badge_path = REGION_ICONS.get(home)
    if badge_path and os.path.exists(resource_path(badge_path)):
        b = max(12, size * 2 // 5)
        glyph = Image.open(resource_path(badge_path)).convert('RGBA').resize((b - 4, b - 4), Image.LANCZOS)
        disc = Image.new('RGBA', (b, b), (0, 0, 0, 0))
        ImageDraw.Draw(disc).ellipse([0, 0, b - 1, b - 1], fill=(30, 26, 18, 235),
                                     outline=(200, 160, 60, 255))
        disc.alpha_composite(glyph, (2, 2))
        grey.alpha_composite(disc, (size - b, size - b))
    _pil_cache[key] = grey
    return grey
