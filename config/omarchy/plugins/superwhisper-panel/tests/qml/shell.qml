import Quickshell
import QtQuick
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Exercises the bar widget's own decision-making without a compositor or a
// daemon: its on/off switch, the rows it offers and the cursor that walks
// them. These are the parts that are wrong silently — a switch a stale
// snapshot throws back, a row the keyboard cannot reach — so none of them
// should rest on someone trying it.
ShellRoot {
  Item {
    id: harness

    property int failures: 0
    function check(name, got, want) {
      if (String(got) === String(want)) {
        console.log("  ok   " + name)
      } else {
        failures++
        console.log("  FAIL " + name + ": got " + JSON.stringify(got)
                    + ", wanted " + JSON.stringify(want))
      }
    }

    Component.onCompleted: {
      console.log("theme palette")
      // Qt 6.12's QtQuick has a type that shadows the palette's bare name from
      // qs.Commons; the widget must still be reading Omarchy's palette.
      var fg = Commons.Color.foreground
      check("text is the palette foreground",
            String(Qt.rgba(barPanel.foreground.r, barPanel.foreground.g, barPanel.foreground.b, 1)),
            String(Qt.rgba(fg.r, fg.g, fg.b, 1)))

      localizationChecks()
      ageChecks()
      barPanel.service.serviceControl = "true"
      barPanel.service.cli = "true"
      barCentreStart.start()
    }

    function localizationChecks() {
      const legacy = Quickshell.env("SW_QML_LEGACY") === "1"
      const expected = Quickshell.env("SW_QML_LANGUAGE")
      check("translation loader availability", Boolean(barPanel.strings), !legacy)
      if (!legacy) check("shell resolved the requested language", Commons.I18n.language, expected)
      const settings = { en: "Settings", de: "Einstellungen", ar: "الإعدادات" }
      check("panel catalog resolves the selected shell language",
            barPanel.tr("panel.settings", "Settings"), settings[expected])
      check("mode uses English catalog fallback", barPanel.processingLabel("offline_lite"), "Offline Lite")
      check("localized numbers", barPanel.formatNumber(2.5, 1), expected === "de" ? "2,5" : "2.5")
      check("forward chevron", barPanel.chevron(true), expected === "ar" ? "‹" : "›")
      check("back chevron", barPanel.chevron(false), expected === "ar" ? "›" : "‹")
      check("non-Latin heading preserves embedded Latin casing", barPanel.modeHeading("عربي Cloud"), "عربي Cloud")
      check("Latin heading is uppercase", barPanel.modeHeading("Offline Lite"), "OFFLINE LITE")
      for (const vector of JSON.parse(Quickshell.env("SW_QML_FORMAT_VECTORS"))) {
        check("format vector " + vector.name, Model.substitute(vector.template, vector.args), vector.expected)
      }
      check("tr substitutes once and preserves literal braces",
            barPanel.tr("test.missing", "{{label}} {label} {other}", { label: "{other}", other: "second" }),
            "{label} {other} second")
      check("tn substitutes once and preserves literal braces",
            barPanel.tn("test.missing", 2, { one: "", other: "{{label}} {label} {other} {count}" },
                        { label: "{other}", other: "second" }), "{label} {other} second 2")
      check("plural uses the catalog's rules",
            barPanel.tn("panel.words", 2, { one: "{count} word", other: "{count} words" }),
            expected === "ar" ? "كلمتان" : "2 words")
      if (expected === "ar") {
        check("relative time uses the locale's plural form", barPanel.dictationMeta({ createdAt: 1 }, 121), "قبل دقيقتين")
      }
      if (expected === "en") {
        check("English singular and duration", barPanel.dictationMeta({ words: 1, audioSeconds: 9.8, createdAt: 1 }, 121),
              "1 word · 9.8s · 2m ago")
        check("English plural and rounded duration", barPanel.dictationMeta({ words: 17, audioSeconds: 10.9, createdAt: 1 }, 1),
              "17 words · 11s · just now")
      }
    }

    function ageChecks() {
      check("age units are frozen", Object.isFrozen(Model.AgeUnit), true)
      check("age units are closed named constants",
            JSON.stringify(Model.AgeUnit), '{"NOW":0,"MINUTES":1,"HOURS":2,"DAYS":3}')
      for (const [delta, unit, value] of [
        [-1, Model.AgeUnit.NOW, 0], [59, Model.AgeUnit.NOW, 0],
        [60, Model.AgeUnit.MINUTES, 1], [3599, Model.AgeUnit.MINUTES, 59],
        [3600, Model.AgeUnit.HOURS, 1], [86399, Model.AgeUnit.HOURS, 23],
        [86400, Model.AgeUnit.DAYS, 1], [172800, Model.AgeUnit.DAYS, 2],
      ]) {
        check("age at " + delta + " seconds",
              JSON.stringify(Model.age(10, 10 + delta)), JSON.stringify({ unit: unit, value: value }))
      }
      if (Quickshell.env("SW_QML_LANGUAGE") === "en") {
        check("hour age label", barPanel.dictationMeta({ createdAt: 1 }, 3601), "1h ago")
        check("day age label", barPanel.dictationMeta({ createdAt: 1 }, 86401), "1d ago")
      }
      if (Quickshell.env("SW_QML_UNKNOWN_AGE") === "1") {
        check("unknown age unit preserves other metadata",
              barPanel.dictationMeta({ words: 2, audioSeconds: 12, createdAt: "unknown-age-fixture" }, 121),
              "2 words · 12s")
      }
    }

    // The panel's window exists only once the shell has loaded.
    property Timer barCentreStart: Timer {
      interval: 0
      onTriggered: harness.barCentreChecks()
    }

    function barCentreChecks() {
      check("the 4.6.0 bar has no centre hold", typeof shellBar.setCenterHoverRevealSuppressed, "undefined")
      barPanel.bar = legacyBar
      barPanel.openPanel()
      check("a panel in the middle of the bar opens centred", barPanel.centredOnBar, true)
      barCentreHeld.start()
    }

    property Timer barCentreHeld: Timer {
      interval: 0
      onTriggered: harness.barCentreReleased()
    }

    function barCentreReleased() {
      check("and holds the legacy bar's centre", JSON.stringify(legacyBar.calls), "[true]")
      barPanel.close()
      check("until it closes", JSON.stringify(legacyBar.calls), "[true,false]")
      barPanel.bar = shellBar
      barPanel.openPanel()
      check("it opens centred on the 4.6.0 bar too", barPanel.opened && barPanel.centredOnBar, true)
      // Queued after the panel's own deferred hold, so that hold runs on the 4.6.0 bar first.
      Qt.callLater(function() {
        barPanel.close()
        check("and closes there", barPanel.opened, false)
        harness.powerSwitchChecks()
      })
    }

    readonly property var tones: [{ value: "casual", label: "Casual" }, { value: "formal", label: "Formal" }]

    // ---- The bar widget's on/off switch --------------------------------------
    // Driven against `true` in place of systemctl, so nothing here reaches a
    // real service; the snapshots the daemon would send are handed in directly.
    function snapshot(service, running, toneApplies) {
      service.applyStatus(JSON.stringify(running
        ? { ok: true, running: true, serviceUnit: "superwhisper.service", toneApplies: toneApplies, tones: harness.tones }
        : { ok: true, running: false, error: "Superwhisper is not running" }), ++service._snapshotSeq)
    }

    function powerSwitchChecks() {
      var service = barPanel.service
      var fg = barPanel.barForeground
      var dimmed = Qt.darker(fg, 1.55)

      console.log("power switch: stopped")
      snapshot(service, false)
      check("the switch reads off", service.powerOn, false)
      check("no quit or start row is left", JSON.stringify(barPanel.rows), JSON.stringify(["power", "settings"]))
      check("the bar icon is dimmed", String(barPanel.barIconColor), String(dimmed))
      barPanel.cursorActive = true
      barPanel.rowIndex = 0
      check("the cursor starts on the switch", barPanel.currentRow, "power")
      barPanel.moveCursor(0, 1)
      check("down reaches Settings", barPanel.currentRow, "settings")
      barPanel.moveCursor(0, -1)
      check("up returns to the switch", barPanel.currentRow, "power")

      console.log("power switch: turning on by keyboard")
      barPanel.activateCursor()
      check("the knob moves at once", service.powerOn, true)
      check("and waits for the service", service.powerBusy, true)
      check("the bar icon follows the switch", String(barPanel.barIconColor), String(fg))
      snapshot(service, false)
      check("a snapshot from before the start leaves it on", service.powerOn, true)
      check("still waiting", service.powerBusy, true)
      snapshot(service, true)
      check("the service confirms it", service.powerBusy, false)
      check("nothing is flashed over the mode line", service.actionStatus, "")
      check("rows return with the service", barPanel.rows.indexOf("language") > 0, true)
      check("the switch is still the first stop", barPanel.rows[0], "power")
      check("no quit row while running", barPanel.rows.indexOf("quit"), -1)
      check("the bar icon is undimmed", String(barPanel.barIconColor), String(fg))

      console.log("tone follows the writing style")
      check("a snapshot that says nothing offers Tone", barPanel.rows.indexOf("tone") > 0, true)
      snapshot(service, true, false)
      check("a style without a tone hides it", barPanel.rows.indexOf("tone"), -1)
      check("and keeps the rows around it", barPanel.rows.indexOf("microphone"), barPanel.rows.indexOf("language") + 1)
      snapshot(service, true, true)
      check("a style with a tone brings it back", barPanel.rows.indexOf("tone"), barPanel.rows.indexOf("language") + 1)
      check("and its choices", barPanel.optionsFor("tone").length, tones.length)
      barPanel.cursorActive = true
      barPanel.openPage("tone")
      check("the Tone page opens again", barPanel.page, "tone")
      snapshot(service, true, false)
      check("switching to a style without a tone closes the open Tone page", barPanel.page, "")
      check("the cursor goes to the row above", barPanel.currentRow, "language")
      check("such a style offers no tones", barPanel.optionsFor("tone").length, 0)
      barPanel.activate("tone")
      check("so its page cannot open", barPanel.page, "")
      barPanel.openPage("language")
      snapshot(service, true, true)
      snapshot(service, true, false)
      check("another open page stays open", barPanel.page, "language")
      barPanel.leavePage()
      snapshot(service, true, true)

      console.log("choice pages: the cursor by click and by keyboard")
      barPanel.cursorActive = true
      barPanel.rowIndex = barPanel.rows.indexOf("language")
      barPanel.openPage("language", true)
      check("a click opens the page", barPanel.page, "language")
      check("a click leaves the cursor for the hover to place", barPanel.cursorActive, false)
      barPanel.leavePage(true)
      check("a click back leaves it off too", barPanel.cursorActive, false)
      barPanel.cursorActive = true
      barPanel.rowIndex = barPanel.rows.indexOf("language")
      barPanel.openPage("language")
      check("the keyboard keeps its cursor on the page", barPanel.cursorActive, true)
      barPanel.leavePage()
      check("and back on the setting's row", barPanel.currentRow, "language")
      // The start's own process has to finish before the switch takes another
      // press, as it would for someone clicking.
      powerOffTimer.start()
    }

    function powerOffChecks() {
      var service = barPanel.service
      var fg = barPanel.barForeground
      var dimmed = Qt.darker(fg, 1.55)
      console.log("power switch: turning off")
      check("ready for another press", service.powerBusy, false)
      barPanel.activate("power")
      check("the knob moves off at once", service.powerOn, false)
      check("the bar icon dims with it", String(barPanel.barIconColor), String(dimmed))
      snapshot(service, true)
      check("a stale running snapshot does not throw it back", service.powerOn, false)
      snapshot(service, false)
      check("the stop is confirmed", service.powerBusy, false)
      check("nor over OFF", service.actionStatus, "")

      console.log("power switch: started elsewhere")
      // A dictation key runs `superwhisper start`, which starts the service.
      snapshot(service, true)
      check("the switch follows an outside start", service.powerOn, true)
      check("without waiting on anything", service.powerBusy, false)
      check("the bar icon undims", String(barPanel.barIconColor), String(fg))
      snapshot(service, false)
      check("and an outside stop", service.powerOn, false)
      check("dimming the icon again", String(barPanel.barIconColor), String(dimmed))

      console.log("power switch: on while the models load")
      service.actionStatus = ""
      barPanel.activate("power")
      service.applyStatus(JSON.stringify({ ok: true, running: true, phase: "warming",
        serviceUnit: "superwhisper.service" }), ++service._snapshotSeq)
      check("the start is confirmed", service.powerBusy, false)
      check("loading is known before the status item shows it", service.warming, true)
      check("ON does not cover STARTING UP", service.actionStatus, "")
      service.applyStatus(JSON.stringify({ ok: true, running: true, phase: "idle",
        serviceUnit: "superwhisper.service" }), ++service._snapshotSeq)
      check("loaded", service.warming, false)

      console.log(failures === 0 ? "ALL OK" : failures + " FAILED")
      Qt.exit(failures === 0 ? 0 : 1)
    }

    property Timer powerOffTimer: Timer {
      interval: 500
      onTriggered: harness.powerOffChecks()
    }
  }

  PluginBarApi {
    id: shellBar
    pluginId: "superwhisper.panel"
    moduleName: "superwhisper.panel"
    foreground: Commons.Color.foreground
    barForeground: Commons.Color.foreground
    urgent: Commons.Color.urgent
  }

  QtObject {
    id: legacyBar
    property color foreground: shellBar.foreground
    property color barForeground: shellBar.barForeground
    property color urgent: shellBar.urgent
    property string fontFamily: shellBar.fontFamily
    property var calls: []

    function setCenterHoverRevealSuppressed(value) {
      calls.push(value)
    }
  }

  // A window, so the panel can find itself in the middle of the bar.
  FloatingWindow {
    implicitWidth: 600
    implicitHeight: 40

    BarPanel {
      id: barPanel
      anchors.centerIn: parent
      bar: shellBar
    }
  }
}
