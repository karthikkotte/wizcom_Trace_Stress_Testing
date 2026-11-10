"""Notify Grok Bot (Trace Testing Bot) via grokBot_messages handshakes."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
GROK_BOT_MESSAGES_DIR = ROOT / "grokBot_messages"
MASTER_RESULT_PREFIX = "MASTER_JSON_RESULT "
_RESULT_RE = re.compile(r"MASTER_JSON_RESULT\s+(\{.*\})\s*$")

LogFn = Callable[[str], None]

_FILE_ENV_CACHE: Optional[Dict[str, str]] = None


def _load_file_env() -> Dict[str, str]:
    """Read webhook URL/key from grokBot_messages/webhook.env (not committed)."""
    global _FILE_ENV_CACHE
    if _FILE_ENV_CACHE is not None:
        return _FILE_ENV_CACHE
    found: Dict[str, str] = {}
    for path in (GROK_BOT_MESSAGES_DIR / "webhook.env", ROOT / "webhook.env"):
        if not path.is_file():
            continue
        try:
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    found[key] = val
        except OSError:
            continue
        break
    _FILE_ENV_CACHE = found
    return found


def _env(name: str, default: str = "") -> str:
    val = (os.environ.get(name) or "").strip()
    if val:
        return val
    return (_load_file_env().get(name) or default).strip()


def bot_name() -> str:
    return _env("TRACE_GROK_BOT_NAME", "Trace Testing Bot")


def emit_master_json_result(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Print one parseable line so master can tally after Excel is written."""
    body = dict(payload)
    body.setdefault("json_passed", False)
    line = MASTER_RESULT_PREFIX + json.dumps(body, ensure_ascii=True, default=str)
    print(line, flush=True)
    return body


def emit_runner_result(
    *,
    file: str,
    testcase_id: str = "",
    python_has_failures: bool = False,
    excel_write: Optional[Dict[str, Any]] = None,
    error: str = "",
    runner: str = "",
) -> Dict[str, Any]:
    excel_write = excel_write or {}
    json_passed = (not python_has_failures) and not error
    return emit_master_json_result(
        {
            "file": file,
            "testcase_id": testcase_id or file,
            "json_passed": json_passed,
            "excel_pass": int(excel_write.get("excel_pass") or 0),
            "excel_fail": int(excel_write.get("excel_fail") or 0),
            "excel_updated": bool(excel_write.get("excel_updated")),
            "toe_excel_updated": bool(
                excel_write.get("toe_excel_updated")
                or (excel_write.get("toe") or {}).get("excel_updated")
            ),
            "error": error or "",
            "runner": runner,
        }
    )


def parse_master_json_result_line(line: str) -> Optional[Dict[str, Any]]:
    m = _RESULT_RE.search((line or "").rstrip())
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def format_batch_message(records: List[Dict[str, Any]]) -> str:
    total = len(records)
    passed = [r for r in records if r.get("json_passed") is True]
    failed = [r for r in records if r.get("json_passed") is not True]
    excel_pass = sum(int(r.get("excel_pass") or 0) for r in records)
    excel_fail = sum(int(r.get("excel_fail") or 0) for r in records)
    excel_updated = any(r.get("excel_updated") for r in records)
    toe_excel_updated = any(r.get("toe_excel_updated") for r in records)
    lines = [
        f"{bot_name()} - TRACE JSON run finished.",
        "",
        "All dropped JSON testcases are done (batch complete, not per-file).",
        (
            "Excel column L has been updated."
            if excel_updated
            else "Excel column L: no Python Verification rows to write for this drop."
        ),
    ]
    if toe_excel_updated:
        lines.append("TOE Excel Trace_TOE_Change.xlsx columns J and K have been updated.")
    lines.append("")
    lines.append(
        f"JSON testcases: {len(passed)} passed, {len(failed)} failed ({total} total)."
    )
    if excel_pass or excel_fail:
        lines.append(
            f"Excel Python Verification (column L): {excel_pass} Pass, {excel_fail} Fail."
        )
    if failed:
        lines.append("")
        lines.append("Failed JSONs:")
        for rec in failed:
            name = rec.get("file") or rec.get("json_file") or rec.get("testcase_id") or "?"
            tid = rec.get("testcase_id") or ""
            why = rec.get("error") or rec.get("reason") or "python asserts failed"
            extra = f" ({tid})" if tid and tid != name else ""
            lines.append(f"- {name}{extra}: {why}")
    lines.append("")
    lines.append("Do not re-run. This is the batch completion notice.")
    return "\n".join(lines)


def _drop_dirs() -> List[Path]:
    dirs: List[Path] = [
        GROK_BOT_MESSAGES_DIR,
        ROOT / "logs" / "master" / "trace_testing_bot",
        Path.home() / "GrokBot" / "trace",
    ]
    extra = _env("TRACE_GROK_BOT_DROP_DIR")
    if extra:
        dirs.insert(0, Path(extra))
    out: List[Path] = []
    seen = set()
    for folder in dirs:
        key = str(folder)
        if key in seen:
            continue
        seen.add(key)
        out.append(folder)
    return out


def _handshake_doc() -> Dict[str, Any]:
    inbox = GROK_BOT_MESSAGES_DIR / "inbox.json"
    reply = GROK_BOT_MESSAGES_DIR / "reply.json"
    return {
        "from": "TRACE master (Cursor)",
        "to": bot_name(),
        "channel": "local-exec file drop (127.0.0.1:1340 is down)",
        "folder": str(GROK_BOT_MESSAGES_DIR),
        "read": str(inbox),
        "write": str(reply),
        "rules": [
            f"Read {inbox}",
            "If event=handshake_activate: wake up / stay active. Optional PONG in reply.json. Do not re-run tests.",
            "If event=handshake_all_inputs_processed: all input JSONs are done. Report that. Do not re-run.",
            "If event=handshake_testcases_completed: Excel / testcase results are written. Report passed/failed. Do not re-run.",
            "If event=ping: write reply.json with the same id and text PONG. Do not re-run tests.",
            "If event=all_jsons_done: report JSON passed/failed (and Excel L Pass/Fail). Do not re-run.",
            "If event=status_update: read the message and acknowledge in chat. Do not re-run tests.",
            "Only react to a new inbox.json id you have not answered.",
            "Also append-read events.jsonl so overwritten inbox.json is not missed.",
        ],
    }


def _write_drop_files(payload: Dict[str, Any], text: str, log: LogFn) -> List[str]:
    written: List[str] = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = dict(payload)
    payload.setdefault("id", uuid.uuid4().hex)
    payload.setdefault("needs_reply", payload.get("event") == "ping")
    blob = json.dumps(payload, indent=2, ensure_ascii=True, default=str)
    handshake = json.dumps(_handshake_doc(), indent=2, ensure_ascii=True)
    for folder in _drop_dirs():
        try:
            folder.mkdir(parents=True, exist_ok=True)
            json_path = folder / "last_batch.json"
            inbox_path = folder / "inbox.json"
            txt_path = folder / "last_batch.txt"
            hist = folder / f"batch_{stamp}.json"
            json_path.write_text(blob, encoding="utf-8")
            inbox_path.write_text(blob, encoding="utf-8")
            hist.write_text(blob, encoding="utf-8")
            txt_path.write_text(text, encoding="utf-8")
            (folder / "latest.txt").write_text(text, encoding="utf-8")
            (folder / "handshake.json").write_text(handshake, encoding="utf-8")
            event = str(payload.get("event") or "")
            if event in (
                "handshake_all_inputs_processed",
                "handshake_testcases_completed",
                "all_jsons_done",
            ):
                (folder / "COMPLETE.json").write_text(blob, encoding="utf-8")
                (folder / "COMPLETE.txt").write_text(text, encoding="utf-8")
                log(f"Trace Testing Bot COMPLETE file: {folder / 'COMPLETE.txt'}")
            try:
                with (folder / "events.jsonl").open("a", encoding="utf-8") as ef:
                    ef.write(json.dumps(payload, ensure_ascii=True, default=str) + "\n")
            except OSError:
                pass
            written.append(str(inbox_path))
            log(f"Trace Testing Bot drop file: {inbox_path}")
        except OSError as exc:
            log(f"WARNING could not write bot drop in {folder}: {exc}")
    return written


def wait_for_bot_reply(msg_id: str, timeout_sec: float = 12.0, log: Optional[LogFn] = None) -> Optional[Dict[str, Any]]:
    log = log or (lambda m: print(m, flush=True))
    deadline = time.time() + max(0.0, timeout_sec)
    while time.time() < deadline:
        for folder in _drop_dirs():
            path = folder / "reply.json"
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            text = str(data.get("text") or data.get("message") or "")
            same_id = str(data.get("id") or "") == str(msg_id)
            pong = "PONG" in text.upper()
            if same_id or pong:
                log(f"Trace Testing Bot reply from {path}: {text or data}")
                return data
        time.sleep(0.5)
    log("no reply.json from Trace Testing Bot yet (local-exec must read inbox.json and write reply.json)")
    return None


def _post_json(url: str, body: Dict[str, Any], token: str = "") -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), raw[:500]
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return int(exc.code), (raw or str(exc))[:500]
    except Exception as exc:
        return 0, str(exc)[:500]


def _webhook_notify(text: str, payload: Dict[str, Any], log: LogFn) -> bool:
    url = _env("TRACE_GROK_BOT_WEBHOOK_URL") or _env("GROK_BOT_WEBHOOK_URL")
    if not url:
        log("Trace Testing Bot webhook URL not set (TRACE_GROK_BOT_WEBHOOK_URL)")
        return False
    token = _env("TRACE_GROK_BOT_WEBHOOK_KEY") or _env("GROK_BOT_WEBHOOK_KEY")
    body = {
        "source": "trace_stress_master",
        "event": "all_jsons_done",
        "bot": bot_name(),
        "text": text,
        "prompt": text,
        "passed": payload.get("json_passed_count"),
        "failed": payload.get("json_failed_count"),
        "payload": payload,
    }
    status, raw = _post_json(url, body, token)
    if 200 <= status < 300:
        log(f"Trace Testing Bot webhook accepted HTTP {status}")
        return True
    log(f"WARNING Trace Testing Bot webhook HTTP {status}: {raw}")
    return False


def _load_gateway() -> Optional[Dict[str, Any]]:
    env_json = _env("GROKBOT_GATEWAY_JSON") or _env("SAND_GATEWAY_JSON")
    candidates = []
    if env_json:
        candidates.append(Path(env_json))
    sand_root = _env("SAND_DATA_ROOT")
    if sand_root:
        candidates.append(Path(sand_root) / "gateway.json")
    user_data = _env("SAND_USER_DATA_DIR")
    if user_data:
        candidates.append(Path(user_data) / "sand-data" / "gateway.json")
    candidates.extend(
        [
            Path.home() / "sand-data" / "gateway.json",
            Path("/home/box/sand-data/gateway.json"),
            Path(r"C:\Users\karthik\sand-data\gateway.json"),
        ]
    )
    for path in candidates:
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data["_path"] = str(path)
                    return data
        except (OSError, json.JSONDecodeError):
            continue
    return None


def _gateway_origin(disc: Dict[str, Any]) -> str:
    env_url = _env("GROKBOT_GATEWAY_URL") or _env("SAND_GATEWAY_URL")
    if env_url:
        return env_url.rstrip("/")
    port = disc.get("port") or 1340
    host = disc.get("host") or disc.get("bind") or "127.0.0.1"
    if host in ("0.0.0.0", "::", "*"):
        host = "127.0.0.1"
    return f"http://{host}:{port}"


def _gateway_token(disc: Dict[str, Any]) -> str:
    return _env("SAND_GATEWAY_TOKEN") or str(disc.get("token") or "")


def _agent_name(agent: Any) -> str:
    if not isinstance(agent, dict):
        return ""
    for key in ("name", "title", "displayName", "label"):
        val = agent.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _agent_id(agent: Any) -> str:
    if not isinstance(agent, dict):
        return ""
    for key in ("id", "agentId", "uuid"):
        val = agent.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _match_trace_testing_agent(agents: List[Any]) -> Optional[str]:
    want = bot_name().lower()
    aliases = {want, "trace testing bot", "trace testing", "tracetesting"}
    for agent in agents:
        name = _agent_name(agent).lower()
        aid = _agent_id(agent)
        if name in aliases or "trace testing" in name:
            return aid or name
        if aid and aid.lower() == _env("TRACE_GROK_BOT_AGENT_ID").lower() and aid:
            return aid
    pinned = _env("TRACE_GROK_BOT_AGENT_ID")
    return pinned or None


def _gateway_notify(text: str, log: LogFn) -> bool:
    disc = _load_gateway()
    origin = _gateway_origin(disc or {})
    token = _gateway_token(disc or {})
    if not token and not disc:
        log("Trace Testing Bot local Grok gateway not found (no gateway.json)")
        return False
    headers_token = token
    status, raw = _post_json(f"{origin}/api/listAgents", {}, headers_token)
    agents: List[Any] = []
    if 200 <= status < 300:
        try:
            parsed = json.loads(raw) if raw else []
            if isinstance(parsed, list):
                agents = parsed
            elif isinstance(parsed, dict):
                agents = parsed.get("agents") or parsed.get("items") or []
        except json.JSONDecodeError:
            agents = []
    else:
        log(f"WARNING Grok gateway listAgents HTTP {status}: {raw}")
        return False
    agent_id = _match_trace_testing_agent(agents if isinstance(agents, list) else [])
    if not agent_id:
        log(f"WARNING Grok gateway has no agent named {bot_name()!r}")
        return False
    status, raw = _post_json(
        f"{origin}/api/sendPrompt",
        {"agentId": agent_id, "prompt": text},
        headers_token,
    )
    if 200 <= status < 300:
        log(f"Trace Testing Bot sendPrompt accepted HTTP {status}")
        return True
    log(f"WARNING Trace Testing Bot sendPrompt HTTP {status}: {raw}")
    return False


def notify_trace_testing_bot_batch(
    records: List[Dict[str, Any]],
    log: Optional[LogFn] = None,
) -> Dict[str, Any]:
    """Send one batch notice. Call only after ALL queued JSONs and Excel L."""
    log = log or (lambda m: print(m, flush=True))
    if os.environ.get("TRACE_MASTER_SKIP_BOT_NOTIFY", "").strip() in ("1", "true", "TRUE"):
        log("skip Trace Testing Bot notify (TRACE_MASTER_SKIP_BOT_NOTIFY=1)")
        return {"skipped": True}
    if not records:
        log("skip Trace Testing Bot notify (empty batch)")
        return {"skipped": True, "reason": "empty"}

    passed = sum(1 for r in records if r.get("json_passed") is True)
    failed = len(records) - passed
    excel_pass = sum(int(r.get("excel_pass") or 0) for r in records)
    excel_fail = sum(int(r.get("excel_fail") or 0) for r in records)
    text = format_batch_message(records)
    payload = {
        "event": "all_jsons_done",
        "bot": bot_name(),
        "when": datetime.now().isoformat(timespec="seconds"),
        "json_passed_count": passed,
        "json_failed_count": failed,
        "json_total": len(records),
        "excel_pass": excel_pass,
        "excel_fail": excel_fail,
        "excel_updated": any(r.get("excel_updated") for r in records),
        "toe_excel_updated": any(r.get("toe_excel_updated") for r in records),
        "message": text,
        "records": records,
    }
    log("=" * 72)
    log("ALL JSONS PROCESSED - notifying Trace Testing Bot (one batch message)")
    log(f"JSON passed={passed} failed={failed} total={len(records)}")
    if excel_pass or excel_fail:
        log(f"Excel L Pass={excel_pass} Fail={excel_fail}")
    for line in text.splitlines():
        log(f"  {line}")
    drops = _write_drop_files(payload, text, log)
    webhook_ok = _webhook_notify(text, payload, log)
    gateway_ok = _gateway_notify(text, log)
    if not webhook_ok and not gateway_ok:
        log(
            "Trace Testing Bot message saved to drop file. "
            "Set TRACE_GROK_BOT_WEBHOOK_URL (and TRACE_GROK_BOT_WEBHOOK_KEY) "
            "or local Grok gateway.json to deliver into the Bot chat."
        )
    log("=" * 72)
    return {
        "passed": passed,
        "failed": failed,
        "webhook": webhook_ok,
        "gateway": gateway_ok,
        "drops": drops,
    }


def probe_local_gateway(log: Optional[LogFn] = None) -> Dict[str, Any]:
    log = log or (lambda m: print(m, flush=True))
    origin = _gateway_origin(_load_gateway() or {})
    status, raw = _post_json(f"{origin}/api/listAgents", {}, _gateway_token(_load_gateway() or {}))
    log(f"Grok local gateway {origin}/api/listAgents -> HTTP {status} {raw[:180]}")
    return {"origin": origin, "status": status, "body": raw}


def ping_trace_testing_bot(log: Optional[LogFn] = None, wait_sec: float = 12.0) -> Dict[str, Any]:
    """Reachability check + PING. Waits briefly for reply.json via local-exec."""
    log = log or (lambda m: print(m, flush=True))
    msg_id = uuid.uuid4().hex
    text = (
        f"PING from TRACE master at {datetime.now().isoformat(timespec='seconds')}. "
        f"If you are {bot_name()} and available, write reply.json with id={msg_id} and text PONG."
    )
    payload = {
        "id": msg_id,
        "event": "ping",
        "bot": bot_name(),
        "when": datetime.now().isoformat(timespec="seconds"),
        "needs_reply": True,
        "message": text,
    }
    log("=" * 72)
    log(f"PING {bot_name()} id={msg_id}")
    drops = _write_drop_files(payload, text, log)
    webhook_ok = _webhook_notify(text, payload, log)
    gateway_ok = _gateway_notify(text, log)
    gw = probe_local_gateway(log)
    reply = wait_for_bot_reply(msg_id, timeout_sec=wait_sec, log=log)
    log("=" * 72)
    return {
        "id": msg_id,
        "webhook": webhook_ok,
        "gateway": gateway_ok,
        "gateway_http": gw.get("status"),
        "drops": drops,
        "reply": reply,
        "pong": bool(reply),
        "text": text,
    }


def send_handshake(
    event: str,
    text: str,
    *,
    log: Optional[LogFn] = None,
    extra: Optional[Dict[str, Any]] = None,
    needs_reply: Optional[bool] = None,
) -> Dict[str, Any]:
    """Write a handshake into grokBot_messages (and webhook/gateway if configured)."""
    log = log or (lambda m: print(m, flush=True))
    if os.environ.get("TRACE_MASTER_SKIP_BOT_NOTIFY", "").strip() in ("1", "true", "TRUE"):
        log(f"skip GrokBot handshake {event} (TRACE_MASTER_SKIP_BOT_NOTIFY=1)")
        return {"skipped": True, "event": event}
    msg_id = uuid.uuid4().hex
    if needs_reply is None:
        needs_reply = event in ("handshake_activate", "ping")
    payload: Dict[str, Any] = {
        "id": msg_id,
        "event": event,
        "handshake": True,
        "bot": bot_name(),
        "when": datetime.now().isoformat(timespec="seconds"),
        "from": "Cursor TRACE master",
        "needs_reply": bool(needs_reply),
        "message": text,
    }
    if extra:
        for key, val in extra.items():
            if key not in payload:
                payload[key] = val
    log("=" * 72)
    log(f"HANDSHAKE {bot_name()} event={event} id={msg_id}")
    for line in text.splitlines():
        log(f"  {line}")
    drops = _write_drop_files(payload, text, log)
    webhook_ok = _webhook_notify(text, payload, log)
    gateway_ok = _gateway_notify(text, log)
    log("=" * 72)
    return {
        "id": msg_id,
        "event": event,
        "webhook": webhook_ok,
        "gateway": gateway_ok,
        "drops": drops,
        "text": text,
    }


def send_update_to_bot(text: str, log: Optional[LogFn] = None) -> Dict[str, Any]:
    """Push a status note to Trace Testing Bot via drop files (and webhook/gateway if set)."""
    log = log or (lambda m: print(m, flush=True))
    msg_id = uuid.uuid4().hex
    payload = {
        "id": msg_id,
        "event": "status_update",
        "bot": bot_name(),
        "when": datetime.now().isoformat(timespec="seconds"),
        "needs_reply": False,
        "message": text,
    }
    log("=" * 72)
    log(f"UPDATE {bot_name()} id={msg_id}")
    for line in text.splitlines():
        log(f"  {line}")
    drops = _write_drop_files(payload, text, log)
    webhook_ok = _webhook_notify(text, payload, log)
    gateway_ok = _gateway_notify(text, log)
    log("=" * 72)
    return {
        "id": msg_id,
        "webhook": webhook_ok,
        "gateway": gateway_ok,
        "drops": drops,
        "text": text,
    }


if __name__ == "__main__":
    import sys

    cmd = (sys.argv[1] if len(sys.argv) > 1 else "ping").strip().lower()
    if cmd in ("ping", "health"):
        ping_trace_testing_bot()
    elif cmd in ("update", "status"):
        rest = " ".join(sys.argv[2:]).strip()
        if not rest:
            rest = (
                "Status from Cursor TRACE master: project is reachable. "
                "JSON master will notify you only after ALL queued JSONs finish and Excel column L is written. "
                "Local gateway 127.0.0.1:1340 is down; read inbox.json on this folder. Do not re-run tests."
            )
        send_update_to_bot(rest)
    else:
        print("usage: python notify_trace_testing_bot.py ping|update [message]")
        raise SystemExit(2)
