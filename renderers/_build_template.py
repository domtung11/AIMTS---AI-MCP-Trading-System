"""One-shot utility: build `template.html` from a known-good dashboard file.

Strips the 10 dynamic data constants (replacing with `/*<<KEY>>*/` placeholders)
while preserving everything else byte-for-byte.

Usage:
    python renderers/_build_template.py <known_good_html_path>

Output: writes to renderers/template.html (overwrites).

Handles both compact JSON (separators=(",",":")) and pretty-printed JSON.
"""
from __future__ import annotations

import sys
from pathlib import Path


REQUIRED_KEYS = (
    "SYMBOLS_DATA", "OHLCV_DATA", "SCHEDULER_STATUS", "NEWS_DATA",
    "NEWS_SENTIMENT", "TECHNICAL_SUMMARY", "COMBINED_INSIGHTS",
    "TRADE_SETUPS", "SPECIAL_INTEREST_DATA", "DASHBOARD_DATE",
)


def _find_decl_end(text: str, start: int) -> int:
    """Given position just after `const KEY = `, return position after `;`.

    Handles JSON arrays `[...];`, objects `{...};`, strings `"...";`,
    and template literals `` `...`; `` by scanning for balanced brackets.
    """
    i = start
    # Skip whitespace
    while i < len(text) and text[i] in " \t":
        i += 1
    if i >= len(text):
        raise ValueError("empty value after =")

    first = text[i]
    if first == '"':
        # JSON string: scan for closing unescaped "
        i += 1
        while i < len(text):
            if text[i] == '\\':
                i += 2
            elif text[i] == '"':
                i += 1
                break
            else:
                i += 1
    elif first == '`':
        # Template literal: scan for closing unescaped `
        i += 1
        while i < len(text):
            if text[i] == '\\':
                i += 2
            elif text[i] == '`':
                i += 1
                break
            else:
                i += 1
    elif first in '[{':
        # JSON array or object: count brackets
        depth = 0
        in_string = False
        escape = False
        while i < len(text):
            ch = text[i]
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == '"' and not in_string:
                in_string = True
            elif ch == '"' and in_string:
                in_string = False
            elif not in_string:
                if ch == first:
                    depth += 1
                elif (first == '[' and ch == ']') or (first == '{' and ch == '}'):
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
            i += 1
    else:
        raise ValueError(f"unexpected first char: {first!r}")

    # Scan past optional whitespace to semicolon
    while i < len(text) and text[i] in " \t":
        i += 1
    if i < len(text) and text[i] == ';':
        return i + 1
    raise ValueError(f"expected ; at position {i}, got {text[i:i+10]!r}")


def build_template(source_html: str) -> str:
    """Given the full known-good HTML, replace each data block with its placeholder."""
    result = source_html
    for key in REQUIRED_KEYS:
        prefix = f"const {key} ="
        idx = result.find(prefix)
        if idx == -1:
            raise RuntimeError(f"const {key} = not found in source")
        # Position after "const KEY = "
        val_start = idx + len(prefix)
        end = _find_decl_end(result, val_start)
        placeholder_decl = f"const {key} = /*<<{key}>>*/;"
        result = result[:idx] + placeholder_decl + result[end:]

    # Sanity: all 10 placeholders present
    for key in REQUIRED_KEYS:
        if f"/*<<{key}>>*/" not in result:
            raise RuntimeError(f"placeholder for {key} missing after build")
    return result


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python renderers/_build_template.py <known_good_html_path>",
              file=sys.stderr)
        return 2
    src = Path(argv[1])
    if not src.exists():
        print(f"source not found: {src}", file=sys.stderr)
        return 1
    source_html = src.read_text(encoding="utf-8")
    template = build_template(source_html)
    out = Path(__file__).parent / "template.html"
    out.write_bytes(template.encode("utf-8"))
    print(f"wrote {out} ({len(template)} chars, {len(template.encode('utf-8'))} bytes)",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
