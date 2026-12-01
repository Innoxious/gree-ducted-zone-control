# Repository agent guide

Keep implementation changes and tests for Gree Ducted Zone Control here.

- Read README.md and docs/protocol.md before changing controls or protocol code.
- Preserve the `gree` domain and existing climate unique IDs unless a migration
  is explicitly requested.
- Master/zone behavior and setpoint encoding differ from conventional Gree
  split systems. Do not replace them with stock upstream behavior.
- Run protocol tests and Ruff for relevant changes. Hardware checks need explicit
  reporting; a passing offline test does not prove physical behavior.
- Keep installation-specific configuration, credentials, device addresses,
  session keys, and personal information out of this repository and logs.
- Default to read-only hardware probes. Operating HVAC or other household devices
  requires a user request for the specific state change.
- Keep the inherited GPL-3.0 license and upstream attribution.
