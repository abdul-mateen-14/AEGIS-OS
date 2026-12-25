// Aegis ID — identity card. The island's glass language from
// docs/DESIGN-TOKENS.md: abyss base, one floating card, hairline border,
// the blue ramp for identity accents.
// Signed out: a sign-in form (verifier derived on-device, password never
// sent). Signed in: the OS-owned identity + the portal link for account
// management (passkeys, connections, settings) at aegis-id.pages.dev.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: root
    width: 420
    height: 560
    visible: true
    title: qsTr("Aegis ID")
    color: "#0B1020" // abyss

    Rectangle {
        id: card
        anchors.centerIn: parent
        width: parent.width - 64
        height: 480
        radius: 28
        color: "#11162B"
        border.color: Qt.rgba(1, 1, 1, 0.08)
        border.width: 1

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 32
            spacing: 18

            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                width: 96
                height: 96
                radius: 48
                gradient: Gradient {
                    GradientStop { position: 0.0; color: "#5B8BFF" }
                    GradientStop { position: 1.0; color: "#1D4FEA" }
                }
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
                        // The blue ramp from the card's identity accent,
                        // instead of the Fusion default gray.
                        color: signInButton.enabled ? "#1D4FEA" : Qt.rgba(1, 1, 1, 0.10)
                        border.color: signInButton.enabled
                                      ? Qt.rgba(1, 1, 1, 0.15) : Qt.rgba(1, 1, 1, 0.08)
                    }
                    contentItem: Text {
                        text: signInButton.text
                        font: signInButton.font
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        color: signInButton.enabled ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.45)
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
