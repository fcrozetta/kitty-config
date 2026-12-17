"""Tests for kittens/help.py: reading kittens, key labels, output, the list UI.

These run under plain pytest, where kitty's modules are missing: the key
column is fed through kitten_keys() directly. tests/kitty_internals.py
checks config_bindings() against kitty's real config loader.
"""

import importlib.util
import os
import pty
import select
import signal
import struct
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
KITTEN = REPO / "kittens" / "help.py"

_spec = importlib.util.spec_from_file_location("help_kitten", KITTEN)
help_kitten = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(help_kitten)


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text)
    return path


# --- loading ---


@pytest.mark.parametrize("name", ["help.py", "tab_colors.py"])
def test_loads_the_way_kitty_loads_kittens(name):
    # kitty's kitten runner execs the file with __name__ = "kitten" and no
    # sys.modules entry; module-level code must survive that.
    path = REPO / "kittens" / name
    namespace = {"__name__": "kitten"}
    exec(compile(path.read_text(), str(path), "exec"), namespace)
    assert callable(namespace["main"]) and callable(namespace["handle_result"])


# --- reading kittens ---


def test_summary_drops_name_prefix_and_joins_first_paragraph(tmp_path):
    path = write(
        tmp_path, "demo.py", '"""demo.py — first line\ncontinues here.\n\nUsage below."""\ndef main(args): pass\n'
    )
    kitten = help_kitten.read_kitten(path)
    assert kitten.name == "demo"
    assert kitten.summary == "first line continues here."
    assert "Usage below." in kitten.manual


def test_summary_accepts_colon_separator(tmp_path):
    path = write(tmp_path, "demo.py", '"""demo.py: does things."""\ndef main(args): pass\n')
    assert help_kitten.read_kitten(path).summary == "does things."


def test_kitten_without_docstring(tmp_path):
    path = write(tmp_path, "bare.py", "def main(args): pass\n")
    kitten = help_kitten.read_kitten(path)
    assert kitten.summary == kitten.manual == help_kitten.NO_DOC


def test_file_without_main_is_not_a_kitten(tmp_path):
    path = write(tmp_path, "watcher.py", '"""a watcher."""\ndef on_resize(boss, window, data): pass\n')
    assert help_kitten.read_kitten(path) is None


def test_broken_file_is_skipped(tmp_path):
    assert help_kitten.read_kitten(write(tmp_path, "broken.py", "def main(:\n")) is None


def test_kitten_is_never_executed(tmp_path):
    marker = tmp_path / "ran"
    path = write(tmp_path, "boom.py", f'"""boom.py — x."""\nopen({str(marker)!r}, "w")\ndef main(args): pass\n')
    help_kitten.read_kitten(path)
    assert not marker.exists()


def test_discover_follows_symlinks_and_sorts(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    config = tmp_path / "config"
    config.mkdir()
    write(source, "zeta.py", '"""zeta.py — z."""\ndef main(args): pass\n')
    (config / "zeta.py").symlink_to(source / "zeta.py")
    (config / "gone.py").symlink_to(source / "missing.py")
    write(config, "alpha.py", '"""alpha.py — a."""\ndef main(args): pass\n')
    assert [k.name for k in help_kitten.discover(config)] == ["alpha", "zeta"]


def test_every_shipped_kitten_has_a_summary():
    kittens = help_kitten.discover(REPO / "kittens")
    assert kittens, "no kittens found"
    for kitten in kittens:
        assert kitten.summary != help_kitten.NO_DOC, f"{kitten.name}.py needs a 'name.py — summary' docstring"


# --- key labels ---


@pytest.mark.parametrize(
    ("mods", "key", "platform", "text"),
    [
        (12, ord("t"), "darwin", "ctrl+cmd+t"),
        (12, ord("t"), "linux", "ctrl+super+t"),
        (5, ord("p"), "darwin", "ctrl+shift+p"),
        (8, 32, "darwin", "cmd+space"),
    ],
)
def test_key_text(mods, key, platform, text):
    assert help_kitten.key_text(mods, key, platform) == text


def test_kitten_keys_keeps_custom_kittens_only():
    keys = help_kitten.kitten_keys(
        [
            ("", "ctrl+cmd+t", "kitten tab_colors.py"),
            ("", "ctrl+shift+e", "kitten hints"),
            ("", "ctrl+cmd+j", "kitten /opt/kittens/jump.py --fast"),
            ("resize", "r", "kitten tab_colors.py"),
            ("", "ctrl+cmd+n", "new_window"),
        ]
    )
    assert keys == {"tab_colors": ["ctrl+cmd+t", "r (resize mode)"], "jump": ["ctrl+cmd+j"]}


# --- output ---


def kittens_fixture():
    return [
        help_kitten.Kitten("alpha", "does a.", "alpha.py — does a.\n\nMore.", ["ctrl+cmd+a"]),
        help_kitten.Kitten("beta", "does b.", "beta.py — does b."),
    ]


def test_list_text_columns(tmp_path):
    text = help_kitten.list_text(kittens_fixture(), tmp_path)
    assert "  alpha  ctrl+cmd+a  does a." in text
    assert "  beta               does b." in text


def test_manual_text_names_the_key():
    assert help_kitten.manual_text(kittens_fixture()[0]).startswith("alpha  ·  ctrl+cmd+a\n")
    assert "no key bound" in help_kitten.manual_text(kittens_fixture()[1])


def test_main_prints_manual_when_piped(tmp_path, monkeypatch, capsys):
    write(tmp_path, "alpha.py", '"""alpha.py — does a.\n\nDetails."""\ndef main(args): pass\n')
    monkeypatch.setenv("KITTY_CONFIG_DIRECTORY", str(tmp_path))
    help_kitten.main(["help.py", "alpha"])
    assert "Details." in capsys.readouterr().out


def test_main_unknown_name_lists_kittens(tmp_path, monkeypatch, capsys):
    write(tmp_path, "alpha.py", '"""alpha.py — does a."""\ndef main(args): pass\n')
    monkeypatch.setenv("KITTY_CONFIG_DIRECTORY", str(tmp_path))
    with pytest.raises(SystemExit) as exit_info:
        help_kitten.main(["help.py", "nope"])
    assert exit_info.value.code == 1
    assert "Custom kittens: alpha" in capsys.readouterr().err


def test_less_prompt_escapes_specials():
    assert help_kitten._less_prompt("a.b?c:d%e") == r"a\.b\?c\:d\%e"


# --- list UI in a pseudo-terminal ---


def run_browse(keys: list[bytes], config: Path) -> bytes:
    pid, fd = pty.fork()
    if pid == 0:
        import fcntl
        import termios

        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
        os.environ.update(KITTY_CONFIG_DIRECTORY=str(config), PAGER="cat")
        # pytest replaces sys.stdin/stdout; point them back at the pty.
        sys.stdin = os.fdopen(0, "r", closefd=False)
        sys.stdout = os.fdopen(1, "w", closefd=False)
        try:
            help_kitten.main(["help.py"])
        finally:
            sys.stdout.flush()
            os._exit(0)
    screen = b""

    def pump(until, seconds=5):
        nonlocal screen
        deadline = time.time() + seconds
        while time.time() < deadline and not until(screen):
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    return
                if not chunk:
                    return
                screen += chunk

    pump(lambda s: "╯".encode() in s)
    for key in keys:
        os.write(fd, key)
        time.sleep(0.2)
        pump(lambda s: False, 0.3)
    deadline = time.time() + 5
    while time.time() < deadline:
        if os.waitpid(pid, os.WNOHANG)[0]:
            return screen
        pump(lambda s: False, 0.1)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    pytest.fail("help list did not exit")


@pytest.fixture
def config(tmp_path):
    write(tmp_path, "alpha.py", '"""alpha.py — does a.\n\nAlpha manual body."""\ndef main(args): pass\n')
    write(tmp_path, "beta.py", '"""beta.py — does b.\n\nBeta manual body."""\ndef main(args): pass\n')
    return tmp_path


def test_browse_lists_kittens_in_a_box_and_closes_on_esc(config):
    screen = run_browse([b"\x1b"], config)
    assert "╭─ ".encode() in screen and b"kitten help" in screen
    assert b"alpha" in screen and b"does b." in screen
    assert screen.rstrip().endswith(b"\x1b[?1049l")  # restored the shell screen


def test_browse_enter_opens_selected_manual(config):
    screen = run_browse([b"j", b"\r", b"q"], config)
    assert b"Beta manual body." in screen
    assert b"Alpha manual body." not in screen
