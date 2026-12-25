import sys

from hardware_control._lazy import lazy_imports

# Python 3.15+ imports these when they are first used (PEP 810). Older versions
# ignore __lazy_modules__ and use lazy_imports, which reads the imports below.
__lazy_modules__ = [
    "hardware_control.instruments.HP",
    "hardware_control.instruments.Keithley",
    "hardware_control.instruments.advantech",
    "hardware_control.instruments.alicat",
    "hardware_control.instruments.caen",
    "hardware_control.instruments.camera",
    "hardware_control.instruments.hc_web",
    "hardware_control.instruments.keysight",
    "hardware_control.instruments.lakeshore",
    "hardware_control.instruments.mks",
    "hardware_control.instruments.ni",
    "hardware_control.instruments.picotech",
    "hardware_control.instruments.rigol",
    "hardware_control.instruments.siglent",
    "hardware_control.instruments.spellman",
    "hardware_control.instruments.srs",
    "hardware_control.instruments.tdkl",
    "hardware_control.instruments.tenma",
    "hardware_control.instruments.trinity_power",
    "hardware_control.instruments.utility",
    "hardware_control.instruments.vortran",
]

if sys.version_info >= (3, 15):
    from .advantech import Adam_6015
    from .advantech import Adam_6024
    from .alicat import Alicat_M_Series
    from .caen import Caen_RSeries
    from .camera import Camera
    from .keysight import Keysight_33500B
    from .keysight import Keysight_36300
    from .keysight import Keysight_4000X
    from .ni import Ni_9000
    from .picotech import Picoscope
    from .rigol import Rigol_DP832
    from .rigol import Rigol_DS1000Z
    from .siglent import Siglent_SDG
    from .srs import SRS_DG535
    from .srs import SRS_DG645
    from .srs import SRS_CIS200
    from .tdkl import TDKL_GenH
    from .lakeshore import Lakeshore_224
    from .lakeshore import Lakeshore_372
    from .mks import GP_356
    from .mks import VQM835
    from .HP import HP_3478A
    from .HP import HP_33401A
    from .Keithley import Keithley_2400
    from .Keithley import Keithley_2001
    from .tenma import TENMA_72_2710
    from .trinity_power import TPI
    from .spellman import Spellman_SL
    from .vortran import Stradus
    from .hc_web import HCWebServer

    # the subpackages and utility, which the imports above used to load
    import hardware_control.instruments.HP as HP
    import hardware_control.instruments.Keithley as Keithley
    import hardware_control.instruments.advantech as advantech
    import hardware_control.instruments.alicat as alicat
    import hardware_control.instruments.caen as caen
    import hardware_control.instruments.camera as camera
    import hardware_control.instruments.hc_web as hc_web
    import hardware_control.instruments.keysight as keysight
    import hardware_control.instruments.lakeshore as lakeshore
    import hardware_control.instruments.mks as mks
    import hardware_control.instruments.ni as ni
    import hardware_control.instruments.picotech as picotech
    import hardware_control.instruments.rigol as rigol
    import hardware_control.instruments.siglent as siglent
    import hardware_control.instruments.spellman as spellman
    import hardware_control.instruments.srs as srs
    import hardware_control.instruments.tdkl as tdkl
    import hardware_control.instruments.tenma as tenma
    import hardware_control.instruments.trinity_power as trinity_power
    import hardware_control.instruments.utility as utility
    import hardware_control.instruments.vortran as vortran
else:
    __getattr__, __dir__, __all__ = lazy_imports(__name__, __file__)
