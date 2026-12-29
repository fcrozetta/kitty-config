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

REPO = Path(__file__).resolve().parent.parent
KITTEN = REPO / "kittens" / "tab_colors.py"
THEMES = REPO / "themes"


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
    assert tc.least_used([]) == "g"


def test_skips_used_colors(tc):
    assert tc.least_used([0x8FA071, 0xE2B540, None]) == "b"


def test_sixth_tab_repeats(tc):
    five = [int(active[1:], 16) for key, _, active, _ in tc.PALETTE if key != "r"]
    assert tc.least_used(five) == "g"
    assert tc.least_used(five + [0x8FA071]) == "y"


def test_red_is_never_given_to_a_new_tab(tc):
    """Red is picked by hand only, however many tabs there are and whatever they hold."""
    tabs = []
    for _ in range(40):
        key = tc.least_used(tabs)
        assert key != "r"
        tabs.append(next(active for k, _, active, _ in tc.PALETTE if k == key))
    assert tc.least_used([0xE2625E] * 3) == "g"  # hand-picked red tabs do not shift the order


def test_red_can_still_be_picked(tc):
    assert "r" in tc._KEYS and tc.rc_args("r")[2] == "active_bg=#e2625e"


def test_accepts_hex_strings(tc):
    assert tc.least_used(["#8fa071"]) == "y"


def test_rc_args_target_own_tab(tc):
    args = tc.rc_args("b")
    assert args[:2] == ("set-tab-color", "--self")
    assert "active_bg=#7997be" in args and "inactive_bg=#364456" in args


def theme_colors(name: str) -> dict[str, str]:
    return dict(re.findall(r"^(\w+)[ \t]+(#[0-9a-f]{6})[ \t]*$", (THEMES / f"{name}.conf").read_text(), re.M))


def test_palette_is_the_default_theme(tc):
    """The kitten carries its own copy of the colors: it must not drift from the theme."""
    theme = theme_colors("Sorcerer")
    slots = ("color1", "color2", "color11", "color4", "color5", "color6")
    assert [active for _, _, active, _ in tc.PALETTE] == [theme[slot] for slot in slots]
    assert tc.ACTIVE_FG == theme["background"]
    assert tc.INACTIVE_FG == theme["color15"]


def test_palette_names_are_the_theme_names(tc):
    """The picker shows each color under the name the theme file gives it."""
    comments = [line for line in (THEMES / "Sorcerer.conf").read_text().splitlines() if line.startswith("#")]
    keys = [key for key, *_ in tc.PALETTE]
    assert keys == ["r", "g", "y", "b", "p", "c"]
    for _, name, _, _ in tc.PALETTE:
        assert any(re.search(rf": {re.escape(name)}\b", line) for line in comments), name


def test_inactive_is_the_active_color_at_45_percent(tc):
    for _, name, active, inactive in tc.PALETTE:
        dimmed = "#" + "".join(f"{round(int(active[i : i + 2], 16) * 0.45):02x}" for i in (1, 3, 5))
        assert inactive == dimmed, name


@pytest.mark.parametrize("theme", sorted(p.stem for p in THEMES.glob("*.conf")))
def test_theme_sets_the_colors_a_theme_must(theme):
    colors = theme_colors(theme)
    needed = {"background", "foreground", "cursor", "selection_background", "selection_foreground"}
    assert needed | {f"color{i}" for i in range(16)} <= set(colors)


# --- watcher and picker result, with stub tabs ---


class Tab:
    active_bg = active_fg = inactive_bg = inactive_fg = None

    def __init__(self, tab_id, manager):
        self.id = tab_id
        self.tab_manager_ref = weakref.ref(manager)


class Manager:
    tabs: list = []
    active_tab = None


class Window:
    def __init__(self, window_id, tab):
        self.id = window_id
        self.tabref = weakref.ref(tab)


class Boss:
    """Records call_remote_control and applies the color like kitty would."""

    def __init__(self):
        self.calls = []
        self.window_id_map = {}
        self.bar = "untouched"

    def call_remote_control(self, window, args):
        self.calls.append((window.id, args))
        if args[0] == "set-tab-color":
            tab = window.tabref()
            tab.active_bg = int(args[2].split("#")[1], 16)
        elif args[0] == "set-colors":
            self.bar = args[1].split("=")[1]


NEW_WINDOW = {"old_geometry": types.SimpleNamespace(xnum=0, ynum=0)}


def test_watcher_colors_new_tabs_least_used_first(tc):
    manager, boss = Manager(), Boss()
    first = Tab(1, manager)
    manager.tabs = [first]
    tc.on_resize(boss, Window(10, first), NEW_WINDOW)
    second = Tab(2, manager)
    manager.tabs = [first, second]
    tc.on_resize(boss, Window(20, second), NEW_WINDOW)
    assert (first.active_bg, second.active_bg) == (0x8FA071, 0xE2B540)
    assert boss.calls[0] == (10, tc.rc_args("g"))


def test_watcher_leaves_colored_tab_alone(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    tab.active_bg = 0x0093A5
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
    assert tab.active_bg == 0x0093A5


# --- the tab bar follows the tab in view ---


def test_bar_is_the_tab_color_at_20_percent(tc):
    assert tc.bar_args(0xE2625E) == ("set-colors", "tab_bar_background=#2d1413")
    assert tc.bar_args("#0093a5") == ("set-colors", "tab_bar_background=#001d21")
    assert tc.bar_args(None) == ("set-colors", "tab_bar_background=none")


def test_no_inactive_tab_disappears_into_the_bar(tc):
    """Raising BAR_DIM brings the bar up to the inactive tabs: at 0.30 the closest pair is 1.05 to 1."""

    def luminance(color):
        channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    for _, _, active, _ in tc.PALETTE:
        bar = tc.bar_args(active)[1].split("=")[1]
        for _, name, other, inactive in tc.PALETTE:
            if other == active:
                continue
            lighter, darker = sorted((luminance(inactive), luminance(bar)), reverse=True)
            assert (lighter + 0.05) / (darker + 0.05) >= 1.3, (name, active)


def test_new_tab_in_view_tints_the_bar(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    manager.tabs, manager.active_tab = [tab], tab
    tc.on_resize(boss, Window(10, tab), NEW_WINDOW)
    assert boss.bar == "#1d2017"  # Rainette Green at 20%


def test_new_tab_in_the_background_leaves_the_bar(tc):
    manager, boss = Manager(), Boss()
    showing, new = Tab(1, manager), Tab(2, manager)
    manager.tabs, manager.active_tab = [showing, new], showing
    tc.on_resize(boss, Window(20, new), NEW_WINDOW)
    assert new.active_bg is not None and boss.bar == "untouched"


def test_switching_tabs_moves_the_bar(tc):
    manager, boss = Manager(), Boss()
    first, second = Tab(1, manager), Tab(2, manager)
    first.active_bg, second.active_bg = 0xE2625E, 0x7997BE
    manager.tabs, manager.active_tab = [first, second], second
    tc.on_focus_change(boss, Window(20, second), {"focused": True})
    assert boss.bar == "#181e26"
    manager.active_tab = first
    tc.on_focus_change(boss, Window(20, second), {"focused": False})  # losing focus changes nothing
    assert boss.bar == "#181e26"
    tc.on_focus_change(boss, Window(10, first), {"focused": True})
    assert boss.bar == "#2d1413"


def test_tab_without_a_color_clears_the_bar(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    manager.tabs, manager.active_tab = [tab], tab
    tc.on_focus_change(boss, Window(10, tab), {"focused": True})
    assert boss.bar == "none"


def test_pick_tints_the_bar(tc):
    manager, boss = Manager(), Boss()
    tab = Tab(1, manager)
    manager.tabs, manager.active_tab = [tab], tab
    boss.window_id_map = {10: Window(10, tab)}
    tc.handle_result([], "c", 10, boss)
    assert boss.bar == "#001d21"


def test_focus_watcher_never_raises(tc):
    tc.on_focus_change(None, None, {"focused": True})
    assert "on_focus_change error" in tc.LOG.read_text()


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
    assert b"48;2;226;98;94" in screen  # the red swatch
    assert "r  Eugenia Red" in text and "c  Cerulian Blue" in text
    assert rows and len({len(row) for row in rows}) == 1
    assert rows[0].startswith("╭─ Tab color") and rows[-1].startswith("╰")
