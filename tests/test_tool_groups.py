"""tool_groups: which of the plugin's tools a profile gets (work-only teammates).

A teammate bot that answers other bots' asks needs the work tools and nothing
else - no phone, no health, no location, no notifications - and it is never
paired and never reads another profile's phone data. These tests hold the
setting to that, hold the default (no setting) to every tool as before, and
hold a setting that can't be read to nothing at all.
"""

import importlib.util
import json
import os
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]

if "hermes_constants" not in sys.modules:
    _hermes_constants = types.ModuleType("hermes_constants")
    _hermes_constants.get_hermes_home = lambda: pathlib.Path(os.environ["HERMES_HOME"])
    sys.modules["hermes_constants"] = _hermes_constants
if "conduit_push" not in sys.modules:
    _pkg = types.ModuleType("conduit_push")
    _pkg.__path__ = [str(ROOT)]
    sys.modules["conduit_push"] = _pkg


def _load(name, path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tool_groups = _load("conduit_push.tool_groups", ROOT / "tool_groups.py")
client = _load("conduit_push.client", ROOT / "client.py")
profile_sharing = _load("conduit_push.profile_sharing", ROOT / "profile_sharing.py")
plugin = _load("conduit_push.__init__", ROOT / "__init__.py")

WORK = tool_groups.WORK_TOOLS
ROOMS = tool_groups.ROOM_TOOLS
PHONE = tool_groups.PHONE_TOOLS


class _Absent:
    """The setting isn't in the profile's config at all."""


_ABSENT = _Absent()


def _settings(home, value):
    """Writes a profile's config.yaml with ``tool_groups`` set to ``value``."""
    if value is _ABSENT:
        text = "plugins:\n  entries:\n    conduit_push:\n      settings:\n        conduit_rooms_only: false\n"
    else:
        body = json.dumps(list(value)) if isinstance(value, (list, tuple)) else json.dumps(value)
        text = ("plugins:\n  entries:\n    conduit_push:\n      settings:\n"
                f"        tool_groups: {body}\n")
    (home / "config.yaml").write_text(text, encoding="utf-8")
    tool_groups._clear()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    tool_groups._clear()
    yield tmp_path
    tool_groups._clear()


def _ctx(tools, skills):
    return types.SimpleNamespace(
        profile_name="cipher",
        register_hook=lambda name, fn: None,
        register_cli_command=lambda **kwargs: None,
        register_tool=lambda **kwargs: tools.append(kwargs),
        register_skill=lambda name, path: skills.append((name, path)),
        register_auxiliary_task=lambda *args, **kwargs: None,
        on_unload=lambda fn: None,
    )


def _registered():
    """The tools and skills the plugin registers for the home in $HERMES_HOME."""
    tools, skills = [], []
    plugin.register(_ctx(tools, skills))
    return [tool["name"] for tool in tools], [name for name, _ in skills]


def test_a_work_only_profile_gets_the_work_tools_and_nothing_else(home):
    _settings(home, ["work"])
    names, skills = _registered()
    assert set(names) == set(WORK)
    assert "work_reply" in names and "work_progress" in names
    assert not [name for name in names if name.startswith("conduit_")]
    assert skills == []


def test_no_phone_tool_is_registered_for_a_work_only_profile(home):
    _settings(home, ["work"])
    names, _ = _registered()
    for name in ("conduit_health", "conduit_location", "conduit_calendar", "conduit_contacts", "conduit_phone",
                 "conduit_call_user", "conduit_call_watch", "conduit_notify", "conduit_page_publish",
                 "conduit_maps", "conduit_pulse_add", "conduit_react", "conduit_watch_report", "conduit_chat_done"):
        assert name not in names, f"{name} must not reach a work-only profile"


def test_the_work_group_and_the_rooms_group_together_but_no_phone(home):
    _settings(home, ["work", "rooms"])
    names, _ = _registered()
    assert set(names) == set(WORK) | set(ROOMS)
    assert not set(names) & set(PHONE)


def test_a_profile_with_no_setting_gets_every_tool_as_before(home):
    _settings(home, _ABSENT)
    names, skills = _registered()
    assert set(names) == set(tool_groups.EVERY_TOOL)
    assert set(names) == set(WORK) | set(ROOMS) | set(PHONE)
    assert "conduit_health" in names and "work_reply" in names
    assert set(skills) == set(tool_groups.EVERY_SKILL)


def test_the_word_all_means_every_tool(home):
    _settings(home, "all")
    names, _ = _registered()
    assert set(names) == set(tool_groups.EVERY_TOOL)
    assert tool_groups.restricted(home) is False


def test_an_unknown_group_name_keeps_the_profile_with_no_tool_at_all(home, caplog):
    _settings(home, ["phon"])
    names, skills = _registered()
    assert names == [] and skills == []
    assert tool_groups.restricted(home) is True
    assert "isn't a group name" in caplog.text


def test_a_setting_that_is_not_a_group_list_keeps_the_profile_with_no_tool(home):
    _settings(home, True)
    assert tool_groups.restricted(home) is True
    assert _registered()[0] == []


def test_an_empty_list_names_no_group(home):
    _settings(home, [])
    assert tool_groups.restricted(home) is True
    assert _registered()[0] == []


def test_the_manifest_tools_are_all_in_a_group():
    # A tool added later without a group would reach a work-only profile: the
    # table has to know every tool the manifest offers.
    text = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
    provided = set()
    in_tools = False
    for line in text.splitlines():
        if line.startswith("provides_tools:"):
            in_tools = True
            continue
        if in_tools:
            if line.startswith("  - "):
                provided.add(line[4:].strip())
            elif line and not line.startswith(" "):
                break
    assert provided, "provides_tools not found in plugin.yaml"
    assert provided - tool_groups.EVERY_TOOL == set(), (
        "these tools are in the manifest but in no group: " + ", ".join(sorted(provided - tool_groups.EVERY_TOOL)))


def test_a_work_only_profile_is_never_paired(home, monkeypatch):
    _settings(home, ["work"])

    def _no_claim(*args, **kwargs):
        raise AssertionError("a work-only profile must not claim a pairing code")

    monkeypatch.setattr(client, "_request", _no_claim)
    with pytest.raises(ValueError) as error:
        client.claim_pairing("ABCDE-FGHJK")
    assert "work tools" in str(error.value)
    assert not (home / "conduit-push.json").exists()


def test_a_profile_with_no_setting_still_pairs(home, monkeypatch):
    _settings(home, _ABSENT)
    monkeypatch.setattr(client, "_request", lambda *a, **k: {
        "credential": "c", "installation_id": "11111111-2222-3333-4444-555555555555", "gateway_id": "g"})
    client.claim_pairing("ABCDE-FGHJK")
    assert (home / "conduit-push.json").exists()


def test_the_dashboard_refuses_to_pair_a_work_only_profile(home):
    _settings(home, ["work"])
    spec = importlib.util.spec_from_file_location("conduit_plugin_api_pairing", ROOT / "dashboard" / "plugin_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)

    def _no_claim(*args, **kwargs):
        raise AssertionError("a work-only profile must not claim a pairing code")

    with pytest.raises(api.core.TokenError) as error:
        api.pairing.pair_profile({"pairing_code": "ABCDE-FGHJK", "auto": True},
                                 path=home / "conduit-push.json", claim=_no_claim)
    assert error.value.status == 409
    assert "work tools" in str(error.value)
    assert not (home / "conduit-push.json").exists()


def test_a_work_only_profile_never_reads_another_profiles_store(home):
    _settings(home, ["work"])

    def _never(path):
        raise AssertionError("a work-only profile must not look at any profile's store")

    assert profile_sharing.reading_profile(home, _never) is None


def test_a_profile_with_no_setting_still_reads_a_shared_store(home):
    _settings(home, _ABSENT)
    (home / "conduit-push.json").write_text(json.dumps({"credential": "c", "installation_id": "i"}),
                                            encoding="utf-8")
    seen = []

    def _devices(path):
        seen.append(path)
        return []

    assert profile_sharing.reading_profile(home, _devices) is None
    assert seen == [home]
