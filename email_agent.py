"""Optional Gmail + Gemini adapter for the local Erasr demonstration.

Secrets are read only from environment variables. The module remains useful without
credentials: sample emails and deterministic extraction exercise the same workflow.
"""
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
import hashlib
import html
import imaplib
import json
import os
import re
import smtplib
import threading
import urllib.parse
import urllib.request
import uuid

from database import connection, row, rows
from part_dictionary import extract_parts, recognise_part
from vehicle_lookup import normalise_state, resolve_vehicle_details


_SYNC_LOCK = threading.Lock()


GEMINI_SCHEMA = {
    "type": "object",
    "properties": {
        "repairer": {"type": ["string", "null"]},
        "vehicle_make": {"type": ["string", "null"]},
        "vehicle_model": {"type": ["string", "null"]},
        "vehicle_year": {"type": ["integer", "null"]},
        "vin": {"type": ["string", "null"]},
        "registration": {"type": ["string", "null"]},
        "registration_state": {"type": ["string", "null"]},
        "engine": {"type": ["string", "null"]},
        "transmission": {"type": ["string", "null"], "enum": ["automatic", "manual", "hybrid", None]},
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "quantity": {"type": "integer"},
                    "position": {"type": ["string", "null"]},
                    "requested_ref": {"type": ["string", "null"]},
                },
                "required": ["description", "quantity", "position", "requested_ref"],
            },
        },
    },
    "required": ["repairer", "vehicle_make", "vehicle_model", "vehicle_year", "vin", "registration", "registration_state", "engine", "transmission", "parts"],
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def configuration():
    gmail_address = os.getenv("GMAIL_ADDRESS", "").strip()
    gmail_password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    return {
        "gmail_configured": bool(gmail_address and gmail_password),
        "gmail_address": gmail_address or None,
        "gemini_configured": bool(gemini_key),
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "delivery_mode": os.getenv("GMAIL_DELIVERY_MODE", "send").lower(),
        "imap_search": os.getenv("GMAIL_IMAP_SEARCH", 'UNSEEN SUBJECT "QUOTE REQUEST"'),
    }


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _normalise_extraction(data):
    result = {key: _clean(data.get(key)) for key in ["repairer", "vehicle_make", "vehicle_model", "vin", "registration", "registration_state", "engine", "transmission"]}
    result["registration_state"] = normalise_state(result["registration_state"])
    try:
        result["vehicle_year"] = int(data["vehicle_year"]) if data.get("vehicle_year") else None
    except (TypeError, ValueError):
        result["vehicle_year"] = None
    if result["transmission"]:
        result["transmission"] = result["transmission"].lower()
    result["parts"] = []
    for part in data.get("parts") or []:
        description = _clean(part.get("description"))
        if not description:
            continue
        try:
            quantity = max(1, int(part.get("quantity") or 1))
        except (TypeError, ValueError):
            quantity = 1
        recognition = recognise_part(description, _clean(part.get("position")))
        result["parts"].append({"description": description.lower(), "quantity": quantity,
                                "position": recognition["position"], "requested_ref": _clean(part.get("requested_ref")),
                                "normalised_description": recognition["canonical"],
                                "recognition_confidence": recognition["confidence"],
                                "recognition_label": recognition["confidence_label"],
                                "recognition_review_required": recognition["review_required"]})
    return result


def _gemini_extract(subject, body):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent"
    prompt = f"""You extract automotive parts quotation requests for an Australian parts supplier.
Return only facts in the email. Do not guess missing vehicle or fitment details.
Normalise transmission to automatic, manual, or hybrid. For headlights and mirrors, identify left/right position.
Extract the Australian registration state separately as VIC, NSW, QLD, SA, WA, TAS, NT or ACT.
For every requested part, preserve the customer's original part wording in description, including abbreviations.

SUBJECT: {subject}
EMAIL:
{body[:12000]}"""
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": GEMINI_SCHEMA}}
    request = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key}, method="POST")
    with urllib.request.urlopen(request, timeout=35) as response:
        result = json.loads(response.read().decode("utf-8"))
    text = result["candidates"][0]["content"]["parts"][0]["text"]
    return _normalise_extraction(json.loads(text))


def _gemini_quote_copy(sender_name, quote_number, priced_count, unavailable_count):
    """Generate friendly wrapper copy while quote facts remain system-controlled."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent"
    prompt = f"""Write concise customer-facing wording for an Australian automotive parts quotation email.
The recipient is {sender_name or 'the customer'} and the quote number is {quote_number}.
There are {priced_count} priced item(s) and {unavailable_count} unavailable item(s).
Return JSON with exactly two fields: opening and closing.
The opening must say the quotation is ready and explain that unavailable items are shown but not priced.
The closing should invite the customer to reply with questions.
Do not add part names, prices, totals, delivery promises, availability claims, or any facts not supplied here."""
    schema = {
        "type": "object",
        "properties": {"opening": {"type": "string"}, "closing": {"type": "string"}},
        "required": ["opening", "closing"],
    }
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema}}
    request = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key}, method="POST")
    with urllib.request.urlopen(request, timeout=35) as response:
        result = json.loads(response.read().decode("utf-8"))
    text = result["candidates"][0]["content"]["parts"][0]["text"]
    copy = json.loads(text)
    opening = _clean(copy.get("opening"))
    closing = _clean(copy.get("closing"))
    return {"opening": opening, "closing": closing} if opening and closing else None


def _fallback_extract(subject, body):
    text = f"{subject}\n{body}"
    lower = text.lower()
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", text)
    make = next((m for m in ["Toyota", "Mazda", "Hyundai", "Ford", "Honda", "Nissan"] if m.lower() in lower), None)
    models = [("Corolla", r"\bcorolla\b"), ("Hilux", r"\bhilux\b"), ("RAV4", r"\brav\s*4\b"),
              ("3", r"\bmazda\s*3\b"), ("i30", r"\bi\s*30\b")]
    model = next((name for name, pattern in models if re.search(pattern, lower)), None)
    if re.search(r"\b(?:automatic|auto|a/t|at)\b", lower):
        transmission = "automatic"
    elif re.search(r"\b(?:manual|man|m/t|mt)\b", lower):
        transmission = "manual"
    else:
        transmission = "hybrid" if "hybrid" in lower else None
    vin_match = re.search(r"\b(?:vin\s*[:#-]?\s*)?([A-HJ-NPR-Z0-9]{17})\b", text, re.I)
    reg_match = re.search(r"\b(?:rego|registration|reg)\s*[:#-]?\s*([A-Z0-9-]{3,10})\b", text, re.I)
    state_match = re.search(r"\b(VIC|VICTORIA|NSW|NEW SOUTH WALES|QLD|QUEENSLAND|SA|SOUTH AUSTRALIA|WA|WESTERN AUSTRALIA|TAS|TASMANIA|NT|NORTHERN TERRITORY|ACT|AUSTRALIAN CAPITAL TERRITORY)\b", text, re.I)
    engine_match = re.search(r"\b(\d\.\d\s*[Ll](?:\s+(?:petrol|diesel|hybrid))?)\b", text, re.I)
    parts = [{"description": item["original"], "quantity": item["quantity"], "position": item["position"],
              "requested_ref": None} for item in extract_parts(text)]
    return _normalise_extraction({"repairer": None, "vehicle_make": make, "vehicle_model": model,
                                  "vehicle_year": int(year_match.group(1)) if year_match else None,
                                  "vin": vin_match.group(1).upper() if vin_match else None,
                                  "registration": reg_match.group(1).upper() if reg_match else None,
                                  "registration_state": normalise_state(state_match.group(1)) if state_match else None,
                                  "engine": engine_match.group(1) if engine_match else None,
                                  "transmission": transmission, "parts": parts})


def analyse_email(subject, body):
    try:
        extracted = _gemini_extract(subject, body)
        if extracted:
            resolved = resolve_vehicle_details(extracted)
            return resolved, "Gemini + vehicle lookup" if resolved.get("vehicle_lookup_source") else "Gemini"
    except Exception as exc:
        extracted = _fallback_extract(subject, body)
        resolved = resolve_vehicle_details(extracted)
        lookup = " + vehicle lookup" if resolved.get("vehicle_lookup_source") else ""
        return resolved, f"Deterministic fallback{lookup} (Gemini error: {type(exc).__name__})"
    extracted = _fallback_extract(subject, body)
    resolved = resolve_vehicle_details(extracted)
    return resolved, "Deterministic extraction + vehicle lookup" if resolved.get("vehicle_lookup_source") else "Deterministic extraction"


def required_information(extracted):
    missing = []
    if not extracted.get("vin") and not extracted.get("registration"):
        missing.append("VIN or registration")
    elif not extracted.get("vin") and not normalise_state(extracted.get("registration_state")):
        missing.append("registration state")
    parts = extracted.get("parts") or []
    if not parts:
        missing.append("requested parts")
    if any(recognise_part(p["description"], p.get("position"))["category"] in {"headlight", "tail light", "fog light", "indicator", "mirror"}
           and not recognise_part(p["description"], p.get("position"))["position"] for p in parts):
        missing.append("left/right part position")
    return missing


def classify_email(subject, body, extracted):
    text = f"{subject}\n{body}".lower()
    suspicious = ["crypto", "bitcoin", "casino", "gift card", "investment opportunity", "seo services",
                  "marketing package", "password reset", "wire transfer", "unsubscribe"]
    quote_signals = bool(extracted.get("parts")) or bool(extracted.get("vehicle_make") or extracted.get("vehicle_model"))
    if any(term in text for term in suspicious) and not quote_signals:
        return "SPAM"
    if not quote_signals and not extract_parts(text) and not any(term in text for term in ["vehicle", "vin", "rego", "registration"]):
        return "UNRELATED"
    return "QUOTE_REQUEST"


def clarification_copy(sender_name, missing, original_subject):
    greeting = sender_name or "there"
    items = "\n".join(f"• {item}" for item in missing)
    subject = f"Information required — {original_subject}"
    body = f"""Hi {greeting},

Thanks for your quotation request. Before we can confirm fitment and pricing, could you please reply with:

{items}

Once received, we’ll continue the quotation.

Kind regards,
Erasr Parts

This draft was prepared by Erasr AI and should be reviewed before sending."""
    return subject, body


def _gmail_credentials():
    address = os.getenv("GMAIL_ADDRESS", "").strip()
    password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if not address or not password:
        raise ValueError("Gmail is not configured. Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to .env.")
    return address, password


def _imap():
    address, password = _gmail_credentials()
    client = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=25)
    client.login(address, password)
    return client


def create_gmail_draft(recipient, subject, body, in_reply_to=None):
    address, _ = _gmail_credentials()
    message = EmailMessage()
    message["From"] = address
    message["To"] = recipient
    message["Subject"] = subject.replace("\r", " ").replace("\n", " ")
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = in_reply_to
    message.set_content(body)
    client = _imap()
    try:
        status, response = client.append('"[Gmail]/Drafts"', "\\Draft", imaplib.Time2Internaldate(datetime.now().timestamp()), message.as_bytes())
        if status != "OK":
            raise RuntimeError(f"Gmail rejected the draft: {response!r}")
        return "GMAIL_DRAFT_CREATED"
    finally:
        try:
            client.logout()
        except Exception:
            pass


def send_gmail(recipient, subject, body, in_reply_to=None):
    address, password = _gmail_credentials()
    message = EmailMessage()
    message["From"] = address
    message["To"] = recipient
    message["Subject"] = subject.replace("\r", " ").replace("\n", " ")
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = in_reply_to
    message.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=25) as client:
        client.login(address, password)
        client.send_message(message)
    return "GMAIL_SENT"


def _insert_source_request(conn, extracted, sender_name, sender_email, subject, body, message_key):
    conn.execute("""INSERT OR IGNORE INTO customers(id,name,account,location,pricing_category,markup,discount,minimum_margin,delivery_fee)
                    VALUES('GML','Gmail Customer','GMAIL-LIVE','Email intake','Email Trade',25,0,15,0)""")
    external_id = "GM-" + hashlib.sha1(message_key.encode("utf-8")).hexdigest()[:10].upper()
    existing = conn.execute("SELECT id FROM source_requests WHERE source='Email' AND external_id=?", (external_id,)).fetchone()
    if existing:
        return existing["id"]
    now = datetime.now(timezone.utc)
    cursor = conn.execute("""INSERT INTO source_requests(source,external_id,customer_id,repairer,vehicle_make,vehicle_model,vehicle_year,vin,registration,registration_state,engine,transmission,received_at,required_by,request_text,status)
      VALUES('Email',?,?,?,?,?,?,?,?,?,?,?,?,?,?,'NEW')""",
      (external_id, "GML", extracted.get("repairer") or sender_name or sender_email,
       extracted.get("vehicle_make"), extracted.get("vehicle_model"), extracted.get("vehicle_year"), extracted.get("vin"),
       extracted.get("registration"), extracted.get("registration_state"), extracted.get("engine"), extracted.get("transmission"), now.isoformat(),
       (now + timedelta(hours=24)).isoformat(), f"Subject: {subject}\nFrom: {sender_email}\n\n{body}\n\nVehicle data source: {extracted.get('vehicle_lookup_source') or 'supplied directly'}"))
    for part in extracted["parts"]:
        recognition = recognise_part(part["description"], part.get("position"))
        conn.execute("INSERT INTO source_lines(source_request_id,description,quantity,position,requested_ref) VALUES(?,?,?,?,?)",
                     (cursor.lastrowid, part["description"], part["quantity"], recognition["position"], part.get("requested_ref")))
    return cursor.lastrowid


def ingest_email(sender_name, sender_email, subject, body, message_id=None, gmail_uid=None, create_external_draft=True):
    message_id = message_id or f"<erasr-{uuid.uuid4()}@demo.local>"
    existing = row("SELECT * FROM email_messages WHERE message_id=?", (message_id,))
    if existing:
        return existing, False
    extracted, provider = analyse_email(subject, body)
    extracted["repairer"] = extracted.get("repairer") or sender_name
    classification = classify_email(subject, body, extracted)
    parent = None
    if classification == "QUOTE_REQUEST" and (subject.lower().startswith(("re:", "fw:", "fwd:")) or "information required" in subject.lower()):
        parent = row("""SELECT * FROM email_messages WHERE lower(sender_email)=lower(?) AND source_request_id IS NULL
                        AND status LIKE 'CLARIFICATION%' ORDER BY id DESC LIMIT 1""", (sender_email,))
        if parent:
            combined_body = parent["body"] + "\n\nCUSTOMER FOLLOW-UP:\n" + body
            extracted, provider = analyse_email(parent["subject"], combined_body)
            extracted["repairer"] = extracted.get("repairer") or parent["sender_name"] or sender_name
            classification = classify_email(parent["subject"], combined_body, extracted)
            body = combined_body
    missing = required_information(extracted) if classification == "QUOTE_REQUEST" else []
    created = now_iso()
    clarification_subject = clarification_body = gmail_action = last_error = None
    status = ("IGNORED_SPAM" if classification == "SPAM" else "IGNORED_UNRELATED" if classification == "UNRELATED"
              else "MERGED_FOLLOW_UP" if parent and not missing else "READY_TO_IMPORT" if not missing else "CLARIFICATION_READY_LOCAL")
    with connection() as conn:
        source_request_id = None
        if classification == "QUOTE_REQUEST" and not missing:
            source_request_id = _insert_source_request(conn, extracted, sender_name, sender_email, subject, body, message_id)
        elif classification == "QUOTE_REQUEST":
            clarification_subject, clarification_body = clarification_copy(sender_name, missing, subject)
        cursor = conn.execute("""INSERT INTO email_messages(gmail_uid,message_id,sender_name,sender_email,subject,received_at,body,ai_provider,extraction_json,status,missing_fields,clarification_subject,clarification_body,gmail_action,source_request_id,last_error,classification,parent_message_id,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (gmail_uid, message_id, sender_name, sender_email, subject, created, body, provider, json.dumps(extracted), status,
           ", ".join(missing), clarification_subject, clarification_body, gmail_action, source_request_id, last_error,
           classification, parent["id"] if parent else None, created, created))
        record_id = cursor.lastrowid
        if parent and not missing and source_request_id:
            conn.execute("UPDATE email_messages SET status='FOLLOW_UP_COMPLETED',source_request_id=?,updated_at=? WHERE id=?",
                         (source_request_id, created, parent["id"]))
    if classification == "QUOTE_REQUEST" and missing and create_external_draft and configuration()["gmail_configured"]:
        try:
            gmail_action = create_gmail_draft(sender_email, clarification_subject, clarification_body, message_id)
            status = "CLARIFICATION_DRAFTED"
        except Exception as exc:
            last_error = str(exc)
        with connection() as conn:
            conn.execute("UPDATE email_messages SET status=?,gmail_action=?,last_error=?,updated_at=? WHERE id=?",
                         (status, gmail_action, last_error, now_iso(), record_id))
    return row("SELECT * FROM email_messages WHERE id=?", (record_id,)), True


def _decode_header(value):
    try:
        return str(make_header(decode_header(value or "")))
    except Exception:
        return value or ""


def _message_body(message):
    plain = []
    html_parts = []
    parts = message.walk() if message.is_multipart() else [message]
    for part in parts:
        if part.get_content_disposition() == "attachment":
            continue
        content_type = part.get_content_type()
        if content_type not in ("text/plain", "text/html"):
            continue
        try:
            text = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        (plain if content_type == "text/plain" else html_parts).append(text)
    if plain:
        return "\n".join(plain).strip()
    cleaned = re.sub(r"<[^>]+>", " ", "\n".join(html_parts))
    return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()


def _sync_gmail_once(limit=10):
    config = configuration()
    if not config["gmail_configured"]:
        raise ValueError("Gmail is not configured. Copy .env.example to .env and add the mailbox plus a Google App Password.")
    reprocessed = reprocess_clarifications()
    client = _imap()
    imported = []
    duplicates = 0
    try:
        status, _ = client.select("INBOX", readonly=True)
        if status != "OK":
            raise RuntimeError("Could not open the Gmail inbox.")
        criteria = config["imap_search"].strip() or 'UNSEEN SUBJECT "QUOTE REQUEST"'
        status, data = client.uid("search", None, criteria)
        if status != "OK":
            raise RuntimeError("Gmail search failed.")
        uids = (data[0] or b"").split()[-limit:]
        for uid in uids:
            status, payload = client.uid("fetch", uid, "(BODY.PEEK[])")
            if status != "OK" or not payload or not isinstance(payload[0], tuple):
                continue
            raw = payload[0][1]
            message = message_from_bytes(raw, policy=policy.default)
            sender_name, sender_email = parseaddr(_decode_header(message.get("From")))
            subject = _decode_header(message.get("Subject")) or "Quote request"
            message_id = message.get("Message-ID") or "<gmail-" + hashlib.sha1(raw).hexdigest() + ">"
            if row("SELECT id FROM email_messages WHERE message_id=?", (message_id,)):
                duplicates += 1
                continue
            record, created = ingest_email(sender_name, sender_email, subject, _message_body(message), message_id, uid.decode(), True)
            if created:
                imported.append({"id": record["id"], "subject": subject, "status": record["status"]})
    finally:
        try:
            client.logout()
        except Exception:
            pass
    return {"checked": len(imported) + duplicates, "imported": len(imported), "duplicates": duplicates,
            "reprocessed": reprocessed, "messages": imported}


def reprocess_clarifications():
    """Re-evaluate old clarification records after intake requirements change."""
    updated = 0
    candidates = rows("""SELECT * FROM email_messages WHERE source_request_id IS NULL
                          AND status LIKE 'CLARIFICATION%' ORDER BY id""")
    for existing in candidates:
        extracted, provider = analyse_email(existing["subject"], existing["body"])
        extracted["repairer"] = extracted.get("repairer") or existing["sender_name"]
        missing = required_information(extracted)
        with connection() as conn:
            if not missing:
                source_request_id = _insert_source_request(conn, extracted, existing["sender_name"], existing["sender_email"],
                                                           existing["subject"], existing["body"], existing["message_id"])
                conn.execute("""UPDATE email_messages SET ai_provider=?,extraction_json=?,status='READY_TO_IMPORT',missing_fields='',
                                 clarification_subject=NULL,clarification_body=NULL,source_request_id=?,last_error=NULL,updated_at=? WHERE id=?""",
                             (provider,json.dumps(extracted),source_request_id,now_iso(),existing["id"]))
                updated += 1
            else:
                subject, body = clarification_copy(existing["sender_name"], missing, existing["subject"])
                conn.execute("""UPDATE email_messages SET ai_provider=?,extraction_json=?,missing_fields=?,
                                 clarification_subject=?,clarification_body=?,updated_at=? WHERE id=?""",
                             (provider,json.dumps(extracted),", ".join(missing),subject,body,now_iso(),existing["id"]))
    return updated


def sync_gmail(limit=10):
    if not _SYNC_LOCK.acquire(blocking=False):
        raise ValueError("Gmail sync is already running. Please wait for it to finish.")
    try:
        return _sync_gmail_once(limit)
    finally:
        _SYNC_LOCK.release()


def inject_sample(kind="complete"):
    if kind == "spam":
        subject = "QUOTE REQUEST — urgent investment offer"
        body = "Exclusive crypto investment opportunity. Send gift cards today to unlock guaranteed returns."
        sender_name, sender_email = "Promotions", "spam@example.invalid"
    elif kind == "missing":
        subject = "QUOTE REQUEST — Corolla radiator"
        body = "Hi, could you please quote a radiator for our Toyota Corolla? Rego RCH218. Thanks, Casey"
        sender_name, sender_email = "Casey at Richmond Repairs", "casey@example.invalid"
    else:
        subject = "QUOTE REQUEST — 2018 Corolla RAD + LH H/L"
        body = """Hi team,
Please quote 1 x RAD and 1 x LH H/L for a 2018 Toyota Corolla auto, 1.8L petrol.
Registration: RCH218, VIC. VIN: JTD18CORLA0000001.
Regards, Casey at Richmond Repairs"""
        sender_name, sender_email = "Casey at Richmond Repairs", "casey@example.invalid"
    record, _ = ingest_email(sender_name, sender_email, subject, body, f"<sample-{uuid.uuid4()}@erasr.local>", None, False)
    return _serialise_message(record)


def _serialise_message(record):
    item = dict(record)
    item["extraction"] = json.loads(item.pop("extraction_json"))
    return item


def status_payload():
    messages = [_serialise_message(item) for item in rows("SELECT * FROM email_messages ORDER BY id DESC LIMIT 30")]
    config = configuration()
    return {"configuration": config, "messages": messages,
            "counts": {"ready": sum(m["status"] in ("READY_TO_IMPORT", "MERGED_FOLLOW_UP") for m in messages),
                       "clarification": sum("CLARIFICATION" in m["status"] for m in messages),
                       "ignored": sum(m["status"].startswith("IGNORED") for m in messages),
                       "quote_drafts": sum(m["status"] in ("QUOTE_DRAFTED", "QUOTE_SENT", "QUOTE_READY_LOCAL") for m in messages)}}


def handle_approved_quote(quote_id, response):
    message = row("""SELECT em.* FROM email_messages em JOIN source_requests s ON s.id=em.source_request_id
                     JOIN quotes q ON q.source_request_id=s.id WHERE q.id=?""", (quote_id,))
    if not message:
        return {"action": "LOCAL_RECORD", "message": "This quotation did not originate from Gmail."}
    priced_lines = response["lines"]
    unavailable_lines = response.get("excluded", [])
    lines = "\n".join(
        f"• {line['description']} (Qty {line.get('quantity', 1)}): {line['part_number']} / {line['sku']} — "
        f"A${line['price_ex_gst']:.2f} ex GST — Available"
        for line in priced_lines
    ) or "• No items were priced."
    unavailable = "\n".join(
        f"• {line['description']} (Qty {line.get('quantity', 1)}): "
        f"{line['status'].replace('_', ' ').title()} — unavailable and not priced"
        f"{' — ' + str(line.get('reason')) if line.get('reason') else ''}"
        for line in unavailable_lines
    )
    unavailable_section = f"\nUnavailable requested items (not priced):\n{unavailable}\n" if unavailable else ""
    provider = "Deterministic quote email"
    copy = None
    try:
        copy = _gemini_quote_copy(message["sender_name"], response["quote_number"], len(priced_lines), len(unavailable_lines))
        if copy:
            provider = "Gemini quote email"
    except Exception as exc:
        provider = f"Deterministic quote email (Gemini error: {type(exc).__name__})"
    opening = copy["opening"] if copy else "Your requested quotation is ready. Unavailable items are included below without a price."
    closing = copy["closing"] if copy else "Please reply to this email if you have any questions about the quotation."
    body = f"""Hi {message['sender_name'] or 'there'},

{opening}

Priced requested items:

{lines}
{unavailable_section}

Subtotal: A${response['subtotal']:.2f}
GST: A${response['gst']:.2f}
Total inc. GST: A${response['total']:.2f}

{response.get('employee_note') or ''}

{closing}

Kind regards,
Erasr Parts"""
    subject = f"Quotation {response['quote_number']} — {message['subject']}"
    config = configuration()
    if not config["gmail_configured"]:
        action = "QUOTE_READY_LOCAL"
        detail = "Quote email prepared locally; configure Gmail to deliver it."
    else:
        try:
            if config.get("delivery_mode") == "send":
                create_action = send_gmail(message["sender_email"], subject, body, message["message_id"])
                action, detail = "QUOTE_SENT", create_action
            else:
                create_action = create_gmail_draft(message["sender_email"], subject, body, message["message_id"])
                action, detail = "QUOTE_DRAFTED", create_action
        except Exception as exc:
            action, detail = "QUOTE_READY_LOCAL", f"Gmail delivery failed: {exc}"
    with connection() as conn:
        conn.execute("UPDATE email_messages SET status=?,gmail_action=?,last_error=?,updated_at=? WHERE id=?",
                     (action, detail, None if action != "QUOTE_READY_LOCAL" else detail, now_iso(), message["id"]))
    return {"action": action, "message": detail, "recipient": message["sender_email"],
            "subject": subject, "copy_provider": provider}
