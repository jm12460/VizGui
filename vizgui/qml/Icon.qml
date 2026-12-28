import QtQuick
import "."

// Line icons drawn from SVG path data (Lucide shapes, ISC license), tinted
// with `color`. Filled shapes (play, pause, skip) use `fill`.
Item {
    id: icon
    property string name: ""
    property color color: Theme.text
    property real size: 18
    property real stroke: 2

    readonly property var shapes: ({
        "play":     { fill: true,  d: '<polygon points="6 3 20 12 6 21 6 3"/>' },
        "pause":    { fill: true,  d: '<rect x="14" y="4" width="4" height="16" rx="1"/><rect x="6" y="4" width="4" height="16" rx="1"/>' },
        "prev":     { fill: true,  d: '<polygon points="19 20 9 12 19 4 19 20"/><rect x="4" y="5" width="2.5" height="14"/>' },
        "next":     { fill: true,  d: '<polygon points="5 4 15 12 5 20 5 4"/><rect x="17.5" y="5" width="2.5" height="14"/>' },
        "stop":     { fill: true,  d: '<rect x="5" y="5" width="14" height="14" rx="2"/>' },
        "dots":     { fill: true,  d: '<circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/>' },
        "back10":   { d: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>' },
        "fwd30":    { d: '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>' },
        "search":   { d: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>' },
        "chevronDown":  { d: '<path d="m6 9 6 6 6-6"/>' },
        "chevronUp":    { d: '<path d="m18 15-6-6-6 6"/>' },
        "chevronLeft":  { d: '<path d="m15 18-6-6 6-6"/>' },
        "chevronRight": { d: '<path d="m9 18 6-6-6-6"/>' },
        "power":    { d: '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>' },
        "keyboard": { d: '<rect width="20" height="14" x="2" y="5" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M6 13h.01M18 13h.01M9 15h6"/>' },
        "undo":     { d: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>' },
        "home":     { d: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>' },
        "menu":     { d: '<path d="M4 6h16M4 12h16M4 18h16"/>' },
        "minus":    { d: '<path d="M5 12h14"/>' },
        "plus":     { d: '<path d="M5 12h14M12 5v14"/>' },
        "settings": { d: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>' },
        "input":    { d: '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><path d="m10 17 5-5-5-5"/><path d="M15 12H3"/>' },
        "exit":     { d: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>' },
        "mute":     { d: '<path d="M11 4.7a.7.7 0 0 0-1.2-.5L6.4 7.6A1.4 1.4 0 0 1 5.4 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.4a1.4 1.4 0 0 1 1 .4l3.4 3.4a.7.7 0 0 0 1.2-.5z"/><path d="m22 9-6 6M16 9l6 6"/>' },
        "sun":      { d: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>' },
        "person":   { d: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>' },
        "phone":    { d: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/>' },
        "monitor":  { d: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>' },
        "copy":     { d: '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M4 16V5a1 1 0 0 1 1-1h11"/>' },
        "restart":  { d: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="m10 9 5 3-5 3z"/>' },
        "layers":   { d: '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 12 10 5 10-5"/><path d="m2 17 10 5 10-5"/>' },
        "folder":   { d: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>' },
        "expand":   { d: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>' },
        "remote":   { d: '<rect x="7" y="2" width="10" height="20" rx="3"/><circle cx="12" cy="8" r="2"/><path d="M10 14h4M10 17h4"/>' },
        "subtitles":{ d: '<rect width="18" height="14" x="3" y="5" rx="2"/><path d="M7 15h4M15 15h2M7 11h2M13 11h4"/>' },
        "audio":    { d: '<path d="M2 10v3M6 6v11M10 3v18M14 8v7M18 5v13M22 10v3"/>' },
        "check":    { d: '<path d="M20 6 9 17l-5-5"/>' },
        "warn":     { d: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4M12 17h.01"/>' },
        "error":    { d: '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6M9 9l6 6"/>' },
        "info":     { d: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>' },
        "sync":     { d: '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>' },
        "tv":       { d: '<rect width="20" height="15" x="2" y="7" rx="2"/><polyline points="17 2 12 7 7 2"/>' },
        "close":    { d: '<path d="M18 6 6 18M6 6l12 12"/>' },
        "lock":     { d: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>' }
    })

    readonly property var shape: shapes[name] || shapes["info"]

    implicitWidth: size
    implicitHeight: size
    width: size
    height: size

    Image {
        anchors.fill: parent
        sourceSize: Qt.size(Math.ceil(icon.size * 2), Math.ceil(icon.size * 2))
        fillMode: Image.PreserveAspectFit
        smooth: true
        source: {
            // SVG Tiny has no #AARRGGBB: paint in #RRGGBB and carry alpha as opacity.
            const hex = v => ("0" + Math.round(v * 255).toString(16)).slice(-2)
            const c = "#" + hex(icon.color.r) + hex(icon.color.g) + hex(icon.color.b)
            const paint = (icon.shape.fill ? 'fill="' + c + '" stroke="none"'
                                           : 'fill="none" stroke="' + c + '" stroke-width="' + icon.stroke
                                             + '" stroke-linecap="round" stroke-linejoin="round"')
                          + ' opacity="' + icon.color.a.toFixed(2) + '"'
            const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" ' + paint + '>'
                        + icon.shape.d + '</svg>'
            return "data:image/svg+xml;utf8," + encodeURIComponent(svg)
        }
    }
}
