"""Dialogs and popups styled with the Windows app's ttk theme."""
import tkinter as tk
from tkinter import simpledialog, ttk

from .appearance import set_title_bar


class FavoriteActionsPopup(ttk.Frame):
    def __init__(self, app, anchor, location):
        super().__init__(app.root, style="Card.TFrame", padding=5)
        self.app = app
        self.anchor = anchor
        self.focus_check = None
        self.items = (
            ttk.Button(self, text=app.tr("修改名称"), style="MenuItem.TButton", width=16,
                       command=lambda: self.choose(app.rename_favorite, location)),
            ttk.Button(self, text=app.tr("删除收藏"), style="Danger.MenuItem.TButton", width=16,
                       command=lambda: self.choose(app.remove_favorite, location)),
        )
        for item in self.items:
            item.pack(fill="x")
            item.bind("<Enter>", lambda event: event.widget.focus_set())
            item.bind("<FocusOut>", self.check_focus_later)
            item.bind("<Up>", self.move_focus)
            item.bind("<Down>", self.move_focus)
            item.bind("<Return>", self.invoke_item)
            item.bind("<Escape>", self.dismiss)
        self.bind("<Map>", self.activate)
        self.bind("<ButtonPress>", self.dismiss_if_outside)

    def post(self):
        root = self.app.root
        self.update_idletasks()
        width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        anchor_x = self.anchor.winfo_rootx() - root.winfo_rootx()
        anchor_y = self.anchor.winfo_rooty() - root.winfo_rooty()
        x = max(0, anchor_x + self.anchor.winfo_width() - width)
        y = anchor_y + self.anchor.winfo_height() + 4
        if y + height > root.winfo_height():
            y = max(0, anchor_y - height - 4)
        self.anchor.state(["selected"])
        self.place(x=x, y=y)
        self.lift()

    def activate(self, _event):
        self.grab_set()
        self.items[0].focus_set()

    def dismiss_if_outside(self, event):
        x, y = self.winfo_rootx(), self.winfo_rooty()
        if not (x <= event.x_root < x + self.winfo_width() and y <= event.y_root < y + self.winfo_height()):
            self.dismiss()

    def check_focus_later(self, _event):
        if self.focus_check is None:
            self.focus_check = self.after_idle(self.dismiss_if_unfocused)

    def dismiss_if_unfocused(self):
        self.focus_check = None
        if self.focus_displayof() not in self.items:
            self.dismiss(restore_focus=False)

    def move_focus(self, event):
        self.items[1 - self.items.index(event.widget)].focus_set()
        return "break"

    def invoke_item(self, event):
        event.widget.invoke()
        return "break"

    def choose(self, action, location):
        self.dismiss()
        action(location)

    def dismiss(self, _event=None, *, restore_focus=True):
        self.destroy()
        if restore_focus and self.anchor.winfo_exists():
            self.anchor.focus_set()
        return "break"

    def destroy(self):
        if self.focus_check is not None:
            self.after_cancel(self.focus_check)
            self.focus_check = None
        if self.grab_current() is self:
            self.grab_release()
        if self.anchor.winfo_exists():
            self.anchor.state(["!selected"])
        if self.app.favorite_menu is self:
            self.app.favorite_menu = None
        super().destroy()


class FavoriteNameDialog(simpledialog.Dialog):
    def __init__(self, app, title, initial_name, save_label):
        self.panel = app.palette.panel
        self.dark = app.appearance_dark
        self.prompt = app.tr("收藏名称")
        self.save_label = app.tr(save_label)
        self.cancel_label = app.tr("取消")
        self.initial_name = initial_name
        self.name_trace = None
        super().__init__(app.root, app.tr(title))

    def body(self, master):
        self.configure(background=self.panel)
        self.resizable(False, False)
        self.bind("<Map>", self.set_caption, add=True)
        master.configure(background=self.panel, padx=13, pady=10)
        ttk.Label(master, text=self.prompt).pack(anchor="w", pady=(0, 7))
        self.name = tk.StringVar(self, value=self.initial_name)
        entry = ttk.Entry(master, width=36, textvariable=self.name)
        entry.pack(fill="x")
        entry.selection_range(0, "end")
        return entry

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(18, 0, 18, 16))
        buttons.pack(fill="x")
        self.save_button = ttk.Button(buttons, text=self.save_label, style="Dialog.Apply.TButton", command=self.ok)
        self.save_button.pack(side="right")
        ttk.Button(buttons, text=self.cancel_label, command=self.cancel).pack(side="right", padx=(0, 8))
        self.name_trace = self.name.trace_add("write", self.update_save_button)
        self.update_save_button()
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def set_caption(self, event):
        if event.widget is self:
            self.after_idle(set_title_bar, self, self.dark)

    def update_save_button(self, *_args):
        self.save_button.state(["!disabled"] if self.validate() else ["disabled"])

    def validate(self):
        return bool(self.name.get().strip())

    def apply(self):
        self.result = self.name.get().strip()

    def destroy(self):
        if self.name_trace is not None:
            self.name.trace_remove("write", self.name_trace)
            self.name_trace = None
        super().destroy()
