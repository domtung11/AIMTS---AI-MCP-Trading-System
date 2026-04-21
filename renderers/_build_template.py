"""One-shot utility: build `template.html` from a known-good dashboard file.

Strips the 10 dynamic data constants (replacing with `/*<<KEY>>*/` placeholders)
while preserving everything else byte-for-byte.

Usage:
    python renderers/_build_template.py <known_good_html_path>

Output: writes to renderers/template.html (overwrites).

Not a regular module — kept in the package folder so a future maintainer can
rebuild the template if the canonical dashboard file is regenerated.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path


# Each entry: (variable_name, regex_for_whole_declaration, replacement)
# The regex captures `const NAME = <VALUE>;` where <VALUE> is an
# object `{...}`, array `[...]`, string `"..."`, or template literal `` `...` ``.
REPLACEMENTS: list[tuple[str, str]] = [
    # Array / object data — capture from `const NAME = [` or `const NAME = {`
    # through matching closing `];` or `};` at beginning of line.
    ("SYMBOLS_DATA",          "array"),
    ("OHLCV_DATA",            "array"),
    ("SCHEDULER_STATUS",      "object"),
    ("NEWS_DATA",             "array"),
    ("NEWS_SENTIMENT",        "template_literal"),
    ("TECHNICAL_SUMMARY",     "template_literal"),
    ("COMBINED_INSIGHTS",     "template_literal"),
    ("TRADE_SETUPS",          "array"),
    ("SPECIAL_INTEREST_DATA", "array"),
    ("DASHBOARD_DATE",        "string"),
]


def build_pattern(name: str, kind: str) -> re.Pattern[str]:
    """Return a regex that matches the whole `const NAME = VALUE;` declaration."""
    prefix = rf"const\s+{re.escape(name)}\s*=\s*"
    if kind == "array":
        # From `[` to the next `\n];` on its own line. DOTALL to span newlines.
        value = r"\[.*?\n\];"
    elif kind == "object":
        # From `{` to `\n};`.
        value = r"\{.*?\n\};"
    elif kind == "template_literal":
        # From backtick to matching backtick followed by `;`. DOTALL.
        value = r"`.*?`;"
    elif kind == "string":
        # From `"` to matching `";` on same line (no escaped quotes in these).
        value = r'"[^"]*";'
    else:
        raise ValueError(f"unknown kind {kind!r}")
    return re.compile(prefix + value, re.DOTALL)


def build_template(source_html: str) -> str:
    """Given the full known-good HTML, replace each data block with its placeholder."""
    result = source_html
    for name, kind in REPLACEMENTS:
        pattern = build_pattern(name, kind)
        placeholder_decl = f"const {name} = /*<<{name}>>*/;"
        matches = list(pattern.finditer(result))
        if len(matches) != 1:
            raise RuntimeError(
                f"expected exactly 1 match for {name} ({kind}), "
                f"got {len(matches)}"
            )
        result = pattern.sub(placeholder_decl, result, count=1)
    # Sanity: all 10 placeholders present
    for name, _kind in REPLACEMENTS:
        if f"/*<<{name}>>*/" not in result:
            raise RuntimeError(f"placeholder for {name} missing after build")
    return result


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python renderers/_build_template.py <known_good_html_path>", file=sys.stderr)
        return 2
    src = Path(argv[1])
    if not src.exists():
        print(f"source not found: {src}", file=sys.stderr)
        return 1
    source_html = src.read_text(encoding="utf-8")
    template = build_template(source_html)
    out = Path(__file__).parent / "template.html"
    # Preserve LF line endings (write_bytes does not translate).
    out.write_bytes(template.encode("utf-8"))
    print(f"wrote {out} ({len(template)} chars, {len(template.encode('utf-8'))} bytes)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
