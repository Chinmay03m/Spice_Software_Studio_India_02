"""Loopback forecast and notification reference services."""
import os
import json
import time
from pathlib import Path
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = Path(__file__).resolve().parent
FORECASTS = json.loads((BASE / "weather_scenarios.json").read_text())

class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body):
        data = json.dumps(body).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return self.reply(200, {"status": "ok"})
        if url.path != "/forecast":
            return self.reply(404, {"error": "route"})
        if self.headers.get("X-API-Key") != os.environ["WEATHER_API_KEY"]:
            return self.reply(401, {"error": "unauthorized"})
        city = parse_qs(url.query).get("city", [""])[0]
        if city == "Timeout City":
            time.sleep(3)
            return self.reply(200, {"temperature_c": 20, "condition": "Clear"})
        if city == "Unavailable City":
            return self.reply(503, {"error": "unavailable"})
        if city == "Invalid City":
            return self.reply(200, {"temperature_c": "invalid"})
        if city not in FORECASTS:
            return self.reply(404, {"error": "city not found"})
        return self.reply(200, FORECASTS[city])

    def do_POST(self):
        if self.path != "/notify":
            return self.reply(404, {"error": "route"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            assert set(body) == {"transaction_id", "status", "city", "amount_inr", "weather"}
            assert body["status"] == "success"
            assert set(body["weather"]) == {"temperature_c", "condition"}
            assert type(body["weather"]["temperature_c"]) in (int, float)
            assert isinstance(body["weather"]["condition"], str)
        except (ValueError, TypeError, AssertionError, KeyError):
            return self.reply(400, {"error": "invalid notification"})
        if body["transaction_id"] == "TX-008":
            return self.reply(503, {"error": "receiver unavailable"})
        receipt = {"received_at": datetime.now(timezone.utc).isoformat(), "payload": body}
        with (BASE / "Delivery_Events.jsonl").open("a", encoding="utf8") as f:
            f.write(json.dumps(receipt) + "\n")
        return self.reply(200, {"status": "accepted", "transaction_id": body["transaction_id"]})

if __name__ == "__main__":
    if not os.environ.get("WEATHER_API_KEY"):
        raise SystemExit("Set WEATHER_API_KEY first")
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
