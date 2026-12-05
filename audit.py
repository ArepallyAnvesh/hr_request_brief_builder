"""Append-only audit log (JSON lines). Stores only MASKED request text plus a hash."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from hr import HRAnalysis, mask_pii

LOG_PATH = Path(__file__).parent / "data" / "audit_log.jsonl"


def log_event(action: str, a: HRAnalysis, actor: str = "", note: str = "",
              path: Path | None = None) -> dict:
    """action: analyzed | followup_logged | approved | rejected | exported"""
    path = Path(path or LOG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    masked, _ = mask_pii(a.request)
    entry = {
        "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "action": action,
        "actor": actor or "unknown",
        "request_type": a.rtype,
        "verdict": a.verdict,
        "missing": [c.key for c in a.missing],
        "pii_found": a.pii,
        "request_sha256": hashlib.sha256(masked.encode()).hexdigest()[:16],
        "excerpt_masked": masked[:160],
        "note": note,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_log(path: Path | None = None) -> list[dict]:
    path = Path(path or LOG_PATH)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
