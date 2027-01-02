"""A stand-in for CST's COM objects. It knows only the methods that the server may use."""
import re
import time
from pathlib import Path

import pywintypes


class Curve:
    def __init__(self, x, y):
        self.data = dict(x=x, y=y, yre=y, yim=[0.0] * len(x))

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
    def ExportImage(self, path, width, height): Path(path).write_bytes(b"\x89PNG fake")


class Farfield:
    def __init__(self): self.settings, self.points = {}, []
    def Reset(self): self.__init__()
    def Vary(self, angle): self.settings["vary"] = angle
    def Phi(self, angle): self.settings["phi"] = angle
    def Theta(self, angle): self.settings["theta"] = angle
    def Step(self, angle): pass
    def SetMainLobeThreshold(self, value): pass
    def GetMainLobeDirection(self): return 0.0
    def GetAngularWidthXdB(self): return 80.0
    def GetSideLobeSuppression(self): return -12.0
    def GetSideLobeLevel(self): return -5.5
    def GetTotalRCS(self): return 0.01
    def AddListEvaluationPoint(self, theta, phi, radius, system, kind, frequency): self.points.append((theta, phi))
    def CalculateList(self, name): assert name == ""
    def GetList(self, component): return tuple(6.5 - theta / 10 for theta, _ in self.points)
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
    def __init__(self, project): self.project = project

    def Update(self):  # like CST, this deletes the results
        self.project.cells, self.project.solved = 12345, 0

    def GetNumberOfMeshCells(self): return self.project.cells


class Names:
    """Components."""
    def __init__(self, names): self.names = names
    def DoesExist(self, name): return name in self.names


class Curves:
    def __init__(self, names): self.names = names

    def StartCurveNameIteration(self, kind):
        self.rest = iter(self.names)
        return len(self.names)

    def GetNextCurveName(self): return next(self.rest, "")


class Ports:
    """Reads the numbers back from the model history."""
    def __init__(self, project): self.project = project

    def StartPortNumberIteration(self):
        found = re.findall(r'\.PortNumber "(\d+)"', "\n".join(macro for _, macro in self.project.steps))
        self.rest = iter(found)
        return len(found)

    def GetNextPortNumber(self): return next(self.rest)


class Pick:
    def GetFaceIdFromPoint(self, solid, x, y, z): return 0 if z == 9 else 3  # tests use z = 9 for a point beside the solid


class Eigenmodes:
    def GetNumberOfModesCalculated(self): return 2
    def GetModeFrequencyInHz(self, n): return n * 1e9
    def GetModeQFactor(self, n): return 1000.0


def give(variables, *values):
    for variable, value in zip(variables, values, strict=True):
        variable.value = value


class AlongCurve:
    def GetField1D(self, curve, component, part):
        scale = {("tangential", "real"): 10.0, ("tangential", "magnitude"): 2.0, ("abs", "magnitude"): 1.0}[component, part]
        return Curve([0.0, 1.0, 2.0], [5 * scale, 6 * scale, 7 * scale])

    def CalculateIntegral(self, curve, component, part, *found): give(found, 12.0, 0.0 if part == "magnitude" else -3.0)


class OnFace:
    def EvaluateOnSurface(self, on): self.on_surface = on
    def GetValue(self, key): return {"max": 9.0, "max x": 1.0, "max y": 2.0, "max z": 3.0,
                                   "min": 1.0, "min x": 4.0, "min y": 5.0, "min z": 6.0}[key]

    def CalculateIntegral(self, face, component, part, *found):
        give(found, 100.0 if self.on_surface else 50.0, 0.0, 4.0)
        return face == "wall"


class Optimizer:
    """Records its settings. Start moves every parameter to the middle of its range."""
    def __init__(self, project): self.project, self.calls, self.ranges = project, [], {}

    def __getattr__(self, method):
        if not method.startswith(("Set", "Init", "Reset", "Delete", "StartActiveSolver")):
            raise AttributeError(method)
        return lambda *args: self.calls.append((method, *args))

    def SelectParameter(self, name, use): self.ranges[name] = []
    def SetParameterMin(self, value): self.ranges[list(self.ranges)[-1]].append(value)
    SetParameterMax = SetParameterMin

    def AddGoal(self, kind):
        self.calls.append(("AddGoal", kind))
        return 7

    def SelectGoal(self, goal, use): assert goal == 7

    def Start(self):
        for name, limits in self.ranges.items():
            self.project.parameters[name] = str(sum(limits) / 2)


class Item:
    """An object of the schematic: collects its settings until Create."""
    kind = ""

    def __init__(self, sheet): self.sheet, self.settings = sheet, {}
    def Reset(self): self.settings = {}
    def Name(self, name): self.settings["name"] = name
    def Type(self, kind): self.settings["type"] = kind
    def Position(self, x, y): self.settings["position"] = (x, y)
    def DoesExist(self): return self.settings.get("name") in getattr(self.sheet, self.kind)
    def Create(self): getattr(self.sheet, self.kind)[self.settings["name"]] = self.settings

    def start(self):
        self.rest = iter(getattr(self.sheet, self.kind))
        return len(getattr(self.sheet, self.kind))

    def following(self): return next(self.rest, "")


class Block(Item):
    kind = "blocks"
    StartBlockNameIteration, GetNextBlockName = Item.start, Item.following
    def current(self): return self.sheet.blocks.get(self.settings["name"], self.settings)
    def SetDoubleProperty(self, name, value): self.current().setdefault("properties", {})[name] = value
    def SetFile(self, path): self.settings["file"] = path
    def Rotate(self, angle): self.settings["angle"] = angle
    def Delete(self): del self.sheet.blocks[self.settings["name"]]
    def GetTypeName(self): return self.current()["type"]
    def GetNumberOfPorts(self): return 2
    def GetPortName(self, i): return str(i + 1)
    def StartPropertyIteration(self): self.properties = iter(self.current().get("properties", {}).items())

    def GetNextProperty(self, name, kind, value):
        name.value, value.value = next(self.properties, ("", ""))


class Port(Item):
    kind = "ports"
    StartPortNameIteration, GetNextPortName = Item.start, Item.following
    def Number(self, number): self.settings["name"] = str(number)
    def SetImpedanceType(self, kind): assert kind == 1
    def SetImpedance(self, value): self.sheet.ports[self.settings["name"]]["impedance"] = value


class Task(Item):
    kind = "tasks"
    StartTaskNameIteration, GetNextTaskName = Item.start, Item.following
    def SetProperty(self, name, value): self.settings[name] = value
    def SetSweepData(self, low, high, samples): self.settings["samples"] = samples


class Link:
    def __init__(self, sheet): self.sheet = sheet
    def Reset(self): self.ends = {}
    def SetSourcePortFromBlockPort(self, block, port, reference): self.ends["source"] = (block, port)
    def SetTargetPortFromBlockPort(self, block, port, reference): self.ends["target"] = (block, port)
    def SetSourcePortFromExternalPort(self, port, reference): self.ends["source"] = port
    def SetTargetPortFromExternalPort(self, port, reference): self.ends["target"] = port
    def Create(self): self.sheet.links.append((self.ends["source"], self.ends["target"]))


class Schematic:
    def __init__(self): self.blocks, self.ports, self.tasks, self.links, self.runs = {}, {}, {}, [], 0
    def Block(self): return Block(self)
    def ExternalPort(self): return Port(self)
    def SimulationTask(self): return Task(self)
    def Link(self): return Link(self)
    def UpdateResults(self): self.runs += 1

    def TouchstoneExport(self, item, path, impedance):
        if self.runs:
            Path(path + ".s1p").write_text("# GHz S MA R 50\n2.4 0.1 0\n")
        return self.runs > 0 and item.split("\\")[1] in self.tasks


class Cables:
    """Cable Studio. The fake reads the definitions back from the model history."""
    commands = {"NodeDefine": "nodes", "SegmentDefine": "segments", "CableBundleDefine": "bundles", "MaterialDefine": "materials",
                "SingleWireDefine": "single", "TwistedCableDefine": "twisted", "RibbonCableDefine": "ribbon", "CoaxialCableDefine": "coax"}
    queries = {"QueryNodes": "nodes", "QuerySegments": "segments", "QueryCableBundles": "bundles", "QuerySignals": "signals",
               "QueryMaterials": "materials", "QuerySingleWires": "single", "QueryTwistedCables": "twisted",
               "QueryRibbonCables": "ribbon", "QueryCoaxialCables": "coax", "QueryCableGroups": "groups"}

    def __init__(self, project): self.project, self.arguments, self.done = project, {}, []
    def Reset(self): self.arguments = {}
    def AddStringArgument(self, key, value): self.arguments[key] = value

    def found(self, query):
        made = []
        for _, macro in self.project.steps:
            for part in macro.split("End With"):
                command = re.search(r'\.Execute "(\w+)"', part)
                if command and self.commands.get(command[1]) == self.queries[query]:
                    made.append(re.search(r'\.(?:Add)?OutputName "\w+", "Name", "([^"]+)"', part)[1])
        return made

    def GetBool(self, query): return self.arguments["name"] in self.found(query)
    def GetLong(self, query): return len(self.found(query))
    def GetStringArray(self, query): return tuple(self.found(query))
    def GetDoubleArray(self, query): return (1.0, 2.0, 3.0)
    def GetDouble(self, query): return 100.0

    def Execute(self, command):
        self.done.append((command, self.arguments))
        if command == "TLStartExport":
            Path(self.done[-2][1]["ExportFile"]).write_text(".SUBCKT")
        if command == "CalculateImpedance":
            Path(self.arguments["OutputFolder"], "modes.csv").write_text("1")


class Losses:
    """Calculates the losses of a solved project."""
    def __init__(self, project): self.project = project
    def ResetGlobalSurfaceLossSettings(self): pass
    def SurfaceLossDefaultConductivity(self, value): pass
    def CreateAllThermalDistributions(self): self.count = 2 * self.project.solved
    def GetNumberOfCreatedThermalDistributions(self): return self.count


class WakePostprocessor:
    def __init__(self): self.calls = []
    def __getattr__(self, method):
        if method not in ("Reset", "ResultName", "ParticleBeam", "UseFFT", "Fmin", "Fmax", "FrequencySteps", "Filter", "FilterParameter", "Calculate"):
            raise AttributeError(method)
        return lambda *args: self.calls.append((method, *args))


class Project:
    def __init__(self):
        self.cables, self.wake = Cables(self), WakePostprocessor()
        self.components, self.curves, self.install_path, self.optimizer = [], [], "", Optimizer(self)
        self.parameters, self.solids, self.materials, self.steps = {}, {}, [], []
        self.cells = 0
        self.solved, self.solve_seconds, self.solve_result, self.accept = 0, 0, True, True
        self.selected = None
        self.problem, self.solver, self.not_licensed = "High Frequency", "HF Time Domain", []

    def choose(self, command, name):
        """Like CST: each problem type has its own solvers, and a solver of another one is ignored without a word."""
        first = {"High Frequency": "HF Time Domain", "Low Frequency": "LF EStatic", "Thermal": "Thermal Steady State",
                 "Mechanics": "Mechanics", "Tracking Solver": "PT Tracking", "PIC Solver": "PT PIC", "Wakefield Solver": "PT Wakefields"}
        if command == "ChangeProblemType":
            if name in self.not_licensed:
                raise pywintypes.com_error(-2147352567, "Exception occurred.", (0, "", "This problem type is not supported.", None, 0, 0), None)
            self.problem, self.solver = name, first[name]
        elif name.split()[0] == first[self.problem].split()[0] and name not in self.not_licensed:
            self.solver = name

    def ChangeProblemType(self, name): self.choose("ChangeProblemType", name)
    def GetSolverType(self): return self.solver
    def ThermalSourceParameter(self): return Losses(self)

    def GetNumberOfParameters(self): return len(self.parameters)
    def GetParameterName(self, i): return list(self.parameters)[i]
    def GetParameterSValue(self, i): return list(self.parameters.values())[i]
    def GetParameterNValue(self, i):
        try:
            return float(self.GetParameterSValue(i))
        except ValueError:
            return 1.0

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
        for command, name in re.findall(r'^(Change\w+) "([^"]*)"', macro, re.M):
            self.choose(command, name)
        found = dict(re.findall(r'\.(\w+) "([^"]*)"', macro))
        if macro.startswith("Component.New"):
            self.components.append(found["New"])
        elif macro.startswith("Curve.NewCurve"):
            self.curves.append(found["NewCurve"])
        elif macro.startswith("Curve.DeleteCurve"):
            self.curves.remove(found["DeleteCurve"])
        elif "Component" in found and ".Create" in macro:
            assert found["Component"] in self.components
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

    def GetFieldVector(self, x, y, z, *found):
        """A temperature: a scalar, which exists only below z = 5."""
        if z >= 5 or not re.search("Temperature|E-Field", self.selected):
            return False
        give(found, 300.0 + z, 0.0, 0.0, 0.0, 0.0, 0.0)
        return True

    def GetFieldPlotMaximumPos(self, *found):
        give(found, 1.0, 2.0, 3.0)
        return 350.0

    def GetFieldPlotMinimumPos(self, *found):
        give(found, 0.0, 0.0, 0.0)
        return 293.0

    def GetFieldFrequency(self): return 0.0
    def EvaluateFieldAlongCurve(self): return AlongCurve()
    def EvaluateFieldOnFace(self): return OnFace()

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
    def Component(self): return Names(self.components)
    def Curve(self): return Curves(self.curves)
    def Pick(self): return Pick()
    def Port(self): return Ports(self)
    def EigenmodeSolver(self): return Eigenmodes()
    def Optimizer(self): return self.optimizer
    def GetInstallPath(self): return self.install_path
    path = "C:\\work\\antenna"
    def GetProjectPath(self, kind): return self.path
    def ASCIIExport(self): return Writer()
    def TOUCHSTONE(self): return Touchstone()
    def Mesh(self): return Mesh(self)
    def CableStudio(self): return self.cables
    def WakefieldPostprocessor(self): return self.wake


class App:
    def __init__(self): self.project, self.quiet, self.schematic, self.opened = Project(), [], Schematic(), {}
    def ActiveDS(self): return self.schematic
    def NewMWS(self): return self.project

    def NewCS(self):
        self.kind = "cable"
        return self.project

    def NewPS(self):
        self.kind = "particle"
        return self.project
    def OpenFile(self, path):
        """Like CST: gives the project, or None and activates it if it was already open."""
        found = self.opened.get(path)
        if found:
            self.active = found
            return None
        self.opened[path] = Project()
        self.opened[path].path = path.removesuffix(".cst")
        return self.opened[path]
    active = None  # set when the user activates another project
    def Active3D(self): return self.active or self.project
    def SetQuietMode(self, on): self.quiet.append(on)
