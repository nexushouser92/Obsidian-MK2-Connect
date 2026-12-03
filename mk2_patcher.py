"""Obsidian MK2 Connect: a GUI over patch_mk2.py for non-technical users, styled like the macOS app.

Finds every installed compatible binary — the standalone application and, separately, its VST3
and AAX plugin builds (each is its own file, so a DAW loading the plugin never sees the standalone
patch) — tells whether each is original or patched, and enables the MK2 or restores the original
across all of them at once. Only touches files where identify() in patch_mk2.py finds the Jam block.
"""
import ctypes
import os
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import winreg
from tkinter import filedialog, ttk

from patch_mk2 import apply, identify

REG_KEY = r"SOFTWARE\Native Instruments\Maschine 3"
EXE_NAME = "Maschine 3.exe"

# label -> (registry value holding its install dir, default install dir, path to the binary relative to that dir)
TARGET_SPECS = [
    ("Standalone application", "InstallDir", r"C:\Program Files\Native Instruments\Maschine 3",
     "Maschine 3.exe"),
    ("VST3 plugin", "InstallVST364Dir", r"C:\Program Files\Common Files\VST3",
     "Maschine 3.vst3"),
    ("AAX plugin", "InstallAAX64Dir", r"C:\Program Files\Common Files\Avid\Audio\Plug-Ins",
     os.path.join("Maschine 3.aaxplugin", "Contents", "x64", "Maschine 3.aaxplugin")),
]

# Dark palette matching the macOS app's dark-aqua window (mac/MK2Activator.swift).
BG = "#1e1e1e"
LABEL = "#f5f5f7"
SECONDARY = "#9a9a9e"
GREEN = "#32d74b"
RED = "#ff453a"
LINK = "#409cff"
ACCENT = "#0a84ff"
BUTTON_BG = "#3a3a3c"
DISABLED_BG = "#2c2c2e"
DISABLED_FG = "#6e6e72"


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def enable_dark_titlebar(root):
    """Makes the native Windows titlebar dark, matching the rest of the window (Windows 10 1809+/11)."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE: 20 on recent builds, 19 on early 1809/1903
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


def register_fonts():
    """Makes the Inter fonts (used by the macOS app) available to this process only."""
    try:
        FR_PRIVATE = 0x10
        for name in ("Inter-Regular.ttf", "Inter-SemiBold.ttf"):
            path = resource_path("assets", name)
            if os.path.isfile(path):
                ctypes.windll.gdi32.AddFontResourceExW(path, FR_PRIVATE, 0)
    except Exception:
        pass


def load_logo(root, size):
    """Returns a PhotoImage of the logo resized to size x size, or None if it cannot be loaded."""
    path = resource_path("assets", "obsidian-logo.png")
    try:
        from PIL import Image, ImageTk
        img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
        return ImageTk.PhotoImage(img, master=root)
    except Exception:
        try:
            return tk.PhotoImage(file=path, master=root)
        except Exception:
            return None


def registry_dir(value_name):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_KEY) as key:
            return winreg.QueryValueEx(key, value_name)[0]
    except OSError:
        return None


def find_targets():
    """Returns one Target per compatible binary found on disk (standalone app and plugin formats)."""
    targets = []
    for label, reg_value, default_dir, rel_path in TARGET_SPECS:
        install_dir = registry_dir(reg_value) or default_dir
        path = os.path.join(install_dir, rel_path)
        if os.path.isfile(path):
            targets.append(Target(label, path))
    return targets


def software_running():
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/NH"],
                         capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    # Compared as bytes: the output uses the console code page (accents on non-English Windows).
    return EXE_NAME.lower().encode("ascii") in out.lower()


def write_atomic(path, data):
    """Writes to a temp file next to the target and swaps it in one step: never leaves a half-written file."""
    tmp = path + ".mk2tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class Target:
    """One patchable binary: the standalone application, or one of its plugin builds."""

    def __init__(self, label, path):
        self.label = label
        self.path = path
        self.state = self.version = self.patches = self.data = None
        self.error = None

    def refresh(self):
        self.state = self.version = self.patches = self.data = self.error = None
        try:
            with open(self.path, "rb") as f:
                self.data = f.read()
        except OSError as e:
            self.error = f"could not read: {e.strerror}"
            return
        self.state, self.version, self.patches = identify(self.data)

    def status_text(self):
        if self.error:
            return f"{self.label}: {self.error}"
        if self.state == "original":
            return f"{self.label}: {self.version} original, MK2 not enabled."
        if self.state == "patched":
            return f"{self.label}: {self.version} with the MK2 enabled."
        return f"{self.label}: cannot be patched safely (expected code not found)."

    def patch(self, revert):
        """Applies (or reverts) the patch on disk. Returns an error string, or None on success."""
        try:
            with open(self.path, "rb") as f:
                current = f.read()
        except OSError as e:
            return f"could not read: {e.strerror}"
        if current != self.data:
            return "changed on disk since it was checked"
        out, _ = apply(current, self.patches, revert)
        if out is None:
            return "does not contain the expected bytes"
        try:
            write_atomic(self.path, out)
        except OSError as e:
            return f"could not write ({e.strerror}); close any program using it, including DAWs hosting the plugin"
        return None


def make_button(parent, text, command, font, primary):
    btn = tk.Button(parent, text=text, command=command, font=font, bd=0, relief="flat",
                    cursor="hand2", padx=12, pady=9, highlightthickness=0)
    style_button(btn, primary, enabled=True)
    return btn


def style_button(btn, primary, enabled):
    if not enabled:
        bg, fg = DISABLED_BG, DISABLED_FG
    else:
        bg, fg = (ACCENT, "#ffffff") if primary else (BUTTON_BG, LABEL)
    btn.config(bg=bg, fg=fg, activebackground=bg, activeforeground=fg,
              disabledforeground=DISABLED_FG, state="normal" if enabled else "disabled")


class App:
    def __init__(self, root):
        self.root = root
        self.targets = []
        self.state = "unsupported"

        families = {f.lower() for f in tkfont.families(root)}
        regular = "Inter" if "inter" in families else "Segoe UI"
        semibold = "Inter SemiBold" if "inter semibold" in families else "Segoe UI"
        self.f_body = (regular, 10)
        self.f_small = (regular, 9)
        self.f_status = (semibold, 14, "bold" if semibold == "Segoe UI" else "normal")

        root.title("Obsidian MK2 Connect")
        root.resizable(False, False)
        root.configure(bg=BG)
        try:
            root.iconbitmap(resource_path("assets", "obsidian-icon.ico"))
        except Exception:
            pass
        enable_dark_titlebar(root)

        outer = tk.Frame(root, bg=BG, padx=30, pady=28)
        outer.pack()

        self.logo_img = load_logo(root, 60)
        if self.logo_img is not None:
            tk.Label(outer, image=self.logo_img, bg=BG).pack(pady=(0, 14))

        self.status = tk.Label(outer, text="", font=self.f_status, bg=BG, fg=LABEL,
                               wraplength=380, justify="center")
        self.status.pack()

        tk.Label(outer, text="For reliable connection, please close all open audio production "
                             "software (DAWs, mixers, etc.).",
                font=self.f_body, bg=BG, fg=SECONDARY, wraplength=380, justify="center").pack(pady=(6, 16))

        style = ttk.Style()
        try:
            style.theme_use("default")
        except tk.TclError:
            pass
        style.configure("MK2.Horizontal.TProgressbar", troughcolor=BG, background=ACCENT,
                        bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT)
        self.spinner = ttk.Progressbar(outer, mode="indeterminate", length=180,
                                       style="MK2.Horizontal.TProgressbar")

        buttons = tk.Frame(outer, bg=BG)
        buttons.pack(fill="x")
        self.action_btn = make_button(buttons, "—", self.run, self.f_body, primary=True)
        self.action_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.choose_btn = make_button(buttons, "Select other version…", self.choose, self.f_body, primary=False)
        self.choose_btn.pack(side="left", expand=True, fill="x", padx=(6, 0))

        info_btn = tk.Button(outer, text="More info…", font=self.f_small, bg=BG, fg=LINK, bd=0,
                             relief="flat", activebackground=BG, activeforeground=LINK,
                             highlightthickness=0, cursor="hand2", command=self.show_info)
        info_btn.pack(pady=(16, 0))

        self.refresh()

    def busy(self, text):
        self.status.config(text=text, fg=SECONDARY)
        style_button(self.action_btn, primary=True, enabled=False)
        self.action_btn.config(text="—")
        self.choose_btn.config(state="disabled")
        self.spinner.pack(pady=(10, 0))
        self.spinner.start(12)

    def show(self, text, color, action):
        self.spinner.stop()
        self.spinner.pack_forget()
        self.status.config(text=text, fg=color)
        self.choose_btn.config(state="normal")
        if action:
            self.action_btn.config(text=action)
            style_button(self.action_btn, primary=True, enabled=True)
        else:
            self.action_btn.config(text="—")
            style_button(self.action_btn, primary=True, enabled=False)

    def apply_targets(self, targets):
        self.targets = targets
        if not targets:
            self.state = "unsupported"
            self.show("No compatible installation was found. Use “Select other version…” to locate "
                      "the application or plugin file.", RED, None)
            return
        can_enable = any(t.state == "original" for t in targets)
        can_restore = any(t.state == "patched" for t in targets)
        text = "\n".join(t.status_text() for t in targets)
        self.state = "original" if can_enable else ("patched" if can_restore else "unsupported")
        if can_enable:
            self.show(text, LABEL, "Activate MK2")
        elif can_restore:
            self.show("MK2 Enabled", GREEN, "Restore original")
        else:
            self.show(text, RED, None)

    def refresh(self):
        self.busy("Checking music software… (takes a few seconds)")
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _refresh_worker(self):
        targets = find_targets()
        for t in targets:
            t.refresh()
        self.root.after(0, self.apply_targets, targets)

    def choose(self):
        path = filedialog.askopenfilename(title="Locate the application or plugin file")
        if not path:
            return
        t = Target(os.path.basename(path), os.path.normpath(path))
        t.refresh()
        if t.state is None:
            self.show("Unsupported file. Select a compatible version.", RED, None)
            return
        self.apply_targets([t])

    def run(self):
        if software_running():
            self.show("Close the music software and any DAW hosting it as a plugin first.", RED,
                      self.action_btn["text"])
            return
        revert = self.state == "patched"
        self.busy("Working… this may take a moment.")
        threading.Thread(target=self._run_worker, args=(revert,), daemon=True).start()

    def _run_worker(self, revert):
        action_targets = [t for t in self.targets if t.state == ("patched" if revert else "original")]
        errors = []
        for t in action_targets:
            err = t.patch(revert)
            if err:
                errors.append(f"{t.label}: {err}")
        targets = find_targets()
        for t in targets:
            t.refresh()
        self.root.after(0, self._ran, targets, errors)

    def _ran(self, targets, errors):
        self.apply_targets(targets)
        if errors:
            current = self.status.cget("text")
            self.status.config(text=current + "\n\nNot changed:\n" + "\n".join(errors), fg=RED)

    def show_info(self):
        win = tk.Toplevel(self.root)
        win.title("More Info")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        content = tk.Frame(win, bg=BG, padx=24, pady=20)
        content.pack()
        tk.Label(content, text="Other versions may not work.\n\nUse at your own risk.",
                font=self.f_body, bg=BG, fg=SECONDARY, wraplength=320, justify="center").pack(pady=(0, 20))
        ok = make_button(content, "OK", win.destroy, self.f_body, primary=True)
        ok.config(padx=30)
        ok.pack()
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 2
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.grab_set()


def main():
    if not ctypes.windll.shell32.IsUserAnAdmin():
        # Needed to write to Program Files; the compiled .exe already asks for it on launch.
        script = "" if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}"'
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, script, None, 1)
        return
    register_fonts()
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
