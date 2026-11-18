"""
i18n_check.py – lists the tool texts that a language catalogue (data/i18n/<language>.json)
doesn't translate yet, and catalogue entries no code uses any more.

    python i18n_check.py            # all languages
    python i18n_check.py german     # one language

The keys are the English texts passed to tr() (see i18n.py); f-strings become templates
with numbered placeholders {0}, {1}, … in the order of their values.
"""
import ast
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = ['main_qt.py', 'canvas_widget.py'] + sorted(os.path.basename(p) for p in glob.glob(os.path.join(HERE, 'qt_*.py')))


def keys_in(path: str) -> list:
    out = []
    for node in ast.walk(ast.parse(open(path, encoding='utf-8').read())):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'tr' and node.args):
            continue
        arg = node.args[0]
        for part in ([arg.body, arg.orelse] if isinstance(arg, ast.IfExp) else [arg]):
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                out.append(part.value)
            elif isinstance(part, ast.JoinedStr):
                text, n = [], 0
                for v in part.values:
                    if isinstance(v, ast.Constant):
                        text.append(v.value)
                    else:
                        text.append('{%d}' % n)
                        n += 1
                out.append(''.join(text))
    return out


def main():
    from i18n import LANGUAGES
    keys = []
    for m in MODULES:
        for k in keys_in(os.path.join(HERE, m)):
            if k not in keys:
                keys.append(k)
    langs = sys.argv[1:] or [lang for lang in LANGUAGES if lang != 'english']
    print(f"{len(keys)} texts in {', '.join(MODULES)}")
    for lang in langs:
        path = os.path.join(HERE, 'data', 'i18n', f'{lang}.json')
        cat = json.load(open(path, encoding='utf-8')) if os.path.isfile(path) else {}
        missing = [k for k in keys if k not in cat]
        unused = [k for k in cat if k not in keys]
        wrong = [k for k in keys if k in cat and sorted(re.findall(r'\{\d+\}', k)) != sorted(re.findall(r'\{\d+\}', cat[k]))]
        print(f"\n{lang}: {len(missing)} missing, {len(unused)} unused, {len(wrong)} with wrong placeholders")
        for k in missing:
            print('  missing:', json.dumps(k, ensure_ascii=False))
        for k in wrong:
            print('  placeholders:', json.dumps(k, ensure_ascii=False))


if __name__ == '__main__':
    main()
