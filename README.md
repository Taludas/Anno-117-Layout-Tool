# Anno 117 Layout Tool

A tile-based layout planner for **Anno 117: Pax Romana**. Design city districts offline, experiment with production chains, visualise effect radii and street range, then export your finished layout as a PNG - or as an in-game **stamp** you can place directly in Anno 117.

![Thumbnail](thumbnail_en.jpg)

-> Deutsches Readme findet ihr [hier](README_de.md)

---

## How to use:

**Standalone executable** (Windows only):
Download the portable executable from the latest release. Place it anywhere on your PC and run it.

**Runing from commandline**:
- Python 3.10+
- Tkinter (bundled with standard Python on Windows; `python3-tk` on Linux)
- Pillow - `pip install Pillow`

```
pip install -r requirements.txt
python main.py
```

**Refreshing game data after a game update** (when running from source):
- `python update_game_data.py --game-version <version>` - does everything below in one go, straight from the installed game: extracts the changed archives with the [Asset Extractor](https://github.com/anno-mods/asset-extractor) (expected next to this folder, set up with uv), runs its layout-tool converters into `data/` (buildings and their sizes, construction menu, products, effects, items, needs), copies changed or new island files into `island_files/` and re-extracts only those islands, refreshes the icons, and checks the game values the planners use (water amounts, capacities, radii, coastal buildings, slot assets) against the new `assets.xml`. Only archives that changed since the last run are extracted (`--full` for all); `--steps` runs single steps, `--build` rebuilds the exe. Old data files go to `update_backups/`, a report of what changed to `update_reports/`.
- `python extract_icons.py` - re-extracts every icon the app uses from the installed game (DDS → PNG, 128×128). Needs RdaConsole; the game folder needs to be set with `--game-dir`.
- `python extract_islands.py --info-dir <folder with .a7minfo files>` - rebuilds `data/island_data.json` from the island files in `island_files/` (`--only <island> …` re-extracts just those islands).

---

## Features

### Canvas & Navigation

- **Dual grid system** - 90° axis-aligned grid and optional 45° diagonal overlay; toggle via View menu or the bottom-right checkboxes
- **Pan** - middle-mouse drag
- **Zoom** - scroll wheel
- **Fit to view** - **Home** key or View → *Fit Layout to View*
- **Light / Dark mode** - toggle in the View menu; persisted across sessions
- **Overlay checkboxes** (bottom-right corner; persisted across sessions):
  - Show/Hide 45° Grid
  - Show/Hide Road/Aqueduct/Channel icons & outline
  - Show/Hide Module icons
  - Activate Module rectangle-fill tool
  - Activate Road straight-line tool
  - Villa/Officium Radius - permanently show every placed Villa/Officium's radius ring
  - In-Range Highlight - shade buildings inside any Villa/Officium radius in neon blue
  - Ceres: +50% Farm Fields - plan with *Boon of Ceres: Vervactor's Plough* active: farms and plantations allow 50% more module area

---

### Building Placement

Click a building in the build menu on the bottom of the main canvas to enter placement mode (crosshair cursor). A **ghost preview** follows the cursor; a **red collision tint** signals a blocked position. Click to place - placement mode stays active for repeated stamping.

- **Esc** or **right-click** exits build mode
- **Double-click** a placed building to re-enter build mode for the same type and rotation

#### Rotation

| Key | Action |
|-----|--------|
| `.` | Rotate CW 45° |
| `,` | Rotate CCW 45° |
| Middle-click (no drag) | CW 45° |

All eight orientations (0°–315° in 45° steps) are supported. Buildings snap to the correct grid family automatically.

- **1×1 farm fields** rotate in 90° steps only - the game cuts off 45° field tiles mixed with 90° ones, and 90° fields with automatic half/quarter tiles can fill any area. Pastures and larger fields (e.g. lotus) keep all eight orientations.
- **Diagonal roads, aqueducts, channels, walls, hedges and gates** snap to tile centres, the only positions the game can build them on.

#### Drag-placement modes

| Mode | Activation | Behaviour |
|------|-----------|-----------|
| Network drag | Select a road, aqueduct, channel, wall, palisade or hedge, then drag | Lays tiles along the drag path; higher-priority roads auto-evict lower ones (Dirt < Paved < Marble) |
| House block drag | Select a residence, then drag | Fills a max-2-wide, any-length block aligned to the drag axis |
| Module rectangle fill | Enable *Module Box Fill* checkbox | Drag anchor → corner to fill a rectangle of fields or modules; grows outward from the farm |
| Straight-line tool | Enable *Road Line Tool* checkbox | First click sets start point; second click lays a straight run (roads, aqueducts, channels, walls, hedges) |

#### Farm fields

Farm fields follow the in-game rules, so a layout that looks right in the tool also comes out right in the game:

- **Half and quarter tiles** - where a field tile would collide with a 45° building, road or aqueduct, only the free triangles are placed, so fields border diagonal streets and houses cleanly. Aqueduct arches may span fields.
- **Edge-connected fields only** - the game keeps only the part of a farm's field that is joined to the farm edge to edge. Pieces touching it only at a corner are not placed; existing ones are reported as *Cut off* in the building panel.
- **Module limit by area** - the limit counts covered area (a half tile counts 0.5). Placement stops at the limit; the panel shows the value the game displays (rounded down).
- **Riverbank farms (Aegyptus)** - Oat, Wheat, Barley, Flax, Sesame and Hemp farms automatically become their riverbank variant when placed mostly on riverbank tiles; the building panel has a switch to change the variant. Riverbank-only buildings (e.g. Mud Drier, Reed Gatherer fields) can only be placed on riverbank tiles, and Beadmaker, Wild Goose Chaser and Big Game Hunter count only riverbank tiles as free area.
- **Module radius** - modules with a build radius (e.g. pastures) must have their centre inside the farm's radius.

---

### Selection & Multi-select

| Action | Behaviour |
|--------|-----------|
| Left-click | Select single building |
| Ctrl+click | Toggle building in / out of selection |
| Shift+click | Add building to selection (chaining) |
| Click-drag on empty canvas | Box-select all buildings inside the rectangle |
| Ctrl+A | Select all |
| Right-click | Deselect all / exit build mode |

---

### Copy, Paste & Move

| Shortcut | Action |
|----------|--------|
| Ctrl+C | Copy selected buildings |
| Ctrl+V | Paste - single building enters placement mode; multiple buildings follow the cursor as a group ghost |
| M | **Move mode** - lifts the selection out of the layout; click to place at new position; Esc restores originals |

Multi-building groups preserve each building's type, rotation, and relative spacing. Before placing, the group can be rotated:

- **Without roads or 1×1 fields in the selection** - rotates in 45° steps
- **With roads or 1×1 fields in the selection** - rotates in 90° steps (see *Known Issues*)

Dragging a multi-building selection moves the **entire group as a rigid block**: if any building would collide, the whole group holds position.

---

### Road Utilities

#### Road Swap (Shift+U)

Select exactly one road tile and press **Shift+U**. A small popup lists all other road types for the same region. Picking one replaces **every** road of the original type throughout the layout in one action.

#### Road Block Surround

With any road type selected, **click on a non-road building** to automatically place road tiles around the entire contiguous block that building belongs to - including diagonal corners. Works in both normal drag mode and straight-line tool mode. The surround respects road priority (higher-priority roads evict lower ones) and is grouped as a single undo step.

#### Effect Radius & Street Distance overlays

When a building with an effect is selected or previewed:

- **Gold dashed ring/street tile outline** - effect radius for productions/road tiles reachable within the street-distance budget for public buildings
- **Green dashed ring** - free-area influence radius (forestry & cultivation buildings)
- **Light blue ring** - module build radius (animal farms)
- **Buildings within range of the effect are highlighted green** on the canvas; roads and modules/fields are excluded from the counter
- **Attribute bonuses** are listed per in-range building (happiness, money, population, etc.), including bonuses granted through public-service needs (e.g. Tavern, Market)

**Buff stacking** matches the game: a building's positive bonuses never stack between buildings of the same type (two Bakeries don't add their money bonuses together on a house both cover), but negative penalties do stack (that house still takes both Bakeries' fire-safety debuff).

Street-distance reach accounts for road quality: paved and marble road tiles count as 1.5× cheaper to traverse, effectively extending reach by 50% compared to dirt roads.

Active **Tech Effects** that increase a building's range (e.g. *Market Forces* +25%) are reflected in the radius overlay and the in-range counter in real time.

#### Villa & Officium radius tools

Governor Villas and Officiums get dedicated overlay tools, since their service areas may never overlap in-game:

- **Placement is blocked** if a new Villa/Officium's radius would overlap any other placed Villa/Officium's radius, in either direction.
- While placing a Villa or Officium, the radii of **all other placed Villas and Officiums** are shown at once.
- The **Villa/Officium Radius** overlay checkbox permanently shows every placed Villa/Officium's radius, independent of selection.
- The **In-Range Highlight** overlay checkbox shades every building inside any Villa/Officium radius in neon blue; selecting a single Villa/Officium always previews its own coverage this way, even with the toggle off.

Placing any free-area building (forestry, cultivation) similarly previews the influence radius of every other free-area building on the map at once, regardless of type, to help avoid overlapping zones.

#### Villa & Officia Planner

**Island ▸ Villa & Officia Planner…** finds Villa and Officium positions with maximum coverage of the island's land tiles:

1. Choose the Villa's position: the Villa already placed, a position picked on the map, or a suggestion. With **Keep placed Villa** (on by default) a Villa already on the island is the base and no suggestions are made. **Pick Position on Map…** hides the dialog until you click a position, or click a placed Villa to use it as it stands (Esc or right-click cancels). The suggestions: best total coverage, most mountain or river slots in the Villa's own circle, the whole plan (Villa and officia) reaching the most mountain or river slots, most coast + harbour tiles, most marsh tiles on Albion, most riverbank tiles on Aegyptus. The **45° grid** checkbox switches the whole plan between the two grids.
2. **Calculate Officia** places as many Officia as fit around it under the game's blocking rules. The result is a preview until you click **Apply to Layout** (one undo step). Calculating again keeps improving the same layout.

On Aegyptus and Albion, the **Cover** setting switches what counts: all land tiles, riverbank tiles or marsh tiles.

Radii may touch but not overlap. Villas stay off marsh and riverbank, Officia off riverbank, both off coast tiles except the line next to normal land. Officia may stand on Albion marsh, but the game needs it drained with canals first (the planner tells you how many do). Coverage doesn't count coast or harbour tiles. Existing buildings block positions, so the planner works best on an empty island you then save as a stamp.

Once a Villa or Officium stands on an island, the **Item Coverage** section of the Layout Info panel shows what they cover: land, coast + harbour, marsh (Albion) or riverbank (Aegyptus) tiles and mountain/river slots, with the Villa alone in brackets. The numbers are counted the same way as in the planner.

---

#### Depot Planner

**Island ▸ Depot Planner…** (Latium and Albion) fits as many Depots as possible into each harbour area of the island, or first lays a line of Trading Piers along the sea side with the Depots behind them. Buildings on the map stay and Quays may lie under them. The result is a preview until you apply it; each Depot needs a Depot Permit in the game, and the planner warns if a plan would cut a harbour building off from the open sea. Untick a harbour area in the list to leave it out of the preview and of **Apply to Layout**.

---

#### Public Building Planner

**Island ▸ Public Building Planner…** places public buildings and shrines (Market, Forum, Baths, City Watch, Cistern, Shrines, …; not the Amphitheatre and Hippodrome, which reach the whole island anyway) so that they reach as much of the island's housing as possible with as few buildings as possible. Their range runs along the streets, not in a circle, so the planner first lays a **helper street grid** around empty house blocks on the free land:

1. Set the **house block** size (width × length in tiles, residences are 3×3; default 6 × 9) and the **offset**; **Auto Align** moves the grid to fit the most complete blocks. Choose **Dirt** or **Paved** streets (paved streets reach 1.5× further). Streets already on the map are part of the network. **45° grid** plans streets, blocks and buildings on the 45° grid instead (there only 45° streets on the map join the network).
2. Choose the building (the list is sorted by street range, longest first) and click **Calculate**. The **Street range** can be raised for range upgrades and items; **Each building must add at least** a share (default 25%) of what one building reaches on open ground, so the plan doesn't fill hard-to-reach corners with buildings that reach little: a higher share means fewer buildings, a lower share reaches more of the last tiles. The preview shows the helper streets (brown), housing reached (green) and not reached (red); **Calculate Again** keeps improving the result.
3. **Apply to Layout** places only the buildings (one undo step), not the helper streets. The list then moves on to the next building: plan the ones with the longest range first, since every applied building blocks the next plan. The grid settings stay the same for the island, and buildings of the same kind already on the map count as reaching their part.

Buildings may stand across helper streets (the game's streets would run around them); their reach is measured with those streets taken out. No residences stand on riverbank, so public buildings, housing and helper streets stay off it and reach there doesn't count (streets you built there still join the network). Marsh counts like other land, since it is drained and built over. Buildings that only stand on a slot, like the Rock Tomb on a mountain slot, are offered when the island has free slots of their kind: the planner works out which slots reach the most housing, each over a short access street to the helper grid. On an island loaded from the game files it uses the always-spawning slots first and a random slot only for housing those can't reach (the result list marks it, since the map generator may leave it out); on a savegame island only the free slots that game really has are used.

#### Aqueduct Planner (Latium, Albion)

**Island ▸ Aqueduct Planner…** opens the Public Building Planner on the **Aqueduct Cistern**, which needs water to work. The plan has two stages: first the cisterns are placed for the best street coverage, as for any public building; then aqueducts join them into shared networks and run to **Aqueduct Sources** on free mine slots. A source supplies 100 water and a cistern uses 10, so one source feeds ten cisterns; networks that touch add up their sources. The aqueducts run over the helper streets where they can (aqueducts cross streets), so the house blocks stay free, and connect to a cistern or source at the middle of a side. **Max. new Aqueduct Sources** limits the sources (no limit by default); cisterns no water reaches are left out, and the coverage is counted without them. On Albion the cisterns stay off the marsh unless **Cisterns may stand on marsh** is ticked; then the aqueducts may cross the marsh too (it gets drained). **Apply to Layout** builds the cisterns, sources and aqueducts as one undo step.

---

#### Watered and drained area

The **Watered/Drained Area** overlay (on by default) shades what the water buildings on the map reach, on top of their usual radius or street range: on Aegyptus the dry land watered by Water Channels (8 tiles around every channel piece) and Aegyptian Cisterns (15 tiles around the cistern), on Albion the marsh drained by Drainage Channels (8 tiles). These are the game's own spread values (assets.xml irrigation configuration).

#### Marsh Drainage Planner (Albion)

**Island ▸ Marsh Drainage Planner…** puts a Sluice Gate on every marsh slot of the island and lays Drainage Channels from them to drain as much marsh as possible. Each gate fills up to its channel limit (75 pieces, plus the **Raising Sluices** tech +80 and any further bonus under **Other**); a channel leaves a gate at the middle tile of one of its sides, and networks that touch add up their limits, so a gate with little marsh around it can lend its pieces to a neighbour. Each channel piece must add a set number of new tiles (default 6), so the plan covers the most marsh with the fewest pieces instead of running channels side by side. Works on the 90° or the **45° grid**. The result is a preview; **Apply to Layout** builds the gates and channels as one undo step.

#### Watering Planner (Aegyptus)

**Island ▸ Watering Planner…** waters as much dry land as possible (fertile ground and riverbank don't need it), on the 90° or the **45° grid**, with one of two methods:

- **Water Channels from Water Basins:** Water Basins go on the coast, each filling up to its channel limit (75, plus the **Waterway Wisdom** tech +5 per research (it is repeatable: set how often you researched it), Sobek's **Life-Giving Waters** +20, the specialist **Thutmoses, Watcher of Waterways** +50 / +100 boosted, and **Other**). The channel leaves a basin at the middle tile of a short side; touching networks add up their limits, so several basins can carry one network far inland. Basins already on the map are used first; a new one is added while it waters at least the set share (default 25%) of what the best one did.
- **Aegyptian Cisterns from Norias:** cisterns go where they water most new dry land (each must reach the set share of a full cistern's area, default 50%, so they don't crowd each other), then they are joined into shared aqueduct networks by the shortest connections, and each network gets as many Norias on the coast as its cisterns need (one Noria supplies 100 water, a cistern needs 20, so five cisterns per Noria). Aqueducts connect to a cistern or Noria at the middle of a side; the aqueducts are laid as straight lines first, and each cistern then moves beside its line so that the line runs along one of its sides past the connection point, instead of bending around the cistern. On the 45° grid the cisterns turn to 45° as well. Aqueducts that meet join their networks. Aqueduct heights are not checked.

**At most this many new Water Basins / Norias** limits the buildings on the coast (no limit by default); the plan then waters the most valuable land with them. Land already watered by the channels and cisterns on the map counts as covered, so the two methods can be combined. Water Basins and Sluice Gates already on the map continue the channels they have; dry land and marsh count also where buildings or fields stand on them, and channels and aqueducts may cross riverbank.

---

### Building Slots

The island's mountain, river and marsh slots are read from the game's island files and drawn on the island: **M** / **R** / **S**, solid outline for fixed slots, dashed for random slots the map generator may or may not activate. An island imported from a savegame shows only the slots that game really has. With an island loaded, mines, quarries, river buildings and Albion's Sluice Gate can only be placed on a slot of their kind; they snap to a free one near the cursor, with its exact position and direction. The **Building Slots** checkbox only hides the markers.

### Coast Tiles

Coast tiles are drawn in a sand colour. Coastal buildings (Trading Post, Fishing Hut, Quay and so on) stand on coast and harbour tiles only; on Aegyptus they must touch a coast tile, Depots and Trading Piers included. Normal buildings stay off coast tiles except the line next to normal land; roads, walls, towers, aqueducts and ornaments may use both. The island files have no coast grid, so the tiles are derived from the terrain: low ground within 5 tiles of harbour. This matches about 99% of the buildings in the savegames it was tested on, so a tile at the edge can differ from the game.

Savegame imports are taken as they are. Stamps from the game skip the coast and riverbank tile rules, but everything else still applies to them: terrain, slots and overlaps with other buildings, including the stamp's own pieces.

### Aegyptus Riverbank

Riverbank buildings need all their tiles on riverbank, and other buildings may not use riverbank tiles at all. Farms and warehouses with the normal/riverbank switch stand entirely on one or the other and become the matching variant when placed. Roads and walls may cross.

---

### Build Menu

- **Region tabs** - Latium / Albion / Aegyptus at the bottom, each with its region icon; switches the entire building set
- **Tier tabs** - Liberti, Plebeians, Equites, Patricians (Latium) / Waders, Smiths, Aldermen, Mercators, Nobles (Albion) / Threshers, Potters, Chanters, Scribes, Gymnasiarchs (Aegyptus)
- **Fixed tabs** - Materials, Infrastructure, Ornaments, **Stamps** (see *Stamps* below)
- **Quick-access bar** (per region) - Road, Paved Road, Marble Road, Residence, Warehouse, City Watch - one click to start placing
- **Production chain popups** - shows the full input → output tree; click a leaf to select for placement. Buildings that must be built in another region are greyed out and carry that region's badge.
- **Category popups** - sub-categories with nested popups

Popups stay open while you place buildings. They close on right-click or clicking empty canvas.

---

### Building Information Panel

Visible top-right of the canvas when a building is selected or being placed:

- Name, category, icon, tile dimensions, rotation
- Affected buildings count (for effect-radius buildings, updated live during drag)
- Attribute bonus summary - lists the total bonus each attribute receives across all in-range buildings, including bonuses delivered through public-service needs
- Free tiles in influence radius (forestry / cultivation buildings)
- **Upgrade** button - replaces the building in-place with the next-tier variant (residences, monuments, infrastructure buildings)
- **Module Build** button - enters module placement mode for this building. The modules are then parented to the selected building and counted towards its required number of modules for 100% base productivity. If two or more buildings with modules on them share a border, their colours automatically change so that you can see which modules belong to which building.
- **Module limit** - covered field area / limit (half tiles count 0.5, with the rounded-down value the game shows); red when over the limit. A *Cut off* line appears when parts of the field are not joined to the farm edge to edge. The *Ceres: +50% Farm Fields* toggle raises the limit of farms and plantations by 50%.
- **Variant** button (Aegyptus farms) - switches between the normal and the riverbank version of the farm, including its fields
- **Tech Effects** button (appears when applicable) - opens a popup listing available research upgrades for this building. Toggle individual effects on or off; active effects are reflected immediately in the radius overlay, in-range count, and bonus totals.
- **Item Effects** button (appears when applicable) - opens a popup listing available item upgrades for this building. Toggle individual effects on or off; active effects are reflected immediately in the building infopanel and totals. Item effects are copy/paste consistent.
- Construction and maintenance cost breakdown

---

### Layout Info Panel

Always visible in the right sidebar:

- Per-type building counts
- Aggregated construction and maintenance costs
- Aggregated attributes generated by the layout
- Bounding box dimensions, compact footprint area, **layout efficiency %**

All figures update live.

---

### Undo / Redo

| Shortcut | Action |
|----------|--------|
| Ctrl+Z | Undo (up to 50 levels) |
| Ctrl+Y | Redo |

Each major action - place, delete, move, road-swap, paste - creates one undo step. Multi-tile drag operations are grouped as one step.

---

### Save / Load / Export

| Shortcut | Action |
|----------|--------|
| Ctrl+N | New layout |
| Ctrl+O | Open layout |
| Ctrl+S | Save (Save As if no path yet) |

**Format**: `.a117l` (JSON). Stores each building's GUID, grid position, rotation, and module parent links.

**PNG export** (File → *Export as PNG…*):
- Optional checkbox to append the Layout Info statistics panel on the right side of the image in the View settings.
- 90° Grid overlaid at a fixed tile size; building icons aare shown

---

### Stamps

The tool reads and writes the game's own **stamps**, so layouts can travel between the planner and Anno 117 in both directions.

#### Using game stamps

Click the **Stamps** button next to *Ornaments* (or the *Stamps* entry in *Infrastructure*). The strip shows your stamp folders and stamps for the active region, read from `Documents\Anno 117 - Pax Romana\stamps`. Click a stamp to attach it to the cursor as a ghost - rotate it like a pasted group and click to place it. Buildings, roads, aqueducts, water channels, walls with gates, hedges and farm fields (including half and quarter tiles) are imported; fields stay linked to their farm.

*Reload stamps from the game folder* (in the same strip) picks up stamps you created in the game while the tool was running.

#### Saving a selection as a stamp

Select buildings on the canvas and choose **File → Save Selection as Stamp…** (or *Save selection as stamp…* in the Stamps strip). Enter a name, pick the region, choose a folder - an existing one, a new one, or none - and an icon. Farm fields of selected farms are included automatically.

You can also import an island from one of your savegames and select all buildings with *Ctrl + A*, then export the whole island as a stamp. With this, you can copy your island layouts between savegames. Note: performance of the game tanks considerably when using these "island stamps" in game.

- **Close Anno 117 before saving.** The game rewrites its stamp folder while it runs; new stamps show up in game after the next start.
- Saving into an existing folder adds the stamp to that folder's file; a backup of the original file is kept in `%APPDATA%\Anno 117 Layout Tool\stamp_backups`.
- The tool warns before saving if a farm has more field area than the game allows or has fields that are not edge-connected - the game would drop those tiles when the stamp is placed.

The export writes stamps exactly the way the game does, and adapts a few things the game would otherwise reject:

- diagonal network pieces and gates are moved onto tile centres, and field triangles that would end up under such a road are dropped;
- aqueducts, channels, walls and hedges never turn by more than 90° at one tile - sharper turns are routed through the neighbouring straight tile, as the game does;
- aqueduct arches are written as raised aqueducts.

When a stamp is placed in game, residences are built at their first tier, upgraded buildings (e.g. *Capacious Granary*) as their base version, and fields on dry soil switch to the game's *dry* field variant - this is normal game behaviour.

> Stamps need **FileDBReader**, the same tool used by the savegame import (downloaded automatically on first use).

---

### Island & Savegame Import

The tool can overlay a Anno 117 island map on the canvas as a planning background, and optionally pre-populate it with every building that already exists in your savegame.

#### Load Island (Ctrl+I)

*File → Load Island…* opens a picker listing all island outlines bundled with the tool. Selecting one draws the island terrain on the canvas as a coloured background layer. No external tools or game installation are required. Use this when you want to plan a layout on a known island shape from scratch.

- The island overlay moves and zooms with the canvas.
- **File → Clear Island** removes it without affecting placed buildings.
- The island is saved as part of the `.a117l` layout file and restored on load.

#### Island tile colours

The background uses distinct colours to communicate what each tile can be used for:

| Colour (dark / light) | Tile type | Meaning |
|-----------------------|-----------|---------|
| Dark navy / saturated blue | Sea | Open sea - no buildings |
| Dark brown / sandy stone | Land | Non-buildable terrain (cliffs, mountains, rivers) |
| Forest green / grass green | Buildable | Regular buildable land (dry land on Aegyptus islands) |
| Deep blue / coastal blue | Harbour | Buildable coastal water (harbour zone) |
| Olive-yellow / yellow-green | Marsh | Marsh area (buildable, Albion) |
| Dark teal / teal | Riverbank | Nile riverbank / embankment (buildable, Aegyptus) |
| Rich green / deep green | Fertile ground | Native fertile ground (buildable, Aegyptus) |

The tool enforces these boundaries: buildings placed outside buildable tiles are shown with a red collision tint and cannot be confirmed.

#### Import Savegame (Ctrl+G)

*File → Import Savegame…* reads a live Anno 117 save file (`.a8s`) and imports both the island terrain **and** all buildings that are already placed there directly into the canvas - useful for documenting an existing city or continuing to plan around it.

**Prerequisites:** the import requires two free tools from the Anno Modding Community that the app will offer to download automatically on first use:

- **RdaConsole** ([anno-mods/RdaConsole](https://github.com/anno-mods/RdaConsole)) - extracts files from the `.a8s` archive
- **FileDBReader** - decodes the binary island data

.NET 6 or newer must be installed on your machine. If the tools are not found on first launch, a setup dialog opens; click **Download** to fetch them automatically from GitHub.

**How to use:**

1. Press **Ctrl+G** or go to *File → Import Savegame…*
2. If the tools are missing, complete the one-time setup dialog.
3. Browse to your Anno 117 save file (default location: `Documents\Anno 117 - Pax Romana\accounts\<account-id>\`). Save files use the `.a8s` extension.
4. A progress dialog parses the savegame in the background and lists all playable islands it contains.
5. Select the island you want and click **Import to Canvas**.

After a savegame is imported, *File → Switch Savegame Island…* lets you switch to a different island from the same save without re-selecting the file. The top-left corner of the canvas shows which island is loaded and whether it came from the island picker or a savegame.

All three regions are supported, including **Aegyptus**: its islands are pieces of one large valley map whose areas overlap, so the tool matches each city to the island piece whose playable territory contains it. Aqueduct arches, water channels, walls with gates, bridges and farm fields (including *dry* field variants and half/quarter tiles on 45° fields) are imported.

> **Note:** Blueprint buildings (not yet fully constructed) are excluded from the import.

---

### Settings & Localisation

- **12 languages**: English, Deutsch, Français, Español, Italiano, Polski, Русский, Português (BR), 日本語, 한국어, 简体中文, 繁體中文
- Language chosen on first run; change at any time via Settings → *Change Language…*
- The tool's own texts (menus, dialogs, planners and messages) are translated into all 12 languages; building, item and effect names come from the game. After changing the language, the menus switch at once; restart the tool to switch all other texts.
- Per-building and per-category colour overrides; reset to default via Settings → *Reset Building Colours…*
- All preferences saved to `%APPDATA%\Anno 117 Layout Tool\settings.json`

---

## Full Keyboard Shortcut Reference

| Shortcut | Action |
|----------|--------|
| Ctrl+N | New layout |
| Ctrl+O | Open layout |
| Ctrl+S | Save |
| Ctrl+G | Import savegame |
| Ctrl+I | Load island |
| Ctrl+Z | Undo |
| Ctrl+Y | Redo |
| Ctrl+A | Select all |
| Ctrl+C | Copy selected |
| Ctrl+V | Paste |
| M | Move mode |
| Delete | Delete selected / exit build mode |
| Esc | Exit build mode / cancel |
| `.` | Rotate CW 45° (or 90° with roads selected) |
| `,` | Rotate CCW 45° (or 90° with roads selected) |
| Shift+U | Road swap (one road tile selected) |
| Home | Fit layout to view |
| Middle-click (no drag) | Rotate 90° |
| Middle-drag | Pan canvas |
| Scroll wheel | Zoom |
| Shift+Scroll (over menu strip) | Horizontal scroll |

---

## Known Issues

**Rotation with roads or 1×1 fields in the selection is limited to 90° steps.**
Rotating a mixed group of residences and road tiles in 45° increments would cross the 90°/45° grid-family boundary, which the road geometry cannot resolve correctly, and 1×1 farm fields must stay on the 90° grid. The tool automatically upgrades each key press to a 90° step when any road tile or field is in the selection. Other selections still rotate in 45° steps as normal.

**Layouts created with older versions may contain 45° farm fields or diagonal roads on tile corners.**
45° field tiles are cut off by the game when used as a stamp - replace them with 90° fields. Diagonal roads on tile corners are moved onto tile centres automatically when saving a stamp; redraw them to see exactly what the game will build.

**Rigid group movement can feel unresponsive near obstacles.**
When dragging multiple buildings, the entire group moves only if every building has a valid position at the new location. If one building at the edge clips a wall or existing structure, the whole group holds. Deselect the blocking building and move the rest separately.

**Street distance reach is approximate in dense 45° road networks.**
The BFS graph is built from polygon adjacency; in very dense diamond-road layouts the reachable hop count may differ by ±1 from the in-game value.

**Panning and zooming can feel slower on very large savegame-imported islands.**
Importing a fully developed island from a late-game savegame can result in 5,000–10,000+ placed buildings on the canvas. The canvas currently redraws every placed building regardless of what's visible on screen, so panning and zooming a very large layout can feel less snappy than a hand-built layout of smaller size. Placing individual buildings and dragging roads is not affected by this and stays fast regardless of total city size. No data is lost and all features remain functional.

**Production chain popups reflect base-game data only.**
Modded or custom production chains are not shown. Although Obsidian input is shown as part of some production chains, clicking the icon does not open a placeable building in the canvas. This is because it can only be generated as an additional output in other buildings.

### License:
MIT

### Credits:
- DuxVitae for his incredible work on the Anno 117 [Asset Extractor](https://github.com/anno-mods/asset-extractor), which I used to generate the extractor scripts to extract all the data necessary for this project
- Oliver Saggau for his detailed documentation on both Anno 117 [savegame files](https://github.com/oliversaggau/anno-designer/blob/Savegames/AnnoDesigner.Import/docs/Anno117_Savegames.md) and [island files](https://github.com/oliversaggau/anno-designer/blob/Savegames/IslandOutlinesExtractor/README.md) in his branch of the updated Anno Designer. They helped immensely with setting up these functions in the app.
- Claude Code for making my vision of a layout tool for Anno 117 come true

---

*For questions, bug reports, and contributions, please open an issue or pull request on the [GitHub repository](https://github.com/taludas/anno-117-layout-tool).*