import sys

from hardware_control._lazy import lazy_imports

# Python 3.15+ imports these when they are first used (PEP 810). Older versions
# ignore __lazy_modules__ and use lazy_imports, which reads the imports below.
__lazy_modules__ = [
    "hardware_control.instruments",
    "hardware_control.base",
    "hardware_control.gui",
    "hardware_control.simulation",
    "hardware_control.web",
]

if sys.version_info >= (3, 15):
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
        health,
        hooks,
        logging,
        remote_access,
        remote_access_gui,
        save_every,
        save_image,
        setup_logging,
        setup_logging_docopt,
        zmq_helper,
    )
    import hardware_control.gui as gui
    import hardware_control.simulation as simulation
    import hardware_control.web as web
else:
    __getattr__, __dir__, __all__ = lazy_imports(__name__, __file__)
