# Attribution and source provenance

Gree Ducted Zone Control is maintained by Innoxious.

The integration derives from:

- Rob Hofmann and contributors:
  https://github.com/RobHofmann/HomeAssistant-GreeClimateComponent
- Dmitry Golovach and contributors, who introduced ducted-zone addressing and
  controls:
  https://github.com/dgolovach/HomeAssistant-GreeClimateComponent-Ducted-ZoneControl
  Snapshot reviewed: `22d3174d57513c0e08435f221f2067c5a2af6761`.
- Reverse-engineered Gree protocol research:
  https://github.com/tomikaa87/gree-remote

The first public release, v3.2.0, incorporates changes by Innoxious first tested
in August and October 2026. These include an asynchronous UDP client, shared
zone polling, strict response validation, learned-key recovery, a read-only
diagnostic action, and verification of controller settings after commands.
The release also adds integration tests, installation and protocol documentation,
and HACS metadata. The original ducted-zone change and author history are retained
through the upstream fork.

The 3.4.0 changes draw on the protocol research published by Twintop in
[Gree Zone Controller](https://github.com/Twintop/ha-gree-zone-controller/tree/91ee9565ed5e870bb12f69f88d181f6b252f2d75),
including room discovery, firmware identification, mode codes and temperature encoding.

The integration icon and logo use the XE70-13/E touchscreen photograph from
page 3 of [Gree New Zealand’s 2024 Zone Control System brochure](https://www.greeac.co.nz/storage/Downloads/ZoneControl/Gree-Zone-Control-System-2024.pdf#page=3).
The photograph and Gree mark belong to their respective owners.

License: GNU General Public License, version 3. See LICENSE.
