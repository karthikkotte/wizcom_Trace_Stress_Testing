# TOE Change — Correction vs Rebook vs Error

Training logic for TRACE TOE change. Use **T / T-1 / T-2 / T+1** only. Do not use calendar dates.

Source: `Original_Testcases/Trace_TOE_Change.xlsx` sheet **TOE_Change** (DT-01 … DT-15). Column **I** = Expected Gateway Action. Column **J** = Status.

## Definitions

- **T** = today. **T-1** / **T-2** = prior days. **T+1** = next day.
- **TOE** = Trade Date + TOE time (`dt_entr_trd` + `tm_execution`).
- **As-Of** is the NEW As-Of flag from the case (**N** or **Y**).
  - **N** (Non As-Of): DT-01 … DT-07. Original NEW is always **T** + current time.
  - **Y** (As-Of): DT-08 … DT-15. Original NEW is always **T-1** + prior-day TOE. NEW is marked As-Of and sent to FINRA (`1015=1`).
- **System time** = gateway now. A modify whose `TradeExecutionDateTime` is **in the future** vs system time is **ERROR**, not Correction or Rebook.

Then compare **Original TOE** (ACKed NEW) vs **Modified TOE**.

## Outcomes

| Outcome | What is sent | Typical Status (col J) |
|---|---|---|
| **CORRECTION** | CORR of the original NEW with the updated TOE | `WASACK` |
| **REBOOK** | CANCEL of the original NEW, then a **NEW** with the updated TOE | `Cancel original + NEW` / `CANCACK` then `ACK` / `TEACK` |
| **ERROR** | Modify is not reported. `TradeStatus=ERROR`, inactive modify `m`. Email: TradeExecutionDateTime cannot be in the future | `ERROR` |
| **CANCEL** | Cancel copies the last **reported** (ACK / rebooked NEW) TOE details | `CANCACK` |

Rebook cancel uses the **original NEW** TOE. Rebook NEW uses the **modified** TOE.

## TOE check (before Correction / Rebook)

1. If modified TOE **> system time** → **ERROR** (DT-14 / DT-15 Modify-1). Do not send Correction or Rebook.
2. If modified TOE **<= system time** → it passed the TOE check. Then decide Correction vs Rebook from As-Of + original vs modified TOE.
3. Same-day forward TOE that is still **< system time** is Rebook, not Error (DT-03).

## Decision rules

Compare **date first**, then **clock** only on the **same date**.

**As-Of = N (original = T)** — DT-01 … DT-07

- **CORRECTION** if modified date is still **T** AND modified time is **not later** than original (same or earlier clock).
- **REBOOK** if modified date is **not T** (T-1 or T+1), **or** modified date is T and clock is **later**.
- Reason in the sheet for date change: **Non As-Of cannot change TOE** (DT-04, DT-06). Date backward + later clock is still Rebook (DT-07). Date forward is Rebook (DT-05: *Date in Future*).

**As-Of = Y (original = T-1)** — DT-08 … DT-15

- **ERROR** if modified TOE **> system time** (DT-14 / DT-15 Modify-1). A later modify with the same intended TOE after system time has caught up is **REBOOK / Reversal**.
- **REBOOK** if modified **date is later** than original (T-1 → T), **or** same date and clock is **later** than original (DT-09).
- **CORRECTION** if same date and clock is **earlier** (DT-08), **or** modified **date is earlier** (T-1 → T-2) with same or earlier clock (DT-10, DT-11).
- **DT-12** (T-1 → T-2, clock **later**): Expected Gateway Action = **regular correction**. Status = **Cancel + New**. Use Expected Gateway Action (**CORRECTION**) for the rule; Status does not match column I.

## All 15 cases (from the sheet)

| Family | Sheet TC | As-Of | Original | Modified | Expected (col I) | Status (col J) |
|---|---|---|---|---|---|---|
| DT-01 | DT-01 | N | T current | T current (price only) | Correction | WASACK |
| DT-02 | DT-02.3_Min | N | T current | T earlier minutes | Correction | WASACK |
| DT-03 | DT-03.12_Min | N | T current | T later minutes, still < system | REBOOK — Same Day + TOE in Future | Cancel original + NEW; reversal CANCACK then ACK |
| DT-04 | DT-04 | N | T current | T-1 same clock | REBOOK — Non AsOf cannot change TOE | Historic cancel (orig TOE) + NEW As-Of Y |
| DT-05 | DT-05 | N | T current | T+1 same clock | REBOOK — Date in Future | Cancel original + NEW; cancel of original may show As-Of Y |
| DT-06 | DT-06 | N | T current | T-1 earlier clock | REBOOK — Non AsOf cannot change TOE | Historic cancel + NEW As-Of Y |
| DT-07 | DT-07 | N | T current | T-1 later clock (still < system) | REBOOK — date backward and TOE later than original | Historic cancel + NEW As-Of Y |
| DT-08 | DT-08.1.0.1 | Y | T-1 prior-day TOE | T-1 earlier than NEW | Correction | WASACK |
| DT-09 | DT-09.5.1 | Y | T-1 prior-day TOE | T-1 later minutes vs NEW | Re-Booked (time in future vs New) | Cancel + NEW (CAHX then CAEN) |
| DT-10 | DT-10.1.0 | Y | T-1 | T-2 same clock | Regular Correction | WASACK |
| DT-11 | DT-11.3.0_Min | Y | T-1 | T-2 earlier minutes | Passed TOE check; sent As-Of | WASACK |
| DT-12 | DT-12.3.0_Min | Y | T-1 | T-2 later 1 minute | Regular correction | Cancel + New |
| DT-13 | DT-13.2.0 | Y | T-1 | T same clock, whole TOE < system | Re-Booked (TOE > New TOE) | Cancel + New then TEACK (As-Of blank) |
| DT-14 | DT-14.1 | Y | T-1 | T, clock **> system** then retry **< system** | Modify-1 ERROR; Modify-2 Reversal | ERROR then CANCACK + TEACK |
| DT-15 | DT-15.1 | Y | T-1 | T, clock **> system** then retry **< system** | Modify-1 ERROR; Modify-2 Reversal | ERROR then CANCACK + TEACK |

Sheet group titles:

| Family | Sheet title |
|---|---|
| DT-01 | No Change in Date \| No Change in TOE |
| DT-02 | No Change in Date \| Change in TOE — Backwards |
| DT-03 | No Change in Date \| Change in TOE — Forwards But Less than Current Time |
| DT-04 | Change in Date — Backwards \| No Change in TOE |
| DT-05 | Change in Date — Forwards \| No Change in TOE |
| DT-06 | Change in Date — Backwards \| Change in TOE — Backwards |
| DT-07 | Change in Date — Backwards \| Change in TOE — Forwards But less than System Time |
| DT-08 | As-of \| No Change in Date \| Change in TOE — Backwards |
| DT-09 | As-of \| No Change in Date \| Change in TOE — Forwards |
| DT-10 | As-of \| Change in Date — Backwards \| No Change in TOE |
| DT-11 | As-of \| Change in Date — Backwards \| Change in Time Backwards |
| DT-12 | As-of \| Change in Date — Backwards \| Change in TOE — Forwards |
| DT-13 | As-of \| Change in Date — Forwards \| No Change in TOE |
| DT-14 | As-of \| Change in Date — Forwards \| Change in TOE — Backwards |
| DT-15 | As-of \| Change in Date — Forwards \| Change in TOE — Forwards |

## How to decide (for a model)

Given: As-Of (N or Y), Original TOE, Modified TOE, and whether Modified TOE is after system time.

Output: ERROR, CORRECTION, or REBOOK, and what is sent.

1. Read As-Of from the case (N or Y). Non As-Of NEW is **T**. As-Of NEW is **T-1**.
2. If Modified TOE **> system time** → **ERROR**. Stop. A later version with the same TOE after system time has passed → treat as step 4 (Rebook / Reversal).
3. If As-Of = **N**:
   - If Modified date is **T** AND Modified time **<=** Original time → **CORRECTION** (DT-01, DT-02)
   - Else → **REBOOK** (DT-03 later on T; DT-04 / DT-06 / DT-07 to T-1; DT-05 to T+1)
4. If As-Of = **Y**:
   - If Modified **date >** Original date → **REBOOK** (DT-13, DT-14 Modify-2, DT-15 Modify-2: T-1 → T)
   - Else if same date AND Modified time **>** Original time → **REBOOK** (DT-09)
   - Else → **CORRECTION** (DT-08 same day earlier; DT-10 / DT-11 / DT-12 date earlier)

## Sheet notes that are not the Correction/Rebook rule

- **NEW** is always Send NEW → ACK. As-Of N: As-OF Blank, `1015=0` or blank. As-Of Y: As-OF Y, `1015=1`.
- **CANCEL** after a reported modify copies the last reported TOE (modify or rebooked NEW), not a new TOE of its own.
- After Non As-Of rebook to T-1, rebooked NEW is As-Of **Y**. After As-Of rebook T-1 → T, rebooked NEW is As-OF **Blank**.
- DT-05 procedure: advance the calendar (GOTO TOMORROW) and treat the original NEW as yesterday before the T+1 modify.
- DT-14 / DT-15: sleep, then Modify-2 / Cancel with `dt_entr_trd` and `tm_execution` of the version that passed. Cancel uses Reversal NEW details.
- Tag 60 is `FixTransactTime`. As-Of in the log is FIX **1015**. Report id is **571** / FixTradeReportID.

When scoring a Python run, compare DB Status (Blank / N → Non As-Of; Y / A / 1 → As-Of) with FIX tag 1015 (0 or blank ≈ Non As-Of; 1 ≈ As-Of).

## Flowchart

```mermaid
flowchart TD
  Start[ACKed NEW then TOE change] --> Fut{Modified TOE after system time?}
  Fut -->|Yes| Err["ERROR\nDT-14 / DT-15 Modify-1"]
  Fut -->|No| AO{As-Of N or Y?}

  AO -->|N: original T| NDate{Modified still T?}
  NDate -->|No| NOff["REBOOK\nDT-04 T to T-1 same clock\nDT-05 T to T+1 same clock\nDT-06 T to T-1 earlier\nDT-07 T to T-1 later"]
  NDate -->|Yes| NTime{Modified clock later?}
  NTime -->|Yes| DT03["REBOOK\nDT-03 T later minutes still less than system"]
  NTime -->|No| NSame["CORRECTION\nDT-01 T same TOE\nDT-02 T earlier"]

  AO -->|Y: original T-1| YDate{Modified date later than Original?}
  YDate -->|Yes| YFwd["REBOOK / Reversal\nDT-13 T-1 to T same clock\nDT-14 / DT-15 Modify-2 after ERROR"]
  YDate -->|No| YSame{Same date and later clock?}
  YSame -->|Yes| DT09["REBOOK\nDT-09 T-1 later vs NEW"]
  YSame -->|No| YCorr["CORRECTION\nDT-08 T-1 earlier\nDT-10 T-1 to T-2 same clock\nDT-11 T-1 to T-2 earlier\nDT-12 T-1 to T-2 later clock"]
```
