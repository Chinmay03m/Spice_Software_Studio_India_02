"""Transaction middleware for Spice Software Studio assignment."""
import hmac
import json
import math
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
RAW_REF = json.loads((BASE / "transaction_reference.json").read_text(encoding="utf-8"))

# Normalize transaction_reference.json whether it is a dict keyed by ID or a list of objects
if isinstance(RAW_REF, dict):
    TRANSACTIONS = RAW_REF
elif isinstance(RAW_REF, list):
    TRANSACTIONS = {item["transaction_id"]: item for item in RAW_REF if "transaction_id" in item}
else:
    TRANSACTIONS = {}

# In-memory set to track successfully delivered transaction IDs during the active session
DELIVERED_IDS = set()


def get_env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def is_valid_number(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def process_event(raw_body: bytes, event_key: str | None):
    # 1. Authentication (Must happen before payload processing)
    expected_event_key = get_env("EVENT_KEY")
    if not expected_event_key or not event_key or not hmac.compare_digest(event_key, expected_event_key):
        return 401, {"error": "unauthorized"}

    # 2. Parse JSON body
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"error": "malformed json"}

    if not isinstance(payload, dict):
        return 400, {"error": "invalid payload"}

    # 3. Validate required fields & types
    tx_id = payload.get("transaction_id")
    status = payload.get("status")
    city = payload.get("city")
    amount = payload.get("amount_inr")

    if not isinstance(tx_id, str) or not tx_id.strip():
        return 400, {"error": "invalid transaction_id"}
    if status not in ("success", "pending", "failed"):
        return 400, {"error": "invalid status"}
    if not isinstance(city, str) or not city.strip():
        return 400, {"error": "invalid city"}
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        return 400, {"error": "invalid amount_inr"}

    # 4. Non-success statuses return 202 immediately without forwarding
    if status != "success":
        return 202, {"status": "ignored", "transaction_id": tx_id}

    # 5. Duplicate check for already-delivered transactions
    if tx_id in DELIVERED_IDS:
        return 409, {"error": "duplicate transaction", "transaction_id": tx_id}

    # 6. Reconcile against transaction_reference.json
    ref = TRANSACTIONS.get(tx_id)
    if ref is None:
        return 404, {"error": "unknown transaction"}

    if (
        ref.get("status") != status
        or ref.get("city") != city
        or ref.get("amount_inr") != amount
    ):
        return 422, {"error": "transaction mismatch"}

    # 7. Fetch weather forecast (1-second timeout)
    weather_base = get_env("WEATHER_API_URL", "http://127.0.0.1:8765/forecast")
    weather_key = get_env("WEATHER_API_KEY")
    encoded_city = urllib.parse.quote(city, safe="")
    separator = "&" if "?" in weather_base else "?"
    forecast_url = f"{weather_base}{separator}city={encoded_city}"

    req = urllib.request.Request(
        forecast_url,
        headers={"X-API-Key": weather_key},
        method="GET",
    )

    try:
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            if resp.status != 200:
                return 502, {"error": "weather upstream error"}
            weather_raw = resp.read().decode("utf-8")
    except (TimeoutError, socket.timeout):
        return 504, {"error": "weather timeout"}
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return 504, {"error": "weather timeout"}
        return 502, {"error": "weather upstream error"}
    except Exception:
        return 502, {"error": "weather upstream error"}

    # 8. Validate weather response JSON
    try:
        weather_data = json.loads(weather_raw)
    except json.JSONDecodeError:
        return 502, {"error": "invalid weather response"}

    if not isinstance(weather_data, dict):
        return 502, {"error": "invalid weather response"}

    temp_c = weather_data.get("temperature_c")
    condition = weather_data.get("condition")

    if not is_valid_number(temp_c) or not isinstance(condition, str) or not condition.strip():
        return 502, {"error": "invalid weather payload"}

    # 9. Forward enriched payload to notification receiver
    notify_url = get_env("NOTIFICATION_URL", "http://127.0.0.1:8765/notify")
    outbound_payload = {
        "transaction_id": tx_id,
        "status": "success",
        "city": city,
        "amount_inr": amount,
        "weather": {
            "temperature_c": temp_c,
            "condition": condition,
        },
    }

    notify_req = urllib.request.Request(
        notify_url,
        data=json.dumps(outbound_payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(notify_req, timeout=2.0) as notify_resp:
            if notify_resp.status != 200:
                return 502, {"error": "notification receiver error"}
            receipt = json.loads(notify_resp.read().decode("utf-8"))
    except (TimeoutError, socket.timeout):
        return 504, {"error": "notification timeout"}
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return 504, {"error": "notification timeout"}
        return 502, {"error": "notification receiver error"}
    except Exception:
        return 502, {"error": "notification receiver error"}

    # 10. Confirm receipt and mark delivered
    if (
        not isinstance(receipt, dict)
        or receipt.get("status") != "accepted"
        or receipt.get("transaction_id") != tx_id
    ):
        return 502, {"error": "unconfirmed delivery"}

    DELIVERED_IDS.add(tx_id)
    return 200, {"transaction_id": tx_id, "status": "delivered"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Safe logging without leaking headers/secrets
        print(f"[middleware] {self.address_string()} - {format % args}")

    def respond(self, code, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.respond(
            200 if self.path == "/health" else 404,
            {"status": "ok" if self.path == "/health" else "not found"},
        )

    def do_POST(self):
        if self.path != "/events":
            return self.respond(404, {"error": "route"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 65536:
                return self.respond(413, {"error": "size"})
        except ValueError:
            return self.respond(400, {"error": "length"})
        code, body = process_event(self.rfile.read(size), self.headers.get("X-Event-Key"))
        self.respond(code, body)


if __name__ == "__main__":
    if not get_env("EVENT_KEY") or not get_env("WEATHER_API_KEY"):
        raise SystemExit("Set EVENT_KEY and WEATHER_API_KEY before starting middleware.py")
    HTTPServer(("127.0.0.1", 8766), Handler).serve_forever()