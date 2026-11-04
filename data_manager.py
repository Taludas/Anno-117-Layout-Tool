"""
Anno 117 Layout Tool - Data Manager
Loads and provides access to building-data.json and construction-menu.json
"""
import re
import json
import os
import math
from typing import Optional
from config import resource_path, REGION_DISPLAY, get_category_color


ATTRIBUTE_ICONS: dict = {
    'Belief':       'data/ui/fhd/base/icon_content/religion/icon_2d_religion.png',
    'FireSafety':   'data/ui/fhd/base/icon_content/attributes/icon_2d_fire_safety.png',
    'Happiness':    'data/ui/fhd/base/icon_content/attributes/icon_2d_happiness.png',
    'Health':       'data/ui/fhd/base/icon_content/attributes/icon_2d_health.png',
    'Knowledge':    'data/ui/fhd/base/icon_content/attributes/icon_2d_techtree_knowledge.png',
    'Money':        'data/ui/fhd/base/icon_content/attributes/icon_2d_income.png',
    'Population':   'data/ui/fhd/base/icon_content/attributes/icon_2d_population.png',
    'Prestige':     'data/ui/fhd/base/icon_content/attributes/icon_2d_prestige.png',
    'Productivity': 'data/ui/fhd/base/icon_content/generic/icon_2d_productivity.png',
    'Maintenance':  'data/ui/fhd/base/icon_content/generic/icon_2d_consumption.png',
}

ATTRIBUTE_DISPLAY_NAMES: dict = {
    'FireSafety': 'Fire Safety',
}

ITEM_RARITY_ORDER: dict = {
    'Common': 0, 'Rare': 1, 'Epic': 2, 'Legendary': 3, 'Unique': 4,
}

# ── Aegyptus riverbank (Nile embankment) rules ───────────────────────────────
# Taken from the game's asset templates (ProductionEmbankment*, EmbankmentReplacement,
# FreeAreaType/TerrainType2 = Embankment). building-data.json leaves the riverbank
# farm variants out, so they are synthesised from their normal farm at load time.
# normal farm guid: (riverbank farm guid, riverbank field module guid, riverbank module limit)
EMBANKMENT_FARMS: dict[int, tuple[int, int, int]] = {
    151993: (155404, 155577, 80),    # Barley
    152142: (155405, 155578, 80),    # Flax
    151994: (155406, 155579, 70),    # Sesame
    152143: (155407, 155576, 100),   # Wheat
    152144: (155408, 155575, 60),    # Hemp
    152151: (155409, 155413, 60),    # Oats
}
# Warehouses have a riverbank twin as well (template WarehouseEmbankment).
EMBANKMENT_WAREHOUSES: dict[int, int] = {149842: 182646, 149848: 182647, 149849: 182648}
# Everything with the game's normal/riverbank switch: normal guid -> riverbank guid
EMBANKMENT_VARIANTS: dict[int, int] = {**{n: rb for n, (rb, _m, _l) in EMBANKMENT_FARMS.items()},
                                       **EMBANKMENT_WAREHOUSES}
EMBANKMENT_NORMAL_OF: dict[int, int] = {rb: n for n, rb in EMBANKMENT_VARIANTS.items()}
# Field modules that may only be placed on riverbank tiles (incl. the Reed Patch)
EMBANKMENT_MODULES = frozenset({152002} | {m for _rb, m, _l in EMBANKMENT_FARMS.values()})
# Buildings whose footprint must sit on riverbank tiles (templates ProductionEmbankment*
# without a normal twin): Mud Drier, Reed Gatherer, Beadmaker, Wild Goose Chaser, Big Game Hunter
EMBANKMENT_BUILDINGS = frozenset({151998, 151997, 152064, 151999, 152000})
# Free-area buildings whose needed area counts riverbank tiles only:
# Beadmaker, Wild Goose Chaser, Big Game Hunter
EMBANKMENT_FREE_AREA = frozenset({152064, 151999, 152000})

# Aegyptus "Dry" field module variants (fields on non-irrigated soil, template
# <ModuleIrrigation><IrrigationRequirement>Dry) -> the regular field module.
DRY_FIELD_BASE: dict[int, int] = {
    154068: 151995,   # Barley
    154069: 152148,   # Flax
    154070: 151996,   # Sesame
    154056: 152146,   # Wheat
    154039: 152147,   # Grapes
    154057: 152149,   # Hemp
    153555: 152154,   # Oats
    154040: 152157,   # Lavender
    154058: 152158,   # Olives
    154041: 152150,   # Pomegranates
}

_RIVERBANK_SUFFIX = {'english': 'Riverbank', 'german': 'Flussufer'}

# Slot asset GUID -> (kind, fixed).  Fixed slots exist in every game; of the random
# ones the map generator activates only some (assets.xml: ActivateAll /
# MapGeneratorSlotCount).  M = mountain, R = river, S = Albion marsh.
SLOT_ASSETS: dict[int, tuple[str, bool]] = {
    2882:   ('M', False),   # Slot Roman Mountain
    37926:  ('M', True),    # Fixed Slot Roman Mountain
    5281:   ('M', False),   # Slot Celtic Mountain
    38473:  ('M', True),    # Fixed Slot Celtic Mountain
    150580: ('M', False),   # Slot Egyptian Mountain Random
    150581: ('M', True),    # Slot Egyptian Mountain Fixed
    2969:   ('R', False),   # Slot Roman River
    38471:  ('R', True),    # FixedSlot Roman River
    5282:   ('S', False),   # Slot Celtic Marsh
}
SLUICE_GATE = 9035          # the Albion building that goes on marsh slots

# assets.xml/templates.xml TerrainType "Water;Coast" or "Coast": may stand on coast and
# harbour tiles only.
COASTAL_BUILDINGS = frozenset({
    2796, 2955, 2956, 2957, 2958, 3402, 3403, 3406, 4115, 5278, 6054, 7037, 7038, 7039, 8431, 8580,
    8586, 10929, 29340, 29663, 31608, 31611, 33047, 33048, 37203, 37204, 38383, 41342, 41581, 42436,
    145104, 149683, 149791, 150642, 150645, 152204, 152205, 153010, 153121, 153332, 154552, 154720,
    155936, 159123, 174715, 174716, 179570, 179571})
QUAYS = frozenset({41342, 42436, 152205})
# Depots: with the right tech they no longer need to touch the shore.
DEPOTS = frozenset([4115, 29663, 159123])
# TerrainType Water;Coast;NormalLand: towers that can also stand out on the water.
WATER_TOWERS = frozenset({27890, 29546, 50972, 50974, 54955, 54990, 55002})
# TerrainType containing both Coast and NormalLand: fine on either.
COAST_OR_LAND_BUILDINGS = frozenset({27890, 29546, 50972, 50974, 54955, 54990, 55002, 149792, 153008,
                                     153397, 153398, 153399, 156001, 156008, 156009, 156010})
# A typical building per slot kind: all buildings of a kind share one footprint.
SLOT_REFERENCE_BUILDING = {'M': 2918, 'R': 2970, 'S': SLUICE_GATE}

# Island files nobody can settle: decoration, campaign and third-party islands,
# and the Aegyptus quadrants (the containers the valley islands are cut from).
_NOT_SETTABLE_ISLAND = re.compile(
    r'deco|campaign|3rdparty|trader|pirate|sectorproject|vill?age|quadrant', re.IGNORECASE)


class BuildingData:
    """Represents a single building definition from building-data.json."""
    __slots__ = (
        'guid', 'name', 'building_category', 'associated_regions',
        'width', 'height', 'icon_path',
        'construction_costs', 'maintenance_costs',
        'module_guid', 'module_limit', 'module_build_radius',
        'additional_module_guid', 'radius', 'free_area_productivity',
        'upgrade_guid', 'functional_effects', 'public_service_effect',
        'water_building', 'river_building', 'mountain_building', 'build_blocker',
    )

    def __init__(self, raw: dict):
        self.guid: int = raw['guid']
        self.name: dict = raw.get('name', {})
        self.building_category: dict = raw.get('buildingCategory', {})
        self.associated_regions: list = raw.get('associatedRegions') or []
        self.width: int = raw.get('width', 1)
        self.height: int = raw.get('height', 1)
        self.icon_path: str = raw.get('iconPath', '')
        self.construction_costs: list = raw.get('constructionCosts', [])
        self.maintenance_costs: list = raw.get('maintenanceCosts', [])
        self.module_guid: Optional[int] = raw.get('moduleGUID')
        self.module_limit: Optional[int] = raw.get('moduleLimit')
        self.module_build_radius: Optional[int] = raw.get('moduleBuildRadius')
        self.additional_module_guid: Optional[int] = raw.get('additionalModuleGUID')
        self.radius: Optional[dict] = raw.get('radius')
        self.free_area_productivity: Optional[dict] = raw.get('freeAreaProductivity')
        self.upgrade_guid: Optional[int] = raw.get('upgradeGUID')
        self.functional_effects: list = raw.get('functionalEffects') or []
        self.public_service_effect: Optional[int] = raw.get('publicServiceEffect')
        # True → strict water/harbour building (anchor at water-facing edge)
        # "optional" → can be placed on land or harbour (same anchor convention)
        # None → regular land building
        self.water_building = raw.get('waterBuilding')
        # True → river slot building (anchor has z0 from river-facing NW edge,
        # x0 = w/2 centred along the bank; short side z−z0 points toward land)
        self.river_building = raw.get('riverBuilding')
        # True → mountain/cliff building placed at 45° (mines, quarries, aqueduct
        # sources); must snap to the 45° grid on import.
        self.mountain_building = raw.get('mountainBuilding')
        # Offset from NW corner to game anchor: x0/z0 in building-local coords.
        # Water buildings: x0 ≈ 1 (from water-facing edge, so rc_x = bb_w−x0).
        # River buildings: z0 from river-facing NW edge (rc_y = z0 directly).
        self.build_blocker: Optional[dict] = raw.get('buildBlocker')

    def get_name(self, lang: str = 'english') -> str:
        if isinstance(self.name, dict):
            return self.name.get(lang) or self.name.get('english', f'GUID {self.guid}')
        return str(self.name)

    def get_category(self, lang: str = 'english') -> str:
        if isinstance(self.building_category, dict):
            return self.building_category.get(lang) or self.building_category.get('english', '')
        return str(self.building_category)

    def get_category_english(self) -> str:
        if isinstance(self.building_category, dict):
            return self.building_category.get('english', '')
        return str(self.building_category)

    def is_placeable(self) -> bool:
        """False for product/placeholder entries that have no building category."""
        cat = self.get_category_english()
        return bool(cat) and cat != 'None'

    def is_ornament(self) -> bool:
        return 'ornament' in self.get_category_english().lower()

    def get_rotated_size(self, rotation: int):
        """
        Return (w, h) tile footprint for the given rotation.
        Rotation 0/180 -> (width, height)
        Rotation 90/270 -> (height, width)
        Rotation 45/135/225/315 -> diamond footprint in 45-grid tiles
        """
        rot = rotation % 360
        if rot in (0, 180):
            return (self.width, self.height)
        elif rot in (90, 270):
            return (self.height, self.width)
        else:
            # 45° rotated: adjust side lengths to nearest 0.5 step of √2
            w45 = _snap_to_half_sqrt2(self.width)
            h45 = _snap_to_half_sqrt2(self.height)
            return (w45, h45)

    def get_45deg_grid_size(self):
        """Return the grid size in 45° sub-grid tiles when rotated 45°."""
        w45 = _snap_to_half_sqrt2(self.width)
        h45 = _snap_to_half_sqrt2(self.height)
        return (w45, h45)


def _snap_to_half_sqrt2(n: float) -> float:
    """
    Snap a tile count n to the nearest 0.5 × √2 multiple.
    Returns the snapped value (in normal grid tile units).
    """
    sqrt2 = math.sqrt(2)
    unit = 0.5 * sqrt2          # ≈ 0.7071
    steps = round(n / unit)     # nearest integer number of half-√2 steps
    steps = max(1, steps)
    return steps * unit         # value in normal grid tile units


def _snap_to_half_sqrt2_count(n: float) -> int:
    """Return the number of 45°-grid tile units (each of size unit = 0.5√2)."""
    sqrt2 = math.sqrt(2)
    unit = 0.5 * sqrt2
    steps = round(n / unit)
    return max(1, steps)


def _snap_45_anchor(gx_raw: float, gy_raw: float, nw: int, nh: int) -> tuple:
    """Snap a 45°-building anchor (NW corner of bbox) so all edges fall on diagonal
    grid lines. Mirrors the identical static method in CanvasWidget."""
    offset_u = 0.5 if nw % 2 == 1 else 0.0
    offset_v = 0.5 if nh % 2 == 1 else 0.0
    bbox_half = (nw + nh) * 0.25
    u_raw = gx_raw + gy_raw + 2 * bbox_half   # = Cx + Cy
    v_raw = gx_raw - gy_raw                    # = Cx - Cy
    u_snap = round(u_raw - offset_u) + offset_u
    v_snap = round(v_raw - offset_v) + offset_v
    cx_snap = (u_snap + v_snap) / 2
    cy_snap = (u_snap - v_snap) / 2
    return cx_snap - bbox_half, cy_snap - bbox_half


_ROAD_LIKE_INFRA_NAMES = frozenset({'Aqueduct', 'Drainage Channel', 'Water Channel'})

_LINEAR_PIECE_WORDS = ('Wall', 'Palisade', 'Hedge')


def _is_linear_piece(bd: 'BuildingData') -> bool:
    """Pieces of a drawn network (roads, aqueducts, channels, walls, hedges).
    On the 45° grid each one is a 2×2 diamond centred on a network node."""
    cat = bd.get_category_english()
    if 'Road' in cat:
        return True
    if cat == 'Infrastructure Building' and bd.get_name('english') in _ROAD_LIKE_INFRA_NAMES:
        return True
    return (bd.width == 1 and bd.height == 1
            and any(w in bd.get_name('english') for w in _LINEAR_PIECE_WORDS))


def _get_45_grid_counts(bd: 'BuildingData', rotation: int) -> tuple:
    """
    Return (nw, nh) in 45°-grid tile units for a 45°-family rotation.
    Roads and road-like infrastructure (Aqueduct, Drainage Channel) are always
    2×2 in the 45° grid so consecutive diagonal tiles share an edge.
    For other buildings: 45°/225° uses (width, height); 135°/315° swaps them.
    """
    if _is_linear_piece(bd):
        return (2, 2)
    rot = rotation % 360
    if rot in (45, 225):
        return (_snap_to_half_sqrt2_count(bd.width),
                _snap_to_half_sqrt2_count(bd.height))
    else:
        return (_snap_to_half_sqrt2_count(bd.height),
                _snap_to_half_sqrt2_count(bd.width))


class ProductData:
    """Represents a single product entry from product-data.json."""
    __slots__ = ('guid', 'name', 'icon_path', 'is_workforce')

    def __init__(self, raw: dict):
        self.guid: int = raw['guid']
        self.name: dict = raw.get('name', {})
        self.icon_path: str = raw.get('icon', '')
        self.is_workforce: bool = bool(raw.get('isWorkforce', False))

    def get_name(self, lang: str = 'english') -> str:
        if isinstance(self.name, dict):
            return self.name.get(lang) or self.name.get('english', f'#{self.guid}')
        return str(self.name)


class DataManager:
    """Loads and indexes building, construction menu and product data."""

    def __init__(self):
        self.buildings: dict[int, BuildingData] = {}
        self.construction_menu: dict = {}
        self.products: dict[int, ProductData] = {}
        self.effects: dict[str, dict] = {}         # GUID str -> effect dict
        self.buffs: dict[str, dict] = {}           # GUID str -> buff dict (tech)
        self.asset_pools: dict[str, dict] = {}     # GUID str -> pool dict
        self.needs: dict[str, dict] = {}           # GUID str -> need dict
        self.items: dict[str, dict] = {}           # GUID str -> item dict
        self.item_buffs: dict[str, dict] = {}      # GUID str -> buff dict (items)
        self._items_by_building: dict = {}         # building GUID -> [item dicts]
        self._island_data: dict = {}               # name -> {width, height, playable_area, tiles}
        self._island_version: int = 2              # tile encoding version
        self._loaded = False

        # User-customized colours (persisted in settings.json by the app)
        self.building_color_overrides: dict[int, str] = {}
        self.category_color_overrides: dict[str, str] = {}

    def load(self):
        if self._loaded:
            return
        self._load_buildings()
        self._load_construction_menu()
        self._load_products()
        self._load_effects()
        self._load_asset_pools()
        self._load_needs()
        self._load_items()
        self._load_island_data()
        self._apply_menu_overrides()
        self._loaded = True

    def _load_buildings(self):
        path = resource_path('data/building-data.json')
        if not os.path.exists(path):
            print(f"WARNING: building-data.json not found at {path}")
            return
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
        for guid_str, data in raw.items():
            bd = BuildingData(data)
            self.buildings[bd.guid] = bd
        self._synthesise_embankment_farms(raw)

    def _synthesise_embankment_farms(self, raw: dict):
        """Add the riverbank variant of each embankment farm and its field module,
        cloned from the normal farm/module with the riverbank guids and module limit."""
        def _suffixed(names: dict) -> dict:
            en = _RIVERBANK_SUFFIX['english']
            return {lang: f"{n} ({_RIVERBANK_SUFFIX.get(lang, en)})"
                    for lang, n in (names or {}).items()}

        for normal, (rb_guid, rb_module, rb_limit) in EMBANKMENT_FARMS.items():
            farm = raw.get(str(normal))
            if not farm or rb_guid in self.buildings:
                continue
            module = raw.get(str(farm.get('moduleGUID')))
            if module and rb_module not in self.buildings:
                m = dict(module, guid=rb_module, name=_suffixed(module.get('name')))
                self.buildings[rb_module] = BuildingData(m)
            f = dict(farm, guid=rb_guid, name=_suffixed(farm.get('name')),
                     moduleGUID=rb_module, moduleLimit=rb_limit,
                     additionalModuleGUID=None)
            self.buildings[rb_guid] = BuildingData(f)

    def _load_construction_menu(self):
        path = resource_path('data/construction-menu.json')
        if not os.path.exists(path):
            print(f"WARNING: construction-menu.json not found at {path}")
            return
        with open(path, encoding='utf-8') as f:
            self.construction_menu = json.load(f)

    def _apply_menu_overrides(self):
        """Inject tool-specific menu entries not present in the generated JSON."""
        # The game's "Tools" category (Demolish, Relocate, Upgrade, Cosmetic
        # Tool, Notae, ...) has no meaning in the layout tool.
        def _drop_tools(items: list) -> list:
            kept = []
            for it in items:
                name = it.get('name')
                eng = name.get('english') if isinstance(name, dict) else name
                if it.get('type') == 'category' and eng == 'Tools':
                    continue
                if isinstance(it.get('items'), list):
                    it['items'] = _drop_tools(it['items'])
                kept.append(it)
            return kept
        for region_data in self.construction_menu.values():
            if isinstance(region_data, dict):
                for section in region_data.values():
                    if isinstance(section, dict) and isinstance(section.get('items'), list):
                        section['items'] = _drop_tools(section['items'])

        # Some ornaments come without a building category in the extracted
        # data (e.g. Trimmed Hedge), which makes them unplaceable.  Anything
        # listed under Ornaments gets the Ornament category.
        ornament_cat = next((b.building_category for b in self.buildings.values()
                             if b.get_category_english() == 'Ornament'), None)
        def _menu_guids(items: list):
            for it in items:
                if it.get('type') == 'building' and it.get('guid') is not None:
                    yield it['guid']
                if isinstance(it.get('items'), list):
                    yield from _menu_guids(it['items'])
        if ornament_cat is not None:
            for region_data in self.construction_menu.values():
                orn = region_data.get('ornaments', {}) if isinstance(region_data, dict) else {}
                for guid in _menu_guids(orn.get('items', [])):
                    bd = self.buildings.get(guid)
                    if bd is not None and not bd.is_placeable():
                        bd.building_category = ornament_cat
        overrides = [
            # (region, guid_to_insert)
            ('Roman',    3402),    # Trading Post → Roman    Harbour Buildings
            ('Celtic',   7037),    # Trading Post → Celtic   Harbour Buildings
            ('Egyptian', 149683),  # Riverside Trading Post → Egyptian Harbour Buildings
        ]
        for region, guid in overrides:
            try:
                infra = self.construction_menu.get(region, {}).get('infrastructure', {})
                for cat in infra.get('items', []):
                    if (cat.get('type') == 'category'
                            and isinstance(cat.get('name'), dict)
                            and cat['name'].get('english') == 'Harbour Buildings'):
                        items = cat.setdefault('items', [])
                        if not any(x.get('guid') == guid for x in items):
                            bd = self.buildings.get(guid)
                            entry: dict = {'type': 'building', 'guid': guid}
                            if bd:
                                entry['name'] = bd.name
                            items.insert(0, entry)
                        break
            except (KeyError, TypeError, AttributeError):
                pass

        # Tier residences: the game only lists the basic residence under Infrastructure, not under its own tier tab. Show it as the first item of that tier's build list too, for quick access.
        tier_residences = {
            'Roman':  {'Liberti': 3087, 'Plebeians': 3141, 'Equites': 3142, 'Patricians': 3145},
            'Celtic': {'Waders': 6414, 'Smiths': 6471, 'Aldermen': 6472, 'Mercators': 6475, 'Nobles': 6514},
            # Note: the "Priest Residence" building (150585) sits under the
            # "Chanters" tier tab, not a "Priests" tab - confirmed against the
            # live construction-menu.json tier list.
            'Egyptian': {'Threshers': 149684, 'Potters': 150584, 'Chanters': 150585,
                        'Scribes': 150586, 'Gymnasiarchs': 150587},
        }
        for region, by_tier in tier_residences.items():
            try:
                tiers = self.construction_menu.get(region, {}).get('tiers', [])
                for tier in tiers:
                    tier_name = (tier.get('name') or {}).get('english')
                    guid = by_tier.get(tier_name)
                    if guid is None:
                        continue
                    items = tier.setdefault('items', [])
                    if not any(x.get('guid') == guid for x in items):
                        bd = self.buildings.get(guid)
                        entry: dict = {'type': 'building', 'guid': guid}
                        if bd:
                            entry['name'] = bd.name
                        items.insert(0, entry)
            except (KeyError, TypeError, AttributeError):
                pass

        # Aegyptus tier icons: the menu references construction-menu portraits that the
        # extraction doesn't ship; use the matching workforce icons instead.
        _wf = 'data/ui/fhd/dlc03/icon_content/workforce/icon_2d_{}_workforce.png'
        tier_icon_fallback = {
            'Threshers': _wf.format('thresher'), 'Potters': _wf.format('potter'),
            'Chanters': _wf.format('priestress'), 'Scribes': _wf.format('scribe'),
            'Gymnasiarchs': _wf.format('gymnasiarch'),
        }
        for region_menu in self.construction_menu.values():
            for tier in region_menu.get('tiers', []) if isinstance(region_menu, dict) else []:
                icon = tier.get('icon')
                fallback = tier_icon_fallback.get((tier.get('name') or {}).get('english'))
                if fallback and (not icon or not os.path.exists(resource_path(icon))):
                    tier['icon'] = fallback

    def _load_products(self):
        path = resource_path('data/product-data.json')
        if not os.path.exists(path):
            print(f"WARNING: product-data.json not found at {path}")
            return
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
        for guid_str, data in raw.items():
            pd = ProductData(data)
            self.products[pd.guid] = pd

    def _load_effects(self):
        path = resource_path('data/effect-data.json')
        if not os.path.exists(path):
            return
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
        self.effects = raw.get('effects', {})
        self.buffs = raw.get('buffs', {})

    def _load_asset_pools(self):
        path = resource_path('data/asset-pool-data.json')
        if not os.path.exists(path):
            return
        with open(path, encoding='utf-8') as f:
            self.asset_pools = json.load(f)

    def _load_needs(self):
        path = resource_path('data/need-data.json')
        if not os.path.exists(path):
            return
        with open(path, encoding='utf-8') as f:
            self.needs = json.load(f)

    def _load_items(self):
        path = resource_path('data/item-data.json')
        if not os.path.exists(path):
            return
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
        self.item_buffs = {str(g): d for g, d in raw.get('buffs', {}).items()}
        self.items = {
            str(g): d for g, d in raw.get('items', {}).items()
            if any((d.get('name') or {}).values())
            and any((d.get('infoDescription') or {}).values())
        }
        by_building: dict = {}
        for item in self.items.values():
            # Targets may be direct building GUIDs or asset pool GUIDs; resolve both.
            for building_guid in self.resolve_targets(item.get('targets', [])):
                by_building.setdefault(building_guid, []).append(item)
        self._items_by_building = {
            g: sorted(items, key=lambda x: -ITEM_RARITY_ORDER.get(x.get('rarity', 'Common'), 0))
            for g, items in by_building.items()
        }

    def get_available_items(self, building_guid: int) -> list:
        """Return items applicable to this building, sorted rarest-first."""
        return self._items_by_building.get(building_guid, [])

    # ------------------------------------------------------------------ #
    #  Island data
    # ------------------------------------------------------------------ #

    def _load_island_data(self):
        path = resource_path('data/island_data.json')
        if not os.path.exists(path):
            return
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
        self._island_version = raw.get('version', 2)
        self._island_data = raw.get('islands', {})

    def get_island_names(self) -> list:
        return sorted(self._island_data.keys())

    def get_settable_island_names(self) -> list:
        """Islands a player can settle (what the Load Island list offers).  Savegames
        and layouts may still refer to the others through get_island_names."""
        return [n for n in self.get_island_names() if not _NOT_SETTABLE_ISLAND.search(n)]

    def get_island(self, name: str) -> dict | None:
        return self._island_data.get(name)

    def get_island_version(self) -> int:
        return self._island_version

    def _extract_buff_bonuses(self, buff_guids: list, icon_fallback: str) -> dict:
        """Extract attribute bonuses from a list of item buff GUIDs into a bonus dict.
        Keys are internal attr names; values have: total, icon, display, radius (bool).
        radius=True entries come from AdditionalFunctionalEffect and are per-building-in-range."""
        bonuses: dict = {}

        def _add(attr_key: str, amount: float, display: str, icon: str, *, radius: bool = False):
            if attr_key not in bonuses:
                bonuses[attr_key] = {
                    'total': 0.0,
                    'icon': ATTRIBUTE_ICONS.get(attr_key, icon),
                    'display': display,
                    'radius': radius,
                }
            bonuses[attr_key]['total'] += amount

        for buff_guid in buff_guids:
            buff = self.item_buffs.get(str(buff_guid))
            if not buff:
                continue
            props = buff.get('properties', {})
            icon = buff.get('icon', '') or icon_fallback

            # BuildingUpgrade.AdditionalAttributes — flat per-attribute bonus
            for attr, data in props.get('BuildingUpgrade', {}).get('AdditionalAttributes', {}).items():
                _add(attr, data.get('AmountOrPercent', 0),
                     ATTRIBUTE_DISPLAY_NAMES.get(attr, attr), icon)

            # BuildingUpgrade.AdditionalFunctionalEffect — adds a radius effect to the building.
            # Extract per-building bonuses from the referenced effect (stored in effect-data.json).
            add_fe = props.get('BuildingUpgrade', {}).get('AdditionalFunctionalEffect')
            if add_fe is not None:
                effect = self.effects.get(str(add_fe))
                if effect and effect.get('effectScope') in ('Radius', 'StreetDistance'):
                    for eff_bg in effect.get('buffs', []):
                        eff_buff = self.buffs.get(str(eff_bg))
                        if not eff_buff:
                            continue
                        eff_icon = eff_buff.get('icon', '') or icon
                        for attr, data in (eff_buff.get('properties', {})
                                                    .get('BuildingUpgrade', {})
                                                    .get('AdditionalAttributes', {}).items()):
                            _add(f'_radius_{attr}', data.get('AmountOrPercent', 0),
                                 ATTRIBUTE_DISPLAY_NAMES.get(attr, attr), eff_icon, radius=True)

            # ResidenceUpgrade.NeedProvidedNeedAttributes.AdditionalNeedAttributes
            need_attrs = (props.get('ResidenceUpgrade', {})
                               .get('NeedProvidedNeedAttributes', {})
                               .get('AdditionalNeedAttributes', {}))
            for attr, data in need_attrs.items():
                _add(attr, data.get('AmountOrPercent', 0),
                     ATTRIBUTE_DISPLAY_NAMES.get(attr, attr), icon)

            # FactoryUpgrade.ProductivityUpgrade — productivity bonus (flat or %)
            pu = props.get('FactoryUpgrade', {}).get('ProductivityUpgrade', {})
            if pu and pu.get('value') is not None:
                is_pct = pu.get('percental', False)
                key = 'ProductivityPct' if is_pct else 'Productivity'
                display = 'Productivity %' if is_pct else 'Productivity'
                if key not in bonuses:
                    bonuses[key] = {'total': 0.0,
                                    'icon': ATTRIBUTE_ICONS.get('Productivity', icon),
                                    'display': display, 'radius': False}
                bonuses[key]['total'] += pu['value']

            # MaintenanceUpgrade — maintenance cost modifier (usually %)
            for mu_key, mu_display in (('MaintenanceFactorUpgrade', 'Maintenance %'),
                                       ('WorkforceMaintenanceFactorUpgrade', 'Workforce Maint. %')):
                mu = props.get('MaintenanceUpgrade', {}).get(mu_key, {})
                if mu and mu.get('value') is not None:
                    is_pct = mu.get('percental', False)
                    key = mu_key + ('Pct' if is_pct else '')
                    disp = mu_display if is_pct else mu_display.replace(' %', '')
                    if key not in bonuses:
                        bonuses[key] = {'total': 0.0,
                                        'icon': ATTRIBUTE_ICONS.get('Maintenance', icon),
                                        'display': disp, 'radius': False}
                    bonuses[key]['total'] += mu['value']

        return bonuses

    # Bonus keys that are local to the building (maintenance/productivity) and must not
    # appear in the "Effect bonuses" summary; they are applied to the maintenance display instead.
    _ITEM_LOCAL_KEYS: frozenset = frozenset({
        'Productivity', 'ProductivityPct',
        'MaintenanceFactorUpgradePct', 'MaintenanceFactorUpgrade',
        'WorkforceMaintenanceFactorUpgradePct', 'WorkforceMaintenanceFactorUpgrade',
    })

    def compute_item_bonuses(self, building_guid: int, active_item_guids: set,
                             boosted_item_guids: set = None) -> list:
        """Compute flat attribute bonuses from active item effects for the effect-bonus display.
        Excludes radius bonuses (handled in compute_radius_bonuses) and local-only bonuses
        (maintenance/productivity, handled separately in the maintenance display).
        Returns list of dicts with keys: attr, total, icon."""
        if not active_item_guids:
            return []
        combined: dict = {}
        for item_guid in active_item_guids:
            item = self.items.get(str(item_guid))
            if not item:
                continue
            icon_fb = item.get('icon', '')
            use_boost = (boosted_item_guids and item_guid in boosted_item_guids
                         and item.get('boostBuffs'))
            buff_guids = item.get('boostBuffs') if use_boost else item.get('buffs', [])
            for attr, data in self._extract_buff_bonuses(buff_guids, icon_fb).items():
                if data.get('radius') or attr in self._ITEM_LOCAL_KEYS:
                    continue
                if attr not in combined:
                    combined[attr] = {'total': 0.0, 'icon': data['icon'], 'display': data['display']}
                combined[attr]['total'] += data['total']
        return [{'attr': b['display'], 'total': b['total'], 'icon': b['icon']}
                for b in combined.values()]

    def get_item_maintenance_modifiers(self, active_item_guids: set,
                                       boosted_item_guids: set = None) -> dict:
        """Return maintenance percentage modifiers from active items.
        Keys: 'maint_pct' (applies to non-workforce costs), 'workforce_pct' (workforce costs).
        Values are additive percentages, e.g. -50.0 means 50% cheaper."""
        maint_pct = 0.0
        workforce_pct = 0.0
        for item_guid in active_item_guids:
            item = self.items.get(str(item_guid))
            if not item:
                continue
            use_boost = (boosted_item_guids and item_guid in boosted_item_guids
                         and item.get('boostBuffs'))
            buff_guids = item.get('boostBuffs') if use_boost else item.get('buffs', [])
            for buff_guid in buff_guids:
                buff = self.item_buffs.get(str(buff_guid))
                if not buff:
                    continue
                mu = buff.get('properties', {}).get('MaintenanceUpgrade', {})
                mf = mu.get('MaintenanceFactorUpgrade', {})
                if mf and mf.get('value') is not None:
                    maint_pct += mf['value']
                wf = mu.get('WorkforceMaintenanceFactorUpgrade', {})
                if wf and wf.get('value') is not None:
                    workforce_pct += wf['value']
        return {'maint_pct': maint_pct, 'workforce_pct': workforce_pct}

    def get_item_effect_preview(self, item_guid: int) -> tuple:
        """Return (regular_bonuses, boost_bonuses) for a single item.
        Each list contains dicts with: attr, total, icon, radius (bool).
        boost_bonuses is None if the item has no boostBuffs.
        radius=True entries should be labelled 'per bldg. in radius' in the UI."""
        item = self.items.get(str(item_guid))
        if not item:
            return [], None
        icon_fb = item.get('icon', '')

        def _to_list(d: dict) -> list:
            return [{'attr': b['display'], 'total': b['total'],
                     'icon': b['icon'], 'radius': b.get('radius', False)}
                    for b in d.values()]

        reg = _to_list(self._extract_buff_bonuses(item.get('buffs', []), icon_fb))
        if not item.get('boostBuffs'):
            return reg, None
        boost = _to_list(self._extract_buff_bonuses(item.get('boostBuffs', []), icon_fb))
        return reg, boost

    def get_range_multiplier(self, building_guid: int, active_tech_guids: set) -> float:
        """Return the radius multiplier from active AreaBuff tech effects (1.0 = no change). RadiusEffectRangeUpgrade is stored as a percentage (e.g. 25.0 = +25%)."""
        if not active_tech_guids:
            return 1.0
        multiplier = 1.0
        for tech_guid in active_tech_guids:
            effect = self.effects.get(str(tech_guid))
            if not effect:
                continue
            for buff_guid in effect.get('buffs', []):
                buff = self.buffs.get(str(buff_guid))
                if not buff or buff.get('template') != 'AreaBuff':
                    continue
                upgrade_pct = (buff.get('properties', {})
                               .get('AreaBuff', {})
                               .get('RadiusEffectRangeUpgrade'))
                if upgrade_pct is not None:
                    multiplier += upgrade_pct / 100.0
        return multiplier

    def get_effect(self, guid: int) -> Optional[dict]:
        return self.effects.get(str(guid))

    def get_buff(self, guid: int) -> Optional[dict]:
        return self.buffs.get(str(guid))

    def resolve_targets(self, target_guids: list, _visited: set = None) -> set:
        """Recursively resolve a list of GUIDs to a flat set of building GUIDs. Asset pool GUIDs are expanded recursively; building GUIDs are returned as-is."""
        if _visited is None:
            _visited = set()
        result = set()
        for guid in target_guids:
            guid = int(guid)
            if guid in _visited:
                continue
            _visited.add(guid)
            if guid in self.buildings:
                result.add(guid)
            elif str(guid) in self.asset_pools:
                pool = self.asset_pools[str(guid)]
                result |= self.resolve_targets(pool.get('assets', []), _visited)
        return result

    def get_available_tech_effects(self, building_guid: int) -> list:
        """Return all tech effects whose target pool includes building_guid.
        Handles both regular effects (targets list) and AreaBuff effects (RadiusEffectRangeTarget in the buff, which is also an asset pool)."""
        result = []
        for effect in self.effects.values():
            if effect.get('sourceCategory') != 'Tech':
                continue
            raw_targets = effect.get('targets') or []
            if raw_targets:
                targets = self.resolve_targets(raw_targets)
            else:
                # AreaBuff: the applicable buildings are in the buff's RadiusEffectRangeTarget, which is an asset pool reference.
                targets = set()
                for buff_guid in effect.get('buffs', []):
                    buff = self.buffs.get(str(buff_guid))
                    if not buff or buff.get('template') != 'AreaBuff':
                        continue
                    rrt = (buff.get('properties', {})
                           .get('AreaBuff', {})
                           .get('RadiusEffectRangeTarget', []))
                    pool_guids = [x.get('Target') for x in rrt if x.get('Target')]
                    if pool_guids:
                        targets |= self.resolve_targets(pool_guids)
            if building_guid in targets:
                result.append(effect)
        return result

    def _resolve_effect_guids(self, bd: BuildingData, active_tech_guids: set = None,
                              active_item_guids: set = None,
                              boosted_item_guids: set = None) -> list:
        """Base functional effects plus any AdditionalFunctionalEffect unlocked by
        active tech upgrades or active items."""
        effect_guids = list(bd.functional_effects)

        if active_tech_guids:
            for tech_guid in active_tech_guids:
                tech_effect = self.effects.get(str(tech_guid))
                if not tech_effect:
                    continue
                for buff_guid in tech_effect.get('buffs', []):
                    buff = self.buffs.get(str(buff_guid))
                    if not buff:
                        continue
                    add_fe = (buff.get('properties', {})
                              .get('BuildingUpgrade', {})
                              .get('AdditionalFunctionalEffect'))
                    if add_fe is not None:
                        effect_guids.append(int(add_fe))

        if active_item_guids:
            for item_guid in active_item_guids:
                item = self.items.get(str(item_guid))
                if not item:
                    continue
                use_boost = (boosted_item_guids and item_guid in boosted_item_guids
                             and item.get('boostBuffs'))
                buff_guids = item.get('boostBuffs') if use_boost else item.get('buffs', [])
                for buff_guid in buff_guids:
                    buff = self.item_buffs.get(str(buff_guid))
                    if not buff:
                        continue
                    add_fe = (buff.get('properties', {})
                              .get('BuildingUpgrade', {})
                              .get('AdditionalFunctionalEffect'))
                    if add_fe is not None:
                        effect_guids.append(int(add_fe))

        return effect_guids

    def compute_radius_bonuses(self, building_guid: int, in_range_guids: list,
                               active_tech_guids: set = None,
                               active_item_guids: set = None,
                               boosted_item_guids: set = None,
                               in_range_by_scope: dict = None) -> list:
        """Compute summed AdditionalAttributes bonuses from functional effects, activated tech
        effects, and activated item effects (AdditionalFunctionalEffect items) - this building's
        own outgoing contribution to the buildings in its radius, for the single-building info
        panel. (For colony-wide totals across multiple overlapping sources, see
        compute_radius_effect_contributions, which stacks correctly per individual target.)
        Returns list of dicts with keys: attr, total, icon."""
        bd = self.buildings.get(building_guid)
        if not bd:
            return []

        effect_guids = self._resolve_effect_guids(bd, active_tech_guids, active_item_guids,
                                                   boosted_item_guids)

        # Separate accumulators: positive bonuses take the best single effect (no stacking),
        # negative bonuses accumulate from all effects (they do stack).
        pos  = {}   # attr -> max positive contribution across all effects
        neg  = {}   # attr -> sum of negative contributions across all effects
        meta = {}   # attr -> {icon, display}
        in_range_set = list(in_range_guids)

        def _accumulate(attr: str, contribution: float, attr_icon: str, display: str):
            if attr not in meta:
                meta[attr] = {'icon': attr_icon, 'display': display}
            if contribution > 0:
                pos[attr] = max(pos.get(attr, 0.0), contribution)
            elif contribution < 0:
                neg[attr] = neg.get(attr, 0.0) + contribution

        def _scoped(effect) -> list:
            """Buildings in range of this effect's own scope: a street-distance
            building (Aegyptian Villa) still reaches by radius with Radius-scoped
            effects such as its items (see CanvasCore.get_in_range_guids_by_scope)."""
            if in_range_by_scope:
                return in_range_by_scope.get(effect.get('effectScope'), in_range_set)
            return in_range_set

        for effect_guid in effect_guids:
            effect = self.effects.get(str(effect_guid))
            if not effect or effect.get('effectScope') not in ('Radius', 'StreetDistance'):
                continue
            target_set = self.resolve_targets(effect.get('targets', []))
            in_range_eff = _scoped(effect)
            # Split by whether the target shares the source's own GUID: a positive
            # buff never applies between buildings of the same type (e.g. two
            # Bakeries don't boost each other's money), but a negative debuff
            # does still apply between them (three Bakeries in range of each
            # other all still take each other's -2 fire safety).
            matching_diff = sum(1 for g in in_range_eff if g in target_set and g != building_guid)
            matching_same = sum(1 for g in in_range_eff if g in target_set and g == building_guid)
            if matching_diff == 0 and matching_same == 0:
                continue
            for buff_guid in effect.get('buffs', []):
                buff = self.buffs.get(str(buff_guid))
                if not buff:
                    continue
                attrs = (buff.get('properties', {})
                         .get('BuildingUpgrade', {})
                         .get('AdditionalAttributes', {}))
                icon = buff.get('icon', '') or effect.get('icon', '')
                for attr, data in attrs.items():
                    amount = data.get('AmountOrPercent', 0)
                    matching = matching_diff + matching_same if amount < 0 else matching_diff
                    _accumulate(attr, matching * amount,
                                ATTRIBUTE_ICONS.get(attr, icon),
                                ATTRIBUTE_DISPLAY_NAMES.get(attr, attr))

        # Public service effect: grants a need to residences in range.
        # The need's needAttributes define the per-residence attribute bonus.
        if bd.public_service_effect:
            pse = self.effects.get(str(bd.public_service_effect))
            if pse and pse.get('effectScope') in ('Radius', 'StreetDistance'):
                pse_targets = self.resolve_targets(pse.get('targets', []))
                pse_matching_diff = sum(1 for g in _scoped(pse)
                                        if g in pse_targets and g != building_guid)
                pse_matching_same = sum(1 for g in _scoped(pse)
                                        if g in pse_targets and g == building_guid)
                if pse_matching_diff > 0 or pse_matching_same > 0:
                    for buff_guid in pse.get('buffs', []):
                        buff = self.buffs.get(str(buff_guid))
                        if not buff:
                            continue
                        need_upgrades = (buff.get('properties', {})
                                         .get('ResidenceUpgrade', {})
                                         .get('ProvidedNeedUpgrade', []))
                        for nu in need_upgrades:
                            need_guid = nu.get('ProvidedNeed')
                            if not need_guid:
                                continue
                            need = self.needs.get(str(need_guid))
                            if not need:
                                continue
                            for attr, amount in need.get('needAttributes', {}).items():
                                pse_matching = (pse_matching_diff + pse_matching_same
                                               if amount < 0 else pse_matching_diff)
                                _accumulate(attr, pse_matching * amount,
                                            ATTRIBUTE_ICONS.get(attr, need.get('icon', '')),
                                            ATTRIBUTE_DISPLAY_NAMES.get(attr, attr))

        bonuses = {}
        for attr in set(pos) | set(neg):
            bonuses[attr] = {
                'total': pos.get(attr, 0.0) + neg.get(attr, 0.0),
                **meta[attr],
            }
        return [{'attr': b['display'], 'total': b['total'], 'icon': b['icon']}
                for b in bonuses.values()]

    def compute_radius_effect_contributions(self, building_guid: int,
                                             in_range_instances: list,
                                             active_tech_guids: set = None,
                                             active_item_guids: set = None,
                                             boosted_item_guids: set = None,
                                             in_range_by_scope: dict = None) -> dict:
        """Like compute_radius_bonuses, but keyed per individual target instance instead of
        pre-summed across all matching targets. Callers aggregating contributions from MULTIPLE
        overlapping source buildings (e.g. a colony-wide total) need per-target amounts so they
        can apply the correct stacking rule per target (positive: best single source; negative:
        all sources sum) instead of summing each source's own already-multiplied total, which
        double-counts positive overlaps.

        in_range_instances: list of (instance_id, guid) for buildings in this source's radius.
        in_range_by_scope: optional {effectScope: in_range_instances} per effect scope.
        Returns {instance_id: [(attr, amount, icon, display), ...]}."""
        bd = self.buildings.get(building_guid)
        if not bd:
            return {}

        effect_guids = self._resolve_effect_guids(bd, active_tech_guids, active_item_guids,
                                                   boosted_item_guids)

        result: dict = {}

        def _emit(instance_id: int, attr: str, amount: float, icon: str, display: str):
            result.setdefault(instance_id, []).append((attr, amount, icon, display))

        for effect_guid in effect_guids:
            effect = self.effects.get(str(effect_guid))
            if not effect or effect.get('effectScope') not in ('Radius', 'StreetDistance'):
                continue
            target_set = self.resolve_targets(effect.get('targets', []))
            scoped = (in_range_by_scope or {}).get(effect.get('effectScope'), in_range_instances)
            matching_instances = [(iid, g) for iid, g in scoped if g in target_set]
            if not matching_instances:
                continue
            for buff_guid in effect.get('buffs', []):
                buff = self.buffs.get(str(buff_guid))
                if not buff:
                    continue
                attrs = (buff.get('properties', {})
                         .get('BuildingUpgrade', {})
                         .get('AdditionalAttributes', {}))
                icon = buff.get('icon', '') or effect.get('icon', '')
                for attr, data in attrs.items():
                    amount = data.get('AmountOrPercent', 0)
                    attr_icon = ATTRIBUTE_ICONS.get(attr, icon)
                    display = ATTRIBUTE_DISPLAY_NAMES.get(attr, attr)
                    for iid, tgt_guid in matching_instances:
                        # Positive buffs don't apply between buildings of the same type
                        # (two Bakeries don't boost each other's money); negative
                        # debuffs still do (they stack between same-type buildings).
                        if amount > 0 and tgt_guid == building_guid:
                            continue
                        _emit(iid, attr, amount, attr_icon, display)

        if bd.public_service_effect:
            pse = self.effects.get(str(bd.public_service_effect))
            if pse and pse.get('effectScope') in ('Radius', 'StreetDistance'):
                pse_targets = self.resolve_targets(pse.get('targets', []))
                pse_matching_instances = [(iid, g) for iid, g in
                                          (in_range_by_scope or {}).get(pse.get('effectScope'), in_range_instances)
                                          if g in pse_targets]
                if pse_matching_instances:
                    for buff_guid in pse.get('buffs', []):
                        buff = self.buffs.get(str(buff_guid))
                        if not buff:
                            continue
                        need_upgrades = (buff.get('properties', {})
                                         .get('ResidenceUpgrade', {})
                                         .get('ProvidedNeedUpgrade', []))
                        for nu in need_upgrades:
                            need_guid = nu.get('ProvidedNeed')
                            if not need_guid:
                                continue
                            need = self.needs.get(str(need_guid))
                            if not need:
                                continue
                            for attr, amount in need.get('needAttributes', {}).items():
                                attr_icon = ATTRIBUTE_ICONS.get(attr, need.get('icon', ''))
                                display = ATTRIBUTE_DISPLAY_NAMES.get(attr, attr)
                                for iid, tgt_guid in pse_matching_instances:
                                    if amount > 0 and tgt_guid == building_guid:
                                        continue
                                    _emit(iid, attr, amount, attr_icon, display)

        return result

    def get_product(self, guid: int) -> Optional[ProductData]:
        return self.products.get(guid)

    def get_product_name(self, guid: int, lang: str = 'english') -> str:
        pd = self.products.get(guid)
        if pd:
            return pd.get_name(lang)
        return f'#{guid}'

    def get_building(self, guid: int) -> Optional[BuildingData]:
        return self.buildings.get(guid)

    def get_building_name(self, guid: int, lang: str = 'english') -> str:
        bd = self.buildings.get(guid)
        if bd:
            return bd.get_name(lang)
        return f'GUID {guid}'

    def get_building_color(self, bd: BuildingData) -> str:
        """Resolve a building's fill colour: per-building override, then per-category override, then the built-in category default."""
        if bd.guid in self.building_color_overrides:
            return self.building_color_overrides[bd.guid]
        cat = bd.get_category_english()
        if cat in self.category_color_overrides:
            return self.category_color_overrides[cat]
        return get_category_color(cat)

    def set_building_color(self, guid: int, color: str,
                            apply_to_category: bool = False):
        """Set a custom colour for one building, optionally also applying it as the default for every building in its category."""
        self.building_color_overrides[guid] = color
        if apply_to_category:
            bd = self.buildings.get(guid)
            if bd:
                self.category_color_overrides[bd.get_category_english()] = color

    def get_regions(self) -> list[str]:
        """Return internal region keys present in construction menu."""
        return list(self.construction_menu.keys())

    def get_tiers_for_region(self, region: str) -> list[dict]:
        """Return list of tier/category dicts for a region."""
        region_data = self.construction_menu.get(region, {})
        if isinstance(region_data, dict):
            return region_data.get('tiers', [])
        elif isinstance(region_data, list):
            return region_data
        return []

    def get_menu_section(self, region: str, section: str) -> dict:
        """Return a top-level section dict (infrastructure/materials/ornaments) for a region."""
        region_data = self.construction_menu.get(region, {})
        if isinstance(region_data, dict):
            return region_data.get(section, {})
        return {}

    def get_ornaments(self, lang: str = 'english') -> list[BuildingData]:
        """Return all ornament buildings (across all regions)."""
        return [b for b in self.buildings.values() if b.is_ornament()]

    def get_all_buildings_for_region(self, region: str) -> list[BuildingData]:
        """Return all buildings associated with a region."""
        return [b for b in self.buildings.values() if region in b.associated_regions]

    def get_buildings_by_categories(self, region: str, categories: set[str]) -> list[BuildingData]:
        """Return buildings for a region whose English category is in *categories*."""
        result = []
        for b in self.buildings.values():
            if region and region not in b.associated_regions:
                continue
            if b.get_category_english() in categories:
                result.append(b)
        # Sort by category then name for consistent ordering
        result.sort(key=lambda b: (b.get_category_english(), b.guid))
        return result


# Singleton
_data_manager = None

def get_data_manager() -> DataManager:
    global _data_manager
    if _data_manager is None:
        _data_manager = DataManager()
        _data_manager.load()
    return _data_manager
