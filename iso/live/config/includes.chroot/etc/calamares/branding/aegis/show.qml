/* AEGIS OS installer slideshow — one calm screen behind the install
 * progress: the mark, the name, and what is happening to the disk. */
import QtQuick 2.0;

Rectangle {
    id: root
    color: "#0b0e14"
    anchors.fill: parent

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

        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            width: 460
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: qsTr("Your disk is being rewritten with AEGIS OS. When the installer finishes, the machine reboots into the installed system — every file stays.")
            color: "#8b93a7"
            font.pixelSize: 15
            font.letterSpacing: 0.4
        }
    }
}
