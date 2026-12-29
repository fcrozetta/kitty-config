"""kitty_internals.py — checks that need kitty's own Python.

The pytest suite stubs kitty. This script runs the kittens against kitty's
real modules instead, the parts kitty does not document and may change:

  * tab_colors: kitty.boss.Boss.call_remote_control with set-tab-color --self,
    and with set-colors tab_bar_background reaching every tab bar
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

    def relayout_borders(self):
        pass


class TabBar:
    """Stands in for kitty.tab_bar.TabBar: records what set-colors hands it."""

    def __init__(self):
        self.specs = []

    def patch_colors(self, spec):
        self.specs.append(dict(spec))

    def layout(self):
        pass


class Manager:
    tabs = []
    active_tab = None
    os_window_id = 0

    def __init__(self):
        self.tab_bar = TabBar()

    def mark_tab_bar_dirty(self):
        pass


class Window:
    def __init__(self, window_id, tab):
        from kitty.fast_data_types import ColorProfile

        self.id = window_id
        self.tabref = weakref.ref(tab)
        self.screen = types.SimpleNamespace(color_profile=ColorProfile())

    def refresh(self):
        pass


class FakeBoss:
    window_id_map = {}
    all_windows = ()
    all_tab_managers = ()
    call_remote_control = Boss.call_remote_control


new = {"old_geometry": types.SimpleNamespace(xnum=0, ynum=0)}
manager, boss = Manager(), FakeBoss()
first = Tab(1, manager)
manager.tabs = [first]
manager.active_tab = first
boss.all_tab_managers = (manager,)
import kitty.colors  # noqa: E402

from kitty.fast_data_types import set_options  # noqa: E402
from kitty.options.types import defaults  # noqa: E402

kitty.colors.get_boss = lambda: boss  # set-colors asks kitty for the boss to find the tab bars
set_options(defaults)  # and reads the options, which only a running kitty has set
tc["on_resize"](boss, Window(10, first), new)
check("tab_colors: set-tab-color --self stores an int on the tab", first.active_bg == 0x8FA071, repr(first.active_bg))
check("tab_colors: tab bar marked dirty", first.dirty >= 1, first.dirty)
check("tab_colors: inactive colors set too", first.inactive_bg == 0x404833, repr(first.inactive_bg))
boss.window_id_map = {10: Window(10, first)}
tc["handle_result"]([], "c", 10, boss)
check("tab_colors: picker result applied", first.active_bg == 0x0093A5, repr(first.active_bg))
bars = [spec.get("tab_bar_background") for spec in manager.tab_bar.specs]
check("tab_colors: new tab in view tints the tab bar through set-colors", bars[:1] == [0x1D2017], repr(bars))
check("tab_colors: picker result tints the tab bar", bars[-1:] == [0x001D21], repr(bars))
first.active_bg = 0x7997BE
tc["on_focus_change"](boss, Window(10, first), {"focused": True})
check("tab_colors: focus change tints the tab bar", manager.tab_bar.specs[-1].get("tab_bar_background") == 0x181E26, repr(manager.tab_bar.specs[-1]))
first.active_bg = None
tc["on_focus_change"](boss, Window(10, first), {"focused": True})
last = manager.tab_bar.specs[-1]
check("tab_colors: a tab without a color clears the tint", "tab_bar_background" in last and last["tab_bar_background"] is None, repr(last))
errors = Path(os.environ["HOME"], "Library", "Logs", "kitty-tab-colors.log")
logged = errors.read_text() if errors.exists() else ""
check("tab_colors: nothing logged as an error", "error" not in logged, logged[-300:])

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
