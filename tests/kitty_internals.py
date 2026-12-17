"""kitty_internals.py — checks that need kitty's own Python.

The pytest suite stubs kitty. This script runs the kittens against kitty's
real modules instead, the parts kitty does not document and may change:

  * tab_colors: kitty.boss.Boss.call_remote_control with set-tab-color --self
  * help: kitty.config.load_config keymaps (later maps and no_op override
    earlier ones), and docstrings surviving kitty's -OO interpreter
  * base.conf: the active tab title template really draws underlined

Run it after every kitty upgrade (not collected by pytest):

    kitty +runpy "import runpy; runpy.run_path('tests/kitty_internals.py', run_name='__main__')"

Exit code 0 means every check passed. Nothing touches the running kitty.
"""

import os
import runpy
import sys
import tempfile
import types
import weakref
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent if "__file__" in globals() else Path.cwd()
os.environ["HOME"] = tempfile.mkdtemp(prefix="kitty-config-internals-")  # logs go here

from kitty.boss import Boss  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


# --- tab_colors through kitty's real Boss.call_remote_control ---

tc = runpy.run_path(str(REPO / "kittens" / "tab_colors.py"))


class Tab:
    active_bg = active_fg = inactive_bg = inactive_fg = None

    def __init__(self, tab_id, manager):
        self.id = tab_id
        self.tab_manager_ref = weakref.ref(manager)
        self.dirty = 0

    def mark_tab_bar_dirty(self):
        self.dirty += 1


class Manager:
    tabs = []


class Window:
    def __init__(self, window_id, tab):
        self.id = window_id
        self.tabref = weakref.ref(tab)


class FakeBoss:
    window_id_map = {}
    call_remote_control = Boss.call_remote_control


new = {"old_geometry": types.SimpleNamespace(xnum=0, ynum=0)}
manager, boss = Manager(), FakeBoss()
first = Tab(1, manager)
manager.tabs = [first]
tc["on_resize"](boss, Window(10, first), new)
check("tab_colors: set-tab-color --self stores an int on the tab", first.active_bg == 0xCE3E60, repr(first.active_bg))
check("tab_colors: tab bar marked dirty", first.dirty >= 1, first.dirty)
check("tab_colors: inactive colors set too", first.inactive_bg == 0x5D1C2B, repr(first.inactive_bg))
boss.window_id_map = {10: Window(10, first)}
tc["handle_result"]([], "c", 10, boss)
check("tab_colors: picker result applied", first.active_bg == 0x389AAC, repr(first.active_bg))

# --- help against kitty's config loader ---

hk = runpy.run_path(str(REPO / "kittens" / "help.py"))
kittens = hk["discover"](REPO / "kittens")
check(
    "help: docstrings survive kitty's -OO Python",
    bool(kittens) and all(k.summary != hk["NO_DOC"] for k in kittens),
    [k.name for k in kittens if k.summary == hk["NO_DOC"]],
)

conf_dir = Path(tempfile.mkdtemp(prefix="kitty-config-conf-"))
(conf_dir / "kitty.conf").write_text(
    f"include {REPO / 'base.conf'}\n"
    "map ctrl+cmd+h no_op\n"  # a user override removes help's key
    "map ctrl+cmd+x kitten tab_colors.py\n"  # a second key for the same kitten
    "map --new-mode demo ctrl+cmd+d\n"
    "map --mode demo t kitten tab_colors.py\n"
)
keys = hk["kitten_keys"](hk["config_bindings"](conf_dir / "kitty.conf"))
check("help: base.conf key found", "ctrl+cmd+t" in keys.get("tab_colors", []), keys)
check("help: extra key found", "ctrl+cmd+x" in keys.get("tab_colors", []), keys)
check("help: keyboard-mode key labelled", "t (demo mode)" in keys.get("tab_colors", []), keys)
check("help: no_op override removes a key", "help" not in keys, keys)
check("help: builtin kittens ignored", not any(name in keys for name in ("hints", "unicode_input")), keys)

# --- base.conf: the active tab title is underlined ---

import kitty.tab_bar as tab_bar  # noqa: E402
from kitty.config import load_config  # noqa: E402
from kitty.fast_data_types import Screen  # noqa: E402

template = load_config(str(REPO / "base.conf")).active_tab_title_template
title = eval(  # how kitty's tab bar evaluates templates
    tab_bar.compile_template(template), {"__builtins__": tab_bar.safe_builtins}, {"index": 2, "title": "~/src/demo"}
)
screen = Screen(None, 1, 40)
tab_bar.draw_attributed_string(title, screen)
line = screen.line(0)
check("base.conf: active tab title text", str(line).startswith("2: demo"), repr(str(line)))
check(
    "base.conf: active tab title underlined",
    all(line.cursor_from(x).decoration == 1 for x in range(len("2: demo"))),
    [line.cursor_from(x).decoration for x in range(8)],
)
check("base.conf: underline ends with the title", line.cursor_from(len("2: demo")).decoration == 0)

print(f"\n{'ALL PASSED' if not failures else f'{len(failures)} FAILED'}")
sys.exit(1 if failures else 0)
