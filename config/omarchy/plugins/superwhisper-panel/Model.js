function optionIndex(options, value) {
  for (var i = 0; i < (options || []).length; i++) {
    if (String(options[i].value) === String(value)) return i
  }
  return -1
}

function parseStatus(raw) {
  try {
    var parsed = JSON.parse(String(raw || "").trim())
    return parsed && typeof parsed === "object" ? parsed : { ok: false }
  } catch (e) {
    return { ok: false }
  }
}

// Tray frame names come from the status icon (IconRecording-recording-dark.svg).
function frameName(icon) {
  return String(icon || "").split("/").pop().split("-")[0]
}

function duration(value) {
  const n = Number(value)
  if (!isFinite(n) || n <= 0) return null
  return n < 10 ? { value: n, decimals: 1 } : { value: Math.round(n), decimals: 0 }
}

const AgeUnit = Object.freeze({ NOW: 0, MINUTES: 1, HOURS: 2, DAYS: 3 })

function age(createdAt, nowSec) {
  const then = Number(createdAt)
  if (!isFinite(then) || then <= 0) return null
  const delta = Math.max(0, Math.floor(nowSec - then))
  if (delta < 60) return { unit: AgeUnit.NOW, value: 0 }
  if (delta < 3600) return { unit: AgeUnit.MINUTES, value: Math.floor(delta / 60) }
  if (delta < 86400) return { unit: AgeUnit.HOURS, value: Math.floor(delta / 3600) }
  return { unit: AgeUnit.DAYS, value: Math.floor(delta / 86400) }
}

// QML bindings require synchronous JS formatting, with i18n.rs/i18n.py parity checked by app/tests/fixtures/i18n-format-vectors.json.
function substitute(template, args) {
  return template.replace(/\{\{|\}\}|\{([a-z][a-zA-Z0-9]*)\}/g, function (token, name) {
    if (!name) return token[0]
    return args && Object.prototype.hasOwnProperty.call(args, name) ? String(args[name]) : token
  })
}

function modeHeading(text, locale) {
  // Keep the casing of headings containing letters outside Latin, Greek and Cyrillic.
  const outsideCasedScripts = /[^\u0000-\u024f\u0300-\u052f\u1c80-\u1c8f\u1e00-\u206f\u2c60-\u2c7f\u2de0-\u2dff\ua640-\ua7ff\uab30-\uab6f]/
  return outsideCasedScripts.test(text) ? text : text.toLocaleUpperCase(locale)
}

if (typeof module !== "undefined") {
  module.exports = { optionIndex, parseStatus, frameName, duration, AgeUnit, age, substitute, modeHeading }
}
