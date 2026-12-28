"""What `status.py --serve` keeps between Settings requests.

The helper Settings runs holds the daemon's status subscription, the parts of
the last snapshot and the counts they were read at, so a client that asks with
--changed reads again only what changed and sleeps in between. status.py loads
this file beside itself only for the Settings window; the bar never does.
"""
import json
import os
import socket
import sys
from pathlib import Path

READ_BYTES = 65536
# The snapshot's parts as the daemon's settings_snapshot names them, each with
# the command that answers it on its own and the count it is read again by.
# The daemon embeds this same file (app/src/revisions.rs), so the two agree. The
# application owns it: it sits in the app's assets, two levels above this plugin
# (assets/omarchy-plugin/superwhisper-panel), where every install links the plugin from.
_CONTRACT = json.loads((Path(__file__).resolve().parents[2] / "snapshot-contract.json").read_text(encoding="utf-8"))
SNAPSHOT_PARTS = tuple((part["name"], part["command"]) for part in _CONTRACT["parts"])
# The first ones are needed; a daemon too old to answer one of the rest leaves that tab empty.
REQUIRED_PARTS = _CONTRACT["requiredParts"]
# The count each part is read again by; status and models have none and are read every time.
PART_COUNTS = {part["name"]: part["count"] for part in _CONTRACT["parts"] if part["count"] is not None}
# The Settings views that show the AirPods rows, which cost the daemon a D-Bus probe to fill.
POD_VIEWS = ("settings",)


class Serving:
  """What a --serve helper keeps between requests: the parts last read and the
  counts they were read at, and the daemon's pushes for a client that asks
  only for what changed (--changed)."""

  def __init__(self, socket_paths):
    self.socket_paths = socket_paths
    self.path = None
    self.revisions = {}
    self.parts = {}
    self.legacy = set()
    # The path the request being answered found without settings_snapshot, if any.
    self.marked = None
    # The daemon turned the subscription away (every slot taken): the client polls instead.
    self.refused = False
    self.pushes = None
    self.pushed = b""
    self.inotify = None

  def watched(self):
    return [fd for fd in (self.pushes.fileno() if self.pushes else None, self.inotify) if fd is not None]

  def follow(self, path):
    """Hold the daemon's status subscription, or watch for its socket while none answers."""
    if self.pushes is not None or self.refused:
      return
    if path is not None:
      pushes = socket.socket(socket.AF_UNIX)
      try:
        pushes.settimeout(2)
        pushes.connect(path)
        pushes.sendall(b'{"version":1,"command":"subscribe"}\n')
        pushes.setblocking(False)
        self.pushes, self.pushed = pushes, b""
        self.close_inotify()
        # A path found without settings_snapshot before this subscription may only have
        # answered one error; it is asked for settings_snapshot again on the next request.
        if path != self.marked:
          self.legacy.discard(path)
        return
      except OSError:
        pushes.close()
    if self.inotify is None:
      self.inotify = runtime_watch(self.socket_paths())

  def followed(self, running):
    """Whether the client may wait for a push instead of asking again on a timer:
    a running daemon pushes only once subscribed, and only one with
    settings_snapshot pushes every change shown; a stopped one is noticed
    only through a working watch for its socket. That watch sees a socket
    created, so a socket already there that does not answer is asked again on
    the timer."""
    if running:
      return self.pushes is not None and self.path not in self.legacy and not self.refused
    return self.inotify is not None and not any(os.path.exists(path) for path, _, _ in self.socket_paths())

  def close_inotify(self):
    if self.inotify is not None:
      os.close(self.inotify)
      self.inotify = None

  def read(self, ready):
    """The pushes that arrived on `ready` descriptors: each status line, or a
    note that the daemon went or a socket appeared, for the client to read again."""
    pushed = []
    if self.inotify is not None and self.inotify in ready:
      # A watch that no longer works is let go; the next request sets one again.
      self.close_inotify()
      pushed.append({"daemon": "appeared"})
    if self.pushes is not None and self.pushes.fileno() in ready:
      try:
        chunk = self.pushes.recv(READ_BYTES)
      except BlockingIOError:
        chunk = None
      except OSError:
        chunk = b""
      if chunk == b"":
        self.pushes.close()
        self.pushes = None
        self.legacy.clear()
        pushed.append({"daemon": "stopped"})
      elif chunk:
        self.pushed += chunk
        *lines, self.pushed = self.pushed.split(b"\n")
        for line in lines:
          try:
            status = json.loads(line)
          except ValueError:
            continue  # a line that is not JSON says nothing the next snapshot does not
          if isinstance(status, dict) and "error" in status:
            self.refused = True
            self.pushes.close()
            self.pushes = None
          pushed.append(status)
          if self.refused:
            break
    return pushed


def runtime_watch(paths):
  """An inotify descriptor woken when a control socket (or its directory) is created, or None."""
  try:
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
  except (OSError, AttributeError):
    return None
  if fd < 0:
    return None
  created = 0x100 | 0x80  # IN_CREATE | IN_MOVED_TO
  watched = False
  for path, _, _ in paths:
    directory = os.path.dirname(path)
    target = directory if os.path.isdir(directory) else os.path.dirname(directory)
    watched = libc.inotify_add_watch(fd, os.fsencode(target), created) >= 0 or watched
  if not watched:
    os.close(fd)
    return None
  return fd


def settings_parts(serving, path, install, given, *, call, language, history_limit):
  """Every part the Settings window shows, by name, and the install serving them:
  from one settings_snapshot when the daemon has it, else command by command.
  With --changed, a part whose count has not moved since it was last read is not read again.
  `serving` is the --serve helper's state, or None for a helper run once per read."""
  # A helper run once per read is polled with every part, as it always was.
  include_pods = serving is None or given.get("--view") in (None, *POD_VIEWS)
  cached = serving if serving is not None and "--changed" in given and serving.path == path else None

  def own(names):
    """The parts in `names` read with their own commands, as a daemon from before settings_snapshot answers them."""
    nonlocal install
    parts = {}
    for index, (name, command) in enumerate(SNAPSHOT_PARTS):
      if name not in names:
        continue
      params = {}
      if command == "models_get":
        params["language"] = language()
      elif command == "audio_get" and include_pods:
        params["includePods"] = True
      elif command == "history_list":
        params["limit"] = history_limit
      if command == "status":
        parts[name], *install = call(path, command, install=install)
        continue
      try:
        parts[name] = call(path, command, **params)
      except (OSError, ValueError, RuntimeError):
        if index < REQUIRED_PARTS:
          raise
        parts[name] = {}
    return parts

  if path not in (serving.legacy if serving else ()):
    known = {}
    if cached is not None:
      fresh = set(given.get("--fresh", "").split(","))
      known = {key: value for key, value in cached.revisions.items() if key not in fresh}
    try:
      reply, *install = call(path, "settings_snapshot", install=install, known=known,
                             includePods=include_pods, language=language(), limit=history_limit)
    except RuntimeError:
      # A daemon from before settings_snapshot refuses it, and is asked command by command.
      if serving is not None:
        serving.legacy.add(path)
        serving.marked = path
    else:
      parts = dict(cached.parts) if cached is not None else {}
      parts.update(reply.get("parts") or {})
      # A part this helper names that the daemon never sent is read with its own command rather than shown empty.
      parts.update(own({name for name, _ in SNAPSHOT_PARTS} - parts.keys()))
      failed = {PART_COUNTS.get(name, name) for name, part in parts.items() if not isinstance(part, dict) or "error" in part}
      if serving is not None:
        # A part that failed is read again next time, by forgetting the count that would skip it.
        serving.path, serving.parts = path, parts
        serving.revisions = {key: value for key, value in (reply.get("revisions") or {}).items() if key not in failed}
      return checked_parts(parts), *install
  if serving is not None:
    # Its status pushes are still followed; it sends no counts, so every part is read on each.
    serving.path, serving.parts, serving.revisions = path, {}, {}
  return own({name for name, _ in SNAPSHOT_PARTS}), *install


def checked_parts(parts):
  """A needed part that failed fails the snapshot, as its own command would; any other is left empty."""
  answer = {}
  for index, (name, _) in enumerate(SNAPSHOT_PARTS):
    part = parts[name]
    if not isinstance(part, dict) or "error" in part:
      if index < REQUIRED_PARTS:
        raise RuntimeError(str(part.get("error") if isinstance(part, dict) else name))
      part = {}
    answer[name] = part
  return answer


def serve_requests(serving, answer, failed):
  """Read one JSON list of command-line flags per line from stdin and write one
  JSON reply per line. `answer(flags)` makes the reply; `failed(error)` the one
  for a request that could not be answered. A client that asks with --changed
  is also sent a {"push": ...} line whenever the daemon pushes a change, or
  stops or starts, and its reply says whether it may wait for one (followed)."""
  import select
  pending = b""
  while True:
    ready, _, _ = select.select([0, *serving.watched()], [], [])
    for pushed in serving.read(ready):
      sys.stdout.write(json.dumps({"push": pushed}) + "\n")
      sys.stdout.flush()
    if 0 not in ready:
      continue
    chunk = os.read(0, READ_BYTES)
    if not chunk:
      return
    pending += chunk
    *lines, pending = pending.split(b"\n")
    for line in lines:
      try:
        flags = json.loads(line)
        serving.marked = None
        output = answer(flags)
        if "--changed" in flags and isinstance(output, dict):
          # Subscribed or watching first, so the reply says what this helper will really push.
          running = output.get("running") is True
          serving.follow(serving.path if running else None)
          output["followed"] = serving.followed(running)
        reply = json.dumps(output)
      except Exception as e:  # one bad request must not end the helper
        reply = json.dumps(failed(e))
      sys.stdout.write(reply + "\n")
      sys.stdout.flush()
