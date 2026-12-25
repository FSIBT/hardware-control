"""Functions that several drivers use."""

import ctypes

import numpy as np


def converter_ulong_to_IEEE754(x):
    a = (ctypes.c_ulong * 1)(x)
    b = ctypes.cast(a, ctypes.POINTER(ctypes.c_float))
    return b.contents.value


def converter_IEEE754_to_ulong(x):
    a = (ctypes.c_float * 1)(x)
    b = ctypes.cast(a, ctypes.POINTER(ctypes.c_ulong))
    return b.contents.value


def simulated_waveform(channel: int) -> np.ndarray:
    """A trace with 500 points and some noise, for dummy mode.

    Has the times in s in the first row and the values in the second one, like a real
    waveform. Each channel has another oscillation, which slowly decays.
    """
    times = np.linspace(0, 1e-3, 500)
    decay = np.exp(-times * 1500 * (1 + channel % 2))
    values = np.sin(2 * np.pi * 2000 * (1 + channel) * times) * decay
    values = (1 + channel) * values + np.random.normal(0, 0.05, len(times))
    return np.array([times, values])
