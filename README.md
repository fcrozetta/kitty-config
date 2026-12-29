# kitty-config

Personal [kitty](https://sw.kovidgoyal.net/kitty/) terminal configuration,
distributed via Homebrew. macOS only.

## Prerequisite

Install kitty via the
[official installer](https://sw.kovidgoyal.net/kitty/binary/). This formula
does **not** install kitty itself.

Other dependencies (fonts) are installed by `kitty-config-setup`, not by
the formula — see [Dependencies](#dependencies) below.

## Installation

```bash
brew install fcrozetta/tools/kitty-config
kitty-config-setup
```

`brew install` installs all dependencies declared in the formula's
`depends_on`. It cannot write outside its prefix, so it does **not** wire
up `~/.config/kitty/`.

`kitty-config-setup` does the rest:

- Inserts a managed `BEGIN_KITTY_CONFIG` block at the top of
  `~/.config/kitty/kitty.conf` that includes this formula's `base.conf`.
  Your existing `kitty.conf` content is preserved.
- Creates `~/.config/kitty/themes/` and `~/.config/kitty/kittens/` if absent
  and symlinks each curated theme/kitten from the formula into them.
- Writes `~/.config/kitty/current-theme.conf` as one line,
  `include themes/Sorcerer.conf`, so theme changes in this repo reach
  every machine on upgrade: a file setup wrote for the earlier default,
  Japanesque, is switched to Sorcerer. On first install it also adds a
  `BEGIN_KITTY_THEME` block so the theme loads. To use another theme on
  one machine, run `kitten themes`: it replaces `current-theme.conf`, and
  setup leaves a file holding another theme alone. That includes
  Japanesque, which is still shipped in `themes/`. A full copy of
  Sorcerer, which uninstall leaves behind, is switched back to the
  include.
- Sends `SIGUSR1` to running kitty instances to reload config.

> [!NOTE]
> `kitty-config-setup` is idempotent. Re-run it after every
> `brew upgrade` to pick up new themes, kittens, or `base.conf` changes.

### Upgrades

```bash
brew upgrade kitty-config
kitty-config-setup
```

### Uninstall

```bash
kitty-config-uninstall
brew uninstall kitty-config
brew autoremove
```

`kitty-config-uninstall` removes only what this formula added:

- The `BEGIN_KITTY_CONFIG` block from `kitty.conf`.
- Symlinks in `themes/` and `kittens/` that point into the formula's prefix.

If your `current-theme.conf` is an include of a shipped theme, such as the
`include themes/Sorcerer.conf` that setup wrote, uninstall replaces it with
a full copy of that theme first, so
your colors stay. It does **not** touch a `current-theme.conf` holding any
other theme, the `BEGIN_KITTY_THEME` block (managed by `kitten themes`),
your own files in `themes/` or `kittens/`, or any other content in
`kitty.conf`.

### Dependencies

The formula itself only declares `depends_on :macos`. Cask deps are
installed by `kitty-config-setup` at user level (`brew install --cask
…`), because declaring casks in a formula is unreliable across
Homebrew versions.

| Tool                       | Purpose                | Installed by         |
| -------------------------- | ---------------------- | -------------------- |
| kitty                      | Terminal emulator      | you (manually)       |
| font-fira-code-nerd-font   | Default font           | `kitty-config-setup` |

## Layout

After `kitty-config-setup`, your config dir looks like:

```
~/.config/kitty/
├── kitty.conf            # yours, with our managed block at the top
├── current-theme.conf    # include themes/Sorcerer.conf, until `kitten themes` replaces it
├── hello.py              → symlink → $pkgshare/kittens/hello.py
├── alias.py              → symlink → $pkgshare/kittens/alias.py
├── sophie.py             → symlink → $pkgshare/kittens/sophie.py
├── help.py               → symlink → $pkgshare/kittens/help.py
├── tab_colors.py         → symlink → $pkgshare/kittens/tab_colors.py
├── (other shipped kittens, also at top level)
├── aliases.zsh           # yours, created by `kitten alias`, never touched by setup
├── themes/
│   ├── Sorcerer.conf     → symlink → $pkgshare/themes/Sorcerer.conf
│   ├── Japanesque.conf   → symlink → $pkgshare/themes/Japanesque.conf
│   └── (your themes)
└── (your own kittens go directly here as *.py)
```

Kittens live at the top of `~/.config/kitty/` (not in a subfolder)
because that's where kitty's resolver looks. kitty natively requires
the `.py` extension when invoking custom kittens (`kitten hello.py`),
which is hidden by the shell-init layer (see below):

```bash
kitten hello              # via shell-init wrapper -> kitten hello.py
kitten hello Iris         # passes args
```

Inside `kitty.conf` keybinds, you must still use the full filename
(shell wrappers don't apply there):

```conf
map kitty_mod+h kitten hello.py
```

## Tab colors

Every new tab gets its own color: the palette color the other tabs in
its OS window use least, so the first five tabs all differ. Red is never
given to a new tab; it is there for you to pick. Press
`ctrl+cmd+t` to open a picker over the window and change the current
tab's color:

| Key | Does |
|---|---|
| `↑` `↓` or `j` `k`, then `enter` | pick the highlighted color |
| `r` `g` `y` `b` `p` `c` | pick that color directly |
| `esc` or `q` | cancel |

The empty part of the tab bar takes the color of the tab in view, at
20%, and changes as you switch tabs. kitty has one tab bar color for all
its OS windows, so with several open every tab bar follows the tab you
focused last.

`base.conf` sets it up with two lines, `watcher tab_colors.py` and
`map ctrl+cmd+t kitten tab_colors.py`. Colors are applied from inside
kitty (`set-tab-color --self` and `set-colors`), so
`allow_remote_control` stays off.
The active tab's title is bold and underlined, so it stands out from the
others whatever their colors. Colors are runtime state: they are lost
when a tab closes or kitty restarts. Problems are logged to `~/Library/Logs/kitty-tab-colors.log`
(macOS) or `$XDG_STATE_HOME/kitty-tab-colors.log`.

The six colors are taken from the Sorcerer theme and are written into the
kitten itself, so the tabs keep them under any other theme. A test fails
if the kitten and `themes/Sorcerer.conf` drift apart.

kitty keeps a watcher loaded for the life of the process, so after
upgrading kitty-config the automatic coloring changes only once kitty
restarts. The picker is re-read every time it opens.

## Kitten help

`kitten help` lists every custom kitten in `~/.config/kitty`, with its
one-line summary and the key it is bound to in your `kitty.conf`:

```bash
kitten help               # browse the list; enter opens a manual
kitten help tab_colors    # open one kitten's manual directly
kitten help --list        # print the list (also what you get when piped)
```

`ctrl+cmd+h` opens the same list in an overlay. A manual is the kitten's
module docstring, read without importing or running the kitten, and
shown in `$PAGER` (default `less`). The docstring's first paragraph,
after a leading `name.py — `, is the summary. Your own kittens show up
too, as long as they define `main()`.

## Shell integration

`kitty-config-setup` adds a `BEGIN_KITTY_CONFIG_SHELL` block to your
`~/.zshrc` that sources `shell-init.sh` from the formula's pkgshare.
This provides:

- A `kitten` function that auto-appends `.py` for custom kittens, so
  `kitten hello` works without typing the extension. Custom kittens run
  through `kitty +kitten`, so an argument named like a builtin kitten
  (`kitten help hints`, `kitten alias add ssh …`) reaches your kitten
  instead of starting the builtin one.
- Tab completion for the `kitten` command listing your custom kittens
  + common built-ins (icat, themes, ssh, …).
- Managed aliases: sources `~/.config/kitty/aliases.zsh` and re-sources
  it after `kitten alias` changes it, so the current shell stays in sync.
- A `sophie` function that shadows any `sophie` on `PATH` and routes to
  the sophie kitten (see below).
- A `kittyconfig` alias that opens `~/.config/kitty/kitty.conf` in nvim.

### Managed aliases (`kitten alias`)

Keeps CLI-managed aliases in `~/.config/kitty/aliases.zsh`, separate from
aliases you author in `~/.zshrc`:

```bash
kitten alias add gs 'git status -sb'   # create or overwrite (prints old value)
kitten alias rm gs                     # remove
kitten alias list                      # print managed alias lines
```

The file is user data: created on first `add`, never overwritten by
`kitty-config-setup`. Only `alias` lines are managed — anything else you
hand-add to the file is preserved.

### `sophie` — agent backend dispatch

Routes the `sophie` agent to one of two backend CLIs:

```bash
sophie --claude              # claude --agent sophie
sophie --hermes              # hermes -p sophie
sophie                       # $SOPHIE_DEFAULT, else claude
sophie --claude -p 'status'  # extra args forward verbatim
```

The `sophie()` function in `shell-init.sh` deliberately shadows any
`sophie` on `PATH` — a kitten cannot claim a bare command name on its
own. That shadowing only applies to shells that source `shell-init.sh`:
**scripts and non-interactive shells still get whatever `sophie` is on
`PATH`.**

Set the no-argument default with `SOPHIE_DEFAULT=claude` or
`SOPHIE_DEFAULT=hermes`; unset means `claude`. An unrecognised value is
an error rather than a silent fallback, so a typo is loud.

The backend selector is recognised **only as the first argument**, so a
prompt may mention either backend by name without being misrouted. The
selector is stripped and everything after it passes through untouched —
this kitten does not translate between the two CLIs, and they differ:
`claude 'hi'` is a prompt, while `hermes -p sophie 'hi'` reads `hi` as a
subcommand and fails. Use `sophie --hermes -z 'hi'` for a Hermes
one-shot.

Every session runs in `~/.sophie` (created on first run). Only the
kitten process changes directory, so your shell is still where you left
it when the session ends. `cmd+t` opens new tabs in the directory your
shell last reported, so a tab opened from a sophie session lands in
your original directory, not `~/.sophie`.

> [!WARNING]
> Invoke it as `kitty +kitten sophie.py …`, never `kitten sophie.py …`.
> The standalone `kitten` launcher scans every argument for a builtin
> kitten name or unique abbreviation and hands the run to that kitten
> instead — `kitten sophie.py -p hi` runs `hints`, and `-p ssh` runs
> `ssh`. The `sophie()` function already does this correctly.

Open a new shell or `source ~/.zshrc` after install/upgrade for the
wrapper and completion to load.

If you use bash, add this line to `~/.bashrc` manually:

```bash
source "$(brew --prefix)/share/kitty-config/shell-init.sh"
```

fish is not supported by the shell-init (different syntax).

## Customization

Add per-machine overrides to your `~/.config/kitty/kitty.conf` *below* the
`BEGIN_KITTY_CONFIG` block:

```conf
# BEGIN_KITTY_CONFIG
include /opt/homebrew/share/kitty-config/base.conf
# END_KITTY_CONFIG

# Your overrides here — last-write-wins
font_size 16.0
map cmd+shift+t toggle_layout stack
```

Custom themes you want curated → add `themes/<Name>.conf` to this repo and
tag a release. Custom kittens → add to `kittens/` and tag. Start each one
with a `name.py — summary` docstring followed by its usage: that is what
`kitten help` shows, and a test fails without it.

## Tests

```bash
uvx pytest tests
```

The pytest suite stubs kitty. `tests/test_setup.py` runs `setup.sh`
against a temporary `HOME`, with `KITTY_CONFIG_SKIP_CASKS=1` and
`KITTY_CONFIG_SKIP_RELOAD=1` so it never calls brew or signals a running
kitty. A few checks need kitty's own Python,
because they exercise kitty internals the kittens rely on (the tab color
and tab bar remote-control calls, keymap loading, docstrings under kitty's `-OO`
interpreter). Run them after upgrading kitty:

```bash
kitty +runpy "import runpy; runpy.run_path('tests/kitty_internals.py', run_name='__main__')"
```

## Releasing

Push a tag matching `<major>.<minor>.<patch>`:

```bash
git tag 0.1.0
git push origin 0.1.0
```

The release workflow creates a GitHub release, generates the Homebrew
formula, and opens a PR on
[`fcrozetta/homebrew-tools`](https://github.com/fcrozetta/homebrew-tools)
bumping `Formula/kitty-config.rb`.
