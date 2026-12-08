import QtQuick
import QtQuick.Controls as QQC2
import org.kde.plasma.plasma5support as PlasmaSupport
import "../code/monitor_logic.js" as MonitorLogic

// Read-only display of the latest Hindsight answer-quality benchmark. The
// benchmark itself runs outside the widget; this row only polls its summary.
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
    readonly property int pollIntervalMs: 300000
    property var payload: null
    readonly property string stateText: MonitorLogic.hindsightQualityState(payload)
    readonly property string detail: MonitorLogic.hindsightQualityDetail(payload)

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
        anchors.left: title.right
        anchors.leftMargin: 8
        anchors.right: stamp.left
        anchors.rightMargin: stamp.text ? 10 : 0
        anchors.verticalCenter: parent.verticalCenter
        // Tests and accessibility read the plain value; the row renders the styled one.
        readonly property string plainText: row.stateText || MonitorLogic.hindsightQualityText(row.payload)
        textFormat: Text.StyledText
        text: row.stateText || MonitorLogic.hindsightQualityStyledText(row.payload,
            { better: row.accent, worse: row.warning, normal: row.ink, separator: row.muted })
        horizontalAlignment: Text.AlignRight
        color: row.stateText === "KEINE DATEN" ? row.warning : row.muted
        font.family: "DejaVu Sans Mono"
        font.pixelSize: 13
        font.bold: true
        elide: Text.ElideRight
        Accessible.name: "Hindsight Qualität: " + plainText
        HoverHandler { id: statusHover }
        QQC2.ToolTip.visible: statusHover.hovered || stampHover.hovered
        QQC2.ToolTip.delay: 450
        QQC2.ToolTip.text: row.detail
    }
    Text {
        id: stamp
        objectName: "hindsightQualityStamp"
        anchors.right: parent.right
        anchors.rightMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        text: MonitorLogic.hindsightQualityStampText(row.payload)
        color: text.indexOf("FEHLER ") === 0 ? row.warning : row.muted
        font.family: "DejaVu Sans Mono"
        font.pixelSize: 13
        font.bold: true
        HoverHandler { id: stampHover }
    }

    // Source names rotate through a bounded set (see test_datasource_name_bound).
    PlasmaSupport.DataSource {
        id: source
        engine: "executable"
        connectedSources: []
        property bool busy: false
        property int requestId: 0
        property double startedMs: 0
        property string buffer: ""
        property string scriptPath: MonitorLogic.localFilePath(Qt.resolvedUrl("../code/hindsight_answer_quality.py"))
        property string command: "timeout -k 2s 15s python3 -I " + MonitorLogic.shellQuote(scriptPath) + " # skybox-quality-" + (requestId % 4)
        onNewData: function(name, data) {
            if (name !== command) return
            buffer += data["stdout"] || ""
            if (data["exit code"] === undefined) return
            disconnectSource(name); busy = false
            let result = null
            try { result = JSON.parse(buffer.trim()) } catch (error) {}
            row.payload = result && typeof result === "object" && typeof result.status === "string"
                ? result : { status: "invalid", reason: "helper" }
            buffer = ""
        }
    }
    function poll() {
        if (source.busy) {
            if (Date.now() - source.startedMs <= 30000) return
            source.disconnectSource(source.command)
        }
        source.requestId++; source.startedMs = Date.now()
        source.busy = true; source.buffer = ""; source.connectSource(source.command)
    }
    Timer { interval: row.pollIntervalMs; running: true; repeat: true; onTriggered: row.poll() }
    Component.onCompleted: poll()
}
