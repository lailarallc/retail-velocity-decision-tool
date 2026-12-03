#!/usr/bin/env python3
"""Keep figures printed in documents, comments and static pages equal to their canon keys (plan U22).

reference/typed_figures.tsv has one row per figure: file, key, scale, spec, text.
  key    dotted path into reference/canonical_values.json
  scale  the key's value is divided by this before printing (1000 for "$888K")
  spec   how the number prints: ",.2f" (two decimals, comma groups), ",.0f", ".1f"; "r100" rounds to the nearest 100
  text   the words around the figure, with {} where the number goes. It must appear in the file.

    python scripts/render_canon_figures.py          check: exit 1 if any printed figure differs from its key
    python scripts/render_canon_figures.py --write  restate every figure from its key

Rounding is half-up on the exact decimal. Standard library only.
"""
from __future__ import annotations

import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NUMBER = r"(\d[\d,]*(?:\.\d+)?)"


def lookup(canon: dict, key: str) -> Decimal:
    node = canon
    for part in key.split("."):
        node = node[part]
    if isinstance(node, bool) or not isinstance(node, (int, Decimal)):
        raise KeyError(f"{key} is not a number")
    return Decimal(node)


def render(value: Decimal, scale: str, spec: str) -> str:
    v = abs(value) / Decimal(scale)
    if spec.startswith("r"):
        step = Decimal(spec[1:])
        return format((v / step).quantize(Decimal(1), ROUND_HALF_UP) * step, ",.0f")
    m = re.fullmatch(r"(,?)\.(\d)f", spec)
    if not m:
        raise ValueError(f"unknown spec {spec!r}")
    return format(v.quantize(Decimal(1).scaleb(-int(m[2])), ROUND_HALF_UP), f"{m[1]}.{m[2]}f")


def run(root: Path, write: bool) -> list[str]:
    canon = json.loads((root / "reference/canonical_values.json").read_text(encoding="utf-8"), parse_float=Decimal)
    bad = []
    lines = (root / "reference/typed_figures.tsv").read_text(encoding="utf-8").splitlines()
    rows = [ln.split("\t") for ln in lines if ln.strip() and not ln.startswith("#")][1:]
    if not rows:
        bad.append("reference/typed_figures.tsv has no rows")
    for row in rows:
        try:
            file, key, scale, spec, text = row
            want = render(lookup(canon, key), scale, spec)
            before, after = text.split("{}")
        except (KeyError, ValueError, TypeError) as e:
            bad.append(f"bad row {row}: {e!r}")
            continue
        path = root / file
        if not path.is_file():
            bad.append(f"{file}: no such file")
            continue
        body = path.read_bytes().decode("utf-8")
        # Not a digit on either side of the number, so "0 SKUs" can never match inside "50 SKUs".
        pattern = re.compile((re.escape(before) if before else r"(?<![\d.,])") + NUMBER + r"(?![\d])" + re.escape(after))
        found = pattern.findall(body)
        if not found:
            bad.append(f"{file}: text not found: {text}")
        elif any(f != want for f in found):
            if write:
                path.write_bytes(pattern.sub(lambda _m: before + want + after, body).encode("utf-8"))
                print(f"  {file}: {found} -> {want} ({key})")
            else:
                bad.append(f"{file}: prints {found}, {key} is {want}: {text}")
    return bad


if __name__ == "__main__":
    problems = run(ROOT, "--write" in sys.argv[1:])
    for p in problems:
        print(f"FAIL {p}")
    print(f"canon figures: {len(problems)} problem(s)")
    sys.exit(1 if problems else 0)
