"""Pure Python dashboard renderer — no MCP coupling, stdlib only.

The MCP tool `render_dashboard` in server.py is a thin wrapper over `render()`.
This module keeps the rendering logic testable in isolation.

Data flow:
  dict (from Claude)  -->  validate_data()  -->  load_template()
                                                      |
                                                      v
                                                inject_data()
                                                      |
                                                      v
                                               write_outputs()
                                                      |
                                                      v
                                       (HTML file + JSON archive on disk)

Placeholder convention inside the template: `/*<<KEY>>*/` for each of the 10
required keys. A JS block comment so the template parses as valid JS even
before substitution (no linter noise), and `/*<<` is a string that does not
occur anywhere in realistic dashboard data.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

REQUIRED_KEYS: tuple[str, ...] = (
    "SYMBOLS_DATA",
    "OHLCV_DATA",
    "SCHEDULER_STATUS",
    "NEWS_DATA",
    "NEWS_SENTIMENT",
    "TECHNICAL_SUMMARY",
    "COMBINED_INSIGHTS",
    "TRADE_SETUPS",
    "SPECIAL_INTEREST_DATA",
    "DASHBOARD_DATE",
)

PLACEHOLDER_FORMAT: str = "/*<<{}>>*/"
PROJECT_ROOT: Path = Path(__file__).parent.parent
TEMPLATE_PATH: Path = Path(__file__).parent / "template.html"
DASHBOARD_DIR: Path = PROJECT_ROOT / ".dashboards"
JSON_ARCHIVE_DIR: Path = PROJECT_ROOT / ".dashboards" / "json"
MAX_COLLISION_SUFFIX: int = 99  # _v2 .. _v99 before raising


# ----- Core API -----


def load_template(path: Path | None = None) -> str:
    """Read template.html as UTF-8 string. Raises FileNotFoundError on missing."""
    target = path if path is not None else TEMPLATE_PATH
    if not target.exists():
        raise FileNotFoundError(f"template file not found at {target}")
    return target.read_text(encoding="utf-8")


def validate_data(data: Any) -> list[str]:
    """Return a list of validation issues; empty list means valid.

    Checks: all 10 required keys present, shallow types, SCHEDULER_STATUS
    sub-keys, per-entry minimum fields on SYMBOLS_DATA + TRADE_SETUPS.
    Empty lists are OK for TRADE_SETUPS, SPECIAL_INTEREST_DATA, NEWS_DATA.
    Does NOT check deep semantics (score range, direction enum, etc.) —
    those live in modules/cleaning.py and Claude's prompt flow.
    """
    issues: list[str] = []

    if not isinstance(data, dict):
        issues.append(
            f"data must be a dict, got {type(data).__name__}"
        )
        return issues

    # 1. Required keys present
    for key in REQUIRED_KEYS:
        if key not in data:
            issues.append(f"missing required key '{key}'")
    if issues:
        return issues  # short-circuit: type checks meaningless with missing keys

    # 2. Shallow type checks
    list_keys = (
        "SYMBOLS_DATA",
        "OHLCV_DATA",
        "NEWS_DATA",
        "TRADE_SETUPS",
        "SPECIAL_INTEREST_DATA",
    )
    for k in list_keys:
        if not isinstance(data[k], list):
            issues.append(f"'{k}' must be a list, got {type(data[k]).__name__}")

    if not isinstance(data["SCHEDULER_STATUS"], dict):
        issues.append(
            f"'SCHEDULER_STATUS' must be a dict, "
            f"got {type(data['SCHEDULER_STATUS']).__name__}"
        )

    string_keys = (
        "NEWS_SENTIMENT",
        "TECHNICAL_SUMMARY",
        "COMBINED_INSIGHTS",
        "DASHBOARD_DATE",
    )
    for k in string_keys:
        if not isinstance(data[k], str):
            issues.append(
                f"'{k}' must be a string, got {type(data[k]).__name__}"
            )

    if issues:
        return issues  # short-circuit: per-entry checks meaningless with wrong top-level types

    # 3. SCHEDULER_STATUS sub-keys
    sched_required = ("last_run_time", "symbols_success", "symbols_failed", "status")
    for k in sched_required:
        if k not in data["SCHEDULER_STATUS"]:
            issues.append(f"'SCHEDULER_STATUS' missing sub-key '{k}'")

    # 4. SYMBOLS_DATA per-entry minimum fields + auto-heal
    sym_required = ("symbol", "date", "close", "score")
    for i, row in enumerate(data["SYMBOLS_DATA"]):
        if not isinstance(row, dict):
            issues.append(
                f"SYMBOLS_DATA[{i}] must be a dict, got {type(row).__name__}"
            )
            continue
        for k in sym_required:
            if k not in row:
                issues.append(f"SYMBOLS_DATA[{i}] missing key '{k}'")
        # Auto-default: if "error" is missing, set to false
        # (most common omission in agent-generated data — non-blocking)
        if "error" not in row:
            row["error"] = False
        # Auto-heal: error=true but data looks valid → flip to false
        # (agent may set error=true for predict failure while bundle succeeded)
        if row.get("error") and row.get("close", 0) > 0 and row.get("score") is not None:
            logger.warning(
                "SYMBOLS_DATA[%d] %s error=true but close=%.2f score=%.2f — auto-healing",
                i, row.get("symbol", "?"), row["close"], row["score"],
            )
            row["error"] = False

    # 5. NEWS_DATA per-entry required fields (sentiment + analysis)
    for i, article in enumerate(data["NEWS_DATA"]):
        if not isinstance(article, dict):
            issues.append(
                f"NEWS_DATA[{i}] must be a dict, got {type(article).__name__}"
            )
            continue
        sent = article.get("sentiment")
        if sent not in ("POSITIVE", "NEGATIVE", "NEUTRAL"):
            issues.append(
                f"NEWS_DATA[{i}] ({article.get('title', '?')[:60]}) "
                f"missing or invalid sentiment (got '{sent}', "
                f"expected POSITIVE/NEGATIVE/NEUTRAL)"
            )
        if not isinstance(article.get("analysis"), str) or not article.get("analysis"):
            issues.append(
                f"NEWS_DATA[{i}] ({article.get('title', '?')[:60]}) "
                f"missing analysis (1-2 sentence Vietnamese prose required)"
            )

    # 6. TRADE_SETUPS per-entry minimum fields
    ts_required = ("symbol", "direction", "entry", "sl", "tp1", "score", "position_pct")
    for i, row in enumerate(data["TRADE_SETUPS"]):
        if not isinstance(row, dict):
            issues.append(
                f"TRADE_SETUPS[{i}] must be a dict, got {type(row).__name__}"
            )
            continue
        for k in ts_required:
            if k not in row:
                issues.append(f"TRADE_SETUPS[{i}] missing key '{k}'")

    return issues


def inject_data(template: str, data: dict) -> str:
    """Replace each /*<<KEY>>*/ placeholder in template with json.dumps(data[KEY]).

    Uses compact JSON (no whitespace) to keep output stable. Escapes any
    literal "</" to "<\\/" after substitution to prevent stray "</script>"
    sequences in Vietnamese prose from breaking the embedding <script> block.
    Asserts no "/*<<" remains in the output (guards against typos in keys).
    """
    result = template
    for key in REQUIRED_KEYS:
        placeholder = PLACEHOLDER_FORMAT.format(key)
        if placeholder not in result:
            raise AssertionError(
                f"template missing placeholder for key '{key}' ({placeholder!r})"
            )
        value_json = json.dumps(
            data[key], ensure_ascii=False, separators=(",", ":")
        )
        # Belt-and-suspenders: escape </ to <\/ to protect against string
        # contents like "</script>" closing the embedding <script> block.
        value_json = value_json.replace("</", "<\\/")
        # count=1 replaces only the first occurrence — the real template
        # placeholder. If prior keys' user data happened to contain a literal
        # "/*<<KEY>>*/" lookalike, leaving it untouched avoids corrupting that
        # string value. The post-loop sanity check then fires on genuine typos.
        result = result.replace(placeholder, value_json, 1)

    # Sanity: every placeholder consumed
    if "/*<<" in result:
        raise AssertionError(
            "template still contains '/*<<' marker after injection "
            "(likely a typo in a placeholder key name)"
        )

    return result


def _resolve_output_path(output_path: str) -> tuple[Path, Path]:
    """Resolve the HTML output path and companion JSON archive path.

    If output_path is empty, auto-name from today's date as
    `.dashboards/aimts_dashboard_YYYYMMDD.html`. Apply `_v2`, `_v3`, ...,
    `_v99` collision suffix if the file already exists. Ensure parent dirs
    exist. Returns (html_path, json_archive_path).
    """
    if output_path:
        html_path = Path(output_path)
        if not html_path.is_absolute():
            html_path = PROJECT_ROOT / html_path
    else:
        today = datetime.now().strftime("%Y%m%d")
        html_path = DASHBOARD_DIR / f"aimts_dashboard_{today}.html"

    # Collision resolution
    if html_path.exists():
        stem = html_path.stem
        suffix = html_path.suffix
        parent = html_path.parent
        resolved: Path | None = None
        for i in range(2, MAX_COLLISION_SUFFIX + 1):
            candidate = parent / f"{stem}_v{i}{suffix}"
            if not candidate.exists():
                resolved = candidate
                logger.warning(
                    "output file collision, using suffix _v%d (%s)",
                    i,
                    candidate.name,
                )
                break
        if resolved is None:
            raise ValueError(
                f"too many same-day dashboards "
                f"(>{MAX_COLLISION_SUFFIX}), clean {parent} first"
            )
        html_path = resolved

    # Ensure dirs
    html_path.parent.mkdir(parents=True, exist_ok=True)
    JSON_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    json_path = JSON_ARCHIVE_DIR / f"{html_path.stem}.json"
    return html_path, json_path


def write_outputs(
    html: str, data: dict, html_path: Path, json_path: Path
) -> int:
    """Write HTML + JSON archive. Returns HTML byte count.

    HTML is written as UTF-8 no-BOM with LF line endings preserved (we write
    bytes directly to avoid Python's universal-newlines layer). JSON archive
    uses indent=2 for readability.
    """
    html_bytes = html.encode("utf-8")
    # write_bytes preserves byte-for-byte content incl. line endings
    html_path.write_bytes(html_bytes)

    json_str = json.dumps(data, ensure_ascii=False, indent=2)
    json_path.write_text(json_str, encoding="utf-8")

    return len(html_bytes)


def render(data: Any, output_path: str = "") -> dict:
    """Orchestrator — validate, load template, inject, resolve path, write.

    Returns a result dict:
      {
        "status": "success" | "error",
        "html_path": "<abs path>",           # "" on error
        "json_archive_path": "<abs path>",   # "" on error
        "bytes_written": <int>,              # 0 on error
        "errors": [...],                     # empty on success
        "warnings": [...]                    # informational (empty sections)
      }

    Fail-fast: no partial writes on any error.
    """
    result: dict = {
        "status": "error",
        "html_path": "",
        "json_archive_path": "",
        "bytes_written": 0,
        "errors": [],
        "warnings": [],
    }

    # 1. Validate
    issues = validate_data(data)
    if issues:
        result["errors"] = issues
        logger.error(
            "render_dashboard validation failed: %d issues", len(issues)
        )
        return result

    # 2. Informational warnings for empty optional sections
    if not data["TRADE_SETUPS"]:
        result["warnings"].append(
            "TRADE_SETUPS empty - setups-empty placeholder shown"
        )
    if not data["SPECIAL_INTEREST_DATA"]:
        result["warnings"].append(
            "SPECIAL_INTEREST_DATA empty - deep-dive section hidden"
        )
    if not data["NEWS_DATA"]:
        result["warnings"].append(
            "NEWS_DATA empty - news section hidden"
        )

    # 3. Load template
    try:
        template = load_template()
    except FileNotFoundError as e:
        result["errors"] = [str(e)]
        logger.error("render_dashboard template missing: %s", e)
        return result

    # 4. Inject
    try:
        html = inject_data(template, data)
    except (TypeError, AssertionError) as e:
        result["errors"] = [f"injection failed: {e!r}"]
        logger.exception("render_dashboard inject_data failed")
        return result

    # 5. Resolve output paths
    try:
        html_path, json_path = _resolve_output_path(output_path)
    except ValueError as e:
        result["errors"] = [str(e)]
        logger.error("render_dashboard path resolution failed: %s", e)
        return result

    # 6. Write
    try:
        bytes_written = write_outputs(html, data, html_path, json_path)
    except OSError as e:
        result["errors"] = [f"write failed: {e!r}"]
        logger.exception("render_dashboard write_outputs failed")
        return result

    # Success
    result["status"] = "success"
    result["html_path"] = str(html_path)
    result["json_archive_path"] = str(json_path)
    result["bytes_written"] = bytes_written

    logger.info(
        "render_dashboard called: %d symbols, %d trade setups, %d special interest",
        len(data["SYMBOLS_DATA"]),
        len(data["TRADE_SETUPS"]),
        len(data["SPECIAL_INTEREST_DATA"]),
    )
    logger.info(
        "dashboard rendered to %r (%d bytes)", str(html_path), bytes_written
    )
    logger.info("json archive saved to %r", str(json_path))

    return result
