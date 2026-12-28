// Aegis ID — identity card. The island's glass language from
// docs/DESIGN-TOKENS.md: the card IS the window — frameless, ARGB,
// squircle silhouette — brand colors BLACK & WHITE, all of it: the ink
// card (#0A0A0C, the app-icon plate's own black), white type, white
// fields, a WHITE sign-in button. The navy experiment ("#11162B") is
// retired — the user asked exactly this: "why the color is not aegis
// black and white".
// Signed out: a sign-in form (verifier derived on-device, password never
// sent). Signed in: the OS-owned identity + the portal link for account
// management (passkeys, connections, settings) at aegis-id.pages.dev.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: root
    width: 420
    height: 480
    visible: true
    flags: Qt.FramelessWindowHint | Qt.Window
    title: qsTr("Aegis ID")
    color: "transparent" // no square window behind the rounded card

    Rectangle {
        id: card
        anchors.fill: parent
        radius: 28
        color: "#0A0A0C" // the Aegis ink — the mark plate's black, everywhere
        border.color: Qt.rgba(1, 1, 1, 0.14)
        border.width: 1

        // Frameless window chrome: the top strip drags (system move),
        // the top-right glyph closes.
        MouseArea {
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            height: 44
            onPressed: root.startSystemMove()
        }
        Text {
            anchors.top: parent.top
            anchors.right: parent.right
            anchors.margins: 10
            text: qsTr("\u00d7")
            font.pixelSize: 18
            color: Qt.rgba(1, 1, 1, 0.45)
            MouseArea {
                anchors.fill: parent
                anchors.margins: -10
                cursorShape: Qt.PointingHandCursor
                onClicked: root.close()
            }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 32
            spacing: 18

            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                width: 96
                height: 96
                radius: 48
                // Aegis black & white: the same plate as the app icon —
                // black squircle circle, white mark/initial.
                color: "#0A0A0C"
                border.color: Qt.rgba(1, 1, 1, 0.10)
                border.width: 1
                // Signed out: the real Aegis mark. Signed in: the user's
                // own initial — identity, not branding, owns the circle.
                Image {
                    anchors.fill: parent
                    anchors.margins: 24
                    visible: !(AegisId.signedIn && AegisId.displayName.length > 0)
                    source: "qrc:/icons/aegis-mark-glyph.png"
                    fillMode: Image.PreserveAspectFit
                }
                Text {
                    anchors.centerIn: parent
                    visible: AegisId.signedIn && AegisId.displayName.length > 0
                    text: AegisId.displayName.length > 0
                          ? AegisId.displayName[0].toUpperCase()
                          : DeviceInfo.userName[0].toUpperCase()
                    font.pixelSize: 42
                    font.weight: Font.DemiBold
                    color: "#FFFFFF"
                }
            }

            Text {
                Layout.alignment: Qt.AlignHCenter
                text: AegisId.signedIn && AegisId.displayName.length > 0
                      ? AegisId.displayName
                      : (AegisId.signedIn ? AegisId.email : qsTr("Aegis ID"))
                font.pixelSize: 20
                font.weight: Font.DemiBold
                color: "#FFFFFF"
                elide: Text.ElideRight
                Layout.maximumWidth: parent.width - 40
                horizontalAlignment: Text.AlignHCenter
            }

            // ── signed in: identity rows ──
            ColumnLayout {
                visible: AegisId.signedIn
                Layout.fillWidth: true
                spacing: 10

                Repeater {
                    model: [
                        { k: qsTr("Username"), v: AegisId.username || "—" },
                        { k: qsTr("Device"), v: DeviceInfo.hostName },
                        { k: qsTr("System"), v: DeviceInfo.osName }
                    ]
                    delegate: RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: modelData.k
                            font.pixelSize: 13
                            color: Qt.rgba(1, 1, 1, 0.45)
                            Layout.preferredWidth: 84
                        }
                        Text {
                            text: modelData.v
                            font.pixelSize: 14
                            color: "#FFFFFF"
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            // ── signed out: sign-in form ──
            ColumnLayout {
                visible: !AegisId.signedIn
                Layout.fillWidth: true
                spacing: 10

                TextField {
                    id: emailField
                    Layout.fillWidth: true
                    placeholderText: qsTr("email")
                    inputMethodHints: Qt.ImhEmailCharacters | Qt.ImhNoPredictiveText
                    font.pixelSize: 14
                    onAccepted: passField.forceActiveFocus()
                }
                TextField {
                    id: passField
                    Layout.fillWidth: true
                    placeholderText: qsTr("password")
                    echoMode: TextInput.Password
                    font.pixelSize: 14
                    onAccepted: AegisId.signIn(emailField.text, passField.text)
                }
                Button {
                    id: signInButton
                    Layout.fillWidth: true
                    enabled: !AegisId.busy && emailField.text.length > 0 && passField.text.length > 0
                    text: AegisId.busy ? qsTr("Signing in…") : qsTr("Sign in")
                    font.pixelSize: 14
                    onClicked: AegisId.signIn(emailField.text, passField.text)
                    background: Rectangle {
                        radius: 8
                        // Aegis black & white: the enabled button is
                        // WHITE with ink type — the inverse of the mark
                        // plate. Disabled: white at 10%.
                        color: signInButton.enabled ? "#FFFFFF"
                                                    : Qt.rgba(1, 1, 1, 0.10)
                        border.color: signInButton.enabled
                                      ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.08)
                    }
                    contentItem: Text {
                        text: signInButton.text
                        font: signInButton.font
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        color: signInButton.enabled ? "#0A0A0C"
                                                    : Qt.rgba(1, 1, 1, 0.45)
                    }
                }
                Text {
                    visible: AegisId.error.length > 0
                    Layout.fillWidth: true
                    text: AegisId.error
                    font.pixelSize: 12
                    color: "#FF5B6E"
                    wrapMode: Text.WordWrap
                }
            }

            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Qt.rgba(1, 1, 1, 0.08)
            }

            // ── account management + session ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Button {
                    visible: AegisId.signedIn
                    text: qsTr("Manage your Aegis ID")
                    font.pixelSize: 12
                    onClicked: AegisId.openPortal()
                }
                Button {
                    visible: AegisId.signedIn
                    text: qsTr("Sign out")
                    font.pixelSize: 12
                    flat: true
                    onClicked: AegisId.signOut()
                }
                Item { Layout.fillWidth: true }
            }

            Text {
                Layout.fillWidth: true
                text: qsTr("No telemetry. Your password never leaves this device —")
                      + qsTr(" manage passkeys and connections at aegis-id.pages.dev.")
                font.pixelSize: 12
                color: Qt.rgba(1, 1, 1, 0.55)
                wrapMode: Text.WordWrap
            }
        }
    }
}
