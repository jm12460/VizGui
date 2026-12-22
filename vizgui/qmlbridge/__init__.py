"""Bridge between the Qt-free engine and the QML interface (``vizgui/qml``).

Python owns every decision; QML only draws what these objects expose and
calls their slots. The same objects serve standalone mode (an Engine in this
process) and connected mode (a RemoteController talking to a VizGui server),
because both report the same status snapshot and take the same commands.
"""
