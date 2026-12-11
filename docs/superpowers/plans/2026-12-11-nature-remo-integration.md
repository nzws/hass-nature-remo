# Nature Remo Cloud Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Home Assistant custom integration, domain `nature_remo_cloud`, that controls Nature Remo appliances through the Nature cloud API, including air conditioner modes with relative or empty temperature lists and vendor extra functions.

**Architecture:** A thin async aiohttp client parses API responses into frozen dataclasses at the boundary, with wire shapes generated from the pinned OpenAPI document as `TypedDict`s. One `DataUpdateCoordinator` per config entry serializes all API traffic under one lock, owns a rate-limit budget and a three-valued connection state, and publishes immutable snapshots that entity platforms render.

**Tech Stack:** Python 3.14, Home Assistant 2026.12, aiohttp (Home Assistant's shared session), mise, uv, ruff, mypy strict, pytest, pytest-homeassistant-custom-component, syrupy, datamodel-code-generator, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-11-nature-remo-integration-design.md`

## Global Constraints

- Domain and directory: `nature_remo_cloud`. Never `nature_remo`.
- Fully asynchronous. No blocking I/O, no executor jobs.
- No runtime dependency beyond what Home Assistant ships. `manifest.json` has `"requirements": []`.
- HTTP only through `homeassistant.helpers.aiohttp_client.async_get_clientsession`.
- Base URL `https://api.nature.global`. Auth header `Authorization: Bearer <token>`.
- Code, comments, docs and commit messages in English. Commit messages end with `Co-Authored-By: Claude Mythos 5.2 <noreply@anthropic.com>`.
- `mypy --strict` and `ruff check` clean on `custom_components`, `scripts` and `tests`.
- Comments only for a non-obvious why.
- Poll interval 60 seconds. Budget constants: `OTHER_CLIENT_FLOOR = 3`, `COMMAND_RESERVE = 5`.
- Climate uses `native_target_temperature`, `native_current_temperature`, `native_temperature_unit`.
- A command that would emit IR is never sent on setup, refresh or reload.
- Live writes to the owner's account emit real IR. Only Task 7 and Task 15 may do so, and each announces what it will send before sending.
- The access token is read from `.env` (`NATURE_REMO_TOKEN`) by scripts. It is never printed, logged or committed.
- Fixtures contain no real ids, names, serial numbers, MAC addresses or locations.

## Review Focus

1. An account whose air conditioner reports Fahrenheit (`tempUnit: "f"`): the climate entity and the offset number report Fahrenheit units and values are not treated as Celsius. Test in Task 11.
2. An appliance whose `device` is missing or not in `/1/devices`: its entities are still created, without `via_device` and without current temperature. Test in Task 10.
3. An air conditioner whose `settings.mode` is absent from `range.modes`: the entity stays available, `hvac_mode` is `None`, and fan and swing options are empty. Test in Task 11.
4. A token pasted with surrounding whitespace or a `Bearer ` prefix: the config flow strips both before validating. Test in Task 9.
5. A gateway error page (HTTP 502 with an HTML body) or a 200 with a non-JSON body: the client raises `ApiError`, the poll fails cleanly and no entity raises. Test in Task 6.

---

## File Structure

```text
mise.toml                      Python 3.14, uv, tasks
pyproject.toml                 dev dependencies, ruff, mypy, pytest config
docker-compose.yml             Home Assistant with custom_components mounted
hacs.json
README.md
.github/workflows/ci.yml       lint, typecheck, test, codegen drift, hassfest, HACS
.github/workflows/spec.yml     weekly upstream spec diff
openapi/swagger.json           pinned spec
scripts/generate_models.py     spec -> api/generated.py
scripts/capture_fixtures.py    live GET responses -> anonymized fixtures
scripts/probe_writes.py        Task 7 live write probe
custom_components/nature_remo_cloud/
  __init__.py                  setup, unload, runtime_data, stale device removal
  manifest.json
  const.py
  config_flow.py
  coordinator.py
  entity.py                    base entities, device info, entity factory helper
  climate.py  number.py  sensor.py  switch.py  select.py  time.py
  button.py  light.py
  diagnostics.py
  strings.json  icons.json  translations/en.json  translations/ja.json
  api/
    __init__.py                re-exports
    generated.py               generated TypedDicts
    models.py                  domain dataclasses and parsers
    budget.py                  RateLimitBudget
    client.py                  NatureRemoClient
    errors.py
tests/
  conftest.py                  fixtures loader, mock API, config entry helper
  fixtures/{user,devices,appliances,appliances_light_tv}.json
  api/test_models.py  api/test_budget.py  api/test_client.py
  test_config_flow.py  test_init.py  test_coordinator.py
  test_sensor.py  test_climate.py  test_number.py  test_extras.py
  test_button.py  test_light.py  test_diagnostics.py
```

---

### Task 1: Project scaffold and a loadable empty integration

**Files:**
- Create: `mise.toml`, `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `hacs.json`, `docker-compose.yml`
- Create: `custom_components/nature_remo_cloud/{__init__.py,manifest.json,const.py}`
- Test: `tests/conftest.py`, `tests/test_init.py`

**Interfaces:**
- Produces: `const.DOMAIN = "nature_remo_cloud"`; mise tasks `lint`, `typecheck`, `test`, `generate`, `hass`; pytest fixture `enable_custom_integrations` auto-used.

- [ ] **Step 1:** Write `mise.toml` pinning `python = "3.14"` and `uv = "latest"`, with tasks `lint` (`uv run ruff check . && uv run ruff format --check .`), `typecheck` (`uv run mypy`), `test` (`uv run pytest`), `generate` (`uv run python scripts/generate_models.py`), `hass` (`docker compose up`).
- [ ] **Step 2:** Write `pyproject.toml` with a dev dependency group: `homeassistant==2026.12.2`, `pytest-homeassistant-custom-component`, `syrupy`, `ruff`, `mypy`, `datamodel-code-generator`. Configure mypy `strict = true` over `custom_components`, `scripts`, `tests`; pytest `asyncio_mode = "auto"`, `--cov=custom_components --cov-branch`; ruff with rule sets `E,F,I,UP,B,SIM,RUF,ASYNC,PT`. Run `mise install && uv sync`.
- [ ] **Step 3:** Write the failing test `tests/test_init.py::test_manifest_domain_matches_const`: load `manifest.json`, assert `domain == DOMAIN == "nature_remo_cloud"`, `config_flow is True`, `requirements == []`, `iot_class == "cloud_polling"`, `integration_type == "hub"`.
- [ ] **Step 4:** Run `mise run test`. Expected: FAIL, module not found.
- [ ] **Step 5:** Create `manifest.json` (name `Nature Remo Cloud`, version `0.1.0`, `codeowners`, `documentation` and `issue_tracker` pointing at the repository), `const.py`, and an `__init__.py` with `async_setup_entry` and `async_unload_entry` that forward an empty platform list.
- [ ] **Step 6:** Run `mise run test && mise run lint && mise run typecheck`. Expected: all pass.
- [ ] **Step 7:** Write `ci.yml` running lint, typecheck, test, `hassfest` and the HACS action; `hacs.json` (`name`, `homeassistant` minimum `2026.12.0`); `docker-compose.yml` using `ghcr.io/home-assistant/home-assistant:2026.12` with `./custom_components` mounted read-only and config in a gitignored `.hass/`.
- [ ] **Step 8:** Commit: `chore: scaffold tooling and an empty integration`.

### Task 2: Generated wire types

**Files:**
- Create: `openapi/swagger.json`, `scripts/generate_models.py`, `custom_components/nature_remo_cloud/api/{__init__.py,generated.py}`, `.github/workflows/spec.yml`
- Modify: `.github/workflows/ci.yml`

**Interfaces:**
- Produces: `api.generated` exporting `TypedDict`s named after spec schemas, at least `ApplianceResponse`, `AirConResponse`, `AirConRangeResponse`, `RangeResponse_Mode`, `AirConExtraResponse`, `ExtraOption`, `AirconSettingsResponse`, `DeviceResponse`, `UserResponse` or the spec's own name for the user schema.

- [ ] **Step 1:** Copy the spec from `https://swagger.nature.global/swagger.json` to `openapi/swagger.json`.
- [ ] **Step 2:** Write `scripts/generate_models.py`: run datamodel-code-generator on the pinned spec with `--output-model-type typing.TypedDict`, target Python 3.14, to `api/generated.py`, with a "generated, do not edit" header and a file-level ruff and mypy exemption only if the output needs it. Deterministic output (no timestamp).
- [ ] **Step 3:** Run `mise run generate` twice. Expected: second run leaves `git diff` empty.
- [ ] **Step 4:** Add a CI step: run `mise run generate`, then `git diff --exit-code`. Add `spec.yml`: weekly, download upstream spec, fail with the diff when it differs from the pinned copy.
- [ ] **Step 5:** Run `mise run typecheck`. Expected: pass.
- [ ] **Step 6:** Commit: `feat: generate wire types from the pinned OpenAPI spec`.

### Task 3: Anonymized fixtures

**Files:**
- Create: `scripts/capture_fixtures.py`, `tests/fixtures/{user,devices,appliances,appliances_light_tv}.json`
- Modify: `tests/conftest.py`

**Interfaces:**
- Produces: `tests.conftest.load_fixture(name: str) -> Any` returning parsed JSON; fixture ids are stable strings such as `appliance-ac-1`, `device-1`, `signal-1`.

- [ ] **Step 1:** Write `scripts/capture_fixtures.py`: read the token from `.env`, GET `/1/users/me`, `/1/devices`, `/1/appliances`, and replace, deterministically by first appearance, every `id`, `nickname`, `name` of devices, signal names, `serial_number`, `mac_address`, `bt_mac_address`, user fields, and any location or home data. Keep model names, ranges, extras and settings untouched. Write to `tests/fixtures/`.
- [ ] **Step 2:** Run it. Then check: `grep -rE '[0-9a-f]{8}-[0-9a-f]{4}-' tests/fixtures` prints nothing, and no value from the raw responses' `nickname`, `serial_number` or `mac_address` fields appears in `tests/fixtures`.
- [ ] **Step 3:** Hand-write `appliances_light_tv.json` from the spec's `LightResponse` and `TVResponse` shapes: one `LIGHT` with buttons `on`, `off`, `on-100`, `night`, `bright-up`, `bright-down` and state `{"power": "off", "brightness": "100", "last_button": "off"}`; one `LIGHT` with only an `onoff` toggle button; one `TV` with buttons `power`, `vol-up`, `vol-down`, `ch-up`, `ch-down`, `mute` and one learned signal named `Subtitles`.
- [ ] **Step 4:** Add `load_fixture` to `conftest.py`.
- [ ] **Step 5:** Commit: `test: add anonymized API fixtures`.

### Task 4: Domain models and parsers

**Files:**
- Create: `custom_components/nature_remo_cloud/api/models.py`
- Test: `tests/api/test_models.py`

**Interfaces:**
- Produces (all `@dataclass(frozen=True, slots=True)`):

```python
class TemperatureValue: value: float; raw: str
class AbsoluteTemperatures: values: tuple[TemperatureValue, ...]
class RelativeTemperatures: values: tuple[TemperatureValue, ...]
class NoTemperature: ...
type TemperatureRange = AbsoluteTemperatures | RelativeTemperatures | NoTemperature

class AirConMode:
    temperature: TemperatureRange
    volumes: tuple[str, ...]        # "" kept, means automatic
    directions: tuple[str, ...]
    directions_h: tuple[str, ...]

class ExtraOption: value: str; text: str; default: bool
class ToggleExtra: id: str; text: str; description: str; available: bool
class ChoiceExtra: id, text, description, available; options: tuple[ExtraOption, ...]
class TimeExtra: id, text, description, available; default_time: datetime.time | None
class UnknownExtra: id, text, description, available; type: str
type AirConExtra = ToggleExtra | ChoiceExtra | TimeExtra | UnknownExtra

class AirConSettings:
    mode: str; temperature: str; temperature_unit: str
    volume: str; direction: str; direction_h: str
    power_on: bool; extras: Mapping[str, str]; updated_at: datetime | None

class Signal: id: str; name: str; image: str
class ApplianceBase: id: str; nickname: str; device_id: str | None; signals: tuple[Signal, ...]
class AirConAppliance(ApplianceBase):
    manufacturer: str | None; model_name: str | None
    temperature_unit: str            # "c", "f" or ""
    modes: Mapping[str, AirConMode]; extras: tuple[AirConExtra, ...]
    settings: AirConSettings
class LightAppliance(ApplianceBase): buttons: tuple[str, ...]; power_on: bool | None
class TvAppliance(ApplianceBase): buttons: tuple[str, ...]
class IrAppliance(ApplianceBase): ...
class UnsupportedAppliance: id: str; nickname: str; type: str
class MalformedAppliance: id: str
type Appliance = AirConAppliance | LightAppliance | TvAppliance | IrAppliance | UnsupportedAppliance | MalformedAppliance

class SensorReading: value: float; created_at: datetime
class RemoDevice:
    id: str; name: str; firmware_version: str; serial_number: str; mac_address: str
    temperature: SensorReading | None; humidity: SensorReading | None
    illuminance: SensorReading | None; motion: SensorReading | None
class User: id: str; nickname: str

def parse_user(raw: object) -> User
def parse_devices(raw: object) -> tuple[RemoDevice, ...]
def parse_appliances(raw: object) -> tuple[Appliance, ...]
def parse_appliance(raw: object) -> Appliance
def nearest(values: tuple[TemperatureValue, ...], target: float) -> TemperatureValue
```

- Parsers raise `ValueError` when the top level is not the expected container or `parse_user` lacks an id. Inside a list, an element without a string `id` is dropped, and an element with an id that fails to parse becomes `MalformedAppliance`.

- [ ] **Step 1: Write failing tests** in `tests/api/test_models.py`:
  - `test_real_aircon_modes`: from `appliances.json`, mode `auto` temperature is `RelativeTemperatures` with 33 values, first `raw == "-8"`, last `raw == "8"`; `cool` is `AbsoluteTemperatures` from `"18"` to `"32"`; `warm` from `"14"` to `"30"`; `dry` and `blow` are `NoTemperature`.
  - `test_temperature_raw_strings_round_trip`: every `TemperatureValue.raw` equals the fixture string, and `nearest(cool.values, 22.2).raw == "22"`.
  - `test_empty_string_volume_is_kept`: for `{"vol": ["", "1"]}` volumes are `("", "1")`; for the real `dry` mode volumes are `("",)`.
  - `test_real_extras`: ids in order `new_sleep, hotwind, humid, dehumid, powerful, autoclean`; `new_sleep` is `TimeExtra` with `default_time == time(21, 0)`; `hotwind`, `powerful`, `autoclean` are `ToggleExtra`; `humid`, `dehumid` are `ChoiceExtra` with 6 options; `dehumid.available is False`, `autoclean.available is False`, others `True`.
  - `test_unknown_extra_type_is_kept`: type `"slider"` gives `UnknownExtra(type="slider")`.
  - `test_settings_power`: `button == "power-off"` gives `power_on is False`; `""` gives `True`.
  - `test_settings_extras_default_empty`: settings without `extra` give `extras == {}`.
  - `test_ir_appliance_signals`: three `Signal`s.
  - `test_light_and_tv`: from `appliances_light_tv.json`, the first light has `power_on is False` and six buttons; the TV has one signal.
  - `test_unknown_type_is_unsupported`: type `"EL_SMART_METER"` gives `UnsupportedAppliance`.
  - `test_malformed_appliance_keeps_id`: an `AC` whose `aircon` is `"oops"` gives `MalformedAppliance(id=...)`, and the other appliances in the same list still parse.
  - `test_unknown_keys_ignored`: adding `{"future_field": 1}` everywhere changes nothing.
  - `test_devices`: first device has temperature and humidity readings and `illuminance is None`; second has only temperature.
  - `test_non_list_raises`: `parse_appliances({"message": "x"})` raises `ValueError`.
- [ ] **Step 2:** Run `uv run pytest tests/api/test_models.py`. Expected: FAIL, import error.
- [ ] **Step 3:** Implement `api/models.py`. Classification rule for a temperature list: collect entries that parse as float; none gives `NoTemperature`; any equal to zero gives `RelativeTemperatures`; otherwise `AbsoluteTemperatures`. Values sorted ascending. `ToggleExtra` when the option values are exactly `{"off", "on"}`. Parser inputs are annotated with the generated `TypedDict`s after an `isinstance` check at the top level.
- [ ] **Step 4:** Run the tests, lint and typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: parse API responses into domain models`.

### Task 5: Rate-limit budget

**Files:**
- Create: `custom_components/nature_remo_cloud/api/{budget.py,errors.py}`
- Test: `tests/api/test_budget.py`

**Interfaces:**
- Produces:

```python
# errors.py
class NatureRemoError(Exception): ...
class AuthError(NatureRemoError): ...
class ApiError(NatureRemoError): status: int | None
class RequestRejectedError(ApiError): ...          # 4xx other than 401 and 429
class ConnectionFailedError(NatureRemoError): ...
class RateLimitError(NatureRemoError): reset_at: datetime | None

# budget.py
OTHER_CLIENT_FLOOR = 3
COMMAND_RESERVE = 5
class Priority(Enum): COMMAND = auto(); POLL = auto()
class RateLimitBudget:
    def __init__(self, now: Callable[[], datetime]) -> None
    remaining: int | None            # None means unknown
    reset_at: datetime | None
    def reserve(self, count: int, priority: Priority) -> None   # synchronous; raises RateLimitError
    def record(self, remaining: int | None, reset_at: datetime | None) -> None
```

- [ ] **Step 1: Write failing tests:**
  - `test_unknown_budget_allows`: fresh budget, `reserve(2, POLL)` does not raise.
  - `test_command_keeps_floor`: `record(4, t)`; `reserve(1, COMMAND)` passes and `remaining == 3`; a second raises `RateLimitError` with `reset_at == t`.
  - `test_poll_keeps_floor_and_command_reserve`: `record(10, t)`; `reserve(2, POLL)` passes (`remaining == 8`); with `record(9, t)` it raises and `remaining` stays 9.
  - `test_refused_reservation_spends_nothing`.
  - `test_expires_at_reset`: `record(0, t)`; with the clock past `t`, `reserve(1, COMMAND)` passes and `remaining is None`.
  - `test_record_none_keeps_previous`: `record(None, None)` after `record(7, t)` leaves both unchanged.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. `reserve` passes when `remaining is None` or `remaining - count >= floor`, where floor is `OTHER_CLIENT_FLOOR` for `COMMAND` and `OTHER_CLIENT_FLOOR + COMMAND_RESERVE` for `POLL`.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: add the rate-limit budget`.

### Task 6: API client

**Files:**
- Create: `custom_components/nature_remo_cloud/api/client.py`
- Modify: `custom_components/nature_remo_cloud/api/__init__.py`
- Test: `tests/api/test_client.py`

**Interfaces:**
- Consumes: Task 4 parsers, Task 5 budget and errors.
- Produces:

```python
@dataclass(frozen=True, slots=True)
class AirConChange:
    mode: str | None = None
    temperature: str | None = None
    volume: str | None = None
    direction: str | None = None
    direction_h: str | None = None
    power_on: bool | None = None
    extras: Mapping[str, str] = field(default_factory=dict)

class NatureRemoClient:
    def __init__(self, session: aiohttp.ClientSession, token: str, budget: RateLimitBudget) -> None
    budget: RateLimitBudget
    async def get_user(self) -> User
    async def get_devices(self) -> tuple[RemoDevice, ...]
    async def get_appliances(self) -> tuple[Appliance, ...]
    async def update_aircon(self, appliance_id: str, change: AirConChange) -> Appliance
    async def send_signal(self, signal_id: str) -> None
    async def send_light_button(self, appliance_id: str, button: str) -> bool | None  # power after, if reported
    async def send_tv_button(self, appliance_id: str, button: str) -> None
```

- The client does not reserve budget. Callers reserve. The client calls `budget.record` from `X-Rate-Limit-Remaining` and `X-Rate-Limit-Reset` (epoch seconds) on every response that carries them.
- Timeout 10 seconds per request.

- [ ] **Step 1: Write failing tests** with `aioclient_mock`:
  - `test_get_appliances_sends_bearer_and_parses`.
  - `test_headers_update_budget`: headers `30/21/1796985300` give `budget.remaining == 21` and the matching UTC `reset_at`.
  - `test_update_aircon_form_fields`: `AirConChange(mode="cool", temperature="22", power_on=True, extras={"powerful": "on"})` posts to `/2/appliances/a1/aircon_settings` with form body exactly `operation_mode=cool&temperature=22&button=&extra.powerful=on` (any order), and returns the parsed appliance from the response.
  - `test_update_aircon_power_off_sends_button`: `power_on=False` sends `button=power-off`.
  - `test_empty_string_values_are_sent`: `AirConChange(volume="")` sends `air_volume=` rather than omitting it.
  - `test_send_signal_path`, `test_send_tv_button_form`, `test_send_light_button_returns_power` (`{"power": "on"}` gives `True`; a body without it gives `None`).
  - `test_401_raises_auth_error`, `test_429_raises_rate_limit_with_reset`, `test_400_raises_request_rejected`, `test_500_raises_api_error`, `test_timeout_raises_connection_failed`, `test_client_error_raises_connection_failed`.
  - Review Focus 5: `test_502_html_raises_api_error`, `test_200_non_json_raises_api_error`, `test_200_wrong_shape_raises_api_error` (parser `ValueError` is converted).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. One private `_request` does the status mapping and header recording.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: add the async API client`.

### Task 7: Live write probe and spec update

Answers the spec's five open items. Emits real IR to the owner's air conditioner.

**Files:**
- Create: `scripts/probe_writes.py`
- Modify: `docs/superpowers/specs/2026-12-11-nature-remo-integration-design.md` (section "Open items")

- [ ] **Step 1:** Write `scripts/probe_writes.py` using `NatureRemoClient`. It records the initial settings, runs numbered steps one at a time on request (`--step N`), prints the request fields and the `settings` and extras availability from each response, and has a `--restore` step that puts back the initial mode, temperature, volume, directions and power state. It never prints the token or ids.
- [ ] **Step 2:** Tell the owner which steps will run and that the air conditioner will beep and change state, then run:
  1. Partial update: only `temperature` to the neighbouring value. Does it succeed, and do other fields keep their values?
  2. Only `air_volume`, then only `air_direction`.
  3. `extra.powerful=on`. How does `settings` report it? Then `extra.powerful=off`.
  4. With `powerful` on, change only `temperature`. Is `powerful` still reported?
  5. With `powerful` on, change mode. Is it cleared?
  6. `extra.new_sleep` with `07:00`. Response shape. Then find the off value (`off`, then empty string).
  7. `button=power-off` together with a new `temperature`. Is the temperature stored and the unit off?
  8. Restore.
- [ ] **Step 3:** Replace the spec's "Open items" section with "Verified API behavior (2026-12-11)" stating each answer, and apply the matching branch the spec already defines for each item. If an answer is outside those branches, stop and report to the owner.
- [ ] **Step 4:** If partial updates are not accepted, add `def complete(change: AirConChange, current: AirConSettings) -> AirConChange` to `client.py` with a test `test_complete_fills_from_current_and_keeps_active_extras`, and have `update_aircon` callers use it in Task 8.
- [ ] **Step 5:** Commit: `docs: record verified API write behavior`.

### Task 8: Coordinator

**Files:**
- Create: `custom_components/nature_remo_cloud/coordinator.py`
- Test: `tests/test_coordinator.py`

**Interfaces:**
- Consumes: `NatureRemoClient`, `RateLimitBudget`, `Priority`, errors, models.
- Produces:

```python
POLL_INTERVAL = timedelta(seconds=60)

class ConnectionState(Enum): OK; UNREACHABLE; AUTH_FAILED

@dataclass(frozen=True, slots=True)
class Snapshot:
    devices: Mapping[str, RemoDevice]
    appliances: Mapping[str, Appliance]       # includes Malformed and Unsupported

type NatureRemoConfigEntry = ConfigEntry[NatureRemoCoordinator]

class NatureRemoCoordinator(DataUpdateCoordinator[Snapshot]):
    def __init__(self, hass, entry: NatureRemoConfigEntry, client: NatureRemoClient) -> None
    connection_state: ConnectionState
    skipped_polls: int
    async def async_update_aircon(self, appliance_id: str, build: Callable[[AirConAppliance], AirConChange]) -> None
    async def async_send_light(self, appliance_id: str, resolve: Callable[[LightAppliance], str]) -> None
    async def async_send_tv(self, appliance_id: str, button: str) -> None
    async def async_send_signal(self, signal_id: str) -> None
```

- `build` and `resolve` run after the lock is taken, against the current snapshot. This is how toggles are resolved.
- Commands raise `HomeAssistantError` with `translation_domain=DOMAIN` and keys `rate_limited` (placeholder `reset_time`), `cannot_connect`, `request_rejected`, `auth_failed`, `appliance_unavailable`. `build` and `resolve` may raise `ServiceValidationError`, which passes through and sends nothing.
- A light write whose button is `on` or `off` updates `power_on` in the snapshot from the response, else from the button.

- [ ] **Step 1: Write failing tests** (mocked client via `aioclient_mock`, time via `freezer`):
  - `test_first_refresh_publishes_snapshot`.
  - `test_poll_requests_are_sequential`: devices is requested before appliances, never overlapping.
  - `test_poll_skipped_below_reserve_keeps_state`: with `remaining == 9`, a poll sends nothing, `connection_state` stays `OK`, data unchanged, `skipped_polls == 1`.
  - `test_command_goes_through_when_poll_is_skipped`.
  - `test_command_refused_below_floor`: `remaining == 3` raises `HomeAssistantError` with key `rate_limited`; nothing is sent.
  - `test_failed_poll_sets_unreachable`: 500 on appliances gives `UNREACHABLE` and `UpdateFailed`.
  - `test_partial_poll_does_not_recover`: after `UNREACHABLE`, devices 200 and appliances timeout leaves `UNREACHABLE` with no intermediate `OK` seen by a listener.
  - `test_skipped_poll_does_not_recover`.
  - `test_unreachable_poll_ignores_command_reserve`: `UNREACHABLE` with `remaining == 6` still polls and recovers to `OK`.
  - `test_successful_command_recovers_without_rescheduling`: after `UNREACHABLE`, a successful write gives `OK`, listeners are called, and the next scheduled poll time is unchanged.
  - `test_repeated_writes_do_not_postpone_poll`: a write every 50 seconds for 3 minutes still yields polls at 60 second spacing.
  - `test_write_response_replaces_appliance`.
  - `test_poll_in_flight_does_not_roll_back_write`: start a poll that blocks on appliances with the old state, issue a write, release; final snapshot has the written state.
  - `test_toggle_intents_resolve_under_lock`: two `async_send_light` calls with a toggle resolver while a poll holds the lock send `on`, then `off`.
  - `test_command_4xx_keeps_state_and_raises`: 400 raises key `request_rejected`, `connection_state` stays `OK`.
  - `test_command_transport_failure_notifies_all`: a failed `async_send_signal` gives `UNREACHABLE` and calls listeners.
  - `test_poll_401_starts_reauth`: raises `ConfigEntryAuthFailed`, state `AUTH_FAILED`.
  - `test_command_401_starts_reauth`: state `AUTH_FAILED`, `entry.async_start_reauth` called, `HomeAssistantError` key `auth_failed`.
  - `test_real_429_sets_unreachable`.
  - `test_command_on_missing_or_malformed_appliance_raises`: key `appliance_unavailable`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. One `asyncio.Lock`. `_async_update_data` reserves `2` with `POLL` priority, or `COMMAND` priority when `self.data is None` or the state is `UNREACHABLE`; on `RateLimitError` from the local budget with existing data it returns `self.data`. A private `_set_state` notifies listeners on change. Writes publish with `self.data = ...; self.async_update_listeners()`.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: add the coordinator with serialized traffic and connection state`.

### Task 9: Config flow, setup and reauthentication

**Files:**
- Create: `custom_components/nature_remo_cloud/{config_flow.py,strings.json,translations/en.json}`
- Modify: `custom_components/nature_remo_cloud/__init__.py`
- Test: `tests/test_config_flow.py`, `tests/test_init.py`, `tests/conftest.py`

**Interfaces:**
- Produces: `conftest.setup_integration(hass, aioclient_mock, *, appliances="appliances", devices="devices") -> MockConfigEntry` that mocks the three GET endpoints and sets the entry up; config entry data `{CONF_ACCESS_TOKEN: str}`; unique id = user id; title = user nickname; `entry.runtime_data` is the coordinator.

- [ ] **Step 1: Write failing tests:**
  - `test_user_flow_creates_entry`: title is the fixture nickname, data holds the token, unique id is the fixture user id.
  - `test_token_is_normalized` (Review Focus 4): `"  Bearer abc \n"` is stored and sent as `abc`.
  - `test_invalid_token`, `test_cannot_connect`, `test_rate_limited`, `test_unknown_error`: errors `invalid_auth`, `cannot_connect`, `rate_limited`, `unknown`; each recovers to a created entry on retry.
  - `test_duplicate_account_aborts`: `already_configured`.
  - `test_reauth_updates_token`: aborts with `reauth_successful` and the entry holds the new token.
  - `test_reauth_wrong_account_aborts`: `wrong_account`, token unchanged.
  - `test_setup_and_unload`: state `LOADED`, then `NOT_LOADED`.
  - `test_setup_auth_failure_starts_reauth`: state `SETUP_ERROR` and a reauth flow in progress.
  - `test_setup_unreachable_retries`: state `SETUP_RETRY`.
  - `test_setup_sends_no_writes`: only GET requests were made.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the flow (`VERSION = 1`, user step and `reauth_confirm` step, description placeholder `token_url = "https://home.nature.global/"`), and `async_setup_entry` creating the client with a `RateLimitBudget(dt_util.utcnow)` and calling `async_config_entry_first_refresh`. Write `strings.json` config section and copy to `translations/en.json`.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass, config flow at 100% branch coverage (`uv run pytest tests/test_config_flow.py --cov=custom_components.nature_remo_cloud.config_flow --cov-fail-under=100`).
- [ ] **Step 5:** Commit: `feat: add config flow, setup and reauthentication`.

### Task 10: Base entities, dynamic devices and sensors

**Files:**
- Create: `custom_components/nature_remo_cloud/{entity.py,sensor.py}`
- Modify: `custom_components/nature_remo_cloud/__init__.py`, `strings.json`, `translations/en.json`
- Test: `tests/test_sensor.py`, `tests/test_init.py`

**Interfaces:**
- Produces:

```python
class NatureRemoEntity(CoordinatorEntity[NatureRemoCoordinator]):
    _attr_has_entity_name = True
    # available == connection_state is OK and the subject parses in the snapshot

class RemoDeviceEntity(NatureRemoEntity):
    def __init__(self, coordinator, device_id: str, key: str) -> None
    @property
    def device(self) -> RemoDevice | None

class ApplianceEntity[T: ApplianceBase](NatureRemoEntity):
    def __init__(self, coordinator, appliance_id: str, key: str, kind: type[T]) -> None
    @property
    def appliance(self) -> T | None       # None when missing, malformed or another kind

def async_add_for_new(
    coordinator, async_add_entities,
    make: Callable[[Snapshot], Mapping[str, Entity]],   # unique_id -> entity, for everything that should exist
) -> CALLBACK_TYPE
```

- `async_add_for_new` calls `make` now and on every coordinator update, and adds entities whose unique id it has not added before. Every platform uses it.
- Unique ids: `f"{subject_id}_{key}"`. Device identifiers: `(DOMAIN, id)`. Remo devices: manufacturer `Nature`, `sw_version` firmware, `serial_number`. Appliances: manufacturer and model from the API when present, `via_device` the Remo when it is known.
- Stale removal lives in `__init__.py`: after each successful poll, remove registry devices of this entry whose id is in neither `snapshot.devices` nor `snapshot.appliances`.

- [ ] **Step 1: Write failing tests:**
  - `test_sensor_states` (syrupy snapshot of all sensor states and registry entries for the real fixtures): Lapis has temperature and humidity; mini has temperature only.
  - `test_last_motion_is_timestamp_sensor`: a device with `mo` gets a `timestamp` sensor equal to `created_at`.
  - `test_sensor_added_when_value_appears`: `il` appears in a later poll and the illuminance sensor is added without a reload.
  - `test_appliance_added_without_reload`.
  - `test_removed_appliance_device_is_removed`.
  - `test_malformed_appliance_is_kept_unavailable`: the device stays in the registry and its entities are `unavailable`; a later good poll restores them.
  - `test_entities_unavailable_when_unreachable_and_after_401`.
  - Review Focus 2: `test_appliance_without_known_device`: `device: null` creates entities with no `via_device`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Sensors use `SensorEntityDescription`s with device classes `temperature`, `humidity`, `illuminance`, `timestamp` and `state_class` measurement for the first three; temperature unit Celsius.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: add devices, dynamic entities and Remo sensors`.

### Task 11: Climate and the auto offset number

**Files:**
- Create: `custom_components/nature_remo_cloud/{climate.py,number.py}`
- Modify: `strings.json`, `translations/en.json`
- Test: `tests/test_climate.py`, `tests/test_number.py`

**Interfaces:**
- Consumes: `ApplianceEntity[AirConAppliance]`, `coordinator.async_update_aircon`, `AirConChange`, `nearest`.
- Produces: mode map `{"cool": COOL, "warm": HEAT, "dry": DRY, "blow": FAN_ONLY, "auto": AUTO}` in `const.py` as `HVAC_MODE_BY_API` with its inverse; the label for the empty-string option is the state translation key `auto` and the entity maps it back to `""`.

- [ ] **Step 1: Write failing tests** (real fixture unless noted; each asserts the exact form body sent):
  - `test_state_heating` snapshot: `heat`, target 22, fan `auto`, swing `auto`, horizontal swing `auto`, current temperature and humidity from the Remo Lapis.
  - `test_hvac_modes`: `[off, auto, cool, dry, fan_only, heat]` in any order.
  - `test_min_max_span_all_absolute_modes`: `min_temp == 14`, `max_temp == 32`, step `0.5`.
  - `test_auto_mode_is_available_without_target`: mode `auto`, temp `"0"` gives state `auto`, `temperature` attribute `None`, not unavailable.
  - `test_dry_and_blow_are_available`: no target temperature; in `dry` the fan feature is absent (single volume `""`).
  - `test_set_temperature_snaps_and_sends_raw`: 22.2 in `warm` sends `temperature=22`.
  - `test_set_temperature_clamps_to_destination_mode`: in `cool`, `set_temperature(hvac_mode=heat, temperature=32)` sends `operation_mode=warm&temperature=30&button=`.
  - `test_set_temperature_with_mode_from_auto`, `..._from_dry`, `..._from_off`: each succeeds and powers on.
  - `test_set_temperature_without_mode_in_auto_raises`: `ServiceValidationError`, nothing sent.
  - `test_set_temperature_while_off_does_not_power_on`: per Task 7's answer to item 5, either sends with `button=power-off` or raises `ServiceValidationError`; never sends `button=`.
  - `test_set_hvac_mode_off_sends_power_off`, `test_set_hvac_mode_cool_powers_on`, `test_turn_on_restores_last_mode_only`: `turn_on` sends only `button=` (plus completed fields if Task 7 requires them).
  - `test_fan_swing_follow_mode`: options change after switching to `blow`.
  - `test_empty_volume_shown_as_auto_and_sent_empty`: fixture variant with `vol: ["", "1"]`.
  - `test_unknown_api_mode`: `settings.mode == "eco"` with `eco` in the range gives `hvac_mode` `None` (state `unknown`), no exception, and `eco` not in `hvac_modes`.
  - Review Focus 3: `test_settings_mode_missing_from_range`.
  - Review Focus 1: `test_fahrenheit_unit`: `tempUnit: "f"` with values `64..90` gives `native_temperature_unit` Fahrenheit and unconverted numbers when Home Assistant is set to Fahrenheit.
  - `test_toggle_twice_during_poll_sends_on_then_off`.
  - Number: `test_offset_available_only_in_auto_and_on`, `test_offset_range` (`-8`, `8`, `0.5`, device class `temperature_delta`), `test_offset_set_sends_raw` (`-1.5` sends `temperature=-1.5`), `test_offset_not_created_without_relative_mode`, `test_offset_not_converted_as_absolute_in_fahrenheit_home` (value `0` stays `0`).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `climate.py`. Supported features are computed from the current snapshot: `TURN_ON | TURN_OFF` always; `TARGET_TEMPERATURE` when any mode is absolute; `FAN_MODE`, `SWING_MODE`, `SWING_HORIZONTAL_MODE` when the current mode's list has at least two options. `async_toggle`, `async_turn_on`, `async_turn_off`, `async_set_hvac_mode`, `async_set_temperature`, `async_set_fan_mode`, `async_set_swing_mode`, `async_set_swing_horizontal_mode` each pass a `build` closure to the coordinator. Implement `number.py` with one entity per air conditioner that has a relative mode.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: add climate entity and auto mode offset`.

### Task 12: Extras as switch, select and time

**Files:**
- Create: `custom_components/nature_remo_cloud/{switch.py,select.py,time.py}`
- Modify: `strings.json`, `translations/en.json`, `icons.json`
- Test: `tests/test_extras.py`

**Interfaces:**
- Consumes: `ToggleExtra`, `ChoiceExtra`, `TimeExtra`, `coordinator.async_update_aircon`.
- Produces: unique id key `extra_<id>` (and `extra_<id>_time` for the time entity); translation keys for the ids `powerful`, `humid`, `dehumid`, `hotwind`, `autoclean`, `new_sleep`; for other ids `_attr_name` is the API `text`.

- [ ] **Step 1: Write failing tests:**
  - `test_entities_created_per_extra` snapshot: switches `powerful`, `hotwind`, `autoclean`, `new_sleep`; selects `humid`, `dehumid` with the six option values; time `new_sleep` initially `21:00`.
  - `test_switch_on_sends_extra`: `extra.powerful=on`; off sends `extra.powerful=off`.
  - `test_select_sends_option`: `extra.humid=45%25` (form-encoded `45%`).
  - `test_hidden_extra_is_unavailable_and_rejects`: `dehumid` and `autoclean` are `unavailable` in the fixture.
  - `test_extras_unavailable_while_off`.
  - `test_availability_follows_mode_change`: after a write response where `dehumid` becomes `available`, the select becomes available with no new entity.
  - `test_time_extra_switch_sends_time`: turning the `new_sleep` switch on sends the time entity's value in the format Task 7 found; setting the time while on re-sends it; setting it while off sends nothing.
  - `test_unknown_extra_creates_no_entity`.
  - `test_unknown_id_uses_api_text`.
  - `test_switch_toggle_twice_during_poll_sends_on_then_off`.
  - State source per Task 7 item 3: either `test_state_from_settings_extras`, or `test_optimistic_state_restored_after_restart` and `test_assumed_state_flag`.
  - Per Task 7 item 4: `test_mode_change_clears_extras_without_resending` when it applies.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the three platforms on a shared `ExtraEntity` base in `entity.py` that adds the availability rules (extra `available`, unit powered on).
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: expose air conditioner extras as switch, select and time`.

### Task 13: Buttons and lights

**Files:**
- Create: `custom_components/nature_remo_cloud/{button.py,light.py}`
- Modify: `strings.json`, `translations/en.json`, `icons.json`
- Test: `tests/test_button.py`, `tests/test_light.py`

**Interfaces:**
- Produces: signal buttons with unique id `f"{signal_id}_signal"` named after the signal; appliance buttons with key `button_<name>`; light entity with key `light`, `ColorMode.ONOFF`, `assumed_state = True`.

- [ ] **Step 1: Write failing tests:**
  - `test_ir_signals_become_buttons`: three buttons with the fixture signal names; pressing posts `/1/signals/<id>/send`.
  - `test_learned_signal_on_tv_gets_button`.
  - `test_tv_buttons`: six buttons; pressing `vol-up` posts `button=vol-up` to `/1/appliances/<id>/tv`.
  - `test_light_with_on_off`: one light entity, state `off`; buttons for `on-100`, `night`, `bright-up`, `bright-down` and none for `on`, `off`.
  - `test_light_toggle_only_has_no_light_entity`: only the `onoff` button.
  - `test_light_turn_on_updates_state_immediately`: state `on` right after the call with no poll.
  - `test_light_two_toggles_within_interval_send_on_then_off`.
  - `test_light_state_reconciled_by_poll`.
  - `test_duplicate_and_empty_signal_names`: two signals named `Power` and one named `""` all get distinct entities.
  - `test_button_press_failure_raises_translated_error`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. The light's `async_toggle`, `async_turn_on`, `async_turn_off` pass a resolver to `coordinator.async_send_light`.
- [ ] **Step 4:** Run tests, lint, typecheck. Expected: pass.
- [ ] **Step 5:** Commit: `feat: add signal, TV and light buttons and the light entity`.

### Task 14: Diagnostics, Japanese translation and README

**Files:**
- Create: `custom_components/nature_remo_cloud/{diagnostics.py,translations/ja.json}`, `README.md`
- Test: `tests/test_diagnostics.py`, `tests/test_init.py`

- [ ] **Step 1: Write failing tests:**
  - `test_diagnostics_redacted` snapshot: contains connection state, budget `remaining` and `reset_at`, `skipped_polls`, and the snapshot; the token, every id, nickname, device name, signal name, serial number and MAC address are `**REDACTED**`.
  - `test_translations_have_same_keys`: `en.json` and `ja.json` have identical key trees, and `en.json` equals `strings.json`.
  - `test_every_error_key_is_translated`: every translation key raised in `coordinator.py`, `climate.py` and the extras exists under `exceptions`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `diagnostics.py` with `async_redact_data`, write `ja.json`, and write `README.md`: what it does, HACS custom repository install, creating a token, the entity overview table, how the auto offset entity works, extras and their availability, rate-limit behavior, `LIGHT` and `TV` not yet verified on real hardware, development with mise and Docker.
- [ ] **Step 4:** Run `mise run test && mise run lint && mise run typecheck`. Expected: pass, total branch coverage at least 95%.
- [ ] **Step 5:** Commit: `feat: add diagnostics, Japanese translation and README`.

### Task 15: Real Home Assistant check

**Files:** none, unless a defect is found.

- [ ] **Step 1:** Run `mise run hass`, complete onboarding, add the integration with the token from `.env`. Expected: one config entry, devices for both Remo units, the air conditioner and the IR appliance.
- [ ] **Step 2:** Read state through the Home Assistant REST API or UI and confirm: climate shows the current mode and target, sensors show temperature and humidity, six extras exist with `dehumid` and `autoclean` unavailable in `warm`, three signal buttons exist.
- [ ] **Step 3:** Tell the owner what will be sent, then: switch to `auto` and confirm the climate entity stays available with no target and the offset number becomes available; set the offset; switch to `dry`; turn `powerful` on and off in `cool` or `warm`; turn off. Restore the initial state.
- [ ] **Step 4:** Check the Home Assistant log for errors or warnings from `custom_components.nature_remo_cloud`. Expected: none.
- [ ] **Step 5:** Any defect becomes a failing test first, then a fix, then a commit.
