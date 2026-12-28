#!/usr/bin/env python3
"""DWR Band Selector: choose which LTE bands a Spreadtrum-based modem may use."""

import argparse
import os
import queue
import re
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_TITLE = "D-Link DWR-930M Band Selector"
HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_NAMES = ("sprd-at-tty" ,".sprd-at-tty")
SEARCH_DIRS = ("/usr/bin", HERE)
DEFAULT_DEVICE = "/dev/ttyUSB0"
AT_TIMEOUT_MS = 3000
PROCESS_TIMEOUT_S = 30

BANDS_FDD = [1, 3, 7, 8, 20]
BANDS_TDD = [38, 40, 41]
BANDS = BANDS_FDD + BANDS_TDD

# Field order used by the modem: TDD 49-64, TDD 33-48, FDD 17-32, FDD 1-16, FDD 65-80
FIELD_BASES = [49, 33, 17, 1, 65]


class ModemError(Exception):
    """Raised when the AT tool or the modem reports a problem."""


def is_executable(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def find_tool():
    """Return the first matching AT tool in SEARCH_DIRS, or None."""
    for directory in SEARCH_DIRS:
        for name in TOOL_NAMES:
            path = os.path.join(directory, name)
            if is_executable(path):
                return path
    return None


def bands_to_fields(bands):
    vals = [0] * len(FIELD_BASES)
    for band in bands:
        for i, base in enumerate(FIELD_BASES):
            if base <= band < base + 16:
                vals[i] |= 1 << (band - base)
    return vals

REGISTRATION_STATUS = {
    0: "Not connected to a network",
    1: "Connected",
    2: "Searching for a network...",
    3: "Network registration was denied",
    4: "Status unknown",
    5: "Connected through roaming",
}


def signal_rating(dbm):
    """Rate a dBm value in plain words."""
    if dbm >= -80:
        return "Excellent"
    if dbm >= -90:
        return "Good"
    if dbm >= -100:
        return "Fair"
    return "Poor"


def describe_signal(csq_out, reg_out):
    """Build a short, readable report from the modem's replies."""
    lines = []

    csq = re.search(r"\+CSQ:\s*(\d+)", csq_out)
    if csq and int(csq.group(1)) != 99:
        dbm = int(csq.group(1)) - 140
        lines.append(f"Signal: {signal_rating(dbm)} ({dbm} dBm)")
    else:
        lines.append("Signal: couldn't be read")

    reg = re.search(r"\+CEREG:\s*(?:\d+,\s*)?(\d+)", reg_out)
    if reg:
        lines.append("Network: " + REGISTRATION_STATUS.get(int(reg.group(1)), "Status unknown"))
    else:
        lines.append("Network: couldn't be read")

    return "\n".join(lines)

class Modem:
    def __init__(self, tool, device):
        self.tool = tool
        self.device = device

    def send(self, cmd):
        try:
            result = subprocess.run(
                [self.tool, "-d", self.device, "-t", str(AT_TIMEOUT_MS), cmd],
                capture_output=True, text=True, timeout=PROCESS_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            raise ModemError(f"Timed out talking to the modem on {self.device}.")
        except OSError as exc:
            raise ModemError(f"Could not run {self.tool}:\n{exc}")
        return result.stdout + result.stderr

    def read_bands(self):
        out = self.send("AT+SPLBAND=0")
        match = re.search(r"\+SPLBAND:\s*([\d,]+)", out)
        if not match:
            raise ModemError("Could not read band mask:\n" + out.strip())
        vals = [int(v) for v in match.group(1).split(",") if v.strip()]
        if len(vals) == len(FIELD_BASES) + 1:
            vals = vals[1:]
        if len(vals) != len(FIELD_BASES):
            raise ModemError(f"Unexpected band mask: {match.group(1)}")
        return sorted(
            base + bit
            for val, base in zip(vals, FIELD_BASES)
            for bit in range(16)
            if val & (1 << bit)
        )

    def apply_bands(self, bands):
        vals = bands_to_fields(bands)
        out = self.send("AT+SPLBAND=1," + ",".join(str(v) for v in vals))
        if "ERROR" in out:
            raise ModemError("Modem rejected the band mask:\n" + out.strip())
        self.send("AT+CFUN=0")
        self.send("AT+CFUN=1")

    def check_signal(self):
        csq_out = self.send("AT+CSQ")
        reg_out = self.send("AT+CEREG?")
        if "+CSQ" not in csq_out and "+CEREG" not in reg_out:
            return "The modem didn't respond. Wait a minute and try again."
        return describe_signal(csq_out, reg_out)


class App:
    def __init__(self, root, tool, device):
        self.root = root
        self.device = device
        self.modem = Modem(tool, device) if tool else None
        self.busy = False
        self.results = queue.Queue()
        self.vars = {band: tk.BooleanVar(master=root) for band in BANDS}

        self._build_ui()
        self.refresh()
        self.root.after(100, self._poll_results)
        self.root.after(100, self._startup)

    # ---------- UI construction ----------

    def _build_ui(self):
        self.root.title(APP_TITLE)
        self.root.resizable(False, False)

        frame = ttk.Frame(self.root, padding=12)
        frame.grid(sticky="nsew")

        self.tool_label = ttk.Label(frame, foreground="gray", wraplength=340, justify="left")
        self.tool_label.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        self.browse_btn = ttk.Button(frame, text="Browse for tool...", command=self.browse)
        self.browse_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        bands_row = ttk.Frame(frame)
        bands_row.grid(row=2, column=0, columnspan=2, sticky="ew")
        self._build_band_group(bands_row, "FDD", BANDS_FDD, column=0)
        self._build_band_group(bands_row, "TDD", BANDS_TDD, column=1)

        actions = ttk.Frame(frame)
        actions.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        actions.columnconfigure((0, 1), weight=1)

        self.read_btn = ttk.Button(actions, text="Read current", command=self.read)
        self.apply_btn = ttk.Button(actions, text="Apply", command=self.apply)
        self.check_btn = ttk.Button(actions, text="Check signal", command=self.check)
        self.read_btn.grid(row=0, column=0, sticky="ew", pady=2, padx=2)
        self.apply_btn.grid(row=0, column=1, sticky="ew", pady=2, padx=2)
        self.check_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=2, padx=2)

        self.status = ttk.Label(frame, wraplength=340, justify="left")
        self.status.grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def _build_band_group(self, parent, title, bands, column):
        box = ttk.LabelFrame(parent, text=title, padding=8)
        box.grid(row=0, column=column, sticky="nsew", padx=6)
        for i, band in enumerate(bands):
            ttk.Checkbutton(box, text=f"Band {band}", variable=self.vars[band]).grid(
                row=i, column=0, sticky="w", padx=8, pady=2)

    def refresh(self):
        """Sync the tool label and button states with the current app state."""
        tool = self.modem.tool if self.modem else "(none selected)"
        self.tool_label.config(text=f"Tool: {tool}\nDevice: {self.device}")

        ready = self.modem is not None and not self.busy
        for btn in (self.read_btn, self.apply_btn, self.check_btn):
            btn.state(["!disabled"] if ready else ["disabled"])
        self.browse_btn.state(["disabled"] if self.busy else ["!disabled"])

    def set_status(self, text):
        self.status.config(text=text)

    # ---------- Background work ----------

    def run_background(self, message, work, on_success):
        """Run work() in a thread so the window doesn't freeze during AT commands."""
        self.busy = True
        self.set_status(message)
        self.refresh()

        def worker():
            try:
                result = work()
            except Exception as exc:
                self.results.put((self._finish, (None, exc, on_success)))
            else:
                self.results.put((self._finish, (result, None, on_success)))

        threading.Thread(target=worker, daemon=True).start()

    def _finish(self, result, error, on_success):
        self.busy = False
        self.refresh()
        if error is not None:
            messagebox.showerror("Error", str(error))
            self.set_status("Failed. See the error message for details.")
        else:
            on_success(result)

    def _poll_results(self):
        try:
            while True:
                func, args = self.results.get_nowait()
                func(*args)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_results)

    # ---------- Tool selection ----------

    def _startup(self):
        if self.modem is None:
            messagebox.showerror(
                "Tool not found",
                f"Couldn't find {' or '.join(TOOL_NAMES)} in "
                f"{' or '.join(SEARCH_DIRS)}.\n\n"
                "Pick the binary now, or start the app with --tool /path/to/binary.",
            )
            self.browse()
        else:
            self.read()

    def browse(self):
        path = filedialog.askopenfilename(
            title="Select sprd-at-tty", initialdir=HERE)
        if not path:
            if self.modem is None:
                self.set_status("No tool selected. Use Browse to pick one.")
            self.refresh()
            return
        if not is_executable(path):
            messagebox.showerror(
                "Not executable",
                f"{path} isn't executable. Run 'chmod +x' on it and try again.")
            self.refresh()
            return
        self.modem = Modem(path, self.device)
        self.refresh()
        self.read()

    # ---------- Actions ----------

    def selected_bands(self):
        return [band for band, var in self.vars.items() if var.get()]

    def show_bands(self, bands):
        for band, var in self.vars.items():
            var.set(band in bands)

    def read(self):
        if self.modem is None:
            self.set_status("Pick sprd-at-tty first.")
            return
        self.run_background("Reading current bands...", self.modem.read_bands, self._on_read)

    def _on_read(self, bands):
        self.show_bands(bands)
        self.set_status(f"Current bands: {bands}")
        self.refresh()

    def confirm_change(self, bands):
        return messagebox.askyesno(
            "Confirm",
            f"Set bands {bands}?\nThe radio will restart. If your cell isn't on "
            "these bands, you'll lose service until you reapply the bands you need.",
        )

    def apply(self):
        bands = self.selected_bands()
        if not bands:
            messagebox.showwarning("No bands", "Select at least one band.")
            return
        if not self.confirm_change(bands):
            return
        self.run_background(
            "Applying, radio restarting...",
            lambda: self.modem.apply_bands(bands),
            lambda _: self.set_status(
                "Applied. Wait about a minute, then press Check signal."),
        )

    def check(self):
        self.run_background(
            "Checking signal...",
            self.modem.check_signal,
            lambda out: self.set_status(out or "No response from modem"),
        )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument(
        "--tool", metavar="PATH",
        help="use a custom sprd-at-tty binary")
    parser.add_argument(
        "--device", default=DEFAULT_DEVICE,
        help=f"modem serial port (default: {DEFAULT_DEVICE})")
    args = parser.parse_args(argv)
    if args.tool:
        args.tool = os.path.abspath(os.path.expanduser(args.tool))
        if not is_executable(args.tool):
            parser.error(f"--tool is not an executable file: {args.tool}")
    return args


def main(argv=None):
    args = parse_args(argv)
    tool = args.tool or find_tool()
    root = tk.Tk()
    App(root, tool, args.device)
    root.mainloop()


if __name__ == "__main__":
    main()
