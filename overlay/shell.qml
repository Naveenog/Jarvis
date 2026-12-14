import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland

ShellRoot {
    id: root

    property string voiceState: "idle"
    property real level: 0
    property string role: ""
    property string detail: ""
    property string task: ""
    property string taskKind: ""
    property var job: null
    property var approval: null
    property string resolvingApprovalId: ""
    property bool approvalGrabWanted: false
    property bool hidden: false
    property double nowMs: Date.now()
    property double toastStartMs: 0
    property string lastJobId: ""
    property string lastJobStatus: ""

    readonly property bool listening: voiceState === "listening"
    readonly property bool thinking: voiceState === "thinking"
    readonly property bool speaking: voiceState === "speaking"
    readonly property bool voiceActive: listening || thinking || speaking
    readonly property bool approvalActive: approval !== null
    readonly property string approvalId: approval && approval.id ? String(approval.id) : ""
    readonly property string approvalTool: approval && approval.tool ? String(approval.tool) : ""
    readonly property string approvalPreview: approval && approval.preview ? String(approval.preview) : ""
    readonly property string approvalRisk: approval && approval.risk ? String(approval.risk).toUpperCase() : "CONFIRM"
    readonly property bool approvalBusy: resolvingApprovalId.length > 0

    readonly property string jobStatus: job && job.status ? String(job.status) : ""
    readonly property bool jobRunning: jobIsRunning()
    readonly property bool jobDone: jobIsDone()
    // Start the toast clock only after Jarvis has finished speaking/thinking so
    // a long reply cannot consume the 3-second completion toast.
    readonly property bool jobToastVisible: {
        if (!jobIsDone()) return false;
        if (thinking || speaking) return false;
        return toastStartMs > 0 && (nowMs - toastStartMs) < 3200;
    }
    readonly property bool shown: !hidden && (approvalActive || voiceActive || jobRunning || jobToastVisible)

    function jobIsRunning() {
        if (!job) return false;
        const status = String(job.status || "");
        return status === "running" || status === "playing" || status === "paused";
    }

    function jobIsDone() {
        return !!job && !jobIsRunning();
    }

    onJobChanged: {
        const id = job ? String(job.id || "") : "";
        const status = job ? String(job.status || "") : "";
        if (id === lastJobId && status === lastJobStatus) return;
        lastJobId = id;
        lastJobStatus = status;
        const done = !!job && !(status === "running" || status === "playing" || status === "paused");
        const finished = job && job.finished_at ? Number(job.finished_at) * 1000 : 0;
        const recent = !finished || (Date.now() - finished) < 15000;
        const busyVoice = voiceState === "thinking" || voiceState === "speaking";
        if (done && recent && !busyVoice) toastStartMs = Date.now();
        else if (!done) toastStartMs = 0;
    }
    onThinkingChanged: {
        if (!thinking && !speaking && jobIsDone()) toastStartMs = Date.now();
    }
    onSpeakingChanged: {
        if (!speaking && !thinking && jobIsDone()) toastStartMs = Date.now();
    }
    onApprovalChanged: {
        const id = approval && approval.id ? String(approval.id) : "";
        if (!id || id !== resolvingApprovalId) resolvingApprovalId = "";
        // The state file is polled, so this also re-arms the focus grab if the
        // compositor released it for any reason while the decision is pending.
        approvalGrabWanted = approvalActive && !hidden;
        if (approvalActive && !hidden) approvalKeys.forceActiveFocus();
    }
    onHiddenChanged: {
        if (hidden) {
            approvalGrabWanted = false;
        } else if (approvalActive) {
            approvalGrabWanted = true;
            approvalKeys.forceActiveFocus();
        }
    }

    readonly property color accent: {
        if (approvalActive) return "#fbbf24";
        if (listening) return "#34d399";
        if (thinking) return "#a78bfa";
        if (speaking) return "#22d3ee";
        if (jobStatus === "error" || jobStatus === "stopped") return "#f87171";
        if (jobStatus === "done") return "#4ade80";
        if (jobStatus === "paused") return "#fbbf24";
        if (jobKind() === "media") return "#22d3ee";
        if (jobKind() === "document") return "#c084fc";
        return "#67e8f9";
    }

    function jobKind() {
        if (job && job.kind) return String(job.kind);
        return taskKind;
    }

    function jobTitle() {
        if (job && job.title) return String(job.title);
        return task;
    }

    function jobDetail() {
        if (job && job.detail) return String(job.detail);
        if (task.length && task !== jobTitle()) return task;
        return "";
    }

    function resolveApproval(approved, always) {
        if (!approvalActive || approvalBusy) return;
        const id = approvalId;
        if (!id.length) return;
        resolvingApprovalId = id;
        approvalProcess.command = [
            "curl", "-sS", "-m", "4", "-X", "POST",
            "http://127.0.0.1:8765/api/approvals/" + encodeURIComponent(id),
            "-H", "Content-Type: application/json",
            "--data", JSON.stringify({ approved: approved, always: always === true })
        ];
        approvalProcess.running = true;
    }

    function openWebApp(): void {
        webAppProcess.startDetached();
    }

    readonly property string title: {
        if (approvalActive) return "Approval needed";
        if (listening) return "Listening…";
        if (thinking) {
            if (jobKind() === "document") return "Writing…";
            if (jobKind() === "command") return "Working…";
            return "Thinking…";
        }
        if (speaking) return "Speaking…";
        if (jobStatus === "done") return "Done";
        if (jobStatus === "error") return "Couldn't finish";
        if (jobStatus === "stopped") return "Stopped";
        if (jobStatus === "paused") return "Paused";
        if (jobKind() === "media") return "Now playing";
        if (jobKind() === "document") return "Writing…";
        if (jobKind() === "command") return "Running command…";
        if (jobRunning) return "Working…";
        return "";
    }

    readonly property string subtitle: {
        if (approvalActive) {
            const obj = jobTitle();
            if (obj.length && obj !== "Done") return obj;
            return "Review the request below to continue";
        }
        if (listening) return detail.length ? detail : "Speak now — release to send";
        if (thinking) {
            const obj = jobTitle();
            if (obj.length) return obj;
            if (!detail.length) return "Working on it…";
            return role === "user" ? "“" + detail + "”" : detail;
        }
        if (speaking) {
            const obj = jobTitle();
            if (obj.length && obj !== "Done") return obj;
            return detail.length ? detail : "Jarvis is answering";
        }
        const d = jobDetail();
        const t = jobTitle();
        if (d.length && t.length && d !== t) return t + " — " + d;
        if (d.length) return d;
        if (t.length) return t;
        return "";
    }

    // A smoothed microphone level keeps the bars from twitching.
    property real shownLevel: 0
    onLevelChanged: shownLevel = level
    Behavior on shownLevel {
        NumberAnimation { duration: 90; easing.type: Easing.OutQuad }
    }

    // Shared clock for the speaking bars and thinking dots.
    property real tick: 0
    NumberAnimation {
        target: root
        property: "tick"
        from: 0
        to: Math.PI * 2
        duration: 1100
        loops: Animation.Infinite
        running: root.speaking || root.thinking || root.jobRunning
    }

    Timer {
        interval: 200
        running: root.jobToastVisible
        repeat: true
        onTriggered: root.nowMs = Date.now()
    }

    FileView {
        id: stateFile
        path: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/jarvis-overlay.json"
        watchChanges: true
        preload: true
        onLoaded: root.readState()
        onTextChanged: root.readState()
        onFileChanged: reload()
        Component.onCompleted: root.readState()
    }

    // FileView's inotify watch can miss rapid in-place rewrites on some Qt
    // versions. Poll the tiny state file so the pill never gets stuck on an
    // old task or an old idle state.
    Timer {
        interval: 120
        running: true
        repeat: true
        onTriggered: stateFile.reload()
    }

    Process {
        id: approvalProcess
        running: false
        command: []
        onExited: (exitCode, exitStatus) => {
            if (exitCode !== 0)
                console.log("Jarvis approval request failed", exitCode, exitStatus);
            approvalResetTimer.restart();
        }
    }

    Process {
        id: webAppProcess
        command: [
            "/bin/sh", "-c",
            "if command -v brave >/dev/null 2>&1; then brave 'http://127.0.0.1:8765/' >/dev/null 2>&1; else xdg-open 'http://127.0.0.1:8765/' >/dev/null 2>&1; fi"
        ]
        onExited: (exitCode, exitStatus) => {
            if (exitCode !== 0)
                console.log("Jarvis could not open the web app", exitCode, exitStatus);
        }
    }

    Timer {
        id: approvalResetTimer
        interval: 1600
        running: false
        repeat: false
        onTriggered: root.resolvingApprovalId = ""
    }

    function readState(): void {
        try {
            const data = JSON.parse(stateFile.text() || "{}");
            if (typeof data.state === "string")
                root.voiceState = data.state;
            root.level = Math.max(0, Math.min(1, Number(data.level) || 0));
            root.role = String(data.role || "");
            root.detail = String(data.text || "");
            root.task = String(data.task || "");
            root.taskKind = String(data.task_kind || "");
            root.job = data.job && typeof data.job === "object" ? data.job : null;
            root.approval = data.approval && typeof data.approval === "object" ? data.approval : null;
            root.hidden = data.hidden === true;
            root.nowMs = Date.now();
        } catch (e) {
            // A read can land between truncate and write; keep the last good state.
        }
    }

    PanelWindow {
        id: panel
        screen: Quickshell.screens.find(s => s.name === Hyprland.focusedMonitor?.name) ?? null

        visible: true
        color: "transparent"
        exclusionMode: ExclusionMode.Ignore
        exclusiveZone: 0
        WlrLayershell.namespace: "jarvis:overlay"
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: root.approvalActive && root.shown ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

        anchors {
            bottom: true
            left: true
            right: true
        }
        margins {
            bottom: 32
        }
        // Keep a stable surface height so showing the approval card never
        // depends on a layer-surface resize. The transparent area is still
        // click-through because only the visible popup is in the input mask.
        implicitHeight: 288

        // The capsule stays click-through unless it is actually shown. While
        // shown it accepts pointer input so a double tap can open the web app;
        // the approval card replaces it in the mask during a decision.
        mask: Region {
            item: root.shown ? (root.approvalActive ? approvalCard : pill) : null
        }

        // While a decision is pending, ask Hyprland to give this layer the
        // keyboard so Enter/Esc work without clicking first. The state poll
        // re-arms the grab if the compositor releases it before the decision.
        HyprlandFocusGrab {
            id: approvalGrab
            windows: [panel]
            active: root.approvalActive && root.shown && root.approvalGrabWanted
            onCleared: root.approvalGrabWanted = false
        }

        Rectangle {
            id: halo
            anchors.horizontalCenter: pill.horizontalCenter
            anchors.verticalCenter: pill.verticalCenter
            width: pill.width + 16
            height: pill.height + 16
            radius: height / 2
            color: "transparent"
            border.width: 8
            border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.045)
            opacity: pill.opacity
            scale: pill.scale
        }

        Rectangle {
            id: pill
            anchors.horizontalCenter: parent.horizontalCenter
            y: parent.height - height - 19 + (root.shown ? 0 : 12)
            width: 520
            height: 74
            radius: 28
            color: "#f20a1218"
            border.width: 1
            border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.30)

            opacity: root.shown ? 1 : 0
            scale: root.shown ? 1 : 0.94

            Behavior on opacity {
                NumberAnimation { duration: 170; easing.type: Easing.OutCubic }
            }
            Behavior on scale {
                NumberAnimation { duration: 190; easing.type: Easing.OutBack; easing.overshoot: 1.08 }
            }
            Behavior on y {
                NumberAnimation { duration: 190; easing.type: Easing.OutCubic }
            }

            Rectangle {
                anchors.fill: parent
                anchors.margins: 1
                radius: parent.radius - 1
                color: "transparent"
                border.width: 1
                border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.07)
            }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 18
                anchors.topMargin: 10
                anchors.bottomMargin: 10
                spacing: 12

                Item {
                    Layout.preferredWidth: 34
                    Layout.preferredHeight: 34
                    Layout.alignment: Qt.AlignVCenter

                    Rectangle {
                        anchors.centerIn: parent
                        width: 34
                        height: 34
                        radius: 17
                        color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.10)
                        scale: root.listening ? 1 + root.shownLevel * 0.65
                                             : root.speaking ? 1.08 : 1
                        Behavior on scale {
                            NumberAnimation { duration: 100 }
                        }
                    }

                    Rectangle {
                        anchors.centerIn: parent
                        width: 30
                        height: 30
                        radius: 15
                        color: "transparent"
                        border.width: 1.5
                        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.45)
                        opacity: root.listening ? 0.9 : 0
                        scale: root.listening ? 1 + root.shownLevel * 0.35 : 1

                        Behavior on opacity {
                            NumberAnimation { duration: 150 }
                        }
                        Behavior on scale {
                            NumberAnimation { duration: 90 }
                        }
                    }

                    Rectangle {
                        anchors.centerIn: parent
                        width: 24
                        height: 24
                        radius: 12
                        color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.18)
                    }

                    Image {
                        anchors.centerIn: parent
                        width: 22
                        height: 22
                        source: "logo-white.png"
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                        mipmap: true
                        opacity: 0.96
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 2

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            Layout.fillWidth: true
                            text: root.title
                            color: "#f1f5f9"
                            font.family: "Noto Sans"
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            elide: Text.ElideRight
                        }

                        Rectangle {
                            visible: root.approvalActive || root.jobRunning || root.jobDone
                            radius: 8
                            color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.12)
                            border.width: 1
                            border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.20)
                            implicitHeight: 18
                            implicitWidth: kindLabel.implicitWidth + 12
                            Layout.alignment: Qt.AlignVCenter

                            Text {
                                id: kindLabel
                                anchors.centerIn: parent
                                text: {
                                    if (root.approvalActive) return "APPROVAL";
                                    const k = root.jobKind();
                                    if (k === "media") return "MEDIA";
                                    if (k === "document") return "DOCUMENT";
                                    if (k === "command") return "COMMAND";
                                    if (k === "chat") return "CHAT";
                                    return String(k || "TASK").toUpperCase();
                                }
                                color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.95)
                                font.family: "Noto Sans"
                                font.pixelSize: 8
                                font.weight: Font.DemiBold
                                font.letterSpacing: 0.8
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.subtitle
                        color: "#93a4b5"
                        font.family: "Noto Sans"
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        visible: text.length > 0
                    }

                    Rectangle {
                        visible: root.job && root.job.progress !== null && root.job.progress !== undefined && root.jobKind() === "media"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 3
                        radius: 1.5
                        color: Qt.rgba(1, 1, 1, 0.08)

                        Rectangle {
                            height: parent.height
                            radius: parent.radius
                            width: parent.width * Math.max(0, Math.min(1, Number(root.job ? root.job.progress : 0) || 0))
                            color: root.accent
                            Behavior on width { NumberAnimation { duration: 250; easing.type: Easing.OutCubic } }
                        }
                    }
                }

                Item {
                    Layout.preferredWidth: 44
                    Layout.preferredHeight: 26
                    Layout.alignment: Qt.AlignVCenter

                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom
                        spacing: 3
                        visible: root.listening || root.speaking

                        Repeater {
                            model: 5

                            Rectangle {
                                required property int index
                                width: 3
                                radius: 1.5
                                color: root.accent
                                height: root.listening
                                    ? 4 + root.shownLevel * (10 + index * 2.2)
                                    : 5 + (0.5 + 0.5 * Math.sin(root.tick * 2 + index * 0.8)) * 16

                                Behavior on height {
                                    NumberAnimation { duration: 70 }
                                }
                            }
                        }
                    }

                    Row {
                        anchors.centerIn: parent
                        spacing: 4
                        visible: root.thinking || (root.jobRunning && !root.listening && !root.speaking)

                        Repeater {
                            model: 3

                            Rectangle {
                                required property int index
                                width: 5
                                height: 5
                                radius: 2.5
                                color: root.accent
                                opacity: 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(root.tick * 2 - index * 0.9))
                            }
                        }
                    }

                    Text {
                        anchors.centerIn: parent
                        visible: root.approvalActive
                        text: "!"
                        color: root.accent
                        font.pixelSize: 18
                        font.weight: Font.Bold
                    }

                    Text {
                        anchors.centerIn: parent
                        visible: root.jobDone && !root.voiceActive && !root.approvalActive
                        text: root.jobStatus === "error" ? "!" : (root.jobStatus === "stopped" ? "■" : "✓")
                        color: root.accent
                        font.pixelSize: 18
                        font.weight: Font.Bold
                    }
                }
            }

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.LeftButton
                cursorShape: Qt.PointingHandCursor
                onDoubleClicked: {
                    console.log("Jarvis: pill double-tap");
                    root.openWebApp();
                }
            }
        }

        Rectangle {
            id: approvalCard
            visible: root.approvalActive
            z: 2
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: pill.top
            anchors.bottomMargin: 10
            width: 560
            height: 154
            radius: 22
            color: "#f20a1218"
            border.width: 1
            border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.52)

            opacity: root.approvalActive && root.shown ? 1 : 0
            scale: root.approvalActive && root.shown ? 1 : 0.97
            Behavior on opacity {
                NumberAnimation { duration: 160; easing.type: Easing.OutCubic }
            }
            Behavior on scale {
                NumberAnimation { duration: 180; easing.type: Easing.OutBack; easing.overshoot: 1.05 }
            }

            MouseArea {
                anchors.fill: parent
                z: -1
                onClicked: {
                    if (!root.approvalActive) return;
                    root.approvalGrabWanted = true;
                    approvalKeys.forceActiveFocus();
                }
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 14
                anchors.topMargin: 12
                anchors.bottomMargin: 12
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 9

                    Rectangle {
                        Layout.preferredWidth: 25
                        Layout.preferredHeight: 25
                        radius: 12.5
                        color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.14)
                        border.width: 1
                        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.38)

                        Text {
                            anchors.centerIn: parent
                            text: "!"
                            color: root.accent
                            font.family: "Noto Sans"
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 0

                        Text {
                            Layout.fillWidth: true
                            text: "Approval required"
                            color: "#fde68a"
                            font.family: "Noto Sans"
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            elide: Text.ElideRight
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.approvalTool.length ? root.approvalTool : "Jarvis wants to continue"
                            color: "#8fa3b7"
                            font.family: "Noto Sans Mono"
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                    }

                    Rectangle {
                        Layout.alignment: Qt.AlignVCenter
                        implicitHeight: 18
                        implicitWidth: riskLabel.implicitWidth + 12
                        radius: 7
                        color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.10)
                        border.width: 1
                        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.24)

                        Text {
                            id: riskLabel
                            anchors.centerIn: parent
                            text: root.approvalRisk
                            color: root.accent
                            font.family: "Noto Sans"
                            font.pixelSize: 8
                            font.weight: Font.DemiBold
                            font.letterSpacing: 0.7
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    text: root.approvalPreview.length ? root.approvalPreview : "No preview available."
                    color: "#d5dee8"
                    font.family: "Noto Sans Mono"
                    font.pixelSize: 10
                    lineHeight: 1.15
                    wrapMode: Text.WrapAnywhere
                    maximumLineCount: 3
                    elide: Text.ElideRight
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Text {
                        Layout.fillWidth: true
                        text: root.approvalBusy ? "Sending decision…" : "Enter approves · Esc denies"
                        color: "#7f93a7"
                        font.family: "Noto Sans"
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }

                    Rectangle {
                        id: alwaysButton
                        Layout.preferredWidth: 106
                        Layout.preferredHeight: 27
                        radius: 8
                        opacity: root.approvalBusy ? 0.5 : 1
                        color: alwaysMouse.containsMouse ? "#3a2a0e" : "#261c0c"
                        border.width: 1
                        border.color: "#fbbf2480"

                        Text {
                            anchors.centerIn: parent
                            text: "Always approve"
                            color: "#fde68a"
                            font.family: "Noto Sans"
                            font.pixelSize: 10
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            id: alwaysMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !root.approvalBusy
                            onClicked: root.resolveApproval(true, true)
                        }
                    }

                    Rectangle {
                        id: denyButton
                        Layout.preferredWidth: 64
                        Layout.preferredHeight: 27
                        radius: 8
                        opacity: root.approvalBusy ? 0.5 : 1
                        color: denyMouse.containsMouse ? "#3a161e" : "#261118"
                        border.width: 1
                        border.color: "#f8717180"

                        Text {
                            anchors.centerIn: parent
                            text: "Deny"
                            color: "#fda4af"
                            font.family: "Noto Sans"
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            id: denyMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !root.approvalBusy
                            onClicked: root.resolveApproval(false)
                        }
                    }

                    Rectangle {
                        id: approveButton
                        Layout.preferredWidth: 78
                        Layout.preferredHeight: 27
                        radius: 8
                        opacity: root.approvalBusy ? 0.5 : 1
                        color: approveMouse.containsMouse ? "#123b2b" : "#0c2a20"
                        border.width: 1
                        border.color: "#34d39980"

                        Text {
                            anchors.centerIn: parent
                            text: "Approve"
                            color: "#a7f3d0"
                            font.family: "Noto Sans"
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            id: approveMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !root.approvalBusy
                            onClicked: root.resolveApproval(true)
                        }
                    }
                }
            }
        }

        FocusScope {
            id: approvalKeys
            anchors.fill: parent
            focus: root.approvalActive
            Keys.onPressed: (event) => {
                if (!root.approvalActive || root.approvalBusy) return;
                if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                    root.resolveApproval(true);
                    event.accepted = true;
                } else if (event.key === Qt.Key_Escape) {
                    root.resolveApproval(false);
                    event.accepted = true;
                }
            }
        }
    }
}
