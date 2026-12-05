"""Disabled-by-default Retell voice quotation intake for the client demo."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import uuid

from database import connection, row, rows
from email_agent import required_information
from part_dictionary import extract_parts, recognise_part
from vehicle_lookup import normalise_state, resolve_vehicle_details


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def configuration():
    enabled = os.getenv("RETELL_ENABLED", "false").strip().lower() == "true"
    agent_id = os.getenv("RETELL_AGENT_ID", "").strip()
    phone = os.getenv("RETELL_PHONE_NUMBER", "").strip()
    token = os.getenv("RETELL_WEBHOOK_TOKEN", "").strip()
    base_url = os.getenv("ERASR_PUBLIC_BASE_URL", "").strip().rstrip("/")
    return {
        "enabled": enabled and bool(agent_id and token and base_url),
        "setup_ready": bool(agent_id and token and base_url),
        "agent_configured": bool(agent_id),
        "phone_number": phone or None,
        "public_url_configured": bool(base_url),
        "intake_endpoint": f"{base_url}/api/voice-agent/intake" if base_url else None,
        "mode": "LIVE INTAKE" if enabled and agent_id and token and base_url else "COMING SOON",
    }


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _normalise_parts(value):
    if isinstance(value, str):
        detected = extract_parts(value)
        value = [{"description": item["original"], "quantity": item["quantity"], "position": item["position"]}
                 for item in detected] if detected else [item.strip() for item in value.split(",") if item.strip()]
    parts = []
    for item in value or []:
        if isinstance(item, str):
            description, quantity, position = item, 1, None
        else:
            description = item.get("description") or item.get("name")
            quantity = item.get("quantity") or 1
            position = item.get("position")
        if description:
            recognition = recognise_part(str(description), _clean(position))
            parts.append({"description": str(description).strip().lower(), "quantity": max(1, int(quantity)),
                          "position": recognition["position"], "requested_ref": None,
                          "normalised_description": recognition["canonical"],
                          "recognition_confidence": recognition["confidence"],
                          "recognition_label": recognition["confidence_label"],
                          "recognition_review_required": recognition["review_required"]})
    return parts


def normalise_payload(payload):
    args = payload.get("args") if isinstance(payload.get("args"), dict) else payload
    call = payload.get("call") if isinstance(payload.get("call"), dict) else {}
    extracted = {
        "repairer": _clean(args.get("repairer") or args.get("caller_name")),
        "vehicle_make": _clean(args.get("vehicle_make")),
        "vehicle_model": _clean(args.get("vehicle_model")),
        "vehicle_year": args.get("vehicle_year"),
        "vin": _clean(args.get("vin")),
        "registration": _clean(args.get("registration")),
        "registration_state": normalise_state(args.get("registration_state") or args.get("state")),
        "engine": _clean(args.get("engine")),
        "transmission": _clean(args.get("transmission")),
        "parts": _normalise_parts(args.get("parts")),
    }
    try:
        extracted["vehicle_year"] = int(extracted["vehicle_year"]) if extracted["vehicle_year"] else None
    except (TypeError, ValueError):
        extracted["vehicle_year"] = None
    if extracted["transmission"]:
        extracted["transmission"] = extracted["transmission"].lower()
    return args, call, resolve_vehicle_details(extracted)


def ingest(payload, sample=False):
    args, call, extracted = normalise_payload(payload)
    call_id = _clean(call.get("call_id") or args.get("call_id")) or f"demo-call-{uuid.uuid4()}"
    existing = row("SELECT * FROM voice_calls WHERE call_id=?", (call_id,))
    if existing:
        return {"accepted": True, "duplicate": True, "status": existing["status"], "call_id": call_id}
    missing = required_information(extracted)
    status = "READY_TO_IMPORT" if not missing else "NEEDS_CLARIFICATION"
    created = now_iso()
    source_request_id = None
    with connection() as conn:
        if not missing:
            conn.execute("""INSERT OR IGNORE INTO customers(id,name,account,location,pricing_category,markup,discount,minimum_margin,delivery_fee)
                            VALUES('VOI','Voice Customer','RETELL-VOICE','Phone intake','Voice Trade',25,0,15,0)""")
            external_id = "VC-" + hashlib.sha1(call_id.encode("utf-8")).hexdigest()[:10].upper()
            now = datetime.now(timezone.utc)
            cursor = conn.execute("""INSERT INTO source_requests(source,external_id,customer_id,repairer,vehicle_make,vehicle_model,vehicle_year,vin,registration,registration_state,engine,transmission,received_at,required_by,request_text,status)
              VALUES('Voice',?,?,?,?,?,?,?,?,?,?,?,?,?,?,'NEW')""",
              (external_id, "VOI", extracted.get("repairer") or "Voice caller", extracted.get("vehicle_make"),
               extracted.get("vehicle_model"), extracted.get("vehicle_year"), extracted.get("vin"),
               extracted.get("registration"), extracted.get("registration_state"), extracted.get("engine"), extracted.get("transmission"), now.isoformat(),
               (now + timedelta(hours=24)).isoformat(), f"Retell call {call_id}\n\n{args.get('summary') or call.get('transcript') or ''}"))
            source_request_id = cursor.lastrowid
            for part in extracted["parts"]:
                conn.execute("INSERT INTO source_lines(source_request_id,description,quantity,position,requested_ref) VALUES(?,?,?,?,?)",
                             (source_request_id, part["description"], part["quantity"], part.get("position"), None))
        conn.execute("""INSERT INTO voice_calls(call_id,caller_name,caller_phone,status,extraction_json,missing_fields,source_request_id,received_at,transcript)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                     (call_id, args.get("caller_name"), args.get("caller_phone"), status, json.dumps(extracted),
                      ", ".join(missing), source_request_id, created, args.get("summary") or call.get("transcript") or ""))
    return {"accepted": True, "duplicate": False, "status": status, "call_id": call_id,
            "missing_fields": missing, "source_request_id": source_request_id,
            "message": "Quotation intake created." if not missing else "More vehicle or part information is required."}


def inject_sample():
    return ingest({"args": {"call_id": f"sample-{uuid.uuid4()}", "caller_name": "Jordan at Voice Repairs",
                            "caller_phone": "+61 400 000 000", "vehicle_make": "Toyota",
                            "vehicle_model": "Corolla", "registration": "VOC018", "registration_state": "VIC",
                            "engine": "1.8L petrol", "parts": [{"description": "radiator", "quantity": 1},
                                                                    {"description": "left headlight", "quantity": 1, "position": "left"}],
                            "summary": "Caller requested a radiator and left headlight quotation."}}, sample=True)


def status_payload():
    calls = rows("SELECT * FROM voice_calls ORDER BY id DESC LIMIT 20")
    for item in calls:
        item["extraction"] = json.loads(item.pop("extraction_json"))
    return {"configuration": configuration(), "calls": calls,
            "counts": {"ready": sum(c["status"] == "READY_TO_IMPORT" for c in calls),
                       "clarification": sum(c["status"] == "NEEDS_CLARIFICATION" for c in calls)}}
