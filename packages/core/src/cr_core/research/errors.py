"""Errors shared by research task lifecycle and delivery modules."""


class ResearchTaskError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class FencedRunError(ResearchTaskError):
    def __init__(self):
        super().__init__("run_fenced")
