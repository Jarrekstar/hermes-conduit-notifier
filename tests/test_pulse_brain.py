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


def test_asks_tags_and_report_now_go_to_the_external_brain(live):
    live.store.set("memory", True)
    brain.attach(live.store, "Mr Frog", take_over=True)
    answer = json.loads(asks.handle({"what": "Call Sam", "when": time.strftime("%Y-%m-%d", time.localtime(time.time() + 3 * 86400))}, session_id=CHAT, home=live.home))
    assert answer["ok"] is True, answer
    added = tag.add_from("@pulse call the dentist tomorrow", session_id=CHAT, home=live.home)
    assert added[0] is not None and added[1] == ""
    waiting = brain.asks(live.store)
    assert [a["text"] for a in waiting][0] == "Call Sam" and len(waiting) == 2 and waiting[0]["asked"] == "chat"
    assert brain.adopt(live.store, waiting[0]["id"], "ledger:q-9") is True
    assert brain.adopt(live.store, waiting[0]["id"], "ledger:q-10") is False  # taken already
    assert [a["id"] for a in brain.asks(live.store)] == [waiting[1]["id"]]
    assert live.store.brain_item("ledger:q-9")["text"] == "Call Sam"
    assert brain.remember(live.store, {"ref": "ledger:q-9", "text": "Call Sam about the boiler"})["new"] is False
    control.request_report(live.store)
    assert brain.take_requests(live.store) == ["report"] and brain.take_requests(live.store) == []
    live.store.set("memory", False)
    with pytest.raises(control.Refused):
        control.ask(live.store, live.home, "Water the plants")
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


def test_external_actions_are_bound_to_the_card_and_claimed_once(live, monkeypatch):
    now = time.time()
    monkeypatch.setattr(control.time, "time", lambda: now)
    brain.attach(live.store, "Mr Frog", take_over=True, now=now)
    first = brain.post_card(live.store, card(), now=now)
    subject = card()["subject"]
    assert brain.offer_action(live.store, "Mr Frog", first, subject, "one", "Turn off", now + 600, now)
    assert not brain.offer_action(live.store, "Mr Frog", first, subject, "two", "Something else", now + 600, now)
    shown = control.feed(live.store)["cards"][0]["external_action"]
    assert shown == {"ref": "one", "label": "Turn off", "state": "offered"}
    assert not control.external_action(live.store, first, "two", now=now)
    assert control.external_action(live.store, first, "one", now=now)
    assert not control.external_action(live.store, first, "one", now=now)
    assert brain.pending_actions(live.store, "Mr Frog", now) == [{"card_id": first, "ref": "one", "subject": subject}]
    assert brain.claim_action(live.store, "Mr Frog", first, "one", now)
    assert not brain.claim_action(live.store, "Mr Frog", first, "one", now)
    brain.recover_actions(live.store, "Mr Frog", now)
    assert brain.action_entries(live.store, [first], now)[first]["state"] == "unknown"
    assert not brain.finish_action(live.store, "Mr Frog", first, "one", "succeeded", now)

    second = brain.post_card(live.store, card("assistant:second"), now=now)
    assert brain.offer_action(live.store, "Mr Frog", second, "assistant:second", "two", "Turn off", now + 600, now)
    assert control.external_action(live.store, second, "two", now=now)
    assert control.done(live.store, second, now=now + 1)
    assert not brain.claim_action(live.store, "Mr Frog", second, "two", now + 1)
    assert not brain.pending_actions(live.store, "Mr Frog", now + 1)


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


def test_the_brain_reads_the_users_settings_and_when_to_hold(live, monkeypatch):
    live.store.set("nudge", "gentle")
    live.store.set("note", "Never bring up work email.")
    live.store.set("night", ["22:00", "07:00"])
    live.store.set("quiet_days", [6])
    live.store.set("time_zone", "UTC")
    shown = brain.settings(live.store, live.home, 0.0)
    assert shown["nudge"] == "gentle" and shown["reminders_per_day"] == 1
    assert shown["note"] == "Never bring up work email." and shown["night"] == ["22:00", "07:00"]
    assert shown["quiet_days"] == [6] and shown["brief_time"] == live.store.get("brief_time")
    assert shown["private_pushes"] is True and shown["time_sensitive_daily"] == 3
    # Each on/off reads as the app shows it: never set, Check before writing and inbox deadlines are on, Where is off.
    assert shown["look_first"] is True and shown["inbox_deadlines"] is True
    assert shown["where"] is False and shown["spots"] is True
    monday_noon = 1797249600.0  # 2026-12-14 12:00 UTC, a Monday
    monkeypatch.setattr(sys.modules["conduit_push.pulse_hours"], "busy", lambda home, now: None)
    assert brain.hold(live.store, live.home, monday_noon) == {"why": "", "until": None}
    assert brain.hold(live.store, live.home, monday_noon + 11 * 3600)["why"] == "night"
    assert brain.hold(live.store, live.home, monday_noon - 86400)["why"] == "quiet_day"  # Sunday
    live.store.set("quiet_until", monday_noon + 3600)
    assert brain.hold(live.store, live.home, monday_noon)["why"] == "vacation"
    live.store.set("quiet_until", None)
    monkeypatch.setattr(sys.modules["conduit_push.pulse_hours"], "busy", lambda home, now: ("event", now + 600))
    assert brain.hold(live.store, live.home, monday_noon) == {"why": "event", "until": monday_noon + 600}


def test_the_brains_time_sensitive_pushes_share_pulses_daily_three(live):
    brain.attach(live.store, "Mr Frog", take_over=True)
    live.store.set("time_zone", "UTC")
    monday_noon = 1797249600.0
    assert [brain.time_sensitive(live.store, live.home, monday_noon + i) for i in range(4)] == [True, True, True, False]
    assert brain.time_sensitive(live.store, live.home, monday_noon + 86400)  # a new day has room again


def test_the_brains_place_items_are_watched_and_their_arrivals_come_to_it(live):
    places = sys.modules["conduit_push.pulse_places"]
    brain.attach(live.store, "Mr Frog", take_over=True)
    brain.remember(live.store, {"ref": "loop:costco", "text": "Return the drill",
                                "place": {"words": "Costco"}})
    with pytest.raises(brain.BrainError):
        brain.remember(live.store, {"ref": "x", "kind": "fact", "text": "t", "place": {"words": "Costco"}})
    assert [item["brain_ref"] for item in places.waiting(live.store, "arrive")] == ["loop:costco"]
    live.store.set(sys.modules["conduit_push.pulse_store"].WHERE_SETTING, True)
    assert places.arrived(live.store, [{"id": "m1", "place_id": "spot:costco", "place": "Costco Budaörs",
                                        "kind": "spot", "on": "arrive", "at": time.time(), "keep": True}], time.time())
    taken = brain.take_moments(live.store)
    assert [(m["place"], m["refs"]) for m in taken] == [("Costco Budaörs", ["loop:costco"])]
    assert brain.take_moments(live.store) == []  # once


def test_what_the_brain_left_out_shows_and_can_be_brought_up(live):
    brain.attach(live.store, "Mr Frog", take_over=True)
    kept = brain.left_out(live.store, [
        {"subject": "mrfrog:case:7", "text": "The gas bill is due Friday", "why": "Held: low stakes", "kind": "reminder"},
        {"subject": "mrfrog:case:7", "text": "again"}, {"text": "no subject"}, "bad"])
    assert kept == 1
    assert brain.left_out(live.store, [{"subject": "mrfrog:case:7", "text": "The gas bill is due Friday"}]) == 0
    listed = control.left_out(live.store, live.home)
    entry = next(e for e in listed if e["text"] == "The gas bill is due Friday")
    card = control.bring_up(live.store, entry["id"], home=live.home)
    assert live.store.card(card["id"])["subject"] == "mrfrog:case:7"
    told = brain.brought_up(live.store)
    assert [(t["subject"], t["card_id"]) for t in told] == [("mrfrog:case:7", card["id"])]
    live.store.set("ahead_requested", True)
    assert brain.take_requests(live.store) == ["look_ahead"]


def test_the_command_shows_and_picks_the_brain(live, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_constants", types.SimpleNamespace(get_hermes_home=lambda: live.home))
    run = lambda value="": cli._pulse(types.SimpleNamespace(pulse_action="brain", value=value, extra=""))  # noqa: E731
    assert run() == 0 and "Brain: Pulse's own" in capsys.readouterr().out
    assert run("external") == 0 and "thinks for Pulse now" in capsys.readouterr().out
    assert run() == 0 and "none has checked in" in capsys.readouterr().out
    assert run("sideways") == 2
    assert run("pulse") == 0 and brain.mode(live.store) == brain.PULSE


def test_the_pulse_screen_warns_while_the_external_brain_is_missing_or_quiet(live):
    live.store.set("enabled", True)
    assert control.feed(live.store, live.home)["trouble"] == ""
    control.update(live.store, {"brain": "external"})
    assert "No assistant" in control.feed(live.store, live.home)["trouble"]  # picked, nobody attached
    brain.attach(live.store, "Mr Frog")
    assert control.feed(live.store, live.home)["trouble"] == ""  # it just checked in
    live.store.set(brain.SEEN, time.time() - brain.STALE_S - 5)
    assert "Mr Frog hasn't checked in" in control.feed(live.store, live.home)["trouble"]
    live.store.set("enabled", False)
    assert control.feed(live.store, live.home)["trouble"] == ""  # off says nothing


def test_pushes_a_day_follows_the_nudge_until_set(live):
    live.store.set("nudge", "gentle")
    assert brain.settings(live.store, live.home, 0.0)["pushes_per_day"] == 2
    live.store.set("nudge", "eager")
    shown = brain.settings(live.store, live.home, 0.0)
    assert shown["pushes_per_day"] == 8 and shown["pushes_per_day_set"] is False
    control.update(live.store, {"pushes_per_day": 4})
    shown = brain.settings(live.store, live.home, 0.0)
    assert shown["pushes_per_day"] == 4 and shown["pushes_per_day_set"] is True
    assert control.state(live.store, live.home)["pushes_per_day"] == 4
    for bad in (-1, 21, "5", True, 2.5):
        with pytest.raises(control.Refused):
            control.update(live.store, {"pushes_per_day": bad})
    assert live.store.get("pushes_per_day") == 4  # a bad value changes nothing
    control.update(live.store, {"pushes_per_day": None})
    assert brain.settings(live.store, live.home, 0.0)["pushes_per_day"] == 8


def test_the_briefing_and_the_wrap_up_are_set_in_pulse(live):
    shown = brain.settings(live.store, live.home, 0.0)
    assert shown["brief"]["on"] and shown["brief"]["sections"] == list(brain.BRIEF_SECTIONS)
    assert shown["wrapup"] == {"on": True, "time": "20:30", "sections": list(brain.WRAPUP_SECTIONS)}
    control.update(live.store, {"brain_brief": {"time": "7:15", "sections": ["weather", "calendar"]},
                                "brain_wrapup": {"on": False, "time": "21:00"}})
    shown = brain.settings(live.store, live.home, 0.0)
    assert shown["brief"] == {"on": True, "time": "07:15", "sections": ["calendar", "weather"]}
    assert live.store.get("brief_time") == "07:15"  # the briefing's time is Pulse's brief time
    assert shown["wrapup"]["on"] is False and shown["wrapup"]["time"] == "21:00"
    state = control.state(live.store, live.home)
    assert state["wrapup"]["time"] == "21:00" and state["brief"]["time"] == "07:15"
    for bad in ({"sections": ["news"]}, {"time": "25:00"}, {"on": "yes"}, {"colour": "red"}, "on"):
        with pytest.raises(control.Refused):
            control.update(live.store, {"brain_wrapup": bad})


def test_a_brain_card_carries_its_smart_snooze_and_the_fixed_rests(live):
    brain.attach(live.store, "Mr Frog", take_over=True)
    live.store.set("time_zone", "UTC")
    now = time.time()
    first = brain.post_card(live.store, card(snooze_at=now + 3 * 3600, snooze_label="after your 3 pm meeting"))
    entry = next(c for c in control.feed(live.store, live.home)["cards"] if c["id"] == first)
    assert entry["snooze"] == {"at": now + 3 * 3600, "label": "after your 3 pm meeting"}
    assert control.dismiss(live.store, first, True, until="suggested", home=live.home, now=now)
    assert live.store.card(first)["rest_until"] == now + 3 * 3600
    other = brain.post_card(live.store, card("assistant:case-9"))
    assert "snooze" not in next(c for c in control.feed(live.store, live.home)["cards"] if c["id"] == other)
    with pytest.raises(control.Refused):  # no suggested time on this one
        control.dismiss(live.store, other, True, until="suggested", home=live.home, now=now)
    assert control.dismiss(live.store, other, True, until="hour", home=live.home, now=now)
    assert live.store.card(other)["rest_until"] == now + 3600
    control.dismiss(live.store, other, False, now=now)
    noon = 1797249600.0  # 12:00 UTC
    assert control.dismiss(live.store, other, True, until="tonight", home=live.home, now=noon)
    assert live.store.card(other)["rest_until"] == noon + 8.5 * 3600  # the wrap-up, 20:30
    for bad in ({"snooze_at": "soon"}, {"snooze_at": now, "snooze_label": "x" * 41}):
        with pytest.raises(brain.BrainError):
            brain.post_card(live.store, card("assistant:case-3", **bad))


def test_the_brains_push_goes_like_pulses_own(live, monkeypatch):
    sent = []
    monkeypatch.setattr(sys.modules["conduit_push.client"], "enqueue", lambda event: sent.append(event) or True)
    with pytest.raises(brain.BrainError):
        brain.push(live.store, card_id=1, title="Heads up", body="The bill is due Friday.")
    brain.attach(live.store, "Mr Frog", take_over=True)
    assert brain.push(live.store, card_id=1, title="Heads up", body="The bill is due Friday.", level="active",
                      home=live.home)
    assert sent[-1]["title_label"] == "pulse.noticed" and sent[-1]["title"] == "Heads up"
    live.store.set("private_pushes", True)
    brain.push(live.store, card_id=2, title="Heads up", body="Your blood test results", private=True, home=live.home)
    assert "blood" not in str(sent[-1])
    with pytest.raises(brain.BrainError):
        brain.push(live.store, card_id=3, title="x", body="y", level="loud")
