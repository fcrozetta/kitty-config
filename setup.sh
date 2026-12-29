#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
KITTY_DIR="$HOME/.config/kitty"
KITTY_CONF="$KITTY_DIR/kitty.conf"
CURRENT_THEME="$KITTY_DIR/current-theme.conf"
DEFAULT_THEME="Sorcerer"
DEFAULT_THEME_FILE="$SCRIPT_DIR/themes/$DEFAULT_THEME.conf"

CONFIG_BEGIN="# BEGIN_KITTY_CONFIG"
CONFIG_END="# END_KITTY_CONFIG"
THEME_BEGIN="# BEGIN_KITTY_THEME"
THEME_END="# END_KITTY_THEME"
SHELL_BEGIN="# BEGIN_KITTY_CONFIG_SHELL"
SHELL_END="# END_KITTY_CONFIG_SHELL"

echo "==> kitty-config setup"
echo "    pkgshare:   $SCRIPT_DIR"
echo "    user dir:   $KITTY_DIR"

# --- Detect a font already on the system regardless of install method ---
# Translates a cask name like `font-fira-code-nerd-font` into the glob
# `*fira*code*nerd*font*` and looks for any matching file in macOS font
# dirs. Returns success if the font is present (manual install, Font
# Book, brew under a different cask name, etc).
font_already_present() {
  local cask_name="$1"
  case "$cask_name" in
    font-*) ;;
    *) return 1 ;;  # only font-* casks are checked this way
  esac

  local stripped="${cask_name#font-}"
  local pattern="*$(echo "$stripped" | tr '-' '*')*"

  local dir
  for dir in "$HOME/Library/Fonts" "/Library/Fonts"; do
    [ -d "$dir" ] || continue
    if find "$dir" -maxdepth 1 -type f -iname "$pattern" 2>/dev/null | head -n 1 | grep -q .; then
      return 0
    fi
  done
  return 1
}

# --- Install cask deps listed in deps/brew.txt ---
install_casks() {
  local deps_file="$SCRIPT_DIR/deps/brew.txt"
  [ -f "$deps_file" ] || return 0

  if ! command -v brew >/dev/null 2>&1; then
    echo "WARNING: brew not found; skipping cask deps"
    return 0
  fi

  while IFS= read -r pkg || [ -n "$pkg" ]; do
    pkg="$(echo "$pkg" | sed 's/[[:space:]]*#.*$//' | xargs)"
    [ -z "$pkg" ] && continue
    case "$pkg" in
      cask:*)
        local name="${pkg#cask:}"
        if brew list --cask --versions "$name" >/dev/null 2>&1; then
          echo "==> Cask already installed: $name"
        elif font_already_present "$name"; then
          echo "==> Font already on system (non-brew): $name — skipping install"
        else
          echo "==> Installing cask: $name"
          if ! brew install --cask "$name"; then
            echo "WARNING: brew install --cask $name failed."
            echo "         (continuing — install or manage manually if needed)"
          fi
        fi
        ;;
    esac
  done < "$deps_file"
}

if [ "${KITTY_CONFIG_SKIP_CASKS:-}" = 1 ]; then
  echo "==> Skipping cask deps (KITTY_CONFIG_SKIP_CASKS=1)"
else
  install_casks
fi

mkdir -p "$KITTY_DIR/themes"

# --- Sync themes/: per-file symlinks into pkgshare ---
sync_dir() {
  local subdir="$1"
  local src="$SCRIPT_DIR/$subdir"
  local dst="$KITTY_DIR/$subdir"

  # Prune stale symlinks pointing into pkgshare whose targets no longer exist
  if [ -d "$dst" ]; then
    while IFS= read -r -d '' link; do
      target="$(readlink "$link")"
      case "$target" in
        "$SCRIPT_DIR"/*)
          if [ ! -e "$link" ]; then
            echo "    prune stale symlink: ${link#$KITTY_DIR/}"
            rm "$link"
          fi
          ;;
      esac
    done < <(find "$dst" -maxdepth 1 -type l -print0)
  fi

  # Create/refresh symlinks for everything in pkgshare/<subdir>
  if [ -d "$src" ]; then
    for f in "$src"/*; do
      [ -e "$f" ] || continue
      name="$(basename "$f")"
      [ "$name" = ".gitkeep" ] && continue
      ln -sfn "$f" "$dst/$name"
    done
  fi
}

# --- Sync kittens: kitty's `kitten <name>` only resolves *.py in the
#     config dir root, not subfolders. Repo keeps them under kittens/
#     for organization; setup symlinks each *.py to ~/.config/kitty/<name>.py.
sync_kittens() {
  local src="$SCRIPT_DIR/kittens"
  [ -d "$src" ] || return 0

  # Prune stale top-level *.py symlinks pointing into pkgshare/kittens
  while IFS= read -r -d '' link; do
    local target
    target="$(readlink "$link")"
    case "$target" in
      "$src"/*)
        if [ ! -e "$link" ]; then
          echo "    prune stale kitten symlink: ${link#$KITTY_DIR/}"
          rm "$link"
        fi
        ;;
    esac
  done < <(find "$KITTY_DIR" -maxdepth 1 -type l -name "*.py" -print0 2>/dev/null)

  # Symlink each kitten *.py to the top-level config dir
  for f in "$src"/*.py; do
    [ -e "$f" ] || continue
    local name dst
    name="$(basename "$f")"
    dst="$KITTY_DIR/$name"
    if [ -L "$dst" ] || [ ! -e "$dst" ]; then
      ln -sfn "$f" "$dst"
    else
      echo "WARNING: $dst exists as a real file; skipping kitten symlink"
    fi
  done

  # Legacy cleanup: remove old kittens/ subdir symlinks from <= 0.0.5
  if [ -d "$KITTY_DIR/kittens" ]; then
    while IFS= read -r -d '' link; do
      local target
      target="$(readlink "$link")"
      case "$target" in
        "$SCRIPT_DIR"/kittens/*) rm "$link" ;;
      esac
    done < <(find "$KITTY_DIR/kittens" -maxdepth 1 -type l -print0 2>/dev/null)
    # Remove the dir if it's now empty
    rmdir "$KITTY_DIR/kittens" 2>/dev/null || true
  fi
}

echo "==> Syncing themes/"
sync_dir themes

echo "==> Syncing kittens"
sync_kittens

# --- Manage BEGIN_KITTY_CONFIG block in kitty.conf ---
manage_kitty_config_block() {
  local block_content="${CONFIG_BEGIN}
include ${SCRIPT_DIR}/base.conf
${CONFIG_END}"

  if [ ! -f "$KITTY_CONF" ]; then
    echo "==> Creating kitty.conf with kitty-config block"
    printf '%s\n' "$block_content" > "$KITTY_CONF"
    return
  fi

  if grep -qF "$CONFIG_BEGIN" "$KITTY_CONF"; then
    echo "==> Refreshing kitty-config block in kitty.conf"
    # Replace lines from CONFIG_BEGIN through CONFIG_END with new block.
    # Pass block_content via env (BSD awk's -v rejects literal newlines).
    BLOCK_CONTENT="$block_content" \
      awk -v begin="$CONFIG_BEGIN" -v end="$CONFIG_END" '
      $0 == begin { in_block = 1; print ENVIRON["BLOCK_CONTENT"]; next }
      in_block && $0 == end { in_block = 0; next }
      !in_block { print }
    ' "$KITTY_CONF" > "$KITTY_CONF.tmp" && mv "$KITTY_CONF.tmp" "$KITTY_CONF"
  else
    echo "==> Prepending kitty-config block to kitty.conf"
    printf '%s\n\n' "$block_content" | cat - "$KITTY_CONF" > "$KITTY_CONF.tmp"
    mv "$KITTY_CONF.tmp" "$KITTY_CONF"
  fi
}

manage_kitty_config_block

# --- Theme: current-theme.conf follows the theme this repo ships as default ---
# The file holds a single include, so a theme change in this repo reaches
# every machine on the next upgrade: a file setup wrote for an earlier
# default (Japanesque, up to 0.0.18) is pointed at the current one.
# `kitten themes` replaces the file to pick another theme on one machine;
# setup leaves such a file alone, a copy of Japanesque included. A full copy
# of the default theme (kitty-config-uninstall leaves one behind) is switched
# back to the include.
THEME_MARKER="# Managed by kitty-config:"
THEME_INCLUDE="$THEME_MARKER follows the $DEFAULT_THEME theme it ships.
# To use another theme on this machine, run \`kitten themes\`: it replaces
# this file, and kitty-config-setup then leaves it alone.
include themes/$DEFAULT_THEME.conf"

theme_settings() {  # setting lines only: comments and blank lines dropped, sorted
  grep -v -E '^[[:space:]]*(#|$)' "$1" | sort || true
}

# Prints the theme a setup-written current-theme.conf includes; prints
# nothing for any other file (a theme copy, or an include written by hand).
managed_theme_name() {
  local first="" settings
  IFS= read -r first < "$1" || true
  case "$first" in
    "$THEME_MARKER"*) ;;
    *) return 0 ;;
  esac
  settings="$(theme_settings "$1")"
  case "$settings" in
    *$'\n'*|*/*/*) ;;  # more than one setting, or a path below themes/
    "include themes/"*.conf)
      settings="${settings#include themes/}"
      printf '%s\n' "${settings%.conf}"
      ;;
  esac
}

manage_current_theme() {
  local managed=""
  if [ -e "$CURRENT_THEME" ]; then
    managed="$(managed_theme_name "$CURRENT_THEME")"
  fi

  if [ ! -e "$CURRENT_THEME" ]; then
    echo "==> Creating current-theme.conf (includes themes/$DEFAULT_THEME.conf)"
    printf '%s\n' "$THEME_INCLUDE" > "$CURRENT_THEME"
    add_theme_block
  elif [ "$managed" = "$DEFAULT_THEME" ]; then
    echo "==> current-theme.conf already follows themes/$DEFAULT_THEME.conf"
  elif [ -n "$managed" ]; then
    echo "==> current-theme.conf follows the earlier default, $managed; switching it to themes/$DEFAULT_THEME.conf"
    printf '%s\n' "$THEME_INCLUDE" > "$CURRENT_THEME"
    relabel_theme_block "$managed"
  elif [ "$(theme_settings "$CURRENT_THEME")" = "$(theme_settings "$DEFAULT_THEME_FILE")" ]; then
    echo "==> current-theme.conf is a copy of $DEFAULT_THEME; switching it to an include"
    printf '%s\n' "$THEME_INCLUDE" > "$CURRENT_THEME"
  else
    echo "==> current-theme.conf holds another theme; leaving alone"
  fi
}

# First install only, as before: a block the user removed stays removed.
add_theme_block() {
  if ! grep -qF "$THEME_BEGIN" "$KITTY_CONF"; then
    echo "==> Adding kitty-theme block to kitty.conf"
    {
      echo
      echo "$THEME_BEGIN"
      echo "# $DEFAULT_THEME"
      echo "include current-theme.conf"
      echo "$THEME_END"
    } >> "$KITTY_CONF"
  fi
}

# The theme block carries the theme's name as a comment. When the include
# moves to a new default, a label still naming the old one is renamed too.
relabel_theme_block() {
  local old="# $1"
  [ -f "$KITTY_CONF" ] || return 0
  grep -qxF "$old" "$KITTY_CONF" || return 0
  awk -v begin="$THEME_BEGIN" -v end="$THEME_END" -v old="$old" -v new="# $DEFAULT_THEME" '
    $0 == begin { in_block = 1 }
    $0 == end { in_block = 0 }
    in_block && $0 == old { print new; next }
    { print }
  ' "$KITTY_CONF" > "$KITTY_CONF.tmp" && mv "$KITTY_CONF.tmp" "$KITTY_CONF"
}

manage_current_theme

# --- Manage BEGIN_KITTY_CONFIG_SHELL block in ~/.zshrc ---
manage_zshrc_block() {
  local zshrc="$HOME/.zshrc"
  local block_content="${SHELL_BEGIN}
source \"\$(brew --prefix)/share/kitty-config/shell-init.sh\"
${SHELL_END}"

  if [ ! -f "$zshrc" ]; then
    echo "==> ~/.zshrc not found; skipping shell-init wiring"
    echo "    If you use zsh, create ~/.zshrc and re-run kitty-config-setup."
    echo "    bash users: add this line to ~/.bashrc manually:"
    echo "      source \"\$(brew --prefix)/share/kitty-config/shell-init.sh\""
    return 0
  fi

  if grep -qF "$SHELL_BEGIN" "$zshrc"; then
    echo "==> Refreshing kitty-config shell block in ~/.zshrc"
    BLOCK_CONTENT="$block_content" \
      awk -v begin="$SHELL_BEGIN" -v end="$SHELL_END" '
      $0 == begin { in_block = 1; print ENVIRON["BLOCK_CONTENT"]; next }
      in_block && $0 == end { in_block = 0; next }
      !in_block { print }
    ' "$zshrc" > "$zshrc.tmp" && mv "$zshrc.tmp" "$zshrc"
  else
    echo "==> Appending kitty-config shell block to ~/.zshrc"
    {
      printf '\n%s\n' "$block_content"
    } >> "$zshrc"
  fi
}

manage_zshrc_block

# --- Reload running kitty instances (best effort) ---
if [ "${KITTY_CONFIG_SKIP_RELOAD:-}" = 1 ]; then
  echo "==> Skipping kitty reload (KITTY_CONFIG_SKIP_RELOAD=1)"
elif pgrep -x kitty >/dev/null 2>&1; then
  echo "==> Reloading running kitty instances"
  pkill -SIGUSR1 -x kitty 2>/dev/null || true
fi

echo "==> Done"
echo
echo "If you just installed kitty-config, open a new shell (or "
echo "'source ~/.zshrc') so the kitten wrapper and completion load."
