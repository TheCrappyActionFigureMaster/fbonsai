"""Scene: the result of a layout pass, a sparse grid of styled cells."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# style roles (match curses color-pair numbers, see theme.py)
LEAF_DARK = 1
WOOD_DARK = 2
LEAF_BRIGHT = 3
WOOD_BRIGHT = 4
TEXT = 5
ERROR = 6
# style flags
BOLD = 0x100
REVERSE = 0x200
DIM = 0x400
ROLE_MASK = 0xFF

# node ids (non-negative ids are branch indices)
FILES = -2
POT = -3
TRUNK = -4
DECOR = -5
FILE_BASE = 1_000_000  # sapling mode: file j has node id FILE_BASE + j

CONT = "\0"  # second column of a wide char


@dataclass
class Scene:
    W: int
    H: int
    cells: Dict[Tuple[int, int], Tuple[str, int, int]] = field(default_factory=dict)
    order: List[int] = field(default_factory=list)  # selectable nodes, bottom -> top
    anim: List[Tuple[int, int]] = field(default_factory=list)  # growth order of cell keys
    mode: str = "normal"
    cam: int = 0
    cam_max: int = 0
    tree_w: int = 0
    panel: bool = False
    collisions: List[Tuple[int, int, int, int]] = field(default_factory=list)
    # vertical band (top/bottom screen row) for each node, used for [ ] navigation
    band: Dict[int, Tuple[int, int]] = field(default_factory=dict)
    side: Dict[int, int] = field(default_factory=dict)
    message: Optional[str] = None

    def hit(self, node: int) -> bool:
        return any(n == node for (_c, _s, n) in self.cells.values())

    def rows(self) -> List[str]:
        """Plain text rendering (used by tests and --print)."""
        out = []
        for y in range(self.H):
            line = []
            for x in range(self.W):
                c = self.cells.get((y, x))
                if c is None:
                    line.append(" ")
                elif c[0] == CONT:
                    continue
                else:
                    line.append(c[0])
            out.append("".join(line).rstrip())
        return out
