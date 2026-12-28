"""Desktop locale resolution and formatting, also loadable by path under python -I."""

import json
import os
from functools import lru_cache
from stat import S_ISREG
# _thread, dataclass-free and logging on demand: the bar starts status.py afresh on every refresh.
from _thread import allocate_lock as Lock


CATALOGS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "i18n")
OMARCHY_REGISTRY = "default/i18n/locales.json"
PSEUDO = {"pseudo": False, "pseudo-rtl": True}
PSEUDO_PADDING_PERCENT = 40
# The POSIX [:space:] set that omarchy-language strips with tr -d.
LANGUAGE_FILE_SPACE = dict.fromkeys(map(ord, " \t\n\v\f\r"))
GROUP_SIZE = 3
# CLDR groups these locales in twos above the final three digits ("12,34,567").
INDIAN_GROUPING = ("bn", "hi", "ta")
INDIAN_GROUP_SIZE = 2
TEMPLATE_CACHE_SIZE = 1024
ACCENTS = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "àƀçďëƒğħïĵķľɱñôþɋřšŧüṽŵẋÿžÀƁÇĎËƑĞĦÏĴĶĽṀÑÔÞɊŘŠŦÜṼŴẊŸŽ",
)
_LOCK = Lock()
_INVALID = object()
_READ_FAILED = object()
_WARNED = False
_LOCALES = None
_LANGUAGE_FILES = {}
_CATALOG_FILES = {}


# A plain class rather than a dataclass, for the same startup cost.
class _Parsed:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


def _log():
    # Imported only to warn: the Omarchy bar starts status.py afresh on every refresh.
    import logging
    return logging.getLogger(__name__)


def _locales():
    global _LOCALES
    if _LOCALES is None:
        with _LOCK:
            if _LOCALES is None:
                with open(os.path.join(CATALOGS, "locales.json"), encoding="utf-8") as source:
                    _LOCALES = json.load(source)
    return _LOCALES


# Sample input: zh-CN aliases ["zh", "zh-SG", "zh-Hans"] give "zh" => {"": "zh-CN", "SG": "zh-CN", "HANS": "zh-CN"}.
@lru_cache(maxsize=1)
def _tag_aliases():
    groups = {}
    for code, locale in _locales().items():
        for alias in locale.get("aliases", ()):
            base, _, subtag = alias.partition("-")
            groups.setdefault(base, {})[subtag.upper()] = code
    return groups


def __getattr__(name):
    if name == "LOCALES":
        return _locales()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _cached_read(path, cache, parse):
    with _LOCK:
        try:
            stat = os.stat(path) if isinstance(path, str) else path.stat()
        except OSError:
            # A missing file is the normal fallback case, so it is not logged.
            cache.pop(path, None)
            return None
        if not S_ISREG(stat.st_mode):
            cache.pop(path, None)
            return None
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = cache.get(path)
        retry = False
        if cached is not None and cached[0] == stamp:
            _, state = cached
            if isinstance(state, _Parsed):
                return state.value
            if state is _INVALID:
                return None
            retry = True
        # A read failure is retried because chmod keeps mtime and size, but it is logged once.
        try:
            if isinstance(path, str):
                with open(path, "rb") as source:
                    contents = source.read()
            else:
                contents = path.read_bytes()
        except OSError as error:
            if not retry:
                _log().warning("cannot read i18n file %s: %s", path, error)
            cache[path] = (stamp, _READ_FAILED)
            return None
        try:
            result = parse(contents)
        except (UnicodeError, ValueError, RecursionError) as error:
            _log().warning("ignoring invalid i18n file %s: %s", path, error)
            cache[path] = (stamp, _INVALID)
            return None
        cache[path] = (stamp, _Parsed(result))
        return result


# Sample input: b"de\n", the first line of ~/.config/omarchy/language.
def _first_line(path):
    return _cached_read(path, _LANGUAGE_FILES, lambda data: data.partition(b"\n")[0].decode("utf-8"))


def _shipped(code):
    return code == "en" or bool(code) and _locales().get(code, {}).get("ship") is True


# Sample input: "sr_RS.UTF-8@latin" gives "sr_RS".
def _without_suffix(tag):
    return tag.strip().split(".", 1)[0].split("@", 1)[0]


# Sample input: "zh_Hant_TW.UTF-8" gives "zh-TW".
def map_tag(tag):
    tag = _without_suffix(tag).replace("_", "-")
    if not tag.isascii():
        return None
    base, _, suffix = tag.partition("-")
    base = base.lower()
    if not base or base == "en":
        return base or None
    suffix = suffix.upper()
    locales = _locales()
    exact = f"{base}-{suffix}"
    if exact in locales:
        return exact
    aliases = _tag_aliases().get(base)
    if aliases is not None:
        # A bare alias matches any subtag unless the language defines explicit variants.
        if len(aliases) == 1 and "" in aliases:
            return aliases[""]
        subtag = suffix.partition("-")[0]
        prefix = f"{base}-{subtag}"
        if prefix in locales:
            return prefix
        if subtag in aliases:
            return aliases[subtag]
    return base if base in locales else None


def resolve_with_env(env, is_file, read_language, is_shipped=_shipped):
    """Resolve using supplied environment, file probes, and shipped-code predicate."""
    from pathlib import Path
    return _resolve(env, lambda path: is_file(Path(path)), lambda path: read_language(Path(path)), is_shipped)


def _resolve(env, is_file, read_language, is_shipped):
    override = env.get("SW_LANG")
    if override:
        if override in PSEUDO or is_shipped(override):
            return override
        global _WARNED
        with _LOCK:
            if not _WARNED:
                _WARNED = True
                _log().warning("invalid or unshipped SW_LANG override %r; using English", override)
        return "en"

    omarchy = env.get("OMARCHY_PATH")
    if ((omarchy and is_file(os.path.join(omarchy, OMARCHY_REGISTRY)))
            or is_file("/usr/share/omarchy/" + OMARCHY_REGISTRY)):
        language_file = env.get("OMARCHY_LANGUAGE_FILE")
        config = env.get("XDG_CONFIG_HOME")
        if not config and env.get("HOME"):
            config = os.path.join(env["HOME"], ".config")
        path = language_file or None
        if path is None and config:
            path = os.path.join(config, "omarchy/language")
        line = read_language(path) if path is not None else None
        code = line.translate(LANGUAGE_FILE_SPACE) if line is not None else ""
        return code if is_shipped(code) else "en"

    effective = env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG") or ""
    base = _without_suffix(effective)
    if base.isascii() and base.upper() in ("C", "POSIX"):
        return "en"
    for candidate in [*env.get("LANGUAGE", "").split(":"), effective]:
        code = map_tag(candidate)
        if code is not None and is_shipped(code):
            return code
    return "en"


def language():
    return _resolve(os.environ, os.path.isfile, _first_line, _shipped)


def direction(code):
    if code == "en":
        return "ltr"
    if code in PSEUDO:
        return "rtl" if PSEUDO[code] else "ltr"
    return _locales()[code]["direction"]


def plural_category(code, count):
    """Whole-count cardinal categories from Omarchy 4.6.0, shell/Commons/Plural.js."""
    n = abs(count)
    last, last_two = n % 10, n % 100
    ends_in_one = last == 1 and last_two != 11
    slavic_few = 2 <= last <= 4 and not 12 <= last_two <= 14
    if code in ("ja", "ko", "zh-CN", "zh-TW", "th", "vi", "id", "ms"):
        return "other"
    if code in ("hi", "bn", "fa", "si", "fr", "pt-BR") and n <= 1:
        return "one"
    if code in ("fr", "pt-BR", "ca", "es-MX", "it", "pt") and n and n % 1_000_000 == 0:
        return "many"
    if code == "fil":
        return "other" if last in (4, 6, 9) else "one"
    if code in ("is", "ru", "uk", "hr", "sr") and ends_in_one:
        return "one"
    if code == "pl" and n == 1:
        return "one"
    if code in ("pl", "ru", "uk", "hr", "sr") and slavic_few:
        return "few"
    if code in ("pl", "ru", "uk"):
        return "many"
    if code in ("cs", "sk") and 2 <= n <= 4:
        return "few"
    if code == "sl":
        return {1: "one", 2: "two", 3: "few", 4: "few"}.get(last_two, "other")
    if code in ("lt", "lv"):
        if last == 0 or 11 <= last_two <= 19:
            return "zero" if code == "lv" else "other"
        if last == 1:
            return "one"
        return "few" if code == "lt" else "other"
    if code == "ro" and n != 1 and (n == 0 or 1 <= last_two <= 19):
        return "few"
    if code == "ar":
        if n <= 2:
            return ("zero", "one", "two")[n]
        if 3 <= last_two <= 10:
            return "few"
        return "many" if 11 <= last_two <= 99 else "other"
    if code == "ga":
        if 3 <= n <= 6:
            return "few"
        if 7 <= n <= 10:
            return "many"
    if code in ("he", "ga") and n == 2:
        return "two"
    return "one" if n == 1 else "other"


def format_number(code, number, *, group=True):
    """Localize a plain ASCII decimal, preserving sign and fractional precision."""
    text = str(number)
    if code == "en" and not group:
        return text
    # Sample input: "-1234.50" gives sign "-", whole "1234" and fraction "50".
    sign = text[:1] if text.startswith(("+", "-")) else ""
    whole, dot, fraction = text[len(sign):].partition(".")
    if not (whole.isascii() and whole.isdecimal()) or (
        fraction and not (fraction.isascii() and fraction.isdecimal())
    ):
        return text
    if code in ("en", "pseudo", "pseudo-rtl"):
        separator, decimal, min_group, zero = ",", ".", 1, "0"
    else:
        locales = _locales()
        locale = locales.get(code, locales["en"])
        separator, decimal, min_group, zero = locale["group"], locale["decimal"], locale["minGroup"], locale["zeroDigit"]
    if group and len(whole) >= GROUP_SIZE + min_group:
        repeat = INDIAN_GROUP_SIZE if code in INDIAN_GROUPING else GROUP_SIZE
        end = len(whole) - GROUP_SIZE
        blocks = [whole[end:]]
        while end:
            start = max(0, end - repeat)
            blocks.append(whole[start:end])
            end = start
        whole = separator.join(reversed(blocks))
    result = sign + whole + (decimal + fraction if dot else "")
    if zero != "0":
        offset = ord(zero) - ord("0")
        result = result.translate({digit: digit + offset for digit in range(ord("0"), ord("9") + 1)})
    return result


# Sample input: "Hi {name} {{x}}" yields ("Hi ", None), ("{name}", "name"), (" ", None), ("{{", None), ("x", None), ("}}", None).
def template_tokens(template):
    """Yield (raw text, argument name) pairs for braces and ASCII placeholders."""
    start = at = 0
    while at < len(template):
        brace = template[at]
        if brace not in "{}":
            at += 1
            continue
        if start < at:
            yield template[start:at], None
        end = at + 1
        name = None
        if template[end:end + 1] == brace:
            end += 1
        elif brace == "{" and "a" <= template[end:end + 1] <= "z":
            stop = end + 1
            while stop < len(template) and template[stop].isascii() and template[stop].isalnum():
                stop += 1
            if template[stop:stop + 1] == "}":
                name = template[end:stop]
                end = stop + 1
        yield template[at:end], name
        start = at = end
    if start < at:
        yield template[start:at], None


@lru_cache(maxsize=TEMPLATE_CACHE_SIZE)
def _format_tokens(template):
    return tuple(template_tokens(template))


def format_template(template, args):
    if "{" not in template and "}" not in template:
        return template
    parts = []
    for raw, name in _format_tokens(template):
        if name is not None:
            parts.append(str(args[name]) if name in args else raw)
        elif raw in ("{{", "}}"):
            parts.append(raw[0])
        else:
            parts.append(raw)
    return "".join(parts)


def pseudo(template, rtl=False):
    if "{" not in template and "}" not in template:
        text, visible = template.translate(ACCENTS), len(template)
    else:
        parts, visible = [], 0
        for raw, name in template_tokens(template):
            if name is not None or raw in ("{{", "}}"):
                parts.append(raw)
                visible += int(name is None)
            else:
                parts.append(raw.translate(ACCENTS))
                visible += len(raw)
        text = "".join(parts)
    padding = -(-visible * PSEUDO_PADDING_PERCENT // 100)
    expanded = "[!! " + text + "~" * padding + " !!]"
    return "\u202b" + expanded + "\u202c" if rtl else expanded


class _Catalog:
    def __init__(self, entries):
        self.entries = entries
        self.generated = {}

    def for_code(self, code):
        if code in PSEUDO:
            with _LOCK:
                if code not in self.generated:
                    self.generated[code] = self._transform(self.entries, PSEUDO[code])
                return self.generated[code]
        return self.entries

    @staticmethod
    def _transform(value, rtl):
        if isinstance(value, str) and value:
            return pseudo(value, rtl)
        if isinstance(value, dict):
            return {key: _Catalog._transform(entry, rtl) for key, entry in value.items()}
        return None


def _parse_catalog(data):
    entries = json.loads(data.decode("utf-8"))
    if not isinstance(entries, dict):
        raise ValueError("catalog root must be an object")
    return _Catalog(entries)


def _entry(entries, code, key, count):
    value = entries.get(key)
    if isinstance(value, dict):
        form = value.get(plural_category(code, count)) if count is not None else None
        value = form if isinstance(form, str) and form else value.get("other")
    return value if isinstance(value, str) and value else None


def _entries(disk_code, code):
    catalog = _cached_read(os.path.join(CATALOGS, f"{disk_code}.json"), _CATALOG_FILES, _parse_catalog)
    return catalog.for_code(code) if catalog is not None else {}


def _translate_entries(code, entries, english, key, count, args, fallback=None, *, inherit_english=True):
    template = _entry(entries, code, key, count)
    if template is None and inherit_english and english is not None:
        english_entries = english() if callable(english) else english
        if english_entries:
            template = _entry(english_entries, "en", key, count)
    if template is None:
        return key if fallback is None else fallback
    return format_template(template, args)


class _Session:
    __slots__ = ("code", "entries", "english")

    def __init__(self, code, entries, english):
        self.code = code
        self.entries = entries
        self.english = english

    def translate(self, key, /, *, fallback=None, inherit_english=True, **args):
        template = self.entries.get(key)
        if isinstance(template, str) and template:
            return format_template(template, args)
        return _translate_entries(
            self.code, self.entries, self.english, key, None, args, fallback, inherit_english=inherit_english
        )

    def translate_count(self, key, count, /, *, group=True, **args):
        args["count"] = format_number(self.code, count, group=group)
        return _translate_entries(self.code, self.entries, self.english, key, count, args)


def bind(code):
    """Read each catalog once so translations in a snapshot share one revision."""
    disk_code = "en" if code in PSEUDO else code
    entries = _entries(disk_code, code)
    return _Session(code, entries, _entries("en", "en") if disk_code != "en" else None)


def _translate(code, key, count, args, fallback=None, *, inherit_english=True):
    disk_code = "en" if code in PSEUDO else code
    english = (lambda: _entries("en", "en")) if disk_code != "en" else None
    return _translate_entries(
        code, _entries(disk_code, code), english, key, count, args, fallback, inherit_english=inherit_english
    )


def translate(code, key, /, *, fallback=None, inherit_english=True, **args):
    return _translate(code, key, None, args, fallback, inherit_english=inherit_english)


def translate_count(code, key, count, /, *, group=True, **args):
    args["count"] = format_number(code, count, group=group)
    return _translate(code, key, count, args)


def t(key, /, *, fallback=None, **args):
    return translate(language(), key, fallback=fallback, **args)


def tn(key, count, /, *, group=True, **args):
    return translate_count(language(), key, count, group=group, **args)
