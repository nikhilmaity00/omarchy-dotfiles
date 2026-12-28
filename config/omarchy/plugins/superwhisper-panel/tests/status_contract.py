#!/usr/bin/env python3
"""status.py against the fixture daemon: the contract the panel reads, with no install.

Runs standalone. If this passes, a contributor can develop the panel without
Superwhisper, and the panel holds no copy of any list the daemon owns.
"""
import json, os, subprocess, sys, time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ["SW_LANG"] = "en"


# The panel is Omarchy's, so the contract is pinned to a Hyprland session;
# desktop=... checks what another desktop is offered.
HYPRLAND = {"XDG_CURRENT_DESKTOP": "Hyprland"}
KDE = {"XDG_CURRENT_DESKTOP": "KDE", "HYPRLAND_INSTANCE_SIGNATURE": ""}


@contextmanager
def fixture_runtime(*flags, runtime=None):
  if runtime:
    flags = (*flags, "--runtime", str(runtime))
  daemon = subprocess.Popen([sys.executable, str(ROOT / "tools/fake-daemon.py"), *flags],
                            stdout=subprocess.PIPE, text=True)
  try:
    runtime = daemon.stdout.readline().strip().split("=", 1)[1]
    deadline = time.monotonic() + 5
    while not (Path(runtime) / "control.sock").exists():
      assert time.monotonic() < deadline, "fixture daemon never opened its socket"
      time.sleep(.02)
    yield runtime
  finally:
    daemon.terminate()
    daemon.wait(timeout=5)


def read_snapshot(runtime, desktop, helper=(), env=None, command=None):
  out = subprocess.run(command or [sys.executable, "-I", str(ROOT / "status.py"), *helper], capture_output=True, text=True,
                       env=dict(os.environ, SUPERWHISPER_RUNTIME=runtime, **desktop, **(env or {})), timeout=20)
  assert out.returncode == 0, out.stderr
  return json.loads(out.stdout)

def snapshot(*flags, runtime=None, desktop=HYPRLAND, helper=(), env=None, command=None):
  with fixture_runtime(*flags, runtime=runtime) as runtime:
    return read_snapshot(runtime, desktop, helper, env, command)


def rows_of(*flags, desktop=HYPRLAND):
    out = {}
    for group in snapshot(*flags, desktop=desktop)["configuration"]:
        for row in group["rows"]:
            out[row["key"]] = row
    return out

# The panel imports nothing from the application tree: that reach-out is what kept
# this directory from being a repository of its own.
source = (ROOT / "status.py").read_text()
assert "tray_menu" not in source, "status.py must not import the application's tray menu"
assert "sys.path" not in source, "status.py must not extend sys.path into the application tree"
assert "parents[3]" not in source, "status.py must not address the installed tree by depth"

# The QML cannot be driven from here, so its half of the same rule is read
# statically: every systemctl call and every command must go through the values
# the helper reported, never a literal unit or wrapper path.
service = (ROOT / "Service.qml").read_text()
for number, line in enumerate(service.splitlines(), 1):
    # The one exception is the program's own name, which the QML harness swaps
    # for a stand-in.
    if "systemctl" in line and 'property string serviceControl: "systemctl"' not in line:
        assert "serviceUnit" in line, f"Service.qml:{number} hardcodes a unit: {line.strip()}"
    if "execDetached" in line and "/.local/bin/" in line:
        assert False, f"Service.qml:{number} hardcodes a wrapper path: {line.strip()}"

s = snapshot("--phase", "recording")
assert s["ok"] and s["running"] and s["ready"], s
assert s["phase"] == "recording", s
assert s["processing"] == "offline", s
assert s["locale"] == {"code": "en", "direction": "ltr"}, s["locale"]

for mode, notice in (("cloud", "Switched to Offline Lite"), ("offline", None), ("offline_lite", None)):
    switched = snapshot("--processing", mode, "--offline-switch", "Offline Lite")
    assert switched["processing"] == mode and switched["offlineSwitch"] == notice, (mode, switched["offlineSwitch"])

# Every menu is named by the daemon, never rebuilt here.
for key in ("processingOptions", "languages", "tones", "microphones"):
  assert s[key], f"{key} came back empty"
  for row in s[key]:
    assert set(row) == {"value", "label"} and row["label"], row
assert [r["value"] for r in s["processingOptions"]] == ["cloud", "offline", "offline_lite"], s
assert s["tone"] == "semi-formal" and any(r["value"] == "casual" for r in s["tones"]), s

# A disconnected device is not offered, and the default sits at the top,
# naming the device it records from: stepping onto it in Settings draws that
# label at once, and the row's final text must not be wider than it.
assert s["microphones"][0] == {"value": "", "label": "System default · Built-in Audio"}, s
assert not any(r["label"] == "Unplugged" for r in s["microphones"]), s
assert s["microphone"] == "alsa_input.usb-Fixture", s

# `--panel` is the bar's own rows: the whole snapshot's first ones, with the same values.
BAR = ("ok", "running", "cli", "serviceUnit", "ready", "phase", "processing", "processingOptions",
       "language", "languageLabel", "languages", "tone", "tones", "writingStyle", "toneApplies",
       "microphone", "microphones", "last", "locale")
bar = snapshot("--phase", "recording", helper=("--panel",))
assert list(bar) == list(BAR) and list(s)[:len(BAR)] == list(BAR), (list(bar), list(s))
# Each fixture daemon stamps its last dictation as it starts.
unstamped = lambda answer: {**answer, "last": {**answer["last"], "createdAt": None}}
assert unstamped(bar) == unstamped({key: s[key] for key in BAR}), bar
# The widget's own command, read out of Service.qml with a directory of the test's in place of the session's.
import re, tempfile
widget = re.search(r'"python3", "-I", "-X", "pycache_prefix=" \+ Quickshell\.env\("XDG_RUNTIME_DIR"\) \+ "(/[\w-]+)", "-c",\s*"([^"]+)", helperPath\]', service)
assert widget, "Service.qml no longer imports status.py for its refresh"
kept_in, imported = widget.groups()
assert "'--panel'" in imported, "Service.qml must ask for the bar's snapshot, not the whole one"
with tempfile.TemporaryDirectory() as session:
  by_import = snapshot("--phase", "recording", command=[
    sys.executable, "-I", "-X", f"pycache_prefix={session}{kept_in}", "-c", imported, str(ROOT / "status.py")])
  kept = [str(path) for path in Path(session + kept_in).rglob("status.*.pyc")]
  assert not list(Path(session + kept_in).rglob("account_stats.*.pyc")), "bar loaded Account formatting"
assert unstamped(by_import) == unstamped(bar), by_import
assert len(kept) == 1, kept

# The configured language is named even when this mode cannot use it, so the panel
# can say so rather than showing a bare code.
assert s["language"] == "el" and s["languageLabel"] == "Greek", s
lite = snapshot("--processing", "offline_lite", "--language", "hi")
assert lite["languages"] == s["languages"]
assert not any(r["value"] == "hi" for r in lite["languages"])
language = next(row for group in lite["configuration"] for row in group["rows"] if row["key"] == "language")
assert language["value"] == "hi" and language["display"] == "Hindi", language

# The panel must act on the install it is reading. A development service owns a
# different socket, wrapper and unit; sending an action to the release wrapper
# instead fails with a bare "No such file or directory (os error 2)" from a
# binary that was never started.
import tempfile
with tempfile.TemporaryDirectory() as parent:
  home = Path(parent) / "home"
  (home / ".local/bin").mkdir(parents=True)
  for name in ("superwhisper", "superwhisper-dev"):
    (home / ".local/bin" / name).touch()
  linked = {"HOME": str(home)}
  dev = Path(parent) / "superwhisper-dev"
  d = snapshot(runtime=dev, env=linked)
  assert d["cli"] == str(home / ".local/bin/superwhisper-dev"), d["cli"]
  assert d["serviceUnit"] == "superwhisper-dev.service", d
  release = Path(parent) / "superwhisper"
  r = snapshot(runtime=release, env=linked)
  assert r["cli"] == str(home / ".local/bin/superwhisper"), r["cli"]
  assert r["serviceUnit"] == "superwhisper.service", r
  # Omarchy's package installs /usr/bin/superwhisper; the ~/.local/bin link
  # comes only from its per-user setup, which fresh installs skipped
  # (omacom/omarchy#15551). The panel must still name a command that exists.
  packaged = Path(parent) / "usr/bin"
  packaged.mkdir(parents=True)
  (packaged / "superwhisper").write_text("#!/bin/sh\n")
  (packaged / "superwhisper").chmod(0o755)
  bare = Path(parent) / "bare"
  bare.mkdir()
  unlinked = {"HOME": str(bare), "PATH": f"{packaged}:{os.environ['PATH']}"}
  p = snapshot(runtime=release, env=unlinked)
  assert p["cli"] == str(packaged / "superwhisper"), p["cli"]
  idle = json.loads(subprocess.run([sys.executable, str(ROOT / "status.py")], capture_output=True, text=True,
                                   timeout=20, env=dict(os.environ, SUPERWHISPER_RUNTIME="/nonexistent",
                                                        **unlinked)).stdout)
  assert idle["cli"] == str(packaged / "superwhisper"), idle["cli"]

# The configuration screen: the window renders whatever arrives here, so the
# shape is the contract rather than any individual setting.
screen = snapshot("--processing", "cloud", "--language", "en")["configuration"]
assert [g["group"] for g in screen] == ["General", "Vocabulary", "Sound", "Keyboard shortcuts",
                                        "Application", "History"], screen
assert [r["key"] for r in screen[0]["rows"]] == ["language", "tone", "writingStyle", "customInstructions", "rewriteLevel", "processing",
                                                 "realtime", "realtimeFloating", "indicator"], screen[0]
assert [r["key"] for r in screen[1]["rows"]] == ["autoVocabulary", "agentVocabulary"], screen[1]
seen = {}
for group in screen:
    assert group["rows"], group
    for row in group["rows"]:
        assert set(row) - {"requires", "also", "optionHelp", "info", "installedLabel", "bound",
                           "managed", "chords", "rowHelp", "deviceLabel", "disabled", "conflicts"} == {
            "key", "label", "kind", "action", "control", "value", "display", "options", "set", "help"}, row
        assert row["control"] in ("scale", "segmented", "switch", "slider",
                                  "picker", "cycle", "text", "editor"), row
        # An editor row opens its own dialog, and only that row is one.
        assert (row["control"] == "editor") == (row["key"] == "customInstructions"), row
        assert row["label"] and row["help"], row
        assert row["kind"] in ("choice", "switch", "slider", "text"), row
        # A level with no device to set draws as text rather than a slider that
        # would write nowhere, and says why: the display names the missing
        # thing and the explanation carries the daemon's own sentence, which
        # is the one that says what to do about it.
        if row["kind"] == "slider" and not row["set"]:
            assert row["control"] == "text", row
            assert row["display"] and row["display"] != f"{row['value']}%", row
            assert row["help"] and "selected microphone" not in row["help"], row
        # A switch is exactly two states, so the window can draw one.
        if row["kind"] == "switch":
            assert [o["value"] for o in row["options"]] == ["true", "false"], row
            assert isinstance(row.get("disabled", False), bool), row
        # A row that offers choices must be able to apply one, and a row that
        # cannot be applied must not pretend to offer any. A slider carries a
        # range rather than a list, so it has commands and no options.
        if row["kind"] in ("choice", "switch"):
            assert (bool(row["options"]) and not row.get("disabled")) == bool(row["set"]), row
        else:
            assert not row["options"], row
        for option in row["options"]:
            # Processing modes also say what choosing them would download.
            extra = {"download", "downloadLabel"} if row["key"] == "processing" else set()
            assert {"value", "label"} <= set(option) <= {"value", "label"} | extra \
                and option["label"], option
        seen[row["key"]] = row
assert len(seen) == 26, sorted(seen)
assert seen["playback"]["optionHelp"]["muffle"] == "Other audio drops to a muffled beat, like music through a wall."
assert seen["agentVocabulary"]["control"] == "text", seen["agentVocabulary"]

# Dictate offers Realtime only when the daemon reports an engine for this selection.
realtime = rows_of("--processing", "cloud", "--language", "en")["realtime"]
english = json.loads((ROOT / "i18n/en.json").read_text())
assert realtime == {
    "key": "realtime", "label": english["schema.realtime.label"], "kind": "switch", "control": "switch",
    "action": None, "value": "false", "display": "Off", "disabled": False,
    "options": [{"value": "true", "label": "On"}, {"value": "false", "label": "Off"}],
    "set": [["general", "set", "realtimeOutput", "%j"]],
    "help": english["schema.realtime.help"],
}, realtime
disabled = rows_of("--processing", "cloud", "--usage-exhausted")["realtime"]
assert disabled == dict(realtime, disabled=True, set=[],
                        help=english["schema.realtime.proHelp"]), disabled
assert not rows_of("--processing", "cloud", "--usage-exhausted", "--licensed")["realtime"]["disabled"]
for processing, language in (("cloud", "auto"), ("cloud", "ru"),
                             ("offline", "hi"), ("offline_lite", "hi")):
    rows = rows_of("--processing", processing, "--language", language)
    assert "realtime" not in rows and "realtimeFloating" not in rows, rows

for mode in ("offline", "offline_lite"):
    local = rows_of("--processing", mode, "--language", "en", "--usage-exhausted", "--realtime")
    assert local["realtime"] == dict(realtime, value="true", display="On"), local["realtime"]
    assert "realtimeFloating" in local, mode


def visible(rows, key):
    row = rows.get(key)
    if not row:
        return False
    requires = row.get("requires")
    if not requires:
        return True
    needed = requires["value"] if isinstance(requires["value"], list) else [requires["value"]]
    return rows[requires["key"]]["value"] in needed


cloud = ("--processing", "cloud", "--language", "en")
writing_options = json.loads((ROOT.parents[2] / "src/writing_style/options.json").read_text())
for key, setting, offered in [
    ("writingStyle", "linux.writingStyle", "writingStyles"),
    ("rewriteLevel", "rewriteLevel", "rewriteLevels"),
]:
    row = seen[key]
    expected = [(option["value"], option["label"]) for option in writing_options[offered]]
    assert row["control"] == "segmented" and row["value"] == expected[0][0], row
    assert [(option["value"], option["label"]) for option in row["options"]] == expected, row
    assert row["set"] == [["general", "set", setting, "%j"]], row
assert seen["rewriteLevel"]["help"] == english["schema.rewriteLevel.help"], seen["rewriteLevel"]
# Each style says what it does, so Message never shows the As spoken help.
style_help = {option["value"]: english[f"schema.writingStyle.{option['value']}.help"]
              for option in writing_options["writingStyles"]}
assert seen["writingStyle"]["optionHelp"] == style_help and len(set(style_help.values())) == 3, seen["writingStyle"]
for mode in ("cloud", "offline", "offline_lite"):
    rows = rows_of("--processing", mode)
    assert visible(rows, "tone") and visible(rows, "writingStyle"), rows
    assert visible(rows, "rewriteLevel") == (mode == "cloud"), rows
    assert rows["writingStyle"]["help"] == style_help["message"], rows["writingStyle"]
    voice = rows_of("--processing", mode, "--writing-style", "voice")
    assert voice["writingStyle"]["help"] == style_help["voice"], voice["writingStyle"]
    assert voice["writingStyle"]["display"] == "As spoken", voice
    assert not visible(voice, "tone") and not visible(voice, "rewriteLevel"), voice
    # Custom runs in Cloud only: the offline modes write it as Message, so its Tone stays.
    custom = rows_of("--processing", mode, "--writing-style", "custom", "--custom-instructions", "Use bullets.")
    assert custom["writingStyle"]["help"] == style_help["custom"], custom["writingStyle"]
    assert custom["writingStyle"]["help"].startswith("Cloud only."), custom["writingStyle"]
    assert visible(custom, "tone") == (mode != "cloud") and not visible(custom, "rewriteLevel"), custom
    assert visible(custom, "customInstructions") == (mode == "cloud"), custom
    assert not visible(rows, "customInstructions") and not visible(voice, "customInstructions"), rows
    # A daemon from before styles always uses the Tone, even with a style saved by a newer release.
    old = rows_of("--processing", mode, "--writing-style", "voice", "--no-writing-options")
    assert visible(old, "tone") and "writingStyle" not in old and "rewriteLevel" not in old, old
    assert "customInstructions" not in old, old
# A legacy pair hears offline and cleans up with S1-Language, so Custom runs and its instructions can be edited.
pair = ("--processing", "offline", "--legacy-pair", "--custom-instructions", "Use bullets.")
legacy = rows_of(*pair, "--writing-style", "custom")
assert legacy["processing"]["value"] == "legacy", legacy["processing"]
assert visible(legacy, "customInstructions") and not visible(legacy, "tone"), legacy
assert legacy["customInstructions"]["value"] == "Use bullets.", legacy["customInstructions"]
legacy = rows_of(*pair, "--writing-style", "message")
assert visible(legacy, "tone") and not visible(legacy, "customInstructions"), legacy
custom = ("--processing", "cloud", "--writing-style", "custom")
written = "Use short bullet points.\n\tKeep  every name and number."
instructions = rows_of(*custom, "--custom-instructions", written)["customInstructions"]
assert instructions == {
    "key": "customInstructions", "label": english["schema.customInstructions.label"], "kind": "text",
    "control": "editor", "action": None, "value": written,
    "display": "Use short bullet points. Keep every name\u2026", "options": [],
    # The new value goes in on stdin, never as an argument other users can list.
    "set": [["general", "set", "linux.customInstructions", "--stdin"]],
    "help": english["schema.customInstructions.help"], "requires": {"key": "writingStyle", "value": "custom"},
}, instructions
empty = rows_of(*custom)["customInstructions"]
assert empty["value"] == "" and empty["display"] == english["schema.customInstructions.empty"], empty
# The daemon cuts the line; the helper shows it as it came and makes none of its own.
unsent = rows_of(*custom, "--custom-instructions", written, "--no-instructions-preview")["customInstructions"]
assert unsent["value"] == written and unsent["display"] == english["schema.customInstructions.empty"], unsent
# The bar hides its Tone row while the style uses none in this mode.
for flags, style, applies in (((), "message", True), (("--writing-style", "voice"), "voice", False),
                              (custom, "custom", False),
                              (("--processing", "offline", "--writing-style", "custom"), "custom", True),
                              (("--writing-style", "voice", "--no-writing-options"), "", True)):
    drawn = snapshot(*flags, helper=("--panel",))
    assert (drawn["writingStyle"], drawn["toneApplies"]) == (style, applies), (flags, style)
    assert "customInstructions" not in json.dumps(drawn), drawn
panel = (ROOT / "Panel.qml").read_text()
for rule in ('readonly property bool canChooseTone: sw.toneApplies',
             'canChooseTone ? [{ id: "tone"',
             'if (id === "tone") return canChooseTone ? sw.tones : []'):
    assert rule in panel, f"Panel.qml must hide the Tone row and its choices for a style without one: {rule}"
assert "parsed.toneApplies" in service, "Service.qml must read the bar snapshot's toneApplies"
assert "realtimeFloating" not in rows_of(*cloud, "--realtime", "--usage-exhausted")
assert "realtimeFloating" not in rows_of("--processing", "cloud", "--language", "auto")
for mode in ("cloud", "offline", "offline_lite"):
    selection = ("--processing", mode, "--language", "en")
    assert not visible(rows_of(*selection), "realtimeFloating"), mode
    for flag, value, display in (("--realtime-inline", "false", "Off"),
                                 ("--no-realtime-inline", "true", "On")):
        live = rows_of(*selection, "--realtime", flag)
        floating = live["realtimeFloating"]
        assert visible(live, "realtimeFloating"), mode
        assert floating["value"] == value and floating["display"] == display, floating
        assert floating["label"] == english["schema.realtimeFloating.label"], floating
        assert floating["help"] == english["schema.realtimeFloating.help"], floating
        assert floating["set"] == [["general", "set", "linux.realtimeInline", "%notbool"]], floating
assert seen["realtimeFloating"]["requires"] == {"key": "realtime", "value": "true"}

# Rules between rows travel as data, so the window applies them without knowing
# any setting by name: a dependent row names the row and value it needs, and a
# choice names the rows it changes along with itself, by keys that exist.
for row in seen.values():
    if "requires" in row:
        assert set(row["requires"]) == {"key", "value"}, row
        assert row["requires"]["key"] in seen, row
    for value, others in (row.get("also") or {}).items():
        assert value in [o["value"] for o in row["options"]], row
        assert all(key in seen for key in others), row
assert seen["saveRecordings"]["requires"] == {"key": "saveHistory", "value": "true"}
assert seen["retention"]["requires"] == {"key": "saveHistory", "value": "true"}
assert seen["saveHistory"]["also"] == {"false": {"saveRecordings": "false"}}
# The daemon refuses history off while recordings are kept, so recordings go first.
assert seen["saveHistory"]["set"][0] == ["general", "set", "linux.saveRecordingAudio", "false"]
# Only shortcuts the daemon would accept are offered: no chord another action
# uses, and no Disabled where it would leave nothing to start recording with.
for name in ("hold", "toggle"):
    offered = {o["value"] for o in seen[name]["options"]}
    for other in ("hold", "toggle"):
        if other != name and seen[other]["value"]:
            assert seen[other]["value"] not in offered, (name, other, offered)
# The cancel shortcut is set from the CLI only; Settings offers no row for it.
assert "cancel" not in seen, seen.get("cancel")

# Processing carries the one action its models currently need. The panel holds no
# copy of which mode needs what: the daemon reports it and this turns it into a
# command. Cloud needs none; an offline mode offers Download or Delete.
# Cloud runs nothing locally, so it offers nothing to download or delete.
assert rows_of("--processing", "cloud")["processing"]["action"] is None
# An offline mode with its models present offers to remove them, and asks first.
offline = rows_of("--processing", "offline")
assert offline["processing"]["action"]["label"] == "Delete", offline["processing"]
assert offline["processing"]["action"]["confirm"], "deleting models must ask first"
# The installed size sums only the models this mode has on disk.
assert offline["processing"]["installedLabel"] == "2.4 GB", offline["processing"]
assert rows_of("--processing", "offline", "--models-missing")["processing"]["installedLabel"] == "400 MB"
assert "installedLabel" not in rows_of("--processing", "cloud")["processing"]
# One request that unloads before deleting, not a file-by-file removal under
# workers that still hold the models.
# Deleting moves off the mode first: here Offline Lite still lacks its model,
# so to Cloud, and only Offline's own models are removed.
assert offline["processing"]["action"]["commands"] == [
    ["models", "select", "cloud"],
    ["models", "remove-offline", "--confirm", "--mode", "offline"]], offline["processing"]["action"]
assert "switch to Cloud" in offline["processing"]["action"]["confirm"], offline["processing"]["action"]

action = rows_of("--processing", "offline", "--models-missing")["processing"]["action"]
assert action["label"] == "Download" and not action["confirm"], action
assert action["commands"] == [["models", "prepare"]], action  # queues every missing model

# Downloading, the row shows how far along it is and offers no second Download.
downloading = rows_of("--processing", "offline", "--models-missing", "--downloading")["processing"]
progress = dict(downloading["progress"])
models_progress = progress.pop("models")
assert progress == {"fraction": 0.25, "state": "downloading", "activeId": "cohere-transcription",
                    "doneBytes": 500_000_000, "totalBytes": 2_000_000_000, "bytesPerSec": 18_400_000,
                    "etaSeconds": 82, "label": "Downloading 25%",
                    "detail": "18.4 MB/s · 1m 22s left",
                    "bytesLabel": "500 MB / 2.0 GB"}, downloading
# The panel passes through downloadProgress.models from the daemon.
assert models_progress == [
    {"id": "cohere-transcription", "ready": False, "done": 500_000_000, "total": 2_000_000_000},
    {"id": "vocabulary", "ready": True, "done": 400_000_000, "total": 400_000_000}], models_progress
for processing, language, model in (("offline_lite", "en", "cohere-transcription-nano"),
                                    ("offline", "ru", "transcription"),
                                    ("offline_lite", "ru", "transcription")):
    routed = rows_of("--processing", processing, "--language", language, "--downloading")["processing"]
    assert routed["progress"]["activeId"] == model, routed
    assert routed["progress"]["models"][0]["id"] == model, routed
assert downloading["action"] is None, downloading
for stage, label in (("waiting", "Waiting for connection..."), ("verifying", "Verifying..."),
                     ("extracting", "Extracting...")):
  shown = rows_of("--processing", "offline", "--download-state", stage)["processing"]["progress"]
  assert (shown["state"], shown["label"], shown["detail"]) == (stage, label, ""), shown
  assert shown["bytesPerSec"] is None and shown["etaSeconds"] is None, shown

sys.path.insert(0, str(ROOT))
from status import model_row
published = dict(downloading["progress"], detail="Daemon display text", bytesLabel="Daemon byte text")
assert model_row({"downloadProgress": published})["progress"] is published

# A pre-progress daemon may report a damaged destination at full size.
mode = {"processing": "offline", "active": "first", "queued": ["repair"],
        "selectionModels": [{"id": model, "ready": False} for model in ("first", "repair")],
        "models": [{"id": "first", "sizeBytes": 2_000,
                    "download": {"state": "downloading", "bytes": 1_000}},
                   {"id": "repair", "sizeBytes": 4_000, "diskBytes": 4_000, "partialBytes": 500}]}
shown = model_row(mode)["progress"]
assert shown == {"fraction": 0.25, "label": "Downloading 25%", "models": [
    {"id": "first", "ready": False, "done": 1_000, "total": 2_000},
    {"id": "repair", "ready": False, "done": 500, "total": 4_000}]}, shown
mode["models"][0]["download"]["state"] = "waiting"
assert model_row(mode)["progress"] == dict(shown, label="Waiting for connection...")
mode["active"] = "unrelated"
mode["models"].append({"id": "unrelated", "download": {"state": "waiting"}})
assert model_row(mode)["progress"] == shown
mode["downloadProgress"] = None
assert "progress" not in model_row(mode)

# Atomic select+prepare requires a daemon that exposes downloadProgress; older daemons need two commands.
mode_choices = {"processing": "cloud", "processingModes": [
    {"value": "cloud", "label": "Cloud", "missing": [], "downloadBytes": 0},
    {"value": "offline_lite", "label": "Offline Lite", "missing": ["parakeet"], "downloadBytes": 680_000_000}]}
legacy_lite = next(o for o in model_row(mode_choices)["options"] if o["value"] == "offline_lite")
assert legacy_lite["download"] == [["models", "select", "offline_lite"], ["models", "prepare"]], legacy_lite
current_lite = next(
    o for o in model_row(dict(mode_choices, downloadProgress=None))["options"]
    if o["value"] == "offline_lite")
assert current_lite["download"] == [["models", "select", "offline_lite", "--prepare"]], current_lite

# An off-ladder retention still reads as a period, and reads singular at one.
assert seen["retention"]["display"] == "2 weeks", seen["retention"]
labels = [o["label"] for o in seen["retention"]["options"]]
assert "1 week" in labels and "1 weeks" not in labels, labels

# Read-only rows show a value and offer nothing; the shortcut rows are these.
# The control each row is drawn with is the helper's call, not the window's.
assert seen["launchAtLogin"]["control"] == "switch", seen["launchAtLogin"]
assert seen["tone"]["control"] == "scale", seen["tone"]
assert seen["processing"]["control"] == "segmented", seen["processing"]
assert seen["indicator"]["control"] == "segmented", seen["indicator"]
# A short list steps; a catalogue is searched rather than stepped, because every
# step writes and 103 of them is not a way to choose a language.
assert seen["playback"]["control"] == "cycle", seen["playback"]
cloud_language = rows_of("--processing", "cloud")["language"]
assert len(cloud_language["options"]) > 10, cloud_language
assert cloud_language["control"] == "picker", cloud_language
# Pill is one of the three the indicator offers.
assert [o["label"] for o in seen["indicator"]["options"]] == ["Edge glow", "Pill", "Off"]
def keyboard_rows(mode):
    return next(group["rows"] for group in snapshot("--omarchy-shortcuts", mode)["configuration"]
                if group["group"] == "Keyboard shortcuts")


bridge = keyboard_rows("bridge")
assert keyboard_rows("unmanaged") == bridge
assert [row["key"] for row in bridge] == ["hold", "toggle", "mouse", "send", "paste_last"], bridge
assert all(row["control"] == "cycle" and row["set"] for row in bridge), bridge
assert bridge[0]["display"] == "RightAlt \u00b7 F9 \u00b7 RightControl", bridge[0]
assert "Omarchy also binds RightAlt and F9." in bridge[0]["help"], bridge[0]
# Settings keeps Omarchy's keys in front of a chord it has just picked, and its
# recorder refuses a key Omarchy maps to another action: both read these.
assert bridge[0]["system"] == ["RightAlt", "F9"] and bridge[1]["system"] == ["Alt+Space"], bridge
assert bridge[0]["systemTaken"] == ["Alt+Space", "Escape", "Super+Return"], bridge[0]
assert bridge[1]["systemTaken"] == ["RightAlt", "F9", "Escape", "Super+Return"], bridge[1]
# Nor are they offered as presets there: saving one fails the daemon's conflict
# check and the row snaps back. Toggle's own Alt+Space stays, as its saved value.
for row in bridge[:2]:
    offered = [o["value"] for o in row["options"]]
    assert not set(offered) & set(row["systemTaken"]) - {row["value"]}, (row["key"], offered)
assert "RightAlt" not in [o["value"] for o in bridge[1]["options"]], bridge[1]
assert "Alt+Space" in [o["value"] for o in bridge[1]["options"]], bridge[1]
assert all("system" not in row and "systemTaken" not in row for row in bridge[2:4]), bridge
# Each choice carries how the row reads once it is saved, Omarchy's keys first,
# so Settings draws a pick without a joining rule of its own and never flashes
# Disabled. Recording a new chord has no such reading.
picked = {(row["key"], o["value"]): (o.get("display"), o.get("chords")) for row in bridge[:2] for o in row["options"]}
assert picked[("hold", "")] == ("RightAlt \u00b7 F9", ["RightAlt", "F9"]), picked
assert picked[("hold", "RightAlt")] == ("RightAlt \u00b7 F9", ["RightAlt", "F9"]), picked
assert picked[("hold", "RightControl")] == (bridge[0]["display"], bridge[0]["chords"]), picked
assert picked[("hold", "RightSuper")] == ("RightAlt \u00b7 F9 \u00b7 RightSuper", ["RightAlt", "F9", "RightSuper"]), picked
assert picked[("toggle", "")] == ("Alt+Space", ["Alt+Space"]), picked
assert picked[("toggle", "Alt+Space")] == (bridge[1]["display"], bridge[1]["chords"]), picked
assert picked[("toggle", "DoubleTap")] == ("Double-tap RightControl", ["RightControl"]), picked
assert picked[("hold", "__custom__")] == picked[("toggle", "__custom__")] == (None, None), picked
assert all("display" not in o for row in bridge[2:] for o in row["options"]), bridge

for mode, displays in (
    ("managed", ["RightAlt \u00b7 F9", "Alt+Space", "Escape", "Super+Return"]),
    ("empty", ["Managed by Omarchy"] * 3 + ["Off"]),
):
    managed = keyboard_rows(mode)
    assert [row["key"] for row in managed] == ["hold", "toggle", "cancel", "send", "paste_last"], managed
    assert [row["display"] for row in managed] == displays + ["Disabled"], managed
    for row in managed:
        assert row["kind"] == row["control"] == "text" and row["managed"] is True, row
        assert row["action"] is None and row["options"] == row["set"] == [], row
        assert "Omarchy also binds" not in row["help"] and "Record shortcut" not in row["help"], row
        assert row["info"] == row["help"], row
    for row in managed[:3]:
        assert "~/.config/hypr/bindings.lua" in row["help"], row
        assert "Setup > Defaults > Dictation" in row["help"], row
    assert "~/.config/omarchy/defaults/dictation-send" in managed[3]["help"], managed[3]

# Older or incomplete snapshots still give the managed rows a readable label.
import importlib.util
spec = importlib.util.spec_from_file_location("panel_status", ROOT / "status.py")
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)
partial = panel.omarchy_shortcut_rows({"hold": "RightAlt", "cancel": "", "send": ["Super+Return"]})
assert [row["display"] for row in partial] == ["RightAlt", "Managed by Omarchy", "Managed by Omarchy", "Off"], partial
assert panel.retention_label(1002 * 86400) == "1002 days"
missing = panel.omarchy_shortcut_rows(None)
assert [row["display"] for row in missing] == ["Managed by Omarchy"] * 3 + ["Off"], missing
# Daemon chords are filtered the same way on managed and editable rows.
odd = panel.omarchy_shortcut_rows({}, {"hold": ["", "Super+X", None], "toggle": "Super+T", "cancel": None})
assert [row["chords"] for row in odd] == [["Super+X"], [], [], []], odd
assert [row["display"] for row in odd][:2] == ["Super+X", "Managed by Omarchy"], odd
# Omarchy binds no re-paste key: a chord saved for it reads as not registered, never as Omarchy's.
unbound = panel.unbound_paste_last_row("Re-paste last dictation", {"paste_last": "Ctrl+Alt+V"}, "")
assert unbound["display"] == "Ctrl+Alt+V \u00b7 not registered", unbound
# The overlaps the daemon reports for a row are neither offered there nor taken by its recorder.
for desktop, key, paste_last, taken in (
    (KDE, "cancel", "Shift+Escape", ["Escape"]), (HYPRLAND, "cancel", "Ctrl+Escape", ["Escape"]),
    (HYPRLAND, "send", "Ctrl+Alt+Space", ["Space"]), (HYPRLAND, "send", "Ctrl+Alt+V", [])):
  with patch.dict(os.environ, desktop):
    row = panel.shortcut_row(key, "", {"hold": "F9", "paste_last": paste_last}, "",
                             paste_last_options={"conflicts": {key: taken, "toggle": ["F9"]}})
    older = panel.shortcut_row(key, "", {"hold": "F9", "paste_last": paste_last}, "")
  presets = panel.SHORTCUT_PRESETS if desktop is HYPRLAND else panel.DESKTOP_SHORTCUT_PRESETS
  hidden = set(presets[key]) - {o["value"] for o in row["options"]} - {paste_last}
  assert hidden == set(taken) and row["conflicts"] == [paste_last, *taken], (desktop, row)
  # Without a report no overlap is guessed, and the daemon still refuses one.
  assert older["conflicts"] == [paste_last], older
for mapped, chords in (("Super+T", ["Ctrl+Space"]), (["", "Super+T", None], ["Super+T", "Ctrl+Space"])):
  editable = panel.shortcut_row("toggle", "Toggle recording", {"toggle": "Ctrl+Space"}, "", None, {"toggle": mapped})
  assert editable["chords"] == chords, editable

# Elsewhere the glow is drawn as the pill, so only Pill and Off are offered,
# and a saved glow reads as the pill; shortcuts offer chords the portal takes.
kde = rows_of(desktop=KDE)
assert [o["label"] for o in kde["indicator"]["options"]] == ["Pill", "Off"], kde["indicator"]
assert kde["indicator"]["value"] in ("pill", "off"), kde["indicator"]
assert all("Right" not in o["label"] for o in kde["toggle"]["options"]), kde["toggle"]
# Cancel has a row there (Escape while recording, Shift+Escape otherwise); Hyprland keeps Escape unlisted.
assert [o["label"] for o in kde["cancel"]["options"]][:2] == ["Escape", "Shift+Escape"], kde["cancel"]
assert "F9" in [o["label"] for o in kde["hold"]["options"]], kde["hold"]
for indicator in (seen["indicator"], kde["indicator"]):
    assert indicator["help"] == "How recording shows on screen.", indicator
assert "cancel" not in rows_of(), "Hyprland lists no cancel row"
# The window sends the recorder's pause again when this reads false, so it arrives as the daemon gave it, and null where it gave none.
assert s["desktopPaused"] is None, "Hyprland: the daemon reports no desktop pause"
for how, paused in (("held", False), ("paused", True), ("refused", False)):
    there = snapshot("--desktop-shortcuts", how, desktop=KDE)
    assert there["desktopPaused"] is paused, (how, there["desktopPaused"])
    rows = {row["key"]: row for group in there["configuration"] for row in group["rows"]}
    shown = {key: row["display"] for key, row in rows.items()}
    assert rows["toggle"]["bound"] is True, rows["toggle"]
    assert rows["hold"]["bound"] is (how != "refused"), rows["hold"]
    assert shown["toggle"] == "Alt+Space", (how, shown["toggle"])
    assert shown["hold"] == ("RightAlt · already in use" if how == "refused" else "RightAlt"), (how, shown["hold"])
assert "desktopPaused" not in snapshot("--desktop-shortcuts", "paused", desktop=KDE, helper=("--panel",)), "the bar draws no pause"
# A side mouse button has its own row beside push to talk, on Hyprland only.
assert [o["value"] for o in seen["mouse"]["options"]][:2] == ["Mouse4", "Mouse5"], seen["mouse"]
assert seen["mouse"]["set"] == [["shortcuts", "set", "mouse", "%chord"]], seen["mouse"]
assert "mouse" not in kde, "Only Hyprland binds a mouse button"
# Send is a shortcut, off until set, offering Space first, Hyprland only, and
# explains itself on hover (info).
assert seen["send"]["value"] == "" and seen["send"]["options"][0]["value"] == "Space", seen["send"]
assert seen["send"]["set"] == [["shortcuts", "set", "send", "%chord"]], seen["send"]
assert seen["send"]["info"], seen["send"]
assert "send" not in kde, "Only Hyprland's key hook sees a key during the hold"
# Re-paste is opt-in and available through both native and desktop routes.
for row in (seen["paste_last"], kde["paste_last"]):
    assert row["label"] == "Re-paste last dictation", row
    assert row["value"] == "" and row["display"] == "Disabled", row
    assert row["set"] == [["shortcuts", "set", "paste_last", "%chord"]], row
    assert {"ctrl+v", "ctrl+shift+v", "shift+insert"} <= set(row["conflicts"]), row
    assert {"", "F10", "Ctrl+Alt+V"} <= {o["value"] for o in row["options"]}, row
collision = panel.shortcut_row("paste_last", "Re-paste last dictation", {"toggle": "Alt+Ctrl+V"},
                               "", paste_last_options={"presets": ["Ctrl+Alt+V", "F10"]})
assert "Ctrl+Alt+V" not in {o["value"] for o in collision["options"]}, collision
assert "Alt+Ctrl+V" in collision["conflicts"], collision
# Through a whole snapshot, the daemon's overlaps reach the re-paste recorder as they are.
assert {"Escape", "Ctrl+Escape", "Ctrl+Alt+Shift+Super+Escape"} <= set(seen["paste_last"]["conflicts"]), seen["paste_last"]
there = {row["key"]: row for group in snapshot("--desktop-shortcuts", "held", desktop=KDE)["configuration"]
         for row in group["rows"]}["paste_last"]
assert "Shift+Escape" in there["conflicts"] and "Ctrl+Escape" not in there["conflicts"], there

# A shortcut offers the common chords, whatever is set now, Disabled, and the
# one option that records instead of applying.
for key in ("hold", "toggle"):
    labels = [o["label"] for o in seen[key]["options"]]
    assert labels[-2:] == ["Disabled", "Record shortcut (Enter)"], seen[key]
    assert seen[key]["value"] in [o["value"] for o in seen[key]["options"]], seen[key]
    assert seen[key]["set"] == [["shortcuts", "set", key, "%chord"]], seen[key]
assert "RightAlt" in [o["value"] for o in seen["hold"]["options"]], seen["hold"]
assert "DoubleTap" in [o["value"] for o in seen["toggle"]["options"]], seen["toggle"]
assert "DoubleTap" not in [o["value"] for o in kde["toggle"]["options"]], "Only Hyprland reports the taps"
# A level is dragged, and the style it writes has to be JSON or `audio set`
# refuses it with "expected value at line 1 column 1".
assert seen["effectVolume"]["control"] == "slider", seen["effectVolume"]
assert ["audio", "set", "soundEffectVolume", "%unit"] in seen["effectVolume"]["set"]
assert ["audio", "set", "recordingIndicatorStyle", "%stylejson"] in seen["indicator"]["set"]
# Sound effects is macOS's one choice: three themes and Off, set in one command.
assert [o["value"] for o in seen["soundEffects"]["options"]] == ["simple", "classic", "mechanical", "off"], seen["soundEffects"]
assert seen["soundEffects"]["set"] == [["audio", "style", "%s"]], seen["soundEffects"]
assert seen["soundEffects"]["control"] == "cycle", seen["soundEffects"]
assert seen["hold"]["display"] == "RightAlt", seen["hold"]
# A daemon that reports no Omarchy keys leaves the rows as they were.
assert not {"system", "systemTaken"} & (seen["hold"].keys() | seen["toggle"].keys()), seen["hold"]
assert not any({"display", "chords"} & o.keys() for k in ("hold", "toggle") for o in seen[k]["options"]), seen["toggle"]

# The recording indicator needs two commands, and every placeholder a command
# carries has to be one the settings window knows how to expand: its encode()
# in app/settings/src/contract.rs spells each one out, and passes %s and %n,
# which stand for the value itself, through unchanged.
assert len(seen["indicator"]["set"]) == 2, seen["indicator"]
known = {"%s", "%n", "%j", "%onoff", "%notbool", "%notoff", "%stylejson", "%pct", "%unit",
         "%louder", "%chord"}
window = (ROOT.parents[2] / "settings/src/contract.rs").read_text()
for row in seen.values():
    for argv in row["set"]:
        for part in argv:
            if str(part).startswith("%"):
                assert part in known, f"{row['key']} uses unknown placeholder {part}"
                assert part in ("%s", "%n") or f'"{part}"' in window, \
                    f"the settings window cannot expand {part}"

# History, vocabulary and account: the other three tabs, each already ordered
# and named by the helper so the window only draws what arrives.
# Choosing a mode that lacks its models offers to download them, at their size.
processing = next(r for g in screen for r in g["rows"] if r["key"] == "processing")
lite = next(o for o in processing["options"] if o["value"] == "offline_lite")
assert lite["download"] == [["models", "select", "offline_lite", "--prepare"]], lite
assert lite["downloadLabel"] == "680 MB", lite
cloud = next(o for o in processing["options"] if o["value"] == "cloud")
assert cloud["download"] == [] and cloud["downloadLabel"] == "", cloud

# Each tone step carries what it does, for the note beside the scale.
tone = next(r for g in screen for r in g["rows"] if r["key"] == "tone")
assert set(tone["optionHelp"]) == {o["value"] for o in tone["options"]}, tone

dictation = s["history"][0]
# The footer counts every dictation, not only the ones the list carries.
assert s["historyTotal"] >= len(s["history"]), s["historyTotal"]
# The first page is 200, not the 50 history_list sends unasked, and nothing is
# left to ask for when it holds them all.
long = snapshot("--older-dictations", "59")
assert (len(long["history"]), long["historyTotal"]) == (60, 60), long["historyTotal"]
assert long["historyMore"] is False, long["historyMore"]
# Past the first page: more is offered, starting after the oldest it holds,
# and the pages after it reach the last dictation with none repeated.
deep = snapshot("--older-dictations", "449")
assert (len(deep["history"]), deep["historyTotal"], deep["historyMore"]) == (200, 450, True), deep["historyTotal"]
assert deep["historyCursor"] == str(deep["history"][-1]["timestamp"]), deep["historyCursor"]
seen = [str(row["timestamp"]) for row in deep["history"]]
cursor = deep["historyCursor"]
for _ in range(5):
  page = snapshot("--older-dictations", "449", helper=("--history-before", cursor))
  assert page["ok"] and page["historyTotal"] == 450, page
  assert all(int(row["timestamp"]) < int(cursor) for row in page["history"]), page["history"][:1]
  seen += [str(row["timestamp"]) for row in page["history"]]
  if not page["historyMore"]:
    break
  cursor = page["historyCursor"]
assert len(seen) == len(set(seen)) == 450, len(seen)
assert seen == sorted(seen, key=int, reverse=True)
by_offset = snapshot("--older-dictations", "449", helper=("--history-offset", "400"))
assert [str(r["timestamp"]) for r in by_offset["history"]] == seen[400:], by_offset["history"][:1]
assert by_offset["historyMore"] is False, by_offset
# A daemon released before paging answers every request with its newest 50:
# those are shown, the total still counts them all, and no next page is
# offered that would only bring the same 50 back. One released before the
# total is counted from general_get's count of the archive.
unpaged = snapshot("--older-dictations", "59", "--no-history-paging")
assert (len(unpaged["history"]), unpaged["historyTotal"]) == (50, 60), unpaged["historyTotal"]
assert unpaged["historyMore"] is False, unpaged
page = snapshot("--older-dictations", "59", "--no-history-paging",
                helper=("--history-before", unpaged["historyCursor"]))
assert page["historyMore"] is False, page
older = snapshot("--older-dictations", "59", "--no-history-total")
assert (len(older["history"]), older["historyTotal"]) == (50, 60), older["historyTotal"]
assert older["historyMore"] is False, older
from status import history_total
listed = {"items": [{}] * 50}
# An empty history is counted as empty, not as the list's length.
assert history_total({"items": [], "total": 0}, {"history": {"entries": 9}}) == 0
# A daemon with neither count is left with what it listed.
assert history_total(listed, {}) == 50
assert set(dictation) == {"text", "truncated", "words", "timestamp", "folder", "createdAt",
                          "duration", "model", "languageModel",
                          "device", "audio", "durationMs", "failed", "error",
                          "processing", "speed"}, dictation
# Playback needs to know whether there is a recording and how long it runs.
assert dictation["audio"] is True and dictation["durationMs"] == 4112, dictation
assert dictation["failed"] is False and dictation["error"] == "", dictation
# A failed dictation is listed, as a failure with its error, where a
# dictation that only heard nothing still is not.
failing = snapshot("--failed-dictation")
failure, completed = failing["history"][:2]
assert failure["failed"] is True and failure["text"] == "", failure
assert failure["error"] == "Cloud transcription failed: HTTP 502", failure
assert failure["duration"] == "45m 0s" and failure["words"] == 0, failure
assert failure["timestamp"] and failure["folder"], failure
assert completed["failed"] is False and completed["text"], completed
assert len(failing["history"]) == len(s["history"]) + 1, failing["history"]
assert failing["historyTotal"] == s["historyTotal"] + 2, failing["historyTotal"]
# `history delete` addresses a dictation by timestamp, so one must always arrive.
assert dictation["timestamp"], dictation
assert dictation["words"] == 8 and dictation["duration"] == "4.1s", dictation
# The voice model's time, and how many times faster than the recording.
assert (dictation["processing"], dictation["speed"]) == ("343ms", "12×"), dictation
assert (failure["processing"], failure["speed"]) == ("", ""), failure
from status import speed_label
assert [speed_label(4112, 2000), speed_label(4112, 0), speed_label(None, 5)] == ["2.1×", "", ""]
# A node name is not an identity.
assert dictation["device"] == "Fixture Microphone", dictation

# A pronunciation belongs to its word rather than standing beside it, which is
# how the terminal interface both lists and edits them.
kinds = [row["kind"] for row in s["vocabulary"]]
assert kinds == ["Word", "Word", "Replacement"], s["vocabulary"]
assert s["vocabulary"][0] == {"kind": "Word", "primary": "Omarchy",
                              "secondary": "Oh Machi, Omachi"}, s["vocabulary"]
assert s["vocabulary"][1]["secondary"] == "", s["vocabulary"]
assert s["vocabulary"][2] == {
    "kind": "Replacement", "primary": "bobbers", "secondary": "Babur's", "noTrailingPeriod": True,
}, s["vocabulary"]
from status import vocabulary_rows
assert vocabulary_rows({"config": {"replacements": [{"original": "legacy", "with": "Legacy"}]}}) == [
    {"kind": "Replacement", "primary": "legacy", "secondary": "Legacy", "noTrailingPeriod": False},
]

account = s["account"]
assert account["usedLabel"] == "66" and account["limitLabel"] == "10,000", account
assert account["remainingLabel"] == "9,934", account
assert account["plan"] == "Free" and account["licensed"] is False, account
# The gauge fills by the share used and says it in the terminal's words.
assert abs(account["usageFraction"] - 66 / 10000) < 1e-9, account
assert account["usageLabel"] == "66 / 10,000 words · 9,934 remaining", account
assert account["usageShortLabel"] == "66 / 10,000 · 9,934 left", account

last = s["last"]
assert last["words"] == 8 and last["audioSeconds"] == 4.1, last

idle = snapshot("--no-last", "--not-ready")
assert idle["last"] is None and idle["ready"] is False, idle

# No daemon at all is a state the panel renders, not an error it crashes on.
down = json.loads(subprocess.run([sys.executable, str(ROOT / "status.py")], capture_output=True,
                                 text=True, timeout=20,
                                 env=dict(os.environ, SUPERWHISPER_RUNTIME="/nonexistent")).stdout)
assert down["ok"] and down["running"] is False and down["error"], down
# Even with nothing running, the panel needs a unit to start and a wrapper to call.
assert down["cli"] and down["serviceUnit"], down

# A long transcript is a preview in the snapshot; copying it copies all of it,
# through stdin rather than one oversized argument.
import tempfile
assert s["last"]["truncated"] is False and dictation["truncated"] is False, (s["last"], dictation)
with tempfile.TemporaryDirectory() as scratch:
  scratch = Path(scratch)
  (scratch / "wl-copy").write_text("#!/bin/sh\ncat > \"$(dirname \"$0\")/copied\"\n")
  (scratch / "wl-copy").chmod(0o755)
  long_text = "word " * 40000
  (scratch / "meta.json").write_text(json.dumps({"result": long_text}))
  subprocess.run([sys.executable, str(ROOT / "status.py"), "--copy-entry", str(scratch)], check=True, timeout=20,
                 env=dict(os.environ, PATH=f"{scratch}:{os.environ['PATH']}"))
  assert (scratch / "copied").read_text() == long_text

# Search looks through all of history, not only the pages drawn, in the
# snapshot's own row shape; it counts every match and pages on through them.
found = snapshot("--older-dictations", "449", helper=("--history-search", "DICTATION 4"))
# "Older dictation 4", 40 to 49 and 400 to 448: the last are far past page one.
assert found["ok"] is True and found["matches"] == 60, found["matches"]
assert found["query"] == "DICTATION 4" and found["historyTotal"] == 450, found
assert len(found["history"]) == 60 and found["historyMore"] is False, len(found["history"])
assert found["history"][-1]["text"] == "Older dictation 448.", found["history"][-1]
assert set(found["history"][0]) == set(dictation), found["history"][0]
assert found["history"][0]["audio"] is False, found["history"][0]
rest = snapshot("--older-dictations", "449",
                helper=("--history-search", "dictation 4", "--history-before", str(found["history"][29]["timestamp"])))
# Older than the 30th match (418) is 419 on: a window pages on through matches.
assert [r["text"] for r in rest["history"]][:2] == ["Older dictation 419.", "Older dictation 420."], rest["history"][:2]
assert rest["matches"] == 30, rest["matches"]
none = snapshot(helper=("--history-search", "nothing like this"))
assert none["matches"] == 0 and none["history"] == [], none
# A search for text that looks like a flag is still a search, not a page.
flaglike = snapshot(helper=("--history-search", "--history-before"))
assert flaglike["query"] == "--history-before" and flaglike["matches"] == 0, flaglike
from status import arguments, first_match, preview
assert arguments(["status.py", "--history-search", "--history-before", "--history-before", "7"]) \
  == {"--history-search": "--history-before", "--history-before": "7"}
# A match past the preview is carried with the text around it, so it can be
# read and marked; one inside the preview leaves the preview as it was.
late = "word " * 2000 + "the needle here " + "tail " * 100
shown = preview(late, "NEEDLE")
assert shown.startswith("…") and "needle" in shown and len(shown) <= 4000, shown[:40]
assert preview(late, "word") == late[:4000] and preview(late) == late[:4000]
assert preview("short needle", "needle") == "short needle"
# Lowering "İ" makes two characters of one; the index is still into the text.
assert first_match("İx is", "I") == 0 and first_match("İx is", "s") == 4
assert first_match("Grüße aus München", "MÜNCHEN") == 10

# Usage stats for the Account tab: shaped for drawing, S1-Voice shown as S1,
# a year of weekly columns ending with this week, and hidden with no history.
stats = s["stats"]
assert [f["unit"] for f in stats["figures"]][:3] == ["words", "dictations", "spoken"], stats["figures"]
assert stats["figures"][0]["value"] == "12,035" and stats["figures"][2]["value"] == "1h 42m", stats["figures"]
assert {"value": "15", "unit": "day streak", "note": ""} in stats["figures"], stats["figures"]
assert len(stats["dayWords"]) == len(stats["grid"])
assert isinstance(stats["start"], str) and len(stats["start"]) == 10
assert all((level == -1 and words == -1) or (level == 0 and words == 0)
           or (level > 0 and words > 0)
           for level, words in zip(stats["grid"], stats["dayWords"]))
# Each of the fixture's fifteen days carries its own word count, today last.
today = max(i for i, words in enumerate(stats["dayWords"]) if words != -1)
assert [stats["dayWords"][today - n] for n in range(15)] == \
  [9, 27, 231, 1308, 3078, 836, 840, 265, 913, 1744, 999, 304, 21, 1299, 161], stats["dayWords"][today - 15:today + 1]
assert len(stats["grid"]) == 52 * 7 and len(stats["months"]) == 52 and max(stats["grid"]) == 4, stats["grid"][-14:]
assert stats["figures"][-1]["unit"].startswith("Since ") and stats["saved"] == "3 hours" and stats["typing"] == "5h 0m" and stats["busiest"] in ("21:00", "9 PM"), stats
assert [m["name"] for m in stats["modes"]] == ["Cloud", "Offline", "Offline Lite"], stats["modes"]
assert stats["modeSummary"] == "", stats["modeSummary"]
from status import usage_stats
# With one mode there is nothing to compare, so the window says it instead.
alone = usage_stats({"enabled": True, "dictations": 3, "words": 30, "spokenMs": 9000, "today": "2026-10-12",
                     "days": [{"date": "2026-10-12", "words": 30}], "modes": [{"name": "Offline", "dictations": 3}]})
assert alone["modes"] == [] and alone["modeSummary"] == "All on Offline", alone
assert (alone["figures"][-1]["unit"], alone["saved"]) == ("Since Oct 12", "1 minute"), alone
# When a new month begins mid-week before today, the final week names that month.
midweek_month = usage_stats({"enabled": True, "dictations": 1, "words": 10, "spokenMs": 3000, "today": "2026-12-06",
                             "days": [{"date": "2026-12-06", "words": 10}]})
assert midweek_month["months"][-1] == "Dec", midweek_month["months"][-4:]
# Hours as the clock reads them: the Omarchy bar's clock as set, else the locale.
from status import _account_stats, hour_label
twelve_hour_clock = _account_stats().twelve_hour_clock
import tempfile
assert (hour_label(21, True), hour_label(0, True), hour_label(12, True), hour_label(9, False)) == ("9 PM", "12 AM", "12 PM", "09:00")
assert usage_stats({"enabled": True, "dictations": 1, "words": 3, "today": "2026-10-12", "hours": [0] * 21 + [1, 0, 0]}, twelve=True)["busiest"] == "9 PM"
assert usage_stats({"enabled": True, "dictations": 1, "words": 3, "today": "2026-10-12"}, twelve=True)["hourLabels"] == ["12 AM", "6 AM", "12 PM", "6 PM"]
assert usage_stats({"enabled": True, "dictations": 1, "words": 3, "today": "2026-10-12"}, twelve=False)["hourLabels"] == ["00", "06", "12", "18"]
with tempfile.TemporaryDirectory() as config:
  previous = os.environ.get("XDG_CONFIG_HOME")
  os.environ["XDG_CONFIG_HOME"] = config
  os.makedirs(f"{config}/omarchy")
  for format, twelve in (("dddd h:mm AP", True), ("HH:mm", False), ("d MMMM 'W'ww yyyy", False), ("h:mm ap", True)):
    with open(f"{config}/omarchy/shell.json", "w") as f:
      json.dump({"bar": {"right": [{"id": "omarchy.clock", "format": format}]}}, f)
    assert twelve_hour_clock() is twelve, format
  if previous is None:
    del os.environ["XDG_CONFIG_HOME"]
  else:
    os.environ["XDG_CONFIG_HOME"] = previous
assert usage_stats({"enabled": False}) is None and usage_stats({"enabled": True, "dictations": 0}) is None
assert usage_stats({}) is None

# A row the desktop did not register gives the daemon's reason, not a bare "not registered".
from status import shortcut_display, shortcut_row, with_double_tap
# Toggle can be a double tap of push to talk, named with its key, offered
# before Disabled; set, the row says so rather than the stored word.
row = with_double_tap({"value": "DoubleTap", "display": "Ctrl+Super+X · DoubleTap",
                       "options": [{"value": "DoubleTap", "label": "DoubleTap"}, {"value": "Alt+Space", "label": "Alt+Space"},
                                   {"value": "", "label": "Disabled"}, {"value": "__custom__", "label": "Record"}]},
                      {"hold": "RightAlt"})
assert [o["label"] for o in row["options"]] == ["Alt+Space", "Double-tap RightAlt", "Disabled", "Record"], row
assert row["display"] == "Double-tap RightAlt", row
assert "DoubleTap" not in [o["value"] for o in with_double_tap(dict(row, value="Alt+Space"), {"hold": ""})["options"]]
assert shortcut_display("Ctrl+Alt+H", {"toggle": "x"}, "hold", {"hold": "desktop_unavailable"}) == (
    "Ctrl+Alt+H \u00b7 desktop_unavailable", False)
assert shortcut_display("F9", {}, "cancel") == ("F9 \u00b7 not registered", False)
assert shortcut_display("F9", None, "cancel") == ("F9", True)

# Disabled and shared holds are distinct even though neither has its own desktop binding.
for hold, display in (("", "Disabled"), ("F9", "F9 \u00b7 same as toggle")):
    row = shortcut_row("hold", "Push to talk", {"hold": hold, "toggle": "F9"}, "", {"toggle": "F9"})
    assert (row["display"], row["bound"]) == (display, True), row

# Help lists every additional Omarchy binding.
one = shortcut_row("toggle", "Toggle", {"toggle": "F9"}, "", None, {"toggle": ["Super+Ctrl+X"]})
two = shortcut_row("toggle", "Toggle", {"toggle": "F9"}, "", None, {"toggle": ["Super+Ctrl+X", "XF86Launch5"]})
assert "Omarchy also binds Super+Ctrl+X." in one["help"], one["help"]
assert "Omarchy also binds Super+Ctrl+X and XF86Launch5." in two["help"], two["help"]

# A daemon's device error closes as a sentence, once.
from status import sentence
assert sentence("pactl timed out") == "pactl timed out."
assert sentence("No microphone!") == "No microphone!"
assert sentence("Plug one in.") == "Plug one in."

def assert_pseudo(text):
  assert text.startswith("[!! ") and text.endswith(" !!]"), text


def localize_contract(flags, desktop=HYPRLAND):
  with fixture_runtime(*flags) as runtime:
    english = read_snapshot(runtime, desktop)
    pseudo = read_snapshot(runtime, desktop, env={"SW_LANG": "pseudo"})
  assert pseudo["locale"] == {"code": "pseudo", "direction": "ltr"}, pseudo["locale"]
  for field in ("processing", "language", "tone", "microphone", "historyCursor", "vocabulary"):
    assert english[field] == pseudo[field], field
  for field in ("processingOptions", "languages", "tones", "microphones"):
    assert [o["value"] for o in english[field]] == [o["value"] for o in pseudo[field]], field
  assert_pseudo(pseudo["languageLabel"])
  for original, localized in zip(english["configuration"], pseudo["configuration"], strict=True):
    assert original["id"] == localized["id"]
    assert_pseudo(localized["group"])
    for before, after in zip(original["rows"], localized["rows"], strict=True):
      for field in ("key", "kind", "control", "value", "set", "requires", "also", "bound", "managed", "chords"):
        assert before.get(field) == after.get(field), (field, before, after)
      for field in ("label", "help", "info", "installedLabel", "rowHelp"):
        if field in before:
          assert_pseudo(after[field])
      # Chords and device names come from the system; everything around them is localized.
      if before["display"] != " · ".join(before.get("chords", [])) and not (
              before["key"] == "microphone" and before["value"]):
        assert_pseudo(after["display"])
      for old, new in zip(before["options"], after["options"], strict=True):
        assert old["value"] == new["value"], new
        if old["label"] == old["value"] or (before["key"] == "microphone" and old["value"]):
          assert old["label"] == new["label"], new
        else:
          assert_pseudo(new["label"])
      if "optionHelp" in before:
        assert before["optionHelp"].keys() == after["optionHelp"].keys()
        for help_text in after["optionHelp"].values():
          assert_pseudo(help_text)
  for before, after in zip(english["history"], pseudo["history"], strict=True):
    for field in ("text", "timestamp", "createdAt", "durationMs", "words", "model", "languageModel"):
      assert before[field] == after[field], (field, before, after)
    for field in ("duration", "processing", "speed"):
      if before[field]:
        assert_pseudo(after[field])
  for field in ("plan", "usageLabel", "usageShortLabel"):
    assert_pseudo(pseudo["account"][field])
  for field in ("start", "grid", "dayWords", "hours"):
    assert english["stats"][field] == pseudo["stats"][field], field
  for before, after in zip(english["stats"]["modes"], pseudo["stats"]["modes"], strict=True):
    assert before["dictations"] == after["dictations"], (before, after)
    assert_pseudo(after["name"])
  for month in filter(None, pseudo["stats"]["months"]):
    assert_pseudo(month)


localize_contract(("--pods", "disconnected", "--desktop-shortcuts", "refused"), KDE)
localize_contract(("--omarchy-shortcuts", "empty", "--pods", "connected"))
localize_contract(("--pods", "absent", "--airpods-noise", "anc"))
localize_contract(("--processing", "cloud"))
localize_contract(("--processing", "cloud", "--usage-exhausted"))

language_catalog = ROOT.parent.parent / "languages.json"
daemon_languages = json.loads(language_catalog.read_text(encoding="utf-8"))
expected_languages = [
    {"value": row["id"], "label": row["name"]} for row in daemon_languages
]
with fixture_runtime("--processing", "cloud", "--language-catalog", str(language_catalog)) as runtime:
  for helper in ((), ("--panel",)):
    english = read_snapshot(runtime, HYPRLAND, helper, env={"SW_LANG": "en"})
    pseudo = read_snapshot(runtime, HYPRLAND, helper, env={"SW_LANG": "pseudo"})
    assert english["languages"] == expected_languages
    assert pseudo["languages"] == [
        {"value": row["value"], "label": panel.i18n.pseudo(row["label"])} for row in expected_languages
    ]
    selected = next(row["label"] for row in expected_languages if row["value"] == english["language"])
    assert english["languageLabel"] == selected
    assert pseudo["language"] == english["language"]
    assert pseudo["languageLabel"] == panel.i18n.pseudo(selected)

with patch.dict(os.environ, SW_LANG="pseudo"):
  assert_pseudo(panel.offline_notice("Switched to Offline Lite"))
  assert panel.offline_notice(None) is None

pseudo_bar = snapshot(helper=("--panel",), env={"SW_LANG": "pseudo"})
assert list(pseudo_bar) == list(BAR)
assert pseudo_bar["locale"] == {"code": "pseudo", "direction": "ltr"}
assert pseudo_bar["processing"] == s["processing"]
assert_pseudo(pseudo_bar["languageLabel"])
i18n_probe = """\
import sys
path = sys.argv[1]
namespace = {'__file__': path, '__name__': 'i18n_probe'}
with open(path, 'rb') as source:
    exec(compile(source.read(), path, 'exec'), namespace)
assert namespace['translate'](namespace['language'](), 'common.notRunning') == 'Superwhisper is not running'
assert not (loaded := {'dataclasses', 'logging', 'threading'} & set(sys.modules)), loaded
"""
subprocess.run([sys.executable, "-I", "-S", "-c", i18n_probe, str(ROOT / "i18n.py")], check=True)

# Python 3.12's importlib.util already imports threading. Measure the modules the helper adds.
bar_probe = """\
import builtins, sys, importlib.util as u
before = set(sys.modules)
original_import = builtins.__import__
def check_import(name, globals=None, *args, **kwargs):
    # The stdlib JSON and socket modules have their own transitive dependencies.
    if globals and globals.get('__name__') in ('helper', 'sw_status_i18n'):
        assert name.split('.')[0] not in {'enum', 're', 'pathlib'}, name
    return original_import(name, globals, *args, **kwargs)
builtins.__import__ = check_import
spec = u.spec_from_file_location('helper', sys.argv[1])
helper = u.module_from_spec(spec)
spec.loader.exec_module(helper)
helper.run(['status.py', '--panel'])
assert helper.i18n._LOCALES is None
assert not (added := {'dataclasses', 'logging', 'threading'} & (set(sys.modules) - before)), added
"""

with tempfile.TemporaryDirectory() as absent:
  for flags in ([], ["--panel"]):
    idle = json.loads(subprocess.check_output(
        [sys.executable, str(ROOT / "status.py"), *flags], text=True,
        env=dict(os.environ, SW_LANG="pseudo", SUPERWHISPER_RUNTIME=absent)))
    assert idle["locale"] == pseudo_bar["locale"] and idle["running"] is False
    assert_pseudo(idle["error"])
  # The bar's own command: a refresh, with or without the daemon, must not pay for modules it only needs to warn.
  bar_command = [sys.executable, "-I", "-S", "-c", bar_probe, str(ROOT / "status.py")]
  with fixture_runtime() as live:
    for runtime, running in ((absent, False), (live, True)):
      bar = subprocess.run(bar_command, capture_output=True, text=True,
                           env=dict(os.environ, **HYPRLAND, SW_LANG="en", SUPERWHISPER_RUNTIME=runtime))
      assert bar.returncode == 0 and not bar.stderr, (runtime, bar.stderr)
      assert json.loads(bar.stdout)["running"] is running, (runtime, bar.stdout)

# A serving helper keeps one catalog for each response and revalidates it on the next request.
with tempfile.TemporaryDirectory() as temp:
  # The app's layout: the snapshot contract is the application's, two levels above the plugin.
  plugin = Path(temp) / "assets/omarchy-plugin/superwhisper-panel"
  plugin.mkdir(parents=True)
  for name in ("status.py", "status_serve.py", "i18n.py", "account_stats.py"):
    (plugin / name).write_bytes((ROOT / name).read_bytes())
  contract = ROOT.parent.parent / "snapshot-contract.json"
  (plugin.parent.parent / contract.name).write_bytes(contract.read_bytes())
  (plugin / "i18n").mkdir()
  catalog = plugin / "i18n/en.json"
  def write_catalog(label):
    catalog.write_text(json.dumps({
        "stats.typingNote": label, "lang.el": label,
        "time.short.decimalSeconds": "{count} " + label,
        "history.speed": "{factor} " + label,
    }), encoding="utf-8")

  write_catalog("first")
  with fixture_runtime() as runtime, subprocess.Popen(
      [sys.executable, "-I", str(plugin / "status.py"), "--serve"],
      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
      env=dict(os.environ, SW_LANG="en", SUPERWHISPER_RUNTIME=runtime)) as helper:
    def request(flags):
      helper.stdin.write(json.dumps(flags) + "\n")
      helper.stdin.flush()
      return json.loads(helper.stdout.readline())

    def check_labels(label):
      answer = request([])
      assert answer["stats"]["typingNote"] == label
      assert answer["history"][0]["duration"] == f"4.1 {label}", answer["history"][0]
      assert answer["history"][0]["speed"] == f"12 {label}", answer["history"][0]

    check_labels("first")
    check_labels("first")
    stamp = catalog.stat()
    write_catalog("newer")
    assert catalog.stat().st_size == stamp.st_size
    os.utime(catalog, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))
    check_labels("newer")
    assert request(["--panel"])["languageLabel"] == "newer"
    helper.stdin.close()
    assert helper.wait(timeout=5) == 0

# Two polls through the persistent helper render the same History labels as a one-shot snapshot.
with fixture_runtime() as runtime:
  for code in ("en", "de", "th", "zh-CN", "pseudo"):
    env = dict(os.environ, **HYPRLAND, SW_LANG=code, SUPERWHISPER_RUNTIME=runtime)
    expected = read_snapshot(runtime, HYPRLAND, env={"SW_LANG": code})
    with subprocess.Popen([sys.executable, "-I", str(ROOT / "status.py"), "--serve"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as helper:
      output, _ = helper.communicate("[]\n[]\n", timeout=10)
      assert helper.returncode == 0, code
    rows = [json.loads(line) for line in output.splitlines()]
    assert [row["locale"]["code"] for row in rows] == [code, code]
    assert [row["history"] for row in rows] == [expected["history"]] * 2, code

# A warm label skips formatting, including when a poll binds a fresh session
# around the same catalog. A different English fallback must reformat it.
entries = {}
english = {"time.short.decimalSeconds": "{count} rendered", "history.speed": "speed {factor}"}
with patch.object(panel, "_session", panel.i18n._Session("de", entries, english)), \
     patch.object(panel, "t", wraps=panel.t) as translate:
  assert panel.duration_label(1500) == "1,5 rendered"
  assert panel.speed_label(3000, 1000) == "speed 3,0"
  panel._session = panel.i18n._Session("de", entries, english)
  assert panel.duration_label(1500) == "1,5 rendered"
  assert panel.speed_label(3000, 1000) == "speed 3,0"
  assert translate.call_count == 2
  changed = {"time.short.decimalSeconds": "{count} revised", "history.speed": "rebuilt {factor}"}
  panel._session = panel.i18n._Session("de", entries, changed)
  assert panel.duration_label(1500) == "1,5 revised"
  assert panel.speed_label(3000, 1000) == "rebuilt 3,0"
  assert translate.call_count == 4
  assert panel.duration_label([]) == panel.speed_label(3000, {}) == ""

  # A full cache still serves hits. The next distinct duration evicts old labels.
  for duration in range(3001, 5048):
    panel.duration_label(duration)
  translate.reset_mock()
  assert panel.duration_label(1500) == "1,5 revised"
  assert translate.call_count == 0
  panel.duration_label(5048)
  assert panel.duration_label(1500) == "1,5 revised"
  assert translate.call_count == 2

# The serving helper reuses rendered stats only while every input of the render stays the same.
account, renders = panel._account_stats(), []
real_usage_stats, real_tz = account.usage_stats, os.environ.get("TZ")
account.usage_stats = lambda stats, twelve, **_: renders.append(twelve) or len(renders)
try:
  os.environ["TZ"] = "Etc/GMT+12"  # `since` 0 falls on 1969-12-31 here and on 1970-01-01 at UTC+14.
  time.tzset()
  english = panel._session = panel.i18n.bind("en")
  stats_cache, base = [], {"enabled": True, "dictations": 1, "since": 0, "today": "2026-12-07"}
  def render(stats=base, twelve=False):
    return panel.usage_stats(stats, twelve, cached=stats_cache)
  assert [render(), render(dict(reversed(list(base.items()))))] == [1, 1], renders
  assert render({**base, "dictations": 2}) == 2 and render({**base, "dictations": 2}, True) == 3
  os.environ["TZ"] = "Etc/GMT-14"
  time.tzset()
  assert render({**base, "dictations": 2}, True) == 4
  # A new code, catalog revision or English fallback catalog each renders again.
  revised = dict(english.entries)
  for answer, session in enumerate((panel.i18n._Session("de", english.entries, english.english),
                                    panel.i18n._Session("de", revised, english.english),
                                    panel.i18n._Session("de", revised, {})), start=5):
    panel._session = session
    assert render({**base, "dictations": 2}, True) == answer, (answer, renders)
finally:
  account.usage_stats, panel._session = real_usage_stats, None
  if real_tz is None:
    os.environ.pop("TZ", None)
  else:
    os.environ["TZ"] = real_tz
  time.tzset()

# Shipped LTR locales use their own duration templates and number formats; unshipped RTL (fa) keeps its number format with English fallback.
for code, group, duration in (
    ("de", "1.234", "1,5\xa0s"),
    ("fr", "1\u202f234", "1,5\xa0s"),
    ("es-MX", "1,234", "1.5 s"),
    ("pl", "1234", "1,5 s"),
    ("fa", "۱٬۲۳۴", "۱٫۵s"),
    ("bn", "১,২৩৪", "১.৫ সে"),
):
  with patch.object(panel, "language", return_value=code):
    assert panel.grouped(1234) == group
    assert panel.duration_label(1500) == duration

# A missing active translation uses the label supplied by the daemon.
with patch.object(panel, "language", return_value="de"), tempfile.TemporaryDirectory() as temp:
  catalogs = Path(temp)
  (catalogs / "en.json").write_text('{"lang.en": "Catalog English", "lang.fr": "Catalog French"}')
  (catalogs / "de.json").write_text('{"lang.fr": "Französisch"}', encoding="utf-8")
  with patch.object(panel.i18n, "CATALOGS", catalogs):
    assert panel.language_label("en", "Daemon English") == "Daemon English"
    assert panel.language_label("fr", "Daemon French") == "Französisch"

# A newer daemon can advertise ids this catalog has never seen.
with patch.dict(os.environ, SW_LANG="pseudo"):
  unknown = [{"value": "future", "label": "Future option"}]
  assert panel.named(unknown, panel.language_label) == unknown
  assert panel.named(unknown, panel.tone_label) == unknown
  pods = {"pods": {"running": True, "connected": False},
          "airpodsNoise": {"options": unknown, "help": "Future help"}}
  future = panel.airpods_rows(pods, {panel.AIRPODS_NOISE: "future"})[0]
  assert future["display"] == "Future option" and future["help"] == "Future help"

# A --serve helper asked with --changed waits for the socket only while none
# exists: a socket that is there but does not answer yet (a daemon between bind
# and accept, or one waiting for a fixed preferences.json) creates no event, so
# Settings is told to ask again on its timer.
import socket, threading
with tempfile.TemporaryDirectory() as temp:
  runtime = Path(temp)
  env = dict(os.environ, **HYPRLAND, SW_LANG="en", SUPERWHISPER_RUNTIME=str(runtime))
  with subprocess.Popen([sys.executable, "-I", str(ROOT / "status.py"), "--serve"],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as helper:
    def changed():
      helper.stdin.write('["--changed"]\n')
      helper.stdin.flush()
      while "push" in (answer := json.loads(helper.stdout.readline())):
        pass
      return answer

    absent = changed()
    assert absent["running"] is False and absent["followed"] is True, absent
    with socket.socket(socket.AF_UNIX) as listener:
      listener.bind(str(runtime / "control.sock"))
      listener.listen(4)

      def hang_up():
        # Each connection is closed unanswered, as a daemon not serving yet leaves it.
        while True:
          try:
            client, _ = listener.accept()
          except OSError:
            return
          client.close()

      threading.Thread(target=hang_up, daemon=True).start()
      silent = changed()
      assert silent["running"] is False and silent["followed"] is False, silent
      assert changed()["followed"] is False, "a socket that does not answer stopped the timer"
      listener.shutdown(socket.SHUT_RDWR)
    helper.stdin.close()
    assert helper.wait(timeout=5) == 0

# A path found without settings_snapshot is asked for it again once a new
# subscription is made, unless this same request found it so.
import importlib.util
spec = importlib.util.spec_from_file_location("sw_status_serve_contract", ROOT / "status_serve.py")
serve_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(serve_module)
with tempfile.TemporaryDirectory() as temp:
  path = str(Path(temp) / "control.sock")
  with socket.socket(socket.AF_UNIX) as listener:
    listener.bind(path)
    listener.listen(4)
    serving = serve_module.Serving(lambda: [(path, "superwhisper", "superwhisper.service")])
    serving.path = path
    serving.legacy.add(path)
    serving.marked = path
    serving.follow(path)
    assert serving.pushes is not None and path in serving.legacy, "an older daemon was counted as pushing every change"
    assert serving.followed(True) is False
    serving.pushes.close()
    serving.pushes, serving.marked = None, None
    serving.follow(path)
    assert serving.pushes is not None and path not in serving.legacy, "one error reply kept Settings polling"
    assert serving.followed(True) is True
    serving.pushes.close()

print(json.dumps({"contract": True, "no_application_imports": True, "runs_without_install": True}))
