#!/usr/bin/env python3
"""The bar widget's own decisions, checked without a compositor or a daemon.

Its on/off switch is wrong silently rather than loudly: a snapshot already on
its way with the old answer can throw the knob back, and the rows the keyboard
walks change with the service. Neither should rest on somebody trying it, so
tests/qml/shell.qml drives the real functions off the real Panel.qml and this
reports what it found.

Needs quickshell and Omarchy's qs.Commons / qs.Ui, which the harness links in.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORMAT_VECTORS = ROOT.parents[2] / "tests/fixtures/i18n-format-vectors.json"
# CI points this at a pinned checkout of Omarchy's shell/ directory.
SHELL = Path(os.environ.get("OMARCHY_SHELL", "/usr/share/omarchy/shell"))

# A check that cannot run fails: a skip that reads as a pass let QML errors ship.
if shutil.which("quickshell") is None:
    raise SystemExit("quickshell is not installed; the widget's logic cannot be checked")
if not SHELL.is_dir():
    raise SystemExit(f"Omarchy's shell modules are not at {SHELL}; set OMARCHY_SHELL")

# The harness has no way to end its own process — Quickshell does not wire
# Qt.exit — so it is given a moment and then read.
# Offscreen: this checks decisions, not pixels, so it needs no session and runs
# the same on a build machine as it does here.
base_env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
base_env.pop("WAYLAND_DISPLAY", None)
base_env.pop("DISPLAY", None)
# Omarchy sets QT_QPA_PLATFORMTHEME=gtk3, and that theme opens a GTK display of
# its own even under offscreen; with no display it fails and the harness dies
# before printing a check.
base_env.pop("QT_QPA_PLATFORMTHEME", None)

# Built here rather than committed: `qs.Commons` and `qs.Ui` resolve against the
# config root, and a published checkout must carry no link into /usr/share.
def run(code, legacy, format_vectors, check_unknown_age):
    with tempfile.TemporaryDirectory(prefix="superwhisper-qml-") as directory:
        harness = Path(directory)
        shutil.copy(ROOT / "tests/qml/shell.qml", harness / "shell.qml")
        for name in ("Strings.qml", "Service.qml", "Model.js", "StatusGlyphs.js", "SuperwhisperStatus.ttf"):
            shutil.copy(ROOT / name, harness / name)
        if check_unknown_age:
            # Inject an unknown result into the real panel without widening the model's API.
            model = harness / "Model.js"
            source = model.read_text()
            model.write_text(source.replace("function age(", "function knownAge(") + """
function age(createdAt, nowSec) {
  if (createdAt === "unknown-age-fixture") return { unit: -1, value: 42 }
  return knownAge(createdAt, nowSec)
}
""")
        # The bar widget under another name: Panel.qml extends qs.Ui's Panel, and a
        # Panel.qml beside it would resolve that name to itself.
        shutil.copy(ROOT / "Panel.qml", harness / "BarPanel.qml")
        shutil.copytree(SHELL / "Commons", harness / "Commons")
        if legacy:
            # Sample input: "Translations 1.0 Translations.qml" and "singleton I18n 1.0 I18n.qml" lines.
            qmldir = harness / "Commons/qmldir"
            qmldir.write_text("".join(line for line in qmldir.read_text().splitlines(keepends=True)
                                      if not line.startswith(("Translations ", "singleton I18n "))))
        shutil.copytree(ROOT / "i18n", harness / "i18n")
        for locale in ("de", "ar"):
            shutil.copy(ROOT / f"tests/qml/{locale}.json", harness / f"i18n/{locale}.json")
        # The CI checkout contains shell/ only. Supply the registry that I18n.qml reads.
        locale_dir = harness / "default/i18n"
        registry = json.loads((ROOT / "i18n/locales.json").read_text())
        for locale in ("en", "de", "ar"):
            (locale_dir / locale).mkdir(parents=True)
            (locale_dir / locale / "shell.json").write_text("{}")
            registry[locale]["formatLocale"] = registry[locale]["locale"].split(".")[0].replace("_", "-")
        (locale_dir / "locales.json").write_text(json.dumps(registry))
        language = harness / "language"
        if code is not None:
            language.write_text(code + "\n")
        # No language file and the legacy shell both mean English.
        expected = "en" if legacy or code is None else code
        env = dict(base_env, OMARCHY_PATH=str(harness), OMARCHY_LANGUAGE_FILE=str(language),
                   XDG_CONFIG_HOME=str(harness / "config"), SW_QML_LEGACY=str(int(legacy)),
                   SW_QML_LANGUAGE=expected, SW_QML_FORMAT_VECTORS=json.dumps(format_vectors),
                   SW_QML_UNKNOWN_AGE=str(int(check_unknown_age)))
        if code == "en":
            env["SW_LANG"] = "en"
        else:
            env.pop("SW_LANG", None)
        # qs.Ui as Omarchy ships it, but for KeyboardPanel: the bar widget's popup
        # is a layer shell window, which has no backend offscreen, so a plain Item
        # with the same properties takes its place.
        shutil.copytree(SHELL / "Ui", harness / "Ui", symlinks=True)
        shutil.copy(ROOT / "tests/qml/KeyboardPanel.qml", harness / "Ui/KeyboardPanel.qml")
        # Quickshell keeps per-instance state in the runtime directory; a private
        # one also works where the session has none (CI containers).
        runtime = harness / "runtime"
        runtime.mkdir(mode=0o700)
        env["XDG_RUNTIME_DIR"] = str(runtime)
        # Read until the harness prints its tally ("ALL OK" or "N FAILED"), then
        # stop it, rather than waiting out the whole allowance on every run.
        shell = subprocess.Popen(["quickshell", "-p", str(harness)], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, env=env)
        timer = threading.Timer(30, shell.kill)
        timer.start()
        lines = []
        for line in shell.stdout:
            lines.append(line)
            if re.search(r"qml:\s+(ALL OK|\d+ FAILED)", re.sub(r"\x1b\[[0-9;]*m", "", line)):
                break
        timer.cancel()
        shell.kill()
        shell.wait()
        output = "".join(lines)

    plain = re.sub(r"\x1b\[[0-9;]*m", "", output)
    # Sample: "  WARN scene: @Ui/PanelToolTip.qml[21:-1]: TypeError: Cannot read property 'text' of undefined"
    # Errors from the pinned upstream QML fail the run too, so a pin bump must bring a clean shell.
    errors = re.findall(r"^.*\b(?:TypeError|ReferenceError):.*$", plain, re.MULTILINE)
    assert not errors, "QML runtime errors:\n" + "\n".join(errors)

    # Quickshell prefixes each line with its own level and category.
    checks = re.findall(r"qml:\s+(ok|FAIL)\s+(.*?)\s*$", plain, re.MULTILINE)
    failed = [name for state, name in checks if state == "FAIL"]

    assert checks, "the harness produced no checks:\n" + plain[-2000:]
    # Name what broke before complaining that the run was incomplete: a failed check
    # is the useful message, and it is also why the run did not reach "ALL OK".
    assert not failed, "failed: " + "; ".join(failed)
    assert "ALL OK" in plain, "harness did not finish:\n" + plain[-2000:]
    assert [name for _, name in checks if name.startswith("format vector ")] == [
        f"format vector {vector['name']}" for vector in format_vectors
    ], "the harness did not check every format vector"
    if check_unknown_age:
        assert "superwhisper.panel.invalidAgeUnit -1" in plain, "the panel did not report the unknown age unit"

    if legacy:
        assert "Type Translations unavailable" not in plain and "is not a type" not in plain, plain
    return len(checks)


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--language", choices=("default", "en", "de", "ar", "legacy"))
selected = parser.parse_args().language
matrix = {"default": (None, False), "en": ("en", False), "de": ("de", False),
          "ar": ("ar", False), "legacy": ("de", True)}
format_vectors = json.loads(FORMAT_VECTORS.read_text(encoding="utf-8"))
assert format_vectors, "the format fixture is empty"
results = {
    label: run(code, legacy, format_vectors, check_unknown_age=label == "default")
    for label, (code, legacy) in matrix.items() if selected in (None, label)
}
print(json.dumps({"qml_logic_checks": sum(results.values()), "format_vectors": len(format_vectors),
                  "failed": 0, "cases": results}))
