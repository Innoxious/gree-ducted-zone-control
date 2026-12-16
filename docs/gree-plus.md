# GREE+ zone controller findings

## Evidence and scope

Static inspection of the Android package `com.gree.greeplus` version 1.19.5.7
from [Gree's app endpoint](http://grih.gree.com/app/GetAppLastVersion?name=com.gree.greeplus).
The endpoint is mutable. The inspected APK's SHA-256 was
`1859f9cabb5d6c83873fec0fc4547cdefa78ff4c2882a37afeb409c0110c177c`.

The relevant files in `assets/release.zip` are the master plugin
`Plugins/5000` and the room plugin `Plugins/5001`. In each, the home bundle
contains the preset lists and the common bundle supplies the English text.
The Android room editor in `classes2.dex` independently corroborates the
named presets. The app was never executed. The integration has no APK or
cloud dependency.

## Implemented in discovery

The room plugin chooses the second list if **any** of `IntProVer`,
`MainConProVer` or `SubConProVer` is at least 2. Otherwise it uses the
first list. Omitted version fields default to zero as in GREE+. A malformed
version with no positive evidence for the second list falls back to a generic
suggestion. Neither `InProtocol` nor Wi-Fi firmware identifies the list.

| RmType | First list | Second list |
| ---: | --- | --- |
| 0 | Zone | Zone |
| 1 | Host | Living |
| 2 | Guest | Lounge |
| 3 | Bedroom | Dining |
| 4 | Dining | Kitchen |
| 5 | Baby | Family |
| 6 | Study | Office |
| 7 | Coffee | Master Bedroom |
| 8 | Hovel | Bedroom |
| 9 | Playroom | Nursery |
| 10 | Kitchen | Guest |
| 11 | Bath | Media |
| 12 | Hall | Gym |
| 13 | Other | Games |
| 14 | Unknown | Other |

The spelling “Hovel” appears in the legacy English resources. Type 0 uses
the physical zone number, e.g. `Zone_3`, even if `RmNum` is missing. Other
types use `RmNum + 1` in the range 1–8, e.g. `Master Bedroom_2`. The separator
follows the tested wall panel. A failed lookup, invalid number or unknown
preset leaves the editable `Zone N` fallback. Regular rooms are named during discovery. Discovery never renames saved rooms.

## Always-open zone

The 5001 home bundle compares `VavleAllOn` (the wire spelling) with the
last digit of a room address. A match blocks closing the room and setting
its timer. Read-only responses agreed across the tested addresses. The wall
panel confirmed the value identified an always-open zone without a separate
room controller. That explains why it was absent from `subList`. A direct
status read at the designated address still returned its preset, index and
protocol version. The name does not imply an independently controllable room.

The integration matches single-digit designations to exact zone IDs. It
does not assume that a multi-digit ID sharing the last digit is the same
room. Manual protection remains available. The app observations do not
establish how other controller families encode this setting.

## Controls and diagnostics

These describe the app UI. They do not establish what every controller accepts.

- **Energy saving.** The Energy view stores a heating ceiling
  (`HeatSvStTemMax`) and a cooling floor (`CoolSvStTemMin`) as offsets from
  16°C. When `EnSvSt` is active, the room picker applies the floor in Cool and
  Dry and the ceiling in Heat. The Fahrenheit conversion also uses
  `CSvStTemMinFlg` and `HSvStTemMaxFlg`. The master's energy-saving mode
  list omits Auto. These controller limits are separate from the configurable
  Home Assistant limits. Editing HA limits never writes the panel settings.
  The app editor sends both offsets with Save enabled. A live Wi-Fi test
  confirmed a single heating offset can be stored and restored with Save off.
  The integration writes one field per action to avoid overwriting another
  setting or enabling Save while editing a limit.
- **Fan controls.** The 5000 fan handler blocks Quiet in Fan Only, selects Low
  and clears Quiet in Dry, and excludes Turbo from Fan Only, Dry and Auto.
  The integration allows Turbo in powered Fan Only and Auto based on
  [live controller readback](protocol.md#master-limits-and-status).
  Selecting Quiet sends `Quier=1` without specifying a speed. The integration
  currently pairs Quiet with Low. Compare actual readback before changing it.
- **Special modes.** The room picker locks at 8°C for Holiday (`OMod=1`) and
  12°C for low-temperature dehumidification (`LowDeHumi=1`). The master
  blocks fan selection during Holiday or I-DEMAND (`Demand=1`). The room
  temperature handler gates I-DEMAND on `InProtocol < 21`. One positional
  parser in the common bundle appears to reuse the error field's index for
  demand and protocol values. Validate those conditions by named properties.
- **Errors and indicators.** The app treats nonzero `AllErr` as a general
  malfunction. It maps `Dred` values 1–3 to separate indicators. Neither
  establishes a fault-code dictionary or an instantaneous power measurement.
  No native ambient-temperature or live damper-position field was evident
  in the zone status lists.
- **Temperature encoding.** The room picker offers whole degrees from 16–30°C
  or 61–86°F. Its Celsius writes clear `StFahFlg`, so the app alone cannot
  confirm half-degree hardware support. All 26 pairs in its Fahrenheit table
  now match the integration in both directions. At 61, 68, 77 and 86°F it
  sends a zero flag. Legacy pairs still decode, and write verification
  requires an exact match of both fields. Physical Fahrenheit writes remain
  unverified.
