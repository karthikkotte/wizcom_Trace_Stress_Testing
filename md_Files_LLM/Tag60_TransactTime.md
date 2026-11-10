# FIX Tag 60 — TransactTime (Execution Time)

Reference derived from FINRA TRACE Native FIX specifications:

| Product | Specification | Version |
|---------|---------------|---------|
| **CA** (Corporates & Agencies) | `FIX_Specification_for_Corps_Agcys_v2.1` | v2.1 |
| **SP** (Securitized Products) | `FIX_Specification_for_Securitized_Products_v2.1a_Native_FIX.pdf` | v2.1a |
| **TS** (Treasuries) | `FIX_Specification_for_Treasuries_v2.1` | v2.1 |

---

## 1. Summary

| Attribute | Value |
|-----------|-------|
| **FIX tag** | 60 |
| **Name** | `TransactTime` |
| **Business meaning** | **Execution Time** — when the trade was executed |
| **Required** | Yes on inbound Trade Capture Reports (TCR), cancels, corrections, and reversals |
| **Timezone** | UTC (GMT) |
| **Data type** | `UTCTimestamp` |

> **Historical note:** Tag **22007** (Execution Time) was removed from all three product specs (CA v1.4, SP v1.8, TS v1.4). Tag **60** is now the sole field for Execution Time.

---

## 2. Format by Product

### 2.1 Corporates & Agencies (CA) and Securitized Products (SP)

| Item | Specification |
|------|---------------|
| **Format** | `YYYYMMDD-HH:MM:SS` |
| **Fractional seconds** | Not used — spec §4.6 NOTE 2: *"FIX allows milliseconds as well, but that is not used in the solution."* |
| **Section** | §4.6.1 TransactTime; §5.1.x message tables |

**Example:** `20260611-14:32:05`

### 2.2 Treasuries (TS)

| Item | Specification |
|------|---------------|
| **Format** | `YYYYMMDD-HH:MM:SS.ssssss.mmm` |
| **Fractional seconds** | Microseconds (6 digits) **and** milliseconds (3 digits) after the second |
| **Section** | §4.6.1 TransactTime; §5.2.x message tables |
| **v2.0 change** | Microsecond format introduced (Dec 2025); retained in v2.1 |

**Example:** `20260611-14:32:05.123456.789`

> **Implementation note:** TS is the only product that requires sub-second precision on inbound TCR messages. CA and SP adapters must **not** send fractional seconds even though standard FIX UTCTimestamp allows them.

### 2.3 Comparison Table

| Product | Inbound TCR format | Milliseconds / microseconds |
|---------|-------------------|----------------------------|
| CA | `YYYYMMDD-HH:MM:SS` | No |
| SP | `YYYYMMDD-HH:MM:SS` | No |
| TS | `YYYYMMDD-HH:MM:SS.ssssss.mmm` | Yes (required format) |

---

## 3. Semantic Definition (§4.6.1 — all products)

`TransactTime` (60) is a standard FIX tag set to the time the transaction contained in the message occurred.

On **Trade Entry**, **Trade Cancel**, **Trade Correction**, and **Trade Reversal** messages, `TransactTime` **must** be used to indicate the **Execution Time** of the trade.

```
Trade Entry      → Tag 60 = time the trade was executed
Trade Cancel     → Tag 60 = Execution Time from the original trade report
Trade Correction → Tag 60 = original or amended Execution Time (see §4)
Trade Reversal   → Tag 60 = Execution Time from the original trade report
```

---

## 4. Message-Level Usage

### 4.1 Inbound — Trade Capture Report / New Trade (§5.1.1 CA, §5.1.1 SP, §5.2.1 TS)

| Tag | Req'd | Definition |
|-----|-------|------------|
| 60 `TransactTime` | Y | Time the transaction represented by this Trade Capture Report occurred, i.e. **Execution Time** (UTC/GMT). |

| Product | Format |
|---------|--------|
| CA / SP | `YYYYMMDD-HH:MM:SS` |
| TS | `YYYYMMDD-HH:MM:SS.ssssss.mmm` |

### 4.1a Database `tm_execution` (ET) → outbound Tag 60 (UTC)

Stress tests in `json/Business_Fields/tm_Execution` store **Execution Time in Eastern Time** (`America/New_York`) in column `tm_execution` (time-only in UPDATE, e.g. `14:30:45.123`). Trade date comes from `dt_entr_trd` (e.g. `20260415`).

The gateway **converts ET → UTC** before populating FIX Tag 60 on the outbound wire. Validators must compare against **UTC**, not the raw ET value.

| Step | Value | Example (CA_T60_002) |
|------|-------|----------------------|
| DB `tm_execution` (ET) | `HH:MM:SS[.frac]` on trade date | `20260415` + `14:30:45.123` ET |
| Outbound Tag 60 (UTC) | Product format in §2 | `20260415-18:30:45` (EDT = UTC−4) |

Python `verify_fix_tags` and LLM `llm_validate_transacttime` use `tag60_transacttime_verify.compute_tag60_utc_from_et()` for the expected wire value. CA/SP wire may omit fractional seconds even when `tm_execution` has milliseconds.

### 4.2 Inbound — Trade Cancel (§5.1.2)

| Tag | Req'd | Definition |
|-----|-------|------------|
| 60 `TransactTime` | Y | **Execution Time submitted on original trade report** (UTC/GMT). |

`TrdCapRptSideGrp/NoSides` (552) is always **1** on cancels.

### 4.3 Inbound — Trade Reversal (§5.1.3)

| Tag | Req'd | Definition |
|-----|-------|------------|
| 60 `TransactTime` | Y | **Execution Time submitted on original trade report** (UTC/GMT). |

### 4.4 Inbound — Trade Correction (§5.1.4)

| Tag | Req'd | Definition |
|-----|-------|------------|
| 60 `TransactTime` | Y | **Execution Time.** Original value or amended value. |

**Amendment rule (CA, SP, TS):**

> May only be amended to an **earlier** time than what was originally submitted.

| Product | Format on correction |
|---------|---------------------|
| CA / SP | `YYYYMMDD-HH:MM:SS` |
| TS | `YYYYMMDD-HH:MM:SS.ssssss.mmm` |

### 4.5 Outbound — Acknowledgements (CAEN / SPEN / TSEN)

FINRA echoes the submitter's Execution Time from the inbound message:

| Tag | Definition |
|-----|------------|
| 60 `TransactTime` | `TransactTime` (**Execution Time**) from inbound TCR (UTC/GMT). |

| Product | Format echoed |
|---------|---------------|
| CA / SP | `YYYYMMDD-HH:MM:SS` |
| TS | `YYYYMMDD-HH:MM:SS.ssssss.mmm` |

### 4.6 Outbound — Match Status (CAMA / SPMA / TSMA) — v2.0+

Match / Unmatched status confirmations (introduced v2.0, Dec 2025) include:

| Tag | Definition |
|-----|------------|
| 75 `TradeDate` | TradeDate from matched / unmatched status trade reports |
| 60 `TransactTime` | FINRA system-generated timestamp (UTC/GMT) |

| Product | FINRA-generated `TransactTime` format on match messages |
|---------|--------------------------------------------------------|
| CA / SP | `YYYYMMDD-HH:MM:SS` |
| TS | `YYYYMMDD-HH:MM:SS.ssssss` |

> Customer, Affiliate, and Locked-in trades do **not** generate match status confirmations.

---

## 5. Related Timestamp Tags

Do not confuse Tag 60 with these related fields:

| Tag | Name | Purpose | Format |
|-----|------|---------|--------|
| **52** | `SendingTime` | Header — time of message transmission | `UTCTimestamp` (CA/SP: no fractional sec; TS: per §4.6) |
| **75** | `TradeDate` | **Execution Date** in Eastern Time zone (not UTC) | `YYYYMMDD` (`LocalMktDate`) |
| **22009** | `PreparationTime` | Optional — time submitter prepared the transaction for submission | `HH:MM:SS` (`UTCTimeOnly`, UTC) |
| **22011** | `ControlDate` | FINRA-assigned date when trade was accepted | `YYYYMMDD` |
| ~~**22007**~~ | ~~Execution Time~~ | **Removed** — use Tag 60 instead | — |

### Execution Time vs Trade Report Time

Reject reason **138** — `EXECUTION TIME GREATER THAN TRADE REPORT TIME`:

Execution Time (Tag 60) must not be **after** the trade report submission time. Tag **22009** `PreparationTime` (optional) records when the submitter prepared the report; FINRA validates that Execution Time is not in the future relative to report acceptance.

---

## 6. Validation and Reject Codes

| Code (751) | Text (58) | Relevance to Tag 60 |
|------------|-----------|---------------------|
| **138** | EXECUTION TIME GREATER THAN TRADE REPORT TIME | Execution Time (60) is after allowed report time |
| **178** | INVALID EXECUTION TIME | Execution Time value or format is invalid |

> TS v2.0 also updated reject reason codes in §6.2 / §6.3 in conjunction with the microsecond `TransactTime` format change.

---

## 7. Spec Revision History (Tag 60)

| Version | Product | Change |
|---------|---------|--------|
| v1.4 (CA), v1.8 (SP), v1.4 (TS) | All | Removed Tag **22007**; Tag **60** is Execution Time |
| v2.0 (Dec 2025) | TS | Modified Tag 60 timestamp format to `YYYYMMDD-HH:MM:SS.ssssss.mmm` |
| v2.0 (Dec 2025) | CA, SP, TS | Introduced match status out messages (CAMA / SPMA / TSMA) containing Tag 60 |
| v2.1 / v2.1a | All | No further Tag 60 format changes (v2.1: AllocQty only; SP v2.1a: Factor whitespace) |

---

## 8. Implementation Guidance

### 8.1 Adapter / Gateway

1. **Populate Tag 60** with the trade's actual execution timestamp in **UTC**.
2. **Product-specific formatting:**
   - CA / SP: truncate to second precision — `YYYYMMDD-HH:MM:SS`.
   - TS: emit full microsecond + millisecond suffix — `YYYYMMDD-HH:MM:SS.ssssss.mmm`.
3. **Corrections:** only allow Execution Time amendments to an **earlier** value.
4. **Cancels / Reversals:** carry forward Execution Time from the original submission unchanged.
5. **Do not** populate removed Tag 22007.

### 8.2 Parsing Inbound FINRA Messages

| Message type | Tag 60 source |
|--------------|---------------|
| CAEN / SPEN / TSEN | Echo of submitter's Execution Time |
| CAMA / SPMA / TSMA | FINRA system-generated timestamp (not submitter Execution Time) |
| CAHX / SPHX / TSHX (reject) | May contain inbound values for reference |

### 8.3 QuickFIX / FIX Engine

- Map Tag 60 to FIX field `TransactTime` in QuickFIX/J message dictionaries.
- Store parsed value with sufficient precision for TS: `datetime2(7)` or equivalent.
- `fix_eng_messages` / session logs: preserve raw string for format verification during TS microsecond rollout.

### 8.4 Project Data Model Mapping

| Layer | Suggested column / field | Notes |
|-------|--------------------------|-------|
| `trace_trades` / `trace_trades_athena` | `trade_execution_datetime`, `tm_execution` | Business execution time from source system |
| FIX outbound builder | Tag 60 | Format per product (CA/SP vs TS) |
| `TRACE_DETAILS` | `FixTransactTime` | Parsed Tag 60 from FIX message |
| Match events (v2.1 design) | `FixTransactTime` | FINRA timestamp on CAMA/SPMA/TSMA |

---

## 9. Examples

### CA / SP — New Trade TCR (inbound)

```
60=20260611-14:32:05
```

### TS — New Trade TCR (inbound)

```
60=20260611-14:32:05.123456.789
```

### Trade Correction — amended Execution Time (earlier only)

```
# Original
60=20260611-15:00:00

# Valid correction (earlier)
60=20260611-14:45:00

# Invalid correction (later) → reject 138 or 178
60=20260611-15:30:00
```

---

## 10. Source Sections

| Topic | CA v2.1 | SP v2.1a | TS v2.1 |
|-------|---------|----------|---------|
| Data types / §4.6 | §4.6 | §4.6 | §4.6 |
| TransactTime definition | §4.6.1 | §4.6.1 | §4.6.1 |
| New trade TCR | §5.1.1 | §5.1.1 | §5.2.1 |
| Trade cancel | §5.1.2 | §5.1.2 | §5.2.2 |
| Trade reversal | §5.1.3 | §5.1.3 | §5.2.3 |
| Trade correction | §5.1.4 | §5.1.4 | §5.2.4 |
| Acknowledgement (out) | §5.1.6 CAEN | §5.1.6 SPEN | §5.2.6 TSEN |
| Match status (out) | §5.1.11 CAMA | §5.1.11 SPMA | §5.2.7 TSMA |
| Reject codes | §6.2 / §6.3 | §6.2 / §6.3 | §6.2 / §6.3 |

---

*Generated for TRACE stress-testing and Native FIX v2.1 migration. Spec PDFs: `docs/Specs/`. LLM-generated docs: `md_Files_LLM/`.*
