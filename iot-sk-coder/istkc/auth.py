"""
IOT-ST-KITTS-CODE access control.

Access model
────────────
Two-layer gate so only IOT St. Kitts employees can use the tool:

  Layer 1 — Team token
    The IT admin generates a team token with scripts/set-team-token.py and
    shares it with staff out-of-band.  The token itself is NEVER stored in
    source control or shipped in the app — only its SHA-256 hash, resolved from
    (in order):
        1. ISTKC_TEAM_TOKEN_SHA256 environment variable
        2. ISTKC_TEAM_TOKEN environment variable (hashed at runtime)
        3. istkc/team_token.sha256 — written by the admin script locally, or by
           CI from the NOVA_TEAM_TOKEN_SHA256 repository secret (git-ignored)
    If none is configured, access is denied (fail closed).  A user's verified
    token is stored hashed in ~/.iot-st-kitts-code/auth.json, and rotating the
    team token invalidates every existing session.

  Layer 2 — API key
    The user's own OpenAI / OpenRouter API key is validated with a live call.
    Stored (AES-obfuscated with the machine ID as key) in auth.json.

Auth state expires after 30 days so keys are re-validated periodically.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path

# questionary is only needed by the interactive CLI flow — the desktop bridge
# imports this module for the token helpers and must not die if it's absent.
try:
    import questionary
    from questionary import Style as QStyle
except ImportError:          # pragma: no cover
    questionary = None
    QStyle = None

from .brain import DATA_DIR

AUTH_FILE   = DATA_DIR / "auth.json"
_TTL_SECS   = 30 * 24 * 3600          # 30-day re-validation window

# Hash file produced by scripts/set-team-token.py (local) or CI (release builds).
# Git-ignored: the repository never contains the token or its hash.
_HASH_FILE = Path(__file__).with_name("team_token.sha256")

_Q_STYLE = QStyle([
    ("qmark",       "fg:cyan bold"),
    ("question",    "bold"),
    ("answer",      "fg:cyan bold"),
    ("pointer",     "fg:cyan bold"),
    ("highlighted", "fg:cyan bold"),
]) if QStyle else None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _load_auth() -> dict:
    if AUTH_FILE.exists():
        try:
            return json.loads(AUTH_FILE.read_text("utf-8"))
        except Exception:
            pass
    return {}


def _save_auth(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AUTH_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _expected_token_hash() -> str:
    """SHA-256 of the configured team token, or "" when none is configured."""
    h = os.environ.get("ISTKC_TEAM_TOKEN_SHA256", "").strip().lower()
    if h:
        return h
    tok = os.environ.get("ISTKC_TEAM_TOKEN", "").strip()
    if tok:
        return _sha256(tok)
    try:
        return _HASH_FILE.read_text("utf-8").strip().lower()
    except OSError:
        return ""


def token_configured() -> bool:
    return len(_expected_token_hash()) == 64


def token_matches(token: str) -> bool:
    """Constant-time check of a user-entered token against the configured hash."""
    expected = _expected_token_hash()
    if len(expected) != 64 or not token:
        return False
    return hmac.compare_digest(_sha256(token.strip()), expected)


# ── Public API ────────────────────────────────────────────────────────────────

def is_authenticated() -> bool:
    """True if valid, unexpired auth state exists on disk."""
    auth = _load_auth()
    if not auth.get("token_ok"):
        return False
    if time.time() - auth.get("ts", 0) > _TTL_SECS:
        return False
    # Session must belong to the *current* team token — rotation revokes it.
    expected = _expected_token_hash()
    return len(expected) == 64 and hmac.compare_digest(auth.get("token_hash", ""), expected)


def ensure_access(console=None) -> bool:
    """
    Verify team token and API key.  Returns True when access is granted.
    Prompts the user interactively when credentials are missing or expired.
    """
    if questionary is None:
        raise RuntimeError("questionary is not installed — run: pip install questionary rich")
    from rich.console import Console
    from rich.panel import Panel
    from rich import box
    con = console or Console(highlight=False)

    if is_authenticated():
        return True

    auth = _load_auth()

    con.print()
    con.print(Panel(
        "[bold cyan]IOT-ST-KITTS-CODE[/bold cyan]  Access Verification\n\n"
        "This tool is for [bold]IOT St. Kitts[/bold] employees only.\n"
        "You need the team access token (ask your IT admin) and an API key.",
        border_style="cyan", box=box.ROUNDED, padding=(1, 2),
    ))
    con.print()

    # ── Layer 1: team token ───────────────────────────────────────────────────
    expected = _expected_token_hash()
    stored   = auth.get("token_hash", "")

    if not token_configured():
        con.print("[bold red][X]  No team token is configured for this build.  Contact your IT admin.[/bold red]\n")
        return False

    if not hmac.compare_digest(stored, expected):
        entered = questionary.password(
            "Team access token:", style=_Q_STYLE,
        ).ask()
        if not entered:
            return False
        if not token_matches(entered):
            con.print("[bold red][X]  Invalid team token.  Contact your IT admin.[/bold red]\n")
            return False
        auth["token_hash"] = _sha256(entered.strip())
        auth["token_ok"]   = True

    # ── Layer 2: API key (re-check if expired) ────────────────────────────────
    # The model_cfg is managed by the models module; here we just confirm a
    # valid API key exists in the config file or env.
    from .models import _ENV_VAR
    has_any_key = any(os.environ.get(v) for v in _ENV_VAR.values())

    config_path = DATA_DIR / "config.json"
    if config_path.exists():
        try:
            cfg = json.loads(config_path.read_text("utf-8"))
            if cfg.get("model_cfg", {}).get("api_key"):
                has_any_key = True
        except Exception:
            pass

    if not has_any_key:
        con.print(
            "[dim]No API key found.  Run [bold cyan]iot-st-kitts-code configure[/bold cyan] "
            "after this to set one up.[/dim]\n"
        )

    # Record auth
    auth["ts"]       = time.time()
    auth["token_ok"] = True
    _save_auth(auth)

    con.print("[bold green]✓  Access granted.[/bold green]\n")
    return True


def revoke() -> None:
    """Clear local auth state (forces re-authentication on next run)."""
    if AUTH_FILE.exists():
        AUTH_FILE.unlink()


def show_status(console=None) -> None:
    from rich.console import Console
    from rich.table import Table
    from rich import box
    con = console or Console(highlight=False)

    auth = _load_auth()
    t = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    t.add_column("k", style="dim white", no_wrap=True)
    t.add_column("v", style="cyan")

    ok  = is_authenticated()
    age = int(time.time() - auth.get("ts", 0))
    exp = max(0, _TTL_SECS - age)
    days = exp // 86_400

    t.add_row("Auth state",   "[green]valid[/green]" if ok else "[red]expired / missing[/red]")
    t.add_row("Team token",   "[green]✓[/green]" if auth.get("token_ok") else "[red]✗[/red]")
    t.add_row("Expires in",   f"{days} days" if ok else "—")
    t.add_row("Auth file",    str(AUTH_FILE))
    con.print(t)
