"""Display-only text. Nothing in the note is evaluated as a command."""

import re


def note_options(args):
    if not isinstance(args, dict):
        raise ValueError("Expected note options")
    result = {}
    for key in ("foreground", "background"):
        if key in args:
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(args[key])):
                raise ValueError("Use #RRGGBB colors")
            result[key] = args[key]
    if "size" in args:
        if type(args["size"]) is not int:
            raise ValueError("Expected an integer font size")
        result["size"] = min(32, max(11, args["size"]))
    if "text" in args:
        if not isinstance(args["text"], str) or len(args["text"]) > 12000:
            raise ValueError("Use at most 12000 characters")
        result["text"] = args["text"]
    if not result:
        raise ValueError("Provide text or a style")
    return result


def draggable(widget, win):
    def start(event):
        widget.offset = (event.x_root - win.winfo_x(), event.y_root - win.winfo_y())

    def move(event):
        dx, dy = widget.offset
        x = min(max(0, event.x_root - dx), max(0, win.winfo_screenwidth() - win.winfo_width()))
        y = min(max(0, event.y_root - dy), max(0, win.winfo_screenheight() - win.winfo_height()))
        win.geometry(f"+{x}+{y}")

    widget.configure(cursor="fleur")
    widget.bind("<ButtonPress-1>", start)
    widget.bind("<B1-Motion>", move)


class Note:
    def __init__(self, root, exclude):
        import tkinter as tk
        from ..overlay import ghost

        self.win = win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#181925", highlightthickness=1, highlightbackground="#43465C")
        win.geometry("+30+110")
        header = tk.Frame(win, bg="#181925")
        header.pack(fill="x")
        tk.Button(header, text="×", command=self.hide, relief="flat", bg="#181925",
                  fg="white", cursor="hand2").pack(side="right")
        self.copy_button = tk.Button(header, text="Copy", command=self.copy, relief="flat",
                                     bg="#181925", fg="#91F1D1", cursor="hand2")
        self.copy_button.pack(side="right")
        for symbol, amount in (("A+", 2), ("A−", -2)):
            tk.Button(header, text=symbol, relief="flat", bg="#181925", fg="white",
                      cursor="hand2", command=lambda n=amount: self.update(
                          {"size": min(32, max(11, self.size + n))})).pack(side="right")
        grip = tk.Label(header, text="⠿   FLITLI    /    NOTE", anchor="w", padx=12, pady=6,
                        bg="#181925", fg="#91F1D1")
        grip.pack(fill="x", expand=True)
        draggable(grip, win)
        self.body = tk.Text(win, wrap="word", bd=0, padx=18, pady=14, bg="#202233",
                            fg="#FAFAFF", state="disabled", spacing2=4, spacing3=6)
        scroll = tk.Scrollbar(win, command=self.body.yview)
        self.body.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.body.pack(fill="both", expand=True)
        self.size, self.text = 16, ""
        ghost(win, False, exclude)

    def copy(self):
        if self.text:
            self.win.clipboard_clear()
            self.win.clipboard_append(self.text)
            self.copy_button.configure(text="Copied")

    def hide(self):
        self.text = ""
        self.win.withdraw()
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        self.body.configure(state="disabled")

    def update(self, options):
        self.copy_button.configure(text="Copy")
        self.text = options.get("text", self.text)
        self.size = options.get("size", self.size)
        colors = {k: options[k] for k in ("foreground", "background") if k in options}
        self.body.configure(**colors)
        if not self.text:
            self.hide()
            return
        family = "Nirmala UI" if self.win.tk.call("tk", "windowingsystem") == "win32" else "Noto Sans"
        self.body.configure(state="normal", font=(family, self.size), width=1, height=1)
        self.body.delete("1.0", "end")
        self.body.insert("1.0", self.text)
        self.body.configure(state="disabled")
        w = min(560, self.win.winfo_screenwidth() - 60)
        self.win.geometry(f"{w}x110")
        self.win.update_idletasks()
        pixels = self.body.count("1.0", "end", "update", "ypixels")
        if isinstance(pixels, tuple):
            pixels = pixels[0]
        h = min(self.win.winfo_screenheight() - 145, max(110, (pixels or 40) + 76))
        self.win.geometry(f"{w}x{h}")
        self.win.deiconify()
        self.win.lift()
