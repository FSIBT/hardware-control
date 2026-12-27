"""The result of setting a parameter or calling a command."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    """What happened to a value or a command that was sent to an instrument."""

    DONE = "done"
    """The driver sent it to the instrument without an error. Most instruments don't
    confirm a value, so read it back to be sure."""
    REJECTED = "rejected"
    """A hook, or a type, limit or choice of the parameter did not allow it."""
    FAILED = "failed"
    """There was an error in the driver, or the instrument is offline."""
    REPLACED = "replaced"
    """A newer value for the same parameter arrived before this one was sent."""
    NO_ANSWER = "no answer"
    """The instrument did not answer in time. It can still happen later."""
    DEFERRED = "deferred"
    """A hook sets the value later, e.g. a ramp."""
    SKIPPED = "skipped"
    """Not sent. Until 5.0 for every value in dummy mode; since 5.1 the App does not
    use it any more, and it stays for programs that check for it."""


@dataclass(frozen=True)
class Result:
    """The result of ``App.set_instrument_parameter`` or ``call_instrument_command``.

    Parameters
    ----------
    instrument
        The name of the instrument
    name
        The name of the parameter or command
    value
        The value that was sent, or the arguments of the command
    status
        What happened
    message
        The reason, if it is not done
    """

    instrument: str
    name: str
    value: Any
    status: Status
    message: str = ""

    @property
    def done(self) -> bool:
        """True if the driver sent it to the instrument without an error."""
        return self.status is Status.DONE

    @property
    def is_problem(self) -> bool:
        """True if the value was not set, or if we don't know it."""
        return self.status in (Status.REJECTED, Status.FAILED, Status.NO_ANSWER)

    @property
    def text(self) -> str:
        """The result as a text for people."""
        text = f"'{self.instrument}-{self.name}': {self.status}"
        return f"{text}, {self.message}" if self.message else text
