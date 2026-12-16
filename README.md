# Gree Ducted Zone Control

A locally maintained Home Assistant custom integration for Gree ducted heat
pumps with a zone controller. It communicates directly with the controller over
encrypted UDP on port 7000 and does not require a Gree cloud account.

Version 3.4.0 keeps the existing climate entities and the default 16–21°C room
limits. You can widen those limits, discover rooms during setup and protect
rooms that must stay enabled. Changing the master mode does not recall saved
room temperatures. In Auto the controller manages the targets itself.

## Hardware compatibility

![Gree XE70-13/E touchscreen wall controller](custom_components/gree/brand/logo.png)

The tested setup uses the **Gree Zone Control System LE60-13/GH** for ducted heat
pumps. Gree’s 2024 brochure describes this system for **Gree U-Match** ducted
units and lists these model numbers. [Gree Zone Control System brochure](https://www.greeac.co.nz/storage/Downloads/ZoneControl/Gree-Zone-Control-System-2024.pdf#page=5)

| Hardware | Model listed by Gree |
| --- | --- |
| Zone Control System | `LE60-13/GH` |
| Zone control interface | `Z4K252AJ` |
| Wired touchscreen controller | `XE70-13/E` |
| G-Cloud Wi-Fi controller for Gree+ | `ME31-00/C13` |
| RF room remote and temperature sensor | `LE60-13/C1` |

The tested Wi-Fi module reports **V1.2.1** in `ver`. Its `hid` image name
`U-W05SAV1.27.bin` identifies the installed firmware as **1.27**. Prior live tests
confirmed master power, operating mode, fan speed, zone power and whole-degree
setpoints. Live 3.4.0 checks also confirmed room discovery, the always-open
zone name, Save limits and [Turbo readback](docs/protocol.md). Physical
Fahrenheit writes remain unverified. The model numbers above identify the
zoning equipment. Check the
rating labels for the separate indoor and outdoor heat pump model numbers.
Compatibility may vary with the Wi-Fi module and firmware.

## Features

- One shared asynchronous coordinator per controller, polling every 30 seconds.
- Sequential zone reads, bounded retries, and serialized control transactions.
- Command verification against controller readback, with one delayed status
  recheck when necessary and clear errors if a requested setting does not stick.
- Validation of returned column names and values, including omitted properties.
- Master power, Auto/Cool/Heat/Dry/Fan Only modes, and eight fan settings.
  Quiet requires active Auto, Cool or Heat. Turbo works in active Auto,
  Cool, Heat and Fan Only. Dry, Holiday and I-Demand block fan changes. Ordinary fan speeds
  can be preselected with the master off.
- Native energy saving, independent heating and cooling limits, a controller
  fault indicator and an always-open zone diagnostic.
- Room enablement and half-degree Celsius targets within configurable limits.
- Optional external Home Assistant temperature sensor for each zone.
- AES-ECB and AES-GCM implementations. Live validation has covered AES-ECB;
  AES-GCM compatibility with ducted hardware remains unverified.
- Recovery after three consecutive polls where all zones fail to communicate
  or decrypt. Explicitly configured keys are preserved; commands are not replayed.
- A manual raw-property action, with request limits and separate reporting of
  missing properties, failed queries, and queries skipped at a deadline.

## Installation

The integration shares the `gree` domain with built-in Gree Climate and the
RobHofmann custom integration. Use one implementation for that domain. Back up
any existing `custom_components/gree` directory outside `custom_components`
before replacing it.

### Marketplace · Home Assistant 2026.11 and later

1. Open **Settings → Marketplace → Add from link**.
2. Connect GitHub if prompted, then enter
   `https://github.com/Innoxious/gree-ducted-zone-control`.
3. Install **Gree Ducted Zone Control**, then restart Home Assistant.

### HACS · Home Assistant 2026.8 through 2026.10

1. Open HACS and select **Custom repositories** from the three-dot menu.
2. Add `https://github.com/Innoxious/gree-ducted-zone-control` as an **Integration**.
3. Download **Gree Ducted Zone Control**, then restart Home Assistant.

### Manual installation

1. Download and extract the source archive from the [latest release](https://github.com/Innoxious/gree-ducted-zone-control/releases/latest).
2. Copy its `custom_components/gree` directory to `/config/custom_components/gree`
   in Home Assistant. Move an existing copy out of `custom_components` before copying.
3. Restart Home Assistant.

### Set up a controller and rooms

1. On your router, find the local IP address of the Gree Wi-Fi module in the
   connected devices list. Note its MAC address in case automatic lookup fails.
   A DHCP reservation keeps the IP address stable.
2. Open **Settings → Devices & services → Add integration** and select **Gree
   Ducted Zone Control**. Enter the module IP or hostname. The wizard can
   look up the MAC address or accept it manually.
3. All detected rooms start selected. Deselect any you want to skip. If
   the controller reports a known preset, the wizard selects the matching
   GREE+ name list automatically and suggests a name such as **Office_2**.
   You can edit the suggestion. Unknown presets use **Zone N**. If discovery
   is unavailable, use **Add a room** and enter the number from the wall
   controller. A Home Assistant temperature sensor is optional. If the panel
   designates an always-open zone without a discovered room controller,
   the wizard reads its panel name directly and offers a manual fallback
   if that fails. If detection is unavailable, mark **Always open**
   manually for rooms designated that way on the panel. Select
   **Finish setup** when ready.
4. Verify that **Devices & services** shows one master climate entity and one
   per room you added. The master sets heating, cooling and fan speed. Room
   entities enable their zones and set room target temperatures.

Use the integration’s room controls under **Devices & services** to add or
edit rooms later. The controller setup form has an **Advanced connection
settings** section for custom UDP ports and encryption settings.

### Configure room controls

- Set the controller's minimum and maximum room targets during setup or use
  **Configure** on the existing integration entry. The default is 16–21°C.
  Choose limits between 16 and 30°C in 0.5°C steps. They apply to all rooms
  on that controller. Changing limits sends no temperature commands. A target
  set on the panel outside your limits still appears in Home Assistant.
- The master device’s **Always-open zone** diagnostic sensor shows the panel
  number and name, for example **Zone 7 · Kitchen_1**. Attributes include the source,
  whether a room controller was discovered and the room name when configured.
  Discovery runs once per load when a designation is available. A failed
  discovery leaves the controller status unknown. An unlisted zone gets
  no climate entity. The panel name refreshes every ten minutes. If the
  panel cannot supply a name, enter one under **Configure**.
- The integration blocks closing a matching room, including through automations.
  It continues to report actual power and leaves master power independent.
  Detection supports zone numbers 1–9. Missing or conflicting readings give
  an unknown sensor state. Conflicting candidates remain protected. Edit a
  room under **Advanced settings** to add manual protection when needed.
  Existing manual settings still apply, including in YAML. Changing protection
  sends no command. The diagnostic sensor requires a wizard or imported entry.
- To check the Wi-Fi module firmware, open the master device in Home Assistant.
  The wizard-based integration reads the version at setup when available.
  YAML users can query `hid` with the read-only action below.
- **Turbo** requires active Auto, Cool, Heat or Fan Only. Ordinary speeds
  remain selectable while off. In Dry the controller manages the fan.
- For a deliberate change to the wall panel's unit, use
  `gree.set_controller_temperature_unit` on the master. This affects every
  room. The controller reinterprets the stored values, so check room targets
  afterwards. Home Assistant can display your preferred unit independently.

### Move an existing YAML setup to the wizard

1. After upgrading, open **Add integration → Gree Ducted Zone Control** and choose
   **Import existing YAML**. Select the controller and review the room count.
2. After saving, the imported entry waits for you to remove that controller's
   `platform: gree` entries from YAML. Back up your YAML first. Keep unrelated
   climate entries in the file.
3. In **Developer tools → YAML**, check the configuration and restart Home
   Assistant. The imported entry takes over with the same climate entity IDs.
   Verify each room before removing your backup.

## YAML configuration

In `configuration.yaml`:

```yaml
climate: !include climate.yaml
```

In `climate.yaml`, use the same controller host and base MAC for every zone:

```yaml
- platform: gree
  name: Zone Controller
  host: !secret gree_controller_host
  mac: !secret gree_controller_mac
  zone_id: 0
  master: true

- platform: gree
  name: Living Room
  host: !secret gree_controller_host
  mac: !secret gree_controller_mac
  zone_id: 1
  # Optional display step override. Omit for automatic precision.
  target_temp_step: 0.5
  # Optional; remove when you do not have an external temperature sensor.
  temp_sensor: sensor.living_room_temperature
```

Set `gree_controller_host` and `gree_controller_mac` in your own `secrets.yaml`.
The MAC is the controller's base MAC, without a zone suffix. Colons and hyphens
are accepted and normalized. Room zone IDs must match the physical controller.
Add one entry per configured room zone; only the master uses `master: true`.

| Option | Required | Default / purpose |
| --- | --- | --- |
| `host` | Yes | Controller IP address or resolvable hostname |
| `mac` | Yes | Base controller MAC address |
| `zone_id` | Yes | Zone number, 0–99; master normally uses 0 |
| `master` | No | `false`; set `true` for the master |
| `name` | No | `Gree Ducted Heatpump Zone` |
| `port` | No | `7000` |
| `timeout` | No | `3` seconds |
| `min_temp`, `max_temp` | No | Controller-wide Celsius limits, default `16` and `21`. Set on the master or use matching values across rooms. |
| `always_open` | No | `false`. Set on a protected room to prevent closing it. |
| `target_temp_step` | No | Optional display step override. Omit for automatic precision |
| `temp_sensor` | No | External HA temperature entity |
| `encryption_version` | No | `1` for ECB, `2` for GCM |
| `encryption_key` | No | Device-specific 16-byte key; otherwise obtained by binding |
| `uid` | No | `0` |
| `max_online_attempts` | No | `3` consecutive failed polls before a zone becomes unavailable |
| `disable_available_check` | No | `false`; enabling it forces the entity to appear available |

Keep controller-level options consistent across entries. The shared coordinator
uses the timeout and optional encryption key from the first entry it loads.

## Energy saving and panel modes

On the controller device, **Energy saving** switches the wall panel's Save
function on or off. The two number controls store a heating ceiling and a
cooling floor (also used in Dry) in whole degrees from 16–30°C. You can edit
the stored values while Save is off. Changes require the panel to use Celsius
and the master to be running in Cool, Heat, Dry or Fan Only. The controls are
unavailable if any required Save fields are missing. Master Auto remains visible. If you select it
while Save is active, Home Assistant explains how to turn off Energy saving
and leaves the current mode and limits unchanged. Room Auto still enables
the room.

With Save active, room controls use the overlap between the panel limit for
the current mode and the Home Assistant limits (default 16–21°C). If there is
no overlap, adjust either limit to restore temperature control. Changing the
Home Assistant limits alone never writes to the controller.

**Controller fault** reports a general problem. Panel features such as
Holiday, low-temperature Dry and I-Demand may be disabled on this model.
Their status flags are used internally to respect panel restrictions.
Rooms expose `temperature_lock` and, where applicable, `fixed_target_celsius`
when the panel controls their temperature. No room setpoint is replayed
when the lock clears.

## Known limitations

- Native room temperatures were not returned by the tested ducted controller's
  known local API. Without `temp_sensor`, a zone has no measured temperature.
- External sensors provide readings only; this integration does not use them
  to implement a replacement thermostat loop. The current implementation
  retains the last valid reading if an external sensor becomes unavailable.
- Zone `Auto` enables that zone. Heating or cooling is selected on the master;
  zones do not select independent HVAC modes.
- The master has no target-temperature control. Enable a room before setting
  its temperature. In master Auto, choose a manual mode first.
- Conventional split-system options such as swing, X-Fan, lights, and health
  controls are not implemented. Some legacy helper options remain accepted in
  YAML solely for configuration compatibility.
- A returned raw property does not establish that the physical unit has the
  corresponding feature. Raw diagnostic queries do not create sensor entities.
- The offline tests cover protocol parsing, crypto, recovery, action routing,
  and request isolation using small HA interface fakes. They do not emulate
  the full HA lifecycle or establish physical HVAC behavior.

## Read-only diagnostic action

Use `gree.get_prop_values` in Home Assistant Developer tools > Actions. Select
the master climate entity for controller properties or a room climate entity
for that zone. The action requires a response; scripts must capture it:

```yaml
action: gree.get_prop_values
data:
  entity_id: climate.zone_controller
  prop_list:
    - Pow
    - AllErr
    - Demand
    - InEvaTem
response_variable: gree_diagnostics
```

The response contains `zone_id`, `states`, `missing`, `errors`, and `skipped`.
Values in `states` retain their raw types, including zero. `missing` means the
controller answered but omitted that requested property; it does not prove
the feature is unsupported. `errors` maps failed properties to error types,
without exposing controller addresses or keys. `skipped` lists properties not
attempted before the deadline or after five consecutive failed requests.

An action accepts 1–32 distinct names of up to 64 characters, using letters,
digits, and underscores and beginning with a letter. It queries one candidate
at a time alongside `Pow` as a response check, with no read retries, a three-second
request deadline, and a 30-second total deadline including lock waits. It uses
the control/polling lock and releases it between candidates. It does not publish
raw values into climate state, alter availability, write device properties,
or scan all known names automatically. No property-query-all action is included.

Status reads are split at 20 columns or 512 bytes of serialized inner JSON,
whichever comes first. Routine polls request 16 master fields and six fields
per room. Each room still needs its own power reading.
Limits are conservative defaults; the integration never deliberately probes
larger requests at startup.

## Command verification

Every control command is sent once. Its status readback is compared with the
settings explicitly requested: power, operating mode, fan speed, quiet mode, or
zone target temperature. Save commands also verify both stored limits, their
flags, the panel unit and the Save switch.
For example, on a Celsius controller a 20.5°C target corresponds to
`StTem=4` and `StFahFlg=1`.

If the first readback differs, the integration waits one second and reads status
again while retaining the controller lock. If the settings still differ, the HA
action raises an error describing which settings did not take effect. The latest
validated actual state is published even on a mismatch; the requested state is
never substituted for the controller's reply. Communication failures propagate
as errors, and any earlier valid readback remains available. The existing bounded
read retries apply, but the command itself is never repeated automatically.

Turning a zone off checks its reported power only. It does not require the
controller to preserve unrelated mode or fan fields. This verification does not
depend on native room temperature readings.

Protocol observations and investigation candidates are in
[docs/protocol.md](docs/protocol.md).

## Development

Use Python 3.14 for the current validation environment:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check custom_components tests
```

The tests load the protocol modules without installing Home Assistant. The
`tests/gree/live_probe.py` script is an optional read-only hardware probe; it
requires the repository root on `PYTHONPATH`, reads the controller host and MAC
from standard input, and sends bind/status requests. CI does not run it or
contact hardware. The `Home Assistant setup` CI job tests the wizard, room
reloads and YAML import on Home Assistant with a simulated UDP controller.

## Origin and license

Derived from [Dmitry Golovach's ducted-zone fork](https://github.com/dgolovach/HomeAssistant-GreeClimateComponent-Ducted-ZoneControl),
originally forked from [RobHofmann/HomeAssistant-GreeClimateComponent](https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent).
The protocol was informed by [tomikaa87/gree-remote](https://github.com/tomikaa87/gree-remote).

See [NOTICE.md](NOTICE.md) for the changes from upstream and source provenance.
The inherited GNU GPL version 3 license is included in [LICENSE](LICENSE).
