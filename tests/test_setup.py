"""Tests for setup.sh (kitty-config-setup), run against a temporary HOME.

KITTY_CONFIG_SKIP_CASKS and KITTY_CONFIG_SKIP_RELOAD keep the script away
from brew and from any running kitty, so only files under the temporary
HOME change.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SETUP = REPO / "setup.sh"
UNINSTALL = REPO / "scripts" / "uninstall.sh"
JAPANESQUE = REPO / "themes" / "Japanesque.conf"
INCLUDE_LINE = "include themes/Japanesque.conf"


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".zshrc").write_text("# user zshrc\n")
    return tmp_path


def setup(home: Path, script: Path = SETUP) -> str:
    result = subprocess.run(
        ["bash", str(script)],
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "KITTY_CONFIG_SKIP_CASKS": "1",
            "KITTY_CONFIG_SKIP_RELOAD": "1",
            "KITTY_CONFIG_UNINSTALL_FORCE": "1",
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return result.stdout


def kitty_dir(home: Path) -> Path:
    return home / ".config" / "kitty"


def current_theme(home: Path) -> str:
    return (kitty_dir(home) / "current-theme.conf").read_text()


def seed_theme(home: Path, text: str) -> None:
    kitty_dir(home).mkdir(parents=True, exist_ok=True)
    (kitty_dir(home) / "current-theme.conf").write_text(text)


def test_fresh_install_includes_shipped_theme(home):
    out = setup(home)
    assert "Creating current-theme.conf" in out
    lines = [line for line in current_theme(home).splitlines() if not line.startswith("#")]
    assert lines == [INCLUDE_LINE]
    conf = (kitty_dir(home) / "kitty.conf").read_text()
    assert "# BEGIN_KITTY_THEME" in conf and "include current-theme.conf" in conf
    assert (kitty_dir(home) / "themes" / "Japanesque.conf").resolve() == JAPANESQUE


def test_old_byte_copy_switches_to_include(home):
    seed_theme(home, JAPANESQUE.read_text())
    out = setup(home)
    assert "switching it to an include" in out
    assert INCLUDE_LINE in current_theme(home)


def test_old_copy_with_other_comments_switches_to_include(home):
    settings = [line for line in JAPANESQUE.read_text().splitlines() if line and not line.startswith("#")]
    seed_theme(home, "# edited header\n\n" + "\n".join(reversed(settings)) + "\n")
    setup(home)
    assert INCLUDE_LINE in current_theme(home)


def test_other_theme_is_left_alone(home):
    custom = "# Theme picked with kitten themes\nbackground #000000\nforeground #ffffff\n"
    seed_theme(home, custom)
    out = setup(home)
    assert "holds another theme; leaving alone" in out
    assert current_theme(home) == custom


def test_second_run_changes_nothing(home):
    setup(home)
    before = {p.name: p.read_text() for p in kitty_dir(home).glob("*.conf")}
    zshrc_before = (home / ".zshrc").read_text()
    out = setup(home)
    assert "already follows themes/Japanesque.conf" in out
    assert {p.name: p.read_text() for p in kitty_dir(home).glob("*.conf")} == before
    assert (home / ".zshrc").read_text() == zshrc_before
    assert zshrc_before.count("# BEGIN_KITTY_CONFIG_SHELL") == 1


def test_removed_theme_block_stays_removed(home):
    setup(home)
    conf = kitty_dir(home) / "kitty.conf"
    text = conf.read_text()
    start = text.index("# BEGIN_KITTY_THEME")
    end = text.index("# END_KITTY_THEME") + len("# END_KITTY_THEME\n")
    conf.write_text(text[:start] + text[end:])
    setup(home)
    assert "# BEGIN_KITTY_THEME" not in conf.read_text()


def test_kittens_are_linked(home):
    setup(home)
    for kitten in (REPO / "kittens").glob("*.py"):
        assert (kitty_dir(home) / kitten.name).resolve() == kitten


@pytest.fixture
def pkgshare(tmp_path):
    """A copy of the repo laid out like a brew install, which uninstall expects."""
    share = tmp_path / "prefix" / "share" / "kitty-config"
    share.mkdir(parents=True)
    for name in ("setup.sh", "base.conf", "shell-init.sh"):
        shutil.copy(REPO / name, share / name)
    for name in ("themes", "kittens", "deps"):
        shutil.copytree(REPO / name, share / name, ignore=shutil.ignore_patterns("__pycache__"))
    return share


def settings(text: str) -> list[str]:
    return sorted(line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#"))


def test_uninstall_keeps_the_theme_as_a_copy(home, pkgshare):
    setup(home, pkgshare / "setup.sh")
    out = setup(home, UNINSTALL)
    assert "so the theme stays" in out
    assert not (kitty_dir(home) / "themes" / "Japanesque.conf").exists()
    assert settings(current_theme(home)) == settings(JAPANESQUE.read_text())


def test_uninstall_leaves_another_theme_alone(home, pkgshare):
    custom = "background #000000\n"
    seed_theme(home, custom)
    setup(home, pkgshare / "setup.sh")
    setup(home, UNINSTALL)
    assert current_theme(home) == custom
