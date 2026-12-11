"""Probe how the Nature API handles air conditioner writes.

Emits real infrared signals. Reads NATURE_REMO_TOKEN from .env, prints the
settings each response reports, and restores the initial settings at the end.
Ids and the token are never printed.
"""

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "https://api.nature.global"
PAUSE_SECONDS = 3


def read_token() -> str:
    """Read the access token from .env without echoing it."""
    for line in (ROOT / ".env").read_text().splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "NATURE_REMO_TOKEN":
            return value.strip().strip("\"'")
    raise SystemExit("NATURE_REMO_TOKEN is not set in .env")


def summarize(appliance: Any) -> str:
    """Return the settings and extras availability of an appliance response."""
    if not isinstance(appliance, dict) or "settings" not in appliance:
        return json.dumps(appliance, ensure_ascii=False)[:300]
    extras = {
        extra["id"]: extra["availability"]
        for extra in (appliance.get("aircon") or {}).get("range", {}).get("extras") or []
    }
    return f"settings={json.dumps(appliance['settings'])} availability={json.dumps(extras)}"


class Probe:
    """Send numbered writes to one air conditioner."""

    def __init__(self, session: aiohttp.ClientSession, token: str) -> None:
        self._session = session
        self._headers = {"Authorization": f"Bearer {token}"}
        # None until the first read picks the unit. An id is never empty.
        self._appliance_id: str | None = None

    async def read(self) -> dict[str, Any]:
        """Fetch the air conditioner under test: the first one, then always the same one."""
        async with self._session.get(
            f"{BASE_URL}/1/appliances", headers=self._headers, allow_redirects=False
        ) as response:
            appliances = await response.json()
        ids = [a.get("id") for a in appliances]
        if len(set(ids)) != len(ids):
            raise SystemExit("The appliance list has duplicate ids. Not touching anything.")
        # The first read picks the target. Later reads must find the same one:
        # switching to another unit would apply one unit's settings to the other.
        aircon: dict[str, Any] | None = next(
            (a for a in appliances if a["type"] == "AC" and self._appliance_id in (None, a["id"])),
            None,
        )
        if aircon is None:
            raise SystemExit("The air conditioner under test is no longer listed.")
        identifier = aircon["id"]
        if not isinstance(identifier, str) or identifier in ("", ".", ".."):
            raise SystemExit("The air conditioner has no usable id.")
        self._appliance_id = identifier
        return aircon

    async def write(self, label: str, version: int, **form: str) -> Any:
        """Post form fields to aircon_settings and print the outcome."""
        await asyncio.sleep(PAUSE_SECONDS)
        if self._appliance_id is None:
            raise SystemExit("Read the air conditioner before writing to it.")
        segment = quote(self._appliance_id, safe="")
        async with self._session.post(
            f"{BASE_URL}/{version}/appliances/{segment}/aircon_settings",
            headers=self._headers,
            data=form,
            allow_redirects=False,
        ) as response:
            status = response.status
            remaining = response.headers.get("X-Rate-Limit-Remaining")
            text = await response.text()
        try:
            body = json.loads(text)
        except ValueError:
            body = text[:200]
        shown = summarize(body) if version == 2 else json.dumps(body)[:400]
        print(f"[{label}] sent={form} status={status} remaining={remaining}\n    {shown}")
        return body if status == 200 else None


async def main() -> None:
    """Run the probe steps and always restore the initial settings."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        probe = Probe(session, read_token())
        initial = (await probe.read())["settings"]
        print(f"[0 initial] settings={json.dumps(initial)}")
        modes = (await probe.read())["aircon"]["range"]["modes"][initial["mode"]]
        temps = [t for t in modes["temp"] if t]
        if initial["temp"] not in temps or len(temps) < 2:
            raise SystemExit("Start the probe in a mode with a settable temperature, such as heat.")
        index = temps.index(initial["temp"])
        other_temp = temps[index + 1] if index + 1 < len(temps) else temps[index - 1]
        active_extras = {
            f"extra.{extra_id}": value
            for extra_id, value in (initial.get("extra") or {}).items()
            if value != "off"
        }
        other_vol = next((v for v in modes["vol"] if v != initial["vol"]), "")
        other_dir = next((d for d in modes["dir"] if d != initial["dir"]), "")
        try:
            await probe.write("1 temperature only", 2, temperature=other_temp)
            await probe.write("2a volume only", 2, air_volume=other_vol)
            await probe.write("2b direction only", 2, air_direction=other_dir)
            await probe.write("3a powerful on", 2, **{"extra.powerful": "on"})
            print(f"[3b GET after powerful on] {summarize(await probe.read())}")
            await probe.write("4 temperature with powerful on", 2, temperature=initial["temp"])
            await probe.write("5a mode auto with powerful on", 2, operation_mode="auto")
            await probe.write("5b mode back", 2, operation_mode=initial["mode"])
            await probe.write("3c powerful off", 2, **{"extra.powerful": "off"})
            await probe.write("6a new_sleep 07:00", 2, **{"extra.new_sleep": "07:00"})
            if await probe.write("6b new_sleep off", 2, **{"extra.new_sleep": "off"}) is None:
                await probe.write("6c new_sleep empty", 2, **{"extra.new_sleep": ""})
            await probe.write(
                "7 power-off with temperature", 2, button="power-off", temperature=other_temp
            )
            await probe.write("8 v1 response shape", 1, button="power-off")
        finally:
            restored = await probe.write(
                "9 restore",
                2,
                operation_mode=initial["mode"],
                temperature=initial["temp"],
                air_volume=initial["vol"],
                air_direction=initial["dir"],
                air_direction_h=initial["dirh"],
                button=initial["button"],
                **active_extras,
            )
            print(f"[10 final GET] {summarize(await probe.read())}")
            if restored is None:
                raise SystemExit(
                    "The initial settings were NOT restored. Check the air conditioner."
                )


if __name__ == "__main__":
    asyncio.run(main())
