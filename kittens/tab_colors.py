"""tab_colors.py — colored tabs: every new tab gets its own color, ctrl+cmd+t changes it.

What it does

    Each new tab gets the palette color that the other tabs in its OS
    window use least, so the first six tabs all differ and the seventh
    repeats one. A tab that already has a color is left alone.

    Press ctrl+cmd+t to open a picker over the current window and give
    the current tab another color.

Picker keys

    up/down or j/k   move
    enter            pick the highlighted color
    r g y b p c      pick that color directly
    esc or q         cancel

Setup

    kitty-config's base.conf already has both lines:

        watcher tab_colors.py
        map ctrl+cmd+t kitten tab_colors.py

Notes

    Colors are runtime state: they are lost when a tab closes or kitty
    restarts. They go through kitty's own `set-tab-color --self`, called
    from inside kitty, so allow_remote_control stays off.

    The palette is the Japanesque theme that kitty-config ships.

    Problems are logged to ~/Library/Logs/kitty-tab-colors.log on macOS
    and $XDG_STATE_HOME/kitty-tab-colors.log elsewhere (kitty's stderr
    goes nowhere when it starts from the Dock).

    kitty caches watcher modules for the life of the process: an edit
    to the watcher part takes effect after a kitty restart. The picker
    part is read fresh every time it opens.
"""

from __future__ import annotations

import os
import re
import select
import sys
import termios
import time
import tty
from pathlib import Path
from typing import Any

VERSION = "3"


def _log_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "kitty-tab-colors.log"
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "kitty-tab-colors.log"


LOG = _log_path()

# key, name, active bg (Japanesque palette), inactive bg (same hue at 45%)
PALETTE: list[tuple[str, str, str, str]] = [
    ("r", "red", "#ce3e60", "#5d1c2b"),
    ("g", "green", "#7bb75b", "#375229"),
    ("y", "yellow", "#e8b32a", "#685113"),
    ("b", "blue", "#4c99d3", "#22455f"),
    ("p", "purple", "#a57fc4", "#4a3958"),
    ("c", "cyan", "#389aac", "#19454d"),
]
ACTIVE_FG = "#1d1d1d"  # theme background: dark text on the bright active tab
INACTIVE_FG = "#f7f6ec"  # theme foreground: light text on the dim inactive tabs


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} v{VERSION} {msg}\n")
    except OSError:
        pass


def rc_args(key: str) -> tuple[str, ...]:
    """set-tab-color arguments for one palette entry, applied to the caller's own tab."""
    _, _, active, inactive = next(p for p in PALETTE if p[0] == key)
    return (
        "set-tab-color",
        "--self",
        f"active_bg={active}",
        f"active_fg={ACTIVE_FG}",
        f"inactive_bg={inactive}",
        f"inactive_fg={INACTIVE_FG}",
    )


def _as_rgb(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        return int(value.lstrip("#"), 16)
    return int(value)


def least_used(other_tab_bgs: list[Any]) -> str:
    """Key of the palette color the other tabs use least; ties go to palette order."""
    by_rgb = {_as_rgb(active): key for key, _, active, _ in PALETTE}
    counts = {key: 0 for key, *_ in PALETTE}
    for bg in other_tab_bgs:
        key = by_rgb.get(_as_rgb(bg))
        if key is not None:
            counts[key] += 1
    return min(counts, key=lambda k: counts[k])  # dicts keep palette order; min keeps the first


# --- watcher role ----------------------------------------------------------


def on_load(boss: Any, data: dict[str, Any]) -> None:
    _log("watcher loaded")


def on_resize(boss: Any, window: Any, data: dict[str, Any]) -> None:
    # kitty calls on_resize once when a window is created, with an all-zero old geometry.
    try:
        old = data.get("old_geometry")
        if old is None or old.xnum or old.ynum:
            return
        tab = window.tabref()
        if tab is None or tab.active_bg is not None:
            return  # already colored: a split, the picker overlay, or a hand-picked tab
        tm = tab.tab_manager_ref()
        others = [t.active_bg for t in (tm.tabs if tm else []) if t is not tab]
        key = least_used(others)
        boss.call_remote_control(window, rc_args(key))
        _log(f"tab {tab.id}: auto {key}")
    except Exception as e:  # never let a cosmetic hook break window creation
        _log(f"on_resize error: {e!r}")


# --- kitten role -----------------------------------------------------------

_KEYS = {key for key, *_ in PALETTE}
_pending = bytearray()  # bytes already read but not yet parsed (keys can arrive batched)


def _next_byte(fd: int, timeout: float | None = None) -> int | None:
    if not _pending:
        if timeout is not None and not select.select([fd], [], [], timeout)[0]:
            return None
        _pending.extend(os.read(fd, 64))
    return _pending.pop(0)


def _read_key(fd: int) -> str:
    c = _next_byte(fd)
    if c == 0x1B:
        n = _next_byte(fd, 0.05)
        if n is None:
            return "esc"  # a lone ESC is the esc key, not the start of a sequence
        if n not in (ord("["), ord("O")):
            return ""  # alt+key: ignore
        while True:  # CSI / SS3: parameter bytes, then one final byte in 0x40-0x7E
            b = _next_byte(fd, 0.05)
            if b is None:
                return ""
            if 0x40 <= b <= 0x7E:
                return {ord("A"): "up", ord("B"): "down"}.get(b, "")
    if c in (0x0D, 0x0A):
        return "enter"
    if c == 0x03:
        return "esc"  # ctrl+c
    return chr(c).lower() if c is not None and c < 0x80 else ""


_SGR = re.compile(r"\x1b\[[0-9;]*m")
_TITLE = "Tab color"
_HELP = ("↑↓ / j k  move · enter  pick", "letter  pick · esc  cancel")


def _visible_len(text: str) -> int:
    """Printed width of text, ignoring SGR color codes (all glyphs here are 1 cell)."""
    return len(_SGR.sub("", text))


def _box(body: list[str], help_lines: tuple[str, ...]) -> list[str]:
    """Wrap rows in a rounded border, title in the top edge, help under a divider."""
    inner = max(_visible_len(s) for s in (*body, *help_lines, _TITLE + "  ")) + 4

    def row(text: str) -> str:
        return f"│  {text}{' ' * (inner - 2 - _visible_len(text))}│"

    blank = f"│{' ' * inner}│"
    top = f"╭─ \x1b[1m{_TITLE}\x1b[0m {'─' * (inner - len(_TITLE) - 3)}╮"
    return [
        top,
        blank,
        *(row(s) for s in body),
        blank,
        f"├{'─' * inner}┤",
        *(row(s) for s in help_lines),
        f"╰{'─' * inner}╯",
    ]


def _draw(sel: int) -> None:
    cols, rows = os.get_terminal_size()
    body = []
    for i, (key, name, active, _) in enumerate(PALETTE):
        r, g, b = (int(active[j : j + 2], 16) for j in (1, 3, 5))
        swatch = f"\x1b[48;2;{r};{g};{b}m    \x1b[0m"
        if i == sel:
            body.append(f"▶ {swatch}  \x1b[1m{key}  {name}\x1b[0m")
        else:
            body.append(f"  {swatch}  {key}  {name}")
    lines = _box(body, _HELP)
    width = _visible_len(lines[0])
    top = max(0, (rows - len(lines)) // 2)
    left = max(0, (cols - width) // 2)
    out = ["\x1b[2J"]
    for n, line in enumerate(lines):
        out.append(f"\x1b[{top + n + 1};{left + 1}H{line}")
    sys.stdout.write("".join(out))
    sys.stdout.flush()


def main(args: list[str]) -> str | None:
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    sel = 0
    try:
        tty.setraw(fd)
        sys.stdout.write("\x1b[?25l")
        while True:
            _draw(sel)
            k = _read_key(fd)
            if k in ("esc", "q"):
                return None
            if k == "enter":
                return PALETTE[sel][0]
            if k in _KEYS:
                return k
            if k in ("up", "k"):
                sel = (sel - 1) % len(PALETTE)
            elif k in ("down", "j"):
                sel = (sel + 1) % len(PALETTE)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\x1b[?25h\x1b[2J")
        sys.stdout.flush()


def handle_result(args: list[str], answer: str | None, target_window_id: int, boss: Any) -> None:
    if not answer:
        return
    try:
        window = boss.window_id_map.get(target_window_id)
        if window is None:
            _log(f"picker: window {target_window_id} is gone")
            return
        boss.call_remote_control(window, rc_args(answer))
        _log(f"window {target_window_id}: picked {answer}")
    except Exception as e:
        _log(f"handle_result error: {e!r}")
