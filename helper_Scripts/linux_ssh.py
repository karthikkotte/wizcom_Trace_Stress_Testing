"""Shared SSH helpers for start/stop scripts on the TRACE Linux host."""

from __future__ import annotations

import logging
import shlex
import time
from typing import Any, Dict, Optional, Tuple

try:
    import paramiko

    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False

# Paramiko prints noisy "Exception (client): Error reading SSH protocol banner..."
# to the root logger when parallel connects are rejected — keep console clean.
for _name in ("paramiko", "paramiko.transport", "paramiko.auth_handler"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)


def script_workdir_from_command(command: str) -> Optional[str]:
    """If command runs a start*.sh by absolute path, return that script's directory."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    for tok in tokens:
        lower = tok.lower().replace("\\", "/")
        if lower.endswith(
            ("/start.sh", "/start_secondary.sh", "/start_primary.sh", "/stop.sh",
             "/stop_secondary.sh", "/stop_primary.sh")
        ) or lower in (
            "start.sh",
            "start_secondary.sh",
            "start_primary.sh",
            "stop.sh",
            "stop_secondary.sh",
            "stop_primary.sh",
        ):
            path = tok.replace("\\", "/")
            if "/" not in path:
                return None
            return path.rsplit("/", 1)[0] or "/"
    return None


def wrap_start_script_command(command: str) -> str:
    """
    Gateway start.sh needs CWD = app dir (for ./config). Also detach with nohup
    so the SSH session does not hang on the long-lived Java process.
    """
    lower = command.lower()
    if not any(
        tok in lower
        for tok in (
            "start_secondary.sh",
            "start_primary.sh",
            "start.sh",
        )
    ):
        return command

    workdir = script_workdir_from_command(command)
    out_file = "/tmp/trace_stress_start.out"
    if workdir:
        inner = (
            f"cd {shlex.quote(workdir)} || {{ echo START_FAILED: cannot cd {shlex.quote(workdir)}; exit 1; }}; "
            f"echo START_CWD:$(pwd); "
            f"nohup {command} >{out_file} 2>&1 & "
            f"echo STARTED_PID:$!; "
            f"sleep 8; "
            f"echo '---- start.out (tail) ----'; "
            f"tail -80 {out_file} 2>/dev/null || true; "
            f"if grep -qiE 'FileNotFoundException|Unable To Load File|Exception in thread' {out_file} 2>/dev/null; then "
            f"  echo START_FAILED: errors in {out_file}; exit 1; "
            f"fi; "
            f"exit 0"
        )
    else:
        inner = (
            f"nohup {command} >{out_file} 2>&1 & "
            f"echo STARTED_PID:$!; "
            f"sleep 8; "
            f"echo '---- start.out (tail) ----'; "
            f"tail -80 {out_file} 2>/dev/null || true; "
            f"exit 0"
        )
    return f"bash -lc {shlex.quote(inner)}"


def wrap_stop_script_command(command: str) -> str:
    """Run stop*.sh from its own directory when given an absolute path."""
    lower = command.lower()
    if not any(tok in lower for tok in ("stop_secondary.sh", "stop_primary.sh", "stop.sh")):
        return command
    workdir = script_workdir_from_command(command)
    if not workdir:
        return command
    inner = (
        f"export TERM=xterm; "
        f"cd {shlex.quote(workdir)} || exit 1; "
        f"{command}; "
        f"exit 0"
    )
    return f"bash -lc {shlex.quote(inner)}"


def run_linux_command(
    linux_credentials: Dict[str, Any],
    command: str,
    timeout: Optional[int] = 60,
) -> Tuple[str, str, int]:
    """Run a command on a remote Linux host via SSH. Returns (stdout, stderr, exit_code)."""
    if not HAS_PARAMIKO:
        raise RuntimeError("paramiko is required for 'linux' actions. Install with: pip install paramiko")
    host = linux_credentials.get("host", "")
    port = int(linux_credentials.get("port", 22))
    username = linux_credentials.get("username", "")
    password = linux_credentials.get("password", "")
    if not host or not username:
        raise ValueError("linux_credentials must include 'host' and 'username'")

    timeout_sec = float(timeout or 60)
    remote_cmd = wrap_start_script_command(command)
    if remote_cmd == command:
        remote_cmd = wrap_stop_script_command(command)

    # Brief retries absorb sshd MaxStartups / dual-runner connection storms.
    last_exc: Optional[BaseException] = None
    for attempt in range(1, 4):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=host,
                port=port,
                username=username,
                password=password or None,
                timeout=min(30.0, timeout_sec),
                banner_timeout=min(30.0, timeout_sec),
                auth_timeout=min(30.0, timeout_sec),
            )
            # For start wrappers we already sleep ~8s inside; allow a bit more headroom.
            effective_timeout = max(timeout_sec, 90.0) if remote_cmd != command else timeout_sec
            stdin, stdout, stderr = client.exec_command(remote_cmd, timeout=effective_timeout)
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
            exit_code = stdout.channel.recv_exit_status()
            return (out, err, exit_code)
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            retryable = any(
                s in msg
                for s in (
                    "error reading ssh protocol banner",
                    "connection reset",
                    "connection aborted",
                    "timed out",
                    "eof",
                )
            )
            if (not retryable) or attempt >= 3:
                raise
            time.sleep(0.4 * attempt)
        finally:
            try:
                client.close()
            except Exception:
                pass
    if last_exc:
        raise last_exc
    raise RuntimeError("SSH connect failed with no exception")
