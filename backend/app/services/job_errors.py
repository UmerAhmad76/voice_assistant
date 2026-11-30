"""Outcomes the worker treats specially (kept out of the pipeline so services never import the worker)."""


class PermanentFailure(Exception):
    """The job can never succeed (conversation ended, audio missing, turn limit...). `code` is stored on the job."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LeaseLost(Exception):
    """Another worker took this job over (our lease expired). We must not write anything."""
