"""Qt widgets that are well integrate with Hardware Control.

Here you will find versions of Qt widgets, such as QLabel, QPushButton, etc.
that can be connected to a certain instrument parameter and automatically be
updated.

This module also provides some more additional widgets that do not
have equivalent ones in Qt directly.
"""

from collections.abc import Callable
from importlib import resources
import logging
import math
from typing import Any

from PyQt6.QtWidgets import (
    QGridLayout,
    QPushButton,
    QLabel,
    QLineEdit,
    QComboBox,
    QDoubleSpinBox,
    QSpinBox,
    QSizePolicy,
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

from ...base.hooks import call_hooks
from ...base.parameter import to_bool
from .digit_steps import DigitStepMixin, pad_number, step_text, strip_padding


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


def convert_prefix(value: str, decimals: int = 3) -> list[str]:
    """Handle units prefix conversions."""
    try:
        if isinstance(value, bool):
            return [str(value), ""]
        value = float(value)
    except (TypeError, ValueError):
        return [str(value), ""]
    if abs(value) < 1e-9:
        return [f"{round(value * 1e12, decimals)}", "p"]
    if abs(value) < 1e-6:
        return [f"{round(value * 1e9, decimals)}", "n"]
    if abs(value) < 1e-3:
        return [f"{round(value * 1e6, decimals)}", "µ"]
    if abs(value) < 1:
        return [f"{round(value * 1e3, decimals)}", "m"]
    if abs(value) < 1e3:
        return [f"{round(value, decimals)}", ""]
    if abs(value) < 1e6:
        return [f"{round(value * 1e-3, decimals)}", "k"]
    if abs(value) < 1e9:
        return [f"{round(value * 1e-6, decimals)}", "M"]
    if abs(value) < 1e12:
        return [f"{round(value * 1e-9, decimals)}", "G"]
    return [f"{value}", ""]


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


class HCMixin:
    """Connect a Qt element to a setting or command in the app.

    This mixin sets the app, instrument, and parameter values; connects to
    the app; and defines an hc_update function. The hc_update function
    still needs to be overwritten to connect to the actual widget
    since there might be custom code needed to do this.

    HCwidgets generally inherit from this class.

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
            self.name = self._label_text(
                self.app.get_name(self.instrument, self.parameter)
            )
            self.label.setText(self.name)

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

    def hc_update(self):
        """Get the HC widget parameter value from the instrument and apply hooks to that value.

        When this function finishes running it calls the widget_update function which should be
        written for each HC widget. If this function has not been defined the default widget_update
        function raises an AttributeError.
        """

        # Don't update an HC widget if the focus is on the widget (if the widget has a focus)
        # This does not apply to HCOnOffButtons
        if (
            hasattr(self, "hasFocus")
            and self.hasFocus()
            and self.__class__.__name__ != "HCOnOffButton"
        ):
            logger.debug(f"'{self.name}' has focus, not updating")
            return

        value = self.app.get_instrument_parameter(
            self.instrument, self.parameter, return_set_value=self.return_set_value
        )
        value = call_hooks(self.widget_hooks, value)

        if value is None:
            logger.warning(
                f"Widget update for '{self.instrument}:{self.parameter}' failed."
            )
            return

        # every HCwidget has the following function to update itself.
        self.widget_update(value)

    def widget_update(self, value):
        raise AttributeError(
            f"HC widget for instrument {self.instrument}, parameter {self.parameter} "
            f"needs to define a update_widget function"
        )


class HCLabel(HCMixin, QLabel):
    """A simple indicator widget for a label (QLabel) and a value (QLabel)."""

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None = None,
        unit: str = "",
        use_prefix: bool = True,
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
            text="",
            auto_update=auto_update,
        )
        self.unit = unit
        self.use_prefix = use_prefix
        self.min_width = min_width

    def widget_update(self, value) -> None:
        self.setText(value)

    def setText(self, text: str) -> None:
        if self.unit:
            if self.use_prefix:
                text, prefix = convert_prefix(text)
                text = f"{text} {prefix}{self.unit}"
            else:
                try:
                    text = f"{float(text):.3g} {self.unit}"
                except (TypeError, ValueError):
                    text = f"{text} {self.unit}"
        else:
            text = str(text)
        if self.min_width:
            text = text.rjust(self.min_width)
        super().setText(text)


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
        A QValidator object to be used to validate the lineedit input
    """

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

        if validator == "default":
            self.validator = QDoubleValidator()
        else:
            self.validator = validator
        self.return_set_value = return_set_value

        if self.validator is not None:
            self.setValidator(self.validator)

        self.setText(default_txt)

        self._setup_digit_steps(self)
        self.editingFinished.connect(self.value_change)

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
        self.app.set_instrument_parameter(self.instrument, self.parameter, value)

    def widget_update(self, value) -> None:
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
        self.setRange(-self.DEFAULT_LIMIT, self.DEFAULT_LIMIT)
        self._edited = False
        self._out_of_range = None
        self.lineEdit().textEdited.connect(self._mark_edited)
        self._setup_digit_steps(self.lineEdit())

    def _mark_edited(self) -> None:
        self._edited = True
        self._out_of_range = None

    def stepBy(self, steps: int) -> None:
        """Called by Qt for the arrow buttons, the arrow keys and the mouse wheel."""
        if self._out_of_range is not None:
            logger.warning(
                f"'{getattr(self, 'name', '')}' does not show the value of the instrument, {self._out_of_range}: type a new value instead of changing it in steps"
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
        text = super().textFromValue(value)
        digit = getattr(self, "_digit", None)
        return text if digit is None else pad_number(text, digit)

    def _remove_padding(self) -> None:
        self.lineEdit().setText(self.textFromValue(self.value()))

    def take_edit(self) -> bool:
        """Return True once after the user changed the value."""
        edited, self._edited = self._edited, False
        return edited

    def show_value(self, value) -> None:
        """Display a value from the instrument. This replaces an edit not yet sent."""
        self._edited = False
        if not math.isfinite(value):
            if self._out_of_range != str(value):
                logger.warning(f"'{getattr(self, 'name', '')}' cannot display {value}")
            self._out_of_range = str(value)
            return
        # Qt raises an exception for integers of more than 32 bits
        self.setValue(max(self.minimum(), min(value, self.maximum())))
        outside = not self.minimum() <= value <= self.maximum()
        if outside and str(value) != self._out_of_range:
            logger.warning(
                f"'{getattr(self, 'name', '')}' cannot display {value}, the range is {self.minimum()} to {self.maximum()}"
            )
        self._out_of_range = str(value) if outside else None


class HCDoubleSpinBox(HCMixin, UserEditMixin, QDoubleSpinBox):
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

        self.editingFinished.connect(self.value_change)

    def value_change(self) -> None:
        if not self.take_edit():
            return
        # without the digits after the ones that are displayed
        value = float(f"{self.value():.{self.decimals()}f}")
        self.app.set_instrument_parameter(self.instrument, self.parameter, value)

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
        self.app.call_instrument_command(self.instrument, self.parameter)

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
        self.app.set_instrument_parameter(self.instrument, self.parameter, new_value)
        if self.show_set_text:
            self.set_btn_state(new_value)

    def widget_update(self, value):
        if not self.show_set_text:
            self.set_btn_state(value)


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

    def widget_update(self, value):
        self.set_state(value)


class HCComboBox(HCMixin, QComboBox):
    """A simple control widget with a label (QLabel) and an input box (QComboBox).

    Parameters
    ----------
    items : list
        List of options to be place in the HCComboBox
    lookuptable : dict
        An optional table that can be used to convert the items in the HCComboBox
        into values to be sent to the instrument
    """

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str | None,
        items: list,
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
        self.items = items
        self.upper = upper

        self.addItems(self.items)
        self.setCurrentText(self.items[0])

        self.lookuptable = lookuptable
        if self.lookuptable is not None:
            self.inverse_lookuptable = {
                value: key for key, value in lookuptable.items()
            }

        # only emitted for a choice by the user, not for updates by the program
        self.activated.connect(self.value_change)

    def value_change(self) -> None:
        value = self.currentText()
        if self.upper:
            value = value.upper()
        if self.lookuptable:
            value = self.lookuptable[value]
        self.app.set_instrument_parameter(self.instrument, self.parameter, value)

    def widget_update(self, value) -> None:
        if self.lookuptable:
            for item, sent in self.lookuptable.items():
                if is_same(value, sent):
                    value = item
                    break
            else:
                logger.error(
                    f"HCComboBox for '{self.parameter}': could not find '{value}' in the lookup table."
                )
        for item in self.items:
            if is_same(value, item):
                self.setCurrentText(item)
                return
        logger.error(
            f"HCComboBox for '{self.parameter}': could not find '{value}' in item list."
        )


class _UnitSpinBox(UserEditMixin, QDoubleSpinBox):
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

    def hide(self) -> None:
        """Hide both input boxes, since this is not a widget itself."""
        self.spin.hide()
        self.combo.hide()

    def value_change(self) -> None:
        if not self.spin.take_edit():
            return
        self._value = self.spin.value() * self.units[self.combo.currentText()]
        self.app.set_instrument_parameter(self.instrument, self.parameter, self._value)

    def show_in_unit(self) -> None:
        """Display the last known value in the selected unit."""
        if self._value is not None:
            self.spin.show_value(self._value / self.units[self.combo.currentText()])

    def widget_update(self, value) -> None:
        # Don't update an HC widget if the focus is on either the combobox or the spinbox
        if self.spin.hasFocus() or self.combo.hasFocus():
            logger.debug(f"'{self.name}' has focus, not updating")
            return

        self._value = float(value)
        self.show_in_unit()


class HCSpinBox(HCMixin, UserEditMixin, QSpinBox):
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
        self.editingFinished.connect(self.value_change)

    def stepBy(self, steps: int) -> None:
        super().stepBy(steps)
        self.value_change()

    def value_change(self) -> None:
        if not self.take_edit():
            return
        value = self.value()
        self.app.set_instrument_parameter(self.instrument, self.parameter, value)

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
    """A simple control widget with a label (QLabel)that fixes its width to the given initial string."""

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        init_label: str = "",
        unit: str = "",
        use_prefix: bool = True,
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

    def setText(self, text: str) -> None:
        if self.unit:
            if self.use_prefix:
                text, prefix = convert_prefix(text)
                text = f"{text} {prefix}{self.unit}"
            else:
                try:
                    text = f"{float(text):.3g} {self.unit}"
                except (TypeError, ValueError):
                    text = f"{text} {self.unit}"
        super().setText(str(text))
