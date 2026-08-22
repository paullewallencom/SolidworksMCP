"""
Application Settings
--------------------
Everything the user can change about a session - which model answers, how
hard it thinks, whether tool calls need approving, and where the MCP server
lives - is one JSON file under %LOCALAPPDATA%.

Two backends can answer a message, and which one is chosen decides what the
session costs. 'claude_code' runs through the Claude Code CLI and is billed
to whatever subscription that CLI is signed in with; it needs no key here at
all. 'api' calls the Anthropic API directly and needs one.

The API key is therefore only relevant to the second backend. It is the one
field read from the environment first: a key in ANTHROPIC_API_KEY belongs to
the machine and is shared with every other tool on it; a key typed into the
Settings tab is written to the same JSON file, which is convenient but is
not a secret store, so the file is created with owner-only permissions and
the key is never sent back to the UI - only whether one is present.
"""

import json
import os
import stat
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .effort import EFFORT_ORDER

APP_DIR_NAME = "SolidworksMCP"
SETTINGS_FILE = "app.json"
API_KEY_ENV = "ANTHROPIC_API_KEY"

# Models the app offers. The list is what the picker shows; any other id the
# user types is still accepted, because model ids ship faster than releases
# of this application.
AVAILABLE_MODELS: List[Dict[str, str]] = [
    {"id": "claude-opus-5", "label": "Opus 5",
     "note": "Strongest planning; best for assemblies and multi-step jobs"},
    {"id": "claude-sonnet-5", "label": "Sonnet 5",
     "note": "Balanced; the default for everyday modelling"},
    {"id": "claude-haiku-4-5-20251001", "label": "Haiku 4.5",
     "note": "Fastest and cheapest; fine for reading the model"},
]

DEFAULT_MODEL = "claude-sonnet-5"

# Where the answers come from. The Claude Code CLI is the default because it
# spends a subscription the user most likely already has, rather than asking
# for a key and billing separately.
BACKENDS: List[Dict[str, str]] = [
    {"id": "claude_code", "label": "Claude Code",
     "note": "Uses the Claude Code CLI login and its plan; no API key"},
    {"id": "api", "label": "Anthropic API",
     "note": "Calls the API directly; needs a key and bills credits"},
]
BACKEND_IDS = [backend["id"] for backend in BACKENDS]
DEFAULT_BACKEND = "claude_code"

# Effort choices, in the order the picker shows them. 'auto' hands the
# decision to the classifier in effort.py.
EFFORT_CHOICES = ["auto"] + EFFORT_ORDER

# The thinking budget has to stay below max_tokens, and the largest budget
# offered is 32768.
DEFAULT_MAX_TOKENS = 64000
MIN_MAX_TOKENS = 4096
MAX_MAX_TOKENS = 128000


def config_dir() -> str:
    """The per-user folder holding the settings file."""
    base = (os.environ.get("LOCALAPPDATA")
            or os.environ.get("XDG_CONFIG_HOME")
            or os.path.join(os.path.expanduser("~"), ".config"))
    return os.path.join(base, APP_DIR_NAME)


def config_path() -> str:
    return os.path.join(config_dir(), SETTINGS_FILE)


def default_server_command() -> List[str]:
    """
    How to start the MCP server this app talks to.

    The server that ships alongside this package is the one to run, and it
    is run with the interpreter already executing - inside a virtual
    environment, plain 'python' is often a different one.
    """
    import sys

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [sys.executable, os.path.join(here, "solidworks_mcp_server.py")]


@dataclass
class Settings:
    """One user's configuration."""

    backend: str = DEFAULT_BACKEND
    model: str = DEFAULT_MODEL
    effort: str = "auto"
    max_tokens: int = DEFAULT_MAX_TOKENS
    # When true, tool calls that change the model run without asking. The
    # read-only tools never ask either way.
    auto_approve: bool = False
    api_key: str = ""
    server_command: List[str] = field(default_factory=default_server_command)
    # Extra guidance appended to the system prompt, for shop conventions the
    # agent cannot infer - default material, drawing standard, units.
    system_prompt_extra: str = ""
    # Where the Claude Code CLI lives, for installs the SDK cannot find on
    # its own. Empty means 'let the SDK look', which is the normal case.
    cli_path: str = ""

    # --- validation ------------------------------------------------------
    def normalized(self) -> "Settings":
        """
        A copy with every field inside its allowed range.

        Settings arrive from a JSON file that a user may have edited and from
        a UI that may be older than this code, so nothing is taken on trust.
        """
        backend = (self.backend or "").strip().lower() or DEFAULT_BACKEND
        if backend not in BACKEND_IDS:
            backend = DEFAULT_BACKEND
        model = (self.model or "").strip() or DEFAULT_MODEL
        effort = (self.effort or "auto").strip().lower()
        if effort not in EFFORT_CHOICES:
            effort = "auto"
        try:
            max_tokens = int(self.max_tokens)
        except (TypeError, ValueError):
            max_tokens = DEFAULT_MAX_TOKENS
        max_tokens = max(MIN_MAX_TOKENS, min(MAX_MAX_TOKENS, max_tokens))

        command = [str(part) for part in (self.server_command or []) if
                   str(part).strip()]
        if not command:
            command = default_server_command()

        return Settings(
            backend=backend,
            model=model,
            effort=effort,
            max_tokens=max_tokens,
            auto_approve=bool(self.auto_approve),
            api_key=(self.api_key or "").strip(),
            server_command=command,
            system_prompt_extra=(self.system_prompt_extra or "").strip(),
            cli_path=(self.cli_path or "").strip(),
        )

    # --- key -------------------------------------------------------------
    def resolve_api_key(self) -> str:
        """
        The key to authenticate with, environment first.

        A key in the environment is the one the rest of the machine already
        uses, so it wins over a stale one saved in the file.
        """
        return os.environ.get(API_KEY_ENV, "").strip() or self.api_key

    def has_api_key(self) -> bool:
        return bool(self.resolve_api_key())

    def needs_api_key(self) -> bool:
        """Whether the chosen backend cannot run without a key."""
        return self.backend == "api" and not self.has_api_key()

    def api_key_source(self) -> Optional[str]:
        if os.environ.get(API_KEY_ENV, "").strip():
            return "environment"
        if self.api_key:
            return "settings"
        return None

    # --- serialization ---------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def public_dict(self) -> Dict[str, Any]:
        """
        What the UI is allowed to see.

        The key itself never leaves the process; the UI only needs to know
        whether one exists and where it came from, so it can tell the user to
        enter one rather than showing a failed request.
        """
        data = self.to_dict()
        data.pop("api_key", None)
        data["has_api_key"] = self.has_api_key()
        data["api_key_source"] = self.api_key_source()
        data["models"] = AVAILABLE_MODELS
        data["effort_choices"] = EFFORT_CHOICES
        data["backends"] = BACKENDS
        data["needs_api_key"] = self.needs_api_key()
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Settings":
        known = {f for f in cls.__dataclass_fields__}
        clean = {k: v for k, v in (data or {}).items() if k in known}
        return cls(**clean).normalized()


def load_settings(path: Optional[str] = None) -> Settings:
    """
    Read the settings file, falling back to defaults.

    A missing file is the first run. A corrupt one is not worth stopping the
    app for either - the defaults work, and the next save rewrites it.
    """
    target = path or config_path()
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (FileNotFoundError, ValueError, OSError):
        return Settings().normalized()
    if not isinstance(data, dict):
        return Settings().normalized()
    return Settings.from_dict(data)


def save_settings(settings: Settings, path: Optional[str] = None) -> str:
    """
    Write the settings file and return where it went.

    The file may hold an API key, so it is written with owner-only
    permissions. On Windows the chmod is close to a no-op, which is why the
    key is optional and the environment variable is the recommended route.
    """
    target = path or config_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    payload = json.dumps(settings.normalized().to_dict(), indent=2)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(payload)
    try:
        os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        # Permission models differ; failing to tighten the file is not a
        # reason to lose the settings that were just saved.
        pass
    return target


def update_settings(changes: Dict[str, Any],
                    path: Optional[str] = None) -> Settings:
    """
    Apply a partial update from the UI and persist the result.

    An empty api_key in the update means 'leave it alone' rather than 'clear
    it', because the UI never receives the current key and so cannot send it
    back. Clearing is a separate, explicit request.
    """
    current = load_settings(path)
    data = current.to_dict()
    for key, value in (changes or {}).items():
        if key not in data:
            continue
        if key == "api_key":
            text = (value or "").strip()
            if not text:
                continue
            data[key] = text
        else:
            data[key] = value
    if (changes or {}).get("clear_api_key"):
        data["api_key"] = ""
    updated = Settings.from_dict(data)
    save_settings(updated, path)
    return updated
