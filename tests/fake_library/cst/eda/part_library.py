class PartLibrary:
    def __init__(self, parts): self.parts = parts
    def add_RLC(self, name, type, R, L, C): self.parts[name] = [type, R, L, C]
    def add_RLC_SPICE(self, name, type, file): self.parts[name] = ["spice", file]
    def add_RLC_Touchstone(self, name, type, file): self.parts[name] = ["touchstone", file]
