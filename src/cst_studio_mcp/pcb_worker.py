"""Does one PCB task with the Python libraries of CST. Runs as a program of its own, in the Python that comes with CST.

    python pcb_worker.py <CST's library folder> <request.json> <answer.json>

Imports nothing of this package, and has to stay valid for Python 3.9, which older CST versions use.
"""
import json
import os
import sys


def stem(path):
    path = os.path.normcase(os.path.abspath(path))
    return path[:-4] if path.endswith(".cst") else path


def find(path):
    """The project, if one of the open CST windows has it."""
    from cst.interface import DesignEnvironment, running_design_environments
    for pid in running_design_environments():
        environment = DesignEnvironment.connect(pid)
        for name in environment.list_open_projects():
            if stem(name) == stem(path):
                return environment, environment.get_open_project(name)
    return None, None


def read_board(layout):
    """CST converts the layout through files of its own, which must not land next to the user's file.

    They go next to the request, in the folder that the server removes after this program has ended or was stopped.
    """
    from cst.eda.pcb_api import PCB
    folder = os.path.dirname(os.path.abspath(sys.argv[2]))
    return PCB.convert_from(layout["file"], cad_type=layout["format"], ldb_file=os.path.join(folder, "board.ldb"),
                            log_file=os.path.join(folder, "board.log"))


def board_info(pcbs, search="", limit=100):
    search = search.lower()
    board, parts, mounted = pcbs.get_pcb(), pcbs.get_bom(), pcbs.get_mounted_components()
    nets = [net for net in board.nets if search in net.name.lower()]
    components = [part for part in board.components if search in part.name.lower()]
    return dict(
        length_unit=board.length_unit.name, layers=[layer.name for layer in board.layers],
        nets=[dict(name=net.name, type=net.net_type.name) for net in nets[:limit]], nets_found=len(nets),
        components=[dict(name=part.name, part=parts.get(part.name), mounted=mounted.get(part.name),
                         pins={pin.name: pin.net.name if pin.net else None for pin in part.pins[:limit]}, pins_found=len(part.pins))
                    for part in components[:limit]],
        components_found=len(components), active_solver=str(pcbs.get_active_solver()),
        stackup_problems=list(pcbs.check_layer_stackup()))


def add_part(pcbs, name, kind, ohms, henries, farads, file):
    library = pcbs.get_part_library()
    if not file:
        library.add_RLC(name, type=kind, R=ohms, L=henries, C=farads)
    elif file.lower().endswith((".cir", ".lib", ".sp", ".spi")):
        library.add_RLC_SPICE(name, kind, file)
    else:
        library.add_RLC_Touchstone(name, kind, file)
    pcbs.set_part_library(library)


def assign(pcbs, parts, mounted):
    known = pcbs.get_bom()
    unknown = sorted({*parts, *mounted} - set(known))
    if unknown:
        raise ValueError("The board has no components " + ", ".join(unknown))
    if parts:
        pcbs.set_bom(parts)
    try:
        if mounted:
            pcbs.set_mounted_components(mounted)
    except Exception:
        pcbs.set_bom({name: known[name] for name in parts})
        raise


def power_integrity(pcbs, ports, fmin, fmax, samples, reference_layers, mesh_step_mm, touchstone):
    from cst.eda.pcbs.pi_solver_settings import Length, PIPort, SIDouble
    board = pcbs.get_pcb()
    missing = sorted(set(reference_layers) - {layer.name for layer in board.layers})
    if missing:
        raise ValueError("The board has no layers " + ", ".join(missing))
    for port in ports:  # raises for a component or a pin that does not exist
        pins = board.component(port["component"])
        pins.pin(port["pin"])
        if port["reference_pin"]:
            pins.pin(port["reference_pin"])
    settings = pcbs.get_pi_solver_settings()
    settings.ports.clear()
    for port in ports:
        settings.ports.append(PIPort(port["component"], port["pin"], port["reference_pin"] or None))
    settings.fmin, settings.fmax, settings.n_samples = SIDouble(fmin, ""), SIDouble(fmax, ""), samples
    settings.voltage_reference_layers = reference_layers
    if mesh_step_mm is not None:
        settings.maximum_mesh_step = Length(mesh_step_mm, "mm")
    settings.export_touchstone = touchstone
    pcbs.set_pi_solver_settings(settings)


def check_rules(pcbs, report):
    violations = pcbs.run_bck()
    if report:
        pcbs.export_bck_results_as_xls(report)
    return dict(violations=violations)


ACTIONS = {  # name: (function, whether it changes the project)
    "info": (board_info, False),
    "add_part": (add_part, True),
    "assign": (assign, True),
    "fix_stackup": (lambda pcbs: dict(problems_left=list(pcbs.fix_layer_stackup())), True),
    "power_integrity": (power_integrity, True),
    "solve": (lambda pcbs, solver: pcbs.run_solver(solver), True),
    "check_rules": (check_rules, False),
}


def create(path, layout):
    from cst.interface import DesignEnvironment
    board = read_board(layout)
    environment = DesignEnvironment.new()
    try:
        with environment.quiet_mode_enabled():
            project = environment.new_pcbs()
            project.pcbs.set_pcb(board)
            answer = board_info(project.pcbs)
            project.save(path)
    except Exception:
        environment.close()  # the window of this call, with nothing of the user in it
        raise
    return answer


def work(path, action, arguments):
    from cst.interface import DesignEnvironment
    function, changes = ACTIONS[action]
    environment, project = find(path)
    if project is None:
        environment = DesignEnvironment.new()
        try:
            with environment.quiet_mode_enabled():  # nobody may see a dialog and answer it
                project = environment.open_project(path)
            if project.pcbs is None:
                raise ValueError("This is not a PCB Studio project")
        except Exception:
            environment.close()  # the window of this call
            raise
    if project.pcbs is None:
        raise ValueError("This is not a PCB Studio project")
    with environment.quiet_mode_enabled():
        answer = function(project.pcbs, **arguments)
        if changes:
            project.save()
    return answer


def into_3d(path, layout, nets, ports, reference_nets):
    """Import a board into a 3D project that is open in CST."""
    from cst.eda.pcb_api import import_pcb
    environment, project = find(path)
    if project is None:
        raise ValueError("CST's Python library does not see the open project")
    board = read_board(layout)
    missing = sorted({*nets, *reference_nets} - {net.name for net in board.nets})
    if missing:
        raise ValueError("The board has no nets " + ", ".join(missing))
    settings = board.simulation_settings
    if nets:
        settings.select_nets(sorted({*nets, *reference_nets}), True)
        settings.restrict_to_selected_nets = True
    for port in ports:
        made = settings.discrete_port(board.component(port["component"]).pin(port["pin"]))
        made.reference_nets = reference_nets
    with environment.quiet_mode_enabled():
        import_pcb(board, project)
    return dict(layers=[layer.name for layer in board.layers], nets=len({*nets, *reference_nets} if nets else board.nets),
                ports=len(ports))


def results(path, item):
    from cst.results import ProjectFile
    found = ProjectFile(path, allow_interactive=True).get_schematic()
    if not item:
        return dict(items=list(found.get_tree_items()))
    data = found.get_result_item(item)
    y = data.get_ydata()
    if isinstance(y, (int, float)):
        return dict(item=item, title=data.title, value=y)
    y = [complex(value) for value in y]
    answer = dict(item=item, title=data.title, x_label=data.xlabel, y_label=data.ylabel, x=[float(x) for x in data.get_xdata()])
    if any(value.imag for value in y):
        return dict(answer, yre=[value.real for value in y], yim=[value.imag for value in y])
    return dict(answer, y=[value.real for value in y])


def main(library, request_file, answer_file):
    sys.path.insert(0, library)
    with open(request_file, encoding="utf-8") as file:
        request = json.load(file)
    task, arguments = request["task"], request["arguments"]
    try:
        answer = dict(ok={"create": create, "work": work, "into_3d": into_3d, "results": results}[task](**arguments))
    except Exception as error:  # the server reports it
        answer = dict(error=f"{type(error).__name__}: {error}")
    with open(answer_file, "w", encoding="utf-8") as file:
        json.dump(answer, file)


if __name__ == "__main__":
    main(*sys.argv[1:])
