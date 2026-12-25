# Migration Guide to Version 5.0.0

This guide lists what you may have to change in your program when you go from
version 4.2 to 5.0. The [changelog](CHANGELOG.md) has all changes.

## Your own drivers

Tell `add_parameter` the type of each parameter, and if you like also its unit
and what can be set:

```python
self.add_parameter(
    "CH1_V_SET",
    read_command="VOLT? (@1)",
    set_command="VOLT {},(@1)",
    type=float,
    unit="V",
    minimum=0,
    maximum=60,
)
```

- The post hooks run first, then the value is converted. If this fails, the
  error is logged once and the value is `None` until there is a correct one.
- A value to set is converted and checked first, then the pre hooks run. With
  `type=bool` a pre hook gets `True` and not the text `"True"`. Hooks such as
  `lambda value: "ON" if value == "True" else "OFF"` have to be changed to
  `lambda value: "ON" if value else "OFF"`.
- Without a type nothing is converted or checked.

## Hooks

- `make_negative` and `scaling_converter` return a float, `format_int` an int.
  Before, the result was text.
- `format_bool` accepts `True`, `1`, "True", "ON" and the same for off, and
  raises an error for anything else. Before, everything except the text "True"
  switched off.

## Values of the drivers

All drivers now return numbers, `True` and `False`, and not text:

```python
if app.get_instrument_parameter("psu", "CH1_V_OUT") > 5:  # no float() needed
```

You can still set a parameter with text. These have changed in another way:

- SRS DG535: set `CH<X>_DELAY` to a number and `CH<X>_RELATIVE_TO` to the name of
  a channel, not to a text such as "1,1e-6".
- `CH<X>_STATUS` of CAEN and Spellman contains `True` and `False`.
- Rigol DS1000Z: use "BOTH" and not "RFALI" for `TRIGGER_EDGE`.
- A value outside the limits is rejected. Some drivers used the nearest limit
  before, e.g. the Adam 6024 set 10 V if 12 V was asked for.
