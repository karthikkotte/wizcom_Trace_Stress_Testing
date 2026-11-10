/*
  QuickFIX/J SQL engine store tables — client deliverable
  Database: trace_fix (or equivalent)
  Purpose: Persist FIX session state, message store, and audit logs

  Deploy BEFORE enabling SQL-backed QuickFIX/J message store in trace_gateway.
*/

-- ---------------------------------------------------------------------------
-- 1. fix_eng_sessions — session state (seqnums)
-- ---------------------------------------------------------------------------
CREATE TABLE dbo.fix_eng_sessions (
    beginstring       char(8)       NOT NULL,
    sendercompid      varchar(64)   NOT NULL,
    sendersubid       varchar(64)   NOT NULL,
    senderlocid       varchar(64)   NOT NULL,
    targetcompid      varchar(64)   NOT NULL,
    targetsubid       varchar(64)   NOT NULL,
    targetlocid       varchar(64)   NOT NULL,
    session_qualifier varchar(64)   NOT NULL,
    creation_time     datetime      NOT NULL,
    incoming_seqnum   int           NOT NULL,
    outgoing_seqnum   int           NOT NULL,
    CONSTRAINT PK_fix_eng_sessions PRIMARY KEY (
        beginstring, sendercompid, senderlocid, sendersubid,
        session_qualifier, targetcompid, targetlocid, targetsubid
    )
);
GO

-- ---------------------------------------------------------------------------
-- 2. fix_eng_messages — application message store (resend/recovery)
-- ---------------------------------------------------------------------------
CREATE TABLE dbo.fix_eng_messages (
    beginstring       char(8)       NOT NULL,
    sendercompid      varchar(64)   NOT NULL,
    sendersubid       varchar(64)   NOT NULL,
    senderlocid       varchar(64)   NOT NULL,
    targetcompid      varchar(64)   NOT NULL,
    targetsubid       varchar(64)   NOT NULL,
    targetlocid       varchar(64)   NOT NULL,
    session_qualifier varchar(64)   NOT NULL,
    msgseqnum         int           NOT NULL,
    message           text          NOT NULL,
    CONSTRAINT PK_fix_eng_messages PRIMARY KEY (
        beginstring, msgseqnum, sendercompid, senderlocid, sendersubid,
        session_qualifier, targetcompid, targetlocid, targetsubid
    )
);
GO

-- ---------------------------------------------------------------------------
-- 3. fix_eng_messages_log — append-only FIX traffic log
-- ---------------------------------------------------------------------------
CREATE TABLE dbo.fix_eng_messages_log (
    id                int IDENTITY(1,1) NOT NULL,
    time              datetime          NOT NULL,
    beginstring       char(8)           NOT NULL,
    sendercompid      varchar(64)       NOT NULL,
    sendersubid       varchar(64)       NOT NULL,
    senderlocid       varchar(64)       NOT NULL,
    targetcompid      varchar(64)       NOT NULL,
    targetsubid       varchar(64)       NOT NULL,
    targetlocid       varchar(64)       NOT NULL,
    session_qualifier varchar(64)       NOT NULL,
    text              text              NOT NULL,
    CONSTRAINT PK_fix_eng_messages_log PRIMARY KEY (id)
);
GO

-- Optional index for time-range queries (high volume table):
-- CREATE NONCLUSTERED INDEX IX_fix_eng_messages_log_time
--     ON dbo.fix_eng_messages_log (time DESC, targetsubid);

-- ---------------------------------------------------------------------------
-- 4. fix_eng_event_log — session events (logon, logout, errors)
-- ---------------------------------------------------------------------------
CREATE TABLE dbo.fix_eng_event_log (
    id                int IDENTITY(1,1) NOT NULL,
    time              datetime          NOT NULL,
    beginstring       char(8)           NOT NULL,
    sendercompid      varchar(64)       NOT NULL,
    sendersubid       varchar(64)       NOT NULL,
    senderlocid       varchar(64)       NOT NULL,
    targetcompid      varchar(64)       NOT NULL,
    targetsubid       varchar(64)       NOT NULL,
    targetlocid       varchar(64)       NOT NULL,
    session_qualifier varchar(64)       NOT NULL,
    text              text              NOT NULL,
    CONSTRAINT PK_fix_eng_event_log PRIMARY KEY (id)
);
GO

/*
  Session key mapping (TRACE UAT example):
    sendercompid  = JPMS
    targetcompid  = FNRA
    targetsubid   = CA | SP | TS
    session_qualifier = Primary / Secondary (per gateway .cfg)

  OBO tags 115/116/128/129 are inside message/text columns until parsed to TRACE_DETAILS.
*/
