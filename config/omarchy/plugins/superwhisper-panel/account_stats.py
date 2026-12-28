"""Format the Account tab's usage figures and calendar labels."""
import datetime
import json
import math
import os
import re
from pathlib import Path


# iOS Stats.typingWordsPerMinute, so time saved agrees across platforms.
TYPING_WPM = 40
GRID_WEEKS = 52


def spoken_label(ms, *, t):
  """iOS durationText: seconds under a minute, minutes under an hour, then both."""
  seconds = int(round(ms / 1000))
  if seconds < 60:
    return t("time.short.seconds", count=seconds)
  if seconds < 3600:
    return t("time.short.minutes", count=seconds // 60)
  return t("time.short.hoursMinutes", hours=seconds // 3600, minutes=seconds // 60 % 60)


def saved_label(ms, *, tn):
  """iOS approximateSaved: one unit, written out."""
  minutes = int(round(ms / 60000))
  if minutes >= 60:
    return tn("time.hours", int(round(minutes / 60)), group=False)
  return tn("time.minutes", max(minutes, 1), group=False)


def bar_clock_format():
  """The Omarchy bar clock's format, in Qt's notation, if there is one."""
  config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
  try:
    shell = json.loads((config / "omarchy" / "shell.json").read_text())
  except (OSError, ValueError):
    shell = None
  found = []

  def walk(node):
    if isinstance(node, dict):
      if node.get("id") == "omarchy.clock" and isinstance(node.get("format"), str):
        found.append(node["format"])
      for value in node.values():
        walk(value)
    elif isinstance(node, list):
      for value in node:
        walk(value)

  walk(shell)
  return found[0] if found else None


def locale_format(item):
  """A format the locale writes, as nl_langinfo gives it."""
  import locale
  try:
    previous = locale.setlocale(locale.LC_TIME)
    locale.setlocale(locale.LC_TIME, "")
    try:
      return locale.nl_langinfo(item)
    finally:
      locale.setlocale(locale.LC_TIME, previous)
  except (locale.Error, AttributeError):
    return ""


def twelve_hour_clock():
  """Whether times read on a 12-hour clock: as the Omarchy bar's clock is set,
  which is the setting someone chose, or else as the locale writes them."""
  found = bar_clock_format()
  if found:
    # In Qt's format AP, ap, A or a is the AM/PM marker and quoted text is literal.
    return "a" in re.sub(r"'[^']*'", "", found).lower()
  import locale
  try:
    previous = locale.setlocale(locale.LC_TIME)
    locale.setlocale(locale.LC_TIME, "")
    try:
      written = locale.nl_langinfo(locale.T_FMT)
    finally:
      locale.setlocale(locale.LC_TIME, previous)
  except (locale.Error, AttributeError):
    return False
  return any(code in written for code in ("%I", "%l", "%r", "%p"))


# Qt's date fields as strftime writes them; time fields are left out.
QT_DATE = {"dddd": "%A", "ddd": "%a", "dd": "%d", "d": "%-d", "MMMM": "%B", "MMM": "%b",
           "MM": "%m", "M": "%-m", "yyyy": "%Y", "yy": "%y"}
QT_FIELD = re.compile(r"'[^']*'|dddd|ddd|dd|d|MMMM|MMM|MM|M|yyyy|yy|hh|h|HH|H|mm|m|ss|s|zzz|z|AP|ap|A|a|t|ww|w")


def date_format():
  """How the person reads a date, as strftime writes it: the date part of the
  Omarchy bar's clock (ddd d MMM gives Sat 24 Oct), or else the locale's."""
  qt = bar_clock_format()
  if qt:
    out = []
    pos = 0
    for match in QT_FIELD.finditer(qt):
      out.append(qt[pos:match.start()].replace("%", "%%"))
      field = match.group()
      # A quoted literal, a time or a week number goes, with what joins it.
      out.append(QT_DATE.get(field, "\0"))
      pos = match.end()
    out.append(qt[pos:].replace("%", "%%"))
    written = "".join(out)
    # The separators a removed field leaves collapse, with none left at either end.
    written = re.sub(r"[\s:.,]*\x00[\s:.,]*", " ", written)
    written = re.sub(r"\s+", " ", written).strip(" :.,/-")
    if "%" in written:
      return written
  written = locale_format(__import__("locale").D_FMT)
  return written or "%Y-%m-%d"


def date_label(at, *, language, t):
  """A moment, given in seconds, as the person reads a date."""
  try:
    date = datetime.datetime.fromtimestamp(int(at))
    pattern = date_format()
    if language() != "en":
      def calendar_name(match):
        field = match[0]
        if field == "%b":
          name = t(f"calendar.month.{date.month}")
        elif field == "%B":
          name = t(f"calendar.monthFull.{date.month}")
        elif field == "%a":
          name = t(f"calendar.weekdayShort.{date.weekday()}")
        elif field == "%A":
          name = t(f"calendar.weekday.{date.weekday()}")
        else:
          return field
        return name.replace("%", "%%")

      pattern = re.sub(r"%(?:[bBaA]|%)", calendar_name, pattern)
    return date.strftime(pattern)
  except (TypeError, ValueError, OverflowError, OSError):
    return ""


def hour_label(hour, twelve, *, t, number, axis=False):
  """An hour of the day as the clock reads: 9 PM, or 21:00."""
  if twelve:
    return t("calendar.pattern.hour12", hour=hour % 12 or 12, period=t("calendar.am") if hour < 12 else t("calendar.pm"))
  return number(f"{hour:02d}") if axis else number(f"{hour:02d}") + ":" + number("00")


def usage_stats(stats, twelve=None, *, t, tn, grouped, number, mode_label):
  """None with nothing counted yet, so the section stays hidden. An older
  daemon counted from History alone, and says `enabled` false with it off."""
  if not isinstance(stats, dict) or not stats.get("enabled") or not stats.get("dictations"):
    return None
  try:
    today = datetime.date.fromisoformat(str(stats.get("today")))
  except ValueError:
    return None
  words = int(stats.get("words") or 0)
  spoken = int(stats.get("spokenMs") or 0)
  by_day = {}
  for d in stats.get("days") or []:
    try:
      by_day[datetime.date.fromisoformat(str(d.get("date")))] = int(d.get("words") or 0)
    except ValueError:
      continue
  active = {day for day, count in by_day.items() if count > 0}

  def words_between(first, last):
    return sum(count for day, count in by_day.items() if first <= day <= last)

  this_week = words_between(today - datetime.timedelta(days=6), today)
  last_week = words_between(today - datetime.timedelta(days=13), today - datetime.timedelta(days=7))
  change = ""
  if last_week > 0:
    percent = round(abs(this_week - last_week) * 100 / last_week)
    change = t("stats.weekChange", arrow="↑" if this_week >= last_week else "↓", percent=number(999) + "+" if percent > 999 else percent)
  # A streak still counts on a day not yet dictated in.
  day = today if today in active else today - datetime.timedelta(days=1)
  streak = 0
  while day in active:
    streak += 1
    day -= datetime.timedelta(days=1)

  if twelve is None:
    twelve = twelve_hour_clock()
  figures = [{"id": "words", "label": tn("stats.words", words), "value": grouped(words), "unit": tn("stats.wordUnit", words), "note": change},
             {"value": grouped(stats["dictations"]), "unit": tn("stats.dictationUnit", stats["dictations"]), "note": ""},
             {"value": spoken_label(spoken, t=t), "unit": t("stats.spoken"), "note": ""}]
  if spoken >= 60000:
    figures.append({"id": "wpm", "value": number(round(words * 60000 / spoken)), "unit": t("stats.wpm"), "note": ""})
  if streak >= 2:
    figures.append({"value": number(streak), "unit": t("stats.streak"), "note": ""})

  # A column a week, Monday on top; level 1-4 is the square root of words over the busiest day's, -1 is to come.
  start = today - datetime.timedelta(days=today.weekday() + 7 * (GRID_WEEKS - 1))
  busiest = max([by_day.get(start + datetime.timedelta(days=i), 0) for i in range(GRID_WEEKS * 7)] + [1])
  grid, months, day_words, shown = [], [], [], None
  for i in range(GRID_WEEKS * 7):
    day = start + datetime.timedelta(days=i)
    count = by_day.get(day, 0)
    day_words.append(-1 if day > today else count)
    grid.append(-1 if day > today else (math.ceil(math.sqrt(count / busiest) * 4) if count > 0 else 0))
    if i % 7 == 0:
      # A month is named over its first week, or the final week when it began there mid-week.
      label_day = today if i // 7 == GRID_WEEKS - 1 and today.month != day.month else day
      months.append(t(f"calendar.month.{label_day.month}") if shown is not None and label_day.month != shown else "")
      shown = label_day.month

  hours = [int(h or 0) for h in (stats.get("hours") or [])][:24]
  hours += [0] * (24 - len(hours))
  top = max(hours + [1])
  typing = words * 60000 / TYPING_WPM
  longest = max(typing, spoken, 1)
  modes = [m for m in stats.get("modes") or [] if m.get("name")][:3]
  most = max([int(m.get("dictations") or 0) for m in modes] + [1])
  since = stats.get("since")
  begun = datetime.date.fromtimestamp(since) if isinstance(since, (int, float)) else today
  month = t(f"calendar.month.{begun.month}")
  begun_label = (t("calendar.pattern.monthDay", month=month, day=begun.day) if begun.year == today.year
                 else t("calendar.pattern.full", month=month, day=begun.day, year=number(begun.year)))
  saved = saved_label(typing - spoken, tn=tn) if typing - spoken >= 30000 else ""
  figures.append({"value": "", "unit": t("stats.since", date=begun_label), "note": ""})
  return {
    "saved": saved,
    "figures": figures,
    "grid": grid,
    "start": start.isoformat(),
    "dayWords": day_words,
    "months": months,
    "typing": spoken_label(typing, t=t),
    # Shown on hover wherever typing time is used.
    "typingNote": t("stats.typingNote", wpm=TYPING_WPM),
    "speaking": spoken_label(spoken, t=t),
    "typingFraction": typing / longest,
    "speakingFraction": spoken / longest,
    "hours": [h / top for h in hours],
    "busiest": hour_label(hours.index(max(hours)), twelve, t=t, number=number) if max(hours) > 0 else "",
    # Under the hours, every sixth.
    "hourLabels": [hour_label(h, twelve, t=t, number=number, axis=True) for h in (0, 6, 12, 18)],
    # By processing mode; with only one there is nothing to compare, so modeSummary names it.
    "modes": [{"name": mode_label(str(m["name"])), "count": grouped(int(m.get("dictations") or 0)),
               "dictations": int(m.get("dictations") or 0),
               "fraction": int(m.get("dictations") or 0) / most} for m in modes] if len(modes) > 1 else [],
    "modeSummary": t("stats.oneMode", mode=mode_label(modes[0]["name"])) if len(modes) == 1 else "",
  }
