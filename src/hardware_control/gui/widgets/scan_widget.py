"""
.. image:: /images/widgets/scan_widget.png
   :width: 800
   :class: hc-shot
"""

from collections.abc import Callable
import logging
import re
import time
from typing import Any
import warnings

logger = logging.getLogger(__name__)

# Optional GPy dependency for Gaussian Process features
HAS_GP_FEATURES = False
with warnings.catch_warnings():
    # ignore warning in GPy
    # bug report https://github.com/SheffieldML/GPy/issues/950
    warnings.simplefilter("ignore", ResourceWarning)
    try:
        from GPy.kern import Matern32, Bias
        from GPy.models import GPRegression
        from GPy.core.parameterization.priors import Gamma

        HAS_GP_FEATURES = True
    except ImportError:
        logger.info(
            "GPy not available - Gaussian Process optimization features disabled"
        )
    except Exception as e:
        logger.warning(f"Error importing GPy: {e} - Gaussian Process features disabled")

import numpy as np

from PyQt6 import QtCore
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QIcon, QIntValidator
from PyQt6.QtWidgets import (
    QGroupBox,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QLabel,
    QGridLayout,
    QComboBox,
    QRadioButton,
    QFileDialog,
    QSizePolicy,
)

from .hc_widgets import load_pixmap

logger = logging.getLogger(__name__)


def parse_values(text: str) -> list[float]:
    """Return the numbers in a text, which are separated by commas, spaces, or lines."""
    values = [float(x) for x in re.split(r"[,\s]+", text) if x]
    if not np.isfinite(values).all():
        raise ValueError("the values need to be finite numbers")
    return values


def range_values(start: float, end: float, step: float) -> list[float]:
    """Return the values from start to at most end; the step is negative to go down."""
    if not np.isfinite([start, end, step]).all():
        raise ValueError("start, end, and step need to be finite numbers")
    if step == 0:
        raise ValueError("the step is 0")
    steps = (end - start) / step
    if steps < 0:
        raise ValueError(f"a step of {step} does not lead from {start} to {end}")
    # allow for rounding errors, e.g. (0.3 - 0) / 0.1 is a bit less than 3
    number = int(steps + 1e-6) + 1
    return [float(f"{start + i * step:.12g}") for i in range(number)]


class regressor:
    """Object that contains the Gaussian process capability of the scan widget."""

    def __init__(self, x_prescans, y_prescans, stepsize):
        # Intialize GP regressor object with the prescan measurements
        self.x_measured = np.asarray(x_prescans, dtype=float)
        self.y_measured = np.array(y_prescans)
        num_points = int((np.max(self.x_measured) - np.min(self.x_measured)) / stepsize)
        num_points += 1
        self.x_potential = np.linspace(
            np.min(self.x_measured), np.max(self.x_measured), num_points
        )
        # Compute a window (called "delta") for neighbor probabilities calculation
        self.delta = (np.max(self.x_measured) - np.min(self.x_measured)) / len(
            self.x_measured
        )

        # Average of lower 10% of data is baseline of Bias kernel
        if len(set(self.y_measured)) != 1:
            self.mean_training_baseline = np.mean(
                self.y_measured[self.y_measured < np.percentile(self.y_measured, 10)]
            )
        # If all measured y values are the same value, use that value for the baseline
        else:
            self.mean_training_baseline = self.y_measured[0]

        # The kernel
        kernel = Matern32(1) + Bias(1, variance=self.mean_training_baseline)
        kernel.Mat32.variance.set_prior(
            Gamma.from_EV(np.max(self.y_measured), 1000.0), warning=False
        )
        kernel.Mat32.lengthscale.set_prior(Gamma.from_EV(100.0, 100.0), warning=False)

        # The model
        model = GPRegression(
            np.asarray(self.x_measured).reshape(-1, 1),
            np.asarray(self.y_measured).reshape(-1, 1),
            kernel,
        )

        # Force model prediction must go through all points
        model.Gaussian_noise.fix(0.0)
        model.optimize()
        self.model = model
        self.ypred = None
        self.std = None

    def neighbor_probability(self, potential_vals, found_vals, delta):
        """For each element in potential_vals, return a value proportional to the number of nearby points in found_vals.

        Delta is the window that determines what is considered "nearby"."""
        found_vals = found_vals.flatten()  # points already measured
        potential_vals = potential_vals.flatten()  # points that could be measured

        # Create an array of "neighborhoods" around each point that could be measured
        neighbor_lo = potential_vals - delta
        neighbor_hi = potential_vals + delta
        neighborhoods = np.array((neighbor_lo, neighbor_hi)).T
        prob = np.zeros(neighborhoods.shape[0])

        # Sum up the number of points already measured in each neighborhood
        for idx, neighborhood in enumerate(neighborhoods):
            new_prob = (
                (found_vals > neighborhood[0]) & (found_vals < neighborhood[1])
            ).sum()
            prob[idx] = new_prob

        # Sometimes all the points have no "neighbors". In this case, return a probability array of zeros.
        # Otherwise normalize the probability distribution
        if np.count_nonzero(prob) != 0:
            prob /= prob.sum()

        return prob

    def next_query_val(self):
        """Select the best point to measure next in a parameter scan."""
        # Get the predicted y values and standard deviations according to the current model
        ypred, std = self.model.predict((self.x_potential).reshape(-1, 1))
        # Form a normalized probability distribution out of the standard deviations
        pk = std
        pk = np.where(pk < 0, 0, pk)
        if pk.sum() > 0:
            pk /= pk.sum()

        # Artificially deflate probability of choosing a point to measure that has many trained points next to it
        neigh_prob = self.neighbor_probability(
            self.x_potential,
            self.x_measured,
            self.delta,
        ).reshape(-1, 1)
        neigh_prob *= 0.3
        pk -= neigh_prob

        # (By a factor of 2) artificially inflate probability of choosing the higher points in the spectrum
        pk += ypred / ypred.sum()

        # In case 1) all probabilities are zero or 2) a NaN appears in pk, set all the probabilities to the same value
        if np.count_nonzero(pk) == 0 or np.isnan(pk).any():
            pk = np.ones(pk.shape)
            pk /= pk.sum()

        # Set probability of picking a point that is already in the training set to zero
        idx_to_zero = np.isin(self.x_potential, self.x_measured)
        pk[idx_to_zero] = 0

        # Normalize probability distribution...again
        pk = np.where(pk < 0, 0, pk)
        if pk.sum() == 0:
            # nothing stands out: any point that is not measured yet, if there is one
            pk = np.where(idx_to_zero, 0.0, 1.0).reshape(pk.shape)
            if pk.sum() == 0:
                pk = np.ones(pk.shape)
        pk /= pk.sum()

        # Select x value for next query using the probability distribution
        x_query = float(np.random.choice(self.x_potential, p=pk.ravel()))
        self.x_measured = np.append(self.x_measured, x_query).reshape(-1, 1)

    def update_model(self, new_y_val):
        """Update the Gaussian process kernel with newly measured data."""
        self.y_measured = np.append(self.y_measured, new_y_val).reshape(-1, 1)

        # Update training sets
        self.model.set_XY(X=self.x_measured, Y=self.y_measured)
        self.model.optimize()

        # When measuring a new maximum, clear the kernel parameters and restart optimization.
        # Hopefully, this prevents the kernel from freaking out over the fact that the most recent point
        # is so different from the others
        if (
            (self.y_measured[-1] == np.max(self.y_measured))
            & (len(self.y_measured) >= 5)
        ):  # For some reason, GPy doesn't like to do restarts if there are very few points
            self.model.optimize_restarts(num_restarts=20, verbose=False)

        # Most recent Y-prediction and standard deviations
        ypred, std = self.model.predict(self.x_potential.reshape(-1, 1))
        self.ypred = ypred
        self.std = std

        # Update kernel
        # Matern kernel variance prior is centered around the max y value
        self.model.kern.Mat32.variance.set_prior(
            Gamma.from_EV(np.max(self.y_measured), 1000.0), warning=False
        )
        # Average of lower 10% of data is baseline of Bias kernel
        if len(set(self.y_measured.flatten())) != 1:
            self.mean_training_baseline = np.mean(
                self.y_measured[self.y_measured < np.percentile(self.y_measured, 10)]
            )
        # If all measured y values are the same value, use that value for the baseline
        else:
            self.mean_training_baseline = self.y_measured[0]
        self.model.kern.bias.variance = self.mean_training_baseline


class ScanWidget(QGroupBox):
    """
    Widget that scans a number of instrument parameter values and makes a measurement at each one.

    An error in one of the functions given below is logged and stops the scan.

    Parameters
    ----------
    app
        The main app
    name
        The scan widget name that appears in the user interface
    actions
        A dictionary in which the values are functions to be called at each scanned value,
        after the parameter was set and the pause before
    scan_parameters
        The parameters that one can scan, as a list for each instrument; if no parameters are
        specified, then all parameters that can be set will be considered scan parameters
    GP_option
        Option to use a Gaussian process scan or not
    get_measured_values_fxn
        Function that makes a measurement at each parameter value and returns a list of all
        measurements of this scan; required for a Gaussian process scan
    scan_cycle_fxn
        Optional function that will be executed after each measurement
        (i.e. once per measurement cycle)
    finish_scan_fxn
        Optional function that will be executed at the conclusion of the scan, also if it
        was stopped

    Notes
    -----
    The inputs for a scan over a range:

    * **Start** - Value at which the scan starts
    * **End** - Value at which the scan ends; it is only measured if it is a whole
      number of steps away
    * **Step** - The step size between the values measured in the scan; negative
      to scan down

    The inputs for a Gaussian process:

    * **Start** - Value at which the pre-scan starts; this is also the minimum
      value that will ever be measured
    * **Stop** - Value at which the pre-scan ends; this is also the maximum value
      that will ever be measured
    * **Step** - The minimum spacing between adjacent measured values; this value
      cannot be less than 0.01
    * **# of Pre-Scans** - Number of values to pre-scan, evenly spaced from the
      start to the stop value. A Gaussian process always begins with a pre-scan
    * **# of Queries** - Number of values to query after the pre-scan
    """

    def __init__(
        self,
        app,
        name: str,
        actions: dict,
        scan_parameters: dict | None = None,
        GP_option: bool = False,
        get_measured_values_fxn: Callable | None = None,
        scan_cycle_fxn: Callable | None = None,
        finish_scan_fxn: Callable | None = None,
    ):
        super().__init__(name)

        self.app = app

        self.actions = actions
        self.scan_parameters = scan_parameters
        self.get_measured_values = get_measured_values_fxn
        self.scan_cycle_fxn = scan_cycle_fxn
        self.finish_scan = finish_scan_fxn

        self.scan_instrument = None
        self.scan_parameter = None
        self.scan_action = None
        self.scan_progress = 0
        self.scan_finished = False

        self.values = ""
        self.val_list = []
        self.count = 0  # position of the current value in val_list
        self.number_of_values = 0
        self.GP_option = GP_option
        self.GP_regressor = None
        self.GP_n_prescans = 0
        self.GP_step = 0.0
        self.measured_yvals = None

        self.scanning = False
        self.pause_before = True
        self.end_time = 0.0
        self._is_GP_scan = False
        self._scan_target = None  # (instrument, parameter) of the last scan
        # counts the scans, to notice if one was replaced during a user function
        self._run = 0
        self._waiting_for_parameters = set()

        # Create scan widget UI elements
        # UI 1: Indicates instrument and parameter
        self.instrument_label = QLabel("Instrument:")
        self.instrument_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.instrument_drop = QComboBox()
        self.instrument_drop.addItems(["----------"])
        self.instrument_drop.currentIndexChanged.connect(self.set_instrument)

        self.arrow_symbol = QLabel()
        self.arrow_symbol.setPixmap(load_pixmap("arrow.png"))
        self.arrow_symbol.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.parameter_label = QLabel("Parameter:")
        self.parameter_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.parameter_drop = QComboBox()
        self.parameter_drop.addItems(["----------"])
        self.parameter_drop.currentIndexChanged.connect(self.set_parameter)

        # UI 2: Indicates scan type – Gaussian process (GP), list of values, a range of values, or values list from a file
        self.use_GP = QRadioButton("GP")
        self.use_list = QRadioButton("List")
        self.use_range = QRadioButton("Range")
        self.use_file = QRadioButton("File")
        # Default scan type is a range of values scan
        self.use_range.setChecked(True)

        # Option 1: GP scan starting info
        self.GP_start_label = QLabel("Start:")
        self.GP_start_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.GP_start_edit = QLineEdit()

        self.GP_end_label = QLabel("End:")
        self.GP_end_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.GP_end_edit = QLineEdit()

        self.GP_step_label = QLabel("Step:")
        self.GP_step_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.GP_step_edit = QLineEdit()

        self.GP_n_queries_label = QLabel("# of Queries:")
        self.GP_n_queries_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.GP_n_queries_edit = QLineEdit()

        self.GP_n_prescans_label = QLabel("# of Pre-Scans:")
        self.GP_n_prescans_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.GP_n_prescans_edit = QLineEdit()

        # Option 2: Values to start scanning inputted manually into a list
        self.list_label = QLabel("Values:")
        self.list_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.list_edit = QLineEdit()
        self.list_edit.textChanged.connect(self.set_list_values)
        self.list_edit.setText(self.values)

        # Option 3: Range to scan
        self.range_start_label = QLabel("Start:")
        self.range_start_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.range_start_edit = QLineEdit()

        self.range_end_label = QLabel("End:")
        self.range_end_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.range_end_edit = QLineEdit()

        self.range_step_label = QLabel("Step:")
        self.range_step_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.range_step_edit = QLineEdit()

        # Option 4: Values to scan from file
        self.values_file_label = QLabel("File:")
        self.values_file_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.values_file_edit = QLineEdit()

        self.values_file_select_button = QPushButton("Browse")
        self.values_file_select_button.clicked.connect(self.browse_values_files)

        self.values_select_box = QGroupBox()
        self.values_select_box.setStyleSheet("QGroupBox{padding-top:3px}")

        # Create a QT grid for the scan types
        self.values_select_frame = QGridLayout()
        self.values_select_frame.addWidget(self.use_range, 0, 0, 1, 1)
        self.values_select_frame.addWidget(self.range_start_label, 0, 1, 1, 1)
        self.values_select_frame.addWidget(self.range_start_edit, 0, 2, 1, 1)
        self.values_select_frame.addWidget(self.range_end_label, 0, 3, 1, 1)
        self.values_select_frame.addWidget(self.range_end_edit, 0, 4, 1, 1)
        self.values_select_frame.addWidget(self.range_step_label, 0, 5, 1, 1)
        self.values_select_frame.addWidget(self.range_step_edit, 0, 6, 1, 1)

        if self.GP_option:
            self.values_select_frame.addWidget(self.use_GP, 1, 0, 1, 1)
            self.values_select_frame.addWidget(self.GP_start_label, 1, 1, 1, 1)
            self.values_select_frame.addWidget(self.GP_start_edit, 1, 2, 1, 1)

            self.values_select_frame.addWidget(self.GP_end_label, 1, 3, 1, 1)
            self.values_select_frame.addWidget(self.GP_end_edit, 1, 4, 1, 1)

            self.values_select_frame.addWidget(self.GP_step_label, 1, 5, 1, 1)
            self.values_select_frame.addWidget(self.GP_step_edit, 1, 6, 1, 1)

            self.values_select_frame.addWidget(self.GP_n_prescans_label, 2, 1, 1, 2)
            self.values_select_frame.addWidget(self.GP_n_prescans_edit, 2, 3, 1, 1)

            self.values_select_frame.addWidget(self.GP_n_queries_label, 2, 4, 1, 2)
            self.values_select_frame.addWidget(self.GP_n_queries_edit, 2, 6, 1, 1)

        self.values_select_frame.addWidget(self.use_list, 3, 0, 1, 1)
        self.values_select_frame.addWidget(self.list_label, 3, 1, 1, 1)
        self.values_select_frame.addWidget(self.list_edit, 3, 2, 1, 5)

        self.values_select_frame.addWidget(self.use_file, 4, 0, 1, 1)
        self.values_select_frame.addWidget(self.values_file_label, 4, 1, 1, 1)
        self.values_select_frame.addWidget(self.values_file_edit, 4, 2, 1, 2)
        self.values_select_frame.addWidget(self.values_file_select_button, 4, 5, 1, 2)

        self.values_select_box.setLayout(self.values_select_frame)

        # UI 3: A QT grid with assorted scanning parameters
        self.macro_label = QLabel("Scan Action:")
        self.macro_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.action_drop = QComboBox()
        self.action_drop.addItems(self.actions.keys())
        self.action_drop.currentIndexChanged.connect(self.action_changed)

        self.pause_label_before = QLabel("Pause before (sec):")
        self.pause_label_after = QLabel("Pause after (sec):")
        self.pause_timer_label_before = QLabel("0.0")
        self.pause_timer_label_after = QLabel("0.0")
        self.pause_label_before.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.pause_label_after.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.pause_timer_label_before.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.pause_timer_label_after.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.pause_edit_before = QLineEdit()
        self.pause_edit_before.setText("10")
        self.pause_edit_before.setValidator(QIntValidator())
        self.pause_edit_after = QLineEdit()
        self.pause_edit_after.setText("10")
        self.pause_edit_after.setValidator(QIntValidator())

        self.scan_opt_frame = QGridLayout()
        self.scan_opt_frame.addWidget(self.macro_label, 0, 0)
        self.scan_opt_frame.addWidget(self.action_drop, 0, 1)
        self.scan_opt_frame.addWidget(self.pause_label_before, 1, 0)
        self.scan_opt_frame.addWidget(self.pause_label_after, 2, 0)
        self.scan_opt_frame.addWidget(self.pause_edit_before, 1, 1)
        self.scan_opt_frame.addWidget(self.pause_edit_after, 2, 1)
        self.scan_opt_frame.addWidget(self.pause_timer_label_before, 1, 3)
        self.scan_opt_frame.addWidget(self.pause_timer_label_after, 2, 3)

        self.scan_opt_box = QGroupBox()
        self.scan_opt_box.setStyleSheet("QGroupBox{padding-top:3px}")
        self.scan_opt_box.setLayout(self.scan_opt_frame)

        # Create main QT grid for the three UIs in the scan_widget
        self.main_grid = QGridLayout()
        self.main_grid.addWidget(self.instrument_label, 0, 0, 1, 2)
        self.main_grid.addWidget(self.instrument_drop, 1, 0, 1, 2)
        self.main_grid.addWidget(self.arrow_symbol, 1, 2)
        self.main_grid.addWidget(self.parameter_label, 0, 3)
        self.main_grid.addWidget(self.parameter_drop, 1, 3)
        self.main_grid.addWidget(self.values_select_box, 2, 0, 1, 4)
        self.main_grid.addWidget(self.scan_opt_box, 3, 0, 1, 4)

        # Add scanning buttons and a scan progress bar
        self.scan_button = QPushButton()
        self.scan_button.setText("New Scan")
        self.scan_button.setIcon(QIcon(load_pixmap("scan.png")))
        self.scan_button.setCheckable(False)
        self.scan_button.clicked.connect(self.new_scan)
        self.scan_button.setSizePolicy(
            QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        )

        self.continue_scan_button = QPushButton()
        self.continue_scan_button.setText("Continue Scan")
        self.continue_scan_button.setCheckable(False)
        self.continue_scan_button.clicked.connect(self.continue_scan)
        self.continue_scan_button.setSizePolicy(
            QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        )
        self.continue_scan_button.setEnabled(False)

        self.stop_button = QPushButton()
        self.stop_button.setText("Stop")
        self.stop_button.setIcon(QIcon(load_pixmap("stop.svg")))
        self.stop_button.setCheckable(False)
        self.stop_button.setSizePolicy(
            QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        )
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.button_stop_scan)

        self.scan_button_grid = QGridLayout()
        self.scan_button_grid.addWidget(self.scan_button, 0, 0)
        self.scan_button_grid.addWidget(self.continue_scan_button, 0, 1)
        self.scan_button_grid.addWidget(
            self.stop_button, 0, 2, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )

        self.progress_grid = QGridLayout()
        self.progress_label = QLabel("Scan Progress")
        self.progress_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.progress_bar = QProgressBar()
        self.progress_grid.addWidget(self.progress_label, 0, 0)
        self.progress_grid.addWidget(self.progress_bar, 0, 1)
        self.progress_bar.setValue(int(self.scan_progress))

        # Define overall layout of the scan_widget
        self.master_layout = QGridLayout()
        self.master_layout.addLayout(self.main_grid, 0, 0, 1, 2)
        self.master_layout.addLayout(self.progress_grid, 2, 0, 1, 2)
        self.master_layout.addLayout(self.scan_button_grid, 3, 0, 1, 2)
        self.setLayout(self.master_layout)

        # Might need to call this again in the main app if instruments get defined after the scan widget
        self.update_scan_parameters()

        # Create timer to do scan
        self.scan_timer = QTimer(self)
        self.scan_timer.timeout.connect(self.pause)

    def browse_values_files(self) -> None:
        """Browse files to use for scanning range."""
        # Use file dialog to get save location
        dlg = QFileDialog()
        name_tuple = dlg.getOpenFileName()
        filename = name_tuple[0]
        # If cancel button  was hit, name will be null
        if not filename:
            return

        self.values_file_edit.setText(filename)

    def set_instrument(self) -> None:
        """When an instrument is selected, update the list of parameters that can be scanned."""
        self.scan_instrument = self.instrument_drop.currentText() or None
        self._fill_parameters()

        # Set the scan bar progress to 0%
        self.scan_progress = 0
        self.progress_bar.setValue(self.scan_progress)

        # the parameters of a remote instrument are not known before it connects
        instrument = self.scan_instrument
        if (
            instrument is not None
            and self.scan_parameters is None
            and not self.app.parameters_known(instrument)
            and instrument not in self._waiting_for_parameters
        ):
            self._waiting_for_parameters.add(instrument)
            self.app.when_parameters_known(
                instrument, lambda: self._parameters_arrived(instrument)
            )

    def _parameters_arrived(self, instrument: str) -> None:
        self._waiting_for_parameters.discard(instrument)
        if self.scan_instrument == instrument:
            self._fill_parameters()

    def _fill_parameters(self) -> None:
        """List the parameters of the selected instrument.

        These are the given scan parameters, or all parameters that can be set.
        """
        self.parameter_drop.clear()
        if self.scan_instrument is None:
            return
        if self.scan_parameters is not None:
            parameters = self.scan_parameters.get(self.scan_instrument, [])
        else:
            _, parameters, _ = self.app.get_instrument_parameters_and_commands(
                self.scan_instrument
            )
        self.parameter_drop.addItems(parameters)

    def set_parameter(self) -> None:
        """When a parameter is selected, designate it as the scan parameter."""
        self.scan_parameter = self.parameter_drop.currentText()

    def set_list_values(self) -> None:
        """Set scan values to the values in the list field."""
        self.values = self.list_edit.text()

    def action_changed(self) -> None:
        """Change the action done at each scanned value."""
        self.scan_action = self.actions.get(self.action_drop.currentText())

    def new_scan(self) -> None:
        """Start a new scan at the first value."""
        self.start_scan(continuing=False)

    def continue_scan(self) -> None:
        """Continue the previous scan.

        A scan that was stopped goes on with the values that are left. After a
        finished scan the values that are entered now are added to it.
        """
        self.start_scan(continuing=True)

    def start_scan(self, continuing: bool = False) -> None:
        """Check the inputs, set the first value and start the timers."""
        if self.scanning:
            logger.error("Scan Widget: a scan is already running.")
            return
        if not self.scan_instrument or not self.scan_parameter:
            logger.error(
                "Scan Widget: select an instrument and a parameter to start a scan."
            )
            return
        if self.use_GP.isChecked() and self.get_measured_values is None:
            logger.error("Scan Widget: a GP scan needs a function that measures.")
            return
        target = (self.scan_instrument, self.scan_parameter)
        if continuing and self._scan_target not in (None, target):
            logger.error(
                "Scan Widget: can't continue, the scan was for "
                f"{' '.join(self._scan_target)}. Select it again or start a new scan."
            )
            return
        if not self.compute_values(continuing):
            return
        self._scan_target = target
        logger.info(
            f"Starting scan\n\tInstrument: {self.scan_instrument}\n\tParameter: {self.scan_parameter}\n\tValues:{self.val_list}"
        )
        self._run += 1
        self.scan_finished = False
        self._set_scanning(True)
        self._go_to_value()

    def _set_scanning(self, scanning: bool) -> None:
        """Set which inputs can be used."""
        self.scanning = scanning
        self.stop_button.setEnabled(scanning)
        for widget in (
            self.scan_button,
            self.continue_scan_button,
            # a running scan must not change to another parameter
            self.instrument_drop,
            self.parameter_drop,
            self.values_select_box,
        ):
            widget.setEnabled(not scanning)

    def _read_values(self) -> list[float]:
        """Return the values of a List, Range or File scan.

        Raises ValueError or OSError if this is not possible.
        """
        if self.use_range.isChecked():
            start = float(self.range_start_edit.text())
            end = float(self.range_end_edit.text())
            step = float(self.range_step_edit.text())
            return range_values(start, end, step)
        if self.use_list.isChecked():
            return parse_values(self.list_edit.text())
        if self.use_file.isChecked():
            filename = self.values_file_edit.text()
            if filename == "":
                raise ValueError("no filename for the values")
            with open(filename) as file:
                return parse_values(file.read())
        raise ValueError("select a scanning method: Range, GP, List, or File")

    def _read_GP_values(self) -> tuple[list[float], int, float]:
        """Return the pre-scan values, number of queries, and step of a GP scan."""
        # If GP values are not inputted, get them from scan values
        for GP_edit, range_edit in (
            (self.GP_start_edit, self.range_start_edit),
            (self.GP_end_edit, self.range_end_edit),
            (self.GP_step_edit, self.range_step_edit),
        ):
            if GP_edit.text() == "":
                GP_edit.setText(range_edit.text())

        start = float(self.GP_start_edit.text())
        end = float(self.GP_end_edit.text())
        step = float(self.GP_step_edit.text())
        n_queries = int(self.GP_n_queries_edit.text())
        n_prescans = int(self.GP_n_prescans_edit.text())

        if not np.isfinite([start, end, step]).all():
            raise ValueError("start, end, and step need to be finite numbers")
        if step < 0.01:
            raise ValueError("the step of a GP scan must be at least 0.01")
        if n_prescans < 2:
            raise ValueError("a GP scan requires at least 2 pre-scans")
        if n_queries < 0:
            raise ValueError("the number of queries is negative")
        if abs(end - start) / (n_prescans - 1) <= step:
            raise ValueError("the step is larger than the step of the pre-scans")
        prescans = [float(x) for x in np.linspace(start, end, n_prescans)]
        return prescans, n_queries, step

    def compute_values(self, continuing: bool = False) -> bool:
        """Compute the values for the scan to iterate over.

        Returns False, and keeps the previous scan, if the inputs can't be used.
        """
        if continuing and self.count < len(self.val_list):
            return True  # the scan was stopped: values are left

        use_GP = self.use_GP.isChecked()
        if continuing and use_GP != self._is_GP_scan:
            logger.error("Scan Widget: can't change to or from GP to continue a scan.")
            return False
        if use_GP and not HAS_GP_FEATURES:
            logger.error("Scan Widget: a GP scan needs the package GPy.")
            return False

        try:
            if use_GP:
                prescans, n_queries, step = self._read_GP_values()
                # the values to query are not known yet
                new_values = [0.0] * n_queries
                if not continuing:
                    new_values = prescans + new_values
            else:
                new_values = self._read_values()
            if not new_values:
                raise ValueError("there are no values to scan")
        except (ValueError, OSError) as e:
            logger.error(f"Scan Widget: invalid values for the scan: {e}")
            return False

        if continuing:
            self.val_list += new_values
        else:
            self.count = 0
            self.val_list = new_values
            self._is_GP_scan = use_GP
            self.GP_regressor = None
            if use_GP:
                self.GP_n_prescans = len(prescans)
                self.GP_step = step
        self.number_of_values = len(self.val_list)
        return True

    def _go_to_value(self) -> None:
        """Set the scan parameter to the current value and start the pause before."""
        if self._is_GP_scan and self.count >= self.GP_n_prescans:
            try:
                self._query_GP()
            except Exception:
                logger.exception("Scan Widget: the Gaussian process failed.")
                self.button_stop_scan()
                return
        self.app.set_instrument_parameter(
            self.scan_instrument, self.scan_parameter, self.val_list[self.count]
        )
        self.pause_before = True
        self.pause_before_after()

    def _query_GP(self) -> None:
        """Let the Gaussian process select the current value."""
        if self.GP_regressor is None:
            logger.info("Finished GP Pre-Scan. Starting GP querying.")
            self.GP_regressor = regressor(
                self.val_list[: self.count],
                self.measured_yvals[: self.count],
                self.GP_step,
            )
        GP = self.GP_regressor
        # a stopped scan has selected a value already, but not measured it
        if len(GP.x_measured) <= len(GP.y_measured):
            GP.next_query_val()
        self.val_list[self.count] = float(np.ravel(GP.x_measured)[-1])

    def pause_before_after(self) -> None:
        """Determine whether an upcoming pause is before or after a measurement and start it."""
        edit = self.pause_edit_before if self.pause_before else self.pause_edit_after
        try:
            dt = max(0.0, float(edit.text()))
        except ValueError:
            logger.error(f"Scan Widget: invalid pause '{edit.text()}', using 0 s.")
            dt = 0.0
        self.end_time = time.monotonic() + dt
        self.scan_timer.start(100)

    def _call(self, function: Callable | None) -> tuple[bool, Any]:
        """Call a function of the user.

        Returns if the scan goes on, and the result. The scan stops if the
        function fails, or if it was stopped while the function was running.
        """
        if function is None:
            return True, None
        run = self._run
        try:
            result = function()
        except Exception:
            logger.exception(f"Scan Widget: error in {function}, stopping the scan.")
            if self.scanning and run == self._run:
                self.button_stop_scan()
            return False, None
        return self.scanning and run == self._run, result

    def pause(self) -> None:
        """Give instruments time to update by pausing before and after the scan action.

        After the pause after the action, this function calls operate_cycle."""
        label = (
            self.pause_timer_label_before
            if self.pause_before
            else self.pause_timer_label_after
        )
        time_left = self.end_time - time.monotonic()
        if time_left > 0:
            label.setText(f"{time_left:.1f}")
            return
        label.setText("0.0")
        self.scan_timer.stop()
        if not self.pause_before:
            self.operate_cycle()
            return

        scan_action = self.action_drop.currentText()
        logger.info(f"Running scan function '{scan_action}'")
        goes_on, _ = self._call(self.actions.get(scan_action))
        if goes_on:
            self.pause_before = False
            self.pause_before_after()

    def operate_cycle(self) -> None:
        """Perform all actions that take place at one scan value measurement (i.e. in one cycle).

        These actions include making the desired measurement, updating the Gaussian
        process kernel (if applicable), executing the given scan_cycle_fxn (if given),
        updating the progress bar, moving to the next scan value to measure, and
        pausing when all these actions are completed.
        """
        goes_on, self.measured_yvals = self._call(self.get_measured_values)
        if not goes_on:
            return
        if self.GP_regressor is not None:
            try:
                self.GP_regressor.update_model(self.measured_yvals[self.count])
            except Exception:
                logger.exception("Scan Widget: the Gaussian process failed.")
                self.button_stop_scan()
                return
        goes_on, _ = self._call(self.scan_cycle_fxn)
        if not goes_on:
            return

        # Move to next scan value
        self.count += 1
        self.scan_progress = int(self.count / self.number_of_values * 100)
        self.progress_bar.setValue(self.scan_progress)
        if self.count == self.number_of_values:
            logger.info(
                f"Finished scan\n\tInstrument: {self.scan_instrument}\n\tParameter: {self.scan_parameter}\n\tValues:{self.val_list}."
            )
            self.end_scan()
            return
        self._go_to_value()

    def update_scan_parameters(self) -> None:
        """Determine which parameter can be scanned over."""
        self.instrument_drop.clear()

        # If a list of scan parameters is provided, add the scanned
        # instruments to the scan instrument dropdown
        if self.scan_parameters is not None:
            self.instrument_drop.addItems(self.scan_parameters.keys())
            return

        # If no scan parameters are provided, add all known instruments
        # to the scan instrument dropdown
        scan_instruments = []
        for instrument in self.app.list_instruments():
            if self.app.get_instrument_parameter(instrument, "IGNORE"):
                continue
            scan_instruments.append(instrument)
        self.instrument_drop.addItems(scan_instruments)

    def end_scan(self) -> None:
        """Finish a scan after its last value."""
        self.scan_finished = True
        self.button_stop_scan()

    def button_stop_scan(self) -> None:
        """Reset the user interface to the state when the app is not scanning."""
        self.scan_timer.stop()
        self.pause_timer_label_before.setText("0.0")
        self.pause_timer_label_after.setText("0.0")
        self._set_scanning(False)
        if not self.scan_finished:
            logger.info(
                f"Scan Widget stopped after {self.count} of {self.number_of_values} values."
            )
        if self.count > 0 and self.finish_scan is not None:
            try:
                self.finish_scan()
            except Exception:
                logger.exception("Scan Widget: error in the finish_scan function.")
