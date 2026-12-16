# Ducted protocol observations

The maintained controller uses encrypted local UDP on port 7000. The tested
hardware uses AES-128-ECB, with PKCS#7 padding and a device key obtained by binding.
The client also implements GCM, which has not been validated on ducted hardware.

## Zone addressing

The outer packet addresses the base controller MAC. The inner status request
uses the base MAC followed by a two-digit decimal zone number, such as `00` or
`01`. Commands address that extended MAC using `sub`.

Zone 0 represents the master on the tested setup. It controls `Pow`, `Mod`,
`WdSpd`, and `Quier`. Room zones use `Pow` for enablement and `StTem` with `StFahFlg` for targets.

## Evidence for 3.4.0

The local module returned `hid` identifying firmware `U-W05SAV1.27.bin` while
`ver` returned `V1.2.1`. The latter alone cannot identify the installed image.
This matches the version in [Twintop’s protocol observations](https://github.com/Twintop/ha-gree-zone-controller/blob/91ee9565ed5e870bb12f69f88d181f6b252f2d75/docs/PROTOCOL.md).
The observations below combine that research with GREE+ plugin analysis.
The matching image adds confidence but does not verify every installation.

- A legacy `subDev` request returns a `subList` containing the master and
  addressable rooms. A room being present or having `Pow=1` does not establish
  that it must remain enabled. Valve flags are insufficient evidence too.
- The panel designation `VavleAllOn` can identify a zone without a room
  controller in `subList`. Read it as an optional field on each address.
  Accept integer IDs 1–9 and match the entire zone number. The encoding of
  larger IDs, multiple designations and a disabled setting remains unverified.
  A missing field does not clear previous protection during the session.
- The `name` property identifies the gateway. For room names, discovery
  reads `VavleAllOn` with `RmType`, `RmNum`, `IntProVer`, `MainConProVer` and `SubConProVer`
  together per listed room, within a shared five-second budget. For an unlisted
  always-open outlet, a separate read at its address has a three-second budget.
  A valid name does not add the outlet to the list of controllable rooms. See the
  [GREE+ preset rules and additional plugin findings](gree-plus.md).
- Master `Mod` codes are 1 Cool, 2 Heat, 3 Dry, 4 Fan and 5 Auto. Power is
  separate. The Home Assistant room mode Auto means enabled. It does not send
  a master mode command. In master Auto, a room setpoint may read back
  successfully and still revert 13–20 seconds later.
- In Celsius the room target is `16 + StTem + 0.5 * StFahFlg`. The 16°C
  offset stays fixed even if the user changes the lower limit. In Fahrenheit
  the flag selects between whole Fahrenheit values sharing a Celsius code.
  Omitting the flag on a write can leave a previous bit set.
- Changing the master mode over Wi-Fi does not require restoring room targets.
  This integration keeps no per-mode history and issues no restore writes.
- Turbo (`WdSpd=6`, `Quier=0`) remained set through five seconds in Cool
  and Heat and through 23 seconds in Auto and Fan Only. In Dry the first
  read returned speed 6, then the controller reverted to Low within five
  seconds. These observations verify Wi-Fi readback only.

## Master limits and status

The [LE60-13/GH manual](https://greeac.co.nz/storage/Downloads/ZoneControl/GreeNZ-Zone-Controller-Manual-0723.pdf#page=10)
describes Save, Holiday and low-temperature Dry. See the
[GREE+ findings](gree-plus.md#controls-and-diagnostics) for the property names.
Each Save action reads the master under the command lock, writes only the
requested field, then verifies both offsets, both flags, the unit and Save.
The command is never replayed. A master Auto request checks `EnSvSt` under
the command lock. If Save is active, the request fails before sending a
command. This follows the GREE+ mode list. Live Auto tests used Save off.
A room write rechecks the operating mode and
active limit before sending the encoded target. A missing active limit or
a conflict with the configured range prevents a write.

The controller returned all 17 requested master properties together. A live
single-field heating ceiling change with Save off was read back and reversed.
All 17 values matched the original snapshot after restoration. The operator
also confirmed that the wall panel enforces active Save limits. Active special
modes and Fahrenheit writes were checked against documentation, app code or
simulations only. Routine polls now omit the unused DRED field.

Quiet is offered in powered Auto, Cool and Heat. Holiday and I-Demand block
explicit fan changes. The GREE+ room plugin only locks I-Demand temperature
changes below indoor protocol 21. The integration follows this check and does
not assume a fixed target on newer controllers.

## Fan control in Dry mode

The integration blocks explicit master `WdSpd` and `Quier` changes if either
the freshly read state or the proposed state has power on and `Mod=3` (Dry).
This check runs under the command lock before the write. Power and mode
commands still carry the current fan fields in the full master packet.
With `Pow=0`, a retained `Mod=3` allows fan preselection. Room `StTem` writes
are independent of the master mode.

## Returned properties

The tested controller returned these 22 columns in earlier diagnostic polls:

```text
Pow Mod StTem WdSpd EnSvSt StFahFlg ColdMod HeatSvStTemMax CoolSvStTemMin
TemUnit IndoorType OMod LowDeHumi Quier RmType RmNum VavleAllOn
CSvStTemMinFlg HSvStTemMaxFlg AllErr InProtocol Demand
```

Power, mode, temperature, unit and fan fields have documented uses.
Names suggesting faults, demand, energy saving, or limits are not a complete
semantic specification. Keep them read-only until behavior and encoding are
established on hardware.

Unsupported properties can be omitted from replies. Match each returned value
to the returned column name. If `cols` is absent, accept positional mapping only
when the returned count exactly matches the requested count. Retain zero as a
valid value. A returned value alone does not prove that the physical unit
implements a feature.

## Native room temperatures

The tested device did not return `TemSen`, `OutEnvTem`, `DwatSen`, `InEnvTem`,
`EnvTem`, `RoomTem`, `RmTem`, `IndoorTem`, `ZoneTem`, `ActualTem`, `ActTem`,
`ReturnTem`, `CoilerTem`, `InletTem`, or `TIndoor`.

This is a limitation of the known Wi-Fi API, not proof that the physical
zone-control system lacks temperature sensors. External HA sensors can populate
the climate entity's measured temperature.

## Upstream review, 3 October 2026

- The ducted fork's last commit is from November 2024:
  https://github.com/dgolovach/HomeAssistant-GreeClimateComponent-Ducted-ZoneControl
- At the time of this review the original upstream had a stable 4.x implementation and a separate 5.0
  rewrite. Zone support subsequently shipped in [gree-climate 5.0](https://github.com/hass-gree/gree-climate). Original project:
  https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent
- Automatic re-binding after a learned key becomes stale is worth adapting:
  https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent/pull/442
- Read-only selected/all-property queries are useful investigation tools:
  https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent/blob/5.0-dev/docs/actions.md
- Request size/count limits and bounded diagnostic sweeps matter when probing
  more columns:
  https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent/pull/510
- Proposed inverter/error sensors were closed without merging. The discussion
  explains why a returned property is insufficient to establish physical support:
  https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent/pull/502

Candidates investigated include `TemsSenOut`, `InEvaTem`,
`HumSen`, `FaultDisplay`, `CompressorFqy`, and `CompressorTem`. These were not
returned in the off/fan-only checks described below. An evaporator temperature must not automatically
be presented as room temperature. Controller revision fields `IntProVer`,
`MainConProVer`, and `SubConProVer` were mentioned in the ducted author's research
but are not part of the previous 22-column poll:
https://github.com/tomikaa87/gree-remote/issues/59#issuecomment-2495886176

## Live follow-up: TemsSenOut and InEvaTem, 3 October 2026

Both names were queried using read-only status requests with the heat pump off.

- Two rounds covered master zone 0 and configured room zones 1–4.
- Each round queried `Pow`, each candidate individually, and the three names
  together. Four additional requests used the base controller MAC without a
  zone suffix. In total, 44 status requests were sent.
- All requests returned success (`r: 200`). Each single-temperature query
  returned empty `cols` and `dat` lists. Combined requests returned only
  `Pow: 0`; neither candidate appeared in any reply.
- `Pow` returned correctly on every tested address, confirming that the empty
  temperature results were not a general communication failure.
- No HVAC command was sent. No sensor entity was added because there was no
  returned measurement to expose.

These two names are not exposed through the tested local API while the unit is
off. The later fan-only check below also omitted them; heating and cooling remain
untested.

## Expanded diagnostic audit, 3 October 2026

42 off-state and 37 low-speed fan-only status requests were answered without
communication failures. Candidate batches covered all five configured zones;
individual candidate requests also covered master zone 0 and the unsuffixed
base controller address. No oversized-request or live key-rotation fault was
induced.

Neither operating state returned `CompressorFqy`, `CompressorTem`, `InEvaTem`,
`EnvTem`, `TemsSenOut`, `OutEnvTem`, `TemSen`, `PM2P5`, `JFErrorCode`,
`FaultDisplay`, `HumSen`, `DwatSen`, `Dfltr`, or `ReplaceHEPA`. The existing
`AllErr` and `Demand` values were zero. Their meanings remain insufficiently
decoded for fault descriptions or a demand sensor. Heating/cooling operation
could expose different data and has not been checked.

## Recovery and diagnostic bounds in 3.1.0

Key recovery counts whole normal polls, rather than requests or individual zone
failures. Three consecutive polls where every zone has a network/timeout or
decryption failure clear only a learned session key. A successful zone read or
a protocol validation failure breaks that streak. The next normal poll binds
again. Explicit keys are retained; a failed control command is never replayed.
Overlapping interval refreshes are skipped while one refresh is already pending.

In 3.1.0 the bounds were 22 columns and 512 bytes of inner JSON. Version 3.4.0
reduces the cap to 20 columns and requests 16 master fields and six per room.
The manual action uses a single candidate plus the known `Pow` response check.
An empty reply is a query error rather than proof of absent hardware. Diagnostic
queries share the coordinator lock and yield between candidates; they never
change normal snapshots, availability, or key-recovery counters. See the README
for action input limits, deadlines, and response fields.

Deployment validation on Home Assistant 2026.9.4 passed on 3 October 2026:

- Configuration check valid; core restarted with all five climates available.
- The response-only action registered and successfully queried master and room
  entities. A 32-property request returned 22 known values and ten missing names,
  with no errors or skipped requests. A 33-property request was rejected.
- HA climate API calls selected fan-only mode and Low fan speed. The diagnostic
  action independently read back `Pow=1`, `Mod=4`, `WdSpd=1`, and `Quier=0`.
- All 39 offline tests and Ruff passed. Key rotation is covered by simulated
  timeout/decryption failures, not by live Wi-Fi re-pairing of the controller.

## Command verification in 3.2.0

The coordinator checks the explicit change fields against actual controller
readback after sending a command once. Master commands can change `Pow`, `Mod`,
`WdSpd`, and `Quier`; room commands can change `Pow` and `StTem`. Empty requests
or unsupported change fields are rejected before reading or writing the device.
The climate platform continues to encode values using the existing mappings.

The first validated readback is published. If any requested fields differ,
the coordinator holds its existing request lock, waits one second, and fetches
one further status readback. That actual state is also published; a persistent
mismatch raises `GreeCommandVerificationError`, which the climate platform
surfaces as a Home Assistant action error. Only explicit change fields are
compared, including legitimate zero values. Unrelated status changes do not
fail the command. A failed delayed read leaves the previous valid actual
snapshot intact and propagates the communication/protocol error.

Reads retain the existing bounded communication retries. No command is
automatically replayed, and mismatches do not increment key-recovery counters
or make an otherwise responsive controller unavailable. No temperature
freshness, HomeKit configuration, or additional sensor behavior is changed.

Validation on Home Assistant 2026.9.4, 3 October 2026:

- All 57 offline tests and Ruff passed. Independent review covered persistent
  mismatches, delayed settling, partial success, single-write guarantees, and
  serialization. Rejected/ignored commands were simulated rather than forced
  on the live controller.
- Configuration check valid; HA core restarted and the configured climates loaded.
- Live HA climate actions and independent property queries verified master
  power, fan-only mode, Low fan speed, room power, and encoded room setpoints.
  The room target was changed and restored while the master stayed fan-only.
