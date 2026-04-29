# МосПоставка помогатор — Migration Spec v1.1.0

## Overview

Migration from prototype v1.0.0 to production-ready v1.1.0.
Key changes: security hardening, multi-regime tax calculator, pipeline module,
parallel search, robust error handling.

---

## 1. Security & Secrets

### 1.1 Secret masking
- `_mask_secret()` in `app/main.py`: shows first 4 and last 4 chars, middle replaced with `****`
- Applied to all API keys displayed on the index page

### 1.2 Password-type inputs
- All API key fields in `index.html` use `type="password"`
- No `value=` attributes on secret inputs — only `placeholder=` with masked values
- GigaChat CLIENT_ID and CLIENT_SECRET added as password fields

### 1.3 Atomic .env write
- New keys are saved to `.env` via temp file (`.env.tmp`) + atomic rename
- Fallback: direct write if rename fails (cross-device issue)
- Cleanup: `.env.tmp` removed if it survives the rename attempt
- Empty check: if all fields are empty, return 400 error

### 1.4 Bind to localhost
- `uvicorn.run()` now binds to `127.0.0.1` instead of `0.0.0.0`

### 1.5 URL validation
- `_is_allowed_url()` in `auto.py`: only allows `https://zakupki.gov.ru` and `https://lk.zakupki.gov.ru`
- Applied to download-all and attachment URL validation in `notice_fetcher.py`
- Attachments not starting with PORTAL are filtered out

---

## 2. Tax Calculator (app/services/tax_calculator.py) — NEW

### 2.1 Supported regimes
| Regime | Tax rate | Insurance | Notes |
|--------|----------|-----------|-------|
| ausn_income | 8% | 0 ₽ | Revenue limit 60M ₽ |
| ausn_dr | 20% (min 3%) | 0 ₽ | Revenue limit 60M ₽ |
| usn_income | 6% | Fixed + FOT | Insurance reduces tax |
| usn_dr | 15% (min 1%) | Fixed + FOT | Insurance reduces tax |
| osno | NDFL + NDS | Fixed + FOT | 5-bracket NDFL |
| psn | Patent cost | Fixed + FOT | 50% insurance reduction |

### 2.2 5-bracket NDFL
```python
def _ndfl(taxable):
    # 0 – 2.4M:    13%
    # 2.4M – 5M:   15%
    # 5M – 8M:     18%
    # 8M – 13M:    20%
    # 13M+:        22%
```

### 2.3 Insurance constants
- Fixed: 53,388 ₽/year (2025)
- Employee rate: 30.2% of payroll
- PSN reduction: 50% of insurance applied to patent cost

### 2.4 AUSN_REVENUE_LIMIT
- 60,000,000 ₽ — returns `{"error": ...}` if exceeded

### 2.5 Consistent total_deductions
- All regimes use `_m(tax + insurance)` for total_deductions

---

## 3. AUSN module (app/services/ausn.py) — Updated

### 3.1 Regime-specific break_even_price
Added formulas for:
- `ausn_income`: revenue = (target + expenses) / 0.92
- `ausn_dr`: max of normal (0.80) and minimum (0.97)
- `usn_income`: revenue = (target + expenses) / 0.94
- `usn_dr`: max of normal (0.85) and minimum (0.99)
- `osno`: revenue = (target + expenses) / 0.87
- `psn`: revenue = (target + expenses) / 0.94

### 3.2 auction_strategy guard
- Returns `[]` if `nmck <= 0 or break_even <= 0`

### 3.3 TenderEconomics.tax()
- Now handles all 6 regimes with correct rates

---

## 4. Notice Fetcher (app/services/notice_fetcher.py) — Updated

### 4.1 is_223 detection
- Now based on `matched_path` (the URL path that actually matched), not the full URL string
- `_probe_url()` returns 3-tuple: `(url, html, matched_path)`
- `_parse_zakupki_html()` accepts `matched_path` parameter

### 4.2 _parse_money for NMCK
- Added `_parse_money()` function to correctly parse NMCK values from 44-ФЗ HTML
- Replaces the old inline regex approach

### 4.3 Removed fetch_attachment_text
- The function `fetch_attachment_text()` has been removed
- Attachment downloading is handled directly in auto.py

### 4.4 Attachment URL validation
- Only URLs starting with `PORTAL` (`https://zakupki.gov.ru`) are included
- Prevents external/unsafe URLs from being returned

### 4.5 INN regex
- Changed from `(\d{10,12})` to `(\d{10}|\d{12})` for precise 10 or 12 digit match

---

## 5. Auto Router (app/routers/auto.py) — Updated

### 5.1 _is_allowed_url
- Validates download URLs against PORTAL whitelist
- Applied in `download_all` endpoint

### 5.2 MAX_ZIP_BYTES
- 200 MB limit on total ZIP archive size
- Checked during file-by-file download

### 5.3 security_pct None check
- `bid_security_pct` and `contract_security_pct` now default to Decimal("1") and Decimal("5") if None

### 5.4 Deadline HH:MM parsing
- `_parse_deadline_hhmm()` extracts time from deadline string

### 5.5 has_employees validation
- Accepts: `"on"`, `"true"`, `"1"`, `"yes"` as True, everything else as False

### 5.6 entity validation
- Only `"ip"` and `"ooo"` are valid; defaults to `"ip"` otherwise

### 5.7 break_even = None on failure
- If calculation fails, `break_even` is set to `None` (not 0)

### 5.8 calc_error field
- New `calc_error` field passed to template when calculation fails

### 5.9 Absolute template path
- Uses `Path(__file__).resolve().parent.parent / "templates"` instead of relative "app/templates"

---

## 6. Groq AI (app/services/groq_ai.py) — Updated

### 6.1 asyncio.Lock
- `_token_lock = asyncio.Lock()` protects API key access

### 6.2 _extract_json raises AIError
- New `AIError` exception class
- `_extract_json()` raises `AIError` instead of raw `json.JSONDecodeError`

### 6.3 heuristic_fallback public
- Renamed from `_heuristic_fallback` to `heuristic_fallback` (no underscore prefix)
- Can be called from other modules as a fallback

### 6.4 checks dict full structure
- `heuristic_fallback` now returns full `checks` structure with `None` values:
  ```python
  "checks": {
      "needs_license": None,
      "needs_registry_rf": None,
      "needs_experience": None,
      "experience_details": "",
      "needs_smp": None,
  }
  ```

### 6.5 update_keys public
- `update_keys(api_key, base_url)` function to update keys at runtime
- Called from `save_keys` endpoint after .env write

### 6.6 3 retry attempts
- Changed from 2 to 3 retry attempts

### 6.7 resp.json() in try/except
- `resp.json()` wrapped in try/except to handle malformed responses

---

## 7. Pipeline (app/routers/pipeline.py) — NEW

### 7.1 asyncio.to_thread for all DB calls
- All `db.*` function calls wrapped in `asyncio.to_thread()`

### 7.2 Status validation
- Only statuses in `db.STATUS_ORDER` are accepted

### 7.3 _ALLOWED_KEYS filter
- Only whitelisted keys are stored in the database from notice data

### 7.4 JSON parse error handling
- `json.loads(payload)` wrapped in try/except with `JSONDecodeError`

---

## 8. Search (app/services/search.py) — Updated

### 8.1 asyncio.gather for parallel search
- 44-ФЗ and 223-ФЗ searches run in parallel using `asyncio.gather()`
- Single `httpx.AsyncClient` shared between both

### 8.2 Parsing exception handling
- `_parse_search_card()` wrapped in try/except in the caller
- Individual card parse failures don't kill the entire search

---

## 9. ClearSpending (app/services/clearspending.py) — Updated

### 9.1 Single AsyncClient
- Module-level `_client` singleton with `_get_client()` lazy init
- Reused across requests instead of creating new client per call

### 9.2 Role validation
- `_VALID_ROLES = {"supplier", "customer"}` — raises `ClearSpendingError` on invalid role

### 9.3 Page-size check 50
- `_PAGE_SIZE = 50` constant used instead of hardcoded string
- `recordsPerPage: "_50"`

### 9.4 ClearSpendingError wrap for parsing
- `_parse_cards()` errors wrapped in `ClearSpendingError`

### 9.5 Year extraction via _RE_DATE
- `_RE_DATE = re.compile(r"(\d{2}\.\d{2}\.\d{4})")` used in `aggregate_contracts()`
- Year extracted from the date match instead of string slicing

---

## 10. Contractor Router (app/routers/contractor.py) — Updated

### 10.1 _VALID_ROLES
- `_VALID_ROLES = {"supplier", "customer"}` — validates role before API call

### 10.2 Broad except Exception
- Catches all exceptions (not just ClearSpendingError) to show user-friendly error

### 10.3 Absolute template path
- Uses `Path(__file__).resolve().parent.parent / "templates"`

---

## 11. Calculator Router (app/routers/calculator.py) — Updated

### 11.1 has_employees validation
- `has_employees in ("on", "true", "1", "yes")` — same as auto.py

### 11.2 Entity validation
- `entity not in ("ip", "ooo")` → defaults to `"ip"`

### 11.3 Absolute template path
- Same pattern as other routers

---

## 12. Index Template (app/templates/index.html) — Updated

### 12.1 type="password" for all GigaChat inputs
- GIGACHAT_CLIENT_ID: `type="password"`
- GIGACHAT_CLIENT_SECRET: `type="password"`
- GROQ_API_KEY: `type="password"`
- CLEARSPENDING_KEY: `type="password"`

### 12.2 No value= attributes on secret inputs
- Only `placeholder=` with masked values from `_mask_secret()`

### 12.3 Empty-check before save
- `save_keys` endpoint returns 400 if all fields are empty

---

## 13. .gitignore

```
__pycache__/
*.pyc
.env
.venv/
tender_cockpit.db
*.egg-info/
dist/
build/
.env.tmp
```

---

## 14. DB Module (app/services/db.py) — NEW

### 14.1 conn.commit() on UPDATE path
- Explicit commit after UPDATE in `upsert_notice()`

### 14.2 Parameterized CASE for STATUS_ORDER
- `list_notices()` uses parameterized `CASE WHEN ? THEN N` for status ordering

### 14.3 try/finally for all functions
- Every function that opens a connection uses `try/finally` to close it

### 14.4 Indexes on status/year
- `idx_notices_status` and `idx_notices_year` created in `init_db()`

### 14.5 Empty reg_number returns -1
- `get_notice("")` returns `-1` instead of `None`

---

## 15. Version
- APP_VERSION changed from "1.0.0" to "1.1.0"

---

## File Manifest

```
МосПоставка-помогатор/
├── .gitignore
├── MIGRATION_SPEC.md
├── start.bat
├── app/
│   ├── __init__.py
│   ├── main.py
│   ├── routers/
│   │   ├── __init__.py
│   │   ├── auto.py
│   │   ├── calculator.py
│   │   ├── contractor.py
│   │   ├── pipeline.py
│   │   ├── search.py
│   │   └── tz_analyzer.py
│   ├── services/
│   │   ├── __init__.py
│   │   ├── ausn.py
│   │   ├── cache.py
│   │   ├── clearspending.py
│   │   ├── db.py
│   │   ├── document_parser.py
│   │   ├── groq_ai.py
│   │   ├── notice_fetcher.py
│   │   ├── search.py
│   │   └── tax_calculator.py
│   ├── static/
│   └── templates/
│       ├── auto.html
│       ├── auto_ai.html
│       ├── auto_result.html
│       ├── base.html
│       ├── calculator.html
│       ├── calculator_result.html
│       ├── contractor.html
│       ├── contractor_result.html
│       ├── index.html
│       ├── pipeline.html
│       ├── pipeline_dropdown.html
│       ├── search.html
│       ├── search_result.html
│       ├── tz.html
│       └── tz_result.html
```
