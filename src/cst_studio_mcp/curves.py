"""Working coordinate system, curves, solids made from curves, and edges."""
from typing import Annotated, Literal

from pydantic import Field

from .core import (DESTRUCTIVE, READ, WRITE, Axis, Name, Point, Position, Range, Solid, Value, build, edit_solids,
                   face_id, mcp, session, shape)
from .session import invoke
from .vba import InvalidInput, Macro, block, call, expression, identifier, join, span, text

Point2D = Annotated[list[Value], Field(min_length=2, max_length=2, description="[u, v] in the working plane")]
CurveItem = Annotated[str, Field(description="Curve item, 'curve:item', e.g. 'curve1:path'")]


@mcp.tool(annotations=WRITE)
async def cst_wcs(mode: Literal["local", "global"], origin: Point = [0, 0, 0], normal: Point = [0, 0, 1],
                  u_axis: Point = [1, 0, 0]) -> str:
    """Set the working plane for 2D curves, or go back to global coordinates.

    While a local system is active, coordinates of all new shapes are local too. Return to 'global' after use.
    """
    if mode == "global":
        return await build("use global coordinates", call("WCS.ActivateWCS", "global"))
    return await build("use local coordinates", block(
        "WCS", ("SetNormal", *map(expression, normal)), ("SetOrigin", *map(expression, origin)),
        ("SetUVector", *map(expression, u_axis)), ("ActivateWCS", "local")))


def curve_names() -> list[str]:
    curves = invoke(session.project, "Curve")
    return [invoke(curves, "GetNextCurveName") for _ in range(invoke(curves, "StartCurveNameIteration", "all"))]


async def curve_item(kind: str, name: str, curve: str, *steps: tuple, variables: frozenset[str] = frozenset()) -> str:
    identifier(name)
    identifier(curve)
    macro = block(kind, ("Reset",), ("Name", name), ("Curve", curve), *steps, ("Create",))
    macro.parameters -= variables

    def create() -> str:
        session.require(macro)
        if curve not in curve_names():
            session.history(f"new curve: {curve}", call("Curve.NewCurve", curve))
        session.history(f"define curve {kind.lower()}: {curve}:{name}", macro)
        return f"Created {curve}:{name}"
    return await session.run(f"create {curve}:{name}", create)


@mcp.tool(annotations=READ)
async def cst_curves() -> list[str]:
    """List the curves in the project."""
    return await session.run("list curves", curve_names)


@mcp.tool(annotations=WRITE)
async def cst_curve_points(name: Name, points: Annotated[list[Annotated[list[Value], Field(min_length=2, max_length=3)]], Field(min_length=2, max_length=1000)],
                           smooth: Annotated[bool, Field(description="Spline through [u, v] points")] = False,
                           curve: Name = "curve1") -> str:
    """Draw a line or polygon through points: [u, v] in the working plane, or [x, y, z] in space.

    Repeat the first point at the end to close it. Only closed curves can be filled or extruded to solids.
    """
    size = len(points[0])
    if any(len(point) != size for point in points):
        raise InvalidInput("All points need the same number of coordinates.")
    if smooth and size == 3:
        raise InvalidInput("Smooth curves need [u, v] points. Use cst_curve_formula for smooth curves in space.")
    first, *rest = ([expression(c) for c in point] for point in points)
    if size == 3:
        return await curve_item("Polygon3D", name, curve, ("Point", *first), *(("Point", *point) for point in rest))
    return await curve_item("Spline" if smooth else "Polygon", name, curve,
                            ("Point", *first), *(("LineTo", *point) for point in rest))


@mcp.tool(annotations=WRITE)
async def cst_curve_ellipse(name: Name, radius: Value, second_radius: Value | None = None, center: Point2D = [0, 0],
                            curve: Name = "curve1") -> str:
    """Draw a circle, or an ellipse if second_radius (along v) is given."""
    u, v = map(expression, center)
    if second_radius is None:
        return await curve_item("Circle", name, curve, ("Radius", expression(radius)), ("Xcenter", u), ("Ycenter", v),
                                ("Segments", 0))
    return await curve_item("Ellipse", name, curve, ("XRadius", expression(radius)), ("YRadius", expression(second_radius)),
                            ("Xcenter", u), ("Ycenter", v), ("Segments", 0))


@mcp.tool(annotations=WRITE)
async def cst_curve_arc(name: Name, center: Point2D, start: Point2D, angle: Annotated[Value, Field(description="Degrees")],
                        clockwise: bool = False, curve: Name = "curve1") -> str:
    """Draw an arc from a start point around a center."""
    (cu, cv), (u, v) = map(expression, center), map(expression, start)
    return await curve_item("Arc", name, curve, ("Orientation", "Clockwise" if clockwise else "CounterClockwise"),
                            ("XCenter", cu), ("YCenter", cv), ("X1", u), ("Y1", v), ("X2", u), ("Y2", v),
                            ("Angle", expression(angle)), ("UseAngle", True), ("Segments", 0))


@mcp.tool(annotations=WRITE)
async def cst_curve_formula(name: Name, x: Value, y: Value, z: Value, t: Range, curve: Name = "curve1") -> str:
    """Draw a curve from formulas in the variable t, for helices, spirals and tapers.

    Helix with radius r and pitch p, 5 turns: x='r*cos(t)', y='r*sin(t)', z='p*t/(2*pi)', t=[0, '10*pi'].
    """
    return await curve_item("AnalyticalCurve", name, curve, ("LawX", expression(x)), ("LawY", expression(y)),
                            ("LawZ", expression(z)), ("ParameterRange", *span(*t, "t")), variables=frozenset("t"))


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_delete_curve(curve: str) -> str:
    """Delete a curve with all its items."""
    return await build(f"delete curve: {text(curve)}", call("Curve.DeleteCurve", curve))


# --- solids from curves -----------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_extrude_curve(name: Name, profile: CurveItem, thickness: Value, twist: Value = 0, taper: Value = 0,
                            material: str = "PEC", component: Name = "component1") -> str:
    """Make a solid from a closed, flat curve. thickness 0 makes a flat sheet. twist and taper are in degrees."""
    if thickness == 0:
        return await shape("CoverCurve", name, component, material, ("Curve", text(profile)))
    return await shape("ExtrudeCurve", name, component, material, ("Thickness", expression(thickness)),
                       ("Twistangle", expression(twist)), ("Taperangle", expression(taper)), ("Curve", text(profile)))


@mcp.tool(annotations=WRITE)
async def cst_sweep_curve(name: Name, profile: CurveItem, path: CurveItem, twist: Value = 0, taper: Value = 0,
                          material: str = "PEC", component: Name = "component1") -> str:
    """Move a closed profile along a path, e.g. a circle along a helix to make a coil or a bent wire."""
    return await shape("SweepCurve", name, component, material, ("Twistangle", expression(twist)),
                       ("Taperangle", expression(taper)), ("ProjectProfileToPathAdvanced", True),
                       ("Path", text(path)), ("Curve", text(profile)))


@mcp.tool(annotations=WRITE)
async def cst_loft(name: Name, profiles: Annotated[list[CurveItem], Field(min_length=2, max_length=50)],
                   path: Annotated[str, Field(description="Optional curve item to follow")] = "", material: str = "PEC",
                   component: Name = "component1") -> str:
    """Connect closed profiles in the given order, e.g. a rectangle and a circle to make a horn or a transition."""
    return await shape("LoftCurves", name, component, material, ("Solid", True), ("MinimizeTwist", True),
                       *([("Path", text(path))] if path else []), *(("AddCurve", text(profile)) for profile in profiles))


@mcp.tool(annotations=WRITE)
async def cst_trace(name: Name, path: CurveItem, width: Value, thickness: Value, round_ends: bool = False,
                    material: str = "PEC", component: Name = "component1") -> str:
    """Make a conductor trace of constant width along a flat curve, e.g. a meander line or a spiral inductor."""
    return await shape("TraceFromCurve", name, component, material, ("Curve", text(path)),
                       ("Thickness", expression(thickness)), ("Width", expression(width)),
                       ("RoundStart", round_ends), ("RoundEnd", round_ends), ("GapType", 2))


@mcp.tool(annotations=WRITE)
async def cst_revolve(name: Name, points: Annotated[list[Point2D], Field(min_length=3, max_length=500)],
                      angle: Annotated[Value, Field(description="Degrees")] = 360, axis: Axis = "z",
                      origin: Point = [0, 0, 0], material: str = "PEC", component: Name = "component1") -> str:
    """Rotate a closed outline around an axis, e.g. to make a horn or a lens.

    points are [radius, height along the axis] corners, relative to origin.
    """
    radial, along = dict(x=((0, 1, 0), (1, 0, 0)), y=((0, 0, 1), (0, 1, 0)), z=((1, 0, 0), (0, 0, 1)))[axis]
    first, *rest = ([expression(c) for c in point] for point in points)
    return await shape("Rotate", name, component, material, ("Mode", "Pointlist"), ("StartAngle", 0),
                       ("Angle", expression(angle)), ("Height", 0), ("RadiusRatio", 1),
                       ("Origin", *map(expression, origin)), ("Rvector", *radial), ("Zvector", *along),
                       ("Point", *first), *(("LineTo", *point) for point in [*rest, first]))


# --- edges and walls --------------------------------------------------------------------------


def picks(method: str, solid: str, points: list) -> Macro:
    return join(call("Pick.ClearAllPicks"),
                *(call(f"Pick.{method}", text(solid), *map(expression, point)) for point in points))


@mcp.tool(annotations=WRITE)
async def cst_round_edges(solid: Solid, points: Annotated[list[Point], Field(min_length=1, max_length=100, description="One point [x, y, z] on each edge, in global coordinates")],
                          radius: Value) -> str:
    """Round edges of a solid."""
    return await edit_solids(f"blend edges of: {solid}", join(
        picks("PickEdgeFromPoint", solid, points), call("Solid.BlendEdge", expression(radius))), solid)


@mcp.tool(annotations=WRITE)
async def cst_chamfer_edges(solid: Solid, points: Annotated[list[Point], Field(min_length=1, max_length=100, description="One point [x, y, z] on each edge, in global coordinates")],
                            depth: Value, face_point: Annotated[Position, Field(description="Point on the face from which the angle is measured")],
                            angle: Value = 45) -> str:
    """Cut edges of a solid at an angle."""
    macro = picks("PickEdgeFromPoint", solid, points)
    size = expression(depth), expression(angle)

    def cut() -> str:
        face = face_id(solid, face_point)
        session.history(f"chamfer edges of: {solid}", join(macro, call("Solid.ChamferEdge", *size, False, face)))
        return f"Done: chamfer edges of {solid}"
    return await session.run("chamfer edges", cut)


@mcp.tool(annotations=WRITE)
async def cst_shell(solid: Solid, thickness: Value, side: Literal["Inside", "Outside", "Centered"] = "Inside",
                    open_faces: Annotated[list[Point], Field(max_length=50, description="One point [x, y, z] on each face to leave open, in global coordinates")] = []) -> str:
    """Hollow out a solid and keep a wall. Needed for cavities, housings and horns."""
    return await edit_solids(f"shell: {solid}", join(
        picks("PickFaceFromPoint", solid, open_faces),
        call("Solid.ShellAdvanced", solid, side, expression(thickness), True)), solid)


@mcp.tool(annotations=WRITE)
async def cst_thicken_sheet(solid: Solid, thickness: Value,
                            side: Literal["Inside", "Outside", "Centered"] = "Centered") -> str:
    """Turn a sheet into a solid with a thickness."""
    return await edit_solids(f"thicken sheet: {solid}", join(
        call("Pick.ClearAllPicks"),
        call("Solid.ThickenSheetAdvanced", text(solid), side, expression(thickness), True)), solid)
