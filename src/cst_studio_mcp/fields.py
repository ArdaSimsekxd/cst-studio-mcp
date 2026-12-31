"""Numbers from 2D and 3D field results: electric, magnetic, temperature, stress and so on."""
import math
from typing import Annotated, Any, Literal

import pythoncom
import win32com.client
from pydantic import Field

from .core import READ, WRITE, Name, Position, face_id, mcp, session
from .curves import curve_names, picks
from .results import thin
from .session import CSTError, invoke, invoke_bool
from .vba import InvalidInput, block, identifier, join, text

FieldItem = Annotated[str, Field(description="Field in the result tree, e.g. '2D/3D Results\\E-Field\\e-field (f=2.4) [1]'. cst_result_tree with path '2D/3D Results' lists them")]


def references(count: int) -> list[Any]:
    """Variables that CST writes its answer to. They start as NaN, so that a missing answer is not read as 0."""
    return [win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_R8, math.nan) for _ in range(count)]


def answers(variables: list[Any]) -> list[float]:
    values = [variable.value for variable in variables]
    if any(math.isnan(value) for value in values):
        raise CSTError("CST did not return the values. Use cst_export_ascii for this result.")
    return values


def require_curve(curve: str) -> None:
    if curve not in curve_names():
        raise CSTError(f"There is no curve {curve!r}. Use cst_curves to list them.")


@mcp.tool(annotations=READ)
async def cst_field_points(item: FieldItem, points: Annotated[list[Position], Field(min_length=1, max_length=2000)]) -> dict[str, Any]:
    """Read a field at points. Vectors have x, y and z parts. A scalar such as the temperature is in real[0]."""
    def read() -> dict[str, Any]:
        session.select(item)
        rows: list[dict[str, Any]] = []
        for point in points:
            found = references(6)
            if invoke_bool(session.project, "GetFieldVector", *point, *found):
                values = answers(found)
                rows.append(dict(point=point, real=values[:3], imaginary=values[3:], magnitude=math.hypot(*values)))
            else:
                rows.append(dict(point=point, error="no value here"))
        if all("error" in row for row in rows):
            raise CSTError(f"CST has no value at these points. Either {item!r} is not a field, "
                           "or the points are outside the calculated space.")
        return dict(item=item, frequency=invoke(session.project, "GetFieldFrequency"), values=rows)
    text(item)
    return await session.run("read field", read)


@mcp.tool(annotations=READ)
async def cst_field_extremes(item: FieldItem) -> dict[str, Any]:
    """Read the highest and lowest value of a field plot and where they are, e.g. the hottest point.

    The values belong to the plot as CST shows it: its component and, for fields that change in time, its phase.
    """
    def read() -> dict[str, Any]:
        session.select(item)
        found: dict[str, Any] = dict(item=item)
        for name, method in (("maximum", "GetFieldPlotMaximumPos"), ("minimum", "GetFieldPlotMinimumPos")):
            position = references(3)
            value = invoke(session.project, method, *position)
            found[name] = dict(value=value, position=answers(position))
        return found
    text(item)
    return await session.run("read field extremes", read)


@mcp.tool(annotations=READ)
async def cst_field_along_curve(item: FieldItem, curve: Annotated[str, Field(description="Curve name without the item, e.g. 'curve1'")],
                                component: Literal["x", "y", "z", "abs", "tangential"] = "abs",
                                part: Literal["real", "imaginary", "magnitude", "phase"] = "magnitude",
                                max_points: Annotated[int, Field(ge=2, le=5000)] = 201) -> dict[str, Any]:
    """Read a field along a curve, and its integral, e.g. the voltage as the integral of the tangential electric field.

    Draw the curve before the solver run, because a change of the model can delete the results. The integral is complex,
    except for component 'abs', where it is the integral of the magnitude.
    """
    def read() -> dict[str, Any]:
        require_curve(curve)
        session.select(item)
        evaluate = invoke(session.project, "EvaluateFieldAlongCurve")
        data = invoke(evaluate, "GetField1D", curve, component, part)
        integral = references(2)
        invoke(evaluate, "CalculateIntegral", curve, component, "magnitude" if component == "abs" else "complex", *integral)
        real, imaginary = answers(integral)
        return thin(dict(item=item, curve=curve, component=component, part=part,
                         integral=dict(real=real, imaginary=imaginary), x=list(invoke(data, "GetArray", "x")),
                         y=list(invoke(data, "GetArray", "y"))), max_points)
    text(item)
    text(curve)
    return await session.run("read field along curve", read)


@mcp.tool(annotations=WRITE)
async def cst_face(name: Name, solid: str = "", point: Position | None = None,
                   profile: Annotated[str, Field(description="Closed, flat curve item, e.g. 'curve1:circle'")] = "") -> str:
    """Define a face for cst_field_on_face: the face of a solid at a point, or the area inside a closed curve.

    Define it before the solver run, because a change of the model can delete the results.
    """
    identifier(name)
    if bool(solid) == bool(profile) or bool(solid) != (point is not None):
        raise InvalidInput("Give either solid and point, or profile.")
    if profile:
        macro = block("Face", ("Reset",), ("Name", name), ("Type", "CoverCurve"), ("Curve", text(profile)), ("Create",))
    else:
        macro = join(picks("PickFaceFromPoint", solid, [point]),
                     block("Face", ("Reset",), ("Name", name), ("Type", "PickFace"), ("Offset", 0), ("Create",)))

    def create() -> str:
        if profile:
            require_curve(profile.partition(":")[0])
        else:
            face_id(solid, point)
        session.history(f"define face: {name}", macro)
        return f"Created face {name}"
    return await session.run(f"create face {name}", create)


@mcp.tool(annotations=READ)
async def cst_field_on_face(item: FieldItem, face: Name, component: Literal["x", "y", "z", "abs", "normal"] = "normal",
                            on_surface: Annotated[bool, Field(description="true for the surface of a solid, above all of metal. false for a face in open space")] = False) -> dict[str, Any]:
    """Integrate a field over a face from cst_face, e.g. the power or heat that flows through it. Also gives the area,
    and the highest and lowest value with their positions.

    The integral is complex, except for component 'abs', where it is the integral of the magnitude.
    """
    def read() -> dict[str, Any]:
        session.select(item)
        evaluate = invoke(session.project, "EvaluateFieldOnFace")
        invoke(evaluate, "EvaluateOnSurface", on_surface)
        found = references(3)
        invoke(evaluate, "CalculateIntegral", face, component, "magnitude" if component == "abs" else "complex", *found)
        real, imaginary, area = answers(found)
        extremes = {name: dict(value=invoke(evaluate, "GetValue", key),
                               position=[invoke(evaluate, "GetValue", f"{key} {axis}") for axis in "xyz"])
                    for name, key in (("maximum", "max"), ("minimum", "min"))}
        return dict(item=item, face=face, component=component, integral=dict(real=real, imaginary=imaginary),
                    area=area, **extremes)
    text(item)
    identifier(face)
    return await session.run("read field on face", read)
