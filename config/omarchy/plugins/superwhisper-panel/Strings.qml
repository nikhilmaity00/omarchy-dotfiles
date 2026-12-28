import QtQuick
import qs.Commons as Commons

Commons.Translations {
  directory: Qt.resolvedUrl("i18n")
  readonly property bool rightToLeft: Commons.I18n.rightToLeft
  readonly property string formatLocale: Commons.I18n.formatLocale

  function formatNumber(value, decimals) {
    return Commons.I18n.formatNumber(value, decimals)
  }
}
