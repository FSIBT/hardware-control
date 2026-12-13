# Python 3.15+ imports these when they are first used (PEP 810); older
# versions ignore __lazy_modules__. Star imports are never lazy, so the
# names of hardware_control.base are listed one by one.
__lazy_modules__ = [
    "hardware_control.instruments",
    "hardware_control.base",
    "hardware_control.gui",
    "hardware_control.web",
]

import hardware_control.instruments as instruments
from hardware_control.base import (
    Alarm,
    App,
    Dataset,
    HCMainWindow,
    Instrument,
    StopBits,
    ZMQAdapter,
    ZMQRemoteAdapter,
    ZMQSingleInstrument,
    alarm,
    alarm_manager,
    error_handling,
    gui_control,
    hooks,
    logging,
    remote_access,
    remote_access_gui,
    setup_logging,
    setup_logging_docopt,
    zmq_helper,
)
import hardware_control.gui as gui
import hardware_control.web as web
