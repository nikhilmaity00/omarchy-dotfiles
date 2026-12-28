#!/usr/bin/env python3
"""A stand-in for the Superwhisper daemon, so the panel can be worked on without it.

Serves the control-socket commands the panel reads, in the shape documented in
PROTOCOL.md, and remembers the changes the CLI sends, so the settings window can
be clicked through and show what it set. Nothing here is Superwhisper: it is a
fixture, and it exists so a contributor with no install (and no licence) can
still run and change the panel. It accepts what the real daemon would; it does
not validate the way the real daemon does.

    python3 tools/fake-daemon.py &                 # prints the runtime directory
    SUPERWHISPER_RUNTIME=<dir> python3 status.py   # one snapshot, as the panel reads it

Pass --phase recording, --idle, --no-last or --offline to pose a different state.

Vocabulary is the exception: the CLI edits the vocabulary file under
~/.config/superwhisper itself and only asks the daemon to reload, so a `vocab`
command run against this fixture still changes the real list.
"""
import re
import argparse, json, os, socket, socketserver, sys, tempfile, threading, time
from pathlib import Path

AIRPODS_NOISE = "airpodsNoiseWhileDictating"
airpods_copy = json.loads((Path(__file__).resolve().parents[4] / "src/pods_anc/airpods_mode.json").read_text())
airpods_options = {option["value"]: option for option in airpods_copy["options"]}

cloud_dir = Path(__file__).resolve().parents[4] / "src/cloud"
realtime_options = json.loads((cloud_dir / "realtime_options.json").read_text())
offline_routes = json.loads((cloud_dir / "offline_routes.json").read_text())
writing_options = json.loads((cloud_dir.parent / "writing_style/options.json").read_text())

english = json.loads((Path(__file__).resolve().parents[1] / "i18n/en.json").read_text())

parser = argparse.ArgumentParser()
parser.add_argument("--runtime", help="directory to hold control.sock (default: a temp dir)")
parser.add_argument("--phase", default="", help="idle, recording, transcribing, …")
parser.add_argument("--processing", default="offline", choices=["offline", "offline_lite", "cloud"])
parser.add_argument("--legacy-pair", action="store_true",
                    help="with an offline mode: its voice paired with S1-Language, as an older release could save")
parser.add_argument("--language-catalog", type=Path, help="cloud language rows for picker contract tests")
parser.add_argument("--language", help="initial dictation language")
parser.add_argument("--writing-style", choices=[row["value"] for row in writing_options["writingStyles"]])
parser.add_argument("--custom-instructions", default="", help="the saved instructions of the Custom style")
parser.add_argument("--no-writing-options", action="store_true",
                    help="answer general_get as a daemon released before writing styles and polish")
parser.add_argument("--no-instructions-preview", action="store_true",
                    help="answer general_get as a daemon that sends no customInstructionsPreview")
parser.add_argument("--licensed", action="store_true")
parser.add_argument("--reject-license-activation", action="store_true")
parser.add_argument("--usage-exhausted", action="store_true")
parser.add_argument("--desktop-locale", default="en_US.UTF-8")
parser.add_argument("--realtime", action="store_true", help="start with Realtime on")
parser.add_argument("--realtime-inline", action=argparse.BooleanOptionalAction, default=True)
parser.add_argument("--offline-switch", choices=["Offline", "Offline Lite"])
parser.add_argument("--no-stats", action="store_true", help="no recorded usage figures")
parser.add_argument("--no-last", action="store_true", help="no previous dictation to show")
parser.add_argument("--not-ready", action="store_true", help="daemon up, models not loaded")
parser.add_argument("--models-missing", action="store_true",
                    help="the selected offline mode still needs its models")
parser.add_argument("--downloading", action="store_true",
                    help="the selected mode's missing model is a quarter downloaded")
parser.add_argument("--download-state", choices=["downloading", "waiting", "verifying", "extracting"],
                    help="show the selected mode's missing model at this stage")
parser.add_argument("--older-dictations", type=int, default=0, metavar="N",
                    help="N more dictations behind the last, past the 50 history_list returns")
parser.add_argument("--no-history-total", action="store_true",
                    help="answer history_list as a daemon released before it sent a total")
parser.add_argument("--no-history-paging", action="store_true",
                    help="answer history_list with the newest 50 whatever page is asked for, "
                         "as a daemon released before offset, limit and before")
parser.add_argument("--vocabulary-terms", type=int, default=0, metavar="N",
                    help="N more words in the vocabulary, for a long list")
parser.add_argument("--failed-dictation", action="store_true",
                    help="the newest dictation failed: no text, its error and its audio kept")
parser.add_argument("--desktop-shortcuts", choices=["held", "paused", "refused"],
                    help="answer shortcuts_get as the daemon does where the desktop registers the "
                         "shortcuts (GNOME, KDE): held, held with the recorder's pause on, or "
                         "push to talk refused with the desktop's reason")
parser.add_argument("--omarchy-shortcuts", choices=["bridge", "unmanaged", "managed", "empty"],
                    help="report Omarchy's system shortcuts, optionally without the Lua bridge or any keys")
parser.add_argument("--pods", choices=["absent", "disconnected", "connected", "legacy"],
                    default="absent")
parser.add_argument("--airpods-noise", choices=airpods_options, default="keep")
args = parser.parse_args()

OFFLINE_LANGUAGES = [
  ("auto", "Automatic"), ("en", "English"), ("en-GB", "English (British)"),
  ("fr", "French"), ("de", "German"), ("el", "Greek"), ("ru", "Russian"),
]
LANGUAGES = {
  # The real cloud catalogue is 103 entries; this is long enough to exercise the
  # same branch, which is the one that gets a picker rather than stepping.
  "cloud": [("auto", "Automatic"), ("en", "English"), ("en-GB", "English (British)"),
            ("fr", "French"), ("de", "German"), ("el", "Greek"), ("ja", "Japanese"),
            ("es", "Spanish"), ("it", "Italian"), ("pt", "Portuguese"),
            ("nl", "Dutch"), ("pl", "Polish"), ("ru", "Russian"),
            ("zh", "Chinese"), ("ko", "Korean"), ("ar", "Arabic"), ("hi", "Hindi")],
  "offline": OFFLINE_LANGUAGES,
  "offline_lite": OFFLINE_LANGUAGES,
}
if args.language_catalog:
  rows_from_catalog = json.loads(args.language_catalog.read_text(encoding="utf-8"))
  LANGUAGES["cloud"] = [(row["id"], row["name"]) for row in rows_from_catalog]

TONES = [("casual", "Casual"), ("semi-casual", "Semi-casual"), ("balanced", "Balanced"),
         ("semi-formal", "Semi-formal"), ("formal", "Formal")]
MODES = [("cloud", "Cloud"), ("offline", "Offline"), ("offline_lite", "Offline Lite")]


def rows(pairs):
  return [{"value": value, "label": label} for value, label in pairs]


def merge(into, change):
  """Fold a partial config into the stored one, as general_change does."""
  for key, value in change.items():
    if isinstance(value, dict) and isinstance(into.get(key), dict):
      merge(into[key], value)
    else:
      into[key] = value


LAST = None if args.no_last else {
  "text": "This is what the last dictation looked like.",
  "createdAt": time.time() - 90,
  "audio_seconds": 4.1,
  "release_to_text_ms": 396,
  "voiceModelID": "cohere-transcribe-2-2b-q4",
  "languageModelID": "local",
  "language": "en",
  "delivery": "paste",
}

# Everything a change can touch. Each reply reads from here, so a change shows
# on the next poll the way it would against the real daemon.
lock = threading.Lock()
revision = 1
state = {
  "processing": args.processing,
  "downloadState": args.download_state or ("downloading" if args.downloading else None),
  "general": {"language": args.language or ("en" if args.processing == "cloud" else "el"),
              "tone": "semi-formal", "realtimeOutput": args.realtime,
              "rewriteLevel": writing_options["rewriteLevels"][0]["value"],
              "launchAtLogin": True, "errorLoggingEnabled": True,
              "recordingPreservationPeriod": 1209600,
              "linux": {"historyEnabled": True, "saveRecordingAudio": False,
                        "realtimeInline": args.realtime_inline,
                        "writingStyle": args.writing_style or writing_options["writingStyles"][0]["value"],
                        "customInstructions": args.custom_instructions}},
  "audio": {"useDefaultInputDevice": False, "audioInputDeviceId": "alsa_input.usb-Fixture",
            "defaultPlaybackBehavior": "duck", "enableSoundEffects": True,
            "soundEffectVolume": 0.4, "showRecordingIndicator": True,
            "recordingIndicatorStyle": "edgeGlow", "enableSilenceRemoval": True,
            "favoriteDevices": [], "ignoredDevices": [], AIRPODS_NOISE: args.airpods_noise},
  "gain": {},
  "shortcuts": {"hold": "RightAlt", "toggle": "Alt+Space", "cancel": "Escape", "paste_last": ""},
  "autoVocabulary": True,
  "vocabulary": {
    "terms": ["Omarchy", "Superwhisper"],
    "pronunciations": [{"word": "Omarchy", "sounds_like": "Oh Machi"},
                       {"word": "Omarchy", "sounds_like": "Omachi"}],
    "replacements": [{"original": "bobbers", "with": "Babur's", "noTrailingPeriod": True}],
  },
  "history": [] if args.no_last else [{
    "timestamp": int(time.time()) - 90,
    # Kept with its recording; the older fixture dictations were not.
    "audioPath": "/nonexistent/Output.ogg",
    "metadata": {
      "result": "This is what the last dictation looked like.",
      "duration": 4112, "processingTime": 343, "modelName": "S1-Voice", "languageModelName": "S1 Mini",
      "recordingDevice": "alsa_input.usb-Fixture_Microphone.analog-stereo",
      "linux": {"createdAt": time.time() - 90, "delivery": "paste_sent"},
    },
  }],
  "license": {"state": "pro" if args.licensed else "unlicensed",
              "linked": args.licensed, "lastError": None,
              "userEmail": "sam@example.com" if args.licensed else ""},
}
if args.failed_dictation:
  # As history.rs archives a failure: empty result (as the macOS app stores
  # one), the error in meta.linux, and the recording kept.
  state["history"].insert(0, {
    "timestamp": int(time.time()) - 30,
    "audioPath": "/tmp/superwhisper-fixture/Output.ogg",
    "metadata": {
      "result": "", "rawResult": "", "duration": 2700000, "modelName": "S1-Voice",
      "recordingDevice": "alsa_input.usb-Fixture_Microphone.analog-stereo",
      "linux": {"createdAt": time.time() - 30, "error": "Cloud transcription failed: HTTP 502"},
    },
  })
  # A dictation that heard nothing, as older archives may hold: not listed.
  state["history"].insert(1, {
    "timestamp": int(time.time()) - 60,
    "metadata": {"result": "", "duration": 900, "linux": {"createdAt": time.time() - 60}},
  })
# A fixed date, not the clock: each fixture daemon is a fresh process, and a
# pager that resumes "before" one daemon's oldest timestamp must find the same
# rows in the next one even when a second ticks over between them.
OLDER = 1_790_000_000
state["vocabulary"]["terms"] += [f"Term {n}" for n in range(args.vocabulary_terms)]
state["history"] += [{
  "timestamp": OLDER - n,
  "metadata": {"result": f"Older dictation {n}.", "duration": 1000,
               "linux": {"createdAt": OLDER - n}},
} for n in range(args.older_dictations)]


def language_label():
  code = state["general"].get("language")
  return dict(LANGUAGES["cloud"]).get(code, code)


def realtime_supported():
  language = state["general"].get("language")
  if not isinstance(language, str):
    return False
  processing = state["processing"]
  if processing == "cloud":
    base = language.split("-", 1)[0]
    return base.isascii() and base.lower() in realtime_options["languages"]
  language = offline_routes["regionalAliases"].get(language, language)
  key = "offlineLanguages" if processing == "offline" else "offlineLiteLanguages"
  return language in realtime_options[key]


OFFLINE_VOICES = offline_routes["voices"]
PREFERRED_VOICES = {candidates[0] for group in offline_routes["languages"]
                    for candidates in group["configured"].values()}


def offline_route(processing):
  configured = state["general"].get("language") or "en"
  automatic = configured == "auto"
  configured = offline_routes["regionalAliases"].get(configured, configured)
  language = re.split(r"[_.-]" if automatic else "-", args.desktop_locale if automatic else configured)[0].lower()
  if automatic and language in ("", "c", "posix"):
    language = "en"
  groups = offline_routes["languages"]
  group = next((group for group in groups if language in group["codes"]), groups[-1])
  configured_routes = group["configured"]
  candidates = group.get("automatic", configured_routes) if automatic else configured_routes
  voice = candidates[processing][0]
  if automatic and OFFLINE_VOICES[voice]["detect"]:
    return voice, "auto", "detect"
  if automatic:
    return voice, language, "desktop"
  if group["codes"]:
    return voice, language, "configured"
  return voice, "en", "unsupported"


def offline_model():
  processing = state["processing"]
  if processing == "cloud":
    return None
  voice, language, source = offline_route(processing)
  return {"voiceModelID": voice, "name": OFFLINE_VOICES[voice]["label"],
          "language": language, "source": source,
          "ready": not (args.models_missing or state["downloadState"]), "fallback": False}


def models_get(_):
  processing = state["processing"]
  is_cloud = processing == "cloud"
  voice, _, _ = offline_route("offline" if is_cloud else processing)
  model = OFFLINE_VOICES[voice]["model"]
  # Use fixture sizes so the progress and deletion tests are deterministic.
  progress = download_progress(model)
  stage = state["downloadState"]
  download = {"state": stage, "bytes": 500_000_000, "total": 2_000_000_000}
  if stage == "downloading":
    download.update(bytesPerSec=18_400_000, etaSeconds=82)
  details = {"state": "missing" if args.models_missing else "installed"}
  models = [
    {"id": row["model"], "voiceModelID": voice_id, "title": row["label"],
     "sizeBytes": 2_000_000_000 if row["model"] == model else 334_728_224,
     "download": (download if stage else details) if row["model"] == model else {"state": "missing"}}
    for voice_id, row in OFFLINE_VOICES.items() if voice_id in PREFERRED_VOICES
  ]
  models.append({"id": "vocabulary", "sizeBytes": 400_000_000, "download": {"state": "installed"}})
  return {
    "processing": "legacy" if args.legacy_pair and not is_cloud else processing,
    **({"offlineSwitch": f"Switched to {args.offline_switch}" if args.offline_switch else None}
       if is_cloud else {}),
    "selection": {"voiceModelID": "sv-1" if is_cloud else voice,
                  "languageModelID": "sl-1" if is_cloud else "s1-mini"},
    "processingOptions": rows(MODES),
    "processingModes": [dict(row, missing=[OFFLINE_VOICES[offline_route(row["value"])[0]]["model"]] if row["value"] == "offline_lite" else [],
                             downloadBytes=680_000_000 if row["value"] == "offline_lite" else 0)
                        for row in rows(MODES)],
    "selectionModels": [] if is_cloud else [
      {"id": model, "ready": not (args.models_missing or state["downloadState"])},
      {"id": "vocabulary", "ready": True},
    ],
    "removingOffline": False, "active": model if stage else None,
    "queued": [], "models": models, "downloadProgress": progress,
  }


def instructions_preview():
  """The one line the daemon sends of Custom's instructions; a test in general.rs compares the two."""
  line = " ".join((state["general"]["linux"].get("customInstructions") or "").split())
  return line if len(line) <= 40 else line[:40].rstrip() + "\u2026"


def general_get(_):
  cloud = state["processing"] == "cloud"
  access = not cloud or state["license"]["linked"] or not args.usage_exhausted
  supported = realtime_supported()
  return {"revision": revision, "config": state["general"], "options": {
    "languages": rows(LANGUAGES[state["processing"]]),
    "tones": rows(TONES),
    **({} if args.no_writing_options else
       {**writing_options, "toneStyles": writing_options["toneStyles"]["cloud" if cloud or args.legacy_pair else "offline"]}),
    "languageLabel": language_label(),
    "offlineModel": offline_model(),
    "realtimeSupported": supported,
    "realtimeAvailable": supported,
    "realtimeAccess": access,
    "realtimeInlineAvailable": supported and access,
    "realtimeLanguages": realtime_options["languages"],
    "realtimeHelp": english["schema.realtime.help" if access else "schema.realtime.proHelp"],
    "realtimeFloatingLabel": english["schema.realtimeFloating.label"],
    "realtimeFloatingHelp": english["schema.realtimeFloating.help"],
  }, "history": {"entries": len(state["history"])},
    **({} if args.no_writing_options or args.no_instructions_preview else
       {"customInstructionsPreview": instructions_preview()})}


def audio_get(req):
  devices = [
    {"name": "alsa_input.usb-Fixture", "description": "Fixture Microphone"},
    {"name": "alsa_input.pci-Builtin", "description": "Built-in Audio"},
    {"name": "alsa_input.gone", "description": "Unplugged", "availability": "disconnected"},
  ]
  for device in devices:
    if device["name"] in state["gain"]:
      device["volume"] = state["gain"][device["name"]]
  result = {"revision": revision, "config": state["audio"], "devices": devices,
            "systemDefault": "alsa_input.pci-Builtin"}
  pods = pods_state()
  if req.get("includePods") is True and pods != "legacy":
    result["pods"] = {"running": pods != "absent", "connected": pods == "connected"}
    behavior = state["audio"][AIRPODS_NOISE]
    if pods != "absent" or behavior != "keep":
      note = airpods_copy["status_notes"][pods]
      help_text = airpods_options[behavior]["help"]
      result["airpodsNoise"] = {
        "help": f"{help_text} {note}" if note else help_text,
        "options": rows((value, option["label"]) for value, option in airpods_options.items()),
      }
  return result


def pods_state():
  """--pods, or what a test wrote to <runtime>/pods since: Pods started or stopped while Settings is open."""
  try:
    return (Path(args.runtime) / "pods").read_text().strip() if args.runtime else args.pods
  except OSError:
    return args.pods


def general_change(req):
  merge(state["general"], req.get("config") or {})
  if not realtime_supported():
    state["general"]["realtimeOutput"] = False
  return general_get(req)


def audio_change(req):
  audio = state["audio"]
  action, device = req.get("action"), req.get("device")
  if action == "select":
    audio["useDefaultInputDevice"] = device == ""
    audio["audioInputDeviceId"] = device
  elif action in ("favorite", "ignore"):
    key = "favoriteDevices" if action == "favorite" else "ignoredDevices"
    listed = audio[key]
    listed.remove(device) if device in listed else listed.append(device)
  elif action == "sounds":
    for key, value in req.items():
      if key not in ("version", "command", "action", "revision"):
        audio[key] = value
  return audio_get(req)


def audio_gain(req):
  state["gain"][req.get("device")] = req.get("volume")
  return {"ok": True}


# What the daemon reports for the shortcuts the fixture starts with: Hyprland's Escape cancel takes every modifier.
HYPRLAND_ESCAPES = ["+".join([name for bit, name in enumerate(["Ctrl", "Alt", "Shift", "Super"]) if held >> bit & 1]
                             + ["Escape"]) for held in range(16)]


def shortcuts_get(_):
  """As shortcuts.rs answers: the shortcuts alone on Hyprland (no flag), with the desktop's fields elsewhere."""
  doc = {"shortcuts": state["shortcuts"], "paste_last_options": {
    "presets": ["Ctrl+Alt+V", "Super+Shift+V", "F10", ""],
    "reserved": ["ctrl+v", "shift+insert", "ctrl+shift+v"],
    "conflicts": {"cancel": [], "send": [],
                  "paste_last": ["Shift+Escape"] if args.desktop_shortcuts else HYPRLAND_ESCAPES},
  }}
  if args.omarchy_shortcuts:
    # Keep the saved preference distinct from the key Omarchy actually binds.
    doc["shortcuts"] = {**state["shortcuts"], "hold": "RightControl", "send": "Space"}
    doc["system"] = {} if args.omarchy_shortcuts == "empty" else {
      "hold": ["RightAlt", "F9"], "toggle": ["Alt+Space"], "cancel": ["Escape"], "send": ["Super+Return"],
    }
    if args.omarchy_shortcuts != "bridge":
      doc["omarchy_managed"] = args.omarchy_shortcuts in ("managed", "empty")
    if doc.get("omarchy_managed"):
      doc["omarchy_labels"] = {
        "hold": "RightAlt \u00b7 F9", "toggle": "Alt+Space", "cancel": "Escape", "send": "Super+Return",
      } if args.omarchy_shortcuts == "managed" else {
        "hold": "Managed by Omarchy", "toggle": "Managed by Omarchy",
        "cancel": "Managed by Omarchy", "send": "Off",
      }
  how = args.desktop_shortcuts
  if how:
    doc["desktop"] = {key: chord for key, chord in state["shortcuts"].items() if chord}
    doc["desktop_route"] = "portal"
    doc["desktop_paused"] = how == "paused"
    if how == "refused":
      del doc["desktop"]["hold"]
      doc["desktop_unavailable"] = {"hold": "already in use"}
  return doc


def shortcuts_apply(req):
  merge(state["shortcuts"], req.get("shortcuts") or {})
  return {"shortcuts": state["shortcuts"]}


def models_select(req):
  state["processing"] = req.get("processing") or state["processing"]
  if not realtime_supported():
    state["general"]["realtimeOutput"] = False
  if req.get("prepare"):
    return models_prepare(req)
  return REPLIES["models_get"](req)


def models_prepare(req):
  state["downloadState"] = "downloading"
  return REPLIES["models_get"](req)


def vocabulary_apply(req):
  state["vocabulary"] = req.get("config") or state["vocabulary"]
  return {"revision": revision, "config": state["vocabulary"]}


def history_delete(req):
  # The CLI sends the timestamp as it was typed, so compare spellings.
  state["history"] = [h for h in state["history"] if str(h["timestamp"]) != str(req.get("timestamp"))]
  return {"ok": True}


def history_list(req):
  """A page, as history.rs::list answers: newest first, `limit` of them (50
  unless asked, 1 to 500) from `offset` among those older than `before`."""
  if args.no_history_total:
    return {"items": state["history"][:50]}
  if args.no_history_paging:
    return {"items": state["history"][:50], "total": len(state["history"])}
  def number(value, default):
    try:
      return int(value)
    except (TypeError, ValueError):
      return default
  offset = max(0, number(req.get("offset"), 0))
  limit = min(500, max(1, number(req.get("limit"), 50)))
  before = number(req.get("before"), None)
  rows = sorted(state["history"], key=lambda h: -int(h["timestamp"]))
  if before is not None:
    rows = [h for h in rows if int(h["timestamp"]) < before]
  # A search pages through the dictations containing it, ignoring case.
  query = str(req.get("query") or "").strip()
  if query:
    rows = [h for h in rows if query.lower() in str(h["metadata"].get("result") or "").lower()]
  page = rows[offset:offset + limit]
  reply = {"items": page, "total": len(state["history"]), "offset": offset, "limit": limit,
           "more": offset + len(page) < len(rows)}
  if query:
    reply.update(query=query, matches=len(rows))
  return reply


def history_retry(req):
  """As main.rs answers: a failed dictation, transcribed again, saved in its place."""
  for entry in state["history"]:
    if str(entry["timestamp"]) == str(req.get("timestamp")):
      linux = entry["metadata"].get("linux") or {}
      if not linux.get("error") or entry["metadata"].get("result"):
        return {"error": "Only a failed dictation can be retried"}
      entry["metadata"] = dict(entry["metadata"], result="This is the retried dictation.",
                               rawResult="This is the retried dictation.",
                               linux=dict(linux, error=None))
      return {"ok": True, "session_id": 1}
  return {"error": "No such dictation in History"}


def history_clear(req):
  state["history"] = []
  return {"ok": True}


def license_activate(req):
  if args.reject_license_activation:
    state["license"] = {**state["license"], "operation": None, "lastError": "License key was not accepted"}
  else:
    state["license"] = {"state": "pro", "linked": True, "operation": None, "lastError": None}
  return state["license"]


def license_unlink(req):
  state["license"] = {"state": "unlicensed", "linked": False, "lastError": None}
  return {"license": state["license"]}


def auto_vocabulary_set(req):
  state["autoVocabulary"] = bool(req.get("enabled"))
  return {"enabled": state["autoVocabulary"]}


def acknowledged(_):
  # Downloads, model actions and the like: accepted, with nothing to show for it.
  return {"ok": True}


def download_progress(model):
  stage = state["downloadState"]
  if not stage or state["processing"] == "cloud":
    return None
  label = {"downloading": "Downloading 25%", "waiting": "Waiting for connection...",
           "verifying": "Verifying...", "extracting": "Extracting..."}[stage]
  measured = stage == "downloading"
  return {"fraction": 0.25, "state": stage, "activeId": model,
          "doneBytes": 500_000_000, "totalBytes": 2_000_000_000,
          "bytesPerSec": 18_400_000 if measured else None, "etaSeconds": 82 if measured else None,
          "label": label, "detail": "18.4 MB/s · 1m 22s left" if measured else "",
          "bytesLabel": "500 MB / 2.0 GB",
          "models": [
            {"id": model, "ready": False, "done": 500_000_000, "total": 2_000_000_000},
            {"id": "vocabulary", "ready": True, "done": 400_000_000, "total": 400_000_000},
          ]}


REPLIES = {
  "status": lambda _: {"ready": not (args.not_ready or state["downloadState"]),
                       "phase": args.phase or ("downloading" if state["downloadState"] else ""), "last": LAST},
  "models_get": models_get,
  "general_get": general_get,
  "history_list": history_list,
  "history_retry": history_retry,
  # Two weeks of dictation ending today, as history_stats reports it: from
  # recording_stat_lines, which History off stops adding to but keeps.
  "history_stats": lambda _: {
    "enabled": not args.no_stats, "dictations": 749, "words": 12035, "spokenMs": 6171000,
    "since": int(time.time()) - 14 * 86400, "today": time.strftime("%Y-%m-%d"),
    "days": [{"date": time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400)),
              "words": w, "dictations": max(1, w // 16)}
             for n, w in enumerate([9, 27, 231, 1308, 3078, 836, 840, 265, 913, 1744, 999, 304, 21, 1299, 161])],
    "hours": [28, 31, 0, 0, 0, 0, 0, 2, 9, 69, 109, 14, 2, 5, 5, 2, 33, 54, 15, 7, 84, 143, 93, 44],
    "modes": [{"name": "Cloud", "dictations": 526}, {"name": "Offline", "dictations": 190},
              {"name": "Offline Lite", "dictations": 33}],
  },
  "vocabulary_get": lambda _: {"revision": revision, "config": state["vocabulary"]},
  "account_get": lambda _: {
    "usage": {"snapshot": {"usedWords": 10000 if args.usage_exhausted else 66, "wordLimit": 10000,
                           "resetsAt": int(time.time()) + 86400},
              "stale": False, "lastError": None},
    "license": state["license"],
  },
  "shortcuts_get": shortcuts_get,
  "auto_vocabulary_get": lambda _: {"enabled": state["autoVocabulary"], "capture": {}},
  "audio_get": audio_get,
  # Writes.
  "general_change": general_change,
  "audio_change": audio_change,
  "audio_gain": audio_gain,
  "shortcuts_apply": shortcuts_apply,
  "models_select": models_select,
  "models_prepare": models_prepare,
  "vocabulary_apply": vocabulary_apply,
  "history_delete": history_delete,
  "history_clear": history_clear,
  "license_activate": license_activate,
  "license_unlink": license_unlink,
  "auto_vocabulary_set": auto_vocabulary_set,
  "models_action": acknowledged,
  "audio_preview": acknowledged,
  "general_reload": acknowledged,
  "audio_reload": acknowledged,
  "vocabulary_reload": acknowledged,
}
READS = {name for name in REPLIES if name.endswith("_get") or name in ("status", "history_list", "history_stats")}


class Handler(socketserver.StreamRequestHandler):
  def handle(self):
    global revision
    for line in self.rfile:
      try:
        req = json.loads(line)
      except ValueError:
        self.wfile.write(b'{"error":"bad request"}\n')
        continue
      command = req.get("command")
      reply = REPLIES.get(command)
      with lock:
        if reply and command not in READS:
          revision += 1
          print(f"{command} {json.dumps({k: v for k, v in req.items() if k not in ('version', 'command')})}",
                flush=True)
        body = reply(req) if reply else {"error": f"unknown command {command}"}
      self.wfile.write((json.dumps(body) + "\n").encode())
      self.wfile.flush()


class Server(socketserver.ThreadingUnixStreamServer):
  daemon_threads = True
  allow_reuse_address = True


if __name__ == "__main__":
  runtime = Path(args.runtime) if args.runtime else Path(tempfile.mkdtemp(prefix="superwhisper-fake-"))
  runtime.mkdir(parents=True, exist_ok=True)
  path = runtime / "control.sock"
  if path.exists():
    path.unlink()
  server = Server(str(path), Handler)
  print(f"SUPERWHISPER_RUNTIME={runtime}", flush=True)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass
  finally:
    server.server_close()
    path.unlink(missing_ok=True)
