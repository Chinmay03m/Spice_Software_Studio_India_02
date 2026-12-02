# Spice_Software_Studio_India_02

# Spice Weather Notification Middleware

A lightweight, standard-library Python HTTP middleware service that authenticates incoming transaction webhook events, validates payload schemas, reconciles successful transactions against reference records, enriches events with local weather forecast data, and delivers formatted notifications to an upstream receiver with session-level idempotency protection.

## Architecture & Request Flow

1. **Ingress (`POST http://127.0.0.1:8766/events`)**: Validates the `X-Event-Key` header using constant-time digest comparison against `EVENT_KEY`.
2. **Schema & Status Filtering**: Parses JSON bodies, validates required fields (`transaction_id`, `status`, `city`, `amount_inr`), and returns HTTP `202` immediately without forwarding when `status` is `pending` or `failed`.
3. **Duplicate Protection**: Checks an in-memory session registry of confirmed deliveries (`DELIVERED_IDS`) and rejects already-delivered transaction IDs with HTTP `409`.
4. **Reference Reconciliation**: Verifies `transaction_id` existence in `transaction_reference.json` (`404` if missing) and enforces exact equality on `status`, `city`, and `amount_inr` (`422` on mismatch).
5. **Weather Enrichment**: Queries `WEATHER_API_URL` with URL-encoded `city` and `X-API-Key` using a strict `1.0s` timeout (`504` on timeout, `502` on upstream/credential/payload errors).
6. **Notification Delivery**: Forwards the enriched JSON payload to `NOTIFICATION_URL` and marks the transaction delivered only upon receiving HTTP `200` with `{"status": "accepted", "transaction_id": "<id>"}`.

## Prerequisites

- Python 3.10 or higher (uses standard library modules only; zero third-party packages required)
- Postman (for running `Acceptance.postman_collection.json`)

## Setup & Execution

1. **Configure Environment Variables**
   Copy `config.example.env` to `.env` (never commit `.env`) or export the variables directly in your shell:

   **Windows PowerShell:**
   ```powershell
   $env:WEATHER_API_KEY="your-local-weather-key"
   $env:EVENT_KEY="your-local-event-key"
   $env:WEATHER_API_URL="http://127.0.0.1:8765/forecast"
   $env:NOTIFICATION_URL="http://127.0.0.1:8765/notify"
   ```

   **Linux / macOS:**
   ```bash
   export WEATHER_API_KEY="your-local-weather-key"
   export EVENT_KEY="your-local-event-key"
   export WEATHER_API_URL="http://127.0.0.1:8765/forecast"
   export NOTIFICATION_URL="http://127.0.0.1:8765/notify"
   ```

2. **Start Reference Services (Terminal 1)**
   Ensure `Delivery_Events.jsonl` is absent or empty before starting a clean test run:
   ```bash
   python local_services.py
   ```

3. **Start Middleware Service (Terminal 2)**
   ```bash
   python middleware.py
   ```

4. **Verify Health Endpoints**
   - Reference service: `GET http://127.0.0.1:8765/health` -> `{"status": "ok"}`
   - Middleware service: `GET http://127.0.0.1:8766/health` -> `{"status": "ok"}`

## Acceptance Testing

1. Import `Acceptance.postman_collection.json` into Postman.
2. In the collection **Variables** tab, set the **Current Value** of `EVENT_KEY` to match your local `EVENT_KEY` environment variable (leave **Initial Value** blank).
3. Run all 17 scenarios (`AT-01` through `AT-17`) sequentially using the Postman Collection Runner.
4. Confirm all 17 tests pass and `Delivery_Events.jsonl` contains exactly 3 confirmed delivery receipts (`TX-001`, `TX-002`, and `TX-009`).
5. Separately verify invalid weather upstream credentials by restarting `middleware.py` with an invalid `WEATHER_API_KEY` and confirming valid events return HTTP `502` without writing to `Delivery_Events.jsonl`.
