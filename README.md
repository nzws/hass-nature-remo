# Nature Remo Cloud for Home Assistant

A Home Assistant custom integration that controls appliances registered in
[Nature Remo](https://nature.global/) through the Nature cloud API.

> [!WARNING]
> This is an unofficial integration. It is not affiliated with, endorsed by, or
> supported by Nature Inc. or the Home Assistant project. It sends commands to
> real appliances in your home. **Use at your own risk.**

It is built for air conditioners that other integrations handle poorly:

- Every mode works, including auto, dry and fan-only, whose temperature lists
  are relative offsets or empty.
- Vendor-specific functions the API lists for an air conditioner, such as
  Daikin's powerful, humidify and night set mode, are available as entities.

## Requirements

- Home Assistant 2026.10 or later.
- A Nature Remo account and an access token.

## Installation

1. In HACS, open the menu, choose **Custom repositories**, and add
   `https://github.com/nzws/hass-nature-remo` as an **Integration**.
2. Install **Nature Remo Cloud** and restart Home Assistant.
3. Create an access token at <https://home.nature.global/>.
4. Go to **Settings > Devices & services > Add integration**, choose
   **Nature Remo Cloud**, and paste the token.

The integration uses the domain `nature_remo_cloud`, so it can run next to
other Nature Remo integrations while you migrate.

## Entities

| Source | Entities |
| --- | --- |
| Remo unit | Temperature, humidity, illuminance and last motion sensors, for the values the unit reports |
| Air conditioner | Climate entity, auto temperature offset, and one entity per vendor-specific function |
| Light with on and off buttons | Light entity, plus a button for every other preset |
| Light with a toggle button only | Buttons |
| TV | A button for every preset |
| Any appliance | A button for every learned signal |

The illuminance value is what the Remo reports. Nature does not document its
unit, so the sensor has none: treat it as a relative brightness.

The last motion sensor is a timestamp. The API reports when movement was last
seen, not whether there is movement now.

Light and TV appliances are implemented from the API specification and have
not yet been verified on real hardware.

## Air conditioners

### Modes and temperature

The climate entity's target temperature is always an absolute set point. Its
minimum and maximum cover all modes, and a requested value is moved to the
nearest value the destination mode offers.

Modes without a set point (auto, dry and fan-only on most units) show no
target temperature. To switch to a mode and set its temperature in one step,
call `climate.set_temperature` with both `hvac_mode` and `temperature`.

### Auto temperature offset

In auto mode the remote control sends an offset, not a temperature: how far
above or below its own target the unit should aim, for example -8 to +8. This
is the **Auto temperature offset** number entity. It is available while the
unit runs in auto mode.

### Power

Only a request that names a mode starts a stopped unit: turning it on, setting
the HVAC mode, or `climate.set_temperature` with `hvac_mode`. Changing the
temperature, fan or swing of a stopped unit stores the value and leaves the
unit off.

### Vendor-specific functions

Each function the API lists becomes an entity on the air conditioner device:

| Function type | Entity |
| --- | --- |
| On or off | Switch |
| Several options | Select |
| Time of day | Switch, plus a time entity that holds the time |

A function is unavailable while the unit is off, while the current mode does
not offer it, and while it conflicts with another active function.

An active function stays on while you adjust the temperature, fan or swing,
or change another function. The Nature API would otherwise turn it off with
every other setting it receives, so the integration sends the active functions
along with each change.

Functions with several options, such as humidify, are remembered per mode.
When you turn the unit on again, or return to a mode, the option that was last
active in that mode is turned back on. This survives a Home Assistant restart.
To stop a function from coming back, set it to off while the unit is running.

On/off and time functions, such as powerful and night set mode, end when the
unit stops or changes mode and are not turned back on.

## Request limit

The Nature API allows 30 requests per 5 minutes for the whole account, shared
with the official app and any other client. The integration polls every 60
seconds, which uses 10 of them, and adapts when the remaining count runs low:

- Once the remaining count is known, the last 3 requests of a window are
  left for other clients, so this integration alone does not lock them out.
  The count is unknown until the first response after a start, so the first
  request is sent without this check.
- Polling pauses while fewer than 5 further requests would remain for
  commands. Entities stay available and keep their last values.
- A command that cannot be sent fails with a message that says when the limit
  resets.

## Diagnostics

**Download diagnostics** on the integration includes the connection state, the
request limit, and the capabilities and settings of each appliance. Ids,
names, serial numbers, MAC addresses and the access token are not included.

## Development

Tools are managed with [mise](https://mise.jdx.dev/).

```sh
mise install
uv sync
mise run test        # pytest
mise run lint        # ruff
mise run typecheck   # mypy --strict
mise run generate    # regenerate wire types from openapi/swagger.json
mise run hass        # Home Assistant in Docker with this integration mounted
```

Wire types in `custom_components/nature_remo_cloud/api/generated.py` are
generated from the pinned OpenAPI document in `openapi/swagger.json`. CI fails
when the generated file is out of date.

Unit tests run against the Home Assistant version pinned by
`pytest-homeassistant-custom-component`.

`scripts/capture_fixtures.py` refreshes the anonymized test fixtures from a
real account. `scripts/probe_writes.py` checks how the API handles writes. It
sends real infrared signals to the first air conditioner of the account, so
run it only when that is acceptable. Both read `NATURE_REMO_TOKEN` from `.env`.

## License

The source code is licensed under the [MIT License](LICENSE). It is provided
"as is", without warranty of any kind. Use at your own risk.

The images in `custom_components/nature_remo_cloud/brand/` are not covered by
the MIT License. "Nature" and "Nature Remo" and their logo are trademarks of
Nature Inc., included only to identify the product this integration works
with. See [NOTICE](NOTICE).
