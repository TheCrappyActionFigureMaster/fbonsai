"""Shell integration: `fbonsai --shell-init bash|zsh|fish` prints a cd-on-quit function."""

import re

POSIX = r'''{fn}() {{
  local tmp cwd
  tmp="$(mktemp -t fbonsai-cwd.XXXXXX)" || return
  command fbonsai --cwd-file="$tmp" "$@"
  if cwd="$(command cat -- "$tmp")" && [ -n "$cwd" ] && [ "$cwd" != "$PWD" ] && [ -d "$cwd" ]; then
    builtin cd -- "$cwd"
  fi
  rm -f -- "$tmp"
}}
'''

FISH = r'''function {fn}
    set -l tmp (mktemp -t fbonsai-cwd.XXXXXX)
    command fbonsai --cwd-file="$tmp" $argv
    if set -l cwd (command cat -- "$tmp"); and test -n "$cwd"; and test "$cwd" != "$PWD"; and test -d "$cwd"
        builtin cd -- "$cwd"
    end
    rm -f -- "$tmp"
end
'''


def shell_init(shell: str, fn: str = "fb") -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", fn):
        raise ValueError(f"invalid function name: {fn!r}")
    if shell in ("bash", "zsh", "sh"):
        return POSIX.format(fn=fn)
    if shell == "fish":
        return FISH.format(fn=fn)
    raise ValueError(f"unsupported shell: {shell!r} (use bash, zsh or fish)")
