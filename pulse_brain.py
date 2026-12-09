"""Who thinks for Pulse: Pulse's own brain, or one the host plugs in.

Pulse is two things. Its screen and controls: the cards on the phone, Done,
Not now, Wrong time, the ratings and what they teach, Do it, the
suggestions with Add and Undo. And its brain: memory reading the chats,
follow-ups, the morning brief, the reports, the look ahead, the delivery
checks, walking past and where you are, all of it turns of a model.

``brain`` says who does the thinking:

* ``"pulse"`` (the default): Pulse's own brain, as always.
* ``"external"``: another assistant on this host (a Hermes plugin with a
  brain of its own) thinks, and puts what it finds on Pulse's screen. Pulse
  stays on, so the app shows the screen and every control works as with
  Pulse's own cards, but Pulse's brain takes no turn and reads nothing:
  memory, follow-ups, the brief, the reports, the look ahead, the checks,
  Remind me tags, where you are and walking past all wait. The loop still
  keeps the screen: rests that end, Wrong time, pruning, the suggestions'
  outcomes.

The external brain uses this module (``attach``, ``beat``, ``post_card``,
``close_cards``, ``feedback``); the user picks the brain in Settings > Pulse
or with ``hermes conduit-push pulse brain pulse|external`` (PUT /pulse's
"brain"). A brain that stops beating for ``STALE_S`` shows as a problem in
Settings > Pulse and ``pulse status``; Pulse doesn't take over on its own,
since the user chose the other brain.

Nothing here is specific to any one assistant: a brain names itself
(``attach``'s ``name``), and the cards it posts are told apart by their
``subject``, which it chooses.
"""

from __future__ import annotations

import re
import time
from typing import Any, Optional

PULSE = "pulse"
EXTERNAL = "external"
MODES = (PULSE, EXTERNAL)
SETTING = "brain"
# The external brain's name as it gave it (``attach``), and when it last
# said it's there (``beat``).
NAME = "brain_name"
SEEN = "brain_seen_at"
# A brain silent this long shows as a problem.
STALE_S = 30 * 60.0
NAME_LIMIT = 60
SUBJECT_LIMIT = 200
# What a posted card may set: the card columns the screen draws from. Never
# its learning columns (rating, done, rest), which only the user's taps move.
POSTED = ("kind", "level", "title", "quote", "news", "why", "profile", "chat_id", "chat_title", "topic", "brief",
          "look", "place", "band", "subject")
# The kind an external brain posts: "noticed", the plain card the app draws
# for anything Pulse noticed. Pulse's own kinds (follow-ups, report items,
# suggestions) carry state only Pulse's brain keeps.
KINDS = ("noticed",)
# "push" cards are the ones a push went out for (the brain sends its own
# pushes); "screen" ones are on the screen only. Never "moment" (held for a
# place, Pulse's) or "brief" (held for Pulse's brief).
LEVELS = ("push", "screen")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$")


class BrainError(ValueError):
    """Why an external brain's call was refused: ``code`` is "invalid",
    "not_external" or "pulse_off", with the field in ``field``."""

    def __init__(self, code: str, field: str = "") -> None:
        super().__init__(f"{code}{': ' + field if field else ''}")
        self.code = code
        self.field = field


def mode(pulse_store: Any) -> str:
    value = pulse_store.get(SETTING)
    return value if value in MODES else PULSE


def thinks(pulse_store: Any) -> bool:
    """Whether Pulse's own brain runs: Pulse on, and no other brain picked."""
    return bool(pulse_store.get("enabled")) and mode(pulse_store) == PULSE


def external(pulse_store: Any) -> bool:
    """Whether Pulse is on with another brain thinking for it."""
    return bool(pulse_store.get("enabled")) and mode(pulse_store) == EXTERNAL


def valid_name(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > NAME_LIMIT or not _NAME.match(text):
        raise BrainError("invalid", "name")
    return text


def attach(pulse_store: Any, name: Any, *, now: Optional[float] = None, take_over: bool = False,
           home_chat: Optional[str] = None) -> dict[str, Any]:
    """An external brain says it's here (by ``name``). With ``take_over`` it
    also becomes Pulse's brain, for a host whose owner set that up in the
    brain's own settings; otherwise the user picks it in Settings > Pulse.
    ``home_chat`` (a session key) is the chat behind Pulse's screen, where
    Do it and the chat link go: the brain's own chat, since Pulse's takes no
    turns now (as `pulse home <id>` sets it). Never turns Pulse on: that
    stays the user's choice. Its status."""
    name = valid_name(name)
    now = time.time() if now is None else now
    pulse_store.set(NAME, name)
    pulse_store.set(SEEN, now)
    if home_chat is not None:
        key = home_chat.strip() if isinstance(home_chat, str) else ""
        if len(key) > SUBJECT_LIMIT or any(ord(ch) < 32 for ch in key):
            raise BrainError("invalid", "home_chat")
        pulse_store.set("home_session_key", key)
    if take_over and mode(pulse_store) != EXTERNAL:
        switch(pulse_store, EXTERNAL)
    return status(pulse_store, now)


def detach(pulse_store: Any, name: Any) -> bool:
    """The external brain ``name`` leaves (uninstalled, turned off): Pulse's
    own brain thinks again. False when another brain is attached."""
    name = valid_name(name)
    if pulse_store.get(NAME) != name:
        return False
    pulse_store.set(NAME, "")
    pulse_store.set(SEEN, None)
    if mode(pulse_store) == EXTERNAL:
        switch(pulse_store, PULSE)
    return True


def beat(pulse_store: Any, name: Any, now: Optional[float] = None) -> None:
    """The attached brain is still here (call it on each of its own ticks)."""
    name = valid_name(name)
    if pulse_store.get(NAME) != name:
        raise BrainError("not_external", "name")
    pulse_store.set(SEEN, time.time() if now is None else now)


def switch(pulse_store: Any, value: str) -> None:
    """Sets who thinks. Handing the thinking to another brain forgets what
    only Pulse's brain used: where the user was and the shops come near, as
    turning Pulse off does, and the ledger its claims are judged by stops."""
    if value not in MODES:
        raise BrainError("invalid", SETTING)
    before = mode(pulse_store)
    pulse_store.set(SETTING, value)
    if value == EXTERNAL and before != EXTERNAL:
        from . import pulse_claims

        pulse_store.clear_moments()
        pulse_store.clear_spot_entries()
        pulse_claims.stop(pulse_store)


def status(pulse_store: Any, now: Optional[float] = None) -> dict[str, Any]:
    """Settings > Pulse's brain: who thinks, the external brain's name and
    when it last beat, and the problem when it went quiet."""
    now = time.time() if now is None else now
    seen = pulse_store.get(SEEN)
    seen = float(seen) if isinstance(seen, (int, float)) and not isinstance(seen, bool) else None
    name = pulse_store.get(NAME) or ""
    current = mode(pulse_store)
    problem = ""
    if current == EXTERNAL:
        if not name:
            problem = "No assistant on this host is thinking for Pulse yet."
        elif seen is None or now - seen > STALE_S:
            problem = f"{name} hasn't checked in with Pulse lately, so nothing new comes to the screen."
    return {"mode": current, "name": name, "seen_at": seen, "stale": bool(problem), "problem": problem}


# The screen ------------------------------------------------------------------------

def _need_external(pulse_store: Any) -> None:
    if not pulse_store.get("enabled"):
        raise BrainError("pulse_off")
    if mode(pulse_store) != EXTERNAL:
        raise BrainError("not_external")


def _subject(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > SUBJECT_LIMIT or any(ord(ch) < 32 for ch in text):
        raise BrainError("invalid", "subject")
    return text


def _card_row(card: Any) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise BrainError("invalid", "card")
    for field in card:
        if field not in POSTED:
            raise BrainError("invalid", str(field)[:64])
    row = {field: card[field] for field in POSTED if field in card}
    row["subject"] = _subject(card.get("subject"))
    row.setdefault("kind", "noticed")
    row.setdefault("level", "screen")
    if row["kind"] not in KINDS:
        raise BrainError("invalid", "kind")
    if row["level"] not in LEVELS:
        raise BrainError("invalid", "level")
    for field, value in row.items():
        if not isinstance(value, str):
            raise BrainError("invalid", field)
    if not row.get("title", "").strip():
        raise BrainError("invalid", "title")
    return row


def post_card(pulse_store: Any, card: Any, now: Optional[float] = None) -> int:
    """Puts the external brain's card on the screen, or updates the one it
    put up with the same ``subject`` that's still up (seen again as new).
    ``card`` holds any of POSTED; ``subject`` and ``title`` are needed. Its id."""
    _need_external(pulse_store)
    now = time.time() if now is None else now
    row = _card_row(card)
    up = pulse_store.open_cards_with_subject(row["subject"])
    if up:
        pulse_store.update_card(up[-1]["id"], {**row, "seen_at": None, "updated_at": now})
        return int(up[-1]["id"])
    return pulse_store.add_card({**row, "created_at": now})


def close_cards(pulse_store: Any, subject: Any, now: Optional[float] = None) -> int:
    """Marks the cards still up with ``subject`` done by the brain (what they
    were about is over); how many. Nothing is learned from it."""
    _need_external(pulse_store)
    now = time.time() if now is None else now
    name = pulse_store.get(NAME) or EXTERNAL
    closed = 0
    for card in pulse_store.open_cards_with_subject(_subject(subject)):
        if pulse_store.mark_done(int(card["id"]), None, closed_by=f"brain:{name}", now=now, by=f"brain:{name}"):
            closed += 1
    return closed


def feedback(pulse_store: Any, subject_prefix: Any, since: float = 0.0, limit: int = 200) -> list[dict[str, Any]]:
    """What the user did with the brain's cards (subjects starting with
    ``subject_prefix``) since ``since``: each card's id, subject, rating and
    reason, when it was rated, put away (``dismissed_at``, ``rest_until``),
    marked done (and by whom), and when Do it was tapped. Oldest change first,
    so a brain keeps the last ``changed_at`` as its next ``since``."""
    prefix = _subject(subject_prefix)
    return pulse_store.card_feedback(prefix, float(since), max(1, min(int(limit), 1000)))
