"""Builds CST history macros. Every value from a client passes through here before it becomes VBA."""
import math
import re

from mcp.server.mcpserver.exceptions import ToolError

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
_EXPRESSION = re.compile(r"[A-Za-z0-9_+\-*/^()., ]{1,200}")
_PARAMETER = re.compile(r"(?<![\w.])[A-Za-z_]\w*(?!\w|\s*\()")
_CONSTANTS = {"pi", "e", "eps0", "mu0", "mue0", "c0", "clight"}
_UNSAFE = re.compile(r'["\x00-\x1f\x7f\u2028\u2029]')


class InvalidInput(ToolError, ValueError):
    """A ToolError, because the SDK hides the text of all other exceptions from the client."""


class Expression(str):
    """A checked expression. Macros collect the project parameters it uses."""


class Macro(str):
    """VBA text, with the project parameters and materials that must exist before it runs."""
    parameters: frozenset[str] = frozenset()
    materials: frozenset[str] = frozenset()


def parameters_in(value: str) -> set[str]:
    return {name for name in _PARAMETER.findall(value) if name.lower() not in _CONSTANTS}


def identifier(name: str) -> str:
    """A name for something new: parameter, solid, component or curve."""
    if not _IDENTIFIER.fullmatch(name):
        raise InvalidInput(f"{name!r} is not a simple name. Use letters, digits and _, up to 63 characters.")
    return name


def text(value: str) -> str:
    """A label or a reference to something that exists, such as 'component1:patch'."""
    if not value.strip() or len(value) > 250 or _UNSAFE.search(value):
        raise InvalidInput(f"{value!r} is empty, too long, or has quotes or control characters.")
    return value


def expression(value: float | str) -> Expression:
    """A number, or a CST expression that may use project parameters, such as '-W/2'."""
    if isinstance(value, bool):
        raise InvalidInput("Expected a number or an expression, not a boolean.")
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise InvalidInput("Expected a finite number.")
        return Expression(int(value) if value == int(value) and abs(value) < 1e15 else value)
    if not value.strip() or not _EXPRESSION.fullmatch(value):
        raise InvalidInput(f"{value!r} is not a valid expression. Use numbers, parameters, + - * / ^ and ( ).")
    return Expression(value.strip())


def span(low: float | str, high: float | str, axis: str) -> tuple[Expression, Expression]:
    """A [min, max] range. Equal limits are allowed: CST uses them for sheets."""
    if isinstance(low, (int, float)) and isinstance(high, (int, float)) and low > high:
        raise InvalidInput(f"{axis} range must be [min, max].")
    return expression(low), expression(high)


def quote(value: object) -> str:
    result = str(value)
    if _UNSAFE.search(result):
        raise InvalidInput(f"{result!r} cannot be used in a macro.")
    return f'"{result}"'


def call(target: str, *args: object) -> Macro:
    macro = Macro(" ".join([target, ", ".join(map(quote, args))]).rstrip())
    macro.parameters = frozenset().union(*(parameters_in(a) for a in args if isinstance(a, Expression)))
    return macro


def join(*macros: Macro) -> Macro:
    macro = Macro("\n".join(macros))
    macro.parameters = frozenset().union(*(m.parameters for m in macros))
    macro.materials = frozenset().union(*(m.materials for m in macros))
    return macro


def block(obj: str, *steps: tuple) -> Macro:
    """With obj ... End With. Each step is (method, *arguments)."""
    calls = [call(f"     .{step[0]}", *step[1:]) for step in steps]
    macro = join(Macro(f"With {obj}"), *calls, Macro("End With"))
    macro.materials = frozenset(step[1] for step in steps if step[0] == "Material" and step[1])
    return macro
