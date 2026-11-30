# Match Logic — JPMS vs JPMB Examples

Legs must be **economic mirrors**: swap MPIDs, opposite sides, same security/qty/price/dates.

## 1. Complementary NEW (must match)

### JPMS (GW-1 — sell)

| Field | Value |
|-------|--------|
| Session | TargetCompID `JPMS`, SP port `45010`, SubID `677C` |
| Executing | `448=JPMS` `452=1` side `54=2` (Sell) |
| Contra | `448=JPMB` `452=17` side `54=1` (Buy) |
| Economics | e.g. `48=01F0504A1`, `32=6000`, `31=89`, same `75` / `64` |

### JPMB (GW-2 — buy)

| Field | Value |
|-------|--------|
| Session | TargetCompID `JPMB`, SP port `45013`, SubID `677E` |
| Executing | `448=JPMB` `452=1` side `54=1` (Buy) |
| Contra | `448=JPMS` `452=17` side `54=2` (Sell) |
| Economics | **Same** `48` / `32` / `31` / `75` / `64` |

**Expected (Secondary):**

1. Allege to contra (`SPAL` / `CAAL` / `TSAL`)
2. Both `SPMA` with `573=0`
3. Shared `22028` (SP matched prefix `1…`)
4. Each MA `1003` = that party’s TradeID

---

## 2. Stress JSON mirror (One_to_One)

From `Match_Logic/Nemo/One_to_One/`:

| | JPMS file | JPMB file |
|--|-----------|-----------|
| Case id | `SP_001_Match_New_JPMS` | `SP_001_Match_New_JPMB` |
| UPDATE focus | `id_jpm_mpid='JPMS'`, `id_cpty_mpid='JPMB'`, `id_typ_trd_stars='S'` | `id_jpm_mpid='JPMB'`, `id_cpty_mpid='JPMS'`, `id_typ_trd_stars='B'` |
| Product | `MBS-POOL` / `MBS` / `S1` | same |
| Economics | CUSIP `826802KL6`, qty `100000`, px `100`, date `2026-01-15` | **same** |
| Assert | `TEACK`, `TradeStatus=T` | same |
| Matched run | Prefer `SP_001_Match_New_Pair.json` (both legs + SPMA grep + Ollama) | — |

Diff pattern (conceptual):

```text
JPMS:  id_jpm_mpid=JPMS  id_cpty_mpid=JPMB  id_typ_trd_stars=S
JPMB:  id_jpm_mpid=JPMB  id_cpty_mpid=JPMS  id_typ_trd_stars=B
```

These cases prove each leg **accepts**; shared Match Status requires Secondary `TwoPartyMatchBook` (or `secondary_match_unmatch_demo.py`).

---

## 3. Unmatched: price differs

| | JPMS | JPMB |
|--|------|------|
| Qty / CUSIP / dates | same | same |
| `31` LastPx | `89` | `90` |
| Sides | Sell vs Buy (OK) | — |

**Expected:** park both (or second parks after first); `explainUnmatched` → `price differed (mine=89 other=90)`; no `573=0` MA.

---

## 4. Unmatched: same side

Both gateways report executing **Sell** (`54=2`) with swapped MPIDs.

**Expected:** no match; diff notes `side same (both 2; need opposite)`.

---

## 5. Cancel asymmetry

1. Match as in §1.
2. JPMS sends Cancel (`487=1`) referencing prior trade aliases (`571` / `572` / `1003`).

**Expected:**

- Both get Unmatched MA (`573=1`), shared unmatched `22028` (SP: `121…`)
- **JPMB** trade re-parked open; JPMS forgotten
- Rematch needs a **new** JPMS report with matching economics

---

## 6. Correction after match

1. Match as in §1.
2. JPMB Correct (`487=2`) changes `31` (e.g. `89` → `91`).

**Expected:**

- Unmatch original pair
- Corrected trade re-compared; usually **no** rematch at new price while JPMS still at `89`
- SPCR / product correct path to both as implemented

---

## 7. Decimal equivalence (still matches)

| Tag | JPMS | JPMB |
|-----|------|------|
| 32 | `6000` | `6000.00` |
| 31 | `89.00` | `89.0` |

**Expected:** match — stripTrailingZeros normalizes both into the same economics key.

---

## 8. Ineligible: customer contra

Contra party `448=C` (or `A`).

**Expected:** `DealerTradeMatchEligibility` skips MA; trade may ack but no SPMA from match path.

---

## Quick debug checklist

```
- [ ] Same product (SP/CA/TS)
- [ ] MPIDs swapped (exec ↔ contra)
- [ ] Opposite executing sides
- [ ] 48/32/31/75/64 equal after normalize
- [ ] Eligible (not C/A, not locked-in, not LastPx=888)
- [ ] Secondary role + both sessions logged on
- [ ] Check simulator log for explainUnmatched / allocateMatchId
```
