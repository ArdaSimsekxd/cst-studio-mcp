"""A stand-in for CST's COM objects. It knows only the methods that the server may use."""
import re
import time
from pathlib import Path


class Curve:
    def __init__(self, x, y):
        self.data = dict(x=x, yre=y, yim=[0.0] * len(x))

    def GetResultObjectType(self): return "1DC"
    def GetXLabel(self): return "Frequency / GHz"
    def GetYLabel(self): return ""
    def GetArray(self, name): return tuple(self.data[name])


class Tree:
    items = {"1D Results": ["1D Results\\S-Parameters"], "1D Results\\S-Parameters": ["1D Results\\S-Parameters\\S1,1"],
             "1D Results\\S-Parameters\\S1,1": []}

    def __init__(self, project): self.project = project

    def DoesTreeItemExist(self, item): return self.project.solved > 0 and item in self.items
    def GetFirstChildName(self, item): return next(iter(self.items[item]), "")

    def GetNextItemName(self, item):
        siblings = next(c for c in self.items.values() if item in c)
        return next(iter(siblings[siblings.index(item) + 1:]), "")

    def GetResultIDsFromTreeItem(self, item):
        return ("3D:RunID:0", "3D:RunID:1") if item.endswith("S1,1") else ()

    def GetResultFromTreeItem(self, item, run):
        # Resonance at 70 / L, -20 dB deep
        f0 = 70 / float(self.project.parameters.get("L", "28"))
        x = [2 + i / 1000 for i in range(1001)]
        return Curve(x, [min(1.0, 0.1 + 10 * abs(f - f0)) for f in x])


class Solids:
    def __init__(self, project): self.project = project
    def DoesExist(self, name): return name in self.project.solids
    def GetNumberOfShapes(self): return len(self.project.solids)
    def GetNameOfShapeFromIndex(self, i): return list(self.project.solids)[i]
    def GetMaterialNameForShape(self, name): return self.project.solids[name]


class Materials:
    def __init__(self, project): self.project = project
    def Exists(self, name): return name in self.project.materials
    def GetNumberOfMaterials(self): return len(self.project.materials)
    def GetNameOfMaterialFromIndex(self, i): return self.project.materials[i]


class Plot:
    def RestoreView(self, view): pass
    def ZoomToStructure(self): pass
    def Update(self): pass
    def StoreImage(self, path, width, height): Path(path).write_bytes(b"\x89PNG fake")


class Farfield:
    def Plottype(self, kind): pass
    def SetPlotMode(self, mode): pass
    def SetScaleLinear(self, flag): pass
    def Plot(self): pass
    def Getmax(self): return 6.5
    def GetRadiationEfficiency(self): return 0.8
    def GetTotalEfficiency(self): return 0.7


class Writer:
    suffix = ""
    def Reset(self): pass
    def FileName(self, path): self.path = path + self.suffix
    def Execute(self): Path(self.path).write_text("data")
    Write = Execute


class Touchstone(Writer):
    suffix = ".s1p"
    def Impedance(self, value): pass
    def Renormalize(self, flag): pass
    def FrequencyRange(self, kind): pass
    def SetNSamples(self, count): pass


class Mesh:
    def Update(self): pass
    def GetNumberOfMeshCells(self): return 12345


class Project:
    def __init__(self):
        self.parameters, self.solids, self.materials, self.steps = {}, {}, [], []
        self.solved, self.solve_seconds, self.solve_result, self.accept = 0, 0, True, True
        self.selected = None

    def GetNumberOfParameters(self): return len(self.parameters)
    def GetParameterName(self, i): return list(self.parameters)[i]
    def GetParameterSValue(self, i): return list(self.parameters.values())[i]
    def GetParameterNValue(self, i): return 1.0
    def DoesParameterExist(self, name): return name in self.parameters
    def DoesProjectDependOnParameter(self, name): return any(name in macro for _, macro in self.steps)
    def RestoreParameterExpression(self, name): return self.parameters[name]
    def StoreParameter(self, name, value): self.parameters[name] = value
    def SetParameterDescription(self, name, note): pass
    def DeleteParameter(self, name): del self.parameters[name]
    def Rebuild(self): return True

    def AddToHistory(self, caption, macro):
        if not self.accept:
            return False
        self.steps.append((caption, macro))
        found = dict(re.findall(r'\.(\w+) "([^"]*)"', macro))
        if "Component" in found and ".Create" in macro:
            self.solids[f"{found['Component']}:{found['Name']}"] = found["Material"]
        elif macro.startswith("With Material"):
            self.materials.append(found["Name"])
        elif macro.startswith("Solid.Delete"):
            del self.solids[macro.split('"')[1]]
        return True

    def RunSolver(self):
        time.sleep(self.solve_seconds)
        self.solved += bool(self.solve_result)
        return self.solve_result

    def SelectTreeItem(self, item):
        self.selected = item
        return item != "nothing"

    def Save(self): pass
    def SaveAs(self, path, results): Path(path).write_text("project")
    def Resulttree(self): return Tree(self)
    def Solid(self): return Solids(self)
    def Material(self): return Materials(self)
    def Plot(self): return Plot()
    def FarfieldPlot(self): return Farfield()
    def ASCIIExport(self): return Writer()
    def TOUCHSTONE(self): return Touchstone()
    def Mesh(self): return Mesh()


class App:
    def __init__(self): self.project, self.quiet = Project(), []
    def NewMWS(self): return self.project
    def OpenFile(self, path): self.opened = path
    def Active3D(self): return self.project
    def SetQuietMode(self, on): self.quiet.append(on)
