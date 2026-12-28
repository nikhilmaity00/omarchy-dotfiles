"""One status snapshot for the Omarchy panel, read from the daemon's control socket.

Self-contained on purpose: Omarchy loads this plugin on its own, so it holds no
copy of Superwhisper's language, tone or model lists and imports nothing from
the application tree. Every choice it offers is named by the daemon, in
`general_get.options` and `models_get.processingOptions`.
"""
import importlib.util
import json
import os
import socket
import struct
import sys
from functools import cache, wraps

_plugin_dir = os.path.dirname(os.path.realpath(__spec__.origin if __spec__ else sys.argv[0]))
_spec = importlib.util.spec_from_file_location("sw_status_i18n", os.path.join(_plugin_dir, "i18n.py"))
i18n = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(i18n)
_session = None


def language():
  return _session.code if _session is not None else i18n.language()


def t(key, /, *, fallback=None, inherit_english=True, **args):
  session = _session
  if session is not None and not args:
    return session.translate(key, fallback=fallback, inherit_english=inherit_english)
  code = language()
  if code != "en":
    for name, value in args.items():
      if type(value) in (int, float):
        args[name] = i18n.format_number(code, value)
  if session is not None:
    return session.translate(key, fallback=fallback, inherit_english=inherit_english, **args)
  return i18n.translate(code, key, fallback=fallback, inherit_english=inherit_english, **args)


def tn(key, count, /, *, group=True, **args):
  if _session is not None:
    return _session.translate_count(key, count, group=group, **args)
  return i18n.translate_count(language(), key, count, group=group, **args)


@cache
def _sibling(name):
  """A module beside this file, loaded on first use so the bar never pays for what only Settings needs."""
  spec = importlib.util.spec_from_file_location(f"sw_{name}", os.path.join(_plugin_dir, f"{name}.py"))
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def _account_stats():
  return _sibling("account_stats")


def date_label(at):
  return _account_stats().date_label(at, language=language, t=t)


def hour_label(hour, twelve):
  return _account_stats().hour_label(hour, twelve, t=t, number=number)


def usage_stats(stats, twelve=None, *, cached=None):
  # Reuse the rendered grid while its daemon data, calendar and catalog stay current.
  module = _account_stats()
  if cached is not None and isinstance(stats, dict) and stats.get("enabled") and stats.get("dictations"):
    since = stats.get("since")
    try:
      day = module.datetime.date.fromtimestamp(since) if isinstance(since, (int, float)) else None
    except (OverflowError, OSError, ValueError):
      cached = None  # Leave malformed input to the formatter.
  else:
    cached = None
  if cached is not None:
    twelve = module.twelve_hour_clock() if twelve is None else twelve
    key = (stats, twelve, day, _session.code)
    if cached:
      previous, session, answer = cached[0]
      if previous == key and session.entries is _session.entries and session.english is _session.english:
        return answer
  answer = module.usage_stats(stats, twelve, t=t, tn=tn, grouped=grouped, number=number, mode_label=stats_mode_label)
  if cached is not None:
    cached[:] = [(key, _session, answer)]
  return answer


REPLY_CHUNK_BYTES = 65536
INSTALLS = [
  ("superwhisper", "superwhisper", "superwhisper.service"),
  ("superwhisper-dev", "superwhisper-dev", "superwhisper-dev.service"),
]


def normalized_path(path):
  if path.endswith(("/", "/.")) or "./" in path or "//" in path:
    from pathlib import PurePath
    return str(PurePath(path))
  return path


def socket_paths():
  """Each candidate socket, with the wrapper and unit that belong to it."""
  runtime = os.environ.get("SUPERWHISPER_RUNTIME")
  if runtime:
    # An explicit runtime still belongs to whichever install owns that directory.
    runtime = normalized_path(runtime)
    name = os.path.basename(runtime)
    path = os.path.join(runtime, "control.sock")
    for directory, wrapper, unit in INSTALLS:
      if name == directory:
        return [(path, wrapper, unit)]
    return [(path, *INSTALLS[0][1:])]
  base = normalized_path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
  return [(os.path.join(base, directory, "control.sock"), wrapper, unit) for directory, wrapper, unit in INSTALLS]


def find_wrapper(wrapper):
  """Find the installer's wrapper in ~/.local/bin, or on PATH for packaged installs.
  Searches PATH as shutil.which does, without importing shutil on every bar refresh."""
  local = normalized_path(os.path.expanduser("~/.local/bin/" + wrapper))
  if os.path.exists(local):
    return local, True
  path = os.environ.get("PATH")
  if path is None:
    path = os.confstr("CS_PATH") or os.defpath
  for directory in path.split(os.pathsep) if path else ():
    candidate = os.path.join(directory, wrapper)
    if os.access(candidate, os.X_OK) and not os.path.isdir(candidate):
      return candidate, True
  return local, False


def idle_install():
  """With nothing running, use the first available wrapper, or the release default."""
  installs = ((find_wrapper(wrapper), unit) for _, wrapper, unit in INSTALLS)
  (cli, exists), unit = next(installs)
  if exists:
    return cli, unit
  return next(((path, service) for (path, found), service in installs if found), (cli, unit))


def serving_install(sock, wrapper, unit):
  """A wrapper can serve another install's socket from its own service unit."""
  try:
    pid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
    with open(f"/proc/{pid}/cgroup") as source:
      cgroup = source.read()
  except (OSError, struct.error):
    return wrapper, unit
  for _, installed_wrapper, installed_unit in INSTALLS:
    if f"/{installed_unit}" in cgroup:
      return installed_wrapper, installed_unit
  return wrapper, unit


def call(path, command, *, install=None, **params):
  with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(2)
    s.connect(path)
    s.sendall((json.dumps({"version": 1, "command": command, **params}) + "\n").encode())
    chunks = []
    while chunk := s.recv(REPLY_CHUNK_BYTES):
      line, newline, _ = chunk.partition(b"\n")
      chunks.append(line)
      if newline:
        break
    reply = json.loads(b"".join(chunks).decode())
    if isinstance(reply, dict) and reply.get("error"):
      raise RuntimeError(str(reply["error"]))
    return (reply, *serving_install(s, *install)) if install else reply


# Chinese, Japanese and Korean are written without spaces, so splitting on
# whitespace counts a whole sentence as one word. Those characters each count
# as one; everything else still counts in words.
CJK_RANGES = (
  (0x3040, 0x30FF),  # hiragana and katakana
  (0x3400, 0x4DBF),  # CJK unified ideographs extension A
  (0x4E00, 0x9FFF),  # CJK unified ideographs
  (0xAC00, 0xD7AF),  # hangul syllables
  (0xF900, 0xFAFF),  # CJK compatibility ideographs
)


def counted_words(text):
  if text.isascii():
    return len(text.split())
  cjk, rest = 0, []
  for character in text:
    code = ord(character)
    if any(low <= code <= high for low, high in CJK_RANGES):
      cjk += 1
      rest.append(" ")
    else:
      rest.append(character)
  return cjk + len("".join(rest).split())


def last_dictation(last):
  if not isinstance(last, dict) or not last.get("text"):
    return None
  text = str(last["text"])
  return {
    "text": text[:2000],
    # The panel shows a preview; copying a longer one goes through --copy-last.
    "truncated": len(text) > 2000,
    "words": counted_words(text),
    "createdAt": last.get("createdAt"),
    "audioSeconds": last.get("audio_seconds"),
    "releaseToTextMs": last.get("release_to_text_ms"),
    "voiceModelID": last.get("voiceModelID"),
    "languageModelID": last.get("languageModelID"),
    "language": last.get("language"),
    "delivery": last.get("delivery"),
  }


def size_label(size):
  """Bytes as the download prompt states them: one decimal in GB, whole MB below."""
  try:
    size = int(size)
  except (TypeError, ValueError):
    return ""
  if size >= 1_000_000_000:
    return t("schema.processing.gigabytes", size=number(f"{size / 1_000_000_000:.1f}"))
  return t("schema.processing.megabytes", size=max(1, round(size / 1_000_000)))


def named(rows, label_for):
  """Keep only well-formed {value,label} rows, so one bad entry cannot empty a menu."""
  out = []
  for row in rows or []:
    if isinstance(row, dict) and row.get("label") and row.get("value") is not None:
      out.append({"value": str(row["value"]), "label": label_for(str(row["value"]), str(row["label"]))})
  return out


def writing_styles(options):
  """The styles the daemon offers, the default first; none from a daemon released before them."""
  return named(options.get("writingStyles"), lambda value, label: t(f"schema.writingStyle.{value}", fallback=label))


def tone_styles(options, styles):
  """The styles that use the Tone in this mode; from a daemon released before the list, the default one."""
  return [str(value) for value in options.get("toneStyles") or [styles[0]["value"]]]


def custom_instructions_row(text, preview):
  """Custom's instructions: the daemon's one line of them to show, and the whole text for the window's editor, which
  sends the new JSON value on stdin so that it never reaches a process list."""
  return {"key": "customInstructions", "label": t("schema.customInstructions.label"), "kind": "text", "action": None,
          "control": "editor", "value": text,
          "display": preview or t("schema.customInstructions.empty"),
          "options": [], "set": [["general", "set", "linux.customInstructions", "--stdin"]],
          "help": t("schema.customInstructions.help"), "requires": {"key": "writingStyle", "value": "custom"}}


def language_label(value, fallback):
  return t(f"lang.{value}", fallback=fallback or value, inherit_english=False)


def tone_label(value, fallback):
  return t(f"schema.tone.{value}", fallback=fallback)


def processing_label(value, fallback):
  if value == "cloud":
    return t("schema.processing.cloud")
  if value == "offline":
    return t("schema.processing.offline")
  if value == "offline_lite":
    return t("schema.processing.offlineLite")
  return fallback


def stats_mode_label(name):
  # History stats arrive from the daemon with these English mode names.
  mode = {"Cloud": "cloud", "Offline": "offline", "Offline Lite": "offline_lite"}.get(name)
  return processing_label(mode, name)


def offline_notice(notice):
  # The daemon supplies this notice without a separate target mode id.
  if notice == "Switched to Offline":
    return t("account.dialog.switchedToLabel", label=t("schema.processing.offline"))
  if notice == "Switched to Offline Lite":
    return t("account.dialog.switchedToLabel", label=t("schema.processing.offlineLite"))
  return notice


def microphones(audio):
  config = audio.get("config") or {}
  rows = [{"value": "", "label": t("schema.microphone.systemDefault")}]
  for row in audio.get("devices") or []:
    if row.get("ignored") or row.get("availability") in ("disconnected", "not available"):
      continue
    name = row.get("name")
    label = row.get("label") or row.get("description") or name
    if name and label:
      rows.append({"value": name, "label": label})
  # The default names the device it records from, as the row does once
  # chosen, so stepping onto it draws the final text at once instead of
  # widening when the next snapshot arrives. It falls back as audio.rs's
  # resolve does: the desktop's default when usable, otherwise the first.
  fallback = next((row for row in rows[1:] if row["value"] == audio.get("systemDefault")), rows[1] if len(rows) > 1 else None)
  if fallback:
    rows[0]["label"] = t("schema.microphone.systemDevice", device=fallback["label"])
  selected = "" if config.get("useDefaultInputDevice", True) else config.get("audioInputDeviceId", "")
  # Unplugged, the chosen microphone is not shown: the one that records
  # meanwhile is.
  in_use = next((d.get("name") for d in audio.get("devices") or [] if d.get("selected")), None)
  if selected and in_use and not any(row["value"] == selected for row in rows):
    selected = in_use
  return rows, selected, fallback["label"] if fallback else None


RETENTION = [0, 3600, 6 * 3600, 86400, 7 * 86400, 30 * 86400, 90 * 86400, 31536000]

# Rows that only mean something while another row holds a value say so, and the
# window hides them otherwise: with history off there are no recordings to keep
# and nothing to keep them for. `also` is the other side of the same rule — the
# rows a choice changes along with itself — so the window can draw both at once.
HISTORY_ON = {"key": "saveHistory", "value": "true"}


def retention_label(seconds):
  """The same ladder settings_ui.rs::retention_label prints."""
  if seconds == 0:
    return t("schema.retention.forever")
  if seconds < 86400 and seconds % 3600 == 0:
    return tn("time.hours", seconds // 3600, group=False)
  if seconds == 86400:
    return tn("time.days", 1, group=False)
  if seconds == 31536000:
    return t("schema.retention.year")
  # settings_ui.rs::retention_label prints "1 weeks" and "1 months" here; one of
  # anything reads as a count rather than a period, so this says "1 week".
  if seconds % (30 * 86400) == 0:
    return tn("time.months", seconds // (30 * 86400), group=False)
  if seconds % (7 * 86400) == 0:
    return tn("time.weeks", seconds // (7 * 86400), group=False)
  return tn("time.days", seconds // 86400, group=False)


# The common chords each shortcut offers before anyone has to record one, the
# same two lists settings_ui.rs::shortcut_presets hands the terminal screen.
SHORTCUT_PRESETS = {
  "hold": ["RightSuper", "RightControl", "RightAlt", "Ctrl+Space"],
  "toggle": ["Alt+Space", "Ctrl+Space", "RightSuper", "RightControl"],
  "cancel": ["Escape", "Alt+Space", "Ctrl+Space", "RightSuper"],
  # Its own slot, so push to talk keeps its key; only Hyprland binds a button.
  "mouse": ["Mouse4", "Mouse5"],
  # Live only while a dictation key is held, so a bare key is the point.
  "send": ["Space", "Return"],
}
# Outside Hyprland the GlobalShortcuts portal registers shortcuts: it has no
# syntax for a lone modifier, holds Escape only while recording, and Alt+Space
# is KRunner's on Plasma. settings_ui.rs::shortcut_presets keeps the same set.
DESKTOP_SHORTCUT_PRESETS = {
  "hold": ["F9", "Ctrl+Space", "Ctrl+Alt+Space"],
  "toggle": ["Ctrl+Space", "Ctrl+Alt+Space"],
  "cancel": ["Escape", "Shift+Escape"],
}


def in_hyprland():
  """The same test as platform.rs::in_hyprland."""
  return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")) or any(
    d.lower() == "hyprland" for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"))


def follows_focus():
  """The same test as platform.rs::follows_focus: the edge glow follows
  Hyprland's focused tile, or niri's focused output."""
  return in_hyprland() or bool(os.environ.get("NIRI_SOCKET")) or any(
    d.lower() == "niri" for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"))
# Chosen like any other option, but it records rather than applies.
CUSTOM = "__custom__"
# The toggle slot's "Double-tap <push to talk key>": no key of its own
# (shortcuts.rs::DOUBLE_TAP).
DOUBLE_TAP = "DoubleTap"

SCALES = ("tone",)
SEGMENTED = ("processing", "indicator", "writingStyle", "rewriteLevel")
PICKER_ABOVE = 10


def control_for(key, options):
  if key in SCALES:
    return "scale"
  if key in SEGMENTED:
    return "segmented"
  return "picker" if len(options) > PICKER_ABOVE else "cycle"


def choice(key, label, value, options, commands, help_text, fallback=None):
  options = list(options)
  return {"key": key, "label": label, "kind": "choice", "action": None,
          "control": control_for(key, options),
          "value": str(value),
          "display": next((o["label"] for o in options if o["value"] == str(value)),
                          fallback or str(value)),
          "options": options, "set": commands, "help": help_text}


AIRPODS_NOISE = "airpodsNoiseWhileDictating"


def airpods_rows(audio, config):
  row = audio.get("airpodsNoise")
  if row is None:
    return []
  value = config[AIRPODS_NOISE]
  options = named(row["options"], lambda key, label: t(f"schema.airpods.{key}.label", fallback=label))
  help_text = row["help"]
  # The daemon appends the Pods availability note to the selected option's help.
  pods = audio.get("pods")
  if pods is not None:
    translated = t(f"schema.airpods.{value}.help", fallback="")
    if translated:
      help_text = translated
      if not pods.get("connected"):
        note = t("schema.airpods.disconnected") if pods.get("running") else t("schema.airpods.absent")
        help_text = t("schema.airpods.withStatus", help=help_text, status=note)
  return [choice("airpodsNoise", t("schema.airpodsNoise.label"), value, options,
                 [["audio", "set", AIRPODS_NOISE, "%j"]], help_text)]


def switch(key, label, value, command, help_text):
  """A two-state row. The terminal interface draws these as On / Off."""
  value = bool(value)
  on, off = t("common.on"), t("common.off")
  # Named as its own kind so the window can draw a switch rather than a choice
  # of two; the options stay, so a client without switches still works.
  return {"key": key, "label": label, "kind": "switch", "action": None,
          "control": "switch", "value": json.dumps(value),
          "display": on if value else off,
          "options": [{"value": "true", "label": on}, {"value": "false", "label": off}],
          "set": command, "help": help_text}


def slider(key, label, percent, commands, help_text, available=True,
           unavailable=None):
  """A level, as a percentage. `set` carries the same placeholders a choice does."""
  return {"key": key, "label": label, "kind": "slider", "action": None,
          "control": "slider" if available and commands else "text",
          "value": str(int(percent)), "display": t("common.percent", percent=int(percent)) if available else unavailable,
          "options": [], "set": commands if available else [], "help": help_text}


def with_double_tap(row, keys):
  """Offer toggling by double-tapping push to talk, named with its key.

  Hyprland only: its key hook reports the taps (shortcuts.rs::DOUBLE_TAP).
  """
  hold = str(keys.get("hold") or "")
  options = [o for o in row["options"] if o["value"] != DOUBLE_TAP]
  label = t("settings.shortcut.doubleTap", shortcut=hold)
  if hold:
    at = next(i for i, o in enumerate(options) if o["value"] in ("", CUSTOM))
    option = {"value": DOUBLE_TAP, "label": label}
    if row.get("system"):
      # As the row reads below once saved, for the settings window.
      option.update(display=label, chords=[hold])
    options.insert(at, option)
  row["options"] = options
  # Alone: after Omarchy's own toggle key it was cut off, and read as that key.
  if row["value"] == DOUBLE_TAP:
    row["display"] = label
    row["chords"] = [hold] if hold else []
  return row


def send_row(keys, taken, why, paste_last_options=None):
  row = shortcut_row("send", t("schema.send.label"), keys,
                     t("schema.send.help"),
                     None, None, taken, why, paste_last_options)
  # Shown on hovering the row's name: the window draws no help text.
  row["info"] = t("schema.send.info")
  return row


def readonly(key, label, display, help_text):
  return {"key": key, "label": label, "kind": "text", "action": None,
          "control": "text", "value": "", "display": display,
          "options": [], "set": [], "help": help_text}


# Sample input: {"hold": ["Super+Ctrl+X"], "toggle": []}, the daemon's `system` chords per key.
def system_chords(system, key):
  chords = system.get(key) if isinstance(system, dict) else None
  return [str(k) for k in chords if k] if isinstance(chords, list) else []


def omarchy_shortcut_rows(labels, system=None):
  if not isinstance(labels, dict):
    labels = {}
  bindings_help = t("settings.shortcut.omarchyHelp")
  send_help = t("schema.send.omarchyHelp")
  rows = []
  for key, label in (("hold", t("schema.hold.label")), ("toggle", t("schema.toggle.label")),
                     ("cancel", t("schema.cancel.label")), ("send", t("schema.send.label"))):
    chords = system_chords(system, key)
    if system is None:
      # Sample input: "Super+Ctrl+X · Super+Ctrl+Y", the only label an older daemon sends.
      legacy = labels.get(key)
      if isinstance(legacy, str) and legacy and legacy not in ("Off", "Managed by Omarchy"):
        chords = [chord for chord in legacy.split(" · ") if chord]
    display = " · ".join(chords) or (t("common.off") if key == "send" else t("settings.shortcut.managed"))
    row = readonly(key, label, display, send_help if key == "send" else bindings_help)
    row.update(managed=True, chords=chords)
    # Settings shows the help on hovering the row name.
    row["info"] = row["help"]
    rows.append(row)
  return rows


def pairs(options):
  return [{"value": str(v), "label": l} for v, l in options]


def mic_percent(device):
  """The audio server reports a level like "40%"; a slider wants the number."""
  text = str((device or {}).get("volume") or "")
  digits = "".join(c for c in text if c.isdigit())
  return int(digits) if digits else 0


def same_keys(a, b):
  aliases = {"esc": "escape", "ins": "insert", "control": "ctrl", "super": "meta", "logo": "meta"}
  def keys(text):
    return sorted(aliases.get(p, p) for p in text.lower().replace(" ", "").split("+") if p)
  return bool(a) and bool(b) and keys(a) == keys(b)


def shortcut_display(chord, desktop, key, why=None):
  """What the row shows; the same rule as shortcuts.rs::display. Off Hyprland
  the desktop holds the real key (the user may have picked another one in its
  dialog), and a shortcut it never registered does nothing."""
  assigned = (desktop or {}).get(key) or ""
  if assigned:
    # The same keys in the desktop's spelling ("Shift+Esc") read as chosen.
    return (chord if same_keys(assigned, chord) else assigned), True
  if chord and desktop is not None:
    reason = (why or {}).get(key)
    return (t("settings.shortcut.unavailable", shortcut=chord, reason=reason) if reason
            else t("settings.shortcut.notRegistered", shortcut=chord)), False
  return chord, True


def join_chords(chords):
  joined = chords[0]
  for chord in chords[1:]:
    joined = t("settings.shortcut.join", left=joined, right=chord)
  return joined


def shortcut_row(key, label, keys, help_text, desktop=None, system=None, taken=None, why=None,
                 paste_last_options=None):
  """The common chords, whatever is set now, Disabled, and recording a new one.

  Offering the usual answers first means nobody has to know the spelling the
  daemon accepts, and the row still steps with the arrow keys like its
  neighbours. "Record shortcut" is the one option that opens the recorder.

  Only choices the daemon would take are offered (shortcuts.rs::normalized): a
  chord another action already uses is left out, since one key cannot both
  record and cancel, and Disabled is left out where it would leave nothing to
  start a recording with. Stepping onto a choice that is then refused reads as a
  control that will not move.
  """
  chord = str(keys.get(key) or "")
  others = {v for k, v in keys.items() if k != key and isinstance(v, str) and v}
  presets = SHORTCUT_PRESETS if in_hyprland() else DESKTOP_SHORTCUT_PRESETS
  paste_last_options = paste_last_options or {}
  choices = presets.get(key, presets["toggle"])
  paste_last = str(keys.get("paste_last") or "")
  if key == "paste_last":
    choices = [v for v in paste_last_options.get("presets", []) if v]
    conflicts = sorted(others) + list(paste_last_options.get("reserved", []))
  else:
    conflicts = [paste_last] if paste_last else []
  # The overlaps between re-paste and another shortcut that this desktop adds, which the daemon works out.
  conflicts += (paste_last_options.get("conflicts") or {}).get(key) or []
  # Nor one another binding holds (Omarchy's Ctrl+Space, say): saving refuses
  # it, so the row would snap straight back (shortcuts.rs::taken).
  held = list((taken or {}).keys())
  # Nor a key Omarchy maps to another dictation action (RightAlt for Hold in
  # the Toggle row): the daemon refuses it too (shortcuts.rs::check_conflicts).
  other_system = [c for k in (system if isinstance(system, dict) else {}) if k != key
                  for c in system_chords(system, k)]
  blocked = set(held + other_system + conflicts) | others
  values = [v for v in choices if not any(same_keys(v, h) for h in blocked)]
  # Whatever is set now belongs in the list, so stepping away from it can step back.
  if chord and chord not in values:
    values.insert(0, chord)
  options = [{"value": v, "label": v} for v in values]
  other_recorder = any(keys.get(k) and keys.get(k) != DOUBLE_TAP
                       for k in ("hold", "toggle", "mouse") if k != key)
  if key in ("cancel", "send", "paste_last") or other_recorder:
    options.append({"value": "", "label": t("common.disabled")})
  options.append({"value": CUSTOM, "label": t("settings.shortcut.record")})
  display, bound = shortcut_display(chord, desktop, key, why)
  chords = [display] if bound and display else []
  display = display or t("common.disabled")
  # Omarchy's dictation keys reach Superwhisper too, so the row shows the
  # keys the system maps first, then any Superwhisper adds of its own.
  mapped = system_chords(system, key)
  if mapped:
    def row_display(c):
      shown = mapped + ([c] if c and not any(same_keys(c, k) for k in mapped) else [])
      return " · ".join(shown), shown
    (display, chords), bound = row_display(chord), True
    # How the row reads once each choice is saved: the settings window draws
    # a pick from these until the next snapshot, never a rule of its own.
    for option in options:
      if option["value"] != CUSTOM:
        option["display"], option["chords"] = row_display(option["value"])
    help_text += "\n\n" + tn("settings.shortcut.omarchyBindings", len(mapped),
                              shortcuts=join_chords(mapped))
  if desktop is not None and key == "hold" and chord and chord == keys.get("toggle"):
    # One key for both: the toggle's binding taps and holds.
    display = t("settings.shortcut.sameAsToggle", shortcut=chord)
    _, bound = shortcut_display(chord, desktop, "toggle", why)
    chords = [chord] if bound else []
  row = {
    "key": key, "label": label, "kind": "choice", "action": None, "control": "cycle",
    "value": chord, "display": display, "bound": bound, "chords": chords, "options": options,
    "set": [["shortcuts", "set", key, "%chord"]],
    "rowHelp": help_text,
    "help": help_text + "\n\n" + t("settings.shortcut.chordHint"),
  }
  # The settings window keeps the row as it reads for a recorded chord no
  # option covers, and refuses another action's Omarchy key in its recorder.
  if mapped:
    row["system"] = mapped
  if other_system:
    row["systemTaken"] = other_system
  if conflicts:
    row["conflicts"] = conflicts
  return row


def unbound_paste_last_row(label, keys, help_text):
  """Beside Omarchy's own keys: Omarchy binds none for re-paste, so a chord saved for it does nothing."""
  saved = str(keys.get("paste_last") or "")
  display = t("settings.shortcut.notRegistered", shortcut=saved) if saved else t("common.disabled")
  row = readonly("paste_last", label, display, help_text)
  row.update(managed=True, info=help_text)
  return row


def model_row(models):
  """Processing, plus the one action its models currently need.

  The daemon says which models this mode uses and whether each is present
  (`models_get.selectionModels`), so the panel offers Download or Delete without
  holding its own copy of which mode needs what.
  """
  # Every mode, where the daemon lists them all, each with what choosing it
  # would have to download first, so the window can ask before it does. An
  # older daemon lists only the modes ready to use.
  modes = models.get("processingModes")
  options = named(modes or models.get("processingOptions"), processing_label)
  by_value = {str(m.get("value")): m for m in modes or [] if isinstance(m, dict)}
  atomic_prepare = "downloadProgress" in models
  for option in options if modes else []:
    mode = by_value.get(option["value"]) or {}
    missing = [str(m) for m in mode.get("missing") or []]
    if not missing:
      option["download"] = []
    elif atomic_prepare:
      option["download"] = [["models", "select", option["value"], "--prepare"]]
    else:
      # Older daemons ignore `prepare` on `models_select`, so select first and then prepare.
      option["download"] = [["models", "select", option["value"]], ["models", "prepare"]]
    option["downloadLabel"] = size_label(mode.get("downloadBytes")) if missing else ""
  row = choice("processing", t("schema.processing.label"), models.get("processing") or "",
               options, [["models", "select", "%s"]],
               t("schema.processing.help"))
  # Cloud is the default; without an account it cannot transcribe, so the row
  # says what to do, as the terminal interface does beside it.
  if models.get("processing") == "cloud" and (models.get("credentials") or {}).get("available") is False:
    row["display"] = t("schema.processing.cloudDisplay", mode=row["display"])
    # Drawn beside the buttons by clients that show the choices themselves.
    row["note"] = t("schema.processing.cloudNote")
    row["help"] = t("schema.processing.cloudHelp", help=row["help"])
  needed = models.get("selectionModels") or []
  missing = [m["id"] for m in needed if isinstance(m, dict) and not m.get("ready")]
  present = [m["id"] for m in needed if isinstance(m, dict) and m.get("ready")]
  progress = models.get("downloadProgress")
  if isinstance(progress, dict):
    row["progress"] = progress
  elif "downloadProgress" not in models:
    # Older daemons supply only raw model rows.
    active = models.get("active")
    scheduled = set(models.get("queued") or []) | {active}
    if scheduled.intersection(missing):
      sizes = {m.get("id"): m for m in models.get("models") or [] if isinstance(m, dict)}
      per_model = []
      for entry in needed:
        if not isinstance(entry, dict):
          continue
        id_ = entry["id"]
        model = sizes.get(id_) or {}
        download = model.get("download") or {}
        size = int(download.get("total") or model.get("sizeBytes") or 0)
        partial = max(int(download.get("bytes") or 0), int(model.get("partialBytes") or 0))
        ready = bool(entry.get("ready"))
        per_model.append({"id": id_, "ready": ready, "done": size if ready else min(size, partial),
                          "total": size})
      total = sum(m["total"] for m in per_model if not m["ready"])
      done = sum(m["done"] for m in per_model if not m["ready"])
      active_download = {}
      if active in missing:
        active_download = (sizes.get(active) or {}).get("download") or {}
      label = (t("schema.processing.waiting") if active_download.get("state") == "waiting"
               else t("schema.processing.downloading", percent=done * 100 // total if total else 0))
      row["progress"] = {"fraction": round(done / total, 4) if total else 0.0,
                         "label": label, "models": per_model}
  if present:
    row["installedLabel"] = size_label(sum(
      int(m.get("sizeBytes") or 0) for m in models.get("models") or []
      if isinstance(m, dict) and m.get("id") in present
    )) or ""
  if models.get("removingOffline"):
    row["action"] = {"label": t("schema.processing.removing"), "key": "", "commands": [], "confirm": ""}
  elif "progress" in row:
    # The daemon refuses to delete mid-download, and Download is what is happening.
    row["action"] = None
  elif missing:
    row["action"] = {"label": t("schema.processing.download"), "key": "D",
                     "commands": [["models", "prepare"]],
                     "confirm": ""}
  elif present:
    # Deleting a mode's models moves off it first: to the other offline mode
    # when that one is fully downloaded (its shared models are kept), to Cloud
    # otherwise. The delete is one request that unloads before it removes.
    current = str(models.get("processing") or "")
    names = {o["value"]: o["label"] for o in options}
    other = "offline_lite" if current == "offline" else "offline"
    other_ready = other in by_value and not (by_value[other].get("missing") or [])
    target = other if other_ready else "cloud"
    commands = [["models", "remove-offline", "--confirm"]]
    if current in ("offline", "offline_lite"):
      commands = [["models", "select", target],
                  ["models", "remove-offline", "--confirm", "--mode", current]]
    row["action"] = {"label": t("schema.processing.delete"), "key": "X", "commands": commands,
                     "confirm": t("schema.processing.confirmDelete", current=names.get(current) or t("schema.processing.offlineModels"),
                                  target=names.get(target) or t("schema.processing.cloud"))}
  return row


def configuration(general, models, audio, shortcuts, vocabulary, bar, fallback_mic):
  config = general.get("config") or {}
  linux = config.get("linux") or {}
  options = general.get("options") or {}
  sound = audio.get("config") or {}
  keys = shortcuts.get("shortcuts") or {}
  desktop_keys = shortcuts.get("desktop")
  system_keys = shortcuts.get("system")
  omarchy_managed = bool(shortcuts.get("omarchy_managed"))
  taken_keys = shortcuts.get("taken")
  why_keys = shortcuts.get("desktop_unavailable")
  paste_last = []
  paste_last_options = shortcuts.get("paste_last_options")
  if isinstance(paste_last_options, dict):
    label = t("schema.pasteLast.label")
    help_text = t("schema.pasteLast.help")
    if omarchy_managed:
      row = unbound_paste_last_row(label, keys, help_text)
    else:
      row = shortcut_row("paste_last", label, keys, help_text, desktop_keys, system_keys,
                         taken_keys, why_keys, paste_last_options)
    paste_last.append(row)
  devices = audio.get("devices") or []
  mics, microphone = bar["microphones"], bar["microphone"]
  selected = next((d for d in devices if d.get("selected")), None)

  default_device = selected if not microphone and selected else {}
  default_mic = default_device.get("label") or default_device.get("description") or fallback_mic

  indicator = ("off" if sound.get("showRecordingIndicator") is False
               else "pill" if sound.get("recordingIndicatorStyle") == "pill" else "edgeGlow")
  effects = (0.0 if sound.get("enableSoundEffects") is False
             else float(sound.get("soundEffectVolume") or 1.0)) * 100

  playback = pairs([
    ("pause", t("schema.playback.pause")), ("keepPlaying", t("schema.playback.keepPlaying")),
    ("duck", t("schema.playback.duck")), ("mute", t("schema.playback.mute")),
    ("muffle", t("schema.playback.muffle")),
  ])
  indicators = pairs([("pill", t("schema.indicator.pill")), ("off", t("common.off"))])
  focus = follows_focus()
  if focus:
    indicators.insert(0, {"value": "edgeGlow", "label": t("schema.indicator.edgeGlow")})
  sound_styles = pairs([
    ("simple", t("schema.soundEffects.simple")), ("classic", t("schema.soundEffects.classic")),
    ("mechanical", t("schema.soundEffects.mechanical")), ("off", t("common.off")),
  ])
  tones = bar["tones"]
  tone_help = {}
  for option in tones:
    value = option["value"]
    help_text = t(f"schema.tone.{value}.help", fallback="")
    if help_text:
      tone_help[value] = help_text
  styles = writing_styles(options)
  levels = named(options.get("rewriteLevels"), lambda value, label: t(f"schema.rewriteLevel.{value}", fallback=label))
  writing = []
  message = {}
  if styles:
    style_help = {}
    for option in styles:
      value = option["value"]
      help_text = t(f"schema.writingStyle.{value}.help", fallback="")
      if help_text:
        style_help[value] = help_text
    # The help says what the selected style does; optionHelp has the text for each choice.
    writing.append(dict(choice("writingStyle", t("schema.writingStyle.label"), bar["writingStyle"], styles,
                               [["general", "set", "linux.writingStyle", "%j"]],
                               style_help.get(bar["writingStyle"], "")),
                        optionHelp=style_help))
    uses_tone = tone_styles(options, styles)
    message = {"requires": {"key": "writingStyle", "value": uses_tone if len(uses_tone) > 1 else uses_tone[0]}}
    # Custom runs where it uses no Tone: in Cloud, and in a legacy pair with an offline voice and S1-Language.
    if "custom" not in uses_tone and any(option["value"] == "custom" for option in styles):
      writing.append(custom_instructions_row(linux.get("customInstructions") or "",
                                             general.get("customInstructionsPreview")))
  if levels and bar["processing"] == "cloud":
    writing.append(dict(choice("rewriteLevel", t("schema.rewriteLevel.label"), config.get("rewriteLevel") or levels[0]["value"],
                               levels, [["general", "set", "rewriteLevel", "%j"]], t("schema.rewriteLevel.help")),
                        **message))
  realtime = []
  if options.get("realtimeAvailable") is True:
    disabled = options.get("realtimeAccess") is not True
    command = [] if disabled else [["general", "set", "realtimeOutput", "%j"]]
    help_text = t("schema.realtime.proHelp") if disabled else t("schema.realtime.help")
    realtime.append(dict(switch("realtime", t("schema.realtime.label"), config.get("realtimeOutput"),
                                command, help_text), disabled=disabled))
  if options.get("realtimeInlineAvailable") is True:
    realtime.append(dict(
        switch("realtimeFloating", t("schema.realtimeFloating.label"), linux.get("realtimeInline") is False,
               [["general", "set", "linux.realtimeInline", "%notbool"]], t("schema.realtimeFloating.help")),
        requires={"key": "realtime", "value": "true"}))

  groups = [
    {"group": t("schema.general.label"), "id": "general", "rows": [
      choice("language", t("schema.language.label"), config.get("language") or "auto",
             bar["languages"], [["general", "set", "language", "%j"]],
             t("schema.language.help"),
             fallback=language_label(config.get("language") or "auto", options.get("languageLabel"))),
      dict(choice("tone", t("schema.tone.label"), config.get("tone") or "semi-formal",
                  tones, [["general", "set", "tone", "%j"]],
                  t("schema.tone.help")),
           # What each step does to a dictation, from the terminal interface's
           # help, for the note the window shows beside the scale.
           optionHelp=tone_help, **message),
      *writing,
      model_row(models),
      *realtime,
      choice("indicator", t("schema.indicator.label"),
             indicator if focus or indicator != "edgeGlow" else "pill",
             indicators,
             [["audio", "set", "showRecordingIndicator", "%notoff"],
              ["audio", "set", "recordingIndicatorStyle", "%stylejson"]],
             # The options list already leaves out Edge glow where it cannot show.
             t("schema.indicator.help")),
    ]},
    {"group": t("schema.vocabulary.label"), "id": "vocabulary", "rows": [
      switch("autoVocabulary", t("schema.autoVocabulary.label"), vocabulary.get("enabled"),
             [["vocab", "auto", "%onoff"]],
             t("schema.autoVocabulary.help")),
      readonly("agentVocabulary", t("schema.agentVocabulary.label"), t("schema.agentVocabulary.display"),
               t("schema.agentVocabulary.help")),
    ]},
    {"group": t("schema.sound.label"), "id": "sound", "rows": [
      dict(choice("microphone", t("schema.microphone.label"), microphone, mics, [["audio", "select", "%s"]],
                  t("schema.microphone.help")),
           deviceLabel=default_mic,
           **({"display": t("schema.microphone.systemDevice", device=default_mic)}
              if not microphone and default_mic else {})),
      slider("micVolume", t("schema.micVolume.label"), mic_percent(selected),
             [["audio", "gain", (selected or {}).get("name") or "", "%pct"]],
             t("schema.micVolume.help") if selected is not None
             else (sentence(audio["deviceError"]) if audio.get("deviceError")
                   else t("schema.micVolume.noDeviceHelp")),
             available=selected is not None,
             unavailable=t("schema.micVolume.noDevice")),
      choice("soundEffects", t("schema.soundEffects.label"),
             "off" if sound.get("enableSoundEffects") is False else sound.get("soundEffectTheme") or "simple",
             sound_styles, [["audio", "style", "%s"]],
             t("schema.soundEffects.help")),
      slider("effectVolume", t("schema.effectVolume.label"), effects,
             [["audio", "set", "soundEffectVolume", "%unit"],
              ["audio", "set", "enableSoundEffects", "%louder"]],
             t("schema.effectVolume.help")),
      choice("playback", t("schema.playback.label"), sound.get("defaultPlaybackBehavior") or "pause",
             playback, [["audio", "set", "defaultPlaybackBehavior", "%j"]],
             t("schema.playback.help")),
      *airpods_rows(audio, sound),
    ]},
    {"group": t("schema.shortcuts.label"), "id": "shortcuts", "rows": (omarchy_shortcut_rows(shortcuts.get("omarchy_labels"), system_keys) if omarchy_managed else [
      shortcut_row("hold", t("schema.hold.label"), keys,
                   t("schema.hold.help"), desktop_keys, system_keys, taken_keys, why_keys),
      (with_double_tap if in_hyprland() else lambda row, _: row)(
        shortcut_row("toggle", t("schema.toggle.label"), keys,
                     t("schema.toggle.help"), desktop_keys, system_keys, taken_keys, why_keys),
        keys),
      *([shortcut_row("mouse", t("schema.mouse.label"), keys,
                      t("schema.mouse.help"), desktop_keys, None, taken_keys, why_keys)]
        if in_hyprland() else []),
      # Only Hyprland's key hook sees a key pressed during the hold.
      *([send_row(keys, taken_keys, why_keys, paste_last_options)] if in_hyprland() else []),
      # Outside Hyprland cancel is Escape only while recording (Shift+Escape
      # until the desktop can do that), so it is shown and can be changed here.
      *([shortcut_row("cancel", t("schema.cancel.label"), keys,
                      t("schema.cancel.help"), desktop_keys, why=why_keys,
                      paste_last_options=paste_last_options)]
        if not in_hyprland() else []),
    ]) + paste_last},
    {"group": t("schema.application.label"), "id": "application", "rows": [
      switch("launchAtLogin", t("schema.launchAtLogin.label"), config.get("launchAtLogin"),
             [["general", "set", "launchAtLogin", "%j"]],
             t("schema.launchAtLogin.help")),
      switch("errorLogging", t("schema.errorLogging.label"), config.get("errorLoggingEnabled"),
             [["general", "set", "errorLoggingEnabled", "%j"]],
             t("schema.errorLogging.help")),
    ]},
    {"group": t("schema.history.label"), "id": "history", "rows": [
      # The daemon refuses history off while recordings are kept ("Enable
      # history before saving recording audio"), so recordings go first, as the
      # terminal interface sends them. Turning history on writes recordings off,
      # which they already are: the daemon never holds one without the other.
      dict(switch("saveHistory", t("schema.saveHistory.label"), linux.get("historyEnabled"),
                  [["general", "set", "linux.saveRecordingAudio", "false"],
                   ["general", "set", "linux.historyEnabled", "%j"]],
                  t("schema.saveHistory.help")),
           also={"false": {"saveRecordings": "false"}}),
      dict(switch("saveRecordings", t("schema.saveRecordings.label"), linux.get("saveRecordingAudio"),
                  [["general", "set", "linux.saveRecordingAudio", "%j"]],
                  t("schema.saveRecordings.help")),
           requires=HISTORY_ON),
      dict(choice("retention", t("schema.retention.label"),
             config.get("recordingPreservationPeriod") or 0,
             # A saved period that is not on the ladder is still a real setting,
             # so it joins the list in order rather than showing as a raw count.
             [{"value": str(v), "label": retention_label(v)}
              for v in sorted(set(RETENTION) | {int(config.get("recordingPreservationPeriod") or 0)})],
             [["general", "set", "recordingPreservationPeriod", "%n"]],
             t("schema.retention.help")),
           requires=HISTORY_ON),
    ]},
  ]
  for group in groups:
    for row in group["rows"]:
      if row["key"] == "playback":
        row["optionHelp"] = {"muffle": t("schema.playback.muffleHelp")}
  return groups


# One page of the History tab: the first arrives with every snapshot, and the
# window asks for the next (`status.py --history-before TIMESTAMP`) as its list
# nears the end of what it holds.
HISTORY_LIMIT = 200
# The card profile a node name ends with, and the bus it starts with: wiring
# rather than identity. Only a device that has gone falls back to this; the
# terminal's history_details.rs keeps its own, shorter labels.
PROFILES = ("stereo", "mono", "surround", "fallback", "iec958", "hdmi")
BUSES = ("usb", "pci", "bluetooth", "platform", "firewire")


def short_device(name):
  """`alsa_input.usb-Vendor_Product.analog-stereo` reads as the device alone."""
  rest = None
  for prefix in ("alsa_input.", "alsa_output.", "alsa_card."):
    if name.startswith(prefix):
      rest = name[len(prefix):]
      break
  if rest is None:
    # A CoreAudio uid, or something else entirely; the last useful part will do.
    parts = [part for part in name.split(":") if part]
    return parts[2] if len(parts) > 2 else parts[1] if len(parts) > 1 else name
  head, dot, tail = rest.rpartition(".")
  if dot and head and any(key in tail for key in PROFILES):
    rest = head
  bus, dash, remainder = rest.partition("-")
  if dash and remainder and bus in BUSES:
    rest = remainder
  return rest.replace("_", " ").strip() or name


# "pactl timed out" -> "pactl timed out."; "No microphone!" stays as it is.
def sentence(text):
  """A daemon message closed as a sentence, so help text never ends mid-thought."""
  if text.endswith((".", "!", "?")):
    return t("schema.microphone.deviceSentence", message=text)
  return t("schema.microphone.deviceFragment", message=text)


def number(value, *, group=False):
  """Localize a number whose precision the caller has already chosen."""
  return i18n.format_number(language(), value, group=group)


def grouped(value):
  """Counts group in thousands, the way the terminal interface prints them."""
  try:
    return number(int(value), group=True)
  except (TypeError, ValueError):
    return ""


def model_label(name):
  """History keeps the macOS app's model names; the app calls S1-Voice "S1"."""
  name = str(name or "")
  return {"S1-Voice": "S1"}.get(name, name)


def _history_label(render):
  labels = {}
  session = None

  @wraps(render)
  def label(*args, **kwargs):
    nonlocal session
    current = _session
    if current is None or kwargs:
      return render(*args, **kwargs)
    if session is None or session.entries is not current.entries or session.english is not current.english:
      labels.clear()
      session = current
    key = (current.code, id(current.entries), args)
    try:
      return labels[key]
    except TypeError:
      # Malformed JSON values can be unhashable. Let the formatter handle them.
      return render(*args)
    except KeyError:
      result = render(*args)
      if len(labels) >= 2048:
        labels.clear()
      labels[key] = result
      return result

  return label


@_history_label
def speed_label(duration, processing):
  """How many times faster than the recording it was transcribed, as "12×"."""
  try:
    factor = float(duration) / float(processing)
  except (TypeError, ValueError, ZeroDivisionError):
    return ""
  if factor <= 0:
    return ""
  return t("history.speed", factor=number(f"{factor:.0f}" if factor >= 10 else f"{factor:.1f}", group=language() != "en"))


@_history_label
def duration_label(milliseconds):
  """`duration` is milliseconds; settings_ui.rs prints the same ladder."""
  try:
    value = float(milliseconds)
  except (TypeError, ValueError):
    return ""
  if value <= 0:
    return ""
  if value < 1000:
    return t("time.short.milliseconds", count=int(value))
  if value < 60000:
    return t("time.short.decimalSeconds", count=number(f"{value / 1000:.1f}"))
  seconds = int(value // 1000)
  return t("time.short.minutesSeconds", minutes=seconds // 60, seconds=seconds % 60)


def history_total(history, general):
  """Every saved dictation, not just the newest 50 that history_list returns.

  A current daemon counts them all beside the list. One released before that
  sends no total there, but general_get has long carried the archive's count,
  kept current as dictations are saved, deleted and expire; the list's length is
  the last resort, and stops at 50.
  """
  for count in (history.get("total"), (general.get("history") or {}).get("entries")):
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
      return count
  return len(history.get("items") or [])


def history_page(history):
  """Whether anything older than this page is left, and where it starts.

  `more` comes from a daemon that pages; one released before paging answered
  every request with its newest 50 and no `limit`, and asking it for another
  page would only bring the same 50 back, so nothing more is offered. The
  cursor is the page's oldest timestamp, a dictation without text included,
  so the next page starts after it whatever the window drew.
  """
  items = history.get("items") or []
  paged = "limit" in history and history.get("more") is True and bool(items)
  return {"historyMore": paged,
          "historyCursor": str(items[-1].get("timestamp") or "") if items else ""}


PREVIEW = 4000


def first_match(text, query):
  """Where `query` first appears in `text`, ignoring case, as an index into
  `text` itself: lowering can change a character's length ("İ"), so the
  lowered text is walked a character at a time."""
  needle = query.strip().lower()
  if not needle:
    return -1
  lowered, origin = "", []
  for at, char in enumerate(text):
    low = char.lower()
    lowered += low
    origin.extend([at] * len(low))
  found = lowered.find(needle)
  return origin[found] if found >= 0 else -1


def preview(text, query=None):
  """The part of a transcript a row carries. A search whose first match lies
  past the opening preview gets the text around the match instead, marked
  with a leading "…", so the match can be read and marked in the window."""
  if len(text) <= PREVIEW:
    return text
  at = first_match(text, query) if query else -1
  if at < 0 or at + len(query.strip()) <= PREVIEW:
    return text[:PREVIEW]
  start = at - 200
  space = text.rfind(" ", start - 40, start)
  start = space + 1 if space >= 0 else start
  return "…" + text[start:start + PREVIEW - 1]


def history_rows(items, devices=(), query=None):
  """Dictations, newest first, with the stats the details pane shows.

  Known microphones use the audio server's label. Archived devices use a shortened
  system name. A row without text is listed as failed if it has an error, else skipped.
  """
  described = {d.get("name"): d.get("label") or d.get("description")
               for d in devices if d.get("name") and (d.get("label") or d.get("description"))}
  rows = []
  for item in items[:HISTORY_LIMIT]:
    meta = item.get("metadata") or {}
    linux = meta.get("linux") or {}
    text = str(meta.get("result") or "")
    error = str(linux.get("error") or "")
    failed = bool(error) and not text
    if not text and not failed:
      continue
    rows.append({
      "text": preview(text, query),
      "failed": failed,
      "error": error if failed else "",
      "truncated": len(text) > PREVIEW,
      "words": counted_words(text),
      # `history delete` addresses a dictation by timestamp; the folder is what
      # "Show files" opens.
      "timestamp": item.get("timestamp"),
      "folder": os.path.dirname(normalized_path(item.get("metaPath") or item.get("audioPath") or "")) or ".",
      "createdAt": linux.get("createdAt") or item.get("timestamp"),
      "duration": duration_label(meta.get("duration")),
      # Playback: whether a recording was kept, and its length for the
      # progress bar, which counts from when the player started.
      "audio": bool(item.get("audioPath")),
      "durationMs": int(meta.get("duration") or 0),
      # The voice model's time, as the macOS details sheet shows it.
      "processing": "" if failed else duration_label(meta.get("processingTime")),
      "speed": "" if failed else speed_label(meta.get("duration"), meta.get("processingTime")),
      "model": model_label(meta.get("modelName")),
      "languageModel": str(meta.get("languageModelName") or ""),
      "device": described.get(meta.get("recordingDevice"))
                or short_device(str(meta.get("recordingDevice") or "")),
    })
  return rows


def vocabulary_rows(vocabulary):
  """Words and replacements, each with its second value where it has one.

  A pronunciation belongs to its word rather than standing beside it, which is
  how vocabulary_ui.rs both lists and edits them: one row reading
  "Omarchy · sounds like Oh Machi", and one form whose second field is optional.
  """
  config = vocabulary.get("config") or {}
  pronunciations = {}
  for row in config.get("pronunciations") or []:
    word = str(row.get("word") or "")
    if word:
      sounds_like = str(row.get("sounds_like") or "")
      had = pronunciations.get(word.lower())
      pronunciations[word.lower()] = f"{had}, {sounds_like}" if had else sounds_like
  rows = []
  for term in config.get("terms") or []:
    term = str(term)
    if not term:
      continue
    rows.append({"kind": "Word", "primary": term,
                 "secondary": pronunciations.pop(term.lower(), "")})
  # A pronunciation whose word is no longer in the list still belongs to someone.
  for word, sounds_like in pronunciations.items():
    rows.append({"kind": "Word", "primary": word, "secondary": sounds_like})
  for row in config.get("replacements") or []:
    original = str(row.get("original") or "")
    if original:
      rows.append({"kind": "Replacement", "primary": original,
                   "secondary": str(row.get("with") or ""),
                   "noTrailingPeriod": row.get("noTrailingPeriod") is True})
  return rows


def account_summary(account):
  """Allowance and plan. A stale snapshot is reported rather than shown as fact."""
  usage = account.get("usage") or {}
  snapshot = usage.get("snapshot") or {}
  licence = account.get("license") or {}
  used = snapshot.get("usedWords")
  limit = snapshot.get("wordLimit")
  state = str(licence.get("state") or "unlicensed")
  remaining = (limit - used) if isinstance(used, int) and isinstance(limit, int) else None
  # The daemon names an active licence "pro" (license.rs); "licensed" is not a
  # state it reports, so testing for it showed every Pro user as Free.
  pro = state == "pro"
  # The usage gauge, decided as account_ui.rs::usage_gauge decides it, so the
  # window fills a bar and prints a label without knowing the rules.
  if pro:
    disabled = licence.get("enableCloudModels") is False
    fraction = 0.0 if disabled else 1.0
    label = short = t("account.orgDisabled") if disabled else t("account.unlimited")
  elif isinstance(used, int) and isinstance(limit, int) and limit > 0:
    counts = {"used": grouped(used), "limit": grouped(limit), "remaining": grouped(max(0, limit - used))}
    fraction = max(0.0, min(1.0, used / limit))
    label = t("account.usage", **counts)
    short = t("account.shortUsage", **counts)
  else:
    fraction = 0.0
    label = short = t("account.unavailable")
  return {
    "usageFraction": fraction,
    "usageLabel": label,
    # For a gauge too narrow for the whole sentence, as the terminal shortens it.
    "usageShortLabel": short,
    "usedWords": used,
    "wordLimit": limit,
    "remaining": remaining,
    # Grouped here so the window prints a number rather than building one.
    "usedLabel": grouped(used),
    "limitLabel": grouped(limit),
    "remainingLabel": grouped(remaining),
    "resetsAt": snapshot.get("resetsAt"),
    # The reset date as the person reads dates (their bar clock, or locale).
    "resetsLabel": date_label(snapshot.get("resetsAt")) if snapshot.get("resetsAt") else "",
    "stale": usage.get("stale") is True,
    "usageError": str(usage.get("lastError") or ""),
    "plan": t("account.pro") if pro else t("account.free"),
    "licensed": pro,
    "licenseState": state,
    "licenseError": str(licence.get("lastError") or ""),
    "email": str(licence.get("userEmail") or "") if pro else "",
  }

def older_history(before=None, offset=None, query=None):
  """Read one history page, optionally from matches across the full archive."""
  params = {"limit": HISTORY_LIMIT}
  if before is not None:
    params["before"] = before
  if offset is not None:
    params["offset"] = offset
  if query:
    params["query"] = query
  error = t("common.notRunning")
  for path, _, _ in socket_paths():
    if not os.path.exists(path):
      continue
    try:
      history = call(path, "history_list", **params)
      try:
        devices = call(path, "audio_get").get("devices") or []
      except (OSError, ValueError, RuntimeError):
        devices = []
    except (OSError, ValueError, RuntimeError) as e:
      error = str(e) or error
      continue
    return {
      "ok": True,
      "history": history_rows(history.get("items") or [], devices, query),
      "historyTotal": history_total(history, {}),
      **history_page(history),
      # Every match, not only this page's. A daemon too old to search ignores
      # the query and sends its newest page with no count: none is reported,
      # so the window can say the search did not happen.
      **({"query": query, "matches": history.get("matches")} if query else {}),
    }
  return {"ok": False, "error": error}


def copy(text):
  # Through stdin: a long transcript can exceed the limit on one argument.
  import subprocess
  subprocess.run(["wl-copy"], input=text.encode(), timeout=10, check=False)


def copy_full(flag, value):
  """`--copy-last`, or `--copy-entry FOLDER`: copy the whole transcript the
  panel shows only a preview of."""
  if flag == "--copy-entry":
    if value:
      try:
        with open(os.path.join(value, "meta.json")) as source:
          meta = json.load(source)
      except (OSError, ValueError):
        meta = {}
      if meta.get("result"):
        copy(str(meta["result"]))
    return
  for path, _, _ in socket_paths():
    if not os.path.exists(path):
      continue
    try:
      last = call(path, "status").get("last") or {}
    except (OSError, ValueError, RuntimeError):
      continue
    if last.get("text"):
      copy(str(last["text"]))
    return


VALUED = ("--copy-entry", "--history-search", "--history-before", "--history-offset", "--view", "--fresh")


def arguments(argv):
  """Consume each valued flag's argument before reading the next flag."""
  tokens = iter(argv[1:])
  found = {}
  for flag in tokens:
    found[flag] = next(tokens, "") if flag in VALUED else True
  return found


_serving = None


def settings_parts(path, install, given):
  """Every part the Settings window shows, by name, and the install serving them (status_serve.py)."""
  return _sibling("status_serve").settings_parts(_serving, path, install, given, call=call, language=language,
                                                 history_limit=HISTORY_LIMIT)


def serve():
  """Read one JSON list of command-line flags per line and return one JSON reply; with
  --changed, also push each daemon change so the client need not poll (status_serve.py)."""
  global _serving
  module = _sibling("status_serve")
  _serving, stats_cache = module.Serving(socket_paths), []

  def answer(flags):
    if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags):
      raise ValueError(t("common.invalidStatusRequest"))
    output = run(["status.py", *flags], stats_cache=stats_cache, emit=False)
    return output if output is not None else {"ok": False, "error": t("common.noAnswer")}

  module.serve_requests(_serving, answer, lambda e: {"ok": False, "error": str(e) or type(e).__name__})


def main():
  if sys.argv[1:] == ["--serve"]:
    serve()
    return
  run(sys.argv)


def locale_metadata():
  code = language()
  return {"code": code, "direction": i18n.direction(code)}


def bar_snapshot(wrapper, unit, status, models, general, mics, microphone):
  """What the bar widget draws, and the first rows of the whole snapshot."""
  config = general.get("config") or {}
  options = general.get("options") or {}
  styles = writing_styles(options)
  style = ((config.get("linux") or {}).get("writingStyle") or styles[0]["value"]) if styles else ""
  return {
    "ok": True,
    "running": True,
    "cli": find_wrapper(wrapper)[0],
    "serviceUnit": unit,
    "ready": status.get("ready") is True,
    "phase": status.get("phase") or "",
    "processing": models.get("processing") or "",
    # Cloud plus each offline mode the daemon reports as ready to select.
    "processingOptions": named(models.get("processingOptions"), processing_label),
    "language": config.get("language") or "auto",
    "languageLabel": language_label(config.get("language") or "auto", options.get("languageLabel") or t("lang.auto")),
    "languages": named(options.get("languages"), language_label),
    "tone": config.get("tone") or "semi-formal",
    "tones": named(options.get("tones"), tone_label),
    # Empty from a daemon without styles, where Tone always applies.
    "writingStyle": style,
    "toneApplies": not styles or style in tone_styles(options, styles),
    "microphone": microphone,
    "microphones": mics,
    "last": last_dictation(status.get("last")),
    "locale": locale_metadata(),
  }


def run(argv, *, stats_cache=None, emit=True):
  global _session
  try:
    _session = i18n.bind(i18n.language())
    output = respond(argv, stats_cache)
  finally:
    _session = None
  if not emit:
    return output
  if output is not None:
    print(json.dumps(output))


def respond(argv, stats_cache):
  given = arguments(argv)
  for flag in ("--copy-last", "--copy-entry"):
    if flag in given:
      copy_full(flag, given[flag])
      return
  query = given.get("--history-search")
  paging = {}
  for flag in ("--history-before", "--history-offset"):
    if flag in given:
      value = given[flag]
      paging[flag[10:]] = int(value) if value.isdigit() else 0
  if paging or query is not None:
    return older_history(query=query, **paging)
  panel = "--panel" in given
  error = None
  for path, wrapper, unit in socket_paths():
    if not os.path.exists(path):
      continue
    try:
      if panel:
        status, wrapper, unit = call(path, "status", install=(wrapper, unit))
        models = call(path, "models_get", language=language())
        general = call(path, "general_get")
        audio = call(path, "audio_get")
      else:
        parts, wrapper, unit = settings_parts(path, (wrapper, unit), given)
        status, models, general, audio, shortcuts, vocabulary, history, words, account, stats = (
          parts[name] for name, _ in _sibling("status_serve").SNAPSHOT_PARTS)
    except (OSError, ValueError, RuntimeError) as e:
      error = str(e) or error
      continue
    mics, microphone, fallback_mic = microphones(audio)
    bar = bar_snapshot(wrapper, unit, status, models, general, mics, microphone)
    if panel:
      return bar
    return {
      **bar,
      "offlineSwitch": offline_notice(models.get("offlineSwitch")),
      "configuration": configuration(general, models, audio, shortcuts, vocabulary, bar, fallback_mic),
      "desktopPaused": shortcuts.get("desktop_paused"),
      "history": history_rows(history.get("items") or [], audio.get("devices") or []),
      "historyTotal": history_total(history, general),
      **history_page(history),
      "vocabulary": vocabulary_rows(words),
      "account": account_summary(account),
      "stats": usage_stats(stats, cached=stats_cache),
    }
  cli, unit = idle_install()
  return {"ok": True, "running": False, "error": error or t("common.notRunning"),
          "cli": cli, "serviceUnit": unit, "locale": locale_metadata()}


if __name__ == "__main__":
  main()
