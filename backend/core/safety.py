"""Safety Guardrails & Command Classifier for Ghost.
Enforces the 3-tier safety valve for all system and GUI input actions.
"""
import re
from typing import List

BLOCKED_PATTERNS = [
    r"\bsudo\b",
    r"\bsu\b",
    r"\bpkill\b",
    r"\bkill\s+-9\b",
    r"\bpasswd\b",
    r"\b(dd|mkfs|fdisk|parted)\b",
    r"\b(iptables|ufw|nftables)\b",
    r"\b(systemctl|service)\b",
    r"/(etc|boot|sys|proc|dev)/",
    r"\brm\s+-[rf]*\s+/(?:\s|$)",  # rm -rf /
]

CONFIRM_PATTERNS = [
    r"\brm\b",
    r"\bmv\b",
    r"\bchmod\b",
    r"\bchown\b",
    r"\b(pip|npm|yarn|cargo)\s+install\b",
    r">\s*[^>]+",  # file overwrite redirection
]


def classify_shell_command(command: str) -> dict:
    """Classify a shell command into one of 3 safety tiers:
    - blocked: strictly forbidden, never runs
    - confirm: requires explicit user confirmation
    - safe: read-only or harmless, runs immediately
    """
    cmd = command.strip()

    # Check Tier 1: Blocked
    for pat in BLOCKED_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {
                "tier": "blocked",
                "reason": f"Command matches restricted pattern: {pat}",
            }

    # Check Tier 2: Confirmation required
    for pat in CONFIRM_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {
                "tier": "confirm",
                "reason": "Operation modifies or removes files/packages and requires confirmation.",
            }

    # Tier 3: Safe
    return {
        "tier": "safe",
        "reason": "Read-only or non-destructive command.",
    }


_KEY_ALIASES = {
    "control": "ctrl",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "control_l": "ctrl",
    "control_r": "ctrl",
    "alt_l": "alt",
    "alt_r": "alt",
    "shift_l": "shift",
    "shift_r": "shift",
    "meta": "super",
    "win": "super",
    "super_l": "super",
    "super_r": "super",
    "del": "delete",
}

BLOCKED_HOTKEY_COMBOS = [
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"ctrl", "alt", "backspace"}),
    frozenset({"super", "l"}),
]


def _normalize_key(key: str) -> str:
    k = key.strip().lower()
    return _KEY_ALIASES.get(k, k)


def classify_hotkey(keys: List[str]) -> dict:
    """Classify a keyboard shortcut/hotkey combination for GUI safety."""
    if not keys:
        return {"tier": "blocked", "reason": "Empty hotkey list."}

    normalized = frozenset(_normalize_key(k) for k in keys if k and k.strip())
    if not normalized:
        return {"tier": "blocked", "reason": "No valid keys provided."}

    for blocked in BLOCKED_HOTKEY_COMBOS:
        if blocked.issubset(normalized):
            return {
                "tier": "blocked",
                "reason": f"Hotkey {'+'.join(sorted(blocked))} is restricted by safety guardrails.",
            }

    if any(re.fullmatch(r"f[1-7]", k) for k in normalized) and {"ctrl", "alt"}.issubset(normalized):
        return {
            "tier": "blocked",
            "reason": "TTY switching hotkeys (Ctrl+Alt+F1..F7) are restricted.",
        }

    return {"tier": "safe", "reason": "Permitted GUI hotkey."}


def classify_input_text(text: str) -> dict:
    """Classify text intended for keyboard typing against dangerous shell patterns."""
    if not text:
        return {"tier": "safe", "reason": "Empty text."}

    for pat in BLOCKED_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return {
                "tier": "blocked",
                "reason": f"Typed text matches restricted pattern: {pat}",
            }

    return {"tier": "safe", "reason": "Permitted input text."}
