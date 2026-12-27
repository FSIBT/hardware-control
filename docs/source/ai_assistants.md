# Write Programs with an AI Assistant

Coding agents often know an old version of hardware-control. The file
[`SKILL.md`](https://github.com/FSIBT/hardware-control/blob/main/skills/hardware-control/SKILL.md)
tells them how to write programs and drivers for the current one, and to test them with simulated
instruments. It uses the [Agent Skills](https://agentskills.io) format, which many agents can load.

For Claude Code, run this in the folder of your project. Other agents look in other folders, see
their documentation:

```console
$ mkdir -p .claude/skills/hardware-control
$ curl -L -o .claude/skills/hardware-control/SKILL.md https://raw.githubusercontent.com/FSIBT/hardware-control/main/skills/hardware-control/SKILL.md
```

Then ask for what you need, for example:

> Write a program with hardware-control that sets the voltage of our Keysight E36300, plots the
> temperature of the Lake Shore 224, and has an alarm above 350 K.

Get the file again after an update of hardware-control.

:::{warning}
Check a program yourself before you use it with real instruments, above all limits, alarms, and
everything that turns an output on. Start it with `--dummy` first.
:::

To let an assistant read or set values of a program that is running, see `hc-mcp` in
[](remote_access.rst).

In dummy mode, with full remote access, `hc-mcp` also lets the assistant trigger and
clear faults of the simulated instruments. So it can test a whole program: ramp a high
voltage, trip a channel, and check that interlocks and alarms react, without any real
instrument.
