"""Create a deterministic demo/test directory tree.

    python tests/fixtures/mktree.py /tmp/fbonsai-demo
"""

import os
import sys


def mktree(root: str) -> str:
    home = os.path.join(root, "home")
    dirs = {
        "Documents": ["report.pdf", "履歷表.docx", "notes.md", "budget-2026.xlsx", "letter.txt"],
        "Downloads": [f"file{i:02d}.zip" for i in range(12)] + ["photo.jpg", "setup.sh", "movie.mkv"],
        "Music": ["song.flac", "playlist.m3u"],
        "Pictures": [],
        "projects/fbonsai": ["README.md", "Makefile"],
        "projects/dotfiles": [".zshrc"],
        "projects/blog": ["index.html"],
        "專案筆記": ["會議紀錄.md", "待辦事項.txt", "架構圖.png"],
        ".config/nvim": ["init.lua"],
        ".config/git": ["config"],
        "a_really_long_directory_name_that_will_not_fit": ["x.txt"],
        "한국어 폴더": ["메모.txt"],
    }
    for d, files in dirs.items():
        p = os.path.join(home, d)
        os.makedirs(p, exist_ok=True)
        for f in files:
            with open(os.path.join(p, f), "w") as fh:
                fh.write(f"{f}\nhello from fbonsai\n")
    for f in [".bashrc", "notes.md", "todo.txt", "報告草稿.txt"]:
        with open(os.path.join(home, f), "w") as fh:
            fh.write("# " + f + "\n" + "\n".join(f"line {i}" for i in range(1, 40)) + "\n")
    run = os.path.join(home, "run.sh")
    with open(run, "w") as fh:
        fh.write("#!/bin/sh\necho grow\n")
    os.chmod(run, 0o755)
    link = os.path.join(home, "proj-link")
    if not os.path.lexists(link):
        os.symlink("projects", link)
    broken = os.path.join(home, "broken-link")
    if not os.path.lexists(broken):
        os.symlink("does-not-exist", broken)
    locked = os.path.join(home, "locked")
    os.makedirs(locked, exist_ok=True)
    os.chmod(locked, 0o000)
    return home


if __name__ == "__main__":
    print(mktree(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fbonsai-demo"))
