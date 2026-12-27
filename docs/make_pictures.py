#!/usr/bin/env python3
"""Start every example without hardware, and take the pictures for the documentation.

Ends with an error if an example does not start or logs an error.

  python docs/make_pictures.py --check          only start all of them (tests/test_examples.py)
  python docs/make_pictures.py                  also write the pictures
  python docs/make_pictures.py --videos         only write the videos, needs ffmpeg
  python docs/make_pictures.py alarm hooks      only these

Several programs run at the same time, each one in its own process, with its own empty
folder for files and settings. The pictures of the web monitor are made with a browser and
are not part of this.
"""

import argparse
import os
import re
import runpy
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
DEMOS = EXAMPLES / "Single_Instrument_Demos"
PICTURES = ROOT / "docs/source/images/examples"
CONTROLS = ROOT / "docs/source/images/controls"
WIDGETS = ROOT / "docs/source/images/widgets"
VIDEOS = ROOT / "docs/source/_static/videos"

# These need another program, see start_partner()
PARTNERS = ("remote_instrument", "web_monitor_demo", "web_client_standalone")

# What logs an error. A few lines of Qt about the invisible screen are no problem.
PROBLEM = re.compile(r"Traceback|\bERROR\b|\bCRITICAL\b")


# ---- What to do in an example before its picture: a list of (second, function)


def tab(window, name):
    from PyQt6.QtWidgets import QTabWidget

    tabs = window.findChild(QTabWidget)
    for i in range(tabs.count()):
        if tabs.tabText(i) == name:
            tabs.setCurrentIndex(i)
            return
    raise ValueError(f"no tab {name}")


def fill_scan(scan, start, end, step, before="0.2", after="0.2"):
    scan.range_start_edit.setText(str(start))
    scan.range_end_edit.setText(str(end))
    scan.range_step_edit.setText(str(step))
    scan.pause_edit_before.setText(before)
    scan.pause_edit_after.setText(after)
    scan.start_scan()


def python_tab(window):
    tab(window, "Interactive")
    window.ipython.execute("alicat.PRESSURE")


def python_tab_2(window):
    window.ipython.execute("alicat")


STEPS = {
    "widgets": lambda w: widget_steps(w),
    "alarm": lambda w: [
        (0, lambda: w.resize(860, 420)),
        (3, lambda: w.app.set_instrument_parameter("alicat1", "RATE", 9)),
    ],
    "dataset_plotting": lambda w: [
        (0, lambda: w.resize(800, 560)),
        (1, lambda: w.app.set_instrument_parameter("alicat1", "RATE", 3)),
        (1, lambda: tab(w, "Plotting")),
        (7, lambda: w.app.set_instrument_parameter("alicat1", "RATE", 7)),
    ],
    "interactive_python": lambda w: [
        (0, lambda: w.resize(800, 560)),
        (2, lambda: python_tab(w)),
        (4, lambda: python_tab_2(w)),
    ],
    "scan_widget": lambda w: [(2, lambda: fill_scan(w.scan_widget, 1, 6, 0.5))],
    "virtual_instrument": lambda w: [
        (0, lambda: w.resize(800, 560)),
        (0, lambda: w.user_lineedit.setText("42")),
        (0, w.update_user_input),
        (1, lambda: tab(w, "Dataset View")),
    ],
    "remote_instrument": lambda w: [(0, lambda: w.resize(560, 300))],
    "FlowController_demo": lambda w: [(0, lambda: w.resize(560, 300))],
    "MicrowaveController_demo": lambda w: [(0, lambda: w.resize(560, 330))],
    "tutorial": lambda w: [(0, lambda: w.resize(900, 560))],
    "dummy_lab": lambda w: [
        (0, lambda: w.resize(1200, 860)),
        (1, lambda: w.app.set_instrument_parameter("hv", "CH0_RAMP_UP", 500)),
        (1, lambda: w.app.set_instrument_parameter("hv", "CH0_V_SET", 3000)),
        (1, lambda: w.app.set_instrument_parameter("hv", "CH0_ENABLE", True)),
        (1, lambda: w.app.set_instrument_parameter("heater", "CH1_I_SET", 2)),
        (1, lambda: w.app.set_instrument_parameter("heater", "CH1_ENABLE", True)),
        # the first values come before the world has its inputs
        (3, lambda: w.app.data_sets["lab"].clear()),
        (12, lambda: w.app.simulation.trigger("world", "vacuum_leak", mbar=2e-5)),
    ],
    "small_lab": lambda w: [
        (1, lambda: w.app.set_instrument_parameter("heater", "OUTPUT", True)),
        (25, lambda: w.app.set_instrument_parameter("heater", "V_SET", 15.5)),
    ],
}
SECONDS = {
    "dummy_lab": 22,
    "dataset_plotting": 14,
    "first_program": 20,
    "remote_instrument": 12,
    "small_lab": 45,
    "status_bar": 14,
    "tutorial": 22,
    "virtual_instrument": 16,
}


# ---- Pictures of the controls (from the demos) and of the widgets

# example: (class, name of the picture)
CONTROL_PICTURES = {
    "Caen14xxET_demo": ("MultiPowerSupply", "MultiPowerSupply"),
    "DelayGenerator_demo": ("DelayGenerator", "DelayGenerator"),
    "FlowController_demo": ("FlowController", "FlowController"),
    "FunctionGenerator_demo": ("FunctionGenerator", "FunctionGenerator"),
    "IOModule_demo": ("IOModule", "IOModule"),
    "KeysightPowerSupply_demo": ("KeysightPowerSupply", "KeysightPowerSupply"),
    "MicrowaveController_demo": ("MicrowaveController", "MicrowaveController"),
    "Oscilloscope_demo": ("Oscilloscope", "Oscilloscope"),
    "RGA_demo": ("RGA", "RGA"),
    "TempMonitor_demo": ("TempMonitor", "TempMonitor"),
}


def control_picture(window, name):
    import hardware_control as hc

    class_name, picture = CONTROL_PICTURES[name]
    control = window.findChild(getattr(hc.gui, class_name))
    control.grab().save(str(CONTROLS / f"{picture}.png"))


def widget_window():
    """Not an example: a window with every widget, for its picture."""
    from PyQt6.QtWidgets import QFormLayout, QTabWidget, QVBoxLayout, QWidget

    import hardware_control as hc
    from hardware_control.gui import widgets as w

    window = hc.HCMainWindow(dummy=True)
    window.setWindowTitle("Widgets")
    app = window.app
    inst = hc.instruments
    app.add_instrument(inst.Keysight_36300("supply", "192.168.0.2:5025"))
    app.add_instrument(inst.Lakeshore_224("sensor", "192.168.0.3:7777"))
    app.add_instrument(inst.Alicat_M_Series("gas", "192.168.0.4"))
    app.add_instrument(inst.Keysight_4000X("scope", "192.168.0.5:5025"))
    app.add_instrument(inst.Adam_6015("adam", "192.168.0.6:1025"))
    app.set_name("sensor", "CHA_READ_TEMP", "Sample")
    # an active fault for the picture of SimulationWidget
    app.simulation.trigger("sensor", "drift", parameter="CHA_READ_TEMP", rate=0.5)
    app.set_name("sensor", "CHB_READ_TEMP", "Shield")
    app.set_name("supply", "CH1_V_OUT", "Heater voltage")
    data = hc.Dataset("temperatures", app)
    data.track_instrument("sensor", "CHA_READ_TEMP")
    data.track_instrument("sensor", "CHB_READ_TEMP")
    data.track_instrument("supply", "CH1_V_OUT")
    app.add_dataset(data)
    data.start_updates(1)
    manager = app.alarm_manager
    manager.add_alarm(hc.Alarm("sensor", "CHA_READ_TEMP", "Sample too warm", ">", 250))
    manager.add_alarm(hc.Alarm("supply", "CH1_V_OUT", "Overvoltage", ">", 20, 5))
    manager.add_alarm(hc.Alarm("gas", "PRESSURE", "No gas", "<", -1, no_data_after=30))

    for channel in (1, 2):
        app.add_auto_update_instrument_parameter("scope", f"CH{channel}_WAVEFORM")

    everything = QWidget()
    form = QFormLayout(everything)
    supply = (app, "supply")
    volts = {"mV": 1e-3, "V": 1}
    double = w.HCDoubleSpinComboBox(*supply, "CH2_V_SET", label=None, units=volts)
    both = QWidget()
    row = QVBoxLayout(both)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(double.spin)
    row.addWidget(double.combo)
    for name, widget in (
        ("HCLabel", w.HCLabel(app, "sensor", "CHA_READ_TEMP")),
        ("HCFixedLabel", w.HCFixedLabel(*supply, "CH1_V_OUT", "00.00 V", unit="V")),
        ("HCLineEdit", w.HCLineEdit(*supply, "CH1_I_SET")),
        ("HCSpinBox", w.HCSpinBox(*supply, "CH3_V_SET")),
        ("HCDoubleSpinBox", w.HCDoubleSpinBox(*supply, "CH1_V_SET")),
        ("HCDoubleSpinComboBox", both),
        ("HCComboBox", w.HCComboBox(app, "scope", "TRIGGER_COUPLING")),
        ("HCOnOffButton", w.HCOnOffButton(*supply, "CH1_ENABLE", show_icon=True)),
        (
            "HCOnOffIndicator",
            w.HCOnOffIndicator(*supply, "ONLINE", show_icon=True, show_text=True),
        ),
    ):
        form.addRow(f"{name}  ", widget)

    window.pictures = {
        "alarm_panel": (w.AlarmPanel(app), (860, 160)),
        "connection_status": (w.StatusTool(app), None),
        "data_widget": (w.DataWidget(app, "Data"), (820, 380)),
        "function_runner": (
            w.FunctionRunnerTool("Pump", "Start", lambda: None, countdown=30),
            (420, 110),
        ),
        "hc_widgets": (everything, (520, 295)),
        "health": (w.HealthWidget(app), (820, 260)),
        "simulation": (w.SimulationWidget(app), (820, 420)),
        "plot": (w.PlotTool(app, "temperatures"), (820, 480)),
        "scan_widget": (
            w.ScanWidget(
                app,
                "Scan",
                actions={"Measure": lambda: None},
                scan_parameters={"supply": ["CH1_V_SET"]},
            ),
            None,
        ),
        "trace_plotter": (
            w.TracePlotter(
                app, "scope", "Traces", [1, 2], ["Pickup", "Trigger"], ["V", "V"]
            ),
            (820, 460),
        ),
        "../controls/TempMonitor_Adam": (
            hc.gui.TempMonitor_Adam(app, "adam", list(range(6))),
            (460, 150),
        ),
    }
    tabs = QTabWidget()
    for name, (widget, size) in window.pictures.items():
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(widget)
        if size:
            widget.setFixedSize(*size)
        layout.addStretch()
        tabs.addTab(page, name)
    window.setCentralWidget(tabs)
    window.resize(1000, 700)
    window.show()
    return window


def widget_steps(window):
    """Show each widget for a moment, some of them only work while visible."""
    from PyQt6.QtWidgets import QTabWidget

    tabs = window.findChild(QTabWidget)
    steps = []
    for i, (name, (widget, _)) in enumerate(window.pictures.items()):
        second = 12 + 3 * i

        def save(name=name, widget=widget):
            widget.grab().save(str(WIDGETS / f"{name}.png"))

        steps += [
            (second, lambda i=i: tabs.setCurrentIndex(i)),
            (second + 2.8, save),
        ]
    return steps


def main_window_example():
    """The program in the description of HCMainWindow."""
    import hardware_control as hc
    from hardware_control.gui.widgets import AlarmButton

    window = hc.HCMainWindow(dummy=True)
    app = window.app
    app.add_instrument(hc.instruments.Keysight_36300("supply", "192.168.0.3:5025"))
    window.setCentralWidget(
        hc.gui.KeysightPowerSupply(app, "supply", [1, 2], ["red", "blue"])
    )
    window.add_to_status_bar(AlarmButton(app))
    window.show()
    return window


def code_of_page(page: str) -> str:
    """All Python code of a page of the documentation, in the order of the page."""
    text = (ROOT / "docs/source" / page).read_text()
    return "\n".join(re.findall(r"^```python\n(.*?)^```", text, re.M | re.S))


# Not examples, but windows that are only made for a picture
WINDOWS = {
    "widgets": (widget_window, 45),
    "main_window": (main_window_example, 6),
}


# ---- Videos: the example, frames each second, how much faster, what happens


def heat(w, volts):
    w.app.set_instrument_parameter("heater", "OUTPUT", True)
    w.app.set_instrument_parameter("heater", "V_SET", volts)


def lab_scan(w):
    tab(w, "Scan")
    w.scan.instrument_drop.setCurrentText("heater")
    w.scan.parameter_drop.setCurrentText("V_SET")
    fill_scan(w.scan, 2, 18, 2, before="3", after="0")


def clear_alarm(w):
    heat(w, 5)
    w.app.alarm_manager.clear_all_alarms()


VIDEO_LIST = {
    # name: (example, start, end, speed, steps)
    "plot": (
        "small_lab",
        5,
        45,
        4,
        lambda w: [(3, lambda: heat(w, 12)), (24, lambda: heat(w, 6))],
    ),
    "scan": (
        "small_lab",
        4,
        36,
        4,
        lambda w: [(1, lambda: heat(w, 2)), (4, lambda: lab_scan(w))],
    ),
    "alarm": ("small_lab", 6, 46, 4, lambda w: [(2, lambda: heat(w, 19))]),
    "camera": ("camera", 2, 9, 1, lambda w: []),
    "digits": ("digits", 1, 12, 1, lambda w: digit_steps(w)),
}


def digit_window():
    """Not an example: one large number, to show the keys."""
    from PyQt6.QtWidgets import QFormLayout, QLabel, QWidget

    import hardware_control as hc
    from hardware_control.gui.widgets import HCDoubleSpinBox

    window = hc.HCMainWindow(dummy=True)
    window.menuBar().hide()
    window.app.add_instrument(
        hc.instruments.Keysight_36300("supply", "192.168.0.2:5025")
    )
    window.box = HCDoubleSpinBox(window.app, "supply", "CH1_V_SET", label="Voltage")
    window.key = QLabel("")
    content = QWidget()
    content.setStyleSheet("font-size: 26pt")
    form = QFormLayout(content)
    form.addRow("Voltage", window.box)
    form.addRow("Key", window.key)
    window.setCentralWidget(content)
    window.resize(520, 150)
    window.show()
    return window


def digit_steps(window):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    keys = {
        "left": Qt.Key.Key_Left,
        "right": Qt.Key.Key_Right,
        "up": Qt.Key.Key_Up,
        "down": Qt.Key.Key_Down,
    }

    def press(name):
        window.key.setText(name)
        window.box.setFocus()
        QTest.keyClick(window.box, keys[name])

    plan = "right right up up up left up up left up right down right down down".split()
    return [
        (1.5 + 0.65 * i, lambda name=name: press(name)) for i, name in enumerate(plan)
    ]


# ---- Runs in a process of its own for each example


def run_example(name: str, path: str, seconds: float, out: str, video: str) -> None:
    """Start an example like a user does, and end it after some time."""
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    import hardware_control as hc

    def main_window():
        windows = [w for w in QApplication.topLevelWidgets() if w.isVisible()]
        return next(w for w in windows if isinstance(w, hc.HCMainWindow))

    def later(second, function):
        QTimer.singleShot(int(second * 1000), function)

    def finish(window):
        if out and not video:
            window.grab().save(out, None if out.endswith(".png") else "WEBP", 90)
            if name in CONTROL_PICTURES:
                control_picture(window, name)
        window.close()
        QApplication.quit()

    def exec_app(self=None):
        window = main_window()
        end = seconds
        if video:
            _, start, end, speed, steps = VIDEO_LIST[video]
            recorder = Recorder(window, out, speed)
            later(start, recorder.start)
            later(end, recorder.stop)
            end += 0.5
            todo = steps(window)
        else:
            todo = STEPS.get(name, lambda w: [])(window)
        for second, function in todo:
            later(second, function)
        later(end, lambda: finish(window))
        return QApplication.exec()

    hc.App.exec = hc.App.exec_ = exec_app
    if name == "digits" or name in WINDOWS:
        window = digit_window() if name == "digits" else WINDOWS[name][0]()
        window.app.exec()
        return
    sys.path.insert(0, str(Path(path).parent))
    sys.argv = [
        path,
        *([] if name == "remote_instrument" else ["--dummy"]),
        "--console",
    ]
    if name == "web_monitor_demo":
        sys.argv += ["--token", os.environ["HC_TOKEN"], "--interval=1"]
        sys.argv += ["--url", os.environ["HC_URL"]]
    try:
        runpy.run_path(path, run_name="__main__")
    except SystemExit as end:
        if end.code:
            raise


class Recorder:
    """Send pictures of a window to ffmpeg."""

    def __init__(self, window, out: str, speed: float, rate: int = 12) -> None:
        from PyQt6.QtCore import QTimer

        self.window, self.out, self.rate = window, out, rate
        self.timer = QTimer()
        self.timer.timeout.connect(self.frame)
        self.interval = int(1000 * speed / rate)

    def start(self) -> None:
        picture = self.window.grab()
        self.size = picture.width() // 2 * 2, picture.height() // 2 * 2
        command = "ffmpeg -loglevel error -y -f rawvideo -pix_fmt rgb24".split()
        command += ["-s", "{}x{}".format(*self.size), "-r", str(self.rate), "-i", "-"]
        command += "-c:v libx264 -preset slow -crf 26 -pix_fmt yuv420p".split()
        command += ["-movflags", "+faststart", self.out]
        self.ffmpeg = subprocess.Popen(command, stdin=subprocess.PIPE)
        self.window.grab().save(self.out.replace(".mp4", ".webp"), "WEBP", 85)
        self.timer.start(self.interval)

    def frame(self) -> None:
        from PyQt6.QtGui import QImage

        width, height = self.size
        image = self.window.grab().toImage().copy(0, 0, width, height)
        image = image.convertToFormat(QImage.Format.Format_RGB888)
        data = bytes(image.constBits().asarray(image.sizeInBytes()))
        line = image.bytesPerLine()
        rows = (data[i * line : i * line + 3 * width] for i in range(height))
        self.ffmpeg.stdin.write(b"".join(rows))

    def stop(self) -> None:
        self.timer.stop()
        self.ffmpeg.stdin.close()
        if self.ffmpeg.wait():
            raise RuntimeError("ffmpeg failed")


# ---- Starts all examples


def list_examples() -> dict[str, Path]:
    files = sorted(EXAMPLES.glob("*.py")) + sorted(DEMOS.glob("*.py"))
    examples = {f.stem: f for f in files}
    examples["remote_instrument"] = EXAMPLES / "remote_instrument/main_app.py"
    return examples


def list_names() -> list[str]:
    return [*list_examples(), "tutorial", *WINDOWS]


def start_partner(name: str, folder: str, env: dict) -> list[subprocess.Popen]:
    """Start the other program that some of the examples need."""
    if name == "remote_instrument":
        client = EXAMPLES / "remote_instrument/client.py"
        return [popen([str(client), "--dummy", "--console"], folder, env)]
    if name not in PARTNERS:
        return []
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    config = Path(folder, "config.toml")
    config.write_text(
        f'origin = "{url}"\nsecure_cookies = false\ndatabase = "{folder}/demo.sqlite"\n'
    )
    web = ["-m", "hc_web.cli"]
    create = [*web, "token", "create", "demo", "demo app", f"--config={config}"]
    created = popen(create, folder, env)
    text, _ = created.communicate(timeout=30)
    token = re.search(r"[\w-]+\.[\w-]{20,}", text)
    if token is None:
        raise RuntimeError(f"no token: {text}")
    env.update(HC_TOKEN=token[0], HC_URL=url)
    server = popen([*web, "serve", f"--port={port}", f"--config={config}"], folder, env)
    for _ in range(100):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)
    return [server]


def popen(arguments: list[str], folder: str, env: dict) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, *arguments],
        cwd=folder,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def start(name: str, path: Path | None, out: str, seconds: float, video="") -> str:
    """Run one example until it ends. Return what went wrong, or an empty text."""
    with tempfile.TemporaryDirectory(prefix="hc_example_") as folder:
        env = os.environ | {"QT_QPA_PLATFORM": "offscreen", "PYTHONUNBUFFERED": "1"}
        for kind in ("DATA", "STATE", "CONFIG", "CACHE"):
            env[f"XDG_{kind}_HOME"] = str(Path(folder, kind.lower()))
        if not video:
            env["QT_SCALE_FACTOR"] = "1.5"  # sharp on good screens
        if name == "tutorial":
            path = Path(folder, "heater.py")
            path.write_text(code_of_page("using_hardware_control.md"))
        partners = start_partner(name, folder, env)
        try:
            if name == "web_client_standalone":
                command = [str(path), env["HC_URL"], env["HC_TOKEN"]]
                command.append("--experiment=demo")
            else:
                command = [__file__, "--run", name, "--path", str(path)]
                command += ["--seconds", str(seconds), "--out", out, "--video", video]
            process = popen(command, folder, env)
            try:
                output, _ = process.communicate(timeout=seconds + 60)
            except subprocess.TimeoutExpired:
                process.kill()
                output, _ = process.communicate()
                return f"{name}: did not end\n{output}"
        finally:
            for partner in partners:
                partner.terminate()
                partner.communicate(timeout=20)
    if process.returncode or PROBLEM.search(output):
        return f"{name}: ended with {process.returncode}\n{output}"
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("names", nargs="*", help="only these examples or videos")
    parser.add_argument("--check", action="store_true", help="only start the examples")
    parser.add_argument("--videos", action="store_true", help="make the videos")
    parser.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 2))
    for hidden in ("--run", "--path", "--seconds", "--out", "--video"):
        parser.add_argument(hidden, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.run:
        run_example(
            options.run,
            options.path,
            float(options.seconds),
            options.out,
            options.video,
        )
        return 0

    examples = list_examples()
    if options.videos:
        known = list(VIDEO_LIST)
    else:
        known = list(examples) if options.check else list_names()
    unknown = set(options.names) - set(known)
    if unknown:
        parser.error(f"unknown: {', '.join(sorted(unknown))}")
    jobs = []
    for name in options.names or known:
        if options.videos:
            VIDEOS.mkdir(parents=True, exist_ok=True)
            example = VIDEO_LIST[name][0]
            path = examples.get(example)
            jobs.append((example, path, str(VIDEOS / f"{name}.mp4"), 60, name))
        elif name in WINDOWS:
            out = str(WIDGETS / "main_window.png") if name == "main_window" else ""
            jobs.append((name, None, out, WINDOWS[name][1]))
        elif options.check:
            jobs.append((name, examples[name], "", 4))
        else:
            PICTURES.mkdir(parents=True, exist_ok=True)
            out = "" if name.startswith("web_") else str(PICTURES / f"{name}.webp")
            jobs.append((name, examples.get(name), out, SECONDS.get(name, 8)))
    # the long ones first
    jobs.sort(key=lambda job: -job[3])
    with ThreadPoolExecutor(options.jobs) as pool:
        problems = [p for p in pool.map(lambda job: start(*job), jobs) if p]
    print("\n\n".join(problems))
    print(f"{len(jobs) - len(problems)} of {len(jobs)} are fine")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
