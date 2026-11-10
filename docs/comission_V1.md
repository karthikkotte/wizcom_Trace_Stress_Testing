### **TRACE Commission Reporting Technical Specification (.md)**

This document outlines the technical requirements for reporting commissions in TRACE across **Corporates & Agencies (CA)**, **Securitized Products (SP)**, and **Treasury Securities (TS)**. It is designed for use by AI agents to generate unit tests and validate trade reporting logic.

---

#### **1. Field Metadata and Constraints**
| Tag | Field Name | Data Type | Format | Valid Values / Constraints |
| :--- | :--- | :--- | :--- | :--- |
| **12** | Commission | Price | `nnnnnn.nn` | Flat dollar amount. Required if Tag 528 = "A". |
| **13** | CommType | Char | `3` | **3 (Absolute)** is the only valid value. Mandatory if Tag 12 is populated. |
| **528** | OrderCapacity | Char | `A`, `P` | **A (Agency)** allows commission; **P (Principal)** prohibits it. |
| **22034** | NoRemunerationIndicator | Char | `N`, Blank | **N** = no remuneration (mark-up, mark-down, or commission in price). **Omitted/blank** = remuneration **is** included. Must be **Blank** if Tag 12 is present. **Treasury (TS):** full semantics and party rules in main spec **§2.9**; use/entry only for **Customer (C)** or **Affiliate (A)** contra, **not** inter-dealer (Reject **201**). |
| **54** | Side | Char | `1`, `2` | Determines if Tag 12 is a Buyer (Side 1) or Seller (Side 2) commission. |

---

#### **2. Business Logic and Validation Rules**
*   **Capacity Dependency:** Commissions are strictly for **Agency** trades. Reporting a commission for a **Principal** trade will result in a rejection (e.g., Reject 051/095/4026/4040).
*   **Mutual Exclusivity:** Tag 12 (Commission) and Tag 22034 (No Remuneration Indicator) are mutually exclusive. If a commission is reported, Tag 22034 **must** be blank; otherwise, the trade will fail with **Reject Code 203**.
*   **Reporting Perspective:** In standard trades, you can only report a commission for the side of the trade you are representing. 
*   **Locked-In Exception:** A single report can only contain both Buyer and Seller commissions if **LockedInIndicator (Tag 22013) = "Y"**. All Locked-In trades must be reported from the **Seller's perspective** (Side 2).
*   **Market Restrictions:** The No Remuneration Indicator ("N") is prohibited for **Primary Market** trades **for CA and SP only**. **Primary vs secondary** is defined by **TradingMarketIndicator**: **P** or **P1** = primary; **S** or **S1** = secondary (CA: commonly Tag **22016**; feeds may mirror as `market_type`). Do **not** treat unrelated labels (e.g. testcase id suffix **`Prim`**) as proof of primary market. SP-ABS: Tag **22002** = `P` for primary per SP rules. **`market_type` does not apply to TS (Treasury)** — there is no `market_type` on TS; do not use CA/SP primary-market rules for TS. Commissions in Tag 12 remain reportable for primary CA/SP markets if the capacity is Agency.
*   **Treasury (TS) — NoRemunerationIndicator (Tag 22034):** Indicates whether compensation as **mark-up, mark-down, or commission** is included **in the price**. **N** = transaction does **not** include that remuneration. **Omission** of the tag = transaction **does** include remuneration. Supported only for **Customer (`C`)** or **Affiliate (`A`)** contra parties; **not** on inter-dealer trades (**201**). See full spec **§2.9** in `comission.md`.
*   **Counterparty Restrictions:** The No Remuneration Indicator ("N") is only supported for **Customer ("C")** and **Affiliate ("A")** trades. It is rejected if used for **Inter-dealer** trades (Reject 201).

---

#### **3. Testing Matrix for AI Agents**

| Case ID | Trade Side | Capacity | Tag 12 | Tag 13 | Tag 22034 | Expected Result | Logic Verified |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **TC-01** | 1 (Buy) | A | 150.00 | 3 | Blank | **Accept (CAEN/SPEN/TSEN)** | Standard Agency Buy with commission. |
| **TC-02** | 2 (Sell) | A | 150.00 | 3 | Blank | **Accept (CAEN/SPEN/TSEN)** | Standard Agency Sell with commission. |
| **TC-03** | 1 (Buy) | A | Blank | Blank | N | **Accept (Customer/Affiliate Only)** | Agency trade with commission waived. |
| **TC-04** | 1 (Buy) | P | 150.00 | 3 | Blank | **Reject 051/4026** | Principal trades cannot have commissions. |
| **TC-05** | 1 (Buy) | A | 150.00 | 3 | N | **Reject 203** | Conflict between Commission and "N" indicator. |
| **TC-06** | 1 (Buy) | A | 150.00 | 1 | Blank | **Reject 009** | Invalid Commission Type (must be 3). |
| **TC-07** | 1 (Buy) | A | -50.00 | 3 | Blank | **Reject 009** | Commissions cannot be negative. |
| **TC-08** | 2 (Sell) | A | 500.00 | 3 | Blank | **Reject 201 (If Dealer)** | "N" indicator is only for C/A parties. |
| **TC-09** | 2 (Sell) | A | 10.00 | 3 | Blank | **Reject 156/157** | Commission amount exceeds total price. |

---

#### **4. Referenced Reject Codes**
*   **009:** Invalid Format (e.g., negative commission or invalid type).
*   **051 / 4026:** Invalid Buyer Commission.
*   **095 / 4040:** Invalid Seller Commission.
*   **156 / 157:** Commission exceeds price.
*   **201:** Invalid No Remuneration - Customer/Affiliate only.
*   **202:** Invalid No Remuneration - Secondary Market only.
*   **203:** Invalid No Remuneration - Commission not allowed.