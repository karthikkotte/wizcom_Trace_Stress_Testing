"""
Ollama-based Commission validation using docs/comission.md as context.
Used by process_json_testcases_Gem.py (and optionally Rates/Nemo) for llm_validate_commission actions.
"""
import json
import logging
from pathlib import Path
from typing import Dict, Any, Tuple, Optional

# Ollama Configuration
OLLAMA_PATH = Path("F:/Apps/Ollama")
OLLAMA_BASE_URL = "http://localhost:11434"
MODEL_STAGE1 = "llama3.1:8b"

# Default path to Commission spec (relative to project root / cwd)
DEFAULT_SPEC_PATH = Path("docs/comission.md")

logger = logging.getLogger(__name__)


def load_spec(spec_path: Optional[Path] = None) -> str:
    """Load TRACE Commission & NoRemunerationIndicator spec from docs/comission.md."""
    path = spec_path or DEFAULT_SPEC_PATH
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.exists():
        raise FileNotFoundError(f"Commission spec not found: {path}")
    return path.read_text(encoding="utf-8", errors="replace").strip()


def call_ollama(
    prompt: str,
    model: str = MODEL_STAGE1,
    base_url: str = OLLAMA_BASE_URL,
    system: Optional[str] = None,
    timeout: int = 120,
) -> Tuple[bool, str]:
    """
    Call Ollama API. Returns (success, response_text).
    Uses /api/generate with prompt; if system is provided, uses /api/chat for better instruction following.
    """
    try:
        import urllib.request
        import urllib.error
    except ImportError:
        return False, "urllib not available"

    url = f"{base_url.rstrip('/')}/api/chat" if system else f"{base_url.rstrip('/')}/api/generate"
    if system:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
    else:
        payload = {"model": model, "prompt": prompt, "stream": False}

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if system:
            text = (body.get("message") or {}).get("content") or ""
        else:
            text = body.get("response") or ""
        return True, (text or "").strip()
    except urllib.error.URLError as e:
        err = str(e.reason) if getattr(e, "reason", None) else str(e)
        return False, f"Ollama request failed: {err}"
    except json.JSONDecodeError as e:
        return False, f"Ollama response invalid JSON: {e}"
    except Exception as e:
        return False, f"Ollama error: {e}"


def validate_commission_with_llm(
    trade_context: Dict[str, Any],
    spec_path: Optional[Path] = None,
    model: str = MODEL_STAGE1,
    base_url: str = OLLAMA_BASE_URL,
    log_prefix: str = "",
) -> Tuple[bool, str]:
    """
    Validate trade commission logic against docs/comission.md using Ollama.
    trade_context: dict of field names to values (e.g. ind_no_remuneration, id_cpcty_trd, market_type, etc.)
    Returns (success, response_text). success is True if the LLM call succeeded; response may still indicate violations.
    """
    spec_text = load_spec(spec_path)
    context_str = json.dumps(trade_context, indent=2)

    system = (
        "You are a TRACE reporting validator. Use ONLY the following technical specification to validate "
        "commission and No Remuneration Indicator logic. Answer concisely: state whether the trade is ACCEPT or "
        "REJECT per the spec, and if REJECT cite the rule and reject code (e.g. 201, 202, 203, 009, 051, 095, 156/157)."
    )
    prompt = (
        f"## TRACE Commission & NoRemunerationIndicator Specification\n\n{spec_text}\n\n"
        "---\n\n"
        "## Trade context to validate\n\n"
        f"```json\n{context_str}\n```\n\n"
        "Validate the above trade's commission / NoRemunerationIndicator logic per the specification. "
        "Reply with: ACCEPT or REJECT, and if REJECT the reason and reject code."
    )

    logger.info("%s Calling Ollama (%s) for commission validation...", log_prefix, model)
    ok, response = call_ollama(prompt, model=model, base_url=base_url, system=spec_text)
    if not ok:
        logger.warning("%s LLM validation call failed: %s", log_prefix, response)
        return False, response
    logger.info("%s LLM validation response: %s", log_prefix, response[:500] if len(response) > 500 else response)
    return True, response
