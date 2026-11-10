"""Run local Windows commands / batch files for JSON testcase actions."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

SanitizeFn = Callable[[str], str]


def run_windows_command(
    command_or_path: str,
    *,
    cwd: Optional[str] = None,
    timeout_sec: Optional[int] = 60,
    background: bool = False,
) -> Tuple[str, str, int]:
    """Run a .bat file or cmd /c command on the local Windows host."""
    raw = str(command_or_path).strip()
    if not raw:
        return "", "empty command", 1

    path = Path(raw)
    if path.suffix.lower() == ".bat" and path.is_file():
        cmd = ["cmd", "/c", str(path)]
        work_dir = cwd or str(path.parent)
    else:
        cmd = ["cmd", "/c", raw]
        work_dir = cwd

    if background:
        subprocess.Popen(
            cmd,
            cwd=work_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
        return "", "", 0

    completed = subprocess.run(
        cmd,
        cwd=work_dir,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        shell=False,
    )
    return (
        completed.stdout or "",
        completed.stderr or "",
        int(completed.returncode),
    )


def execute_windows_local_command(
    action: Dict[str, Any],
    *,
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
) -> None:
    """Run ``windows`` / ``windows_command`` action from JSON."""
    command = (
        action.get("windows_command")
        or action.get("windows_bat")
        or action.get("command")
        or ""
    ).strip()
    if not command:
        msg = f"{log_prefix} Step {step_id}: windows action has no command, skipping"
        logger.warning(sanitize_for_logging(msg))
        return

    background = bool(action.get("background", False))
    timeout_sec = action.get("timeout")
    cwd = action.get("cwd") or action.get("working_directory")

    logger.info(
        sanitize_for_logging(
            f"{log_prefix} Step {step_id}: Running locally: {command}"
            + (" (background)" if background else "")
        )
    )
    print(f"{log_prefix} Step {step_id}: Running locally: {command}")

    try:
        stdout, stderr, exit_code = run_windows_command(
            command,
            cwd=str(cwd) if cwd else None,
            timeout_sec=int(timeout_sec) if timeout_sec is not None else (15 if background else 120),
            background=background,
        )
    except subprocess.TimeoutExpired as e:
        err = f"{log_prefix} Step {step_id}: Windows command timed out: {command}"
        logger.error(sanitize_for_logging(err))
        print(f"❌ {err}")
        raise TimeoutError(err) from e
    except Exception as e:
        err = f"{log_prefix} Step {step_id}: Windows command failed: {e}"
        logger.error(sanitize_for_logging(err))
        print(f"❌ {err}")
        raise

    if stdout.strip():
        print(f"{log_prefix} Step {step_id}: stdout: {stdout.strip()[:500]}")
    if stderr.strip():
        logger.warning(
            sanitize_for_logging(f"{log_prefix} Step {step_id}: stderr: {stderr.strip()[:500]}")
        )
    if not background and exit_code != 0:
        logger.warning(
            sanitize_for_logging(f"{log_prefix} Step {step_id}: exit_code={exit_code}")
        )
