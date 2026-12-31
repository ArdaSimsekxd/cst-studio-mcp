"""The connection to CST Studio Suite.

CST's COM objects live on one thread. A solver run blocks that thread, so work that has not
finished becomes `job`, and new work is refused until it ends. Nothing is ever queued behind
a running solver: a client that times out and retries cannot start a second simulation.
"""
import asyncio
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


class CSTError(ToolError):
    pass


@dataclass
class Job:
    label: str
    future: Future
    started: float = field(default_factory=time.time)
    ended: float | None = None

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
        self.app: Any = None
        self._project: Any = None
        self.version: str | None = None
        self.source: str | None = None
        self.owns_window = False

    # --- scheduling -----------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.future.done()

    def _check_idle(self) -> None:
        if self.busy:
            raise CSTError(f"CST is still busy with: {self.job.label}. Nothing was started. "
                           "Use cst_job to follow it, and check the CST window for an open dialog.")

    async def run(self, label: str, work: Callable[..., Any], *args: Any,
                  timeout: float = CALL_TIMEOUT) -> Any:
        """Run work on the CST thread and return its result."""
        async with self._lock:
            self._check_idle()
            started = time.time()
            future = self._thread.submit(work, *args)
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
            except pywintypes.com_error as error:
                raise CSTError(explain(error)) from error

    async def start(self, label: str, work: Callable[..., Any], *args: Any) -> dict[str, Any]:
        """Start long work, such as a solver run, and return at once."""
        async with self._lock:
            self._check_idle()
            self.progress = None
            self.job = Job(label, self._thread.submit(work, *args))
            return self.job_status()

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

    def connect(self, mode: str, version: str = "", path: str | None = None) -> dict[str, Any]:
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
            project = invoke(app, "NewMWS")
        else:
            if mode == "open":
                invoke(app, "OpenFile", path)
            project = invoke(app, "Active3D")
        # Without an open 3D project CST returns text here, not an object.
        if project is None or isinstance(project, (str, int)):
            raise CSTError("CST has no active 3D project. If a CST window was opened, it is still open.")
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

    def history(self, caption: str, macro: Macro) -> None:
        """Run a macro as a step in the model history, so that a rebuild repeats it.

        A missing parameter or material would open a dialog in CST, so both are checked first.
        """
        self.require_parameters(*macro.parameters)
        library = invoke(self.project, "Material") if macro.materials else None
        missing = [m for m in sorted(macro.materials) if m.lower() not in BUILT_IN_MATERIALS
                   and not invoke_bool(library, "Exists", m)]
        if missing:
            raise CSTError(f"Create these materials first with cst_material: {', '.join(missing)}")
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
    def tree(self) -> Any:
        return invoke(self.project, "Resulttree")


def invoke_bool(obj: Any, method: str, *args: Any) -> bool:
    """Call a method for which False is an answer and not a failure."""
    if hasattr(type(obj), "_FlagAsMethod"):
        obj._FlagAsMethod(method)
    return bool(getattr(obj, method)(*args))
