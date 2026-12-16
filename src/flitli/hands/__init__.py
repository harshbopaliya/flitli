"""CLI-first hands for `flitli do`.

Most everyday tasks need only a shell and a browser. The agent here works in
this order: a shell command, an app's own command-line tool (LibreOffice,
Godot, Blender, ...), the browser through agent-browser, and the screen agent
(`flitli run`) only for what none of those can reach. Text results cost far
fewer tokens than screenshots, so tasks finish faster and cheaper. The user
never sees any of it: they ask, and the file, page or document is there.
"""
