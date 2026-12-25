"""Look at saved data: plots with zoom, and Python.

Usage:
  hc-data-browser [<path>...]
  hc-data-browser (-h | --help)
  hc-data-browser --version

Arguments:
  <path>      A file that a dataset has saved, or a directory with such files. Each
              dataset has its own tab, and daily files are put together.

Options:
  -h --help   Show this help message
  --version   Show version

Examples:
  hc-data-browser oven.sqlite
  hc-data-browser ~/data/2026
"""

from importlib.metadata import version
import logging
import sys

from docopt import docopt


def main() -> int:
    """Open the window, and return the exit code of the program."""
    arguments = docopt(__doc__, version=version("hardware-control"))
    logging.basicConfig(format="%(levelname)s: %(message)s", level=logging.WARNING)

    # after the arguments, so that --help is fast
    from PyQt6.QtWidgets import QApplication

    from ..base.App import log_exception
    from ..gui.data_browser import DataBrowser

    # else PyQt6 ends the program after an error in one of its functions
    sys.excepthook = log_exception
    app = QApplication(sys.argv[:1])
    app.setApplicationName("hc-data-browser")
    window = DataBrowser(arguments["<path>"])
    if arguments["<path>"] and not window.sources:
        print("There is no data to show.", file=sys.stderr)
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
