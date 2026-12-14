#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Collects the texts marked for translation and updates the catalogs.

    tools/i18n_extract.py            # add new texts to tunnel/i18n/*.json (empty = untranslated)
    tools/i18n_extract.py --check    # only report missing and unused entries, exit 1 if any are missing
    tools/i18n_extract.py --prune    # also drop entries no longer in the code

Marked are: qsTr("…") in QML, tr("…") and N_("…") in Python, each with one plain
string literal as first argument. Texts with %n (QML) or {n} (Python) get plural forms.
"""
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "tunnel"
CATALOG_DIR = PKG / "i18n"


def _languages() -> list:
    """The codes in LANGUAGES of tunnel/i18n.py, read without importing the app."""
    tree = ast.parse((PKG / "i18n.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "LANGUAGES" for t in node.targets):
            return list(ast.literal_eval(node.value))
    raise SystemExit("LANGUAGES not found in tunnel/i18n.py")


LANGS = _languages()   # de holds only the plural forms of the German source

QML_RE = re.compile(r'''qsTr\(\s*("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')''')


def qml_texts():
    out = {}
    for path in sorted((PKG / "qml").glob("*.qml")):
        src = path.read_text(encoding="utf-8")
        for m in QML_RE.finditer(src):
            lit = m.group(1)
            text = ast.literal_eval(lit)   # JS and Python agree on simple escapes
            line = src.count("\n", 0, m.start()) + 1
            out.setdefault(text, f"{path.relative_to(ROOT)}:{line}")
    return out


def py_texts():
    out = {}
    for path in sorted(PKG.glob("*.py")):
        if path.name == "i18n.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ("tr", "N_") and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                out.setdefault(node.args[0].value, f"{path.relative_to(ROOT)}:{node.lineno}")
    return out


PLACEHOLDER_RE = re.compile(r"%(?:\d|n)|\{[a-z_]+\}")


def placeholder_errors(text, value):
    """Placeholders that a translation lost or invented."""
    want = sorted(set(PLACEHOLDER_RE.findall(text)))
    forms = value.values() if isinstance(value, dict) else [value]
    errors = []
    for form in forms:
        if not form:
            continue
        got = sorted(set(PLACEHOLDER_RE.findall(form)))
        # a singular form may drop %n/{n} ("One minute")
        if got != want and sorted(set(want) - {"%n", "{n}"}) != sorted(set(got) - {"%n", "{n}"}):
            errors.append(f"{want} != {got} in {form!r}")
    return errors


def is_plural(text):
    return "%n" in text or "{n}" in text


def main(argv):
    check, prune = "--check" in argv, "--prune" in argv
    texts = {**py_texts(), **qml_texts()}
    missing_any = False
    for lang in LANGS:
        path = CATALOG_DIR / f"{lang}.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        new, missing = {}, []
        for text in (t for t in texts if lang != "de" or is_plural(t)):
            value = old.get(text)
            if value is None or value == "" or value == {"one": "", "other": ""}:
                missing.append(text)
                value = value or ({"one": "", "other": ""} if is_plural(text) else "")
            new[text] = value
        unused = [k for k in old if k not in new and not k.startswith("@")]
        bad = [(k, e) for k, v in new.items() for e in placeholder_errors(k, v)]
        for k, e in bad:
            print(f"   {lang} placeholder: {k!r}: {e}")
        missing_any |= bool(bad)
        if not prune:
            for k in unused:
                new[k] = old[k]
        print(f"{lang}: {len(new)} texts, {len(missing)} untranslated, {len(unused)} unused"
              + (" (dropped)" if prune and unused else ""))
        missing_any |= bool(missing)
        if check:
            for k in missing[:20]:
                print(f"   missing: {k!r}  ({texts[k]})")
        else:
            CATALOG_DIR.mkdir(exist_ok=True)
            path.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 1 if check and missing_any else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
