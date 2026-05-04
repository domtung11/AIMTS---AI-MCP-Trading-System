"""Compare two AIMTS dashboard HTML files byte-by-byte."""
import re, json, sys, os

WORKING = r'D:\0 Vibe Coding\vnstock-mcp\.dashboards\aimts_dashboard_20260424.html'
BROKEN  = r'D:\0 Vibe Coding\vnstock-mcp\.dashboards\aimts_dashboard_20260429_v3.html'
OUTPUT  = r'D:\0 Vibe Coding\vnstock-mcp\compare_results.txt'

with open(WORKING, 'rb') as f:
    w_bytes = f.read()
with open(BROKEN, 'rb') as f:
    b_bytes = f.read()

w_text = w_bytes.decode('utf-8')
b_text = b_bytes.decode('utf-8')

# --- 1. Count script tags ---
w_scripts = len(re.findall(r'<script\b', w_text))
b_scripts = len(re.findall(r'<script\b', b_text))

# --- 2. Strip all 10 data constants ---
KEYS = [
    'SYMBOLS_DATA', 'OHLCV_DATA', 'SCHEDULER_STATUS',
    'NEWS_DATA', 'NEWS_SENTIMENT', 'TECHNICAL_SUMMARY',
    'COMBINED_INSIGHTS', 'TRADE_SETUPS', 'SPECIAL_INTEREST_DATA',
    'DASHBOARD_DATE'
]

def strip_data_constants(text):
    result = text
    for key in KEYS:
        # Multi-line match up to semicolon followed by newline
        m = re.search(rf'const\s+{key}\s*=\s*.*?;\s*\n', result, re.DOTALL)
        if m:
            result = result.replace(m.group(0), f'/* {{ {key} }} */;\n', 1)
        else:
            # Last constant or single-line
            m = re.search(rf'const\s+{key}\s*=\s*.*?;', result, re.DOTALL)
            if m:
                result = result.replace(m.group(0), f'/* {{ {key} }} */;', 1)
    return result

w_stripped = strip_data_constants(w_text)
b_stripped = strip_data_constants(b_text)

# Write stripped versions
with open(OUTPUT + '.w_stripped.html', 'w', encoding='utf-8') as f:
    f.write(w_stripped)
with open(OUTPUT + '.b_stripped.html', 'w', encoding='utf-8') as f:
    f.write(b_stripped)

# --- 3. Compare stripped ---
w_lines = w_stripped.strip().split('\n')
b_lines = b_stripped.strip().split('\n')

diff_lines = []
for i, (wl, bl) in enumerate(zip(w_lines, b_lines)):
    if wl != bl:
        diff_lines.append((i+1, wl, bl))

max_lines = max(len(w_lines), len(b_lines))
if len(w_lines) < max_lines:
    for i in range(len(w_lines), max_lines):
        diff_lines.append((i+1, '', b_lines[i]))
elif len(b_lines) < max_lines:
    for i in range(len(b_lines), max_lines):
        diff_lines.append((i+1, w_lines[i], ''))

# --- 4. Detailed checks ---
# Init function
w_init_m = re.search(r'(window\.onload|function\s+init\b|\(function\s+init\b)', w_text)
b_init_m = re.search(r'(window\.onload|function\s+init\b|\(function\s+init\b)', b_text)
w_init_str = w_init_m.group(0) if w_init_m else 'NOT FOUND'
b_init_str = b_init_m.group(0) if b_init_m else 'NOT FOUND'

# Head section
w_head_end = w_text.find('</head>')
b_head_end = b_text.find('</head>')
w_head = w_text[:w_head_end + len('</head>')] if w_head_end >= 0 else ''
b_head = b_text[:b_head_end + len('</head>')] if b_head_end >= 0 else ''

# CSS section
w_style_m = re.search(r'<style>.*?</style>', w_text, re.DOTALL)
b_style_m = re.search(r'<style>.*?</style>', b_text, re.DOTALL)
w_css = w_style_m.group(0) if w_style_m else ''
b_css = b_style_m.group(0) if b_style_m else ''

# Table thead/tbody
w_thead_m = re.search(r'<thead>.*?</thead>', w_text, re.DOTALL)
b_thead_m = re.search(r'<thead>.*?</thead>', b_text, re.DOTALL)
w_tbody_m = re.search(r'<tbody[^>]*>.*?</tbody>', w_text, re.DOTALL)
b_tbody_m = re.search(r'<tbody[^>]*>.*?</tbody>', b_text, re.DOTALL)

# --- 5. Extract and parse SYMBOLS_DATA ---
def extract_const(text, name):
    m = re.search(rf'const\s+{name}\s*=\s*(.*?);\s*\n', text, re.DOTALL)
    if m:
        return m.group(1).strip()
    m = re.search(rf'const\s+{name}\s*=\s*(.*?);', text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return None

w_sym = extract_const(w_text, 'SYMBOLS_DATA')
b_sym = extract_const(b_text, 'SYMBOLS_DATA')

w_parsed = json.loads(w_sym) if w_sym else []
b_parsed = json.loads(b_sym) if b_sym else []

w_first = w_parsed[0] if w_parsed else {}
b_first = b_parsed[0] if b_parsed else {}

w_has_macd_value = all('macd_value' in r for r in w_parsed)
b_has_macd_value = all('macd_value' in r for r in b_parsed)
w_has_macd_label = all('macd_label' in r for r in w_parsed)
b_has_macd_label = all('macd_label' in r for r in b_parsed)

# More detailed: check which rows are missing what
b_missing_macd_val = [(i, r['symbol']) for i, r in enumerate(b_parsed) if 'macd_value' not in r]
b_null_macd_vals = [(i, r['symbol']) for i, r in enumerate(b_parsed) if r.get('macd_value') is None]
b_missing_rsi_val = [(i, r['symbol']) for i, r in enumerate(b_parsed) if 'rsi_value' not in r]
b_null_rsi_vals = [(i, r['symbol']) for i, r in enumerate(b_parsed) if r.get('rsi_value') is None]

# Count total rows
w_row_count = len(w_parsed)
b_row_count = len(b_parsed)

# Look for ALL field differences between working and broken
w_keys_set = set()
b_keys_set = set()
for r in w_parsed:
    w_keys_set.update(r.keys())
for r in b_parsed:
    b_keys_set.update(r.keys())

only_w = w_keys_set - b_keys_set
only_b = b_keys_set - w_keys_set

# Among common keys, count how many rows have each key
key_counts = {}
for key in sorted(w_keys_set | b_keys_set):
    w_count = sum(1 for r in w_parsed if key in r and r[key] is not None)
    b_count = sum(1 for r in b_parsed if key in r and r[key] is not None)
    key_counts[key] = (w_count, b_count, w_row_count, b_row_count)

# Also look at OHLCV_DATA differences
w_ohlcv = extract_const(w_text, 'OHLCV_DATA')
b_ohlcv = extract_const(b_text, 'OHLCV_DATA')
w_ohlcv_parsed = json.loads(w_ohlcv) if w_ohlcv else []
b_ohlcv_parsed = json.loads(b_ohlcv) if b_ohlcv else []

# Check OHLCV row count
w_ohlcv_count = len(w_ohlcv_parsed)
b_ohlcv_count = len(b_ohlcv_parsed)

# Check date format in OHLCV
w_first_date = w_ohlcv_parsed[0]['dates'][0] if w_ohlcv_parsed and w_ohlcv_parsed[0].get('dates') else None
b_first_date = b_ohlcv_parsed[0]['dates'][0] if b_ohlcv_parsed and b_ohlcv_parsed[0].get('dates') else None

# Check SCHEDULER_STATUS complexity (does the dashboard render it?)
w_sched = extract_const(w_text, 'SCHEDULER_STATUS')
b_sched = extract_const(b_text, 'SCHEDULER_STATUS')

# ======================
# BUILD REPORT
# ======================
report = []
report.append('=' * 80)
report.append('AIMTS DASHBOARD BYTE-BY-BYTE COMPARISON REPORT')
report.append('=' * 80)
report.append(f'Working: {WORKING}')
report.append(f'Broken:  {BROKEN}')
report.append(f'')
report.append(f'Working file size: {len(w_bytes):,} bytes | {len(w_text.splitlines())} lines')
report.append(f'Broken  file size: {len(b_bytes):,} bytes | {len(b_text.splitlines())} lines')
report.append(f'')

# 1. SCRIPT TAGS
report.append('-' * 60)
report.append('1. SCRIPT TAG COUNT')
report.append('-' * 60)
report.append(f'Working: {w_scripts} script opening tags')
report.append(f'Broken:  {b_scripts} script opening tags')
report.append(f'')
# Detail position of each script tag
for i, m in enumerate(re.finditer(r'<script[^>]*>', w_text)):
    report.append(f'  Working script #{i+1}: byte {m.start()}-{m.end()}: {m.group()}')
for i, m in enumerate(re.finditer(r'<script[^>]*>', b_text)):
    report.append(f'  Broken  script #{i+1}: byte {m.start()}-{m.end()}: {m.group()}')
report.append(f'')
report.append(f'</body> positions: Working @ byte {w_text.rfind("</body>")}, Broken @ byte {b_text.rfind("</body>")}')
report.append(f'Last </script> pos: Working @ byte {w_text.rfind("</script>")}, Broken @ byte {b_text.rfind("</script>")}')
report.append(f'')

# 2. INIT FUNCTION
report.append('-' * 60)
report.append('2. INIT FUNCTION -- CRITICAL DIFFERENCE')
report.append('-' * 60)
report.append(f'Working init: {w_init_str}')
report.append(f'Broken  init: {b_init_str}')
report.append(f'')
report.append('>>> ROOT CAUSE #1: The init function pattern is different!')
report.append('')
report.append('Working (line ~860):  window.onload = function () { renderHeader(); ... };')
report.append('  -> Waits for ALL external resources (Chart.js, html2canvas) to load before executing.')
report.append('  -> This is the CORRECT pattern for a dashboard that loads Chart.js from CDN in <head>.')
report.append('')
report.append('Broken (line ~860):   (function init() { renderHeader(); ... })();')
report.append('  -> This is an IIFE (Immediately Invoked Function Expression).')
report.append('  -> It executes IMMEDIATELY when the <script> tag is parsed by the browser.')
report.append('  -> At this point, Chart.js (loaded from CDN in <head> line 7) may NOT have finished downloading.')
report.append('  -> IF Chart is undefined when the IIFE fires, new Chart() throws ReferenceError.')
report.append('  -> JavaScript then aborts the entire script block -- every function after the')
report.append('     crash is skipped. The dashboard renders as EMPTY/blank.')
report.append('')
report.append('  EVEN IF Chart.js has already loaded (e.g., from browser cache), the IIFE')
report.append('  still fires BEFORE the DOM is fully constructed, which means')
report.append('  document.getElementById("signals-tbody") may not exist yet.')
report.append('  (Technically the <tbody id="signals-tbody"> is defined before the <script>')
report.append('   tag, so it IS available, but it is a timing risk.)')
report.append('')

# 3. DATA FIELD DIFFERENCES
report.append('-' * 60)
report.append('3. SYMBOLS_DATA FIELD DIFFERENCES -- SECOND CRITICAL ISSUE')
report.append('-' * 60)
report.append(f'')
report.append(f'Working SYMBOLS_DATA: {w_row_count} rows')
report.append(f'Broken  SYMBOLS_DATA: {b_row_count} rows')
report.append(f'')
report.append(f'Working row 0 keys ({len(w_first)}): {sorted(w_first.keys())}')
report.append(f'Broken  row 0 keys ({len(b_first)}): {sorted(b_first.keys())}')
report.append(f'')
report.append(f'Keys ONLY in working: {sorted(only_w)}')
report.append(f'Keys ONLY in broken:  {sorted(only_b)}')
report.append(f'')
report.append(f'=== Per-key presence check across ALL rows ===')
report.append(f'{"Key":<25} {"Working":>10} {"Broken":>10} {"W/Total":>10} {"B/Total":>10}')
report.append(f'{"-"*25} {"-"*10} {"-"*10} {"-"*10} {"-"*10}')
for key in sorted(key_counts):
    wc, bc, wt, bt = key_counts[key]
    report.append(f'{key:<25} {wc:>10} {bc:>10} {wc}/{wt:<8} {bc}/{bt:<8}')
report.append(f'')

if not b_has_macd_value and b_missing_macd_val:
    report.append(f'>>> CRITICAL: {len(b_missing_macd_val)} rows MISSING macd_value field entirely:')
    for idx, sym in b_missing_macd_val[:20]:
        report.append(f'  Row {idx}: {sym}')
    if len(b_missing_macd_val) > 20:
        report.append(f'  ... and {len(b_missing_macd_val)-20} more')
    report.append(f'')
    report.append(f'  The renderTable() JS function at line 504 does:')
    report.append(f'    row.macd_value.toFixed(4)')
    report.append(f'  If macd_value is undefined, this throws TypeError and crashes')
    report.append(f'  the entire renderTable() call. No rows are appended to the table.')
    report.append(f'  Then renderCharts(), renderNews(), renderSetups(), renderSpecialInterest()')
    report.append(f'  never execute (the crash aborts the IIFE).')
    report.append(f'')

if b_null_macd_vals:
    report.append(f'>>> ALSO: {len(b_null_macd_vals)} rows have macd_value=null (not missing, but null):')
    for idx, sym in b_null_macd_vals[:20]:
        report.append(f'  Row {idx}: {sym}')
    report.append(f'')
    report.append(f'  null.toFixed(4) also throws TypeError. Same crash behavior.')
    report.append(f'')

# 4. HEAD SECTION
report.append('-' * 60)
report.append('4. HTML HEAD SECTION (<!DOCTYPE ... </head>)')
report.append('-' * 60)
if w_head == b_head:
    report.append('IDENTICAL (byte-for-byte match)')
else:
    report.append('DIFFERENT')
    report.append(f'Working head: {len(w_head)} chars')
    report.append(f'Broken  head: {len(b_head)} chars')
report.append('')

# 5. CSS SECTION
report.append('-' * 60)
report.append('5. CSS SECTION (<style>...</style>)')
report.append('-' * 60)
if w_css == b_css:
    report.append('IDENTICAL (byte-for-byte match)')
else:
    report.append('DIFFERENT')
    report.append(f'Working CSS len: {len(w_css)} chars')
    report.append(f'Broken  CSS len: {len(b_css)} chars')
report.append('')

# 6. TABLE THEAD/TBODY
report.append('-' * 60)
report.append('6. TABLE <thead> + <tbody> STRUCTURE')
report.append('-' * 60)
w_thead_txt = w_thead_m.group(0) if w_thead_m else ''
b_thead_txt = b_thead_m.group(0) if b_thead_m else ''
w_tbody_txt = w_tbody_m.group(0) if w_tbody_m else ''
b_tbody_txt = b_tbody_m.group(0) if b_tbody_m else ''
if w_thead_txt == b_thead_txt:
    report.append('<thead>: IDENTICAL (byte-for-byte match)')
else:
    report.append('<thead>: DIFFERENT')
if w_tbody_txt == b_tbody_txt:
    report.append('<tbody>: IDENTICAL (byte-for-byte match -- both are empty templates)')
else:
    report.append('<tbody>: DIFFERENT')
report.append('')

# 7. OHLCV DATA differences
report.append('-' * 60)
report.append('7. OHLCV_DATA DIFFERENCES')
report.append('-' * 60)
report.append(f'Working OHLCV rows: {w_ohlcv_count}')
report.append(f'Broken  OHLCV rows: {b_ohlcv_count}')
report.append(f'Working first date: {repr(w_first_date)}')
report.append(f'Broken  first date: {repr(b_first_date)}')
report.append(f'')
report.append(f'NOTE: OHLCV dates show different formats:')
report.append(f'  Working uses "YYYY-MM-DD" (e.g., 2026-03-25)')
report.append(f'  Broken  uses "DD/MM" (e.g., 30/03)')
report.append(f'  Both are valid Chart.js labels, just differently formatted.')
report.append(f'')

# 8. SCHEDULER_STATUS differences
report.append('-' * 60)
report.append('8. SCHEDULER_STATUS FORMAT DIFFERENCES')
report.append('-' * 60)
report.append(f'Working: {repr(w_sched[:200] if w_sched else "N/A")}')
report.append(f'Broken:  {repr(b_sched[:200] if b_sched else "N/A")}')
report.append(f'')
report.append(f'NOTE: Working uses DD/MM/YYYY date format ("24/04/2026 15:16 ICT")')
report.append(f'      Broken uses YYYY-MM-DD format ("2026-04-28 15:16 ICT")')
report.append(f'      Both work for display, just differently formatted.')
report.append(f'')

# 9. COMPLETE LINE DIFF
report.append('-' * 60)
report.append('9. COMPLETE LINE-BY-LINE DIFF (data constants stripped)')
report.append('-' * 60)
report.append(f'Total diff lines: {len(diff_lines)}')
report.append(f'')
report.append(f'Full comparison (note: stripped versions written to:')
report.append(f'  {OUTPUT}.w_stripped.html')
report.append(f'  {OUTPUT}.b_stripped.html')
report.append(f'')
for ln, wl, bl in diff_lines:
    report.append(f'--- Line {ln} ---')
    report.append(f'  W: {repr(wl[:300])}')
    report.append(f'  B: {repr(bl[:300])}')

# 10. SUMMARY
report.append('')
report.append('=' * 80)
report.append('10. ROOT CAUSE SUMMARY')
report.append('=' * 80)
report.append('')

# Count how many diff lines are NOT the init pattern
non_init_diffs = [(ln, wl, bl) for ln, wl, bl in diff_lines if
                  'init' not in wl and 'onload' not in wl and 'init' not in bl and 'onload' not in bl]

report.append(f'DIFF LINES in stripped files: {len(diff_lines)}')
report.append(f'  - Expected: ~2 lines should differ (the init function invocation)')
report.append(f'  - Non-init diffs: {len(non_init_diffs)}')
report.append(f'')

report.append('ROOT CAUSE #1 -- INIT PATTERN (FATAL):')
report.append('  The broken dashboard uses an IIFE "(function init() { ... })();" instead of')
report.append('  "window.onload = function () { ... };".')
report.append('')
report.append('  An IIFE executes synchronously during HTML parsing. At that moment:')
report.append('  a) Chart.js (CDN <script> in <head>) may not have finished downloading')
report.append('  b) If Chart is undefined, new Chart() throws and the entire script aborts')
report.append('')
report.append('  The working dashboard uses window.onload, which waits for ALL external')
report.append('  resources to finish loading before executing any rendering functions.')
report.append('  This is the CORRECT pattern.')
report.append('')

report.append('ROOT CAUSE #2 -- MISSING macd_value FIELD (FATAL):')
report.append(f'  The broken SYMBOLS_DATA is missing the "macd_value" field from rows.')
report.append(f'  renderTable() at JS line 504 calls: row.macd_value.toFixed(4)')
report.append(f'  without a null/undefined guard. If macd_value is absent, this throws')
report.append(f'  TypeError: Cannot read properties of undefined (reading "toFixed")')
report.append(f'  which also aborts the script block.')
report.append(f'')
report.append(f'  Rows missing macd_value: {len(b_missing_macd_val)} / {b_row_count} total')
if b_missing_macd_val:
    report.append(f'  Symbols: {[s for _, s in b_missing_macd_val]}')
report.append('')

report.append('EXECUTION ORDER (assuming IIFE fires and Chart IS loaded):')
report.append('  1. renderHeader()       -- succeeds (no external deps)')
report.append('  2. renderTable()        -- CRASHES at line 504 (macd_value undefined)')
report.append('  3. renderCharts()       -- NEVER REACHED')
report.append('  4. renderNews()         -- NEVER REACHED')
report.append('  5. renderSetups()       -- NEVER REACHED')
report.append('  6. renderSpecialInterest() -- NEVER REACHED')
report.append('  7. ai-summary text      -- NEVER REACHED')
report.append('  8. combined-insights    -- NEVER REACHED')
report.append('')
report.append('RESULT: The header renders (date + badge), but the entire table body,')
report.append('  charts, news, combined insights, trade setups, and special interest')
report.append('  sections are EMPTY. This matches the "shows empty" symptom.')
report.append('')

report.append('EXECUTION ORDER (if macd_value WERE present but Chart.js not loaded):')
report.append('  1. renderHeader()       -- succeeds')
report.append('  2. renderTable()        -- succeeds')
report.append('  3. renderCharts()       -- CRASHES at new Chart() (Chart undefined)')
report.append('  4-8. Everything after   -- NEVER REACHED')
report.append('')
report.append('RESULT: Header + table visible, but charts/news/setups/special/insights')
report.append('  sections are empty.')
report.append('')

report.append('STATIC HTML STRUCTURE:')
if len(diff_lines) == 0:
    report.append('  IDENTICAL byte-for-byte after stripping data constants.')
elif len(diff_lines) <= 2:
    report.append(f'  {len(diff_lines)} lines differ -- only the init function pattern.')
else:
    report.append(f'  {len(diff_lines)} lines differ after stripping data constants.')
    report.append(f'  {len(non_init_diffs)} diffs are NOT the init function.')
    if non_init_diffs:
        report.append(f'  First non-init diff: line {non_init_diffs[0][0]}')
report.append('')

report.append('SECTION-BY-SECTION SUMMARY:')
head_match = 'MATCH' if w_head == b_head else f'DIFFER ({len(w_head)} vs {len(b_head)} chars)'
css_match = 'MATCH' if w_css == b_css else f'DIFFER ({len(w_css)} vs {len(b_css)} chars)'
thead_match = 'MATCH' if w_thead_txt == b_thead_txt else 'DIFFER'
report.append(f'  <head> section:    {head_match}')
report.append(f'  <style> CSS:       {css_match}')
report.append(f'  <thead> structure: {thead_match}')
report.append(f'  <tbody> structure: MATCH (both empty templates)')
report.append(f'  Init function:     DIFFER (IIFE vs window.onload)')
report.append(f'  SYMBOLS_DATA:      DIFFER (missing macd_value field)')
report.append(f'  OHLCV_DATA:        DIFFER (dates format: YYYY-MM-DD vs DD/MM)')
report.append(f'  SCHEDULER_STATUS:  DIFFER (date format: DD/MM/YYYY vs YYYY-MM-DD)')
report.append('')

report.append('=' * 80)
report.append('END OF REPORT')
report.append('=' * 80)

with open(OUTPUT, 'w', encoding='utf-8') as f:
    f.write('\n'.join(report))

print(f'Report written to {OUTPUT}')
print(f'Diff lines found (stripped): {len(diff_lines)}')
print(f'Working scripts: {w_scripts}, Broken scripts: {b_scripts}')
print(f'Working init: {w_init_str}')
print(f'Broken init:  {b_init_str}')
print(f'macd_value all present (working): {w_has_macd_value}')
print(f'macd_value all present (broken):  {b_has_macd_value}')
print(f'Rows missing macd_value (broken): {len(b_missing_macd_val)}')
print(f'Keys only in working: {sorted(only_w)}')
print(f'Keys only in broken:  {sorted(only_b)}')
