"""Compile backend gettext catalogs without GNU gettext installed.

This tiny standard-library replacement for ``msgfmt`` reads every
``locale/<lang>/LC_MESSAGES/django.po`` file and writes the matching binary
``django.mo`` catalog next to it. It supports the subset used by this project:
headers, single-line and multi-line ``msgid``/``msgstr`` entries, no plurals.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ENTRY_RE = re.compile(r'^"(.*)"$')
MSGID_RE = re.compile(r'^msgid\s+"(.*)"$')
MSGSTR_RE = re.compile(r'^msgstr\s+"(.*)"$')


def _unquote(raw: str) -> str:
    """Decode one quoted PO string using Python literal rules."""
    return ast.literal_eval(f'"{raw}"')


def parse_po(path: Path) -> dict[str, str]:
    """Return the msgid -> msgstr mapping of one PO file."""
    catalog: dict[str, str] = {}
    msgid: str | None = None
    msgstr: str | None = None
    current: str | None = None

    def flush() -> None:
        nonlocal msgid, msgstr, current
        if msgid is not None and msgstr is not None:
            catalog[msgid] = msgstr
        msgid = None
        msgstr = None
        current = None

    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = MSGID_RE.match(stripped)
        if match:
            flush()
            msgid = _unquote(match.group(1))
            current = "id"
            continue
        match = MSGSTR_RE.match(stripped)
        if match:
            msgstr = _unquote(match.group(1))
            current = "str"
            continue
        match = ENTRY_RE.match(stripped)
        if match and current == "id" and msgid is not None:
            msgid += _unquote(match.group(1))
        elif match and current == "str" and msgstr is not None:
            msgstr += _unquote(match.group(1))
    flush()
    if "" not in catalog:
        raise ValueError(f'{path}: missing header entry (msgid "")')
    return catalog


def write_mo(catalog: dict[str, str], path: Path) -> None:
    """Write a little-endian binary MO catalog."""
    keys = sorted(catalog)
    count = len(keys)
    key_table_offset = 7 * 4
    value_table_offset = key_table_offset + 8 * count
    key_data_offset = value_table_offset + 8 * count

    key_data = bytearray()
    key_table = bytearray()
    for key in keys:
        encoded_key = key.encode("utf-8")
        key_table += len(encoded_key).to_bytes(4, "little")
        key_table += (key_data_offset + len(key_data)).to_bytes(4, "little")
        key_data += encoded_key + b"\x00"

    value_data_offset = key_data_offset + len(key_data)
    value_data = bytearray()
    value_table = bytearray()
    for key in keys:
        encoded_value = catalog[key].encode("utf-8")
        value_table += len(encoded_value).to_bytes(4, "little")
        value_table += (value_data_offset + len(value_data)).to_bytes(4, "little")
        value_data += encoded_value + b"\x00"

    header = bytearray()
    header += (0x950412DE).to_bytes(4, "little")
    header += (0).to_bytes(4, "little")
    header += count.to_bytes(4, "little")
    header += key_table_offset.to_bytes(4, "little")
    header += value_table_offset.to_bytes(4, "little")
    header += (0).to_bytes(4, "little")
    header += (0).to_bytes(4, "little")

    path.write_bytes(
        bytes(header) + bytes(key_table) + bytes(value_table) + bytes(key_data) + bytes(value_data)
    )


def compile_all(locale_root: Path) -> int:
    """Compile every PO file under ``locale_root``; return the count."""
    compiled = 0
    for po_path in sorted(locale_root.glob("*/LC_MESSAGES/django.po")):
        catalog = parse_po(po_path)
        write_mo(catalog, po_path.with_suffix(".mo"))
        compiled += 1
    return compiled


def main() -> int:
    """Compile the backend catalogs."""
    root = Path(__file__).resolve().parents[1]
    locale_root = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "locale"
    compiled = compile_all(locale_root)
    print(f"compiled {compiled} catalog(s) under {locale_root}")
    return 0 if compiled else 1


if __name__ == "__main__":
    raise SystemExit(main())
