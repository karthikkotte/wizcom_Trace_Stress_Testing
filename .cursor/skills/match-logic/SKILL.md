---
name: match-logic
description: >-
  Explains FINRA TRACE dealer-to-dealer Match Status (SPMA/CAMA/TSMA) for JPMS↔JPMB
  two-party matching: economics keys, eligibility, lifecycle (NEW/cancel/correct/reversal),
  Primary vs Secondary simulator, and Match_Logic stress JSONs (TEACK, SP_001_Match_New_Pair,
  gateway 573/22028 verify, Ollama qwen2.5). Use when working on match logic, TwoPartyMatchBook,
  Match Status tags 573/22027/22028, JPMS vs JPMB paired trades, or Match_Logic stress cases.
---

# Match Logic (JPMS ↔ JPMB)

## When to use

Apply this skill when:

- Designing or debugging **dealer-to-dealer Match Status** (`SPMA` / `CAMA` / `TSMA`)
- Comparing **JPMS** vs **JPMB** legs (stress JSON, FIX AE, or simulator logs)
- Changing Secondary matching in `fix-simulator` (`TwoPartyMatchBook`, `handleTwoPartyMatch`)
- Asserting tags **573**, **22027**, **22028**, or **1003** after match/unmatch

## Source of truth

| Layer | Role |
|-------|------|
| `fix-simulator` Secondary | **Executable** compare → Match Status to both gateways |
| `trace_StressTesting` `Match_Logic` JSON | Paired JPMS/JPMB NEW legs (accept path / TEACK) |
| FINRA §5.1.11 / §5.2.7 | Eligibility and MA semantics |

Implementation roots (sibling repo):

- `../fix-simulator/src/main/java/com/wizcom/fix/simulator/TwoPartyMatchBook.java`
- `../fix-simulator/src/main/java/com/wizcom/fix/simulator/WizFixApplication.java` (`handleTwoPartyMatch`)
- `../fix-simulator/src/main/java/com/wizcom/fix/simulator/DealerTradeMatchEligibility.java`
- Stress pairs: `json/.../Business_Fields/Match_Logic/Nemo/One_to_One/`

## Modes

| Mode | Config | Behavior |
|------|--------|----------|
| **Primary** | `SimulatorRole` ≠ Secondary | After EN/CR ack → MA **Matched** (`573=0`) to that session (if eligible). Cancel/reversal → **Unmatched** only if previously matched. |
| **Secondary** | `SimulatorRole=Secondary` | Park dealer reports; match when **JPMS ↔ JPMB** opposite sides share economics; one shared `22028` → **both** sessions. |

## Secondary algorithm (checklist)

Copy and track:

```
Match Progress:
- [ ] Eligible? (not C/A contra, not locked-in)
- [ ] Parse exec (452=1) + contra (452=17), sides (54), economics
- [ ] Build economics key
- [ ] takeContra (MPID swap + opposite side) or park
- [ ] On match: allocate 22028, send *MA to both, rememberPair
- [ ] On NEW: also allege (*AL) to contra gateway
```

### Economics key

```
product|security|qty|price|tradeDate|settlDate|pairKey(exec,contra)
```

Rules:

- `security` = tag **48**, uppercased
- `qty` / `price` = tags **32** / **31**, normalized with `BigDecimal.stripTrailingZeros()` (`89.00` == `89.0`)
- `pairKey` is **order-independent** (`JPMB+JPMS`)
- Match requires: same key, `mine.exec == other.contra` and `mine.contra == other.exec`, **opposite** executing sides
- Book is **1:1 FIFO** per key (not full 1:N / N:N bulk)

If no contra: log `explainUnmatched` (field diffs or “no open contra for MPID pair …”).

### Eligibility (skip MA)

Do **not** send Match Status when:

- Contra `448=C` (customer) or `448=A` (affiliate)
- Locked-in: `22013=Y` (or `1`), or NEW (`487=0`) with **1042** set

### Lifecycle (Secondary)

| Event | Effect |
|-------|--------|
| NEW match | Both `*MA` with `573=0`, shared `22028` |
| Cancel (`487=1`) | Unmatch both (`573=1`); survivor re-parked open |
| Correction (`487=2`) | Unmatch prior pair; re-compare corrected trade |
| Reversal (`487=4` / `22009`) | Drop pair; **no** Unmatched MA; contra left open |
| Force unmatch | `LastPx=888` → leave unmatched |

### `22028` prefixes (Secondary)

| Product | Matched | Unmatched |
|---------|---------|-----------|
| SP | `1………` | `121……` |
| CA | `2………` | `221……` |
| TS | `7………` | `721……` |

Primary often uses `22028=1003` when TradeID present, else a stable 10-digit id per client `571` family.

## Agent workflow

1. Identify **Primary vs Secondary** and product (`SP` / `CA` / `TS`).
2. Confirm both legs are **economic mirrors** (swapped MPIDs + opposite sides). See [examples.md](examples.md).
3. Check eligibility before expecting MA.
4. For unmatched: use `explainUnmatched` field language (`price differed`, `qty differed`, same side, etc.).
5. For stress JSON accept path: assert TEACK / `TradeStatus=T` per leg.
6. For **paired match** stress: use `SP_001_Match_New_Pair.json` (or run JPMB then JPMS) with Secondary simulator; then gateway grep + Ollama (below).
7. For case matrix and tag tables, read [reference.md](reference.md).

## Stress JSON authoring (`Match_Logic`)

- **Folder is Match Logic only** — do not put TOE/Tag60, commission, or other logics here; those live in sibling folders under `Business_Fields/` (see `.cursor/rules/business-fields-logic-folders.mdc`)
- Root: `json/WithOUT_Start_Stop_Scripts/Business_Fields/Match_Logic/Nemo/One_to_One/`
- IDs: `testcase_id` = `stars_trade_id` = filename stem (`SP_001_Match_New_JPMS` / `SP_001_Match_New_JPMB`)
- Table: `trace_trades`; `analysis_log_dir`: `logs/SP`
- Ollama defaults: `qwen2.5:14b` @ `http://127.0.0.1:11434` (local); use LAN host only if Ollama listens there
- Spec paths for LLM: **only** `.cursor/skills/match-logic/SKILL.md` + `reference.md` with `analysis_mode=match_logic` (never Tag60/commission specs)
- Shared economics (this suite): CUSIP `826802KL6`, qty `100000`, px `100`, trade date `2026-01-15`, MBS-POOL / MBS / S1
- Pair legs: JPMS `S` + contra JPMB; JPMB `B` + contra JPMS

### How to prove matched (stress)

| Layer | How |
|-------|-----|
| Accept (DB, hard gate) | Each leg `trace_status=TEACK`, TRACE_DETAILS `TradeStatus=T` (+ `FixTradeReportID` / `ControlDate` / `ControlNumber`) |
| **DB pass gate** | `verify_finra_match_audit` — MATCH_AUDIT ControlDate/ControlNumber must match TRACE_DETAILS for both legs |
| Log health | `verify_gateway_logs_clean` — no real exceptions/errors from trade receive through match |
| Timings | `extract_request_response_times` — RequestTime (Sending) + ResponseTime (Received response) per leg FixTradeReportID |
| Skill auditor (Qwen) | Last: `llm_gateway_log_summary` `analysis_mode=match_logic` |
| Preferred JSON | `SP_001_Match_New_Pair.json` |

**Prod rule (Pair):** JSON **Passed** when DB TEACK/T + MATCH_AUDIT keys match TRACE_DETAILS for both legs (hard gates). Log clean + Request/Response times + LLM auditor run after.

Prerequisite: **Secondary** FINRA simulator (`SimulatorRole=Secondary`) so both sessions can receive SPMA.

## Do not

- Expect MA for customer/affiliate or locked-in trades
- Treat a **single-leg** One_to_One JSON alone as proof of shared `22028` (TEACK only; use Pair or both legs)
- Assume bulk N:N matching — simulator book is 1:1 FIFO
- Put secrets (DB passwords, host credentials) into skill notes or new examples
- Leave stale IDs like `Nemo_Regression_001` or `SP_001_Match_New_New_*`
- Point Match_Logic JSON `ollama` / LLM specs at Tag60, commission, or other non-match docs
- Mix unrelated business logics into `Match_Logic/` — use a separate `Business_Fields/<Logic>/` folder instead

## Additional resources

- Case matrix + FIX field tables → [reference.md](reference.md)
- JPMS vs JPMB concrete diffs → [examples.md](examples.md)
