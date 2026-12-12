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
from typing import Any, Optional, Sequence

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
          "look", "place", "band", "subject", "message_id")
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
# What may be kept for a place (pulse_followup.PLACE_KINDS), and its words' length.
PLACE_KINDS = ("commitment", "promise")
PLACE_LIMIT = 80
# Pulse's levels (pulse_learning.NUDGES): reminders a day each allows.
NUDGE_REMINDERS = {"gentle": 1, "balanced": 3, "eager": 6}
# Time Sensitive pushes a day (pulse_push.TIME_SENSITIVE_DAILY).
TIME_SENSITIVE_DAILY = 3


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


def on_screen(pulse_store: Any) -> bool:
    """Whether Pulse is on, whoever thinks for it: what the phone shares for
    Pulse (where the user is, the shops it walks past) is kept either way."""
    return bool(pulse_store.get("enabled"))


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
        if field == "message_id":
            if type(value) is not int or value <= 0 or not row.get("chat_id"):
                raise BrainError("invalid", field)
        elif not isinstance(value, str):
            raise BrainError("invalid", field)
    if not row.get("title", "").strip():
        raise BrainError("invalid", "title")
    return row


def post_card(pulse_store: Any, card: Any, now: Optional[float] = None) -> int:
    """Puts the external brain's card on the screen, or updates the one it
    put up with the same ``subject`` that's still up (seen again as new).
    ``card`` holds any of POSTED; ``subject`` and ``title`` are needed. It
    may also carry ``snooze_at`` (epoch seconds) and ``snooze_label`` (a few
    words, "after your 3 pm meeting"): the smart default Not now offers on
    the card (``snooze``). Its id."""
    _need_external(pulse_store)
    now = time.time() if now is None else now
    if isinstance(card, dict):
        wanted = _snooze_of(card)
        card = {k: v for k, v in card.items() if k not in ("snooze_at", "snooze_label")}
    else:
        wanted = None
    row = _card_row(card)
    up = pulse_store.open_cards_with_subject(row["subject"])
    if up:
        pulse_store.update_card(up[-1]["id"], {**row, "seen_at": None, "updated_at": now})
        card_id = int(up[-1]["id"])
    else:
        card_id = int(pulse_store.add_card({**row, "created_at": now}))
    _keep_snooze(pulse_store, card_id, wanted)
    return card_id


_ACTION_REF = re.compile(r"[A-Za-z0-9._:-]{1,80}\Z")


def _action_card(card_id: Any, ref: Any) -> None:
    if type(card_id) is not int or card_id <= 0:
        raise BrainError("invalid", "card")
    if not isinstance(ref, str) or not _ACTION_REF.fullmatch(ref):
        raise BrainError("invalid", "ref")


def _action_owner(pulse_store: Any, now: float, name: str | None = None) -> str:
    _need_external(pulse_store)
    state = status(pulse_store, now)
    if state["stale"] or name is not None and state["name"] != name:
        raise BrainError("not_external")
    return str(state["name"])


def offer_action(pulse_store: Any, name: str, card_id: int, subject: str, ref: str, label: str,
                 expires_at: float, now: float) -> bool:
    """Attach the visible part of one immutable action to a posted card."""
    _action_card(card_id, ref)
    owner = _action_owner(pulse_store, now, name)
    if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 80
            or any(ord(char) < 32 for char in label)):
        raise BrainError("invalid", "label")
    if type(expires_at) not in (int, float) or not now < expires_at <= now + 86400:
        raise BrainError("invalid", "expires_at")
    return bool(pulse_store.offer_external_action(card_id, owner, _subject(subject), ref, label.strip(),
                                                   expires_at, now))


def queue_action(pulse_store: Any, card_id: Any, ref: Any, now: float) -> bool:
    """Record the owner's tap. The tap carries no service arguments."""
    _action_card(card_id, ref)
    owner = _action_owner(pulse_store, now)
    return bool(pulse_store.take_external_action(card_id, owner, ref, "offered", "queued", now))


def pending_actions(pulse_store: Any, name: str, now: float) -> list[dict[str, Any]]:
    return pulse_store.pending_external_actions(_action_owner(pulse_store, now, name), now)


def claim_action(pulse_store: Any, name: str, card_id: int, ref: str, now: float) -> bool:
    _action_card(card_id, ref)
    owner = _action_owner(pulse_store, now, name)
    return bool(pulse_store.take_external_action(card_id, owner, ref, "queued", "claimed", now))


def finish_action(pulse_store: Any, name: str, card_id: int, ref: str, state: str, now: float) -> bool:
    _action_card(card_id, ref)
    if state not in {"succeeded", "failed", "unknown"}:
        raise BrainError("invalid", "state")
    return bool(pulse_store.finish_external_action(card_id, valid_name(name), ref, state, now))


def recover_actions(pulse_store: Any, name: str, now: float) -> None:
    pulse_store.recover_external_actions(_action_owner(pulse_store, now, name), now)


def action_entries(pulse_store: Any, ids: list[int], now: float) -> dict[int, dict[str, str]]:
    active = status(pulse_store, now)
    open_states = {"offered", "queued"}
    entries = {}
    for row in pulse_store.external_action_entries(ids):
        state = row["state"]
        if state in open_states and (not external(pulse_store) or active["stale"]
                                     or active["name"] != row["owner"] or row["expires_at"] <= now):
            state = "unavailable"
        entries[row["card_id"]] = {"ref": row["ref"], "label": row["label"], "state": state}
    return entries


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
             "profile", "chat_id", "place"}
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
    place_words, place_on = _place(item.get("place"), kind)
    return {"brain_ref": _ref(item.get("ref")), "kind": kind, "text": text,
            "place_words": place_words, "place_on": place_on,
            "evidence": _text(item, "evidence", EVIDENCE_LIMIT) or text, "due": due, "due_at": due_at,
            "mentioned_at": now if mentioned is None else min(mentioned, now),
            "every_year": every_year, "occasion": occasion,
            "profile": _text(item, "profile", 100),
            # The chat it came from, for the memory list's link; Pulse's screen chat otherwise.
            "chat_id": _text(item, "chat_id", SUBJECT_LIMIT) or (pulse_store.get("home_session_key") or "")}


def _place(value: Any, kind: str) -> tuple[str, str]:
    """A commitment or promise said for a place: {"words": a saved place's
    name or a kind of shop ("Costco", "a pharmacy"), "on": "arrive" (the
    default) or "leave"}. The phone then watches for it (pulse_spots: a
    shop by its words, a saved place by its name) and the arrival comes to
    the brain (``take_moments``). ("", "") for none."""
    if value is None:
        return "", ""
    if not isinstance(value, dict) or kind not in PLACE_KINDS or set(value) - {"words", "on"}:
        raise BrainError("invalid", "place")
    words = value.get("words")
    on = value.get("on", "arrive")
    if not isinstance(words, str) or not words.strip() or len(words) > PLACE_LIMIT \
            or any(ord(ch) < 32 for ch in words) or on not in ("arrive", "leave"):
        raise BrainError("invalid", "place")
    return words.strip(), on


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


# The user's Pulse settings, for the brain to honor --------------------------

def settings(pulse_store: Any, home: Any = None, now: Optional[float] = None) -> dict[str, Any]:
    """Everything the user set in Settings > Pulse that says how Pulse should
    speak up, as the external brain is to honor it (Pulse's own brain reads
    the same settings):

    - ``nudge`` (gentle, balanced, eager) and ``reminders_per_day`` it allows;
    - ``look_times`` ("HH:MM", when Pulse looks through the chats: the times a
      brain brings what it found), ``brief_time``, ``time_zone`` (IANA name);
    - ``quiet_days`` (0 = Monday), ``quiet_until`` (vacation's end, epoch
      seconds or None), ``night`` (["HH:MM", "HH:MM"] or None);
    - ``private_pushes`` (a push about a birthday, a gift, health or money
      says only "Pulse has something for you"), ``time_sensitive_daily``;
    - ``note`` (What you want from Pulse: what to always bring up or leave
      out, before the brain's own rules);
    - ``profiles`` ("all" or the ones to read) and ``excluded_profiles``;
    - ``memory``, ``inbox_deadlines``, ``look_first``, ``look_ahead``,
      ``followups``, ``where``, ``spots``: what Pulse may read and do;
    - ``pushes_per_day`` (the brain's push budget; ``pushes_per_day_set``
      False while it follows the nudge level), ``brief`` and ``wrapup``
      ({"on", "time", "sections"}): the cards the brain writes each day.
    """
    from . import pulse, pulse_ahead, pulse_hours, pulse_memory, pulse_places, pulse_push, pulse_quiet, pulse_spots

    now = time.time() if now is None else now
    zone_name = ""
    try:
        from pathlib import Path

        zone = pulse.report_zone(pulse_store, Path(home) if home is not None else Path("."), now)
        zone_name = str(getattr(zone, "key", "") or pulse_store.get("time_zone") or "")
    except Exception:  # noqa: BLE001 — the brain uses its own zone
        zone_name = str(pulse_store.get("time_zone") or "")
    nudge = pulse_store.get("nudge") if pulse_store.get("nudge") in NUDGE_REMINDERS else "balanced"
    times = pulse_store.get("report_time") or ""
    profiles = pulse_store.get("report_profiles")
    return {
        "nudge": nudge, "reminders_per_day": NUDGE_REMINDERS[nudge],
        "look_times": [t.strip() for t in str(times).split(",") if t.strip()] if pulse_store.get("daily_report") else [],
        "brief_time": str(pulse_store.get("brief_time") or ""),
        "time_zone": zone_name,
        "quiet_days": list(pulse_quiet.days(pulse_store)),
        "quiet_until": pulse_quiet.until(pulse_store),
        "night": pulse_hours.night_text(pulse_store) or None,
        "private_pushes": pulse_push.hides_private(pulse_store),
        "time_sensitive_daily": TIME_SENSITIVE_DAILY,
        "note": str(pulse_store.get("note") or ""),
        "profiles": profiles if profiles else "all",
        "excluded_profiles": list(pulse_store.get("report_excluded") or []),
        # The same readers as GET /pulse, so each setting's default is the app's.
        "memory": bool(pulse_store.get("memory")),
        "followups": bool(pulse_store.get("followups")),
        "inbox_deadlines": pulse_memory.inbox_on(pulse_store),
        "look_first": pulse.looks_first(pulse_store),
        "look_ahead": pulse_ahead.enabled(pulse_store),
        "where": pulse_places.on(pulse_store),
        "spots": pulse_spots.on(pulse_store),
        # The brain's own: Pushes a day, the briefing and the wrap-up.
        **brain_settings(pulse_store),
    }


def hold(pulse_store: Any, home: Any = None, now: Optional[float] = None) -> dict[str, Any]:
    """Whether a push from the brain should wait now, as Pulse's own would:
    {"why": "", "until": None} when it may go. Otherwise ``why`` is
    "vacation" or "quiet_day" (nothing on its own: put it on the screen,
    no push), "night" (wait for the morning brief unless it can't wait),
    or "event", "driving", "focus" (the user is busy: send it quietly, or
    wait until ``until`` when that's known)."""
    from pathlib import Path
    from . import pulse, pulse_hours, pulse_quiet

    now = time.time() if now is None else now
    where = Path(home) if home is not None else None
    zone = pulse.report_zone(pulse_store, where or Path("."), now)
    quiet = pulse_quiet.why(pulse_store, zone, now)
    if quiet:
        return {"why": "vacation" if quiet == pulse_quiet.UNTIL else "quiet_day",
                "until": pulse_quiet.ends_at(pulse_store, zone, now)}
    if pulse_hours.is_night(pulse_store, zone, now):
        bounds = pulse_hours.night(pulse_store)
        ends = next((edge for edge in pulse_hours._edges(bounds, zone, now)
                     if pulse_hours.part(bounds, zone, edge) != pulse_hours.NIGHT), None) if bounds else None
        return {"why": "night", "until": ends}
    busy = pulse_hours.busy(where, now)
    if busy is not None:
        return {"why": busy[0], "until": busy[1]}
    return {"why": "", "until": None}


def time_sensitive(pulse_store: Any, home: Any = None, now: Optional[float] = None) -> bool:
    """Whether the brain's push may go Time Sensitive now: True, counted,
    while today (the user's day) has room in the TIME_SENSITIVE_DAILY that
    Pulse's own pushes count in too; False past it (send it as an ordinary
    push)."""
    from pathlib import Path
    from . import pulse, pulse_push

    _need_external(pulse_store)
    now = time.time() if now is None else now
    zone = pulse.report_zone(pulse_store, Path(home) if home is not None else Path("."), now)
    return pulse_push._time_sensitive(pulse_store, zone, now) == pulse_push.TIME_SENSITIVE


REQUESTS = (("report", "report_requested"), ("look", "memory_requested"), ("look_ahead", "ahead_requested"),
            ("followups", "followups_now_requested"), ("probe", "probe_requested"))


def take_requests(pulse_store: Any) -> list[str]:
    """What the user asked for since the brain last looked, each once:
    "report" (Report now on the Pulse screen, `pulse report now`), "look"
    (`pulse memory now`: look through the chats now), "look_ahead" (`pulse
    ahead now`), "followups" (`pulse followups now`), "probe" (`pulse probe`)."""
    _need_external(pulse_store)
    return [name for name, key in REQUESTS if pulse_store.take_request(key)]


def asks(pulse_store: Any, since: float = 0.0, limit: int = 100) -> list[dict[str, Any]]:
    """What the user asked Pulse to bring up (the + on the Pulse screen, a
    chat's @pulse, a Remind me tag) that the brain hasn't taken yet, oldest
    first: ``id``, ``text``, ``evidence``, ``due``, ``due_at``, ``asked``
    ("screen" or "chat"), ``profile``, ``chat_id``, ``recorded_at``. The brain
    takes each with ``adopt`` and brings it up itself."""
    _need_external(pulse_store)
    return [{key: row[key] for key in ("id", "text", "evidence", "due", "due_at", "asked", "profile", "chat_id",
                                       "recorded_at")}
            for row in pulse_store.unowned_asks(float(since), max(1, min(int(limit), 500)))]


def adopt(pulse_store: Any, item_id: Any, ref: Any) -> bool:
    """The brain takes an ask (``asks``) as its own ``ref``: it stays in What
    Pulse remembers, kept by the brain from now on (``remember``, ``forget``,
    ``sync_memory`` see it by ``ref``). False when it was taken or closed."""
    _need_external(pulse_store)
    if not isinstance(item_id, int) or isinstance(item_id, bool) or item_id < 1:
        raise BrainError("invalid", "id")
    return pulse_store.adopt_item(item_id, _ref(ref))


def take_moments(pulse_store: Any, now: Optional[float] = None) -> list[dict[str, Any]]:
    """Where the user got to since the brain last looked, oldest first: each
    arrival or departure at a saved place, or a shop the phone watched for
    the brain's items said for a place (``remember``'s ``place``). Each:
    ``id``, ``place`` (its name, or the shop's), ``kind`` ("spot" for a shop),
    ``on`` ("arrive" or "leave"), ``at``, and ``refs``: the brain's open items
    waiting for that place. Each is handed over once."""
    from . import pulse_places as places

    _need_external(pulse_store)
    now = time.time() if now is None else now
    name = pulse_store.get(NAME) or EXTERNAL
    found = []
    waiting = [item for item in places.waiting(pulse_store) if item.get("brain_ref")]
    for moment in pulse_store.new_moments():
        searched = str(moment.get("place_id") or "").partition(":")[2] if moment["kind"] == "spot" else ""
        match = places.matcher({"name": moment["place"], "kind": moment["kind"]})
        refs = [item["brain_ref"] for item in waiting
                if (item.get("place_on") or "arrive") == moment["event"]
                and (match(item["place_words"]) or (searched and places._phrase(item["place_words"]) == searched))]
        if pulse_store.moment_handled(moment["id"], {"brain": name, "refs": refs}, now):
            found.append({"id": moment["id"], "place": moment["place"], "kind": moment["kind"],
                          "on": moment["event"], "at": moment["at"], "refs": refs})
    return found


# What Pulse left out, from the brain's own decisions ------------------------

LEFT_OUT_REASONS = ("skipped", "quieted", "muted", "off", "over_limit", "not_picked", "resting")
LEFT_OUT_KINDS = ("commitment", "promise", "date", "follow-up", "reminder", "watch", "intention", "interest", "fact",
                  "other")
LEFT_OUT_DEDUPE_S = 24 * 3600.0


def left_out(pulse_store: Any, entries: Any, now: Optional[float] = None) -> int:
    """Journals what the brain decided not to bring up, so What Pulse left out
    lists it and Bring it up works as for Pulse's own: each entry has
    ``subject`` (needed, as the brain's cards'), ``text`` (needed), ``why``,
    ``kind`` (LEFT_OUT_KINDS, default other), ``reason`` (LEFT_OUT_REASONS,
    default skipped), ``skip`` (a word for why), ``value`` (1-5), ``profile``,
    ``chat_id``. A subject journaled in the last day isn't again. How many
    it kept."""
    _need_external(pulse_store)
    if not isinstance(entries, (list, tuple)):
        raise BrainError("invalid", "entries")
    now = time.time() if now is None else now
    run_id = f"brain:{pulse_store.get(NAME) or EXTERNAL}"
    seen = pulse_store.brain_left_out_subjects(run_id, now - LEFT_OUT_DEDUPE_S)
    rows = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            subject = _subject(entry.get("subject"))
            text = _text(entry, "text", TEXT_LIMIT, needed=True)
        except BrainError:
            continue
        kind = entry.get("kind") if entry.get("kind") in LEFT_OUT_KINDS else "other"
        reason = entry.get("reason") if entry.get("reason") in LEFT_OUT_REASONS else "skipped"
        value = entry.get("value")
        if subject in seen:
            continue
        seen.add(subject)
        rows.append({"origin": "model", "kind": kind, "text": text, "decision": reason, "subject": subject,
                     "why": str(entry.get("why") or "")[:TEXT_LIMIT], "skip": str(entry.get("skip") or "")[:40],
                     "value": int(value) if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 5
                     else None,
                     "profile": str(entry.get("profile") or "")[:100], "chat_id": str(entry.get("chat_id") or "")[:200],
                     "source": "chat"})
    if rows:
        pulse_store.add_candidates(run_id, rows, now=now)
    return len(rows)


def brought_up(pulse_store: Any, since: float = 0.0, limit: int = 100) -> list[dict[str, Any]]:
    """What the user brought up from What Pulse left out of the brain's
    entries since ``since``: each ``subject``, ``card_id`` (the card Pulse
    made of it, with the brain's subject) and ``brought_at``. The brain
    treats it as wanted after all, and keeps ``brought_at`` as its next
    ``since``."""
    _need_external(pulse_store)
    run_id = f"brain:{pulse_store.get(NAME) or EXTERNAL}"
    return [{"subject": row["subject"], "card_id": row["card_id"], "brought_at": row["brought_at"]}
            for row in pulse_store.brain_brought_up(run_id, float(since), max(1, min(int(limit), 500)))]


# The brain's own daily settings (Settings > Pulse, shown while it thinks) ---

# Pushes a day: the external brain's push budget. Unset, it follows the
# nudge level. Pulse's own brain doesn't read it.
PUSHES_SETTING = "pushes_per_day"
PUSHES_MAX = 20
NUDGE_PUSHES = {"gentle": 2, "balanced": 5, "eager": 8}
# The morning briefing and the evening wrap-up cards the brain writes: on or
# off, the time (the briefing's is Pulse's brief_time) and which sections.
BRIEF_SETTING = "brain_brief"
WRAPUP_SETTING = "brain_wrapup"
BRIEF_SECTIONS = ("night", "calendar", "due", "weather")
WRAPUP_SECTIONS = ("done", "open", "tomorrow", "held")
WRAPUP_TIME = "20:30"


def pushes_per_day(pulse_store: Any) -> int:
    value = pulse_store.get(PUSHES_SETTING)
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= PUSHES_MAX:
        return value
    nudge = pulse_store.get("nudge") if pulse_store.get("nudge") in NUDGE_PUSHES else "balanced"
    return NUDGE_PUSHES[nudge]


def pushes_value(value: Any) -> Optional[int]:
    """A "Pushes a day" a request may set: a whole number 0..PUSHES_MAX, or
    None to follow the nudge level again. Raises BrainError otherwise."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= PUSHES_MAX:
        raise BrainError("invalid", PUSHES_SETTING)
    return value


def _clock_text(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not re.match(r"^\d{1,2}:\d{2}$", value.strip()):
        return None
    hour, minute = (int(part) for part in value.strip().split(":"))
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


def daily_card(pulse_store: Any, setting: str) -> dict[str, Any]:
    """The briefing's or the wrap-up's {"on", "time", "sections"}, defaults filled in."""
    sections = BRIEF_SECTIONS if setting == BRIEF_SETTING else WRAPUP_SECTIONS
    stored = pulse_store.get(setting)
    stored = stored if isinstance(stored, dict) else {}
    if setting == BRIEF_SETTING:
        when = _clock_text(str(pulse_store.get("brief_time") or "")) or "08:00"
    else:
        when = _clock_text(stored.get("time")) or WRAPUP_TIME
    picked = stored.get("sections")
    picked = [s for s in picked if s in sections] if isinstance(picked, list) else list(sections)
    return {"on": stored.get("on") is not False, "time": when, "sections": picked}


def daily_card_value(setting: str, value: Any) -> dict[str, Any]:
    """What a request may store for the briefing or the wrap-up: any of "on"
    (bool), "time" ("HH:MM"; the briefing's goes to brief_time, so the
    caller stores it there) and "sections" (a list of that card's sections)."""
    sections = BRIEF_SECTIONS if setting == BRIEF_SETTING else WRAPUP_SECTIONS
    if not isinstance(value, dict) or set(value) - {"on", "time", "sections"}:
        raise BrainError("invalid", setting)
    out: dict[str, Any] = {}
    if "on" in value:
        if not isinstance(value["on"], bool):
            raise BrainError("invalid", setting)
        out["on"] = value["on"]
    if "time" in value:
        when = _clock_text(value["time"])
        if when is None:
            raise BrainError("invalid", setting)
        out["time"] = when
    if "sections" in value:
        picked = value["sections"]
        if not isinstance(picked, list) or any(s not in sections for s in picked):
            raise BrainError("invalid", setting)
        out["sections"] = [s for s in sections if s in picked]
    return out


def store_daily_card(pulse_store: Any, setting: str, value: dict[str, Any]) -> None:
    """Merges a checked ``daily_card_value`` into what's stored."""
    stored = pulse_store.get(setting)
    stored = dict(stored) if isinstance(stored, dict) else {}
    if setting == BRIEF_SETTING and "time" in value:
        pulse_store.set("brief_time", value["time"])
        value = {k: v for k, v in value.items() if k != "time"}
    stored.update(value)
    pulse_store.set(setting, stored)


def brain_settings(pulse_store: Any) -> dict[str, Any]:
    """The settings only an external brain reads, as settings() and GET /pulse give them."""
    return {"pushes_per_day": pushes_per_day(pulse_store),
            "pushes_per_day_set": pulse_store.get(PUSHES_SETTING) is not None,
            "brief": daily_card(pulse_store, BRIEF_SETTING),
            "wrapup": daily_card(pulse_store, WRAPUP_SETTING)}


# Snooze: a smart default per card, and fixed rests -------------------------

SNOOZE_SETTING = "brain_snooze"
SNOOZE_LABEL_LIMIT = 40
SNOOZE_KEEP = 500
# Not now's choices on a brain's card (POST /pulse/dismiss "until"), beside
# Pulse's own later_today / tomorrow / next_week: in an hour, at the evening
# wrap-up, or the card's own suggested time.
HOUR, TONIGHT, SUGGESTED = "hour", "tonight", "suggested"
SNOOZES = (HOUR, TONIGHT, SUGGESTED)
MIN_SNOOZE_S = 10 * 60.0


def _snoozes(pulse_store: Any) -> dict[str, Any]:
    stored = pulse_store.get(SNOOZE_SETTING)
    return dict(stored) if isinstance(stored, dict) else {}


def _keep_snooze(pulse_store: Any, card_id: int, snooze: Optional[dict[str, Any]]) -> None:
    kept = _snoozes(pulse_store)
    kept.pop(str(card_id), None)
    if snooze:
        kept[str(card_id)] = snooze
    if len(kept) > SNOOZE_KEEP:
        for key in sorted(kept, key=lambda k: int(k))[:len(kept) - SNOOZE_KEEP]:
            kept.pop(key, None)
    pulse_store.set(SNOOZE_SETTING, kept)


def _snooze_of(card: dict[str, Any]) -> Optional[dict[str, Any]]:
    at, label = card.get("snooze_at"), card.get("snooze_label", "")
    if at is None:
        return None
    if isinstance(at, bool) or not isinstance(at, (int, float)) or at != at or at <= 0:
        raise BrainError("invalid", "snooze_at")
    if not isinstance(label, str) or len(label) > SNOOZE_LABEL_LIMIT or any(ord(ch) < 32 for ch in label):
        raise BrainError("invalid", "snooze_label")
    return {"at": float(at), "label": label.strip()}


def snooze(pulse_store: Any, card_id: Any, now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """A brain card's suggested snooze {"at", "label"} while it's still ahead, else None."""
    now = time.time() if now is None else now
    found = _snoozes(pulse_store).get(str(card_id))
    if not isinstance(found, dict) or not isinstance(found.get("at"), (int, float)):
        return None
    return found if found["at"] - now >= MIN_SNOOZE_S else None


def snooze_until(pulse_store: Any, card_id: Any, choice: str, zone: Any, now: float) -> float:
    """When a brain card put away with ``choice`` (SNOOZES) comes back."""
    from datetime import datetime, timedelta

    if choice == HOUR:
        return now + 3600.0
    if choice == TONIGHT:
        hour, minute = (int(p) for p in daily_card(pulse_store, WRAPUP_SETTING)["time"].split(":"))
        local = datetime.fromtimestamp(now, zone)
        at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at.timestamp() - now < MIN_SNOOZE_S:
            at = at + timedelta(days=1)
        return at.timestamp()
    if choice == SUGGESTED:
        found = snooze(pulse_store, card_id, now)
        if found is None:
            raise BrainError("invalid", "until")
        return float(found["at"])
    raise BrainError("invalid", "until")


# Pushes the brain sends, the way Pulse's own go -----------------------------

def push(pulse_store: Any, *, card_id: Optional[int], title: str, body: str, level: str = "",
         private: bool = False, count: int = 1, home: Any = None,
         require_open: Sequence[int] = ()) -> bool:
    """Sends one push for the brain's card(s), titled and routed as Pulse's
    own pushes (its home chat, "pulse.noticed"), so a tap opens Pulse. With
    Hide private reminders on, a private one says only that Pulse has
    something. ``level`` is passive, active or time-sensitive (ask
    time_sensitive() first for the last). Whether it was queued."""
    from pathlib import Path

    from . import pulse, pulse_proposals, pulse_push
    from .client import enqueue
    from .events import push_event

    _need_external(pulse_store)
    if level and level not in pulse_push.LEVELS:
        raise BrainError("invalid", "level")
    title = _text({"title": title}, "title", TEXT_LIMIT, needed=True)
    body = _text({"body": body}, "body", TEXT_LIMIT, needed=True)
    where = Path(home) if home is not None else Path(".")
    chat = pulse.home_chat(pulse_store, where)[0] if home is not None else None
    hide = private and pulse_push.hides_private(pulse_store)
    event = push_event(
        "response.ready",
        identifier=f"pulse-brain-{card_id or 0}-{int(time.time() * 1000)}",
        session_id=chat.chat_id if chat else "",
        profile=pulse_proposals.profile_name(where) if home is not None else "default",
        title=title,
        title_label="pulse.noticed",
        session_title=pulse_store.get("home_title") or "Pulse",
        body=pulse_push.PRIVATE_BODY if hide else body,
        count=count if count > 1 else None,
        level=level or None,
        private=hide,
    )
    if require_open:
        cards = pulse_store.card_states(list(require_open))
        if len(cards) != len(set(require_open)) or any(
            row["done_at"] is not None or row["dismissed_at"] is not None or row["put_back_at"] is not None
            or (row["rating"] == "down" and row["reason"] != "wrong_time") for row in cards
        ):
            return False
    return bool(enqueue(event))
