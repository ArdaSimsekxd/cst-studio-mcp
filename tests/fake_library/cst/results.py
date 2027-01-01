import json
from pathlib import Path
from types import SimpleNamespace as Thing

ITEM = "Blocks\\PCBSSCHEM1\\Impedances\\Z1,1"


class ProjectFile:
    def __init__(self, path, allow_interactive=False): self.solved = "solved" in json.loads(Path(path).read_text())
    def get_schematic(self): return self
    def get_tree_items(self): return [ITEM] if self.solved else []

    def get_result_item(self, item):
        assert item == ITEM
        return Thing(title="Z1,1", xlabel="Frequency / GHz", ylabel="Ohm", get_xdata=lambda: [1, 2, 3], get_ydata=lambda: [1 + 1j, 2, 3j])
