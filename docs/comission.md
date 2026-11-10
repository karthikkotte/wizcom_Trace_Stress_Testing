# TRACE Commission & NoRemunerationIndicator Reporting Technical Specification

This document outlines the technical requirements for reporting
**commissions** and the **No Remuneration Indicator** in TRACE across:

-   **Corporates & Agencies (CA)**
-   **Securitized Products (SP)**
-   **Treasury Securities (TS)**

It is designed for **AI agents and automated validation systems** to
generate unit tests and validate trade reporting logic.

------------------------------------------------------------------------

# 1. Field Metadata and Constraints

  --------------------------------------------------------------------------------------
  Tag            Field Name                Data Type      Format         Valid Values /
                                                                         Constraints
  -------------- ------------------------- -------------- -------------- ---------------
  **12**         Commission                Price          `nnnnnn.nn`    Flat dollar
                                                                         amount.
                                                                         Required if Tag
                                                                         528 = "A".
                                                                         Cannot be
                                                                         negative.

  **13**         CommType                  Char           `3`            **3
                                                                         (Absolute)** is
                                                                         the only valid
                                                                         value.
                                                                         Mandatory if
                                                                         Tag 12 is
                                                                         populated.

  **528**        OrderCapacity             Char           `A`, `P`       **A (Agency)**
                                                                         allows
                                                                         commission; **P
                                                                         (Principal)**
                                                                         prohibits it.

  **22034**      NoRemunerationIndicator   Char           `N`, Blank     **N** = no
                                                                         remuneration
                                                                         reported (see
                                                                         **§2.9** for
                                                                         Treasury
                                                                         semantics:
                                                                         mark-up /
                                                                         mark-down /
                                                                         commission in
                                                                         price). **Blank
                                                                         / omitted** =
                                                                         remuneration
                                                                         **is** included.
                                                                         Must be **Blank
                                                                         if Tag 12 is
                                                                         present** (§2.2).

  **54**         Side                      Char           `1`, `2`       Determines if
                                                                         Tag 12 is Buyer
                                                                         (1) or Seller
                                                                         (2) commission.

  **22013**      LockedInIndicator         Char           `Y`, Blank     Required when
                                                                         reporting both
                                                                         buyer and
                                                                         seller
                                                                         commissions in
                                                                         one report.
  --------------------------------------------------------------------------------------

------------------------------------------------------------------------

# 2. Business Logic and Validation Rules

## 2.1 Capacity Dependency

Commissions are strictly allowed only for **Agency trades**.

  Capacity            Commission Allowed   NoRemunerationIndicator Value
  ------------------- -------------------- ---------------------------------
  **Agency (A)**      YES                  BLANK
  **Agency (A)**      NO                   Y
  **Principal (P)**   NO                   Y

### Violations

If commission is reported for **Principal trades**, the trade will be
rejected.

Example reject codes:

-   **051**
-   **095**
-   **4026**
-   **4040**

------------------------------------------------------------------------

# 2.2 Commission vs NoRemunerationIndicator (Mutual Exclusivity)

Commission and NoRemunerationIndicator cannot be reported together.

  Scenario                             Result
  ------------------------------------ ----------------
  Tag 12 present AND Tag 22034 = N     **Reject 203**
  Tag 12 present AND Tag 22034 blank   Accept
  Tag 12 blank AND Tag 22034 = N       Accept

Reject code:

**203 --- Invalid No Remuneration -- Commission not allowed**

------------------------------------------------------------------------

# 2.3 Commission Reporting Perspective

For normal trades:

You may only report **commission for the side you represent**.

  Side    Commission Meaning
  ------- --------------------
  **1**   Buyer commission
  **2**   Seller commission

------------------------------------------------------------------------

# 2.4 Locked-In Trade Exception

A trade may report **both buyer and seller commissions in a single
report** only when:

LockedInIndicator (Tag 22013) = Y

Additional rules:

-   Locked-in trades must be reported from **Seller perspective
    (Side=2)**.
-   Both commissions must be absolute values.

------------------------------------------------------------------------

# 2.5 Market Restrictions

**Classifying Primary vs Secondary (authoritative)**

Determine market tier **only** from **TradingMarketIndicator** (for CA this is
typically FIX **Tag 22016**; feeds may expose the same meaning as
**`market_type`**):

| TradingMarketIndicator | Market tier   |
| ---------------------- | ------------- |
| **P** or **P1**        | **Primary**   |
| **S** or **S1**        | **Secondary** |

**Do not** infer primary market from unrelated naming such as stars trade ids or
testcase labels ending in **`Prim`**, free-text descriptions, or other informal
tags. Those strings **do not** define primary vs secondary unless they reflect the
actual **TradingMarketIndicator** value (**P**, **P1**, **S**, or **S1**).

The **NoRemunerationIndicator (N)** is prohibited in **Primary Market
trades** (i.e. when TradingMarketIndicator is **P** or **P1**, per the table).

**Product applicability — `market_type` and CA/SP market fields**

-   **CA (Corporates & Agencies):** Use Tag **22016** / **TradingMarketIndicator**
    (and/or **`market_type`** when it mirrors that field): **P** or **P1** =
    primary; **S** or **S1** = secondary.
-   **SP (Securitized Products):** Primary vs secondary for ABS follows SP
    indicators (e.g. Tag **22002** = `P` for primary per SP rules); where
    **TradingMarketIndicator** is present with **P**, **P1**, **S**, or **S1**,
    apply the same primary/secondary mapping as in the table above.
-   **TS (Treasury):** **There is no `market_type`.** Do **not** require,
    populate, or validate TS trades against **`market_type`** or CA/SP
    primary-market tags. **§2.5 primary-market / N rules apply only to CA and
    SP**, not to TS.

  Market   TradingMarketIndicator (typical tag / note)
  -------- --------------------------------------------------
  CA       Tag **22016**: **P** or **P1** = primary; **S** or **S1** = secondary
  SP ABS   Tag **22002** (and related SP tags) per SP rules; **TradingMarketIndicator** **P** / **P1** / **S** / **S1** when present
  TS       *(no `market_type`; not used for §2.5)*

### Behavior

  Scenario                                                          Result
  ----------------------------------------------------------------- ---------------------
  Primary (TradingMarketIndicator **P** or **P1**) + **N**          Reject 202
  Primary (TradingMarketIndicator **P** or **P1**) + Commission     Allowed (if Agency)

Reject code:

**202 --- Invalid No Remuneration — not allowed on primary market (TradingMarketIndicator P or P1)**

------------------------------------------------------------------------

# 2.6 Counterparty Restrictions

The **NoRemunerationIndicator (N)** is only valid when the counterparty
is:

-   **Customer (C)**
-   **Affiliate (A)**

This applies to **all** product lines, including **Treasury (TS)** — see
**§2.9** for TS-specific definitions of **N** vs omission.

### Not allowed for:

-   **Inter-dealer trades**

Reject code:

**201 --- Invalid No Remuneration -- Customer/Affiliate only**

------------------------------------------------------------------------

# 2.7 Commission Value Validation

Commission must satisfy:

-   Non-negative value
-   Numeric format
-   Must not exceed total price

Reject codes:

  Condition                  Reject
  -------------------------- -----------
  Negative commission        009
  Invalid format             009
  Commission exceeds price   156 / 157

------------------------------------------------------------------------

## 2.8 Treasury (TS) — Buyer’s / Seller’s Commission (Dollars)

**Scope:** When the security / product context is **Treasury** and the
reported **Security Type (or product line) is TS**, the following rule
applies in addition to the general commission rules above.

**Not applicable on TS:** **`market_type`** — TS has no `market_type`; ignore
it in trade context and do not apply §2.5 primary-market checks that depend on
CA/SP market fields (see §2.5).

**Field meaning (TRACE / FIX alignment):**

-   **Buyer’s Commission** and **Seller’s Commission** are expressed **in
    dollars** (flat currency amounts for the represented side), not as
    percentage-of-par unless the control specification for your feed
    explicitly maps otherwise. For LLM validation, treat TS commission
    fields as **absolute dollar amounts**.

**Requirement (Agency capacity):**

-   When **OrderCapacity = Agency (`A`)** and **commission has been charged**
    (i.e. a non-zero commission applies to that side, or the business event
    is an agency commission trade), then the corresponding **Buyer’s and/or
    Seller’s Commission (in dollars)** for that side **must be populated**
    (Tag **12** for the reported side, with Tag **13** = **3** Absolute, per
    §1).

**When commission is not charged** (waived / zero-commission agency path),
commission fields may be blank/zero per your existing **Agency + NO
commission** matrix (e.g. NoRemunerationIndicator rules in §2.1–§2.2).

**Format (mandatory for populated dollar commissions):**

-   Pattern: **`nnnnnn.nn`** — up to six digits before the decimal and
    exactly two fractional digits (e.g. `10000.00`, `0.00`).
-   Values must be **non-negative** (see §2.7 / reject **009**).

**LLM validation checklist (TS):**

1.  If `Security Type` / product is **TS** (Treasury) **and** capacity is
    **Agency (A)** **and** the scenario implies **commission charged** →
    expect populated buyer and/or seller commission in **`nnnnnn.nn`**
    dollar form with Tag 13 = 3 when Tag 12 is present.
2.  If capacity is **Principal (P)** → commission must not be charged (§2.1).
3.  Reject commission / NoRem conflicts per §2.2 (e.g. **203**).
4.  **NoRemunerationIndicator (Tag 22034):** For TS, apply **§2.9**
    (meaning of **N** vs omission; Customer/Affiliate only; not inter-dealer).

------------------------------------------------------------------------

## 2.9 Treasury (TS) — NoRemunerationIndicator (Tag 22034)

**Scope:** **Treasury (TS)** trades use Tag **22034** (NoRemunerationIndicator)
to state whether **compensation in the form of mark-up, mark-down, or
commission** is reflected **in the price** (conceptually: whether remuneration
is included in how the price is presented).

**Valid values and meaning (Treasury):**

-   **`N`:** The transaction **does not** include remuneration — no mark-up,
    mark-down, or commission in the sense controlled by this indicator.
-   **Omission of Tag 22034** (field not sent / blank per feed rules): The
    transaction **does** include remuneration (a mark-up, mark-down, or
    commission is present in scope of this field).

**Party restrictions (Treasury — same as general TRACE rules):**

-   Use / entry of **22034** is **only supported** when the contra party is
    **Customer (`C`)** or **Affiliate (`A`)**.
-   **Not allowed** on **inter-dealer** trades (reject **201** per §2.6).

**Interaction with commission tags:**

-   Mutual exclusivity and conflict rules with Tag **12** (commission) remain
    as in **§2.2** (e.g. **203** if Tag 12 is populated together with
    **22034 = N** where that combination is invalid for your message profile).

**LLM / validator notes (TS):**

-   Do **not** use **`market_type`** or §2.5 primary-market logic to infer
    NoRem validity for TS.
-   Validate **contra capacity / party** (`C` / `A` vs dealer) before accepting
    **22034 = N**.
-   Treat **omitted 22034** as “remuneration included” for interpretation of
    price vs explicit **N** path.

------------------------------------------------------------------------

# 3. Testing Matrix for AI Agents

  -----------------------------------------------------------------------------------------------------------
  Case ID     Trade    Capacity   Tag 12   Tag 13   Tag      Expected Result        Logic Verified
              Side                                  22034                           
  ----------- -------- ---------- -------- -------- -------- ---------------------- -------------------------
  **Comission_TC_01**   1        A          150.00   3        Blank    Accept                 Standard Agency Buy
                                                             (CAEN/SPEN/TSEN)      				 commission

  **Comission_TC_02**   2        A          150.00   3        Blank    Accept                 Standard Agency Sell
                                                             (CAEN/SPEN/TSEN)       			commission

  **Comission_TC_03**   1        A          Blank    Blank    N        Accept                 Commission waived
                                                             (Customer/Affiliate)   

  **Comission_TC_04**   1        P          150.00   3        Blank    Reject 051/4026        Principal cannot report
																								commission

  **Comission_TC_05**   1        A          150.00   3        N        Reject 203             Commission conflicts with
																								N indicator

  **Comission_TC_06**   1        A          150.00   1        Blank    Reject 009             Invalid CommType

  **Comission_TC_07**   1        A          -50.00   3        Blank    Reject 009             Negative commission

  **Comission_TC_08**   1        A          Blank    Blank    N        Reject 201 (Dealer)    NoRemunerationIndicator
																								invalid party

  **Comission_TC_09**   2        A          10.00    3        Blank    Reject 156/157         Commission exceeds trade
																								price

  **Comission_TC_10**   1        A          Blank    Blank    N        Reject 202             TradingMarketIndicator
                                                             (primary: P or P1): N

  **Comission_TC_11**   2        A          0.00     3        Blank    Accept                 Zero commission allowed

  **Comission_TC_12**   2        A          Blank    Blank    Blank    Accept                 No commission and no N
																							indicator
  -----------------------------------------------------------------------------------------------------------

------------------------------------------------------------------------

# 4. Referenced Reject Codes

  Code             Meaning
  ---------------- ------------------------------------------------------------
  **009**          Invalid Format (e.g., negative commission or invalid type)
  **051 / 4026**   Invalid Buyer Commission
  **095 / 4040**   Invalid Seller Commission
  **156 / 157**    Commission exceeds price
  **201**          Invalid No Remuneration -- Customer/Affiliate only
  **202**          Invalid No Remuneration — **N** not allowed on **primary** market (TradingMarketIndicator **P** or **P1**)
  **203**          Invalid No Remuneration -- Commission not allowed

------------------------------------------------------------------------

# 5. AI Agent Validation Guidance

AI validation engines should perform checks in the following order:

1.  Capacity Validation
2.  Commission Format Validation
3.  **Treasury (TS):** If Security Type = TS and Agency capacity with
    commission charged, require Buyer/Seller commission in dollars using
    format **`nnnnnn.nn`** (§2.8). For TS **NoRemunerationIndicator (Tag
    22034)**, apply **§2.9** (N vs omission; mark-up/down/commission in price;
    Customer/Affiliate only; not inter-dealer).
4.  Commission vs NoRemunerationIndicator Conflict
5.  Market Restriction Validation **(CA and SP only; skip `market_type` and
    §2.5 primary-market rules for TS)**
6.  Counterparty Validation
7.  Commission Value Validation
8.  Side Perspective Validation
9.  Locked-In Trade Validation

------------------------------------------------------------------------

# 6. Expected Reporting Events

  Product   Accept Event
  --------- --------------
  **CA**    CAEN
  **SP**    SPEN
  **TS**    TSEN

Reject responses must include the appropriate reject code from the table
above.
