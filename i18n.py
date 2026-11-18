"""
i18n.py – the tool's own texts (menus, dialogs, messages) in the 12 game languages.

tr(text) returns the text in the current language.  The catalogues in data/i18n/
(<language>.json) map the English text to its translation.  Texts with values in them
are keys with numbered placeholders, e.g. "Placed {0} buildings.": tr(f"Placed {n}
buildings.") finds that template, translates it and puts the values back in.  Texts
without a translation stay English.  Building, product and item names come from the
game data (data_manager) and are not translated here.
"""
import json
import os
import re
import sys

LANGUAGES = ('english', 'german', 'french', 'italian', 'spanish', 'polish', 'russian', 'brazilian',
             'japanese', 'korean', 'simplified_chinese', 'traditional_chinese')

_language = 'english'
_exact: dict = {}
_templates: list = []          # (literal prefix, compiled regex, translated template)
_cache: dict = {}


def _catalogue_dir() -> str:
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, 'data', 'i18n')


def set_language(language: str):
    """Load the catalogue of a language (english: none needed)."""
    global _language, _exact, _templates, _cache
    _language = language if language in LANGUAGES else 'english'
    _exact, _templates, _cache = {}, [], {}
    if _language == 'english':
        return
    try:
        with open(os.path.join(_catalogue_dir(), f'{_language}.json'), encoding='utf-8') as f:
            catalogue = json.load(f)
    except (OSError, ValueError):
        return
    for key, value in catalogue.items():
        if not value:
            continue
        if re.search(r'\{\d+\}', key):
            parts = re.split(r'(\{\d+\})', key)
            pattern = ''.join(f'(?P<p{p[1:-1]}>.*?)' if re.fullmatch(r'\{\d+\}', p) else re.escape(p)
                              for p in parts)
            try:
                _templates.append((parts[0], re.compile(pattern + r'\Z', re.S), value))
            except re.error:
                pass
        else:
            _exact[key] = value
    # longer templates first: the most specific one wins
    _templates.sort(key=lambda t: -len(t[1].pattern))


def language() -> str:
    return _language


def tr(text):
    """The text in the current language (unchanged if there is no translation)."""
    if _language == 'english' or not isinstance(text, str) or not text:
        return text
    hit = _exact.get(text)
    if hit is not None:
        return hit
    if text in _cache:
        return _cache[text]
    out = text
    for prefix, rx, value in _templates:
        if not text.startswith(prefix):
            continue
        m = rx.match(text)
        if m:
            vals = {k[1:]: v for k, v in m.groupdict().items()}
            out = re.sub(r'\{(\d+)\}', lambda g: tr(vals.get(g.group(1), g.group(0))), value)
            break
    if len(_cache) < 5000:
        _cache[text] = out
    return out


# The language from the settings, before the modules build their texts.
try:
    from ui_common import load_settings
    set_language(load_settings().get('language', 'english'))
except Exception:
    pass
