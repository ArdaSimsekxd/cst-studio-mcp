class PIPort:
    def __init__(self, comp, pin1, pin2=None): self.comp, self.pin1, self.pin2 = comp, pin1, pin2


class SIDouble:
    def __init__(self, value, ext="1"): self.value, self.ext = value, ext


class Length:
    def __init__(self, value, units): self.value, self.units = value, units


class PISolverSettings:
    def __init__(self): self.ports = [PIPort("old", "1")]
