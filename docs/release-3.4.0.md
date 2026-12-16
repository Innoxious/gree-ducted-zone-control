# Gree Ducted Zone Control 3.4.0

## Upgrading from 3.3

Existing climate entities keep their unique IDs. The default room limits remain
16–21°C. No re-pairing, YAML import or room recreation is required.

- Open **Configure** on the controller to adjust the limits for all rooms.
  The allowed range is 16–30°C in half-degree steps. Existing temperatures
  outside the new limits remain visible. The integration sends no changes
  when you edit the limits.
- Check the **Always-open zone** diagnostic sensor on the master device.
  Home Assistant blocks closing a matching room. A panel zone without a
  discovered room controller appears on the sensor without a new climate
  entity. Existing manual protections remain active. For unsupported panels,
  edit the room and use **Advanced settings** to enable manual protection.
- Check automations that use Auto or Turbo. Master Auto controls room
  temperatures, so Home Assistant hides the target controls and rejects
  setpoint writes in that mode. Room Auto still means enabled. Turbo requires
  active Auto, Cool, Heat or Fan Only. Mode changes do not restore saved
  temperatures.

## New capabilities

- Setup preselects all discovered rooms and suggests editable names
  using both generations of GREE+ presets. Existing room names are preserved.
  The always-open diagnostic shows the panel name and zone number even
  for a passive outlet. Manual entry remains available if the name is missing.
- Compatible controllers support half-degree Celsius and whole-degree
  Fahrenheit targets. The integration verifies both parts of each setpoint.
  If rounding would exceed a configured limit, choose a nearby value inside
  the range. Older controllers without the precision field retain whole-degree
  Celsius control.
- The master device page shows the Wi-Fi firmware version when recognized.
  The new `gree.set_controller_temperature_unit` action changes the physical
  panel for all rooms. Use Home Assistant's own display preferences if you
  only want to change how temperatures appear in the app.
- The master device exposes native Save and two independent stored limits.
  Active limits narrow the allowed Home Assistant range for Heat, Cool and
  Dry. If Save blocks master Auto, Home Assistant explains how to turn it
  off. See the
  [energy saving guide](../README.md#energy-saving-and-panel-modes).
- Quiet requires active Auto, Cool or Heat. Holiday and I-Demand restrict
  fan changes. Holiday and low-temperature Dry show the fixed room target.
- The controller fault indicator uses the existing master poll.
- Fahrenheit writes use the GREE+ flag values at 61, 68, 77 and 86°F.
- Routine polling requests 16 master fields and six per room every 30 seconds.
  Room power changes send only power. Commands continue to use verified
  readback without automatic replay.

Thanks to [Twintop](https://github.com/Twintop/ha-gree-zone-controller) for
documenting the zone controller protocol and Wi-Fi firmware behavior.
