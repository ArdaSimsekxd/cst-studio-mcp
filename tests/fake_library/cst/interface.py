"""A stand-in for CST's Python library. A project is a JSON file, and open.txt next to the library names an open one."""
import contextlib
import json
import os
import time
from pathlib import Path

OPEN = Path(__file__).parent.parent / "open.txt"


class Board3D:
    """The PCB Studio part of a project."""
    def __init__(self, data): self.data = data
    def set_pcb(self, board):
        if board.text == "broken":
            raise RuntimeError("bad board")
        self.data["layout"], self.data["bom"] = board.text, {part.name: None for part in board.components}

    def get_pcb(self):
        from cst.eda.pcb_api import PCB
        return PCB(self.data["layout"])

    def get_bom(self): return dict(self.data["bom"])
    def set_bom(self, parts): self.data["bom"].update(parts)
    def get_mounted_components(self): return {name: self.data.get("mounted", {}).get(name, True) for name in self.data["bom"]}
    def set_mounted_components(self, mounted): self.data.setdefault("mounted", {}).update(mounted)
    def get_active_solver(self): return "pi"
    def check_layer_stackup(self): return [] if self.data.get("fixed") else ["Layer BOTTOM has no thickness"]

    def fix_layer_stackup(self):
        self.data["fixed"] = True
        return []

    def get_part_library(self):
        from cst.eda.part_library import PartLibrary
        return PartLibrary(self.data.setdefault("library", {}))

    def set_part_library(self, library): self.data["library"] = library.parts

    def get_pi_solver_settings(self):
        from cst.eda.pcbs.pi_solver_settings import PISolverSettings
        return PISolverSettings()

    def set_pi_solver_settings(self, settings):
        self.data["pi"] = dict(ports=[vars(port) for port in settings.ports], fmax=[settings.fmax.value, settings.fmax.ext],
                               layers=settings.voltage_reference_layers)

    def run_solver(self, name):
        if name == "3dfefd":
            time.sleep(30)
        if "pi" not in self.data:
            raise RuntimeError("No ports are defined")
        self.data["solved"] = name

    def run_bck(self): return 3
    def export_bck_results_as_xls(self, path): Path(path).write_text("report")


class Project:
    def __init__(self, path=None, data=None):
        self.path, self.data = path, {} if data is None else data
        self.pcbs = Board3D(self.data) if data is not None and "microwave" not in data else None

    def save(self, path=""):
        self.path = path or self.path
        Path(self.path).write_text(json.dumps(self.data))


class DesignEnvironment:
    @classmethod
    def new(cls): return cls()
    @classmethod
    def connect(cls, pid): return cls()
    def list_open_projects(self): return [OPEN.read_text()]
    def get_open_project(self, path): return Project(path, json.loads(Path(path).read_text()))
    open_project = get_open_project
    def new_pcbs(self): return Project(data={})
    def close(self): (OPEN.parent / "closed.txt").touch()

    @contextlib.contextmanager
    def quiet_mode_enabled(self):
        yield


def running_design_environments():
    print("noise that CST prints")
    return [os.getpid()] if OPEN.exists() else []
