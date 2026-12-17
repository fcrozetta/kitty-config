"""Tests for the kitten() and sophie() wrappers in shell-init.sh.

Stub `kitty` and `kitten` executables on PATH record their argv, so the
tests see exactly which launcher a wrapper call reaches. Regression cover
for issue #4: arguments named like a builtin kitten (hints, ssh, diff)
must reach the custom kitten, not start the builtin one.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SHELL_INIT = Path(__file__).resolve().parent.parent / "shell-init.sh"
SHELLS = [s for s in ("bash", "zsh") if shutil.which(s)]


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    kitty_dir = home / ".config" / "kitty"
    kitty_dir.mkdir(parents=True)
    for name in ("alias", "help", "hello", "sophie"):
        (kitty_dir / f"{name}.py").write_text('"""stub."""\n')
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "argv.log"
    for exe in ("kitty", "kitten"):
        stub = bin_dir / exe
        stub.write_text(
            f'#!/bin/sh\nprintf "{exe}" >> "{log}"\nfor a in "$@"; do printf " [%s]" "$a" >> "{log}"; done\necho >> "{log}"\n'
        )
        stub.chmod(0o755)
    return {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin", "log": log}


def run(shell: str, env: dict, command: str) -> list[str]:
    prelude = "compdef() { :; }\n" if shell == "zsh" else ""
    script = f'{prelude}. "{SHELL_INIT}"\n{command}\n'
    args = [shell, "-f", "-c", script] if shell == "zsh" else [shell, "--norc", "-c", script]
    subprocess.run(
        args,
        env={"HOME": env["HOME"], "PATH": env["PATH"]},
        check=True,
        capture_output=True,
        timeout=20,
    )
    return env["log"].read_text().splitlines() if env["log"].exists() else []


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("word", ["hints", "ssh", "diff", "icat"])
def test_builtin_named_argument_reaches_custom_kitten(shell, env, word):
    assert run(shell, env, f"kitten help {word}") == [f"kitty [+kitten] [help.py] [{word}]"]


@pytest.mark.parametrize("shell", SHELLS)
def test_alias_add_with_builtin_named_alias(shell, env):
    calls = run(shell, env, "kitten alias add hi 'echo hi'")
    assert calls == ["kitty [+kitten] [alias.py] [add] [hi] [echo hi]"]


@pytest.mark.parametrize("shell", SHELLS)
def test_custom_kitten_without_arguments(shell, env):
    assert run(shell, env, "kitten hello") == ["kitty [+kitten] [hello.py]"]


@pytest.mark.parametrize("shell", SHELLS)
def test_builtin_kitten_still_uses_kitten_launcher(shell, env):
    assert run(shell, env, "kitten icat picture.png") == ["kitten [icat] [picture.png]"]


@pytest.mark.parametrize("shell", SHELLS)
def test_explicit_py_name_passes_through(shell, env):
    assert run(shell, env, "kitten hello.py x") == ["kitten [hello.py] [x]"]


@pytest.mark.parametrize("shell", SHELLS)
def test_sophie_uses_kitty_plus_kitten(shell, env):
    assert run(shell, env, "sophie -p ssh") == ["kitty [+kitten] [sophie.py] [-p] [ssh]"]


@pytest.mark.parametrize("shell", SHELLS)
def test_kittyconfig_alias_opens_kitty_conf_in_nvim(shell, env):
    prelude = "compdef() { :; }\n" if shell == "zsh" else ""
    flags = ["-f", "-c"] if shell == "zsh" else ["--norc", "-c"]
    result = subprocess.run(
        [shell, *flags, f'{prelude}. "{SHELL_INIT}"\nalias kittyconfig'],
        env={"HOME": env["HOME"], "PATH": env["PATH"]},
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert 'nvim "$HOME/.config/kitty/kitty.conf"' in result.stdout
