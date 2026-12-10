"""Which groups of the plugin's tools a profile gets (work-only teammates).

A teammate bot answers other bots' asks: the ``work_*`` tools and nothing
else the plugin offers. It has no phone to reach, no health or location to
read, and nothing to notify. ``tool_groups`` in the profile's own config.yaml
under ``plugins.entries.conduit_push.settings`` keeps it to the groups it
names. That is where Hermes keeps a plugin's settings, and where its Plugins
page edits the ones plugin.yaml's ``config_schema`` declares, so the setting
is one line in the profile and no code of its own:

- absent, or ``all``: every tool, as before (the default, so the profile a
  person talks to is unchanged).
- ``[work]``: the work tools alone - work_reply, work_ask, work_start,
  work_send, work_read, work_list, work_stop, work_close, work_note,
  work_progress, work_propose, work_directory, work_tell.
- ``[rooms]``: the Linked Rooms tools (conduit_room, conduit_ask_owner,
  conduit_free_busy, conduit_ask_linked, conduit_room_work).
- ``[phone]``: the user's phone and what Conduit shares with Hermes -
  calendar, contacts, health, location, maps, pages, calls, notifications,
  Pulse, reactions.
- ``[work, rooms]`` and the like: the union of the groups named.

A restricted profile (any setting other than every group) is also never
paired with the user's phone and never reads another profile's phone data:
``dashboard/api/pairing.py`` refuses to pair it, and ``profile_sharing``
hands it its own empty store rather than a shared one.

Anything the setting can't be read as - an unknown group name, a typo, a
value that isn't a group, ``[]`` - loads NO tool at all and is logged once: a
profile whose setting is wrong keeps nothing rather than everything (fail
closed). A tool this file doesn't know belongs to no group for the same
reason, so a profile restricted to ``work`` never gains a tool added later
without the table being taught about it (and ``tests/test_tool_groups.py``
checks the manifest's tools are all in it).

Only the standard library (plus this Hermes' own config reader where it has
one), because the dashboard loads this file inside the private package its
stores import (``conduit_push_dashboard_pkg``).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

PLUGIN = "conduit_push"
KEY = "tool_groups"
ALL = "all"

# The work tools: what a bot needs to answer another bot's ask and run the
# work a Bot Chat coordinates (work_tool.TOOLS and WORKER_TOOLS).
WORK_TOOLS = frozenset({
    "work_list", "work_start", "work_send", "work_stop", "work_read", "work_close", "work_ask", "work_reply",
    "work_tell", "work_note", "work_propose", "work_directory", "work_progress",
})
# Linked Rooms: a room's own tool, its owner's asks and a room's work.
ROOM_TOOLS = frozenset({
    "conduit_room", "conduit_ask_owner", "conduit_free_busy", "conduit_ask_linked", "conduit_room_work",
})
# The user's phone, and everything Conduit shares with Hermes about it.
PHONE_TOOLS = frozenset({
    "conduit_call_user", "conduit_call_watch", "conduit_watch_report", "conduit_settings", "conduit_present",
    "conduit_show", "conduit_notify", "conduit_chat_done", "conduit_page_publish", "conduit_page_list",
    "conduit_page_read", "conduit_page_data", "conduit_pulse_add", "conduit_react", "conduit_health",
    "conduit_inbox", "conduit_location", "conduit_user_computer", "conduit_maps", "conduit_calendar",
    "conduit_phone", "conduit_photos", "conduit_contacts",
})

TOOL_GROUPS: dict[str, frozenset[str]] = {
    "work": WORK_TOOLS,
    "rooms": ROOM_TOOLS,
    "phone": PHONE_TOOLS,
}
GROUP_NAMES = tuple(TOOL_GROUPS)
EVERY_TOOL = frozenset().union(*TOOL_GROUPS.values())
# The skills the plugin registers with its tools (register_skill): each one
# teaches the phone, so a profile without that group gets none of them.
SKILL_GROUPS: dict[str, str] = {
    "calling-the-user": "phone",
    "drawing-boards": "phone",
    "reading-health-data": "phone",
    "using-location": "phone",
    "using-calendar": "phone",
}
EVERY_SKILL = frozenset(SKILL_GROUPS)

_lock = threading.Lock()
# Config path -> (mtime_ns, size, the setting as read): read again on change.
_cache: dict[str, tuple[int, int, Any]] = {}
_logged: set[str] = set()


class _Missing:
    """The setting isn't written at all: every group, as before."""


_MISSING = _Missing()


def _once(what: str, message: str, *args: Any) -> None:
    with _lock:
        if what in _logged:
            return
        _logged.add(what)
    logger.warning(message, *args)


def _clear() -> None:
    """Forgets what was read and what was logged (tests, and a reload)."""
    with _lock:
        _cache.clear()
        _logged.clear()


def _read(config_path: Path) -> Any:
    """The ``tool_groups`` value from one config.yaml, or _MISSING."""
    try:
        from hermes_cli.config_effective import load_user_config_effective
    except Exception:  # noqa: BLE001 - an older Hermes, or none: the file as written
        try:
            import yaml
        except Exception:  # noqa: BLE001 - no reader at all: the default
            return _MISSING
        try:
            config = yaml.safe_load(config_path.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001 - a broken file: the default
            return _MISSING
    else:
        try:
            config = load_user_config_effective(config_path)
        except Exception:  # noqa: BLE001
            return _MISSING
    section: Any = config
    for name in ("plugins", "entries", PLUGIN, "settings"):
        section = section.get(name) if isinstance(section, dict) else None
    if not isinstance(section, dict):
        return _MISSING
    return section.get(KEY, _MISSING)


def _hermes_home() -> Path:
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home())


def _setting(home: Optional[Path] = None) -> Any:
    """The profile's ``tool_groups`` value, read again when the file changes."""
    try:
        home = Path(home) if home is not None else Path(_hermes_home())
    except Exception:  # noqa: BLE001 - no Hermes runtime to say where this profile is
        logger.debug("conduit_push: no Hermes home to read tool_groups from", exc_info=True)
        return _MISSING
    path = home / "config.yaml"
    key = str(path)
    try:
        stat = path.stat()
    except OSError:
        return _MISSING
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _lock:
        hit = _cache.get(key)
    if hit is not None and hit[:2] == stamp:
        return hit[2]
    value = _read(path)
    with _lock:
        _cache[key] = (stamp[0], stamp[1], value)
    return value


def _named_groups(value: Any) -> Optional[frozenset[str]]:
    """The groups a setting names, or None when it names every group.

    Raises ``ValueError`` for anything that isn't a group name: the caller
    fails closed, so a typo costs the profile every tool rather than handing
    it the phone.
    """
    if value is _MISSING or value is None:
        return None
    if isinstance(value, str):
        names = [value]
    elif isinstance(value, bool):
        # ``tool_groups: true`` reads as a switch, not a list: say so, fail closed.
        raise ValueError(repr(value))
    elif isinstance(value, (list, tuple, set, frozenset)):
        names = list(value)
    else:
        raise ValueError(repr(value))
    cleaned = []
    for name in names:
        if not isinstance(name, str):
            raise ValueError(repr(name))
        cleaned.append(name.strip().lower())
    if cleaned == [ALL]:
        return None
    groups: set[str] = set()
    for name in cleaned:
        if name == ALL:
            return None
        if name not in TOOL_GROUPS:
            raise ValueError(repr(name))
        groups.add(name)
    # An empty list names nothing: fail closed rather than hand it everything.
    return frozenset(groups)


def tools_for(named: Optional[frozenset[str]]) -> frozenset[str]:
    """Every tool of ``named`` groups (None: every tool of the plugin)."""
    if named is None:
        return EVERY_TOOL
    return frozenset().union(*(TOOL_GROUPS[name] for name in named)) if named else frozenset()


def groups(home: Optional[Path] = None) -> Optional[frozenset[str]]:
    """The groups this profile may use, or None for every group."""
    value = _setting(home)
    try:
        return _named_groups(value)
    except ValueError as error:
        _once(f"value {error}", "conduit_push: tool_groups is %s, which isn't a group name (%s); this profile gets "
                               "no Conduit tools at all until it's one of those", error,
              ", ".join(GROUP_NAMES))
        return frozenset()


def restricted(home: Optional[Path] = None) -> bool:
    """Whether this profile may use some of the plugin's tools, not every one."""
    return groups(home) is not None


def work_only(home: Optional[Path] = None) -> bool:
    """Whether this profile has the work tools and nothing else."""
    named = groups(home)
    return named is not None and named <= frozenset({"work"})


def allows(tool: Any, home: Optional[Path] = None) -> bool:
    """Whether this profile may register ``tool``."""
    named = groups(home)
    if named is None:
        return True
    if not isinstance(tool, str):
        return False
    return tool in tools_for(named)


def allows_skill(name: Any, home: Optional[Path] = None) -> bool:
    """Whether this profile may register the skill ``name``."""
    named = groups(home)
    if named is None:
        return True
    if not isinstance(name, str):
        return False
    group = SKILL_GROUPS.get(name)
    return group is not None and group in named
