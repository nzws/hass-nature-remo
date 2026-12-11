"""Capture API responses from a real account as anonymized test fixtures.

Reads NATURE_REMO_TOKEN from .env and sends GET requests only.
"""

import json
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
BASE_URL = "https://api.nature.global"

DROPPED_KEYS = frozenset({"users", "commissionee_fabrics", "heatstroke_alert"})


class Anonymizer:
    """Replace identifying values with stable aliases, by first appearance."""

    def __init__(self) -> None:
        self._aliases: dict[tuple[str, str], str] = {}
        self._counts: dict[str, int] = {}

    def alias(self, kind: str, value: str, template: str) -> str:
        """Return the alias for value, creating the next one of its kind."""
        key = (kind, value)
        if key not in self._aliases:
            number = self._counts.get(kind, 0) + 1
            self._counts[kind] = number
            self._aliases[key] = template.format(n=number)
        return self._aliases[key]

    def device(self, raw: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in raw.items() if k not in DROPPED_KEYS}
        out["id"] = self.alias("device", raw["id"], "device-{n}")
        out["name"] = self.alias("device-name", raw["name"], "Remo {n}")
        out["serial_number"] = self.alias("serial", raw["serial_number"], "SERIAL{n:04d}")
        out["mac_address"] = self.alias("mac", raw["mac_address"], "00:00:5e:00:53:{n:02x}")
        if "bt_mac_address" in raw:
            out["bt_mac_address"] = self.alias(
                "bt-mac", raw["bt_mac_address"], "00:00:5e:00:54:{n:02x}"
            )
        return out

    def appliance(self, raw: dict[str, Any]) -> dict[str, Any]:
        out = dict(raw)
        kind = str(raw["type"]).lower()
        out["id"] = self.alias(f"appliance-{kind}", raw["id"], f"appliance-{kind}-{{n}}")
        out["nickname"] = self.alias(
            f"nickname-{kind}", raw["nickname"], f"{raw['type']} appliance {{n}}"
        )
        if isinstance(raw.get("device"), dict):
            out["device"] = self.device(raw["device"])
        if isinstance(raw.get("model"), dict):
            out["model"] = {
                **raw["model"],
                "id": self.alias("model", raw["model"]["id"], "model-{n}"),
            }
        out["signals"] = [
            {
                **signal,
                "id": self.alias("signal", signal["id"], "signal-{n}"),
                "name": self.alias("signal-name", signal["name"], "Signal {n}"),
            }
            for signal in raw.get("signals") or []
        ]
        return out


def read_token() -> str:
    """Read the access token from .env without echoing it."""
    for line in (ROOT / ".env").read_text().splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "NATURE_REMO_TOKEN":
            return value.strip().strip("\"'")
    raise SystemExit("NATURE_REMO_TOKEN is not set in .env")


def fetch(token: str, path: str) -> Any:
    """GET a path of the Nature API and return its parsed JSON."""
    request = urllib.request.Request(
        f"{BASE_URL}{path}", headers={"Authorization": f"Bearer {token}"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def write(name: str, data: Any) -> None:
    """Write one fixture file."""
    (FIXTURES / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def main() -> None:
    """Capture and anonymize the three read endpoints."""
    token = read_token()
    anonymizer = Anonymizer()
    FIXTURES.mkdir(parents=True, exist_ok=True)

    user = fetch(token, "/1/users/me")
    write("user", {"id": "user-1", "nickname": "Test User"} if user else user)
    write("devices", [anonymizer.device(d) for d in fetch(token, "/1/devices")])
    write("appliances", [anonymizer.appliance(a) for a in fetch(token, "/1/appliances")])


if __name__ == "__main__":
    main()
