"""tests/ui: finalize leftover Tk objects on the main thread, never on whichever thread the garbage collector happens to run on.

Several desktop-UI tests build a Tk root. When the objects they leave behind (``tkinter.Image``/``PhotoImage``) are collected later by the
GC running on a *background* thread -- for instance the Full Pipeline job thread in ``test_v911_stop_hang_layout`` -- ``Image.__del__`` calls
into Tcl from a thread that does not own the interpreter. That raises ``RuntimeError: main thread is not in main loop`` at best and aborts the
whole interpreter (SIGABRT, exit 134, a pytest-xdist worker "node down: Not properly terminated") at worst, depending on when the GC fires.
Collecting after every test here pins the finalizers to the main thread, where Tcl allows them. A no-op when tkinter was never imported.
"""
from __future__ import annotations

import gc
import sys

import pytest


@pytest.fixture(autouse=True)
def _no_blocking_dialogs(monkeypatch):
    """A real message box or file picker waits for a click that never comes. Linux CI has no display (these tests skip there), but the
    Windows and macOS runners do, so one unmocked dialog hangs the whole job until its time limit. Answer every dialog with "cancel";
    a test that cares about a dialog patches it itself, on top of this."""
    try:
        from tkinter import filedialog, messagebox, simpledialog
    except ImportError:
        yield
        return
    answers = {
        messagebox: {"showinfo": "ok", "showwarning": "ok", "showerror": "ok", "askquestion": "no", "askyesno": False,
                     "askokcancel": False, "askretrycancel": False, "askyesnocancel": None},
        filedialog: {"askopenfilename": "", "askopenfilenames": (), "asksaveasfilename": "", "askdirectory": ""},
        simpledialog: {"askstring": None, "askinteger": None, "askfloat": None},
    }
    for module, replies in answers.items():
        for name, reply in replies.items():
            monkeypatch.setattr(module, name, lambda *args, _reply=reply, **kwargs: _reply)
    yield


@pytest.fixture(autouse=True)
def _finalize_tk_objects_on_the_main_thread():
    yield
    if "tkinter" in sys.modules:
        gc.collect()
