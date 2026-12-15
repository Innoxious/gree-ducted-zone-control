# Gree Ducted Zone Control 3.4.0

## Upgrading from 3.3

Existing climate entities keep their unique IDs. The default room limits remain
16–21°C. No re-pairing, YAML import or room recreation is required.

- Open **Configure** on the controller to adjust the limits for all rooms.
  The allowed range is 16–30°C in half-degree steps. Existing temperatures
  outside the new limits remain visible. The integration sends no changes
  when you edit the limits.
- Edit each room that the wall controller designates as **Always open**.
  The integration cannot detect that designation reliably. The option blocks
  close requests from Home Assistant and defaults to off.
- Check automations that use Auto or Turbo. Master Auto controls room
  temperatures, so Home Assistant hides the target controls and rejects
  setpoint writes in that mode. Room Auto still means enabled. Turbo requires
  active Cool or Heat. Mode changes do not restore saved temperatures.

## New capabilities

- Setup and the read-only discovery preview suggest editable room names
  using both generations of GREE+ presets. Existing room names are preserved.
  Manual entry remains available.
- Compatible controllers support half-degree Celsius and whole-degree
  Fahrenheit targets. The integration verifies both parts of each setpoint.
  If rounding would exceed a configured limit, choose a nearby value inside
  the range. Older controllers without the precision field retain whole-degree
  Celsius control.
- The master device page shows the Wi-Fi firmware version when recognized.
  The new `gree.set_controller_temperature_unit` action changes the physical
  panel for all rooms. Use Home Assistant's own display preferences if you
  only want to change how temperatures appear in the app.
- Routine polling requests five fields per address every 30 seconds.
  Room power changes send only power. Commands continue to use verified
  readback without automatic replay.

Thanks to [Twintop](https://github.com/Twintop/ha-gree-zone-controller) for
documenting the zone controller protocol and Wi-Fi firmware behavior.
