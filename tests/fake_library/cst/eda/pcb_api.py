"""A board with one chip U1 and one capacitor C3."""
import os
from pathlib import Path
from types import SimpleNamespace as Thing


class Component(Thing):
    def pin(self, name): return next(pin for pin in self.pins if pin.name == name)


class Settings:
    def __init__(self): self.nets, self.ports = [], []
    def select_nets(self, nets, on): self.nets = nets

    def discrete_port(self, pin):
        self.ports.append(Thing(pin=pin.name, reference_nets=[]))
        return self.ports[-1]


class PCB:
    def __init__(self, text):
        self.text, self.simulation_settings, self.length_unit = text, Settings(), Thing(name="mil")
        self.layers = [Thing(name="TOP"), Thing(name="GND_1"), Thing(name="BOTTOM")]
        vcc, gnd = Thing(name="VCC", net_type=Thing(name="Power")), Thing(name="GND", net_type=Thing(name="Ground"))
        self.nets = [vcc, gnd]
        self.components = [Component(name=name, pins=[Thing(name="1", net=vcc), Thing(name="2", net=gnd)]) for name in ("U1", "C3")]

    @staticmethod
    def convert_from(file, cad_type="", ldb_file="", log_file=""):
        assert Path(ldb_file).parent.is_dir() and Path(ldb_file).parent != Path(file).parent
        board = PCB(Path(file).read_text())
        board.folder = os.path.dirname(ldb_file)
        return board

    def component(self, name):
        for part in self.components:
            if part.name == name:
                return part
        raise KeyError(f"no component {name}")


def import_pcb(board, project):
    assert os.path.isdir(board.folder)  # CST may still read its own files
    project.data["imported"] = dict(nets=board.simulation_settings.nets, ports=[vars(port) for port in board.simulation_settings.ports])
    project.save()
