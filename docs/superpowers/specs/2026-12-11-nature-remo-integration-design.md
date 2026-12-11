# Nature Remo integration for Home Assistant: design

Date: 2026-12-11
Status: approved 2026-12-11

## Intent

Build a Home Assistant custom integration that controls appliances registered
in Nature Remo through the Nature cloud API.

The owner uses a Daikin air conditioner behind a Nature Remo. Existing
community integrations fail them in two ways:

1. The climate entity stops responding when the air conditioner is in auto
   mode.
2. Daikin-specific functions (powerful, humidify, hot airflow, night set mode,
   and others) cannot be used.

The integration must be pleasant to use day to day, follow Home Assistant's
integration conventions, and be protected against regressions by tests and
strict typing.

## Evidence gathered

Read-only calls against the owner's account on 2026-12-11 and the published
OpenAPI document (`https://swagger.nature.global/swagger.json`, OpenAPI 3.0.3)
showed:

- Each air conditioner mode has its own value lists for temperature, fan
  volume, vertical direction and horizontal direction. All values are strings.
- `auto` mode temperatures are relative offsets: `-8` to `8` in steps of 0.5.
- `dry` and `blow` have the temperature list `[""]`. `dry` also has the volume
  list `[""]`. An empty string means "not settable in this mode".
- Daikin functions are listed in `aircon.range.extras`. Each has `id`, `text`,
  `description`, `type`, `availability`, and for `choice` an `options` list.
  Observed types are `choice` (two options `off`/`on`, or several options such
  as `40%`, `continuous`) and `time` (with `defaultTime`, for example `21:00`).
- `availability` is `available` or `hidden` and changes with the current mode.
- Extras are written as form fields named `extra.<id>=<value>`.
- `POST /2/appliances/{id}/aircon_settings` returns the whole updated
  appliance.
- Responses contain fields the spec does not describe (`revision`,
  `matter_bridged_device_state`).
- The rate limit is 30 requests per 5 minutes, reported in
  `X-Rate-Limit-Limit`, `X-Rate-Limit-Remaining` and `X-Rate-Limit-Reset`.
- The owner's account has one Daikin air conditioner, one `IR` appliance with
  three learned signals, a Remo Lapis (temperature, humidity) and a Remo mini
  (temperature).

That existing integrations crash on the relative and empty temperature values
is an inference from this data. Their source was not read.

## Goals

- Air conditioners work in every mode, including auto, dry and blow.
- Every extra function the API lists for an air conditioner is controllable.
- Remo sensors, lights, TVs and learned IR signals are available as entities.
- Setup is done entirely in the UI with a single access token.
- English and Japanese translations.
- Generated types from the OpenAPI document, `mypy --strict` clean.
- Tests cover each motivating failure by name, plus config flow, coordinator,
  API client and every entity platform.
- Installable through HACS.

## Non-goals

- Smart meters, ECHONET Lite appliances, EV switch, locks, Sesame bot, BLE
  macros, floor heaters, power distribution boards.
- OAuth2 login. A personal access token is enough for one household.
- The Remo Local API.
- Managing Nature Remo itself (creating, renaming, deleting, reordering).
- Publishing a standalone PyPI client library.
- Inclusion in Home Assistant core.

## Anti-goals

- An entity that raises or becomes unavailable because the API returned a
  value shape the code did not expect. Unknown values degrade one attribute,
  not the entity.
- Exhausting the rate limit, which would also lock out the official app's API
  access for the account.
- Sending an IR command the user did not ask for (for example re-sending
  settings on startup or on refresh).

## Constraints

- Home Assistant's rules for integrations: config flow, `DataUpdateCoordinator`,
  `ConfigEntry.runtime_data`, `has_entity_name`, translation keys, device
  registry, diagnostics with redaction, reauthentication.
- HTTP through Home Assistant's shared aiohttp session.
- Fully asynchronous: the API client, coordinator and every entity method
  are coroutines on Home Assistant's event loop. No blocking I/O and no
  executor jobs.
- No runtime dependency beyond what Home Assistant ships.
- Code, comments, documentation and commit messages in English.
- Python tooling managed with mise. A Docker-based Home Assistant is used for
  manual checks.
- Writes to the API emit real IR signals in the owner's home. Live write tests
  need the owner's explicit consent each session.

## Approaches

The main decision was how to turn the OpenAPI document into typed code.

1. **Generate models only, hand-write a thin client (chosen).**
   `datamodel-code-generator` produces types from the spec, checked into the
   integration. A small aiohttp client covers the endpoints in use. Light
   dependencies, tolerant of undocumented fields, and the form-encoded
   `extra.<id>` convention is handled in one obvious place.
2. **Generate the whole client** with `openapi-python-client`. Types for all
   48 paths, but it brings httpx and attrs, a large amount of unused code, and
   still needs manual handling for the form-encoded extras.
3. **Separate PyPI library.** Required for core integrations, not for custom
   ones. It doubles the release process. Approach 1 keeps the client in its
   own package directory so it can be extracted later.

The owner picked approach 1.

## Design

### Layout

```text
custom_components/nature_remo_cloud/
  __init__.py          setup, unload, platform forwarding
  manifest.json
  config_flow.py       user step, reauth step
  const.py
  coordinator.py       single DataUpdateCoordinator
  entity.py            base entities for Remo devices and appliances
  climate.py  number.py  sensor.py  switch.py  select.py  time.py
  button.py  light.py
  diagnostics.py
  strings.json  icons.json  translations/en.json  translations/ja.json
  api/
    client.py          aiohttp client, error mapping, rate-limit state
    errors.py          AuthError, RateLimitError(reset_at), ApiError, ConnectionError
    generated.py       generated wire types (do not edit)
    models.py          domain dataclasses and parsers
tests/
  fixtures/            anonymized API responses
scripts/
  generate_models      regenerate api/generated.py from the pinned spec
  capture_fixtures     fetch live responses and anonymize them
openapi/swagger.json   pinned copy of the spec
```

### Types and the boundary

Wire shapes are generated as `TypedDict`s (author's call). They cost nothing
at runtime, need no third-party library, and let mypy check every key the
parser reads. `openapi/swagger.json` is pinned in the repository. CI
regenerates and fails on a diff, and a scheduled job reports when the upstream
spec changes.

`api/models.py` parses wire dictionaries into frozen dataclasses once, at the
API boundary. Everything inside the integration uses those dataclasses and
does no further defensive checking. Parsing is tolerant: unknown keys are
ignored, an appliance of any other type keeps its learned signals and nothing
else, and a malformed single appliance does not fail the whole refresh. A list
element without an id does fail the whole response: dropping it would make
something the API still lists look deleted. The same holds for duplicate ids,
for an id shared by a device and an appliance, and for a signal id that
appears on two appliances: a snapshot is published only when every id
identifies exactly one thing.

The parse result keeps two things apart: the set of ids present in the raw
response, and the appliances that parsed. An appliance that is present but
failed to parse is reported as `MalformedAppliance(id)`. Presence, not
successful parsing, decides whether a device still exists.

Key domain types:

- `TemperatureRange`, one of:
  - `AbsoluteTemperatures(values)`: settable set points.
  - `RelativeTemperatures(values)`: offsets around the unit's own target.
  - `NoTemperature`: not settable in this mode.

  A list is relative when it contains a value equal to zero, absolute when it
  has numeric values and none is zero, and `NoTemperature` when it has no
  numeric values. Each value keeps its original string so that the exact
  string the API offered is what gets sent back (`"22"`, never `"22.0"`).
- `AirConMode`: temperature range, fan volumes, vertical directions,
  horizontal directions. The empty string means different things per field.
  For temperature it means "not settable". For volume and both directions
  the API defines it as "automatic", so it is kept as a valid option, shown
  as "Auto", and sent back as the empty string. A volume or direction list
  with fewer than two options offers no choice, so that feature is not
  offered in that mode.
- `AirConExtra`, one of `ToggleExtra` (choice with exactly `off` and `on`),
  `ChoiceExtra` (any other choice), `TimeExtra`, or `UnknownExtra` (kept for
  diagnostics, no entity). Each carries `id`, `text`, `description` and
  `available`.
- `AirConSettings`: mode, temperature string, volume, directions, power state,
  active extras, `updated_at`.

### API client

Endpoints used:

| Purpose | Call |
| --- | --- |
| Validate token, account identity | `GET /1/users/me` |
| Remo devices and sensor values | `GET /1/devices` |
| Appliances | `GET /1/appliances` |
| Air conditioner settings | `POST /2/appliances/{id}/aircon_settings` |
| Learned IR signal | `POST /1/signals/{id}/send` |
| Light button | `POST /1/appliances/{id}/light` |
| TV button | `POST /1/appliances/{id}/tv` |

The client maps HTTP 401 to `AuthError`, 429 to `RateLimitError` carrying the
reset time from the headers, other non-2xx to `ApiError`, and transport
failures and timeouts to `ConnectionError`.

Rate-limit budget (author's call). The limit is shared with every other
client of the account, so the server's headers are the source of truth. The
client owns a single budget object:

- It stores `remaining` and `reset_at` from the most recent response.
- All API traffic of a config entry is strictly serial (see Coordinator), so
  there is never more than one request in flight. Responses therefore arrive
  in the order the requests were sent, and a stale response can never raise
  `remaining` after a newer one lowered it.
- A caller reserves the number of requests it is about to send in one
  synchronous step before sending any of them. A reservation decrements the
  local `remaining` at once. Each response then replaces it.
- Once the current time passes `reset_at`, the stored `remaining` is treated
  as unknown and requests are allowed again. This is how the integration
  recovers after reaching zero.
- Once the remaining count is known, the integration does not spend the
  last 3 requests of a window. They are left for the account's other
  clients, such as the official app. The count is unknown until the first
  response after a start, so one request is sent without this check.
- A command reserves 1 and is refused unless at least 3 would still remain
  afterwards.
- A poll starts only if both of its requests fit while at least 8 would
  still remain afterwards: the 3 for other clients plus 5 kept for commands.
  The check is repeated before the second request against the count the
  first response reported, because another client may have spent requests
  in between. A poll refused at either point publishes nothing.
- A 429 without a reset header blocks requests for a full 5 minute window.
- A refusal raises `RateLimitError` with the reset time.
- No write coalescing is added in the first version.

Air conditioner writes send only the fields being changed. The API accepts
partial updates (see Verified API behavior).

### Coordinator

One coordinator per config entry. Every 60 seconds it fetches devices, then
appliances (2 of the 30 requests per 5 minutes), and publishes an immutable
snapshot keyed by id.

**Serialization.** One lock is held for a whole poll cycle and for each
command. Nothing else talks to the API. This gives three guarantees:

- A poll that started before a write can never publish after it and roll the
  write back.
- The budget sees one request at a time.
- A command decides what to send after it holds the lock, from the snapshot
  as it is at that moment. `toggle` on any entity that has one (climate,
  light, extra switch) is passed to the coordinator as a toggle intent and
  resolved under the lock, so two toggles issued while a poll is running
  send on, then off. These entities override `async_toggle` instead of using
  Home Assistant's default, which reads the state before the lock is taken.

Commands wait at most one poll cycle for the lock.

**Connection state.** Entity availability does not use the coordinator's
`last_update_success`, because that flag cannot tell a skipped poll from a
recovered one and is not updated by writes. The coordinator keeps its own
connection state, one of `ok`, `unreachable` or `auth_failed`, changed only
by the outcome of a real exchange with the API:

- A poll is judged as a whole. It sets `ok` only after both requests
  succeeded and the new snapshot was published. If either request fails, the
  poll sets the failure state and publishes nothing, so a half-successful
  poll never reports recovery.
- A command that got a 2xx response sets `ok`.
- A 4xx answer to a single command other than 401 and 429 leaves the state
  unchanged: the request was wrong, the service is reachable. The command
  fails with a translated error and affects nothing else.
- A transport failure, a timeout, a 5xx status or a real 429 sets
  `unreachable`. A failed poll also raises `UpdateFailed` so that Home
  Assistant logs it. Polling keeps its fixed 60 second interval. No extra
  backoff is added: a failing poll costs the same 2 requests a minute as a
  working one, and after a 429 the budget itself refuses requests until the
  reset time.
- A 401 sets `auth_failed`. Entities stay unavailable until reauthentication
  succeeds and the first poll after it sets `ok`.
- Whenever the state changes, on any path including TV and signal commands,
  all listeners are notified so every entity updates its availability at
  once.
- While the state is `unreachable`, polls reserve with command priority
  instead of keeping the 5 for commands. Unavailable entities cannot receive
  service calls, so the poll is the only way back, and holding requests for
  commands that cannot be issued would only delay recovery.
- A poll refused by the local budget is a skip. It sends nothing, changes
  neither the snapshot nor the connection state, and is logged at debug
  level and counted in diagnostics. A skip therefore keeps available
  entities available, so commands still reach the integration, and keeps
  unavailable entities unavailable, so an outage is not reported as
  recovered.
- On first setup, when there is no snapshot yet, the poll reserves with
  command priority.

An entity is available when the connection state is `ok` and its device or
appliance is present and parsed in the snapshot. Extras and the auto offset
add their own conditions (see Devices and entities).

**Other rules.**

- `AuthError` in a poll raises `ConfigEntryAuthFailed`, which starts
  reauthentication. `AuthError` in a command starts reauthentication
  explicitly with the config entry's `async_start_reauth` and then fails the
  service call with a translated error, because Home Assistant only starts
  it automatically from setup and coordinator updates.
- A command refused by the budget, or answered with 429, fails with a
  translated error that says when the limit resets.
- After a successful air conditioner write, the appliance in the response
  replaces the one in the snapshot and listeners are notified with
  `async_update_listeners`. `async_set_updated_data` is not used for this,
  because it restarts the polling timer and a steady stream of commands
  would then starve the Remo sensors of updates. No extra refresh request is
  made.
- After a successful light on/off write, the light's state in the snapshot is
  updated from the response if it carries one, otherwise from the command
  that was sent, and listeners are notified. The next poll reconciles it
  with the API.
- TV and signal writes have no state to update.
- Appliances and devices that appear later get entities without a reload,
  including ones that were removed and came back.
- An appliance's device name and its link to the Remo are refreshed from
  every snapshot.
- A device is removed from the registry only when its id is absent from a
  successfully fetched raw response. A `MalformedAppliance` keeps its device
  and entities, which become unavailable until it parses again.

### Config flow

- One step asking for the access token, with a link to
  `https://home.nature.global/` where tokens are issued.
- The token is validated with `GET /1/users/me`. The user id is the config
  entry's unique id, so the same account cannot be added twice. The entry
  title is the account nickname.
- Errors: invalid token, cannot connect, rate limited, unknown.
- Reauthentication asks for a new token and rejects one that belongs to a
  different account.

### Devices and entities

Each Remo unit is a device (manufacturer Nature, model and firmware from the
API). Each appliance is a device linked to its Remo with `via_device`. Entity
unique ids are built from API ids. Names use `has_entity_name` with
translation keys.

**Remo sensors.** Temperature, humidity and illuminance sensors (illuminance
without a unit: Nature does not document one), created only
for the values the unit reports. Motion is exposed as a timestamp sensor
"Last motion": the API reports only the time of the latest movement event, so
a binary sensor would be a guess.

**Air conditioner: climate entity.**

| Home Assistant | Nature Remo |
| --- | --- |
| `hvac_mode` off | `button=power-off` |
| `hvac_mode` cool / heat / dry / fan_only / auto | mode `cool` / `warm` / `dry` / `blow` / `auto`, power on |
| `fan_mode` | `air_volume` |
| `swing_mode` | `air_direction` |
| `swing_horizontal_mode` | `air_direction_h` |
| `native_current_temperature`, `current_humidity` | the parent Remo's sensors |

- Only modes the appliance lists and Home Assistant knows are offered. An
  unknown mode string from the API is kept for diagnostics, is not offered,
  and makes `hvac_mode` report `None` while it is active. Home Assistant
  rejects arbitrary `hvac_mode` strings, so passing one through would break
  the entity.
- Fan, swing and horizontal swing options, and whether each feature is
  supported at all, follow the current mode.
- The entity implements the `native_*` temperature members
  (`native_target_temperature`, `native_current_temperature`,
  `native_temperature_unit`). The older unprefixed names are deprecated in
  Home Assistant 2026.12 and stop working in 2027.11.
- The climate entity's target temperature is always an absolute set point.
  Home Assistant converts target temperatures between Celsius and
  Fahrenheit as absolute values, so an offset of 0 would display as 32 °F.
  - In a mode with absolute temperatures, `native_target_temperature` is the set
    point.
  - In every other mode (auto, dry, blow) it is `None`.
    Setting a temperature without also changing to a mode that has absolute
    temperatures raises a translated `ServiceValidationError`.
- Home Assistant validates a `set_temperature` call against the entity's
  current feature flags and min/max before the integration sees it. To keep
  `set_temperature` with an `hvac_mode` argument working from any mode:
  - the target-temperature feature is always declared when at least one mode
    has absolute temperatures;
  - `min_temp` and `max_temp` are the lowest and highest absolute value
    across all modes, and the step is the smallest step across them;
  - the integration then snaps the requested value to the nearest value
    offered by the destination mode.
- `set_temperature` with an `hvac_mode` argument changes both in one request.

**Air conditioner: auto mode offset.** A mode with relative temperatures gets
a number entity "Auto temperature offset" on the air conditioner device, with
min, max and step from the list (for example -8 to 8 in steps of 0.5). It is
available only while that mode is active and the unit is on. It uses a
temperature-difference unit so that it is never converted as an absolute
temperature. The values are snapped and sent back as the original strings.
- Turning on restores the last mode. It does not send temperature, fan or
  swing again. It does restore remembered multi-option extras (see below).
- While the unit is off, only a request that names a mode powers it on
  (author's call): `turn_on`, `set_hvac_mode`, and `set_temperature` with an
  `hvac_mode` argument. Temperature (without a mode), fan and swing changes
  must not start the unit. They are sent together with
  `button=power-off`, which stores them and keeps the unit off.
- Unknown volume or direction strings are passed through as-is rather than
  dropped, so a model with unusual values still works. Home Assistant accepts
  arbitrary strings for fan and swing modes.

**Air conditioner extras.** One entity per extra, attached to the air
conditioner device, named with the API's `text` and described by its
`description`:

- `ToggleExtra` becomes a switch.
- `ChoiceExtra` becomes a select with the API's options.
- `TimeExtra` becomes a switch plus a time entity. The time entity holds the
  wake-up time (initially `defaultTime`) and the switch turns the function on
  with that time.
- An extra whose availability is not `available` is shown as unavailable, so
  the entity list stays stable while the mode changes.
- Extras are unavailable while the unit is off, for the same reason as
  above.
- Extra state comes from `settings.extra`. An id absent from it is off, or
  at its default option.
- The API clears every extra a write does not name. The owner leaves
  humidify on for long periods, so the coordinator adds the extras that are
  currently on and available to every write that keeps the unit running in
  the same mode. Adjusting the temperature, fan or swing, or changing
  another extra, therefore leaves them on. An explicit value in the command
  wins, so turning an extra off still works.
- Power-off carries nothing: stopping the unit is meant to stop it.
- A change that starts the unit, or enters another mode, restores the
  multi-option extras (`ChoiceExtra`, such as humidify and dehumidify) that
  were last on in the destination mode. The owner asked for this: the API
  forgets them when the unit stops. On/off and time extras are momentary
  boosts and timers and are not restored.
- The coordinator records the active multi-option extras per appliance and
  mode whenever a snapshot shows the unit running, and persists them with
  Home Assistant's storage helper so a restart does not lose them. A
  stopped unit is skipped and keeps what it had. Removing the config entry
  deletes the stored data.
- If the API rejects a request that includes restored extras, the request
  is sent once more without them, so the user's own command still succeeds.
- Well-known ids (`powerful`, `humid`, `dehumid`, `hotwind`, `autoclean`,
  `new_sleep`) get translated names and icons. Unknown ids fall back to the
  API's `text`.

**Learned signals.** One button entity per learned signal, named after the
signal, on every appliance type that has signals. This covers `IR`
appliances, and also extra buttons the user taught to a TV, light or air
conditioner in the Nature app.

**Lights (`LIGHT` type).** A light entity with on/off, using the power state
the API tracks and marked as assumed state. Every other button the appliance
lists (brightness up/down, night light, and so on) becomes a button entity.

A light entity is created only when the appliance has both an `on` and an
`off` button. A light with only a toggle gets button entities alone.

**TVs (`TV` type).** One button entity per button the appliance lists. A media
player is not provided: power is a toggle over IR, so on/off state would be
unreliable.

The owner has no `LIGHT` or `TV` appliance. Both platforms ship in the first
version, tested against spec-shaped fixtures only, and the README marks them
as not yet verified on real hardware (author's call).

### Usability details

- Diagnostics download with token, ids, names, serial numbers and MAC
  addresses redacted, including the last rate-limit reading.
- Translated error messages for failed commands (rate limited, unavailable
  function, cannot connect).
- Sensible icons through `icons.json`.
- README in English: installation through HACS, creating a token, entity
  overview, how the auto mode offset entity works, known limitations.

### Tooling

- mise pins Python and uv. uv manages dependencies and the lock file.
- mise tasks: `lint` (ruff), `typecheck` (mypy strict), `test` (pytest with
  coverage), `generate`, `hass` (Docker Compose Home Assistant with
  `custom_components` mounted).
- GitHub Actions: lint, typecheck, tests, generated-code drift check,
  hassfest, HACS validation.
- `hacs.json` and a versioned `manifest.json`.

### Testing

- Framework: `pytest-homeassistant-custom-component`, HTTP mocked at the
  aiohttp layer, snapshot tests for entity states and diagnostics.
- Fixtures: the owner's real responses, anonymized by `capture_fixtures`
  (ids, names, serials, MACs and location replaced deterministically), plus
  hand-built `LIGHT` and `TV` appliances shaped from the spec, since the
  owner has none.
- Regression tests named for the motivating failures:
  - climate entity is available in auto mode with relative temperatures,
    reports no target temperature, and the offset number entity sets the
    offset
  - climate entity is available in dry and blow with empty temperature and
    volume lists
  - `set_temperature` with `hvac_mode` works from auto, dry and off into a
    mode with absolute temperatures
  - every extra type produces the right entity and sends `extra.<id>=<value>`
  - an extra with `hidden` availability is unavailable and rejects commands
- Also covered: parser tolerance (unknown fields, unknown appliance type,
  unknown extra type, malformed appliance), temperature string round trip,
  401 leading to reauth, snapshot update from the write response, entities
  added and removed dynamically, config flow at full branch coverage.
- Review-driven cases:
  - an empty-string volume or direction is offered as "Auto" and sent back
    as the empty string
  - two concurrent commands with one request left: exactly one is sent
  - a budget of zero recovers after the reset time without a restart
  - a poll does not start unless 8 requests would remain afterwards, and
    stops after its first request if the response reports too few, while
    commands still go through
  - a command is refused when fewer than 3 requests would remain
  - a poll whose first request succeeds and second fails does not report
    recovery
  - after a 401 every entity is unavailable until reauthentication and a
    successful poll
  - a skipped poll leaves available entities available and commands still
    reach the integration
  - a skipped poll after a failed one does not report recovery
  - a command that succeeds after a failed poll makes entities available
    again without postponing the next poll
  - two toggles issued while a poll holds the lock send on, then off, for
    climate, a light and an extra switch
  - a 4xx answer to one command leaves every other entity available
  - a failed signal command makes all entities unavailable at once, and a
    later successful one makes them available again
  - while unreachable, a poll runs even below the reserve and recovers
  - a 401 on a command starts reauthentication
  - a learned signal on a TV appliance gets a button
  - `set_temperature` with `hvac_mode` while off powers the unit on, and
    without `hvac_mode` it does not
  - a poll in flight when a write completes does not roll the write back
  - repeated writes do not postpone the next poll
  - two light toggles within one polling interval send on, then off
  - a malformed appliance keeps its device and entities, as unavailable
  - an unknown API mode yields `hvac_mode` `None` and does not raise
  - with Home Assistant set to Fahrenheit, the auto offset is not converted
    as an absolute temperature

## Verified API behavior (2026-12-11)

Observed with `scripts/probe_writes.py` against a Daikin air conditioner.

1. **Partial updates are accepted.** A write with only `temperature`, only
   `air_volume` or only `air_direction` succeeds and leaves the other fields
   as they were. The client sends only the fields a command changes.
2. **Time extras take `HH:MM` and are turned off with `off`.**
   `extra.new_sleep=07:00` is accepted and reported back, and
   `extra.new_sleep=off` turns it off. The switch plus time design stands.
3. **Active extras are reported in `settings.extra`**, a map of id to value,
   both in the write response and in `GET /1/appliances`. An id that is
   absent from the map is at its default. Extra entities are therefore
   backed by API state, not optimistic.
4. **Any write that does not name an extra clears it.** With `powerful` on,
   a write of only `temperature` returned settings without `powerful`. A
   mode change does the same. A write that names the active extra together
   with other fields keeps it: `temperature` plus `extra.humid=continuous`
   returned settings with `humid` still `continuous`.
5. **A write with `button=power-off` stores the other fields and keeps the
   unit off.** While the unit is off, temperature, fan and swing changes are
   sent together with `button=power-off`.

Further observations:

- `availability` has a third value, `unavailable`, used for functions that
  conflict with one that is currently active (with `powerful` on,
  `new_sleep` and `humid` become `unavailable`). Anything other than
  `available` makes the entity unavailable.
- The list of extras is the same in every mode. Only `availability`
  changes. On the probed unit: warm offers `new_sleep`, `hotwind`, `humid`
  and `powerful`; cool offers `new_sleep`, `dehumid`, `powerful` and
  `autoclean`; auto and dry offer `autoclean`; blow offers none.
- The API remembers temperature, volume and directions per mode. Changing
  only the mode restores that mode's last values.
- Turning an extra on can change other fields as a side effect (turning
  `new_sleep` on reset the volume to `auto`). The write response is the
  source of truth after every command.
- `settings.extra` can contain values the user did not set, such as
  `autoclean: on` in auto mode and while off.
- `/1/.../aircon_settings` returns only the settings object.
  `/2/.../aircon_settings` returns the whole appliance.

## Left to the builder

- Exact dataclass and function names.
- Polling interval tuning within the rate-limit budget.
- Minimum supported Home Assistant version (the newest release at
  implementation time is acceptable).
- Icon choices and Japanese wording.
