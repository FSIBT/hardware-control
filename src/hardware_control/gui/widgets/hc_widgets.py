"""Qt widgets that are well integrate with Hardware Control.

Here you will find versions of Qt widgets, such as QLabel, QPushButton, etc.
that can be connected to a certain instrument parameter and automatically be
updated.

This module also provides some more additional widgets that do not
have equivalent ones in Qt directly.

.. image:: /images/widgets/hc_widgets.png
   :width: 520
   :class: hc-shot
"""

from collections.abc import Callable
from importlib import resources
import logging
import math
import re
from typing import Any

import numpy as np

from PyQt6.QtWidgets import (
    QGridLayout,
    QPushButton,
    QLabel,
    QLineEdit,
    QComboBox,
    QDoubleSpinBox,
    QSpinBox,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
)
from PyQt6.QtGui import (
    QDoubleValidator,
    QFont,
    QFontMetrics,
    QIcon,
    QPixmap,
    QValidator,
)
from PyQt6 import QtCore
from PyQt6.QtCore import QSize

from ...base.hooks import call_hooks, keeps_unit
from ...base.parameter import is_change, to_bool
from ...base.result import Result
from .digit_steps import (
    DigitStepMixin,
    digit_places,
    pad_number,
    step_text,
    strip_padding,
)
from .widget_state import (
    ALARM_COLOR,
    ERROR_COLOR,
    BorderMixin,
    convert_prefix,  # noqa: F401, for programs that import it from here
    format_value,
)


logger = logging.getLogger(__name__)


def load_pixmap(name: str) -> QPixmap:
    """Load an icon from the installed package location as a QPixmap."""
    return QPixmap(icon_filename(name))


def load_icon(name: str) -> QPixmap:
    """Load an icon from the installed package location as a QIcon."""
    return QIcon(icon_filename(name))


def icon_filename(name: str):
    """Get the icon filename from the installed package location."""
    icon = resources.files("hardware_control").joinpath("icons", name)
    with resources.as_file(icon) as p:
        return str(p)


def is_on(value: Any) -> bool | None:
    """Return True or False, or None if it is not clear what the value means."""
    try:
        return to_bool(value)
    except ValueError:
        return None


def is_same(value: Any, option: Any) -> bool:
    """Compare a value with an option of a widget, where the type does not matter.

    For example, True is the same as "ON", 5.0 as "5", and "sine" as "SINE".
    """
    if isinstance(value, bool):
        return is_on(option) is value
    if str(value).casefold() == str(option).casefold():
        return True
    try:
        return float(value) == float(option)
    except (ValueError, TypeError):
        return False


class HCGridLayout(QGridLayout):
    """Places HCwidgets into a Gridlayout.

    This is a 2*columns (columns=1 by default) column grid with the label of the HCWidget in the left
    column and the widget itself in the right column.

    A special case is a HCDoubleSpinComboBox where an additional 3rd
    column is created.
    """

    def __init__(self, HCwidgets: list, offset: int = 0, columns: int = 1) -> None:
        super().__init__()
        has_double_spin = any(isinstance(w, HCDoubleSpinComboBox) for w in HCwidgets)
        width = 3 if has_double_spin else 2

        for i, w in enumerate(HCwidgets):
            col = i % columns
            row = i // columns
            self.addWidget(w.label, row + offset, 0 + col * width)
            if isinstance(w, HCDoubleSpinComboBox):
                self.addWidget(w.spin, row + offset, 1 + col * width)
                self.addWidget(w.combo, row + offset, 2 + col * width)
            else:
                self.addWidget(w, row + offset, 1 + col * width)

        # free space goes below the widgets, not between them
        self.setRowStretch(self.rowCount(), 1)


class HCMixin(BorderMixin):
    """Connect a Qt element to a setting or command in the app.

    This mixin sets the app, instrument, and parameter values; connects to
    the app; and defines an hc_update function. The hc_update function
    still needs to be overwritten to connect to the actual widget
    since there might be custom code needed to do this.

    HCwidgets generally inherit from this class.

    The widget is greyed out while the instrument is offline. A red border shows that
    a value was not set, and an orange one that an alarm of the parameter is active. The
    tooltip has the reason.

    Any parameter listed here will be automatically added to the app's
    auto_update list

    Parameters
    ----------
    app
       The main app
    instrument
       The name of the instrument
    parameter
       The name of the parameter
    label
       The text next to the widget, None for the name from :meth:`.App.set_name`
    auto_update
       Should the variable be added to the auto_update function. Set this
       to `False` in case you want to run this on a different schedule. In this
       case you need to create your own timer though and call the appropiate
       update function.
    """

    # types of values that this widget can never show
    unsuitable_types: tuple = ()
    # the unit for the widget, None for the one of the parameter
    unit: str | None = None
    # the unit is added to the name, for widgets that cannot show it with the value
    unit_in_name = False

    def __init__(self, **kwargs) -> None:
        app = kwargs.pop("app")
        instrument = kwargs.pop("instrument")
        parameter = kwargs.pop("parameter")
        auto_update = kwargs.pop("auto_update", True)

        self._visible = app.is_parameter(instrument, parameter)

        label = kwargs.pop("label", "")
        label_align = kwargs.pop("label_align", "center")
        self._colon = kwargs.pop("colon", True)
        # no text of its own: use the name of the parameter
        self._uses_name = label is None
        if label is None:
            label = app.get_name(instrument, parameter)
        label = self._label_text(label)

        for arg in [app, instrument, parameter]:
            if arg is None:
                logger.error(
                    f"Widget '{label}' does not get correct arguments (app, instrument, parameter)"
                )

        self.app = app
        self.instrument = instrument
        self.parameter = parameter
        self.widget_hooks = []
        self.return_set_value = False
        self._unusable = None  # why the last value could not be shown
        self._offline = None  # reasons that are shown in the tooltip
        self._not_set = None
        self._last_value = None
        self._has_value = False  # nothing was shown yet
        self._own_enabled = True
        self._own_tooltip = ""

        # AUTO-REGISTER: Register this parameter with ValidatedControl if active
        if hasattr(app, "_register_widget_parameter"):
            # Determine access pattern based on widget type
            access = self._infer_access_pattern()
            app._register_widget_parameter(
                instrument, parameter, param_type="parameter", access=access
            )

        super().__init__(**kwargs)

        self.name = label
        self.label = QLabel(label)

        if label_align == "right":
            self.label.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignRight
                | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
        elif label_align == "left":
            self.label.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
        elif label_align == "center":
            self.label.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignCenter
                | QtCore.Qt.AlignmentFlag.AlignVCenter
            )

        if self._visible:
            # connect to app
            self.app.add_widget(self.instrument, self.parameter, self)
            if auto_update:
                self.app.add_auto_update_instrument_parameter(instrument, parameter)
            self.update_state()
            if QtCore.QCoreApplication.instance() is not None:
                # later, since the program can still add hooks
                QtCore.QTimer.singleShot(0, self._check_type)
        else:
            # put parameter on list to skip when auto-updating
            self.app.add_skip_update_instrument_parameter(
                self.instrument, self.parameter
            )
            self.hide_missing()

    def _label_text(self, name: str) -> str:
        return f"{name}: " if self._colon and name else name

    def update_name(self) -> None:
        """Show a new name of the parameter, if the widget has no label of its own."""
        if self._uses_name:
            name = self.app.get_name(self.instrument, self.parameter)
            unit = self.get_unit() if self.unit_in_name else ""
            self.name = self._label_text(f"{name} [{unit}]" if unit else name)
            self.label.setText(self.name)

    def update_description(self) -> None:
        """Use the name, unit, limits, and choices that are known for the parameter.

        The App calls this if one of them changes, for example since a remote
        instrument connects. What was set for the widget itself is kept.
        """
        self.update_name()

    def _is_converted(self) -> bool:
        """Return True if a hook of the widget can change the unit or type."""
        return not all(keeps_unit(hook) for hook in self.widget_hooks)

    def get_unit(self) -> str:
        """Return the unit to show, or an empty text."""
        if self.unit is not None:
            return self.unit
        if self._is_converted():
            return ""
        unit = self.app.get_unit(self.instrument, self.parameter)
        # the label can already have it
        if f"[{unit}]" in self.name or f"({unit})" in self.name:
            return ""
        return unit

    def _check_type(self) -> None:
        """Log an error if the widget can never show the values of the parameter."""
        if self._is_converted() or self.app.has_hooks(self.instrument, self.parameter):
            return
        value_type = self.app.get_parameter_description(
            self.instrument, self.parameter
        ).type
        if value_type in self.unsuitable_types:
            self._cannot_show(f"values of the type {value_type.__name__}")

    def _cannot_show(self, what: str) -> None:
        if self._unusable != what:
            self._unusable = what
            logger.error(
                f"The {type(self).__name__} for '{self.instrument}:{self.parameter}' "
                f"cannot show {what}"
            )

    # What is shown around the value: offline, not set, alarm

    def setEnabled(self, enabled: bool) -> None:
        """Called by the program. The widget is always disabled while offline."""
        self._own_enabled = enabled
        self._apply_enabled(enabled and self._offline is None)

    def setDisabled(self, disabled: bool) -> None:
        """The opposite of :meth:`setEnabled`."""
        self.setEnabled(not disabled)

    def setToolTip(self, text: str) -> None:
        """Called by the program. Problems are added to this text."""
        self._own_tooltip = text
        self.update_state()

    def _apply_enabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)

    def _apply_tooltip(self, text: str) -> None:
        super().setToolTip(text)

    def is_edited(self) -> bool:
        """Return True if the user typed something that was not sent yet."""
        return False

    def discard_edit(self) -> None:
        """Forget what the user typed, but did not send yet."""

    def update_state(self) -> None:
        """Show if the instrument is offline, a value was not set, or an alarm.

        The App calls this if the instrument comes online or is lost, and for alarms.
        """
        offline = None
        if self.parameter != "ONLINE" and not self.app.is_available(self.instrument):
            offline = f"'{self.instrument}' is offline"
        if offline != self._offline:
            self._offline = offline
            if offline is not None:
                # it would be sent when the widget loses the focus
                self.discard_edit()
            self.label.setEnabled(offline is None)
            self._apply_enabled(self._own_enabled and offline is None)

        alarms = [
            f"Alarm: {alarm.condition}"
            for alarm in self.app.alarm_manager.get_active(
                self.instrument, self.parameter
            )
        ]
        color = None
        if self._not_set is not None:
            color = ERROR_COLOR
        elif alarms:
            color = ALARM_COLOR
        self.set_border(color)
        lines = [self._own_tooltip, offline, self._not_set, *alarms]
        self._apply_tooltip("\n".join(line for line in lines if line))

    def _show_result(self, result: Result) -> None:
        """Show if the value of the user was not set."""
        self._not_set = result.text if result.is_problem else None
        if result.is_problem:
            logger.error(result.text)
        self.update_state()

    def send_value(self, value: Any) -> None:
        """Set the parameter to a value of the user. The widget shows if this fails."""
        self.app.set_instrument_parameter(
            self.instrument, self.parameter, value, on_result=self._show_result
        )

    def hide_missing(self) -> None:
        """Hide the widget, since the instrument does not have the parameter."""
        logger.info(
            f"widget for {self.instrument}:{self.parameter} does not exist, hiding it."
        )
        self._visible = False
        self.label.hide()
        self.hide()

    def _infer_access_pattern(self) -> str:
        """Infer if this widget reads, writes, or both based on widget type.

        Returns
        -------
        str
            'read', 'write', or 'read_write'
        """
        # Read-only widgets (display only)
        read_only_widgets = ("HCLabel", "HCFixedLabel", "HCOnOffIndicator")
        if self.__class__.__name__ in read_only_widgets:
            return "read"

        # Write-only widgets (rare, mostly unused)
        # Currently we don't have any widgets that are write-only

        # Most widgets can both read and write
        return "read_write"

    def add_widget_hook(self, function: Callable[[Any], Any]):
        """Add a hook function to be called when a value in a widgets gets updated from app._data."""

        self.widget_hooks.append(function)
        self.update_description()

    def hc_update(self):
        """Get the HC widget parameter value from the instrument and apply hooks to that value.

        When this function finishes running it calls the widget_update function which should be
        written for each HC widget. If this function has not been defined the default widget_update
        function raises an AttributeError.
        """

        self.update_state()

        # Don't update an HC widget if the focus is on the widget, since the user could be
        # typing. But a widget can have the focus from the start, so it always shows the
        # first value. This does not apply to HCOnOffButtons
        if (
            hasattr(self, "hasFocus")
            and self.hasFocus()
            and (self._has_value or self.is_edited())
            and self.__class__.__name__ != "HCOnOffButton"
        ):
            logger.debug(f"'{self.name}' has focus, not updating")
            return

        value = self.app.get_instrument_parameter(
            self.instrument, self.parameter, return_set_value=self.return_set_value
        )
        if self._not_set is not None and is_change(self._last_value, value):
            # the instrument has a new value, so the failed one is old
            self._not_set = None
            self.update_state()
        self._last_value = value
        if value is None and self._has_value:
            # there was one, but the instrument now sends something else
            self.show_unknown()
        value = call_hooks(self.widget_hooks, value)

        if value is None:
            logger.debug(f"No value for '{self.instrument}:{self.parameter}'")
            return

        self._has_value = True
        # every HCwidget has the following function to update itself.
        try:
            self.widget_update(value)
        except (ValueError, TypeError, OverflowError):
            self._cannot_show(
                f"a value of the type {type(value).__name__}: {value!r:.80}"
            )
            self.show_unknown()
        else:
            self._unusable = None

    def show_unknown(self) -> None:
        """Show that the value is not known, or that the widget cannot display it."""

    def widget_update(self, value):
        raise AttributeError(
            f"HC widget for instrument {self.instrument}, parameter {self.parameter} "
            f"needs to define a widget_update function"
        )


class HCLabel(HCMixin, QLabel):
    """A simple indicator widget for a label (QLabel) and a value (QLabel).

    Parameters
    ----------
    unit
        The unit, or None for the one of the parameter. Use "" for no unit
    use_prefix
        Use, e.g., "mV" for small values. With None, this depends on the unit, see
        :func:`~.widget_state.format_value`
    min_width
        The number of characters to keep room for. The label is as wide as this many
        digits, or as the widest text it showed, so that widgets next to it do not
        move when a value gets another digit
    """

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None = None,
        unit: str | None = None,
        use_prefix: bool | None = None,
        label_align: str = "left",
        min_width: int = 10,
        auto_update=True,
    ) -> None:
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            auto_update=auto_update,
        )
        self.unit = unit
        self.use_prefix = use_prefix
        self.min_width = min_width
        self._widest = 0  # the widest size hint, in pixels, of the texts shown
        self.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

    def widget_update(self, value) -> None:
        self.setText(value)

    def setText(self, text: Any) -> None:
        self._show_text(format_value(text, self.get_unit(), self.use_prefix))

    def _show_text(self, text: str) -> None:
        if self.min_width:
            text = text.rjust(self.min_width)
        super().setText(text)
        self._widest = max(self._widest, super().sizeHint().width())

    def _room(self, hint: QSize) -> QSize:
        """``hint`` with room for the widest text and for ``min_width`` digits."""
        margins = self.contentsMargins()
        digits = (
            self.fontMetrics().horizontalAdvance("0" * self.min_width)
            + margins.left()
            + margins.right()
            + 2 * self.margin()
        )
        return QSize(max(hint.width(), self._widest, digits), hint.height())

    def sizeHint(self) -> QSize:
        return self._room(super().sizeHint())

    def minimumSizeHint(self) -> QSize:
        return self._room(super().minimumSizeHint())

    def show_unknown(self) -> None:
        self._show_text("unknown")


class HCLineEdit(HCMixin, DigitStepMixin, QLineEdit):
    """A simple control widget with a label (QLabel) and an input box (QLineEdit).

    If the text is a number, the left and right keys select a digit and the
    up and down keys change it. The new value is sent on Enter or when the
    widget loses the focus.

    Parameters
    ----------
    return_set_value
        If True, retain the input in the HCLinEdit; if False, periodiccaly update
        the input with the parameter readout
    validator
        A QValidator object to be used to validate the lineedit input. The default is
        a number, unless the parameter is a text. Use None to accept everything
    """

    unsuitable_types = (dict, np.ndarray)
    unit_in_name = True

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None = None,
        label_align: str = "left",
        return_set_value: bool = False,
        default_txt: str = "----",
        validator="default",
        auto_update=True,
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            auto_update=auto_update,
        )

        self._default_validator = validator == "default"
        self.validator = QDoubleValidator() if self._default_validator else validator
        self.return_set_value = return_set_value

        if self.validator is not None:
            self.setValidator(self.validator)

        self.setText(default_txt)

        self._setup_digit_steps(self)
        self.editingFinished.connect(self.value_change)
        self.update_description()

    def update_description(self) -> None:
        super().update_description()
        if self._default_validator:
            description = self.app.get_parameter_description(
                self.instrument, self.parameter
            )
            self.validator = None if description.type is str else QDoubleValidator()
            self.setValidator(self.validator)

    def is_edited(self) -> bool:
        return self.isModified()

    def discard_edit(self) -> None:
        self.setModified(False)

    def show_unknown(self) -> None:
        self.setText("unknown")

    def _step_digit(self, steps: int) -> None:
        text = step_text(self.text(), self._digit, steps)
        validator = self.validator
        if validator is not None:
            state = validator.validate(text, 0)[0]
            if state != QValidator.State.Acceptable:
                self._highlight_digit()
                return
        self.setText(text)
        self.setModified(True)
        self._highlight_digit()

    def _remove_padding(self) -> None:
        modified = self.isModified()
        self.setText(strip_padding(self.text()))
        self.setModified(modified)

    def value_change(self) -> None:
        # https://forum.qt.io/topic/105335/qlineedit-editingfinished-called-twice-if-press-enter-key-actual-bug/8
        # Ignore second signal.
        # seems to be fixed in newer version, so we might be able to remove this eventually
        if not self.isModified():
            return
        self.setModified(False)

        value = self.text()
        if self._digit is not None:
            value = strip_padding(value)
        self.send_value(value)

    def widget_update(self, value) -> None:
        if isinstance(value, self.unsuitable_types):
            raise TypeError
        self.setText(str(value))


class UserEditMixin(DigitStepMixin):
    """Tell edits by the user from values set by the program in a Qt spin box.

    The left and right keys select a digit, and all steps then change this
    digit, see :class:`~.digit_steps.DigitStepMixin`.

    The default range is wide, since Qt's own default (0 to 99) silently
    changes any value outside of it.
    """

    DEFAULT_LIMIT = 1_000_000_000

    def _setup_user_edits(self) -> None:
        self._edited = False
        # why the value of the instrument cannot be shown, and the text for it
        self._out_of_range = None
        self._shown_text = None
        self._own_limits = [False, False]
        self._own_suffix = False
        self._set_limits(None, None)
        self.lineEdit().textEdited.connect(self._mark_edited)
        self._setup_digit_steps(self.lineEdit())

    def setMinimum(self, minimum) -> None:
        """Set the smallest value, instead of the limit of the parameter."""
        self._own_limits[0] = True
        super().setMinimum(minimum)

    def setMaximum(self, maximum) -> None:
        """Set the largest value, instead of the limit of the parameter."""
        self._own_limits[1] = True
        super().setMaximum(maximum)

    def setRange(self, minimum, maximum) -> None:
        """Set both limits, instead of the ones of the parameter."""
        self.setMinimum(minimum)
        self.setMaximum(maximum)

    def setSuffix(self, suffix: str) -> None:
        """Set the text after the value, instead of the unit of the parameter."""
        self._own_suffix = True
        super().setSuffix(suffix)

    def _set_limits(self, minimum: float | None, maximum: float | None) -> None:
        """Use the limits of the parameter, unless the program has set others."""
        limit = self.DEFAULT_LIMIT
        minimum = -limit if minimum is None else max(-limit, min(minimum, limit))
        maximum = limit if maximum is None else max(-limit, min(maximum, limit))
        if isinstance(self, QSpinBox):
            minimum, maximum = math.ceil(minimum), math.floor(maximum)
        if not self._own_limits[0]:
            super().setMinimum(minimum)
        if not self._own_limits[1]:
            super().setMaximum(maximum)

    def _set_unit(self, unit: str) -> None:
        if not self._own_suffix:
            super().setSuffix(f" {unit}" if unit else "")

    def _mark_edited(self, text: str | None = None) -> None:
        """Called after a step, or with the text for each key of the user."""
        unknown = self._shown_text is not None
        self._out_of_range = None
        self._shown_text = None
        if text is None:
            self._edited = True
            return
        if unknown and not digit_places(text.removesuffix(self.suffix())):
            # start with what was typed into, e.g., "unknown"
            self.lineEdit().setText(re.sub(r"[^0-9.,+-]", "", text))
        # Qt would use the old value for a text that is not a possible value
        self._edited = self.lineEdit().hasAcceptableInput()

    def is_edited(self) -> bool:
        return self._edited

    def discard_edit(self) -> None:
        self._edited = False

    def stepBy(self, steps: int) -> None:
        """Called by Qt for the arrow buttons, the arrow keys and the mouse wheel."""
        if self._out_of_range is not None:
            logger.warning(
                f"'{getattr(self, 'name', '')}' cannot be changed in steps from {self._out_of_range}: type a new value"
            )
            return
        old = self.value()
        if self._digit is None:
            super().stepBy(steps)
        else:
            single_step = self.singleStep()
            step = 10.0**self._digit
            self.setSingleStep(step if isinstance(single_step, float) else int(step))
            super().stepBy(steps)
            self.setSingleStep(single_step)
            self._highlight_digit()
        if self.value() != old:
            self._mark_edited()

    def textFromValue(self, value) -> str:
        """Called by Qt. Keeps the selected digit visible if it becomes zero."""
        if getattr(self, "_shown_text", None) is not None:
            return self._shown_text
        text = super().textFromValue(value)
        digit = getattr(self, "_digit", None)
        return text if digit is None else pad_number(text, digit)

    def _remove_padding(self) -> None:
        self.lineEdit().setText(self.textFromValue(self.value()) + self.suffix())

    def _number_text(self) -> str:
        return self.lineEdit().text().removesuffix(self.suffix())

    def take_edit(self) -> bool:
        """Return True once after the user changed the value."""
        edited, self._edited = self._edited, False
        return edited

    def show_value(self, value) -> None:
        """Display a value from the instrument. This replaces an edit not yet sent."""
        self._edited = False
        if not math.isfinite(value):
            self._show_other_text(str(value), f"cannot display {value}")
        elif not self.minimum() <= value <= self.maximum():
            self._show_other_text(
                f"{value:.6g}",
                f"cannot display {value}, the range is {self.minimum()} to {self.maximum()}",
                max(self.minimum(), min(value, self.maximum())),
            )
        else:
            self._out_of_range = self._shown_text = None
            self.setValue(value)

    def show_unknown(self) -> None:
        self._edited = False
        self._show_other_text("unknown")

    def _show_other_text(self, text: str, problem: str = "", value=None) -> None:
        """Show a text that is not the value of the spin box, which cannot be stepped."""
        if problem and self._out_of_range != text:
            logger.warning(f"'{getattr(self, 'name', '')}' {problem}")
        self._out_of_range = self._shown_text = text
        # this also shows the text
        self.setValue(self.value() if value is None else value)


class _SpinBoxMixin(HCMixin, UserEditMixin):
    """What both spin boxes have in common."""

    unsuitable_types = (dict, np.ndarray)
    show_unknown = UserEditMixin.show_unknown
    is_edited = UserEditMixin.is_edited
    discard_edit = UserEditMixin.discard_edit

    def update_description(self) -> None:
        super().update_description()
        limits = (None, None)
        if not self._is_converted():
            limits = self.app.get_limits(self.instrument, self.parameter)
        self._set_limits(*limits)
        self._set_unit(self.get_unit())


class HCDoubleSpinBox(_SpinBoxMixin, QDoubleSpinBox):
    """A simple control widget with a label (QLabel) and an input box (QDoubleSpinBox).

    A value changed by the user is sent on Enter or when the widget loses the focus.
    """

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None = None,
        label_align="left",
        auto_update=True,
        unit: str | None = None,
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            auto_update=auto_update,
        )

        self._setup_user_edits()
        self.setValue(0)
        self.unit = unit

        self.editingFinished.connect(self.value_change)
        self.update_description()

    def value_change(self) -> None:
        if not self.take_edit():
            return
        # without the digits after the ones that are displayed
        value = float(f"{self.value():.{self.decimals()}f}")
        self.send_value(value)

    def widget_update(self, value) -> None:
        self.show_value(float(value))


class HCPushButton(HCMixin, QPushButton):
    """A simple control widget with a push-button (QPushButton)."""

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str = "",
        label_align: str = "left",
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            text=label,
            auto_update=False,
        )

        self.clicked.connect(self.value_change)

    def value_change(self) -> None:
        self.app.call_instrument_command(
            self.instrument, self.parameter, on_result=self._show_result
        )

    def widget_update(self, value) -> None:
        pass


class HCOnOffButton(HCMixin, QPushButton):
    """A simple control widget with a push-button (QPushButton) with graphical indicators for on/off state.

    One also has the option of (only or additionally) introducing text to indicate
    on-off status.

    Parameters
    ----------
    show_text : bool
        Option to show a text indicator of the on-off status
    show_icon : bool
        Option to show an icon indicator of the on-off status
    text_checked : str
        Text to show when instrument parameter is 'On'
    text_unchecked : str
        Text to show when instrument parameter is 'Off'
    icon_checked : str
        Icon to show when instrument parameter is 'On'
    icon_unchecked : str
        Icon to show when instrument parameter is 'Off'
    """

    unsuitable_types = (dict, np.ndarray)

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str = "",
        label_align: str = "left",
        show_text: bool = True,
        show_icon: bool = False,
        text_checked: str = "On",
        text_unchecked: str = "Off",
        text_pretext: str = "",
        icon_checked: str = "button-power-on.svg",
        icon_unchecked: str = "button-power-off.svg",
        show_set_text: bool = False,
        auto_update=True,
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            colon=False,
            auto_update=auto_update,
        )

        self.show_icon = show_icon
        self.show_text = show_text
        self.show_set_text = show_set_text

        if self.show_icon:
            self.icon_checked = load_icon(icon_checked)
            self.icon_unchecked = load_icon(icon_unchecked)
            self.icon_unknown = load_icon("button-power-unknown.svg")

        if self.show_text:
            self.text_checked = f"{text_pretext} {text_checked}"
            self.text_unchecked = f"{text_pretext} {text_unchecked}"
            self.text_unknown = f"{text_pretext} Unknown"

        self.clicked.connect(self.value_change)
        self.setCheckable(False)

        # set default to unkown state
        if self.show_icon:
            self.setIcon(self.icon_unknown)
        if self.show_text:
            self.setText(self.text_unknown)

    def sizeHint(self) -> QSize:  # noqa: N802
        """Room for the wider of the texts for on and off, so that it keeps its width."""
        hint = super().sizeHint()
        if self.show_text:
            for text in (self.text_checked, self.text_unchecked):
                hint = hint.expandedTo(self._size_for(text))
        return hint

    def _size_for(self, text: str) -> QSize:
        """The size hint of the button with another text, as QPushButton finds it."""
        option = QStyleOptionButton()
        self.initStyleOption(option)
        width = height = 0
        if not option.icon.isNull():
            width += option.iconSize.width() + 4
            height = option.iconSize.height()
        size = self.fontMetrics().size(QtCore.Qt.TextFlag.TextShowMnemonic, text)
        width += size.width()
        height = max(height, size.height())
        option.text = text
        option.rect.setSize(QSize(width, height))
        return self.style().sizeFromContents(
            QStyle.ContentsType.CT_PushButton, option, QSize(width, height), self
        )

    def set_btn_state(self, value):
        """Change the icon and/or text display."""
        state = is_on(value)
        if self.show_icon:
            self.setIcon(
                self.icon_unknown
                if state is None
                else self.icon_checked
                if state
                else self.icon_unchecked
            )
        if self.show_text:
            self.setText(
                self.text_unknown
                if state is None
                else self.text_checked
                if state
                else self.text_unchecked
            )

    def value_change(self) -> None:
        """Change value to opposite of current value.

        As long as the value is not known, the button only turns off.
        """
        value = self.app.get_instrument_parameter(self.instrument, self.parameter)
        if value is None:
            read, settable, _ = self.app.get_instrument_parameters_and_commands(
                self.instrument
            )
            if self.parameter in settable and self.parameter not in read:
                # there will never be a readback, use the last value we sent
                value = self.app.get_instrument_parameter(
                    self.instrument, self.parameter, return_set_value=True
                )
        state = is_on(value)
        if state is None:
            logger.warning(
                f"The state of '{self.instrument}:{self.parameter}' is not known, turning it off"
            )
            new_value = False
        else:
            new_value = not state
        self.send_value(new_value)
        if self.show_set_text:
            self.set_btn_state(new_value)

    def show_unknown(self) -> None:
        if not self.show_set_text:
            self.set_btn_state(None)

    def widget_update(self, value):
        if not self.show_set_text:
            self.set_btn_state(value)
            if is_on(value) is None:
                raise ValueError


class HCOnOffIndicator(HCMixin, QLabel):
    """A simple control widget with a label (QLabel) image or text that indicates on/off state.

    Parameters
    ----------
    show_text : bool
        Option to show a text indicator of the on-off status; if show_text is
        True, the show_icon option will be ignored
    show_icon : bool
        Option to show an icon indicator of the on-off status
    text_checked : str
        Text to show when instrument parameter is 'On'
    text_unchecked : str
        Text to show when instrument parameter is 'Off'
    icon_checked : str
        Icon to show when instrument parameter is 'On'
    icon_unchecked : str
        Icon to show when instrument parameter is 'Off'
    tooltip : str
        Optional text to be displayed when mousing over the indicator
    """

    unsuitable_types = (dict, np.ndarray)

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str = "",
        label_align: str = "left",
        show_text: bool = False,
        show_icon: bool = False,
        text_checked: str = "On",
        text_unchecked: str = "Off",
        icon_checked: str = "on-off-indicator-on.svg",
        icon_unchecked: str = "on-off-indicator-off.svg",
        tooltip: str = "",
        auto_update=True,
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            text=label,
            auto_update=auto_update,
        )

        self.label = QLabel(label)
        self.show_icon = show_icon
        self.show_text = show_text
        self.text_checked = text_checked
        self.text_unchecked = text_unchecked

        self.icon_checked = load_pixmap(icon_checked)
        self.icon_unchecked = load_pixmap(icon_unchecked)
        self.icon_unknown = load_pixmap("on-off-indicator-unknown.svg")

        # set default to unkown state
        if self.show_icon:
            self.setPixmap(self.icon_unknown)
        if self.show_text:
            self.setText("unknown")

        self.setMouseTracking(True)
        self.setToolTip(tooltip)

        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        if self.show_icon and not self.show_text:
            return QtCore.QSize(10, 20)
        return super().sizeHint()

    def set_state(self, value):
        """Change the icon and/or text display."""
        state = is_on(value)
        if self.show_icon:
            self.setPixmap(
                self.icon_unknown
                if state is None
                else self.icon_checked
                if state
                else self.icon_unchecked
            )
        if self.show_text:
            self.setText(
                "unknown"
                if state is None
                else self.text_checked
                if state
                else self.text_unchecked
            )

    def show_unknown(self) -> None:
        self.set_state(None)

    def widget_update(self, value):
        self.set_state(value)
        if is_on(value) is None:
            raise ValueError


class HCComboBox(HCMixin, QComboBox):
    """A simple control widget with a label (QLabel) and an input box (QComboBox).

    Parameters
    ----------
    items : list
        List of options to be place in the HCComboBox, or None for the choices of the
        parameter
    lookuptable : dict
        An optional table that can be used to convert the items in the HCComboBox
        into values to be sent to the instrument
    """

    unsuitable_types = (dict, np.ndarray)

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None = None,
        items: list | None = None,
        label_align: str = "left",
        lookuptable: dict | None = None,
        upper: bool = False,
        auto_update=True,
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            auto_update=auto_update,
        )
        self._uses_choices = items is None
        self.items = []
        self.upper = upper
        # for a value that is not in the list
        self.setPlaceholderText("unknown")
        if items is not None:
            self._set_items(items)
        self.update_description()

        self.lookuptable = lookuptable
        if self.lookuptable is not None:
            self.inverse_lookuptable = {
                value: key for key, value in lookuptable.items()
            }

        # only emitted for a choice by the user, not for updates by the program
        self.activated.connect(self.value_change)

    def update_description(self) -> None:
        super().update_description()
        if not self._uses_choices:
            return
        description = self.app.get_parameter_description(
            self.instrument, self.parameter
        )
        choices = [str(choice) for choice in description.choices]
        if not choices and description.type is bool:
            choices = ["Off", "On"]
        if choices and choices != self.items:
            self._set_items(choices)

    def _check_type(self) -> None:
        super()._check_type()
        if not self.items and self.app.parameters_known(self.instrument):
            logger.error(
                f"The HCComboBox for '{self.instrument}:{self.parameter}' needs items, "
                "since the driver does not declare choices"
            )

    def _set_items(self, items: list) -> None:
        self.items = list(items)
        self.clear()
        self.addItems(self.items)
        self.setCurrentIndex(0)

    def show_unknown(self) -> None:
        self.setCurrentIndex(-1)

    def value_change(self) -> None:
        value = self.currentText()
        if self.upper:
            value = value.upper()
        if self.lookuptable:
            value = self.lookuptable[value]
        self.send_value(value)

    def widget_update(self, value) -> None:
        if self.lookuptable:
            for item, sent in self.lookuptable.items():
                if is_same(value, sent):
                    value = item
                    break
        for item in self.items:
            if is_same(value, item):
                self.setCurrentText(item)
                return
        raise ValueError(f"{value!r} is not in the list")


class _UnitSpinBox(BorderMixin, UserEditMixin, QDoubleSpinBox):
    """The input box of a HCDoubleSpinComboBox."""

    def __init__(self):
        super().__init__()
        self._setup_user_edits()


class HCDoubleSpinComboBox(HCMixin):
    """A simple control widget with a label (QLabel) and two input boxes (QSpinBox, QComboBox).

    Choosing another unit only changes how the value is displayed. A value
    changed by the user is sent on Enter or when the input box loses the focus.

    Parameters
    ----------
    units : dict
        A dictionary with keys that are units (str) and values that are the corresponding
        scale factors (float) to convert to the fundamental unit
    """

    unsuitable_types = (dict, np.ndarray)

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None,
        units: dict[str, float],
        label_align: str = "left",
        auto_update=True,
    ):
        self.spin = _UnitSpinBox()
        self.combo = QComboBox()
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            auto_update=auto_update,
        )

        self.units = units
        # last value in the fundamental unit, None as long as it is not known
        self._value = None

        # Set combobox values
        self.combo.addItems(self.units.keys())

        self.spin.editingFinished.connect(self.value_change)
        self.combo.currentIndexChanged.connect(self.show_in_unit)

    # this is not a widget itself, so everything is passed on to the input boxes

    def _apply_enabled(self, enabled: bool) -> None:
        self.spin.setEnabled(enabled)
        self.combo.setEnabled(enabled)

    def _apply_tooltip(self, text: str) -> None:
        self.spin.setToolTip(text)
        self.combo.setToolTip(text)

    def set_border(self, color: str | None) -> None:
        """Show a border around the number."""
        self.spin.set_border(color)

    def hasFocus(self) -> bool:
        return self.spin.hasFocus() or self.combo.hasFocus()

    def is_edited(self) -> bool:
        return self.spin.is_edited()

    def discard_edit(self) -> None:
        self.spin.discard_edit()

    def show_unknown(self) -> None:
        self._value = None
        self.spin.show_unknown()

    def hide(self) -> None:
        """Hide both input boxes, since this is not a widget itself."""
        self.spin.hide()
        self.combo.hide()

    def value_change(self) -> None:
        if not self.spin.take_edit():
            return
        self._value = self.spin.value() * self.units[self.combo.currentText()]
        self.send_value(self._value)

    def show_in_unit(self) -> None:
        """Display the last known value in the selected unit."""
        if self._value is not None:
            self.spin.show_value(self._value / self.units[self.combo.currentText()])

    def widget_update(self, value) -> None:
        self._value = float(value)
        self.show_in_unit()


class HCSpinBox(_SpinBoxMixin, QSpinBox):
    """A simple control widget with a label (QLabel) and an input box (QSpinBox).

    A step (arrows or mouse wheel) is sent at once, a typed value on Enter or
    when the widget loses the focus.
    """

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None = None,
        label_align: str = "left",
        auto_update=True,
        unit: str | None = None,
    ):
        super().__init__(
            app=app,
            instrument=instrument,
            parameter=parameter,
            label=label,
            label_align=label_align,
            auto_update=auto_update,
        )

        self._setup_user_edits()
        self.unit = unit
        self.editingFinished.connect(self.value_change)
        self.update_description()

    def stepBy(self, steps: int) -> None:
        super().stepBy(steps)
        self.value_change()

    def value_change(self) -> None:
        if not self.take_edit():
            return
        value = self.value()
        self.send_value(value)

    def widget_update(self, value) -> None:
        # an integer can be reported as, e.g., "5.0" or "1E+3"
        value = float(value)
        self.show_value(round(value) if math.isfinite(value) else value)


class HCHeader(QLabel):
    """Display an image as a header."""

    def __init__(self, icon_name):
        super().__init__()
        self.setPixmap(load_pixmap(icon_name))
        self.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignHCenter
        )


class HCFixedLabel(HCMixin, QLabel):
    """A simple control widget with a label (QLabel) that fixes its width to the given initial string.

    The initial string needs to be as long as the longest value, including the
    unit, e.g. "00.00 V". The unit has to be given separately, too.
    """

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        init_label: str = "",
        unit: str = "",
        use_prefix: bool | None = None,
        color: str = None,
        fontsize: int = 18,
        bold: bool = False,
        label_align: str = "center",
        auto_update=True,
    ):
        super().__init__(
            app=app, instrument=instrument, parameter=parameter, auto_update=auto_update
        )

        self.unit = unit
        self.use_prefix = use_prefix

        super().setText(f"{init_label}")

        font = QFont()
        font.setPointSize(fontsize)
        font.setBold(bold)
        self.setFont(font)

        fm = QFontMetrics(self.font())
        self.setFixedWidth(fm.horizontalAdvance(init_label))

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if color is not None:
            self.setStyleSheet(
                f"color: white;background-color:{color}; padding: 5px;border: 1px solid black;"
            )

        # Align the label
        if label_align == "right":
            self.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignRight
                | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
        elif label_align == "left":
            self.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
        elif label_align == "center":
            self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

    def widget_update(self, value) -> None:
        self.setText(value)

    def setText(self, text: Any) -> None:
        super().setText(format_value(text, self.unit, self.use_prefix))

    def show_unknown(self) -> None:
        super().setText("unknown")
