#!/usr/bin/env python3
"""
Refresh the app's icons from the installed game.

Run this after every game update:

    python extract_icons.py [--game-dir PATH] [--rda-console PATH] [--size 128]

What it does
  1. Collects every icon the app needs: all  data/ui/....png  paths referenced in
     data/*.json and the *.py sources (including split string literals and
     "{}" patterns such as the Aegyptus workforce icons), plus every PNG that is
     already in data/ui (so hand-added icons keep being refreshed).
  2. Extracts the game's icon textures (paths containing "icon") with RdaConsole from
     ui.rda, the graphics archives (incl. DLC) and finally the patch archives
     zz_patchfiles_*.rda in ascending order - later archives replace older
     files, as in the game.
  3. Maps each app path  data/ui/fhd/<path>/<name>.png  to the game file
     data/ui/4k/<path>/<name>_0.dds  (fallbacks: fhd, no "_0"), converts it to
     PNG and scales it to 128×128.  Only icons the app needs are written;
     files whose content did not change are left untouched.

The extraction happens in a temporary folder that is deleted afterwards.
"""

import argparse
import glob
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

APP_DIR = Path(__file__).resolve().parent
DEFAULT_GAME_DIR = r"C:/Spiele/UPlay/Anno 117 - Pax Romana"
DEFAULT_RDA_CONSOLE = r"C:/tools/RdaConsole.exe"
ICON_FILTER = ".*icon.*"   # proven with RdaConsole on ui.rda; .dds are picked in Python
_REF_RE = re.compile(r"data/ui/[A-Za-z0-9_/.\-{}]+?\.png")
_KEEP = {"data/ui/app_icon.png"}


# ── Which icons does the app need? ────────────────────────────────────────────

def _join_split_literals(text: str) -> str:
    """'a/' 'b.png'  →  'a/b.png' (Python implicit string concatenation)."""
    return re.sub(r"""(['"])\s*\n?\s*(['"])""", "", text)


def needed_icons() -> tuple[set, list]:
    refs: set = set()
    files = glob.glob(str(APP_DIR / "data" / "*.json")) + glob.glob(str(APP_DIR / "*.py"))
    for f in files:
        text = Path(f).read_text(encoding="utf-8", errors="replace")
        text = text.replace("\\\\", "/").replace("\\/", "/")
        if f.endswith(".py"):
            text = _join_split_literals(text)
        refs.update(_REF_RE.findall(text))
    refs = {r for r in refs if ".." not in r}       # e.g. 'data/ui/....png' in docs
    patterns = sorted(r for r in refs if "{" in r)
    refs = {r for r in refs if "{" not in r}
    for p in (APP_DIR / "data" / "ui").rglob("*.png"):
        refs.add(p.relative_to(APP_DIR).as_posix())
    return refs - _KEEP, patterns


def game_candidates(app_path: str) -> list:
    """data/ui/fhd/<rest>.png → possible game texture paths, best first."""
    if not app_path.startswith("data/ui/fhd/"):
        return []
    rest = app_path[len("data/ui/fhd/"):-len(".png")]
    return [f"data/ui/4k/{rest}_0.dds", f"data/ui/fhd/{rest}_0.dds",
            f"data/ui/4k/{rest}.dds", f"data/ui/fhd/{rest}.dds"]


# ── Extraction ────────────────────────────────────────────────────────────────

def rda_order(game_dir: Path) -> list:
    md = game_dir / "maindata"
    first = [md / "ui.rda"] + sorted(md.glob("graphics_*.rda")) + sorted(md.glob("*_graphics.rda"))
    patches = sorted(md.glob("zz_patchfiles_*.rda"),
                     key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    return [p for p in first + patches if p.exists()]


def find_rda_console(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    try:
        sys.path.insert(0, str(APP_DIR))
        from dialogs import load_settings
        from tool_manager import get_tool_paths
        found = get_tool_paths(load_settings()).get("RdaConsole")
        if found:
            return Path(found)
    except Exception:
        pass
    return Path(DEFAULT_RDA_CONSOLE)


def extract(rda_console: Path, rdas: list, out_dir: Path) -> None:
    for rda in rdas:
        print(f"  extracting icons from {rda.name} ...", flush=True)
        # -n: RdaConsole crashes ("handle is invalid") when its console output
        # is redirected, so silence it.
        r = subprocess.run([str(rda_console), "extract", "-f", str(rda), "-y", "-n",
                            "-o", str(out_dir), "--filter", ICON_FILTER],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print(f"    WARNING: RdaConsole exit {r.returncode}: {(r.stderr or r.stdout)[:200]}")


# ── Conversion ────────────────────────────────────────────────────────────────

def convert(src: Path, dst: Path, size: int) -> bool:
    """DDS → PNG scaled into size×size.  Returns True if the file changed."""
    im = Image.open(src)
    im.load()
    im = im.convert("RGBA")
    if im.size != (size, size):
        im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    data = buf.getvalue()
    if dst.exists() and dst.read_bytes() == data:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--game-dir", default=DEFAULT_GAME_DIR, help="Anno 117 installation folder")
    ap.add_argument("--rda-console", default=None, help="Path to RdaConsole.exe")
    ap.add_argument("--size", type=int, default=128, help="Output icon size (default 128)")
    ap.add_argument("--keep-tmp", action="store_true", help="Keep the extracted DDS files")
    ap.add_argument("--source-dir", default=None,
                    help="Use game files already extracted to this folder (e.g. the Asset "
                         "Extractor's .cache, which holds data/ui/...) instead of extracting")
    args = ap.parse_args()

    needed, patterns = needed_icons()
    if args.source_dir:
        tmp = Path(args.source_dir)
        if not (tmp / "data" / "ui").is_dir():
            sys.exit(f"No data/ui folder in {tmp}")
        print(f"{len(needed)} icons needed (+{len(patterns)} name patterns); textures from {tmp}")
    else:
        game_dir = Path(args.game_dir)
        rdas = rda_order(game_dir)
        if not rdas:
            sys.exit(f"No .rda archives found in {game_dir / 'maindata'}")
        rda_console = find_rda_console(args.rda_console)
        if not rda_console.exists():
            sys.exit(f"RdaConsole not found: {rda_console}")
        print(f"{len(needed)} icons needed (+{len(patterns)} name patterns); "
              f"{len(rdas)} archives in {game_dir}")
        tmp = Path(tempfile.mkdtemp(prefix="anno117_icons_"))
    try:
        if not args.source_dir:
            extract(rda_console, rdas, tmp)
        available = {p.relative_to(tmp).as_posix().lower(): p for p in (tmp / "data" / "ui").rglob("*")
                     if p.suffix.lower() == ".dds"}
        print(f"{len(available)} icon textures extracted")

        # expand "{}" patterns against the extracted textures (4k → fhd path)
        for pat in patterns:
            rx = re.compile(re.escape(pat[len("data/ui/fhd/"):-4]).replace(r"\{\}", "[^/]+") + r"(_0)?\.dds$")
            for key in available:
                if key.startswith("data/ui/4k/") and rx.match(key[len("data/ui/4k/"):]):
                    stem = re.sub(r"(_0)?\.dds$", "", key[len("data/ui/4k/"):])
                    needed.add(f"data/ui/fhd/{stem}.png")

        written = unchanged = 0
        missing = []
        for app_path in sorted(needed):
            src = next((available[c.lower()] for c in game_candidates(app_path)
                        if c.lower() in available), None)
            if src is None:
                missing.append(app_path)
                continue
            if convert(src, APP_DIR / app_path, args.size):
                written += 1
            else:
                unchanged += 1
        print(f"\nDone: {written} icons written/updated, {unchanged} unchanged, "
              f"{len(missing)} without a game texture")
        for m in missing:
            exists = "kept existing file" if (APP_DIR / m).exists() else "MISSING in app"
            print(f"  - {m}  ({exists})")
    finally:
        if args.source_dir:
            pass                    # not ours: never delete it
        elif args.keep_tmp:
            print(f"Kept extracted textures in {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
