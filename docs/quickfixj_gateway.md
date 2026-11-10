# QuickFIX/J Engine Reference for trace_gateway Log Analysis

**Official tutorials:** [QuickFIX/J Tutorials](https://quickfixj.org/docs/tutorials)

This document trains LLM analysis of `trace-gateway.log` / `trace-service.log` for JPM TRACE stress tests. The gateway embeds QuickFIX/J (Initiator and/or Acceptor) to connect to FINRA simulators.

---

## 1. Engine roles (Initiator vs Acceptor)

| Role | QuickFIX/J class | Behavior |
|------|------------------|----------|
| **Initiator** | `SocketInitiator` | Client: **dials out** to remote host:port (`SocketConnectHost`, `SocketConnectPort`). Used when TRACE gateway connects **to** FINRA. |
| **Acceptor** | `SocketAcceptor` | Server: **listens** on port (`SocketAcceptPort`) for inbound connections. |

Configuration is session-based (`[SESSION]` blocks in `.cfg`): `BeginString`, `SenderCompID`, `TargetCompID`, `HeartBtInt`, `ReconnectInterval`, `FileStorePath`, `FileLogPath`, `SessionQualifier` (e.g. **Primary** vs **Secondary**).

**TRACE gateway context:** Multiple sessions (e.g. JPMS-CA, JPMS-TS, JPMS-SP × Primary/Secondary). Logs often prefix lines with `PRIMARY-[JPMS|CA]` or `SECONDARY-[JPMS|TS]`.

---

## 2. Application lifecycle callbacks

QuickFIX/J invokes `Application` methods (see tutorials):

| Callback | When | Log meaning |
|----------|------|-------------|
| `onCreate(SessionID)` | Session object created | "Session created" — not yet logged on |
| `onLogon(SessionID)` | **Logon complete** (seq handshake done) | "Successfully logged on" — session **up** |
| `onLogout(SessionID)` | Session ended | "Logged out" — disconnect or reject |
| `toAdmin(Message, SessionID)` | **Outgoing admin** message (gateway → peer) | Often logged as **Sending** LOGON / LOGOUT / Heartbeat |
| `fromAdmin(Message, SessionID)` | **Incoming admin** from peer | Often logged as **Received** LOGON / LOGOUT / Heartbeat |
| `toApp(Message, SessionID)` | Outgoing application message (orders, TCAP, etc.) | Trade / business traffic |
| `fromApp(Message, SessionID)` | Incoming application message | Execution reports, acks, etc. |

**Admin vs App:** Session-level control (Logon, Logout, Heartbeat, Resend, Sequence Reset) = **admin**. Business FIX (e.g. TradeCaptureReport) = **app**.

---

## 3. FIX message types (MsgType tag 35) — must recognize in logs

| MsgType | Name | Direction typical | Purpose |
|---------|------|-------------------|---------|
| **A** | Logon | Both | Open session; encrypt, heartbeats, reset seq (ResetSeqNumFlag) |
| **5** | Logout | Both | Graceful shutdown; Text may explain reject |
| **0** | Heartbeat | Both | Keep-alive per `HeartBtInt` |
| **1** | TestRequest | Both | Probe dead connection; expects Heartbeat |
| **2** | ResendRequest | Both | Gap fill: "resend messages from seq X to Y" |
| **3** | Reject | Usually inbound to sender | Session-level reject of bad message |
| **4** | SequenceReset | Both | Gap fill mode: reset or fill gaps |
| **j** | BusinessMessageReject | App | Reject business message |
| **n** | Application / custom | App | Product-specific (e.g. TRACE TradeCapture) |

**Log phrases to map:**

- `Sending LOGON message` / `Sending Logon` → outbound MsgType **A** (`toAdmin`)
- `Received LOGON message` / `Received Logon` → inbound MsgType **A** (`fromAdmin`)
- `Sending LOGOUT` / `Received LOGOUT` → MsgType **5**
- `Resend Request` / `ResendRequest` / `Resend` → MsgType **2** (gap recovery)
- `Sequence Reset` / `SequenceReset` → MsgType **4**
- `Heartbeat` / `Test Request` → MsgType **0** / **1**

---

## 4. Logon / Logout sequence (normal)

**Successful logon:**

1. TCP connect (Initiator) or accept (Acceptor)
2. Gateway sends **Logon (A)** — may log `Sending LOGON message`
3. Peer responds **Logon (A)** — may log `Received LOGON message`
4. `onLogon` fires — session ready for app messages
5. Heartbeats (**0**) exchanged on interval

**Logout:**

1. Either side sends **Logout (5)** — `Sending LOGOUT` / `Received LOGOUT`
2. `onLogout` — session down; may reconnect per `ReconnectInterval`

**Failed logon:** Logout or disconnect shortly after Logon attempt; Reject (3); or never `Received LOGON`.

---

## 5. Resend and sequence recovery

When seq numbers gap:

1. Peer or self sends **Resend Request (2)** with `BeginSeqNo` / `EndSeqNo`
2. Counterparty **resends** missed messages or sends **Sequence Reset (4)** with `GapFillFlag` / `NewSeqNo`
3. Logs may show: `Resend`, `ResendRequest`, `SequenceReset`, `GapFill`, `MsgSeqNum`

**Healthy:** Brief resend after reconnect. **Unhealthy:** endless resend loops, never achieving `onLogon`, or Logout during resend storm.

---

## 6. PRIMARY vs SECONDARY (TRACE gateway rules)

Per TRACE design (see `docs/fallback/logic.txt`):

- **Primary** sessions must logon successfully before **Secondary** connects to FINRA.
- If Secondary tries early: log may say `Primary Connection is NOT yet done, so NOT Attempting Secondary Connection`.
- After Primary LOGON: Secondary may retry but stay disconnected until policy allows.

When summarizing, **always** classify each line by:

- Session qualifier: PRIMARY or SECONDARY
- Product line: CA, TS, SP (from JPMS|CA style keys)
- Message phase: Sending vs Received
- MsgType: Logon, Logout, Heartbeat, Resend, SequenceReset, or App

---

## 7. What PASS looks like in logs

For Primary connection success testcase:

1. `PRIMARY-[JPMS|CA]` → Sending LOGON + Received LOGON
2. Same for TS and SP
3. No `java.lang`, `Exception`, `error` stack traces in gateway/service logs
4. Secondary either blocked until Primary ready, or logs clear policy message
5. Optional Heartbeats after logon; no immediate Logout unless test stops gateway

---

## 8. Python loads full `trace_gateway/logs` tree

Default (`include_all_logs_directory: true`):

| Category | Path |
|----------|------|
| gateway | `logs/trace-gateway.log` |
| service | `logs/trace-service.log` |
| logs_rotated | `logs/trace-gateway.log.*` and other `.log` files |
| fix_engine | `logs/fix/logs/*` (wire `8=FIX`, tag `35=`) |
| fix_sessioninfo | `logs/fix/sessioninfo/*` (session store metadata) |

SSH `find` discovers up to 48 files; parallel load for Python Analysis.

## 9. QuickFIX/J engine logs (`logs/fix`)

Under `trace_gateway/logs/fix` (FileLogPath / session store):

| Subdir | Content |
|--------|---------|
| `logs/` | Per-session wire logs: lines with `8=FIX.4.4`, tag `35=` (MsgType), `34=` (MsgSeqNum), `49=`/`56=` |
| `sessioninfo/` | Session metadata, seq store hints (may not contain wire `35=` lines) |

DeepSeek loads these **in parallel** over SSH when files exist after the test run. Reconcile with narrative gateway lines (`Sending LOGON` ↔ wire `35=A`).

Wire direction hints: `<` / inbound = Received; `>` / outbound = Sending.

---

## 10. Log file naming (do not mix Python and DeepSeek)

Log roots (absolute under repo):

- **Gem:** `logs/CA` — `D:\Wizcom\pythonPrograms\trace_StressTesting\logs\CA`
- **Nemo:** `logs/SP`
- **Rates:** `logs/TS`

For testcase `Primary_Conn_Success_001` under `logs/SP/` (Nemo only):

| File | Analyzer |
|------|----------|
| `trace-StressTesting_Primary_Conn_Success_001_CompleteDetails.log` | Full test run (all steps) |
| `trace-StressTesting-console_Primary_Conn_Success_001_Console.log` | Console/stdout capture |
| `trace-StressTesting-python_Primary_Conn_Success_001_PYTHON.log` | **Python only** |
| `trace-StressTesting-deepseek_Primary_Conn_Success_001_DeepSeek.log` | **DeepSeek only** |
| `Primary_Conn_Success_001-python.log` | Short alias (same Python content) |
| `Primary_Conn_Success_001-deepseek.log` | Short alias (same DeepSeek content) |

Gem uses `logs/CA/`; Rates uses `logs/TS/`.

## 11. Python Analysis vs DeepSeek (separate outputs)

| Block | Heading | Content |
|-------|---------|---------|
| **Python** | `Python Analysis` | LOGON checks, sequences, wire timeline, protocol FSM vs [developer docs](https://quickfixj.org/docs/developer-docs) |
| **DeepSeek** | `DeepSeek Summery` | Independent LLM review from raw log excerpts only (no Python tables repeated) |

## 12. DeepSeek summary output format (required)

**Input:** Raw logs + brief Python verdict pointer (full Python report is separate).

Reply with heading **DeepSeek Summery** then:

1. **Sources** — gateway, service, each `logs/fix` session file (or missing)
2. **Unified FIX timeline** — narrative + wire merged per PRIMARY CA/TS/SP
3. **Engine wire analysis** — MsgSeqNum `34=` progression, `35=` per session file
4. **Tri-source reconciliation** — narrative vs wire vs service
5. **Sequence & policy** — QuickFIX/J order + PRIMARY before SECONDARY
6. **MsgType inventory** — A,5,0,1,2,3,4 across all sources
7. **Python alignment** — FOUND/MISSING LOGON + cleanliness
8. **Risks / anomalies** — seq gaps, resend storms, stale sessioninfo
9. **VERDICT: PASS** or **VERDICT: FAIL** with one-line reason

Use QuickFIX/J terminology (Initiator, toAdmin, fromAdmin, MsgType) and cite log file + line when possible.
