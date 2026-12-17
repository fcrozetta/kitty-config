"""help.py — list your custom kittens and read their manuals.

Invoke from a shell:

    kitten help                 # browse the list, open a manual with enter
    kitten help tab_colors      # open one kitten's manual directly
    kitten help --list          # print the list (also what you get when piped)

Or press ctrl+cmd+h for the same list in an overlay over the current
window.

List keys

    up/down or j/k   move
    enter            open the manual; q in the manual comes back
    esc or q         close

Where the text comes from

    A kitten's manual is its module docstring. help reads it with
    Python's ast module and never imports or runs a kitten. The first
    paragraph, minus a leading "name.py — ", is the one-line summary.
    Files in the kitty config dir without a top-level main() are not
    kittens (a watcher-only file, tab_bar.py) and are skipped.

    The key column comes from your own kitty.conf: every map whose
    action is `kitten <name>.py`, after later maps override earlier
    ones.

    Manuals open in $PAGER, or less when PAGER is unset.
"""

from __future__ import annotations

import ast
import os
import re
import select
import shlex
import shutil
import subprocess
import sys
import termios
import tty
from collections.abc import Iterable, Iterator
from pathlib import Path

NO_DOC = "(no description)"
USAGE = "usage: kitten help [--list | <kitten name>]"
TITLE = "kitten help"
HELP_ROWS = ("↑↓ / j k  move · enter  manual", "esc / q  close")
MOD_BITS = ((4, "ctrl"), (2, "alt"), (1, "shift"), (8, "cmd"), (16, "hyper"), (32, "meta"))
SGR = re.compile(r"\x1b\[[0-9;]*m")


class Kitten:
    # A plain class, not a dataclass: kitty execs kitten files with
    # __name__ = "kitten" and no sys.modules entry, which dataclass needs
    # to resolve string annotations.
    def __init__(self, name: str, summary: str, manual: str, keys: list[str] | None = None) -> None:
        self.name = name
        self.summary = summary
        self.manual = manual
        self.keys = keys or []


# --- reading kittens -------------------------------------------------------


def read_kitten(path: Path) -> Kitten | None:
    """Summary and manual of one kitten file, read without importing it.

    Returns None when the file is not a kitten (no top-level main) or
    cannot be read or parsed.
    """
    try:
        # optimize=0: kitty runs its Python with -OO, where a plain ast.parse
        # (3.13+) drops docstrings from the tree.
        tree = compile(path.read_text(encoding="utf-8"), str(path), "exec", ast.PyCF_ONLY_AST, optimize=0)
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None
    has_main = any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "main" for node in tree.body
    )
    if not has_main:
        return None
    doc = (ast.get_docstring(tree) or "").strip()
    first_paragraph = " ".join(doc.split("\n\n", 1)[0].split())
    summary = re.sub(rf"^{re.escape(path.name)}\s*[—–:-]+\s*", "", first_paragraph)
    return Kitten(path.stem, summary or NO_DOC, doc or NO_DOC)


def discover(config_dir: Path) -> list[Kitten]:
    """Every kitten in the top level of the kitty config dir, sorted by name."""
    found = (read_kitten(path) for path in sorted(config_dir.glob("*.py")))
    return [kitten for kitten in found if kitten is not None]


def config_dir() -> Path:
    try:
        from kitty.constants import config_dir as kitty_config_dir

        return Path(kitty_config_dir)
    except ImportError:  # outside kitty's Python, e.g. under pytest
        env = os.environ.get("KITTY_CONFIG_DIRECTORY")
        return Path(env) if env else Path.home() / ".config" / "kitty"


# --- key bindings ----------------------------------------------------------


def key_text(mods: int, key: int, platform: str = sys.platform) -> str:
    """kitty.conf-style name for one key press, e.g. ctrl+cmd+t."""
    names = [name for bit, name in MOD_BITS if mods & bit]
    if platform != "darwin":
        names = ["super" if name == "cmd" else name for name in names]
    if key == 32:
        base = "space"
    elif 32 < key < 57344:
        base = chr(key)
    else:
        base = _functional_key_name(key)
    return "+".join(names + [base])


def _functional_key_name(key: int) -> str:
    try:
        from kitty.key_encoding import functional_key_number_to_name_map

        return functional_key_number_to_name_map[key].lower()
    except (ImportError, KeyError):
        return f"<{key}>"


def kitten_keys(bindings: Iterable[tuple[str, str, str]]) -> dict[str, list[str]]:
    """Custom kitten name -> its keys, from (mode, key, action) bindings that won.

    Only `kitten <file>.py` actions count: those are custom kittens.
    `kitten hints` and other builtin kittens are skipped.
    """
    keys: dict[str, list[str]] = {}
    for mode, key, action in bindings:
        parts = action.split()
        if len(parts) < 2 or parts[0] != "kitten" or not parts[1].endswith(".py"):
            continue
        label = f"{key} ({mode} mode)" if mode else key
        keys.setdefault(Path(parts[1]).stem, []).append(label)
    return keys


def config_bindings(conf: Path) -> Iterator[tuple[str, str, str]]:
    """(mode, key, action) for every map that wins in a kitty config.

    Needs kitty's Python. A later map for the same key sequence replaces
    an earlier one, and a no_op map removes it, as in kitty itself.
    """
    from kitty.config import load_config

    opts = load_config(str(conf))
    for mode_name, mode in opts.keyboard_modes.items():
        winners = {}
        for definitions in mode.keymap.values():
            for definition in definitions:
                winners[definition.unique_identity_within_keymap] = definition
        for definition in winners.values():
            if not definition.definition:
                continue
            sequence = (definition.trigger, *definition.rest)
            text = " > ".join(key_text(k.mods, k.key) for k in sequence)
            yield mode_name, text, definition.definition


def safe_kitten_keys(conf: Path) -> dict[str, list[str]]:
    """kitten_keys for a config file; empty when kitty or the file is unavailable."""
    try:
        return kitten_keys(config_bindings(conf))
    except Exception:  # never let a config problem hide the list itself
        return {}


def load(directory: Path) -> list[Kitten]:
    kittens = discover(directory)
    keys = safe_kitten_keys(directory / "kitty.conf")
    for kitten in kittens:
        kitten.keys = keys.get(kitten.name, [])
    return kittens


# --- plain output ----------------------------------------------------------


def _home(path: Path) -> str:
    text = str(path)
    home = str(Path.home())
    return "~" + text[len(home) :] if text.startswith(home + os.sep) else text


def list_text(kittens: list[Kitten], directory: Path) -> str:
    if not kittens:
        return f"No custom kittens in {_home(directory)}\n"
    name_w = max(len(k.name) for k in kittens)
    key_w = max((len(", ".join(k.keys)) for k in kittens), default=0)
    lines = [f"Custom kittens in {_home(directory)}  ·  kitten help <name> for a manual", ""]
    for k in kittens:
        keys = ", ".join(k.keys)
        row = f"  {k.name:<{name_w}}  "
        row += f"{keys:<{key_w}}  " if key_w else ""
        lines.append(row + k.summary)
    return "\n".join(lines) + "\n"


def manual_text(kitten: Kitten) -> str:
    keys = ", ".join(kitten.keys) if kitten.keys else "no key bound"
    header = f"{kitten.name}  ·  {keys}"
    return f"{header}\n{'─' * len(header)}\n\n{kitten.manual}\n"


def _less_prompt(text: str) -> str:
    return re.sub(r"([?:.%\\])", r"\\\1", text)


def page(text: str, title: str) -> None:
    """Show text in $PAGER (default less) when on a terminal, else print it."""
    if not sys.stdout.isatty():
        sys.stdout.write(text)
        return
    command = shlex.split(os.environ.get("PAGER") or "less")
    if command and Path(command[0]).name == "less":
        command += ["-R", "-+F", "-Ps" + _less_prompt(f"{title}  ·  q back  ·  ↑↓ space scroll  ·  / search")]
    if not command or shutil.which(command[0]) is None:
        sys.stdout.write(text)
        return
    subprocess.run(command, input=text, text=True, check=False)


# --- interactive list ------------------------------------------------------

_pending = bytearray()


def _next_byte(fd: int, timeout: float | None = None) -> int | None:
    if not _pending:
        if timeout is not None and not select.select([fd], [], [], timeout)[0]:
            return None
        chunk = os.read(fd, 1024)
        if not chunk:
            return None
        _pending.extend(chunk)
    return _pending.pop(0)


def read_key(fd: int) -> str:
    """One key press: "up", "down", "enter", "esc", or a lowercase character."""
    c = _next_byte(fd)
    if c == 0x1B:
        nxt = _next_byte(fd, 0.05)
        if nxt is None:
            return "esc"
        if nxt in (ord("["), ord("O")):
            seq = bytearray()
            while (b := _next_byte(fd, 0.05)) is not None:
                seq.append(b)
                if 0x40 <= b <= 0x7E:
                    break
            final = chr(seq[-1]) if seq else ""
            return {"A": "up", "B": "down"}.get(final, "")
        return ""
    if c in (0x0D, 0x0A):
        return "enter"
    if c == 0x03:
        return "esc"  # ctrl+c
    return chr(c).lower() if c is not None and c < 0x80 else ""


def _visible_len(text: str) -> int:
    return len(SGR.sub("", text))


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


def _box(body: list[str], help_rows: tuple[str, ...], inner: int) -> list[str]:
    def row(text: str) -> str:
        return f"│  {text}{' ' * (inner - 2 - _visible_len(text))}│"

    blank = f"│{' ' * inner}│"
    top = f"╭─ \x1b[1m{TITLE}\x1b[0m {'─' * (inner - len(TITLE) - 3)}╮"
    return [
        top,
        blank,
        *(row(s) for s in body),
        blank,
        f"├{'─' * inner}┤",
        *(row(s) for s in help_rows),
        f"╰{'─' * inner}╯",
    ]


def draw(kittens: list[Kitten], sel: int, directory: Path) -> None:
    cols, rows = os.get_terminal_size()
    max_inner = max(len(TITLE) + 4, cols - 4)
    name_w = max((len(k.name) for k in kittens), default=0)
    key_w = max((len(", ".join(k.keys)) for k in kittens), default=0)
    plain = []
    for k in kittens:
        keys = ", ".join(k.keys)
        plain.append((f"{k.name:<{name_w}}  " + (f"{keys:<{key_w}}  " if key_w else ""), k.summary))
    if not kittens:
        plain = [("", f"No custom kittens in {_home(directory)}")]
    widest = max(len(a) + len(b) + 2 for a, b in plain)
    inner = min(max_inner, max(widest, *(len(h) for h in HELP_ROWS), len(TITLE) + 2) + 4)
    room = max(1, rows - 9)  # borders, blanks, divider, help rows
    first = min(max(0, sel - room + 1), max(0, len(plain) - room))
    body = []
    for i, (left, summary) in list(enumerate(plain))[first : first + room]:
        text = _fit(left + summary, inner - 4)
        if kittens and i == sel:
            body.append(f"▶ \x1b[1m{text}\x1b[0m")
        else:
            body.append(f"  {text}")
    lines = _box(body, HELP_ROWS, inner)
    top = max(0, (rows - len(lines)) // 2)
    left = max(0, (cols - inner - 2) // 2)
    out = ["\x1b[2J"]
    for n, line in enumerate(lines):
        out.append(f"\x1b[{top + n + 1};{left + 1}H{line}")
    sys.stdout.write("".join(out))
    sys.stdout.flush()


def browse(kittens: list[Kitten], directory: Path) -> None:
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    sel = 0
    sys.stdout.write("\x1b[?1049h\x1b[?25l")  # alternate screen, hide cursor
    try:
        tty.setraw(fd)
        while True:
            draw(kittens, sel, directory)
            key = read_key(fd)
            if key in ("esc", "q"):
                return
            if key in ("up", "k") and kittens:
                sel = (sel - 1) % len(kittens)
            elif key in ("down", "j") and kittens:
                sel = (sel + 1) % len(kittens)
            elif key == "enter" and kittens:
                termios.tcsetattr(fd, termios.TCSADRAIN, saved)
                sys.stdout.write("\x1b[?25h\x1b[2J\x1b[H")
                sys.stdout.flush()
                page(manual_text(kittens[sel]), f"help {kittens[sel].name}")
                sys.stdout.write("\x1b[?1049h\x1b[?25l")  # a pager may have left the alternate screen
                tty.setraw(fd)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()


# --- entry points ----------------------------------------------------------


def _is_builtin(name: str) -> bool:
    try:
        from kittens.runner import all_kitten_names

        return name.replace("-", "_") in all_kitten_names()
    except Exception:
        return False


def main(args: list[str]) -> None:
    argv = args[1:]
    directory = config_dir()
    kittens = load(directory)
    if argv and argv[0] in ("-h", "--help"):
        argv = ["help"]  # __doc__ is None under kitty's -OO Python; show the manual instead
        if not any(k.name == "help" for k in kittens):
            print(USAGE)
            return
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if argv == ["--list"] or (not argv and not interactive):
        sys.stdout.write(list_text(kittens, directory))
        return
    if not argv:
        browse(kittens, directory)
        return
    name = argv[0].removesuffix(".py")
    match = next((k for k in kittens if k.name == name), None)
    if match is None:
        print(f"help: no custom kitten named {name!r} in {_home(directory)}", file=sys.stderr)
        if _is_builtin(name):
            print(f"  {name} is built into kitty: run `kitten {name} --help`", file=sys.stderr)
        print("Custom kittens: " + ", ".join(k.name for k in kittens), file=sys.stderr)
        raise SystemExit(1)
    page(manual_text(match), f"help {match.name}")


def handle_result(args: list[str], answer: str, target_window_id: int, boss) -> None:
    # Called after main() returns. Nothing to do: help only reads.
    pass
