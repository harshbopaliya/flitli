"""Portable window placement. Geometry stays in the native window manager's units."""

import json
import subprocess
import sys

from .instant import NotNow, Win
from .monitors import Monitor, order
from .portable import check_session


def output(*args):
    return subprocess.check_output(args, text=True, timeout=4, stderr=subprocess.DEVNULL).strip()


class Layout:
    def monitors(self):
        return self.displays

    def windows(self):
        return self.visible

    def front(self):
        return self.visible[0] if self.visible else None


class X11(Layout):
    def __init__(self):
        import mss

        grabber = getattr(mss, "MSS", None) or mss.mss
        with grabber() as display:
            rects = [(m["left"], m["top"], m["width"], m["height"]) for m in display.monitors[1:]]
        self.displays = order([Monitor(0, *rect, rect, primary=i == 0) for i, rect in enumerate(rects)])
        active = int(output("xprop", "-root", "_NET_ACTIVE_WINDOW").split()[-1], 16)
        desktop = output("xprop", "-root", "_NET_CURRENT_DESKTOP").split()[-1]
        stack = output("xprop", "-root", "_NET_CLIENT_LIST_STACKING").partition("#")[2]
        windows = {}
        for line in output("wmctrl", "-lG").splitlines():
            row = line.split(None, 7)
            if len(row) == 8 and row[1] == desktop:
                handle = int(row[0], 16)
                windows[handle] = Win(handle, row[7], tuple(map(int, row[2:6])))
        self.visible = []
        for value in reversed(stack.split(",")):
            handle = int(value, 16)
            if handle not in windows:
                continue
            flags = output("xprop", "-id", hex(handle), "_NET_WM_STATE", "_NET_WM_WINDOW_TYPE")
            if any(key in flags for key in ("_HIDDEN", "_SKIP_TASKBAR", "_DOCK", "_DESKTOP", "_FULLSCREEN")):
                continue
            self.visible.append(windows[handle])
            if len(self.visible) == 4:
                break
        if not self.front() or self.front().hwnd != active:
            raise NotNow("Cannot identify a movable foreground window")

    def apply(self, step):
        target = hex(step.hwnd)
        output("wmctrl", "-ir", target, "-b", "remove,maximized_vert,maximized_horz")
        output("wmctrl", "-ir", target, "-e", "0," + ",".join(map(str, step.rect)))


MAC_WINDOWS = """
const p=Application('System Events').applicationProcesses.whose({frontmost:true})[0];
const rows=[];
const ws=p.windows();
for (let i=0; i<ws.length && rows.length<4; i++){
    const w=ws[i];
    if (w.subrole()!=='AXStandardWindow' || w.attributes.byName('AXMinimized').value()) continue;
    rows.push([i, w.name() || '', w.position().concat(w.size())]);
}
JSON.stringify([p.unixId(),rows]);
"""

MAC_PLACE = """
function run(argv) {
    const [pid,index,title,x,y,width,height]=JSON.parse(argv[0]);
    const p=Application('System Events').applicationProcesses.whose({frontmost:true})[0];
    const w=p.windows[index];
    if(p.unixId()!==pid || (w.name() || '')!==title) throw Error('Window changed');
    w.position=[x,y];
    w.size=[width,height];
}
"""


class Mac(Layout):
    def __init__(self):
        from AppKit import NSScreen

        screens = list(NSScreen.screens())
        if not screens:
            raise NotNow("No active display")
        height = screens[0].frame().size.height

        def rect(frame):
            x, y = frame.origin
            w, h = frame.size
            return tuple(map(round, (x, height - y - h, w, h)))

        self.displays = order([Monitor(0, *rect(s.frame()), rect(s.visibleFrame()), primary=i == 0)
                               for i, s in enumerate(screens)])
        self.pid, rows = json.loads(output("/usr/bin/osascript", "-l", "JavaScript", "-e", MAC_WINDOWS))
        self.visible = [Win(i, title, tuple(box)) for i, title, box in rows]

    def apply(self, step):
        window = next(w for w in self.visible if w.hwnd == step.hwnd)
        args = json.dumps([self.pid, step.hwnd, window.title, *step.rect])
        output("/usr/bin/osascript", "-l", "JavaScript", "-e", MAC_PLACE, args)


def current():
    check_session()
    return Mac() if sys.platform == "darwin" else X11()
