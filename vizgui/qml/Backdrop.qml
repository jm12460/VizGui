import QtQuick
import QtQuick.Effects
import QtQuick.Shapes
import "."

// The glow behind every screen: three soft color spots. Hidden when
// Glass effects are off.
Item {
    id: root
    visible: Theme.glass
    clip: true

    component Glow: Shape {
        id: glow
        property color tint
        property real diameter: 640
        property real strength: 0.7
        Behavior on tint { ColorAnimation { duration: 500 } }
        width: diameter
        height: diameter
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeWidth: -1
            fillGradient: RadialGradient {
                centerX: glow.diameter / 2; centerY: glow.diameter / 2
                focalX: centerX; focalY: centerY
                centerRadius: glow.diameter / 2; focalRadius: 0
                GradientStop { position: 0.0; color: Qt.rgba(glow.tint.r, glow.tint.g, glow.tint.b, glow.strength) }
                GradientStop { position: 0.55; color: Qt.rgba(glow.tint.r, glow.tint.g, glow.tint.b, glow.strength * 0.35) }
                GradientStop { position: 1.0; color: Qt.rgba(glow.tint.r, glow.tint.g, glow.tint.b, 0) }
            }
            PathAngleArc {
                centerX: glow.diameter / 2; centerY: glow.diameter / 2
                radiusX: glow.diameter / 2; radiusY: glow.diameter / 2
                startAngle: 0; sweepAngle: 360
            }
        }
    }

    // Blurred once as a layer so the gradients don't show bands.
    Item {
        anchors.fill: parent
        layer.enabled: true
        layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 64 }
        Glow { tint: Theme.glowA; diameter: 900; strength: 0.75; x: root.width * 0.38; y: -360 }
        Glow { tint: Theme.glowB; diameter: 760; strength: 0.55; x: root.width * 0.66; y: root.height * 0.30 }
        Glow { tint: Theme.glowC; diameter: 700; strength: 0.45; x: -root.width * 0.12; y: root.height * 0.50 }
    }

    Image {
        anchors.fill: parent
        source: "image://noise/grain"
        fillMode: Image.Tile
        opacity: 0.035
        smooth: false
    }
}
