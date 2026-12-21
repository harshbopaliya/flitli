"""Small caption and flow panels that don't need full-screen transparency."""

import tkinter as tk

DARK = "#141521"
COLORS = ("#91F1D1", "#B8B1FF", "#FFBACB")


class Card:
    def __init__(self, root, exclude, diagram=False):
        from ..overlay import ghost

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=DARK, padx=14, pady=10, highlightbackground="#41425B", highlightthickness=1)
        self.diagram = diagram
        self.exclude = exclude
        ghost(self.win, False, exclude)
        self.win.bind("<Escape>", lambda e: self.hide())

    def hide(self):
        self.win.withdraw()

    def show(self, title, lines):
        for child in self.win.winfo_children():
            child.destroy()
        header = tk.Frame(self.win, bg=DARK)
        header.pack(fill="x")
        tk.Button(header, text="×", command=self.hide, bg=DARK, fg="white", relief="flat",
                  cursor="hand2").pack(side="right")
        tk.Label(header, text=title, font=("TkDefaultFont", 12, "bold"), bg=DARK,
                 fg="white", justify="left", wraplength=340).pack(side="left")
        for i, line in enumerate(lines):
            if i and self.diagram:
                tk.Label(self.win, text="↓", bg=DARK, fg="#BCC2DC").pack()
            tk.Label(self.win, text=line, bg="#242639", fg=COLORS[i % 3], padx=12, pady=6,
                     font=("TkDefaultFont", 11), wraplength=330).pack(fill="x")
        self.win.update_idletasks()
        x = 24 if self.diagram else max(0, (self.win.winfo_screenwidth() - self.win.winfo_reqwidth()) // 2)
        self.win.geometry(f"+{x}+36")
        self.win.deiconify()
