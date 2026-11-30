# Match Logic — Reference

## Case matrix

| Case | Setup | Expected |
|------|--------|----------|
| Happy path NEW+NEW | JPMS sell vs JPMB buy; same CUSIP/qty/px/dates | Both `*MA` `573=0`; shared `22028` (SP starts with `1`); each MA `1003` = that side’s TradeID |
| Decimal normalize | `89.00` vs `89.0`, `6000` vs `6000.00` | Still matches |
| Same side both gateways | Both sell (or both buy) | No match; parked |
| Price mismatch | 89 vs 90 | No match; `price differed` |
| Qty mismatch | 100 vs 200 | No match; `qty differed` |
| Security / date mismatch | Different 48 / 75 / 64 | No match; corresponding `* differed` |
| No contra open | Only one side reported | `no open contra for MPID pair JPMS/JPMB` |
| Cancel after match | Matched, then one side CX | Both Unmatched `573=1`, shared `22028` unmatched prefix (`121…` for SP); survivor re-opens |
| Correction price | Matched, CR changes `31` | Unmatch original; re-compare; often **no** rematch at new price |
| Reversal | Matched then reverse | No Unmatched MA; contra parked open |
| Customer / affiliate | Contra `448=C` or `A` | Skip MA |
| Locked-in | `22013=Y` or NEW+`1042` | Skip MA |
| Force 888 | `LastPx=888` | Left unmatched (no MA from compare path) |
| Primary CX never matched | Cancel without prior MA | Skip Unmatched MA |
| Bulk 1:N / N:N (spec) | Multiple legs same economics | Spec may share `22028`; **simulator is 1:1 FIFO**, not full bulk |

## Stress One_to_One pair (DB)

| Field | JPMS leg | JPMB leg |
|-------|----------|----------|
| Files | `SP_001_Match_New_JPMS.json` | `SP_001_Match_New_JPMB.json` |
| Paired orchestrator | `SP_001_Match_New_Pair.json` (JPMB then JPMS + SPMA/Ollama verify) | |
| `id_jpm_mpid` | JPMS | JPMB |
| `id_cpty_mpid` | JPMB | JPMS |
| `id_typ_trd_stars` | `S` (Sell) | `B` (Buy) |
| Economics | CUSIP `826802KL6`, qty `100000`, px `100`, `dt_entr_trd=2026-01-15` | same |
| Product | MBS-POOL / MBS / S1 | same |
| Accept assert | `trace_status=TEACK`, `TradeStatus=T` | same |
| Match assert | Gateway hard gates: `1011=SPMA` + `573=0` (count ≥1) and `22028=` on those lines; Qwen skill-audits DB+log evidence pack (not a substitute) | |

Path under stress repo:

`json/WithOUT_Start_Stop_Scripts/Business_Fields/Match_Logic/Nemo/One_to_One/`

Ollama for these cases: `qwen2.5:14b` @ `http://127.0.0.1:11434` (confirm with `/api/tags`); specs = `.cursor/skills/match-logic/SKILL.md` + `reference.md`.

## Economics compare inputs

| Tag | Name | Role |
|-----|------|------|
| 48 | SecurityID | Must match (uppercased) |
| 32 | LastQty | Decimal-normalized |
| 31 | LastPx | Decimal-normalized; `888` = force unmatched |
| 75 | TradeDate | Must match |
| 64 | SettlDate | Part of key (empty allowed) |
| 54 | Side | Opposite executing sides required |
| 448 / 447 / 452 | PartyID / Source / Role | Exec `452=1`, Contra `452=17` |
| 552 | NoSides | Usually 2 (cancel often 1) |

Economics key shape:

```
product|SECURITY|qty|price|tradeDate|settlDate|MPIDA+MPIDB
```

`MPIDA+MPIDB` = sorted pair (`pairKey`).

## Match Status outbound (`*MA`)

| Tag | Name | Notes |
|-----|------|------|
| 1011 | MessageEventSource | `SPMA` / `CAMA` / `TSMA` |
| 573 | MatchStatus | `0` Matched, `1` Unmatched |
| 22027 | MatchControlDate | Match event date |
| 22028 | MatchTradeID | Shared control # |
| 1003 | TradeID | Per-party control number |
| 22011 | ControlDate | Executing firm control date |
| 487 | TradeReportTransType | `3` Release on MA |
| 856 | TradeReportType | Match context |
| 571 | TradeReportID | FINRA-assigned MA id |
| 570 | PreviouslyReported | `N` |
| 797 | CopyMsgIndicator | Optional |

## Lifecycle / lookup tags

| Tag | Use |
|-----|-----|
| 487 | `0` NEW, `1` Cancel, `2` Correct, `4` Reverse |
| 571 / 572 / 1003 / 1126 | Alias lookup for cancel/correct |
| 22013 / 1042 | Locked-in → no MA |
| 115 / 116 / 128 / 129 | OBO headers (not compare keys) |

## `22028` allocation (Secondary)

| Product | Matched format | Unmatched format |
|---------|----------------|------------------|
| SP (default) | `1` + 9 digits | `121` + 7 digits |
| CA | `2` + 9 digits | `221` + 7 digits |
| TS | `7` + 9 digits | `721` + 7 digits |

## Secondary session map

| Gateway | TargetCompID | SP port / SubID | CA | TS |
|---------|--------------|-----------------|----|----|
| JPMS | JPMS | 45010 / 677C | 45011 / 677B | 45012 / 677D |
| JPMB | JPMB | 45013 / 677E | 45014 / 677F | 45015 / 6780 |

Config: `fix-simulator` `quickfixj-server-secondary.cfg` — `SimulatorRole=Secondary`, `SendMatchStatusAck=Y`.

## Key implementation files

| Path | Role |
|------|------|
| `fix-simulator/.../TwoPartyMatchBook.java` | Economics key, park/takeContra, match id, explainUnmatched |
| `fix-simulator/.../WizFixApplication.java` | `handleTwoPartyMatch`, allege, CX/CR/reversal, MA wire |
| `fix-simulator/.../DealerTradeMatchEligibility.java` | Skip MA for C/A/locked-in |
| `fix-simulator/.../MatchStatusContextStore.java` | Primary 571→context; stable `22028` |
| `fix-simulator/.../TwoPartyMatchBookTest.java` | Unit: match, same-side, price/qty, cancel lookup |
| `fix-simulator/scripts/secondary_match_unmatch_demo.py` | E2E cancel + correction |
| Stress `Match_Logic/Nemo/One_to_One/*.json` | Paired DB insert/update legs |
