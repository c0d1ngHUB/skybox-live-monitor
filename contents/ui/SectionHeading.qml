import QtQuick

Text {
    id: heading
    color: "#B7D6E6"
    style: Text.Raised
    styleColor: "#4D697D"
    font.bold: true
    font.pixelSize: 30
    font.letterSpacing: 2
    font.underline: true

    // Static shadow behind the heading without a shader or a second a11y label.
    Text {
        objectName: "headingShadow"
        x: 2
        y: 2
        z: -1
        text: heading.text
        font: heading.font
        color: "#AA172838"
        Accessible.ignored: true
    }
}
