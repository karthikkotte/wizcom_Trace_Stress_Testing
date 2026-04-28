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

  **22034**      NoRemunerationIndicator   Char           `N`, Blank     **N = No
                                                                         commission /
                                                                         markup
                                                                         reported.**
                                                                         Must be **Blank
                                                                         if Tag 12 is
                                                                         present.**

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

The **NoRemunerationIndicator (N)** is prohibited in **Primary Market
trades**.

  Market   Primary Indicator
  -------- -------------------
  CA       Tag 22016 = P1
  SP ABS   Tag 22002 = P

### Behavior

  Scenario                                       Result
  ---------------------------------------------- ---------------------
  Primary Market + NoRemunerationIndicator = N   Reject 202
  Primary Market + Commission                    Allowed (if Agency)

Reject code:

**202 --- Invalid No Remuneration -- Secondary Market only**

------------------------------------------------------------------------

# 2.6 Counterparty Restrictions

The **NoRemunerationIndicator (N)** is only valid when the counterparty
is:

-   **Customer (C)**
-   **Affiliate (A)**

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

  **Comission_TC_10**   1        A          Blank    Blank    N        Reject 202             Primary market cannot use
																								N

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
  **202**          Invalid No Remuneration -- Secondary Market only
  **203**          Invalid No Remuneration -- Commission not allowed

------------------------------------------------------------------------

# 5. AI Agent Validation Guidance

AI validation engines should perform checks in the following order:

1.  Capacity Validation
2.  Commission Format Validation
3.  Commission vs NoRemunerationIndicator Conflict
4.  Market Restriction Validation
5.  Counterparty Validation
6.  Commission Value Validation
7.  Side Perspective Validation
8.  Locked-In Trade Validation

------------------------------------------------------------------------

# 6. Expected Reporting Events

  Product   Accept Event
  --------- --------------
  **CA**    CAEN
  **SP**    SPEN
  **TS**    TSEN

Reject responses must include the appropriate reject code from the table
above.
