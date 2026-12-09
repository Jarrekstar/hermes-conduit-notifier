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
``close_cards``, ``feedback``; for Pulse's memory, ``remember``,
``forget``, ``sync_memory``, ``memory_feedback``); the user picks the brain in Settings > Pulse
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
# What an external brain may keep in Pulse's memory: the kinds Pulse's own
# memory keeps (pulse_memory.KINDS), shown in What Pulse remembers. Pulse's
# brain never acts on them while the other one thinks: no follow-ups, no
# calendar moves, no expiry; the brain keeps them current itself.
MEMORY_KINDS = ("commitment", "promise", "intention", "interest", "fact", "watch")
REF_LIMIT = 200
TEXT_LIMIT = 500
EVIDENCE_LIMIT = 1000
_DUE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?$")
_YEARLY = re.compile(r"^(\d{4}-)?\d{2}-\d{2}$")
OCCASIONS = ("", "birthday", "anniversary", "other")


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
    for ref in pulse_store.brain_refs():  # what it kept goes with it: Pulse's brain didn't learn it
        pulse_store.close_brain_item(ref, status="cancelled", closed_by=f"brain:{name} left", now=time.time())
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


# Pulse's memory, kept by the external brain ---------------------------------

def _ref(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > REF_LIMIT or any(ord(ch) < 32 for ch in text):
        raise BrainError("invalid", "ref")
    return text


def _text(item: dict, field: str, limit: int, needed: bool = False) -> str:
    value = item.get(field, "")
    if not isinstance(value, str) or len(value) > limit or any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise BrainError("invalid", field)
    value = value.strip()
    if needed and not value:
        raise BrainError("invalid", field)
    return value


def _number(item: dict, field: str) -> Optional[float]:
    value = item.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        raise BrainError("invalid", field)
    return float(value)


def _memory_row(pulse_store: Any, item: Any, now: float) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise BrainError("invalid", "item")
    known = {"ref", "kind", "text", "evidence", "due", "due_at", "mentioned_at", "every_year", "occasion",
             "profile", "chat_id"}
    for field in item:
        if field not in known:
            raise BrainError("invalid", str(field)[:64])
    kind = item.get("kind", "commitment")
    if kind not in MEMORY_KINDS:
        raise BrainError("invalid", "kind")
    text = _text(item, "text", TEXT_LIMIT, needed=True)
    due = _text(item, "due", 16)
    due_at = _number(item, "due_at")
    if due and not _DUE.match(due):
        raise BrainError("invalid", "due")
    if bool(due) != (due_at is not None):
        raise BrainError("invalid", "due_at")  # the day as the user reads it, and its moment, go together
    every_year = _text(item, "every_year", 10)
    if every_year and (not _YEARLY.match(every_year) or kind != "fact" or due):
        raise BrainError("invalid", "every_year")
    occasion = _text(item, "occasion", 20)
    if occasion not in OCCASIONS or (occasion and not every_year):
        raise BrainError("invalid", "occasion")
    mentioned = _number(item, "mentioned_at")
    return {"brain_ref": _ref(item.get("ref")), "kind": kind, "text": text,
            "evidence": _text(item, "evidence", EVIDENCE_LIMIT) or text, "due": due, "due_at": due_at,
            "mentioned_at": now if mentioned is None else min(mentioned, now),
            "every_year": every_year, "occasion": occasion,
            "profile": _text(item, "profile", 100),
            # The chat it came from, for the memory list's link; Pulse's screen chat otherwise.
            "chat_id": _text(item, "chat_id", SUBJECT_LIMIT) or (pulse_store.get("home_session_key") or "")}


def remember(pulse_store: Any, item: Any, now: Optional[float] = None) -> dict[str, Any]:
    """Keeps something the external brain knows in Pulse's memory, where
    What Pulse remembers lists it (and Forget takes it back), or updates the
    one it keeps as the same ``ref``. ``item``: ``ref`` (the brain's own id,
    needed), ``text`` (needed), ``kind`` (MEMORY_KINDS, default commitment),
    ``evidence`` (what it rests on; the text by default), ``due`` (YYYY-MM-DD
    or YYYY-MM-DDTHH:MM, in the user's zone) with ``due_at`` (that moment,
    epoch seconds), ``every_year`` and ``occasion`` for a yearly fact,
    ``mentioned_at``, ``profile`` and ``chat_id`` of the chat it's from.
    {"id", "new"}."""
    _need_external(pulse_store)
    now = time.time() if now is None else now
    item_id, new = pulse_store.put_brain_item(_memory_row(pulse_store, item, now), now=now)
    return {"id": item_id, "new": new}


def forget(pulse_store: Any, ref: Any, now: Optional[float] = None, *, done: bool = False) -> bool:
    """Closes what the brain keeps as ``ref``: done (it happened) or
    cancelled (no longer true). False when nothing open had that ref."""
    _need_external(pulse_store)
    name = pulse_store.get(NAME) or EXTERNAL
    return pulse_store.close_brain_item(_ref(ref), status="done" if done else "cancelled",
                                        closed_by=f"brain:{name}", now=time.time() if now is None else now)


def sync_memory(pulse_store: Any, items: Any, now: Optional[float] = None) -> dict[str, int]:
    """Makes Pulse's memory hold exactly the brain's ``items`` (each as for
    ``remember``): adds and updates them, and closes what it kept before
    that isn't among them. A bad item is skipped, not the rest.
    {"added", "updated", "closed", "skipped"}."""
    _need_external(pulse_store)
    if not isinstance(items, (list, tuple)):
        raise BrainError("invalid", "items")
    now = time.time() if now is None else now
    counts = {"added": 0, "updated": 0, "closed": 0, "skipped": 0}
    kept = set()
    for item in items:
        try:
            row = _memory_row(pulse_store, item, now)
        except BrainError:
            counts["skipped"] += 1
            continue
        if row["brain_ref"] in kept:
            counts["skipped"] += 1
            continue
        kept.add(row["brain_ref"])
        _, new = pulse_store.put_brain_item(row, now=now)
        counts["added" if new else "updated"] += 1
    name = pulse_store.get(NAME) or EXTERNAL
    for ref in pulse_store.brain_refs():
        if ref not in kept and pulse_store.close_brain_item(ref, status="cancelled", closed_by=f"brain:{name}",
                                                             now=now):
            counts["closed"] += 1
    return counts


def memory_feedback(pulse_store: Any, since: float = 0.0, limit: int = 200) -> list[dict[str, Any]]:
    """The brain's items someone else closed since ``since`` (the user's
    Forget in What Pulse remembers: status "cancelled", closed_by "user"),
    oldest first: each ``id``, ``ref``, ``status``, ``closed_by`` and
    ``closed_at``, so the brain keeps the last ``closed_at`` as its next
    ``since`` and drops what the user forgot."""
    return [{"id": row["id"], "ref": row["brain_ref"], "status": row["status"], "closed_by": row["closed_by"],
             "closed_at": row["closed_at"]}
            for row in pulse_store.brain_items_closed(float(since), max(1, min(int(limit), 1000)))]
