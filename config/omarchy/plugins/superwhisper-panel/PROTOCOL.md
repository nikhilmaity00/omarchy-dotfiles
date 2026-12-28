# The contract this panel reads

The full daemon protocol, for building your own UI, is in
[docs/CONTROL_PROTOCOL.md](../../../../docs/CONTROL_PROTOCOL.md).

The panel is a client. It talks to a running Superwhisper daemon two ways, and
holds no product knowledge of its own: every list it offers is named by the
daemon, so adding a language or a processing mode needs no change here.

## Control socket

A newline-delimited JSON socket. `status.py` finds it at
`$SUPERWHISPER_RUNTIME/control.sock`, else `$XDG_RUNTIME_DIR/superwhisper/control.sock`,
else the same under `superwhisper-dev`. Send `{"version":1,"command":"<name>"}\n`
and read one JSON line back. A reply carrying `error` is a failure.

| Command | The panel reads |
|---|---|
| `status` | `ready`, `phase`, `last` (`text`, `createdAt`, `audio_seconds`, `release_to_text_ms`, `voiceModelID`, `languageModelID`, `language`, `delivery`) |
| `models_get` | `processing`, and `processingOptions` — `{value,label}` for cloud plus every offline mode whose models are present |
| `general_get` | `config.language`, `config.tone`, `config.linux.writingStyle`, `config.linux.customInstructions`, `config.rewriteLevel`, and `options` with `languages`, `tones`, `writingStyles`, and `rewriteLevels` as `{value,label}`, plus `toneStyles`, the style values that use the Tone in the current mode, `languageLabel`, the configured language named even when the current mode cannot use it, and `offlineModel`; `customInstructionsPreview`, one line of the instructions cut to 40 characters, empty without any |
| `audio_get` | `config.useDefaultInputDevice`, `config.audioInputDeviceId`, and `devices` (`name`, `description`, `availability`, `ignored`). Settings sends `includePods: true` for `pods` (`running`, `connected`) and the optional `airpodsNoise` row metadata (`help`, `options`). The bar omits it. |
| `history_list` | `items` (`timestamp`, `metaPath`, `audioPath`, `metadata`), `total`, `limit`, `more` — sent with `limit` and, for an older page, `before` |
| `history_stats` | From `recording_stat_lines` in `database/superwhisper.sqlite` beside `recordings`, a row per dictation History saved, never deleted when one is deleted or expires, as the macOS, Windows and iOS apps keep theirs: `enabled` (always true; false from a daemon before the table, with history off), `dictations`, `words`, `spokenMs`, `since`, `today` (the local day), `days` (`date`, `words`, `dictations` for each local day of the last year with a dictation), `hours` (24 counts by local hour) and `modes` (`name`, `dictations`: each processing mode, Cloud, Offline or Offline Lite, from the voice model a dictation used), failures and transcribed files left out. `status.py` shapes them into the snapshot's `stats`, or `null` with nothing counted |

Both offline modes offer the same language list. `options.offlineModel` is null
in Cloud. For an offline route it reports `voiceModelID`, `name`, `language`,
`source`, `ready`, and `fallback`. Sources are `configured`, `desktop`,
`detect`, and `unsupported`. `fallback` is true when an eligible model is
serving while the preferred route is unavailable.

## The bar's snapshot

The bar widget draws `running`, `cli`, `serviceUnit`, `ready`, `phase`, `last`,
and the processing, language, tone and microphone choices with their options.
`writingStyle` is `message`, `voice` (As spoken) or `custom`. It is empty from a
daemon released before styles. `toneApplies` says whether that style uses the
Tone in this mode, and the widget leaves out its Tone row when it is false. It
comes from `options.toneStyles`; a daemon released before that list uses the
Tone for its first style only, and one from before styles always does.
`status.py --panel` prints those alone, from `status`, `models_get`,
`general_get` and `audio_get`, and the widget asks for that on every refresh.
`status.py` with no flag prints the whole snapshot, which starts with the same
fields and adds the tabs of the settings window.

Both snapshots carry `locale` with the resolved language `code` and `direction`
(`ltr` or `rtl`), including when the daemon is stopped. The catalog translates
labels, help, and displays. Unknown daemon option ids keep the supplied text.
Clients use the original ids, option values, and commands for behavior.

## Configuration / General

Each configuration group has a stable `id` and a localized `group` heading.
Shortcut rows include their effective `chords` and, when Omarchy owns them,
`managed: true`. Use `bound` to determine whether the desktop registered a
shortcut. Editable shortcuts include `rowHelp`, the help without the shared
shortcut footer. The microphone row's optional `deviceLabel` gives the name
of the default input without the surrounding label.

The Processing row's missing-mode option carries `[["models", "select", mode,
"--prepare"]]` in `download` when `models_get` exposes `downloadProgress`. This
selects the mode and queues its required models in one daemon request. When
talking to an older daemon that omits `downloadProgress`, `download` falls back
to `[["models", "select", mode], ["models", "prepare"]]` so selecting and
starting the download still work. While work is active or queued for the
selected mode, `models_get.downloadProgress` provides the Processing row's
`progress` object. Requirements and progress follow the preferred route for the
configured speech language, even while an installed fallback can serve.
The `models_get` request accepts an optional `language` for localized `downloadProgress` labels.
It carries `fraction`, `activeId` (the active missing model id, or null when only
queued), `doneBytes`, `totalBytes`, and per-model `models`. The localized
`bytesLabel` formats bytes done and total for display, for example
`500 MB / 2.0 GB`.
Its `state` is `downloading`, `waiting`, `verifying`, or `extracting`. The localized
`label` describes the stage. During a measured transfer, `bytesPerSec` is the
active rate, `etaSeconds` estimates time for the active and queued missing
models, and `detail` formats both for display. Without a measured transfer
the two estimates are null and `detail` is empty. When no selected-mode download
is active or queued, `models_get.downloadProgress` is null. Older daemons may omit
the field, in which case the panel provides only `fraction`, `label`, and `models`.

## History, a page at a time

`history_list` takes optional `offset`, `limit` and `before`, and answers with
`{items, total, offset, limit, more}`: dictations newest first, `limit` of them
(50 when none is named, clamped to 1–500) from `offset`, counted among those
whose timestamp is below `before` when that is given. `total` counts every
saved dictation; `more` says whether anything older than the page is left.

The snapshot carries the newest page: `history` (up to 200 rows), the true
`historyTotal`, `historyMore`, and `historyCursor`, the page's oldest timestamp.
`status.py --history-before <historyCursor>` prints the next page alone —
`{ok, history, historyTotal, historyMore, historyCursor}` — which the window
appends when its list nears the end; `--history-offset N` asks by position
instead. The window pages by timestamp, so a dictation made or deleted between
pages moves nothing, and each two-second refresh replaces only the newest page,
keeping the older pages it already drew.

A transcript is carried as a preview: `last.text` up to 2,000 characters and
each history row's `text` up to 4,000, with `truncated` true when there is more.
`status.py --copy-last` copies the whole last dictation, and
`status.py --copy-entry <folder>` a history row's whole transcript, piping it
to `wl-copy`.

A failed dictation is kept in History with the audio it captured: its
metadata has an empty `result` (as the macOS app stores one) and the reason in
`linux.error`. Its row has `failed` true, an empty `text` and `error`; every
other row has `failed` false and `error` empty. The window lists it as
"Failed: <error>" in the error color, never as a transcript, and its copy
action has nothing to copy. **R** retries it: `superwhisper history retry
<timestamp>` (`history_retry`) transcribes the recording again with the current
mode, without pasting, and on success the transcript replaces the failure; a
row that did not fail is refused. The bar panel's mode line does not show it.

A daemon released before paging ignores all three parameters and sends its
newest 50 with no `limit`. `historyMore` is then false and no further page is
asked for; `historyTotal` still counts every dictation (from `total`, or, older
still, `general_get`'s `history.entries`).

## Searching and playing history

`history_list` also takes `query`: only dictations whose transcript contains it,
ignoring case, are listed and paged, read from all of history rather than the
pages a window holds. The answer adds `query` and `matches`, the count of every
match (older than `before`, when that is given). `status.py --history-search
TEXT` prints the first page of matches in the snapshot's row shape —
`{ok, query, matches, history, historyTotal, historyMore, historyCursor}` — and
with `--history-before <historyCursor>` the next. A daemon released before
search ignores `query`; `matches` is then missing and nothing further is asked.
A matched row whose first match lies past the 4,000-character preview carries
the text around that match instead, starting with "…" (`truncated` stays true,
so copying still copies the whole transcript).

Each history row carries `audio` (whether its recording was kept) and
`durationMs`. `history play TIMESTAMP [--from SECONDS] [--speed N]` plays that
recording and exits at its end. It keeps no state: the window pauses by
stopping it and seeks by starting it again from another point, counting the
position itself from when it started.

`processingOptions` and `options` exist so the panel holds no copy of the
daemon's lists. Before them the panel imported Superwhisper's own Python module
by relative path, which only resolved when the plugin sat inside the installed
tree.

## Which install to act on

A release install and a development one run different services, own different
sockets and are driven by different wrappers. `status.py` reports the pair
belonging to the daemon that answered it, and the panel uses those rather than
assuming a release install:

| Field | Meaning |
|---|---|
| `cli` | The wrapper to run commands through, e.g. `~/.local/bin/superwhisper` |
| `serviceUnit` | The unit to start or stop, e.g. `superwhisper.service` |

Both are reported even when nothing is running, named after whichever install is
present on disk, so the panel still has something to start. Acting on the wrong
install is what produces a bare `No such file or directory (os error 2)` from a
binary that was never started.

## Command line

Through the reported `cli`, for changes and for opening settings:

| Action | Command |
|---|---|
| Processing mode | `models select <offline\|offline_lite\|cloud>` |
| Language | `general set language '"<id>"'` |
| Realtime | `general set realtimeOutput <true\|false>` |
| Tone | `general set tone '"<id>"'` |
| Style | `general set linux.writingStyle '"<message\|voice\|custom>"'` |
| Custom instructions | `general set linux.customInstructions --stdin`, with the JSON string on standard input |
| Polish | `general set rewriteLevel '"<light\|standard\|heavy>"'` |
| Microphone | `audio select <device>` |
| Settings | `settings [pane]` |
| Play a dictation | `history play <timestamp> [--from <seconds>] [--speed <n>]` |

The service is started and stopped with `systemctl --user start|stop <serviceUnit>`
(the panel's on/off switch); the switch settles once a snapshot reports
`running` as asked.
Copying the last dictation uses `wl-copy`.

## Compatibility

Adding fields is safe and the panel ignores what it does not read. Removing or
renaming any field above, or any command, is a breaking change for this panel.
`tests/status_contract.py` pins the whole shape against `tools/fake-daemon.py`,
so a contributor can check it without an install.

The optional `processing.installedLabel` row field gives the on-disk size of
the selected mode's installed models. Choice rows may supply `optionHelp`
by option value, including the `playback` help for Muffle. When it has text for
the selected value, show that instead of `help`.

The General group includes `writingStyle` (Style) when `general_get.options`
has `writingStyles`, and `rewriteLevel` (Polish) when it has `rewriteLevels`
and Processing is Cloud. Both follow Tone. The first option is the default.
Tone and Polish carry `requires` for the styles in `options.toneStyles`, so As
spoken hides them, and Custom does where it runs. `requires.value` is one value, or a
list when several values show the row. A daemon released before these options has neither row, and Tone always
shows. Style's `optionHelp` describes each style, and its `help` repeats the
text for the selected one.

A daemon that offers the `custom` style also gives the `customInstructions`
row where Custom runs: when `options.toneStyles` leaves `custom` out, as on
Cloud and in a legacy pair of an offline voice with S1-Language. The row
requires that style. Its `control` is `editor`:
`display` is the daemon's `customInstructionsPreview`, `value` is all of it, and the command in
`set` reads the new JSON string from standard input, so that the text never
reaches a process list. A client without a text editor shows `display` alone.

The General group includes the optional `realtime` switch when
`general_get.options.realtimeAvailable` is true. It follows Processing
and reflects `config.realtimeOutput`. The daemon reports access through
`options.realtimeAccess` and includes `options.realtimeHelp` for terminal
clients. The status helper translates the label and help for its locale.

Switch rows may carry a `disabled` boolean, which defaults to false.
A disabled switch still reports its On and Off options, current value,
and help. It has an empty `set` list and cannot be changed by the client.

When `stats` is present, optional `start` is the ISO date of the first grid
cell. `dayWords` parallels `grid` and contains each day's word count, or
`-1` for future days. Older snapshots may omit both fields.
