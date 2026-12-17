"""Tests for kittens/tab_colors.py: palette choice, the watcher, the picker.

kitty is stubbed: these run under plain pytest. The one path that needs
kitty's own Boss.call_remote_control is covered by tests/kitty_internals.py,
which runs inside kitty's Python.
"""

import importlib.util
import json
import os
import pty
import re
import select
import signal
import struct
import sys
import time
import types
import weakref
from pathlib import Path

import pytest

KITTEN = Path(__file__).resolve().parent.parent / "kittens" / "tab_colors.py"


def load():
    spec = importlib.util.spec_from_file_location("tab_colors_kitten", KITTEN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tc(tmp_path):
    module = load()
    module.LOG = tmp_path / "tab-colors.log"
    return module


# --- palette choice ---


def test_first_tab_gets_first_color(tc):
    assert tc.least_used([]) == "r"


def test_skips_used_colors(tc):
    assert tc.least_used([0xCE3E60, 0x7BB75B, None]) == "y"


def test_seventh_tab_repeats(tc):
    six = [int(active[1:], 16) for _, _, active, _ in tc.PALETTE]
    assert tc.least_used(six) == "r"
    assert tc.least_used(six + [0xCE3E60]) == "g"


def test_accepts_hex_strings(tc):
    assert tc.least_used(["#ce3e60"]) == "g"


def test_rc_args_target_own_tab(tc):
    args = tc.rc_args("b")
    assert args[:2] == ("set-tab-color", "--self")
    assert "active_bg=#4c99d3" in args and "inactive_bg=#22455f" in args


# --- watcher and picker result, with stub tabs ---


class Tab:
    active_bg = active_fg = inactive_bg = inactive_fg = None

    def __init__(self, tab_id, manager):
        self.id = tab_id
        self.tab_manager_ref = weakref.ref(manager)


class Manager:
    tabs: list = []


class Window:
    def __init__(self, window_id, tab):
        self.id = window_id
        self.tabref = weakref.ref(tab)


class Boss:
    """Records call_remote_control and applies the color like kitty would."""

    def __init__(self):
        self.calls = []
        self.window_id_map = {}

    def call_remote_control(self, window, args):
        self.calls.append((window.id, args))
        tab = window.tabref()
        tab.active_bg = int(args[2].split("#")[1], 16)


NEW_WINDOW = {"old_geometry": types.SimpleNamespace(xnum=0, ynum=0)}


def test_watcher_colors_new_tabs_least_used_first(tc):
    manager, boss = Manager(), Boss()
    first = Tab(1, manager)
    manager.tabs = [first]
    tc.on_resize(boss, Window(10, first), NEW_WINDOW)
    second = Tab(2, manager)
    manager.tabs = [first, second]
    tc.on_resize(boss, Window(20, second), NEW_WINDOW)
    assert (first.active_bg, second.active_bg) == (0xCE3E60, 0x7BB75B)
    assert boss.calls[0] == (10, tc.rc_args("r"))


def test_watcher_leaves_colored_tab_alone(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    tab.active_bg = 0x389AAC
    manager.tabs = [tab]
    tc.on_resize(boss, Window(11, tab), NEW_WINDOW)  # a split in a colored tab
    assert boss.calls == []


def test_watcher_ignores_plain_resize(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    manager.tabs = [tab]
    tc.on_resize(boss, Window(10, tab), {"old_geometry": types.SimpleNamespace(xnum=80, ynum=24)})
    assert boss.calls == [] and tab.active_bg is None


def test_watcher_never_raises(tc):
    tc.on_resize(None, None, NEW_WINDOW)  # broken input is logged, not raised
    assert "on_resize error" in tc.LOG.read_text()


def test_pick_applies_color_to_target_window(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    window = Window(10, tab)
    boss.window_id_map = {10: window}
    tc.handle_result([], "c", 10, boss)
    assert tab.active_bg == 0x389AAC


def test_cancel_and_closed_window_change_nothing(tc):
    boss = Boss()
    tc.handle_result([], None, 10, boss)
    tc.handle_result([], "b", 999, boss)
    assert boss.calls == []
    assert "window 999 is gone" in tc.LOG.read_text()


# --- picker frame ---


def test_box_is_a_closed_rectangle(tc):
    lines = tc._box(["▶ \x1b[48;2;1;2;3m    \x1b[0m  \x1b[1mr  red\x1b[0m", "  short"], tc._HELP)
    widths = {tc._visible_len(line) for line in lines}
    assert len(widths) == 1
    assert lines[0].startswith("╭─ ") and lines[-1].startswith("╰")
    assert all(tc._SGR.sub("", line)[-1] in "╮│┤╯" for line in lines)


# --- picker, end to end in a pseudo-terminal ---


def read_until(fd, done, deadline):
    buf = b""
    while time.time() < deadline and not done(buf):
        if select.select([fd], [], [], 0.1)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
    return buf


def run_picker(keys: bytes, tmp_path):
    r, w = os.pipe()
    pid, fd = pty.fork()
    if pid == 0:  # child: the picker on a 24x80 terminal
        os.close(r)
        import fcntl
        import termios

        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        # pytest replaces sys.stdin/stdout; point them back at the pty.
        sys.stdin = os.fdopen(0, "r", closefd=False)
        sys.stdout = os.fdopen(1, "w", closefd=False)
        module = load()
        module.LOG = tmp_path / "child.log"
        os.write(w, json.dumps(module.main([])).encode())
        os._exit(0)
    os.close(w)
    screen = read_until(fd, lambda b: "╯".encode() in b, time.time() + 5)
    chunks = [keys] if keys.startswith(b"\x1b[") else [bytes([c]) for c in keys]
    for chunk in chunks:
        os.write(fd, chunk)
        time.sleep(0.1)
    deadline = time.time() + 5
    while time.time() < deadline:
        if os.waitpid(pid, os.WNOHANG)[0]:
            break
        read_until(fd, lambda b: False, time.time() + 0.1)
    else:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        pytest.fail(f"picker did not exit after {keys!r}")
    return json.loads(os.read(r, 100) or b"null"), screen


@pytest.mark.parametrize(
    ("keys", "picked"),
    [
        (b"\x1b[B\x1b[B\r", "y"),  # arrow, arrow, enter arriving in one read
        (b"\x1b[1;5A\r", "c"),  # modified arrow wraps to the last color
        (b"jj\r", "y"),
        (b"k\r", "c"),
        (b"b", "b"),
        (b"\r", "r"),
        (b"\x1b", None),
        (b"q", None),
    ],
)
def test_picker_keys(keys, picked, tmp_path):
    assert run_picker(keys, tmp_path)[0] == picked


def test_picker_draws_bordered_menu(tmp_path):
    _, screen = run_picker(b"q", tmp_path)
    text = screen.decode("utf-8", "replace")
    rows = [
        re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", body)
        for _, _, body in re.findall(r"\x1b\[(\d+);(\d+)H(.*?)(?=\x1b\[\d+;\d+H|$)", text, re.S)
    ]
    assert b"48;2;206;62;96" in screen  # the red swatch
    assert rows and len({len(row) for row in rows}) == 1
    assert rows[0].startswith("╭─ Tab color") and rows[-1].startswith("╰")
