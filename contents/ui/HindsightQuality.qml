import QtQuick
import QtQuick.Controls as QQC2
import org.kde.plasma.plasma5support as PlasmaSupport
import "../code/monitor_logic.js" as MonitorLogic

Rectangle {
    id: row
    height: 28
    radius: 9
    color: Qt.rgba(0, 0, 0, 0.22)
    border.width: 1
    border.color: quietBorder
    property color quietBorder: "#456374"
    property color accent: "#39FF14"
    property color ink: "#E8F7FF"
    property color muted: "#A0C8D8"
    property color warning: "#FFD166"
    property int requestId: 0
    property string activeCommand: ""
    property string stdoutBuffer: ""
    property string problem: ""
    property string lastResult: ""
    readonly property bool busy: activeCommand !== ""
    readonly property string detail: "Manueller, lesender Recall-Test der Bank hermes. Gezählt werden Fälle, deren erwartete Antwortteile in den ersten fünf API-Treffern vorkommen. Kein Nachweis für Quellentreue oder Antwortqualität."
        + (lastResult ? "\n\nLetzter erfolgreicher Lauf: " + lastResult : "")
        + (problem ? "\n\n" + problem : "")

    function startCheck() {
        if (busy) return
        problem = ""
        stdoutBuffer = ""
        requestId++
        activeCommand = executable.command
        watchdog.start()
        executable.connectSource(activeCommand)
    }

    function finishCheck() {
        watchdog.stop()
        executable.disconnectSource(activeCommand)
        activeCommand = ""
        stdoutBuffer = ""
    }

    function handleData(source, data) {
        if (!busy || source !== activeCommand) return
        stdoutBuffer += data["stdout"] || ""
        if (data["exit code"] === undefined) return
        let result = null
        try { result = JSON.parse(stdoutBuffer) } catch (error) {}
        if (Number(data["exit code"]) === 0 && result && result.status === "ok"
                && Number.isInteger(result.hits) && Number.isInteger(result.total)
                && result.total > 0 && result.hits >= 0 && result.hits <= result.total
                && typeof result.checked_at === "string" && typeof result.suite === "string"
                && typeof result.api_version === "string") {
            status.score = result.hits + "/" + result.total
            lastResult = status.score + " · " + result.checked_at + " · " + result.suite + " · API " + result.api_version
        } else if (result && result.status === "unconfigured") {
            problem = "Kein lokaler Prüfsatz eingerichtet."
        } else if (result && result.status === "busy") {
            problem = "Eine Hindsight-Qualitätsprüfung läuft bereits."
        } else {
            problem = "Abruf fehlgeschlagen oder Zeitlimit erreicht; kein neuer Messwert."
        }
        finishCheck()
    }

    Text {
        id: title
        anchors.left: parent.left
        anchors.leftMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        text: "HINDSIGHT QUALITÄT"
        color: row.accent
        font.family: "DejaVu Sans Mono"
        font.pixelSize: 14
        font.bold: true
    }
    Text {
        id: status
        objectName: "hindsightQualityStatus"
        property string score: ""
        anchors.left: title.right
        anchors.leftMargin: 8
        anchors.right: checkButton.left
        anchors.rightMargin: 8
        anchors.verticalCenter: parent.verticalCenter
        text: row.busy ? "PRÜFUNG LÄUFT …"
            : row.problem ? "PRÜFUNG FEHLGESCHLAGEN"
            : score ? "ABRUF TOP 5: " + score : "NOCH NICHT GEMESSEN"
        horizontalAlignment: Text.AlignRight
        color: row.problem ? row.warning : row.muted
        font.family: "DejaVu Sans Mono"
        font.pixelSize: 13
        font.bold: true
        elide: Text.ElideRight
        HoverHandler { id: statusHover }
        QQC2.ToolTip.visible: statusHover.hovered
        QQC2.ToolTip.delay: 450
        QQC2.ToolTip.text: row.detail
    }
    QQC2.Button {
        id: checkButton
        objectName: "hindsightQualityCheckButton"
        anchors.right: parent.right
        anchors.rightMargin: 4
        anchors.verticalCenter: parent.verticalCenter
        height: 24
        width: 132
        enabled: !row.busy
        focusPolicy: Qt.StrongFocus
        hoverEnabled: true
        text: "JETZT PRÜFEN"
        Accessible.name: text
        Accessible.description: row.detail
        onClicked: row.startCheck()
        QQC2.ToolTip.visible: hovered
        QQC2.ToolTip.delay: 450
        QQC2.ToolTip.text: row.detail
        background: Rectangle {
            radius: 6
            border.width: checkButton.activeFocus ? 2 : 1
            border.color: checkButton.activeFocus || checkButton.hovered ? row.accent : row.quietBorder
            color: checkButton.down ? "#154751" : "#082A3A"
        }
        contentItem: Text {
            text: checkButton.text
            color: checkButton.enabled ? row.ink : row.muted
            font.family: "DejaVu Sans Mono"
            font.pixelSize: 12
            font.bold: true
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
    }

    PlasmaSupport.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        property string scriptPath: MonitorLogic.localFilePath(Qt.resolvedUrl("../code/hindsight_quality.py"))
        // Bound both the process lifetime and the number of Plasma engine keys.
        property string command: "timeout -k 2s 62s python3 -I " + MonitorLogic.shellQuote(scriptPath) + " # skybox-quality-" + (row.requestId % 4)
        onNewData: function(source, data) { row.handleData(source, data) }
    }
    Timer {
        id: watchdog
        interval: 68000
        onTriggered: {
            row.problem = "Zeitlimit erreicht; kein neuer Messwert."
            row.finishCheck()
        }
    }
}
