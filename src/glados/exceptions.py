"""
GLaDOS Domain Exceptions

Custom exceptions for domain-specific errors.
"""

from __future__ import annotations


class RunNotFoundError(Exception):
    """Raised when a run is not found."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(f"Run not found: {run_id}")


class RunNotStartableError(Exception):
    """Raised when a run cannot be started."""

    def __init__(self, run_id: str, current_status: str) -> None:
        self.run_id = run_id
        self.current_status = current_status
        super().__init__(f"Run {run_id} cannot be started: current status is {current_status}")


class RunNotStoppableError(Exception):
    """Raised when a run cannot be stopped."""

    def __init__(self, run_id: str, current_status: str) -> None:
        self.run_id = run_id
        self.current_status = current_status
        super().__init__(f"Run {run_id} cannot be stopped: current status is {current_status}")


class ConcurrentRunError(Exception):
    """Starting this run would put two live/paper runs on one broker account.

    Its own class rather than ``RunNotStartableError``, whose message is "not in pending status": this run
    *is* pending, and the reason it cannot start belongs to a different run. The occupying id and mode ride
    on the object because the door has to name them to the person who pressed the button.
    """

    def __init__(self, run_id: str, occupying_run_id: str, occupying_mode: str) -> None:
        self.occupying_run_id = occupying_run_id
        self.occupying_mode = occupying_mode
        super().__init__(
            f"Run {run_id} cannot start: run {occupying_run_id} ({occupying_mode}) is already using the account"
        )
