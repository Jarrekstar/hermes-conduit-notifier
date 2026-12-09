"""Who thinks for Pulse (pulse_brain): Pulse's own brain, or an external one
that keeps Pulse's screen and controls on while Pulse's brain takes no turn."""

import json
import sys
import time
import types

import pytest

from test_pulse import ROOT, SID, _load, control, ledger, pulse, store
from test_pulse import live as pulse_live  # noqa: F401 — the fixture, as test_pulse's loop runs it
from test_pulse import db  # noqa: F401
from test_pulse_followup import CHAT, live  # noqa: F401 — memory and follow-ups on

brain = _load("conduit_push.pulse_brain", ROOT / "pulse_brain.py")
asks = _load("conduit_push.pulse_asks", ROOT / "pulse_asks.py")
tag = _load("conduit_push.pulse_tag", ROOT / "pulse_tag.py")
cli = sys.modules["conduit_push.cli"]


def card(subject="assistant:case-1", **extra):
    return {"subject": subject, "title": "The plumber hasn't confirmed Thursday", "news": "No reply since Monday.",
            "why": "You asked to hear if he went quiet.", **extra}


def test_pulse_thinks_by_default_and_the_setting_picks_another_brain(live):
    assert brain.mode(live.store) == brain.PULSE and brain.thinks(live.store)
    live.store.set("memory", True)
    with pytest.raises(control.Refused):
        control.update(live.store, {"brain": "someone"})
    assert brain.mode(live.store) == brain.PULSE  # a bad value changes nothing
    control.update(live.store, {"brain": "external"})
    assert brain.mode(live.store) == brain.EXTERNAL
    assert not brain.thinks(live.store) and brain.external(live.store)
    live.store.set("enabled", False)
    assert not brain.external(live.store)  # off is off, whoever thinks
    live.store.set("enabled", True)
    shown = control.state(live.store, live.home)["brain"]
    assert shown["mode"] == "external" and shown["stale"] and "No assistant" in shown["problem"]
    assert control.state(live.store, live.home)["followups_active"] is False
    control.update(live.store, {"brain": "pulse"})
    assert brain.thinks(live.store) and control.state(live.store, live.home)["followups_active"] is True


def test_handing_over_forgets_what_only_pulses_brain_used(live, monkeypatch):
    cleared = []
    monkeypatch.setattr(live.store, "clear_moments", lambda *a: cleared.append("moments") or 0)
    monkeypatch.setattr(live.store, "clear_spot_entries", lambda: cleared.append("spots") or 0)
    live.store.set("claims_from", time.time())
    brain.switch(live.store, brain.EXTERNAL)
    assert cleared == ["moments", "spots"] and live.store.get("claims_from") is None
    brain.switch(live.store, brain.EXTERNAL)
    assert cleared == ["moments", "spots"]  # once, on the change


def test_an_external_brain_takes_no_turn_but_the_loop_keeps_the_screen(pulse_live, db):
    db.session()
    pulse_live.store.set("enabled", True)
    brain.switch(pulse_live.store, brain.EXTERNAL)
    pulse_live.store.set("probe_requested", True)
    pulse.tick()
    assert pulse_live.sent() == []  # no delivery check, report, brief or memory turn
    assert pulse_live.store.get("last_tick_at")  # but the loop ran, so Settings shows Pulse running
    brain.switch(pulse_live.store, brain.PULSE)
    pulse.tick()
    assert len(pulse_live.sent()) == 1  # Pulse's own brain thinks again: the asked-for check goes


def test_an_external_brains_loop_needs_no_session_host(pulse_live, db, monkeypatch, caplog):
    db.session()
    pulse_live.store.set("enabled", True)
    pulse_live.ctx._manager.has_tui_message_injector = False  # a Hermes that can't host Pulse's turns
    monkeypatch.delitem(sys.modules, "tui_gateway.server", raising=False)
    monkeypatch.setattr(pulse, "_said_no_host", False)
    brain.switch(pulse_live.store, brain.EXTERNAL)
    with caplog.at_level("WARNING"):
        pulse.tick()
    assert pulse_live.store.get("last_tick_at") and pulse_live.sent() == []
    assert not any("can't run it" in record.getMessage() for record in caplog.records)
    assert control.state(pulse_live.store, pulse.get_hermes_home())["host_problem"] == ""


def test_reminders_tags_reports_and_the_ledger_wait_for_pulses_brain(live):
    brain.switch(live.store, brain.EXTERNAL)
    answer = json.loads(asks.handle({"what": "Call Sam"}, session_id=CHAT, home=live.home))
    assert (answer["ok"], answer["error"]) == (False, "brain_external") and "Settings > Pulse" in answer["note"]
    with pytest.raises(control.Refused) as refused:
        control.request_report(live.store)
    assert refused.value.code == "brain_external"
    assert tag.add_from("@pulse call Sam tomorrow", session_id=CHAT, home=live.home)[1] == "brain_external"
    ledger.forget_cache()
    assert ledger.recording(live.home) is False
    brain.switch(live.store, brain.PULSE)
    ledger.forget_cache()
    assert ledger.recording(live.home) is True
    ledger.forget_cache()


def test_a_brain_attaches_beats_and_goes_quiet(live):
    now = time.time()
    shown = brain.attach(live.store, "Mr Frog", now=now)
    assert shown["mode"] == "pulse" and shown["name"] == "Mr Frog"  # the user picks it, unless the host set it up
    shown = brain.attach(live.store, "Mr Frog", now=now, take_over=True, home_chat=SID)
    assert shown["mode"] == "external" and not shown["stale"] and live.store.get("home_session_key") == SID
    assert brain.status(live.store, now + brain.STALE_S - 1)["problem"] == ""
    assert "hasn't checked in" in brain.status(live.store, now + brain.STALE_S + 1)["problem"]
    brain.beat(live.store, "Mr Frog", now + brain.STALE_S)
    assert not brain.status(live.store, now + brain.STALE_S + 1)["stale"]
    with pytest.raises(brain.BrainError):
        brain.beat(live.store, "Someone else")
    with pytest.raises(brain.BrainError):
        brain.attach(live.store, "bad\nname")
    assert brain.detach(live.store, "Someone else") is False
    assert brain.detach(live.store, "Mr Frog") is True
    assert brain.mode(live.store) == brain.PULSE and brain.status(live.store)["name"] == ""


def test_an_external_brains_cards_take_the_users_taps(live):
    with pytest.raises(brain.BrainError) as refused:
        brain.post_card(live.store, card())
    assert refused.value.code == "not_external"
    brain.attach(live.store, "Mr Frog", take_over=True)
    first = brain.post_card(live.store, card(), now=1000.0)
    again = brain.post_card(live.store, card(news="Still nothing, and Thursday is tomorrow."), now=1100.0)
    assert again == first  # the same subject, updated where it is
    row = live.store.card(first)
    assert row["kind"] == "noticed" and row["level"] == "screen" and row["news"].startswith("Still nothing")
    assert row["seen_at"] is None and row["updated_at"] == 1100.0
    other = brain.post_card(live.store, card("assistant:case-2", level="push"), now=1200.0)
    assert other != first and control.feed(live.store)["cards"][0]["id"] in (first, other)
    for bad in ({"title": "x"}, card(kind="followup"), card(level="moment"), card(rating="up"), card(title=" "),
                card(subject="a\nb"), "card"):
        with pytest.raises(brain.BrainError):
            brain.post_card(live.store, bad)
    # Pulse is on, so the app's controls work on them as on Pulse's own cards.
    control.rate(live.store, first, "down", "wrong_time", home=live.home)
    control.done(live.store, other)
    seen = brain.feedback(live.store, "assistant:")
    by_id = {row["id"]: row for row in seen}
    assert by_id[first]["rating"] == "down" and by_id[first]["reason"] == "wrong_time"
    assert by_id[other]["done_by"] == "user"
    last = max(row["changed_at"] for row in seen)
    assert brain.feedback(live.store, "assistant:", since=last) == []
    assert brain.feedback(live.store, "other:") == []
    # What a card was about is over: the brain closes it.
    third = brain.post_card(live.store, card("assistant:case-3"))
    assert brain.close_cards(live.store, "assistant:case-3") == 1
    assert live.store.done_marks([third])[third]["done_by"] == "brain:Mr Frog"
    assert brain.close_cards(live.store, "assistant:case-3") == 0
    # A closed card's subject starts a new card.
    assert brain.post_card(live.store, card("assistant:case-3")) != third


def test_an_external_brain_keeps_pulses_memory(live, monkeypatch):
    with pytest.raises(brain.BrainError) as refused:
        brain.remember(live.store, {"ref": "loop:1", "text": "Call the plumber"})
    assert refused.value.code == "not_external"
    brain.attach(live.store, "Mr Frog", take_over=True, home_chat=SID)
    first = brain.remember(live.store, {"ref": "loop:1", "text": "Call the plumber", "due": "2026-12-11",
                                        "due_at": 1797000000.0}, now=1000.0)
    assert first["new"]
    again = brain.remember(live.store, {"ref": "loop:1", "text": "Call the plumber about Thursday",
                                        "due": "2026-12-11", "due_at": 1797000000.0}, now=1100.0)
    assert again == {"id": first["id"], "new": False}  # the same ref, kept in place
    brain.remember(live.store, {"ref": "fact:bday", "kind": "fact", "text": "Anna's birthday",
                                "every_year": "03-14", "occasion": "birthday"}, now=1100.0)
    listed = control.items(live.store, home=live.home)
    assert {item["text"] for item in listed} == {"Call the plumber about Thursday", "Anna's birthday"}
    plumber = next(item for item in listed if item["id"] == first["id"])
    assert plumber["kind"] == "commitment" and plumber["due"] == "2026-12-11" and plumber["chat_id"] == SID
    assert control.state(live.store, live.home)["memory_counts"] == {"commitment": 1, "fact": 1}
    # Pulse's brain leaves them alone: the calendar doesn't move them.
    assert live.store.dated_items(("commitment",), 0) == []
    for bad in ({"text": "no ref"}, {"ref": "x", "text": ""}, {"ref": "x", "text": "t", "kind": "deadline"},
                {"ref": "x", "text": "t", "due": "2026-12-11"}, {"ref": "x", "text": "t", "due": "soon", "due_at": 1.0},
                {"ref": "x", "text": "t", "every_year": "03-14"}, {"ref": "x", "text": "t", "status": "done"},
                {"ref": "a\nb", "text": "t"}, "item"):
        with pytest.raises(brain.BrainError):
            brain.remember(live.store, bad)
    # The user forgets one in What Pulse remembers: the brain hears of it.
    assert control.forget(live.store, first["id"])
    told = brain.memory_feedback(live.store, 0)
    assert [(row["ref"], row["status"], row["closed_by"]) for row in told] == [("loop:1", "cancelled", "user")]
    assert brain.memory_feedback(live.store, told[-1]["closed_at"] + 1) == []
    # A sync keeps exactly what the brain knows; its own closes aren't fed back.
    counts = brain.sync_memory(live.store, [{"ref": "fact:bday", "kind": "fact", "text": "Anna's birthday",
                                             "every_year": "03-14", "occasion": "birthday"},
                                            {"ref": "loop:2", "text": "Renew the passport"},
                                            {"ref": "loop:2", "text": "twice"}, {"text": "bad"}], now=1200.0)
    assert counts == {"added": 1, "updated": 1, "closed": 0, "skipped": 2}
    assert brain.sync_memory(live.store, [{"ref": "loop:2", "text": "Renew the passport"}], now=1300.0)["closed"] == 1
    assert brain.forget(live.store, "loop:2", done=True) and not brain.forget(live.store, "loop:2")
    assert control.items(live.store, home=live.home) == []
    assert [row["ref"] for row in brain.memory_feedback(live.store, 0)] == ["loop:1"]
    # A brain that leaves takes what it kept with it.
    brain.remember(live.store, {"ref": "loop:3", "text": "Book the dentist"})
    brain.detach(live.store, "Mr Frog")
    assert control.items(live.store, home=live.home) == []


def test_the_command_shows_and_picks_the_brain(live, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_constants", types.SimpleNamespace(get_hermes_home=lambda: live.home))
    run = lambda value="": cli._pulse(types.SimpleNamespace(pulse_action="brain", value=value, extra=""))  # noqa: E731
    assert run() == 0 and "Brain: Pulse's own" in capsys.readouterr().out
    assert run("external") == 0 and "thinks for Pulse now" in capsys.readouterr().out
    assert run() == 0 and "none has checked in" in capsys.readouterr().out
    assert run("sideways") == 2
    assert run("pulse") == 0 and brain.mode(live.store) == brain.PULSE
