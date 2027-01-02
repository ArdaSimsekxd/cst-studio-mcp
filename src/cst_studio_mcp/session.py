"""The connection to CST Studio Suite.

CST's COM objects live on one thread. A solver run blocks that thread, so work that has not
finished becomes `job`, and new work is refused until it ends. Nothing is ever queued behind
a running solver: a client that times out and retries cannot start a second simulation.
"""
import asyncio
import re
import subprocess
import sys
import threading
import time
import winreg
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pythoncom
import pywintypes
import win32com.client
from mcp.server.mcpserver.exceptions import ToolError

from .vba import Macro, parameters_in

BUILT_IN_MATERIALS = {"pec", "vacuum"}
CALL_TIMEOUT = 90  # seconds before a call that is not a solver run is reported as stuck

# Runs in its own process: CST's library is a binary for certain Python versions and may fail to load.
ABORT = """
import os, sys
sys.path.insert(0, sys.argv[1])
from cst.interface import DesignEnvironment, running_design_environments
wanted = os.path.normcase(sys.argv[2])
for pid in running_design_environments():
    environment = DesignEnvironment.connect(pid)
    for name in environment.list_open_projects():
        if os.path.splitext(os.path.normcase(name))[0] == wanted:
            project = environment.get_open_project(name)
            (getattr(project, "model3d", None) or project.modeler).abort_solver()
            sys.exit(0)
sys.exit("CST's Python library does not see the open project.")
"""


class CSTError(ToolError):
    pass


def cst_python(version: str | None) -> tuple[str, Path | None]:
    """A Python that can load CST's own Python library, and the folder of that library.

    CST comes with a Python that always fits. Without it this server's own Python has to do.
    """
    exe = installations().get(version or "", {}).get("exe")
    for folder in [Path(exe).parent / "AMD64", Path(exe).parent] if exe else []:
        if (folder / "python_cst_libraries").is_dir():
            python = folder / "python" / "python.exe"
            return str(python) if python.is_file() else sys.executable, folder / "python_cst_libraries"
    return sys.executable, None


@dataclass
class Switch:
    """Connects a long run with the request to stop it."""
    requested: bool = False
    path: str | None = None  # of the project that the run belongs to, without .cst
    path_read: threading.Event = field(default_factory=threading.Event)


@dataclass
class Job:
    label: str
    future: Future
    started: float = field(default_factory=time.time)
    ended: float | None = None
    switch: Switch | None = None  # only long runs can be stopped

    def __post_init__(self) -> None:
        self.future.add_done_callback(lambda _: setattr(self, "ended", time.time()))

    def describe(self) -> dict[str, Any]:
        info: dict[str, Any] = dict(
            job=self.label, elapsed_seconds=round((self.ended or time.time()) - self.started, 1))
        if not self.future.done():
            return info | dict(state="running")
        error = self.future.exception()
        if error:
            return info | dict(state="failed", error=explain(error))
        return info | dict(state="finished", result=self.future.result())


def explain(error: BaseException) -> str:
    if isinstance(error, pywintypes.com_error):
        details = error.excepinfo
        return f"CST COM error: {(details and details[2]) or error.strerror} ({error.hresult & 0xFFFFFFFF:#010x})"
    return str(error) or type(error).__name__


def invoke(obj: Any, method: str, *args: Any) -> Any:
    # CST's late-bound objects do not say which members are methods.
    if hasattr(type(obj), "_FlagAsMethod"):
        obj._FlagAsMethod(method)
    result = getattr(obj, method)(*args)
    if result is False:
        raise CSTError(f"CST rejected {method}. Its message window has the reason.")
    return result


def _registry(key: str) -> str:
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key) as handle:
        return winreg.QueryValueEx(handle, "")[0]


def installations() -> dict[str, dict[str, Any]]:
    """Registered CST versions, newest first, including broken registrations."""
    found = {}
    for year in range(2040, 2014, -1):
        progid = f"CSTStudio.Application.{year}"
        try:
            clsid = _registry(progid + r"\CLSID")
        except OSError:
            continue
        try:
            command = _registry(rf"CLSID\{clsid}\LocalServer32")
        except OSError:
            command = ""
        end = command.lower().find(".exe")
        exe = command[:end + 4].strip('"') if end >= 0 else None
        found[str(year)] = dict(progid=progid, exe=exe, installed=bool(exe and Path(exe).is_file()))
    return found


class Session:
    def __init__(self) -> None:
        self._thread = ThreadPoolExecutor(1, "cst-com", initializer=pythoncom.CoInitialize)
        self._lock = asyncio.Lock()
        self.job: Job | None = None
        self.progress: str | None = None  # set by long work, shown while it runs
        self._switch = Switch()  # of the latest long run
        self.worker: subprocess.Popen | None = None  # a program that does the current work in CST's Python
        self._aborting = False  # while True nothing may start, or the abort could reach the wrong run
        self.app: Any = None
        self._project: Any = None
        self.version: str | None = None
        self.source: str | None = None
        self.owns_window = False
        self._log: tuple[Path, int] | None = None  # CST's message log and its size when the current work began

    # --- scheduling -----------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.future.done()

    def _check_idle(self) -> None:
        if self.busy:
            raise CSTError(f"CST is still busy with: {self.job.label}. Nothing was started. "
                           "Use cst_job to follow it, and check the CST window for an open dialog.")
        if self._aborting:
            raise CSTError("cst_stop is still talking to CST. Nothing was started. Try again in some seconds.")

    @property
    def stopping(self) -> bool:
        """Tells long work with several runs not to start the next one."""
        return self._switch.requested

    async def run(self, label: str, work: Callable[..., Any], *args: Any,
                  timeout: float = CALL_TIMEOUT) -> Any:
        """Run work on the CST thread and return its result."""
        async with self._lock:
            self._check_idle()
            started = time.time()
            future = self._thread.submit(self._watched, work, *args)
            try:
                return await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(future)), timeout)
            except (asyncio.TimeoutError, asyncio.CancelledError) as error:
                if not future.done():
                    self.job, self.progress = Job(label, future, started), None
                if isinstance(error, asyncio.CancelledError):
                    raise
                if future.done():  # it finished in the moment the wait ended
                    return future.result()
                raise CSTError(f"CST has not answered '{label}' after {timeout:g} s and is still working on it. "
                               "Check the CST window for an open dialog, then use cst_job.") from None

    async def start(self, label: str, work: Callable[..., Any], *args: Any, can_stop: bool = True) -> dict[str, Any]:
        """Start long work, such as a solver run, and return at once."""
        async with self._lock:
            self._check_idle()
            self.progress, self._switch = None, Switch()
            if not can_stop:  # work that CST's abort_solver does not reach
                self.job = Job(label, self._thread.submit(self._watched, work, *args))
                return self.job_status()
            self.job = Job(label, self._thread.submit(self._long, self._switch, work, *args), switch=self._switch)
            return self.job_status()

    def _long(self, switch: Switch, work: Callable[..., Any], *args: Any) -> Any:
        try:  # needed by stop(), which cannot ask CST while it solves
            switch.path = invoke(self.project, "GetProjectPath", "Project")
        except (pywintypes.com_error, AttributeError, CSTError):
            pass
        switch.path_read.set()
        try:
            return self._watched(work, *args)
        except CSTError as error:
            if switch.requested:
                raise CSTError(f"The run ended after cst_stop. {explain(error)}") from error
            raise

    def _watched(self, work: Callable[..., Any], *args: Any) -> Any:
        """Add what CST wrote to its message window to the errors of work."""
        self.mark()
        try:
            return work(*args)
        except (CSTError, pywintypes.com_error) as error:
            raise CSTError(self.explained(error)) from error

    def mark(self) -> None:
        """messages() returns what CST writes from now on."""
        self._log = None
        if self._project is None:
            return
        try:
            log = Path(invoke(self._project, "GetProjectPath", "Project"), "Result", "output.txt")
            self._log = log, log.stat().st_size if log.is_file() else 0
        except (pywintypes.com_error, AttributeError, CSTError, OSError):
            pass

    def messages(self) -> str:
        if self._log is None:
            return ""
        log, start = self._log
        try:
            new = log.read_bytes()
        except OSError:  # CST has no log before the project is saved
            return ""
        new = new[start:] if start <= len(new) else new  # a shorter file is a new one
        return re.sub(r"<[^<>]+>|_{9,}", "", new.decode("utf-8", "replace")).strip()

    def explained(self, error: BaseException) -> str:
        new = self.messages()
        first = re.search(r"Error text:|^ERROR:", new, re.M)
        reason = new[first.start():][:600] if first else new[-300:]
        if not reason and self._log and not self._log[0].is_file() and "message window" in str(error):
            return f"{error} Save the project with cst_save_as to get the reason here."
        return explain(error) + (f" CST's messages: {' '.join(reason.split())}" if reason else "")

    async def stop(self) -> dict[str, Any]:
        """Stop the long run that is active now. Never a later one."""
        job = self.job
        if job is None or job.future.done():
            return self.job_status()
        worker = self.worker
        if job.switch is None and worker:
            self.worker = None
            worker.kill()
            await asyncio.wait([asyncio.wrap_future(job.future)], timeout=15)
            return self.job_status(job)
        if job.switch is None:
            raise CSTError(f"'{job.label}' cannot be stopped from here. Look at the CST window: stop it there, "
                           "or close a dialog that is open.")
        if self._aborting:
            raise CSTError("cst_stop is already running.")
        job.switch.requested = self._aborting = True
        await asyncio.to_thread(self._abort, job)
        await asyncio.wait([asyncio.wrap_future(job.future)], timeout=15)
        return self.job_status(job)

    def _abort(self, job: Job) -> None:
        """Ask CST to abort its solver, through its Python library. Not for the CST thread, which is blocked."""
        by_hand = "Stop the run in the CST window. No further run of this job will start."
        try:
            job.switch.path_read.wait(5)
            python, library = cst_python(self.version)
            if job.future.done():
                return
            if library is None or not job.switch.path:
                raise CSTError(f"CST's Python library or the path of the project was not found. {by_hand}")
            done = subprocess.run([python, "-I", "-c", ABORT, str(library), job.switch.path], timeout=40,
                                  capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            if done.returncode and not job.future.done():
                reason = (done.stderr.strip().splitlines() or ["unknown reason"])[-1]
                raise CSTError(f"CST could not be asked to stop: {reason} {by_hand}")
        except subprocess.TimeoutExpired:
            raise CSTError(f"CST did not answer the request to stop. {by_hand}") from None
        finally:
            self._aborting = False

    def job_status(self, job: Job | None = None) -> dict[str, Any]:
        """Describe a job, by default the latest one."""
        job = job or self.job
        if job is None:
            return dict(state="none")
        status = job.describe()
        running = job is self.job and status["state"] == "running"
        return status | dict(progress=self.progress) if running and self.progress else status

    # --- connection: everything below runs on the CST thread ------------------------------

    @property
    def project(self) -> Any:
        if self._project is None:
            raise CSTError("No project is connected. Call cst_new, cst_open or cst_attach first.")
        return self._project

    def connect(self, mode: str, version: str = "", path: str | None = None, create: str = "NewMWS") -> dict[str, Any]:
        if self._project is not None:
            raise CSTError("A project is already connected. Save it, then call cst_release first.")
        choices = installations()
        if mode == "attach":
            app, version = self._running(choices, version)
        else:
            version = version or next((year for year, info in choices.items() if info["installed"]), "")
            if not choices.get(version, {}).get("installed"):
                raise CSTError(f"CST {version or 'Studio Suite'} is not installed or its registration is broken. "
                               "See cst_status.")
            app = win32com.client.DispatchEx(choices[version]["progid"])
            self._quiet(app, True)
        if mode == "new":
            project = invoke(app, create)
        else:
            # OpenFile gives the project, or nothing if it was already open. Programs share one CST, so the active
            # project can belong to another one.
            project = (invoke(app, "OpenFile", path) if mode == "open" else None) or invoke(app, "Active3D")
        # Without an open 3D project CST returns text here, not an object.
        if project is None or isinstance(project, (str, int)):
            raise CSTError("CST has no active 3D project. If a CST window was opened, it is still open."
                           + (" This CST edition may not include cable projects: the Learning Edition does not."
                              if create == "NewCS" else ""))
        if mode == "open" and Path(invoke(project, "GetProjectPath", "Project") + ".cst").resolve() != Path(path):
            raise CSTError(f"CST did not give {path}: another project is active. Another program may be using CST. Retry.")
        self.app, self._project, self.version = app, project, version
        self.source, self.owns_window = path or mode, mode != "attach"
        return self.describe()

    @staticmethod
    def _running(choices: dict[str, Any], version: str) -> tuple[Any, str]:
        candidates = [version] if version else [*choices, ""]
        for year in candidates:
            try:
                return win32com.client.GetActiveObject("CSTStudio.Application" + (year and f".{year}")), year
            except pywintypes.com_error:
                continue
        raise CSTError("No running CST was found. Start CST as the same user, with the same rights "
                       "(both or neither as administrator), or use cst_open.")

    @staticmethod
    def _quiet(app: Any, on: bool) -> None:
        # Best effort: a dialog that nobody sees would block the COM thread.
        try:
            invoke(app, "SetQuietMode", on)
        except (pywintypes.com_error, AttributeError):
            pass

    def release(self) -> dict[str, Any]:
        if self.owns_window and self.app is not None:
            self._quiet(self.app, False)
        self.app = self._project = self.version = self.source = None
        self.owns_window, self.job = False, None
        return self.describe()

    def describe(self) -> dict[str, Any]:
        return dict(connected=self._project is not None, version=self.version, source=self.source)

    def alive(self) -> bool:
        try:
            invoke(self.project, "GetNumberOfParameters")
            return True
        except (pywintypes.com_error, AttributeError):
            return False

    def require_project(self) -> None:
        self.project

    def require_parameters(self, *expressions: str) -> None:
        names = sorted(set().union(*map(parameters_in, expressions)))
        missing = [name for name in names if not invoke_bool(self.project, "DoesParameterExist", name)]
        if missing:
            raise CSTError(f"Create these parameters first with cst_set_parameter: {', '.join(missing)}")

    def require_solid(self, solid: str) -> None:
        if not invoke_bool(invoke(self.project, "Solid"), "DoesExist", solid):
            raise CSTError(f"There is no solid {solid!r}. Use cst_solids to list them.")

    def require(self, macro: Macro) -> None:
        """A missing parameter or material would open a dialog in CST, so both are checked first."""
        self.require_parameters(*macro.parameters)
        library = invoke(self.project, "Material") if macro.materials else None
        missing = [m for m in sorted(macro.materials) if m.lower() not in BUILT_IN_MATERIALS
                   and not invoke_bool(library, "Exists", m)]
        if missing:
            raise CSTError(f"Create these materials first with cst_material: {', '.join(missing)}")

    def history(self, caption: str, macro: Macro) -> None:
        """Run a macro as a step in the model history, so that a rebuild repeats it."""
        self.require(macro)
        invoke(self.project, "AddToHistory", caption, macro)

    def select(self, item: str) -> None:
        """Select a tree item. CST does not refresh plots in quiet mode, so it is off meanwhile."""
        if self.owns_window:
            self._quiet(self.app, False)
        try:
            if not invoke_bool(self.project, "SelectTreeItem", item):
                raise CSTError(f"There is no tree item {item!r}. Use cst_result_tree to list them.")
        finally:
            if self.owns_window:
                self._quiet(self.app, True)

    @property
    def schematic(self) -> Any:
        # CST offers only the schematic of the active project, and the user can activate another one.
        own, active = invoke(self.project, "GetProjectPath", "Project"), invoke(self.app, "Active3D")
        if active is None or isinstance(active, (str, int)) or invoke(active, "GetProjectPath", "Project") != own:
            raise CSTError(f"Another project is active in CST. Activate {own} in the CST window and retry.")
        found = invoke(self.app, "ActiveDS")
        if found is None or isinstance(found, (str, int)):
            raise CSTError("CST gives no access to the schematic of this project. Open its Schematic tab once and retry.")
        return found

    @property
    def tree(self) -> Any:
        return invoke(self.project, "Resulttree")


def invoke_bool(obj: Any, method: str, *args: Any) -> bool:
    """Call a method for which False is an answer and not a failure."""
    if hasattr(type(obj), "_FlagAsMethod"):
        obj._FlagAsMethod(method)
    return bool(getattr(obj, method)(*args))
