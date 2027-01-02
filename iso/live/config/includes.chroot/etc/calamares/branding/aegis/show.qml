/* AEGIS OS installer slideshow — a calm, dark screen behind the install
 * progress: the mark, three slow-crossfading feature slides, and a steady
 * reminder that the disk is being rewritten and nothing is lost.
 * Plain QtQuick 2.0 only — the packages shipped with the installer.
 */
import QtQuick 2.0;

Rectangle {
    id: root
    color: "#0b0e14"
    anchors.fill: parent

    // ----- three slides, one visible at a time -------------------------
    property int current: 0
    property var slides: [
        {
            title: qsTr("Private by design"),
            body: qsTr("AEGIS ID keeps your accounts and passwords end-to-end encrypted: the vault is unlocked only on your devices, and the server never sees a password.")
        },
        {
            title: qsTr("Calm and fast"),
            body: qsTr("The Skia-drawn desktop renders every surface directly — no compositing detours — so the shell stays fluid even on modest hardware.")
        },
        {
            title: qsTr("One identity everywhere"),
            body: qsTr("Your Aegis ID is the same on the browser, the phone and this OS: one account, one avatar, one vault, synced without a cloud in the middle.")
        }
    ]

    Timer {
        id: advance
        interval: 6000
        repeat: true
        running: true
        onTriggered: root.current = (root.current + 1) % root.slides.length
    }

    Column {
        anchors.centerIn: parent
        spacing: 26

        Image {
            source: "logo.png"
            anchors.horizontalCenter: parent.horizontalCenter
            width: 190
            height: 190
            fillMode: Image.PreserveAspectFit
            smooth: true
        }

        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: qsTr("AEGIS OS")
            color: "#e8ecf4"
            font.pixelSize: 34
            font.weight: Font.DemiBold
            font.letterSpacing: 6
        }

        Item {
            width: 560
            height: 92
            anchors.horizontalCenter: parent.horizontalCenter

            Repeater {
                model: root.slides.length

                Column {
                    spacing: 10
                    anchors.fill: parent
                    opacity: root.current === index ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: 700; easing.type: Easing.InOutQuad } }

                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: root.slides[index].title
                        color: "#5ee1c6"
                        font.pixelSize: 20
                        font.weight: Font.DemiBold
                        font.letterSpacing: 1.2
                    }

                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        text: root.slides[index].body
                        color: "#9aa5bd"
                        font.pixelSize: 14
                    }
                }
            }
        }

        // slide dots
        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 8

            Repeater {
                model: root.slides.length

                Rectangle {
                    width: 8
                    height: 8
                    radius: 4
                    color: root.current === index ? "#5ee1c6" : "#2a3245"
                    Behavior on color { ColorAnimation { duration: 500 } }
                }
            }
        }

        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            width: 470
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: qsTr("Your disk is being rewritten with AEGIS OS. When the installer finishes, the machine reboots into the installed system — every file stays.")
            color: "#8b93a7"
            font.pixelSize: 14
            font.letterSpacing: 0.4
        }
    }
}
