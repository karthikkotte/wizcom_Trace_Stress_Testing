"""Dual console + file logger for the TRACE JSON master."""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Optional, TextIO

ROOT = Path(__file__).resolve().parent.parent
MASTER_LOG_DIR = ROOT / "logs" / "master"
MASTER_LOG = MASTER_LOG_DIR / "master.log"

_lock = threading.Lock()


def _stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def log(msg: str, extra_file: Optional[TextIO] = None) -> None:
    """Write every line to stdout and logs/master/master.log (and optional extra file)."""
    text = msg if isinstance(msg, str) else str(msg)
    stamp = _stamp()
    MASTER_LOG_DIR.mkdir(parents=True, exist_ok=True)
    chunks = text.splitlines() or [""]
    with _lock:
        with MASTER_LOG.open("a", encoding="utf-8", errors="replace") as fh:
            for raw in chunks:
                line = f"{stamp}  {raw}"
                try:
                    print(line, flush=True)
                except UnicodeEncodeError:
                    print(line.encode("ascii", "replace").decode("ascii"), flush=True)
                fh.write(line + "\n")
                if extra_file is not None:
                    extra_file.write(line + "\n")
            if extra_file is not None:
                extra_file.flush()


def log_block(title: str, body: str) -> None:
    body = (body or "").rstrip()
    if not body:
        log(f"{title} (empty)")
        return
    log(f"{title} ({len(body)} chars):\n{body}")
