/*
  TRACE trace_fix — OnBehalfOf / DeliverTo column design (DESIGN ONLY)
  Database: trace_fix @ 192.168.1.14:1433
  FIX Native v2.0+: Tags 115, 116 (inbound header), 128, 129 (outbound header)

  DO NOT RUN IN PRODUCTION without DBA review.
  Naming aligns with live schema conventions observed 2026-06:
    - Client tables: snake_case (trace_trades_athena, trace_trades)
    - Gateway table: PascalCase Fix* prefix (TRACE_DETAILS)
*/

-- =============================================================================
-- 1. trace_trades_athena  (client / Stars source — UAT & stress tests)
-- =============================================================================
/*
  Population: Stars/adapter when trade is staged before gateway pickup.
  When to set: Service Bureau or multi-MPID session — values that will be copied
               into FIX header 115/116 on outbound TCR.
  Leave NULL: Direct reporting (no OBO); bureau uses only SenderCompID.
*/
-- ALTER TABLE dbo.trace_trades_athena ADD
--     on_behalf_of_comp_id   varchar(4)   NULL,  -- FIX 115 OnBehalfOfCompID (client MPID)
--     on_behalf_of_sub_id    varchar(8)   NULL;  -- FIX 116 OnBehalfOfSubID (client I1I2)

/*
  Column detail:
  +------------------------+-------------+------+---------+------------------------------------------+
  | Column                 | SQL type    | Null | FIX tag | Notes                                    |
  +------------------------+-------------+------+---------+------------------------------------------+
  | on_behalf_of_comp_id   | varchar(4)  | YES  | 115     | 4-char MPID; pad not required            |
  | on_behalf_of_sub_id    | varchar(8)  | YES  | 116     | NASDAQ I1I2; examples use 4 digits       |
  +------------------------+-------------+------+---------+------------------------------------------+

  Related existing columns (do NOT reuse for OBO):
    fix_rp_entering_firm   varchar(4)  — legacy PartyRole 452=7 Entering Firm (retired Native FIX)
    fix_cp_entering_firm   varchar(4)  — same, contra side
    id_jpm_mpid            varchar(4)  — reporting party MPID (executing firm), not OBO client
*/

-- Optional nonclustered index if bureau reporting filtered in batch jobs:
-- CREATE NONCLUSTERED INDEX IX_trace_trades_athena_obo
--     ON dbo.trace_trades_athena (on_behalf_of_comp_id, on_behalf_of_sub_id)
--     WHERE on_behalf_of_comp_id IS NOT NULL;


-- =============================================================================
-- 2. trace_trades  (client production mirror)
-- =============================================================================
-- ALTER TABLE dbo.trace_trades ADD
--     on_behalf_of_comp_id   varchar(4)   NULL,  -- FIX 115
--     on_behalf_of_sub_id    varchar(8)   NULL;  -- FIX 116

/* Same definitions as trace_trades_athena — keep both tables in sync. */


-- =============================================================================
-- 3. TRACE_DETAILS  (gateway mirror — one row per message leg)
-- =============================================================================
/*
  Population rules:
    FixOnBehalfOfCompID / FixOnBehalfOfSubID
      - Inbound TCR (TradeType request row, e.g. TradeType = 'n' or 'N')
      - Parsed from FIX standard header before body

    FixDeliverToCompID / FixDeliverToSubID
      - Outbound ack rows (CAEN, SPEN, TSEN, CACX, CAMA, etc.)
      - Parsed from FINRA outbound header Tags 128, 129
      - NULL on pure inbound rows if gateway does not echo headers on store
*/
-- ALTER TABLE dbo.TRACE_DETAILS ADD
--     FixOnBehalfOfCompID    varchar(4)   NULL,  -- FIX 115 inbound
--     FixOnBehalfOfSubID     varchar(8)   NULL,  -- FIX 116 inbound
--     FixDeliverToCompID     varchar(4)   NULL,  -- FIX 128 outbound
--     FixDeliverToSubID      varchar(8)   NULL;  -- FIX 129 outbound

/*
  Column detail:
  +---------------------+-------------+------+---------+-----------------------------------------------+
  | Column              | SQL type    | Null | FIX tag | Notes                                         |
  +---------------------+-------------+------+---------+-----------------------------------------------+
  | FixOnBehalfOfCompID | varchar(4)  | YES  | 115     | Matches Fix* PascalCase (FixTradeReportID)    |
  | FixOnBehalfOfSubID  | varchar(8)  | YES  | 116     | Pair with 115 on same TraceID row             |
  | FixDeliverToCompID  | varchar(4)  | YES  | 128     | Echo of 115 on outbound to service bureau     |
  | FixDeliverToSubID   | varchar(8)  | YES  | 129     | Echo of 116 on outbound                       |
  +---------------------+-------------+------+---------+-----------------------------------------------+

  Correlation keys (existing):
    TraceID           numeric(18,0)  PK
    StarsReferenceID  varchar(35)    — stars_trade_id
    TranID            varchar(20)    — id_ver_fo
    FixTradeReportID  varchar(30)    — Tag 571 client/FINRA report id
    FixMessageEventSource varchar(4) — CAEN, SPEN, CAMA, ...

  Suggested validation:
    - If FixOnBehalfOfCompID IS NOT NULL on inbound row, expect FixDeliverToCompID = same value
      on related outbound ack row(s) for same ControlDate+ControlNumber or FixTradeReportID chain.
    - If FixOnBehalfOfCompID populated AND fix_rp_entering_firm populated → data migration conflict
      (legacy Entering Firm must be retired).
*/

-- Optional index for bureau client lookup:
-- CREATE NONCLUSTERED INDEX IX_TRACE_DETAILS_OBO
--     ON dbo.TRACE_DETAILS (FixOnBehalfOfCompID, StarsReferenceID, TranID)
--     WHERE FixOnBehalfOfCompID IS NOT NULL;


-- =============================================================================
-- 4. TRACE_ALLEGE_DETAILS  (optional parity — if allege path stores headers)
-- =============================================================================
-- Same four columns as TRACE_DETAILS if CAAL/SPAL/TSAL rows need OBO/DeliverTo audit.
-- ALTER TABLE dbo.TRACE_ALLEGE_DETAILS ADD
--     FixOnBehalfOfCompID    varchar(4)   NULL,
--     FixOnBehalfOfSubID     varchar(8)   NULL,
--     FixDeliverToCompID     varchar(4)   NULL,
--     FixDeliverToSubID      varchar(8)   NULL;


-- =============================================================================
-- 5. Gateway mapping logic (pseudo)
-- =============================================================================
/*
  OUTBOUND (client -> FINRA):
    IF trace_trades_athena.on_behalf_of_comp_id IS NOT NULL THEN
        FIX header 115 = on_behalf_of_comp_id
        FIX header 116 = on_behalf_of_sub_id   -- when I1I2 required
    END
    -- Do NOT add PartyRole 452=7 Entering Firm on Native FIX CA/SP

  INBOUND (FINRA -> gateway -> TRACE_DETAILS INSERT):
    Store FixOnBehalfOfCompID  <- parsed Tag 115 from inbound capture (if logged)
    Store FixDeliverToCompID   <- parsed Tag 128 from outbound ack
    Store FixDeliverToSubID    <- parsed Tag 129 from outbound ack

  STRESS TEST ASSERT:
    SELECT FixOnBehalfOfCompID, FixDeliverToCompID
    FROM TRACE_DETAILS
    WHERE StarsReferenceID = @stars_id AND FixMessageEventSource = 'CAEN'
    -- expect FixDeliverToCompID = FixOnBehalfOfCompID when OBO trade
*/
