# Retell voice quotation intake — optional demo setup

The Erasr UI intentionally displays this feature as **Coming soon**. It is disabled until `RETELL_ENABLED=true` and the other Retell settings are present.

## Retell agent behaviour

Ask the caller for:

- caller or repairer name;
- vehicle year, make and model;
- VIN or registration;
- transmission when radiators or cooling fans are requested;
- requested parts, quantities and left/right position where relevant.

The agent must repeat the collected information for confirmation. It must not promise fitment, price or availability during the call.

## Custom Function

Create a Retell Custom Function named `submit_quote_request` using `POST` and **Wait for completion**.

Endpoint:

```text
https://YOUR-PUBLIC-ERASR-URL/api/voice-agent/intake
```

Header:

```text
X-Erasr-Voice-Token: YOUR_PRIVATE_RETELL_WEBHOOK_TOKEN
```

Keep **Payload: args only** off so Erasr receives Retell's normal `name`, `call` and `args` wrapper. Use this input schema:

```json
{
  "type": "object",
  "required": ["caller_name", "vehicle_year", "vehicle_make", "vehicle_model", "parts"],
  "properties": {
    "caller_name": {"type": "string", "description": "Caller or repairer name"},
    "caller_phone": {"type": "string", "description": "Caller phone number"},
    "repairer": {"type": "string", "description": "Repair business name"},
    "vehicle_year": {"type": "integer"},
    "vehicle_make": {"type": "string"},
    "vehicle_model": {"type": "string"},
    "vin": {"type": "string"},
    "registration": {"type": "string"},
    "engine": {"type": "string"},
    "transmission": {"type": "string", "enum": ["automatic", "manual", "hybrid"]},
    "parts": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["description", "quantity"],
        "properties": {
          "description": {"type": "string"},
          "quantity": {"type": "integer"},
          "position": {"type": "string"}
        }
      }
    },
    "summary": {"type": "string", "description": "Short confirmed summary of the call"}
  }
}
```

Prompt instruction:

```text
After the caller confirms the vehicle and requested parts, call submit_quote_request exactly once. If essential information is missing, explain what is still required. Do not quote prices or confirm fitment on the call; Erasr staff will verify catalogue, inventory and pricing.
```

## Activation

1. Expose the local Flask application through a secure HTTPS tunnel or deploy it. Retell cannot call localhost or private IP addresses.
2. Set the five Retell variables in `.env`.
3. Restart Erasr.
4. Run a test call and confirm the request appears under the phone icon.
5. Only then change `RETELL_ENABLED=true`.

Use a long random webhook token and never put it in frontend code or screenshots.
