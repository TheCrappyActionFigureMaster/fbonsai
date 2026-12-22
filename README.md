# fbonsai 🌳

A terminal file explorer that grows your directories as an ASCII bonsai.

![fbonsai demo](demo/fbonsai.gif)

The pot is the directory you are in, every branch is a subdirectory, and the crown at the top
holds the files. Climb up a branch to enter it, climb down to go back. The leaves sway slowly
in the wind.

![fbonsai screenshot](demo/screenshot.png)

## Install

Linux, Python 3.8+, no dependencies.

```sh
git clone https://github.com/TheCrappyActionFigureMaster/fbonsai.git
cd fbonsai
pip install --user .
fbonsai ~
```

Or run it without installing: `PYTHONPATH=src python3 -m fbonsai ~`

To land in the last directory when you quit, add this to `~/.bashrc` or `~/.zshrc`
and use `fb` (`q` quits and cd's there, `Q` just quits):

```sh
eval "$(fbonsai --shell-init bash)"   # or zsh; fish: fbonsai --shell-init fish | source
```

## Keys

| key | action |
|---|---|
| `k` `j` / `↑` `↓` | climb to the branch above / below (the top is the files) |
| `l` / `Enter` | climb into the branch, or open the file list |
| `h` / `Backspace` | climb back down to the parent |
| `/` | filter |
| `.` | show hidden files |
| `B` | grow a different-looking tree |
| `w` | wind on / off |
| `?` | all keys |
| `q` / `Q` | quit and cd / quit |

`fbonsai --print DIR` prints the bonsai to stdout, like `tree`.

## Credits

Inspired by [cbonsai](https://gitlab.com/jallbrit/cbonsai).

MIT License.
