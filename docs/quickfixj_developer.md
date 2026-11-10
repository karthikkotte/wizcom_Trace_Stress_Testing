# QuickFIX/J Developer Documentation (for Python protocol validation)

**Source:** [QuickFIX/J Developer Docs](https://quickfixj.org/docs/developer-docs)  
**Related:** [Tutorials](https://quickfixj.org/docs/tutorials) | [Gateway log reference](./quickfixj_gateway.md)

Python `verify_gateway_logs` uses this document to validate **each observed message** and **expected next messages** per session.

---

## 1. Application interface (callbacks ↔ log lines)

| Callback | When (per developer docs) | Typical log / wire |
|----------|---------------------------|-------------------|
| `onCreate(SessionID)` | Session created internally | "Session created" |
| `toAdmin` | **Before** admin message **sent** | `Sending` + Logon/Logout/Heartbeat/Resend/SeqReset |
| `fromAdmin` | **When** admin message **received** | `Received` + same types |
| `onLogon` | After **successful** Logon (35=A) handshake | "Successfully logged on" |
| `toApp` | Before application message sent | Outbound app (TradeCapture, etc.) |
| `fromApp` | Application message received | Inbound app |
| `onLogout` | Logout (35=5) or connection dropped | `Sending`/`Received` LOGOUT |

**Rule:** Admin (35=A,0,1,2,3,4,5) flows through `toAdmin`/`fromAdmin`. App traffic only after `onLogon`.

---

## 2. Sending messages (`Session.sendToTarget`)

- Thread-safe; persisted to `MessageStore` then socket.
- Requires active session (post-Logon for app messages).
- Logon must succeed before business messages.

---

## 3. Expected message order — Initiator (TRACE gateway)

Per session (PRIMARY/SECONDARY × CA/TS/SP), **valid state machine**:

| Step | State | Allowed event (direction + MsgType) | Next state |
|------|-------|-----------------------------------|------------|
| 1 | `INIT` | **Sending** `A` (Logon) | `AWAIT_RECV_LOGON` |
| 2 | `AWAIT_RECV_LOGON` | **Received** `A` (Logon) | `LOGGED_ON` |
| 2b | `AWAIT_RECV_LOGON` | **Received** `3` (Reject) | `INIT` or `TEARDOWN` |
| 3+ | `LOGGED_ON` | **Sending/Received** `0` (Heartbeat) | `LOGGED_ON` |
| 3+ | `LOGGED_ON` | **Sending/Received** `1` (TestRequest) | `LOGGED_ON` |
| 3+ | `LOGGED_ON` | **Sending/Received** `2` (ResendRequest) | `GAP_RECOVERY` |
| 3+ | `LOGGED_ON` | **Sending/Received** `4` (SequenceReset) | `LOGGED_ON` |
| 3+ | `LOGGED_ON` | **Sending/Received** `3` (Reject) | `LOGGED_ON` |
| 3+ | `LOGGED_ON` | **App** (any other 35=) via toApp/fromApp | `LOGGED_ON` |
| 3+ | `LOGGED_ON` | **Sending/Received** `5` (Logout) | `TEARDOWN` |
| GAP | `GAP_RECOVERY` | `2`, `4`, `0` (admin) | `GAP_RECOVERY` or `LOGGED_ON` |
| GAP | `GAP_RECOVERY` | **Received** `A` | `LOGGED_ON` (re-logon after gap) |

### Invalid (report as protocol violation)

| Violation | Why |
|-----------|-----|
| **Received** `A` before **Sending** `A` | Initiator must send Logon first (`toAdmin`) |
| `0`/`1`/App before **Received** `A` | `onLogon` not complete |
| **SECONDARY** Logon before **PRIMARY** Logon complete | TRACE policy |
| End in `INIT` / `AWAIT_RECV_LOGON` with traffic expected | Session never logged on |
| Duplicate **Sending** `A` without Logout | Re-logon without teardown |

---

## 4. MsgType reference (tag 35)

| Code | Name | Callback path |
|------|------|---------------|
| A | Logon | toAdmin / fromAdmin |
| 5 | Logout | toAdmin / fromAdmin |
| 0 | Heartbeat | toAdmin / fromAdmin |
| 1 | TestRequest | toAdmin / fromAdmin |
| 2 | ResendRequest | toAdmin / fromAdmin |
| 3 | Reject | toAdmin / fromAdmin |
| 4 | SequenceReset | toAdmin / fromAdmin |
| other | Application | toApp / fromApp (after Logon) |

---

## 5. MessageCracker / fromApp

- `fromApp` → `crack(message, sessionID)` for typed handlers.
- Unsupported app types throw `UnsupportedMessageType` (may appear in logs as error — distinguish from session Reject).

---

## 6. Python validation output

For each session key `PRIMARY-CA`, etc., Python prints:

1. Ordered list of observed (direction, MsgType, line, source)
2. Per-step: **OK** or **VIOLATION** with expected alternatives from table above
3. Final state vs required `LOGGED_ON` for connection-success tests

DeepSeek runs **separately** and must not duplicate this table; it may disagree only with cited log evidence.
