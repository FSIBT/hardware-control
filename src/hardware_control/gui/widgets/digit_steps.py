"""Change a number digit by digit with the arrow keys."""

from decimal import Decimal
import re

from PyQt6.QtCore import QEvent, QTimer, Qt
from PyQt6.QtWidgets import QLineEdit

NUMBER = re.compile(r"\s*[+-]?(\d+[.,]?\d*|[.,]\d+)([eE][+-]?\d+)?\s*")


def digit_places(text: str) -> list[tuple[int, int]]:
    """Return the position in the text and the power of ten of every digit.

    An exponent (``E+03``) is not taken into account. The list is empty if
    the text is not a number.

    >>> digit_places("-12.5")
    [(1, 1), (2, 0), (4, -1)]
    """
    match = NUMBER.fullmatch(text)
    if match is None:
        return []
    start, end = match.span(1)
    point = next((i for i in range(start, end) if text[i] in ".,"), end)
    return [
        (i, point - i - 1 if i < point else point - i)
        for i in range(start, end)
        if i != point
    ]


def pad_number(text: str, place: int) -> str:
    """Add leading zeros, so that the number has a digit at this power of ten.

    >>> pad_number("-5.0", 2)
    '-005.0'
    """
    places = digit_places(text)
    if not places or places[0][1] >= place:
        return text
    first = places[0][0]
    return text[:first] + "0" * (place - places[0][1]) + text[first:]


def strip_padding(text: str) -> str:
    """Remove leading zeros.

    >>> strip_padding("-005.0")
    '-5.0'
    """
    return re.sub(r"^(\s*[+-]?)0+(?=\d)", r"\1", text)


class DigitStepMixin:
    """Select a digit with the left and right keys, change it with up and down.

    The selected digit is highlighted for a few seconds. It stays selected
    until the user types, clicks into the text or leaves the widget, and is
    highlighted again by every step. Without a selected digit, or together
    with, e.g., Shift or Ctrl, the keys do what they normally do.
    """

    HIGHLIGHT_TIME = 3000  # in ms

    def _setup_digit_steps(self, edit: QLineEdit) -> None:
        self._digit = None  # power of ten of the selected digit
        self._digit_edit = edit
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setSingleShot(True)
        self._highlight_timer.timeout.connect(edit.deselect)
        edit.textEdited.connect(self._forget_digit)
        edit.installEventFilter(self)

    def _number_text(self) -> str:
        """Return the text without anything behind the number, e.g. a unit."""
        return self._digit_edit.text()

    def _forget_digit(self) -> None:
        self._digit = None
        self._highlight_timer.stop()

    def _leave_digit(self) -> None:
        """Stop using a selected digit, and show the number normally again."""
        if self._digit is not None:
            self._forget_digit()
            self._remove_padding()

    def _remove_padding(self) -> None:
        """Remove leading zeros that were added to keep the digit visible."""
        raise NotImplementedError

    def _highlight_digit(self) -> None:
        for position, place in digit_places(self._number_text()):
            if place == self._digit:
                self._digit_edit.setSelection(position, 1)
                self._highlight_timer.start(self.HIGHLIGHT_TIME)

    def _select_digit(self, direction: int) -> bool:
        """Select the next digit to the left (-1) or right (1)."""
        places = digit_places(self._number_text())
        if not places:
            return False
        if self._digit is None:
            cursor = self._digit_edit.cursorPosition()
            left = [place for position, place in places if position < cursor]
            right = [place for position, place in places if position >= cursor]
            if direction < 0:
                self._digit = left[-1] if left else right[0]
            else:
                self._digit = right[0] if right else left[-1]
        else:
            # a higher place is further to the left
            wanted = self._digit - direction
            self._digit = max(places[-1][1], min(wanted, places[0][1]))
        self._highlight_digit()
        return True

    def _step_digit(self, steps: int) -> None:
        """Change the value by this many steps of the selected digit."""
        self.stepBy(steps)

    def keyPressEvent(self, event) -> None:
        """Called by Qt."""
        key = event.key()
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.NoModifier and not self.isReadOnly():
            directions = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}
            if key in directions and self._select_digit(directions[key]):
                event.accept()
                return
            steps = {Qt.Key.Key_Up: 1, Qt.Key.Key_Down: -1}
            if key in steps and self._digit is not None:
                self._step_digit(steps[key])
                event.accept()
                return
        super().keyPressEvent(event)
        if self._digit is not None and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Qt selects the whole text
            self._highlight_digit()

    def focusOutEvent(self, event) -> None:
        """Called by Qt."""
        self._leave_digit()
        super().focusOutEvent(event)

    def eventFilter(self, watched, event) -> bool:
        """Called by Qt for the events of the text."""
        # the attributes can be gone already while the program ends
        edit = getattr(self, "_digit_edit", None)
        if watched is edit and event.type() == QEvent.Type.MouseButtonPress:
            self._leave_digit()
        return super().eventFilter(watched, event)


def step_text(text: str, place: int, steps: int) -> str:
    """Change the digit at a power of ten, keeping the format of the number.

    >>> step_text("9.50E+03", 0, 1)
    '10.50E+03'
    """
    places = digit_places(text)
    start = NUMBER.fullmatch(text).start(1)
    end = NUMBER.fullmatch(text).end(1)
    comma = "," in text
    sign = -1 if text[:start].strip() == "-" else 1
    number = sign * Decimal(text[start:end].replace(",", "."))
    number += steps * Decimal(1).scaleb(place)
    result = f"{number:.{max(0, -places[-1][1])}f}"
    if number == 0:
        result = result.lstrip("-")
    if comma:
        result = result.replace(".", ",")
    return pad_number(result, place) + text[end:].rstrip()
