# Gree Ducted Zone Control

A locally maintained Home Assistant custom integration for Gree ducted heat
pumps with a zone controller. It communicates directly with the controller over
encrypted UDP on port 7000 and does not require a Gree cloud account.

Version 3.2.0 adds command readback verification to the learned-key recovery and
bounded diagnostic action introduced in 3.1.0. The integration has been tested
with Home Assistant 2026.8.1 and 2026.9.4.

## Hardware compatibility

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

The tested system’s Wi-Fi module reported firmware **V1.2.1**. Live tests
confirmed master power, operating mode, fan speed, zone power, and zone
setpoints. The model numbers above identify the zoning equipment. Check the
rating labels for the separate indoor and outdoor heat pump model numbers.
Compatibility may vary with the Wi-Fi module and firmware.

## Features

- One shared asynchronous coordinator per controller, polling every 30 seconds.
- Sequential zone reads, bounded retries, and serialized control transactions.
- Command verification against controller readback, with one delayed status
  recheck when necessary and clear errors if a requested setting does not stick.
- Validation of returned column names and values, including omitted properties.
- Master power, Auto/Cool/Heat/Dry/Fan Only modes, and eight fan settings.
- Room-zone enablement and target temperatures from 16 to 21 degrees Celsius.
- Optional external Home Assistant temperature sensor for each zone.
- AES-ECB and AES-GCM implementations. Live validation has covered AES-ECB;
  AES-GCM compatibility with ducted hardware remains unverified.
- Recovery after three consecutive polls where all zones fail to communicate
  or decrypt. Explicitly configured keys are preserved; commands are not replayed.
- A manual raw-property action, with request limits and separate reporting of
  missing properties, failed queries, and queries skipped at a deadline.

## Installation

The integration retains the domain `gree` and existing zone unique IDs for
compatibility. It occupies the same domain as Home Assistant's built-in Gree
integration and the RobHofmann custom integration; choose one implementation
for that domain. This is a YAML platform, without a UI configuration flow.

### HACS

1. If you already have a `custom_components/gree` directory, back it up outside
   `custom_components`. If HACS manages a different Gree integration, remove that
   integration from HACS before installing this one.
2. In HACS, open the three-dot menu and select **Custom repositories**.
3. Add `https://github.com/Innoxious/gree-ducted-zone-control` with type **Integration**.
4. Open **Gree Ducted Zone Control** in HACS and download it.
5. Add or retain the YAML configuration below, check the Home Assistant
   configuration, and restart Home Assistant.

### Manual installation

1. Download the source archive from the [latest release](https://github.com/Innoxious/gree-ducted-zone-control/releases/latest).
2. If you already have a `custom_components/gree` directory, back it up outside
   `custom_components` and remove it from there before copying the new files.
3. Copy the release's `custom_components/gree` directory to your Home Assistant
   `/config/custom_components/gree` directory.
4. Add or retain the YAML configuration below, check the Home Assistant
   configuration, and restart Home Assistant.

## Configuration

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
  target_temp_step: 1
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
| `target_temp_step` | No | `1`; does not change the protocol's whole-degree encoding |
| `temp_sensor` | No | External HA temperature entity |
| `encryption_version` | No | `1` for ECB, `2` for GCM |
| `encryption_key` | No | Device-specific 16-byte key; otherwise obtained by binding |
| `uid` | No | `0` |
| `max_online_attempts` | No | `3` consecutive failed polls before a zone becomes unavailable |
| `disable_available_check` | No | `false`; enabling it forces the entity to appear available |

Keep controller-level options consistent across entries. The shared coordinator
uses the timeout and optional encryption key from the first entry it loads.

## Known limitations

- Native room temperatures were not returned by the tested ducted controller's
  known local API. Without `temp_sensor`, a zone has no measured temperature.
- External sensors provide readings only; this integration does not use them
  to implement a replacement thermostat loop. The current implementation
  retains the last valid reading if an external sensor becomes unavailable.
- Zone `Auto` enables that zone. Heating or cooling is selected on the master;
  zones do not select independent HVAC modes.
- The master has no target-temperature control. Zones use a fixed 16–21°C
  range, and setpoint changes while a zone is off are ignored.
- Conventional split-system options such as swing, X-Fan, lights, and health
  controls are not implemented. Some legacy helper options remain accepted in
  YAML solely for configuration compatibility.
- A returned raw property does not establish that the physical unit has the
  corresponding feature. Diagnostic readings do not create sensor entities.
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

Status reads are split at 22 columns or 512 bytes of serialized inner JSON,
whichever comes first. The existing 22-column normal poll remains one request.
Limits are conservative defaults; the integration never deliberately probes
larger requests at startup.

## Command verification

Every control command is sent once. Its status readback is compared with the
settings explicitly requested: power, operating mode, fan speed, quiet mode, or
zone target temperature. Unrelated fields can change without causing an error.
The comparison uses protocol values; a zone target of 20°C is checked as `StTem=4`.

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
contact hardware.

## Origin and license

Derived from [Dmitry Golovach's ducted-zone fork](https://github.com/dgolovach/HomeAssistant-GreeClimateComponent-Ducted-ZoneControl),
originally forked from [RobHofmann/HomeAssistant-GreeClimateComponent](https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent).
The protocol was informed by [tomikaa87/gree-remote](https://github.com/tomikaa87/gree-remote).

See [NOTICE.md](NOTICE.md) for the changes from upstream and source provenance.
The inherited GNU GPL version 3 license is included in [LICENSE](LICENSE).
