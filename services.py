"""Deterministic quotation workflow services for the Flask demonstration."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import re
import uuid
from database import connection, row, rows
from part_dictionary import dictionary_stats, recognise_part
from vehicle_lookup import normalise_state, resolve_vehicle_details

GST_DEFAULT = Decimal("10")
READY = {"READY", "PRICE_OVERRIDE_REVIEW"}

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def category_for(description):
    return recognise_part(description)["category"]


def warehouse_city(location):
    location=(location or "").upper()
    if "NSW" in location or "SYDNEY" in location: return "Sydney"
    if "QLD" in location or "BRISBANE" in location: return "Brisbane"
    return "Melbourne"

def event(conn, quote_id, event_type, message):
    conn.execute("INSERT INTO events(quote_id,event_type,message,created_at) VALUES(?,?,?,?)",(quote_id,event_type,message,now_iso()))

def _next_quote_number(conn):
    current = conn.execute("SELECT COALESCE(MAX(id),0) FROM quotes").fetchone()[0]
    return f"Q-{1001 + current}"


def _create_quote(conn, source):
    existing = conn.execute("SELECT id,quote_number FROM quotes WHERE source_request_id=?", (source["id"],)).fetchone()
    if existing:
        conn.execute("UPDATE source_requests SET status='IMPORTED' WHERE id=?", (source["id"],))
        return existing["id"], existing["quote_number"], False
    quote_number = _next_quote_number(conn)
    cursor = conn.execute(
        "INSERT INTO quotes(quote_number,source_request_id,processing_status,imported_at) VALUES(?,?,'AWAITING_VERIFICATION',?)",
        (quote_number, source["id"], now_iso()),
    )
    quote_id = cursor.lastrowid
    for source_line in conn.execute("SELECT id FROM source_lines WHERE source_request_id=?", (source["id"],)):
        conn.execute("INSERT INTO quote_lines(quote_id,source_line_id) VALUES(?,?)", (quote_id, source_line["id"]))
    conn.execute("UPDATE source_requests SET status='IMPORTED' WHERE id=?", (source["id"],))
    event(conn, quote_id, "IMPORTED", f"Imported {source['source']} request {source['external_id']} without manual re-entry.")
    _precheck_quote(conn, quote_id)
    return quote_id, quote_number, True


def fetch_new_quotes():
    logs=[]
    with connection() as conn:
        counts={r["source"]:r["count"] for r in conn.execute("SELECT source,COUNT(*) count FROM source_requests WHERE status='NEW' GROUP BY source")}
        logs.append({"type":"connect","message":"Connecting to PartsCheck source…"})
        logs.append({"type":"found","message":f"Found {counts.get('PartsCheck',0)} new PartsCheck quotations.","count":counts.get("PartsCheck",0)})
        logs.append({"type":"connect","message":"Checking connected email inbox…"})
        logs.append({"type":"found","message":f"Found {counts.get('Email',0)} new email quotations.","count":counts.get("Email",0)})
        pending=conn.execute("SELECT * FROM source_requests WHERE status='NEW' ORDER BY required_by").fetchall()
        imported=[]
        for source in pending:
            _, quote_number, created = _create_quote(conn, source)
            if created:
                imported.append(quote_number)
        logs.append({"type":"import","message":f"Imported and availability-filtered {len(imported)} quotation requests.","count":len(imported)})
        logs.append({"type":"complete","message":f"{len(imported)} requests ready for initial human verification.","count":len(imported)})
    return {"imported":len(imported),"quote_numbers":imported,"imported_ids":imported,"logs":logs,"source_counts":counts}

def _candidate_rows(conn, source, source_line):
    category=category_for(source_line["description"])
    if source_line["requested_ref"]:
        return conn.execute("SELECT * FROM catalogue_parts WHERE part_number=?",(source_line["requested_ref"],)).fetchall()
    params=[category,source["vehicle_make"],source["vehicle_model"],source["vehicle_year"],source["vehicle_year"]]
    sql="""SELECT * FROM catalogue_parts WHERE category=? AND make=? AND model=?
           AND year_from<=? AND year_to>=?"""
    if source_line["position"]:
        sql += " AND (position=? OR position IS NULL)"
        params.append(source_line["position"])
    return conn.execute(sql,params).fetchall()

def _fitment(source, source_line, candidate):
    checks=[]; conflicts=[]; missing=[]
    for field in ("vehicle_make","vehicle_model","vehicle_year"):
        part_field={"vehicle_make":"make","vehicle_model":"model","vehicle_year":None}[field]
        actual=source[field]
        expected=(candidate["year_from"],candidate["year_to"]) if field=="vehicle_year" else candidate[part_field]
        if not actual: missing.append(field.replace("vehicle_",""))
        elif field=="vehicle_year" and not (expected[0]<=actual<=expected[1]): conflicts.append(f"year {actual} outside {expected[0]}–{expected[1]}")
        elif field!="vehicle_year" and str(actual).lower()!=str(expected).lower(): conflicts.append(f"{field.replace('vehicle_','')} {actual} ≠ {expected}")
        else: checks.append(f"{field.replace('vehicle_','').title()} matched")
    if candidate["transmission"]:
        if not source["transmission"]: missing.append("transmission")
        elif candidate["transmission"].lower()!=source["transmission"].lower():
            conflicts.append(f"part is {candidate['transmission']}-only; vehicle is {source['transmission']}")
        else: checks.append(f"Transmission {source['transmission']} matched")
    if candidate["position"]:
        if not source_line["position"]: missing.append("part position")
        elif candidate["position"]!=source_line["position"]: conflicts.append(f"requested {source_line['position']}; part is {candidate['position']}")
        else: checks.append(f"Position {candidate['position']} matched")
    if conflicts: return "MISMATCH", "; ".join(conflicts), checks
    if missing: return "NEEDS_CLARIFICATION", "Confirm " + ", ".join(missing), checks
    return "CHECKS_PASSED", "Known configured constraints passed; not a real-world fitment guarantee.", checks

def _price(conn, customer, inventory):
    latest_cost=money(inventory["cost"] or 0)
    list_price=money(inventory["base_price"] or 0)
    contract=conn.execute("SELECT price_ex_gst FROM contract_prices WHERE customer_id=? AND sku=?",(customer["id"],inventory["sku"])).fetchone()
    if contract:
        price=money(contract["price_ex_gst"])
        rule=f"Configured contract price; latest ERP cost A${latest_cost:.2f}; market list A${list_price:.2f}"
    else:
        markup=Decimal(str(customer["markup"]))
        price=money(latest_cost*(Decimal("1")+markup/100))
        if customer["discount"]:
            price=money(price*(Decimal("1")-Decimal(str(customer["discount"]))/100))
        rule=f"Latest cost A${latest_cost:.2f} + {customer['markup']:.0f}% markup" + (f", less {customer['discount']:.0f}% customer rebate" if customer["discount"] else "")
        if list_price>0 and price>list_price:
            price=list_price
            rule+=f"; capped at market list A${list_price:.2f}"
        elif list_price>0:
            rule+=f"; market list A${list_price:.2f}"
    return price, rule

def _process_line(conn, quote, source, customer, line, apply_pricing=False):
    source_line=conn.execute("SELECT * FROM source_lines WHERE id=?",(line["source_line_id"],)).fetchone()
    candidates=_candidate_rows(conn,source,source_line)
    empty={"candidate_part_number":None,"sku":None,"fitment_status":"NO_MATCH","stock":None,"eta":None,
           "cost":None,"original_price":None,"adjusted_price":None,"override_reason":"",
           "evidence":"No catalogue candidate for the configured vehicle and requested category.","line_status":"UNRESOLVED"}
    if not candidates:
        empty.update(line_status="NOT_SOLD",evidence="This requested part category is not sold in the configured catalogue range. It remains in this quote as unavailable and will not be priced.")
        return empty
    evaluated=[]
    for candidate in candidates:
        status, explanation, checks=_fitment(source,source_line,candidate)
        evaluated.append((candidate,status,explanation,checks))
    passed=[item for item in evaluated if item[1]=="CHECKS_PASSED"]
    if len(passed)>1:
        empty.update(fitment_status="MULTIPLE_MATCHES",evidence=f"{len(passed)} compatible candidates found; select one during review.")
        return empty
    selected=passed[0] if passed else evaluated[0]
    candidate,status,explanation,checks=selected
    inventory=conn.execute("SELECT * FROM inventory WHERE part_number=?",(candidate["part_number"],)).fetchone()
    base={"candidate_part_number":candidate["part_number"],"fitment_status":status,
          "evidence":explanation+" Evidence: "+candidate["evidence_source"]+". "+candidate["restriction_note"]+". "+", ".join(checks),
          "sku":None,"stock":None,"eta":None,"cost":None,"original_price":None,"adjusted_price":None,
          "override_reason":"","line_status":"UNRESOLVED"}
    if status!="CHECKS_PASSED": return base
    if not inventory or not inventory["sku"]:
        base.update(sku=None,stock=inventory["stock"] if inventory else None,cost=inventory["cost"] if inventory else None,
                    eta=inventory["eta"] if inventory else None,evidence=base["evidence"]+" No exact ERP SKU mapping.",line_status="NO_ERP_SKU")
        return base
    base.update(sku=inventory["sku"],stock=inventory["stock"],cost=inventory["cost"],eta=inventory["eta"],
                evidence=base["evidence"]+" ERP exact reference match.")
    if inventory["stock"]<source_line["quantity"]:
        base.update(line_status="OUT_OF_STOCK",original_price=None,adjusted_price=None,
                    evidence=base["evidence"]+f" Requested {source_line['quantity']}; available {inventory['stock']}. No price applied while unavailable.")
    else:
        base.update(line_status="READY")
        if apply_pricing:
            price,rule=_price(conn,customer,inventory)
            base.update(original_price=float(price),adjusted_price=float(price),
                        evidence=base["evidence"]+f" Pricing: {rule}.")
    return base


def _precheck_quote(conn, quote_id):
    quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
    source=conn.execute("SELECT * FROM source_requests WHERE id=?",(quote["source_request_id"],)).fetchone()
    customer=conn.execute("SELECT * FROM customers WHERE id=?",(source["customer_id"],)).fetchone()
    exceptions=0
    lines=conn.execute("SELECT * FROM quote_lines WHERE quote_id=? ORDER BY id",(quote_id,)).fetchall()
    for line in lines:
        result=_process_line(conn,quote,source,customer,line,apply_pricing=True)
        assignments=", ".join(f"{key}=?" for key in result)
        not_sold=result["line_status"]=="NOT_SOLD"
        resolution="Not sold by this business — no configured catalogue range" if not_sold else ""
        conn.execute(f"UPDATE quote_lines SET {assignments},included=1,verification_status='PENDING',verification_note=?,verified_at=NULL,resolution_note=?,resolved_at=? WHERE id=?",
                     [*result.values(),resolution,resolution,now_iso() if not_sold else None,line["id"]])
        if result["line_status"]!="READY": exceptions+=1
    conn.execute("UPDATE quotes SET stage='QUOTES',processing_status='AWAITING_VERIFICATION',processed_at=?,owner_status='NOT_READY' WHERE id=?",
                 (now_iso(),quote_id))
    totals=recalculate_quote(conn,quote_id)
    event(conn,quote_id,"PRECHECK_COMPLETED",f"Catalogue, fitment, inventory and customer pricing completed; {len(lines)-exceptions} available line(s), {exceptions} exception(s).")
    return {"available":len(lines)-exceptions,"exceptions":exceptions,"totals":totals}

def recalculate_quote(conn, quote_id):
    quote=conn.execute("SELECT q.*,s.customer_id FROM quotes q JOIN source_requests s ON s.id=q.source_request_id WHERE q.id=?",(quote_id,)).fetchone()
    settings=conn.execute("SELECT * FROM company_settings WHERE id=1").fetchone()
    lines=conn.execute("SELECT ql.*,sl.quantity FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id WHERE ql.quote_id=?",(quote_id,)).fetchall()
    subtotal=Decimal("0")
    for line in lines:
        if line["included"] and line["adjusted_price"] is not None and line["line_status"] in READY:
            subtotal += Decimal(str(line["adjusted_price"]))*line["quantity"]
    subtotal=money(subtotal)
    gst=money(subtotal*Decimal(str(settings["gst_rate"]))/100)
    fee=money(settings["delivery_fee"]) if subtotal>0 else Decimal("0.00")
    total=money(subtotal+gst+fee)
    conn.execute("UPDATE quotes SET subtotal=?,gst=?,delivery_fee=?,total=? WHERE id=?",(float(subtotal),float(gst),float(fee),float(total),quote_id))
    return {"subtotal":float(subtotal),"gst":float(gst),"delivery_fee":float(fee),"total":float(total)}

def process_pending_quotes():
    activity=[]; processed=[]; exceptions=0
    with connection() as conn:
        quotes=conn.execute("SELECT * FROM quotes WHERE stage='QUOTES' ORDER BY id").fetchall()
        for position, quote in enumerate(quotes, start=1):
            result=_precheck_quote(conn,quote["id"])
            exceptions+=result["exceptions"]
            processed.append(quote["quote_number"])
            steps=["Identifying vehicle","Searching parts catalogue","Checking part compatibility","Matching company inventory","Applying rebate and customer pricing"]
            activity.append({"quote":quote["quote_number"],"index":position,"total":len(quotes),"steps":steps,
                             "outcome":f"{result['available']} priced line(s) awaiting verification","totals":result["totals"]})
    return {"processed":len(processed),"quote_numbers":processed,"exceptions":exceptions,"activity":activity}


def verify_quote_lines(quote_id, selected_line_ids):
    try:
        selected={int(value) for value in (selected_line_ids or [])}
    except (TypeError,ValueError):
        raise ValueError("Select valid available parts before sending the quote to pricing.")
    if not selected:
        raise ValueError("Select at least one available part to approve for pricing.")
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if not quote or quote["stage"]!="QUOTES":
            raise ValueError("Initial verification is only available in the Quotes stage.")
        source=conn.execute("SELECT * FROM source_requests WHERE id=?",(quote["source_request_id"],)).fetchone()
        customer=conn.execute("SELECT * FROM customers WHERE id=?",(source["customer_id"],)).fetchone()
        lines=conn.execute("""SELECT ql.*,sl.quantity,sl.description FROM quote_lines ql
                              JOIN source_lines sl ON sl.id=ql.source_line_id WHERE ql.quote_id=? ORDER BY ql.id""",(quote_id,)).fetchall()
        eligible={line["id"] for line in lines if line["included"] and line["line_status"]=="READY" and line["adjusted_price"] is not None}
        invalid=selected-eligible
        if invalid:
            raise ValueError("One or more selected parts are no longer available. Refresh the quote and verify again.")
        verified_at=now_iso()
        for line in lines:
            if line["id"] in selected:
                inventory=conn.execute("SELECT * FROM inventory WHERE part_number=?",(line["candidate_part_number"],)).fetchone()
                if not inventory or not inventory["sku"] or inventory["stock"]<line["quantity"]:
                    raise ValueError(f"{line['description']} is no longer available in the required quantity.")
                price,rule=_price(conn,customer,inventory)
                existing_price=line["adjusted_price"] if line["adjusted_price"] is not None else float(price)
                original_price=line["original_price"] if line["original_price"] is not None else float(price)
                verified_line_status="PRICE_OVERRIDE_REVIEW" if line["line_status"]=="PRICE_OVERRIDE_REVIEW" else "READY"
                conn.execute("""UPDATE quote_lines SET included=1,verification_status='APPROVED',verification_note='Confirmed for pricing during initial verification',
                                 verified_at=?,stock=?,eta=?,cost=?,original_price=?,adjusted_price=?,line_status=?,
                                 evidence=evidence||?,resolution_note='',resolved_at=NULL WHERE id=?""",
                             (verified_at,inventory["stock"],inventory["eta"],inventory["cost"],original_price,existing_price,verified_line_status,
                              f" Initial human verification approved this line. Current pricing retained; base rule: {rule}.",line["id"]))
            else:
                reason=("Employee marked this line unavailable during initial verification" if line["line_status"]=="READY"
                        else f"Unavailable for pricing: {line['line_status'].replace('_',' ').title()}")
                unavailable_status="UNAVAILABLE" if line["line_status"]=="READY" else line["line_status"]
                conn.execute("""UPDATE quote_lines SET included=1,verification_status='UNAVAILABLE',verification_note=?,
                                 verified_at=?,original_price=NULL,adjusted_price=NULL,override_reason='',line_status=?,
                                 resolution_note=?,resolved_at=? WHERE id=?""",
                             (reason,verified_at,unavailable_status,reason,verified_at,line["id"]))
        conn.execute("UPDATE quotes SET stage='PRICED',processing_status='READY_FOR_REVIEW',owner_status='NOT_READY',allow_partial=? WHERE id=?",
                     (1 if len(selected)<len(lines) else 0,quote_id))
        totals=recalculate_quote(conn,quote_id)
        event(conn,quote_id,"INITIAL_VERIFICATION_APPROVED",f"Human verified {len(selected)} priced line(s); {len(lines)-len(selected)} unavailable line(s) moved forward unpriced.")
        return {"approved":len(selected),"unavailable":len(lines)-len(selected),"not_supplied":len(lines)-len(selected),"totals":totals}

def update_price(quote_id,line_id,price,reason):
    price=money(price)
    if price<=0 or not reason.strip(): raise ValueError("Enter a positive price and an override reason.")
    with connection() as conn:
        line=conn.execute("SELECT * FROM quote_lines WHERE id=? AND quote_id=?",(line_id,quote_id)).fetchone()
        if not line or line["fitment_status"]!="CHECKS_PASSED" or not line["sku"]: raise ValueError("Only fitment-passed, ERP-matched lines can be repriced.")
        inventory=conn.execute("SELECT cost,base_price FROM inventory WHERE part_number=?",(line["candidate_part_number"],)).fetchone()
        cost=money(inventory["cost"] if inventory else line["cost"])
        list_price=money(inventory["base_price"] if inventory else 0)
        margin=(price-cost)/price*100
        list_discount=(list_price-price)/list_price*100 if list_price>0 else Decimal("0")
        source=conn.execute("SELECT s.* FROM source_requests s JOIN quotes q ON q.source_request_id=s.id WHERE q.id=?",(quote_id,)).fetchone()
        customer=conn.execute("SELECT * FROM customers WHERE id=?",(source["customer_id"],)).fetchone()
        above_list=list_price>0 and price>list_price
        status="PRICE_OVERRIDE_REVIEW" if margin<Decimal(str(customer["minimum_margin"])) or above_list else "READY"
        previous_price=line["adjusted_price"] if line["adjusted_price"] is not None else line["original_price"]
        conn.execute("UPDATE quote_lines SET original_price=COALESCE(original_price,?),adjusted_price=?,override_reason=?,line_status=?,verification_status='PENDING',resolution_note='',resolved_at=NULL WHERE id=?",
                     (float(price),float(price),reason.strip(),status,line_id))
        totals=recalculate_quote(conn,quote_id)
        previous_copy=f"A${previous_price:.2f}" if previous_price is not None else "unpriced"
        event(conn,quote_id,"PRICE_OVERRIDE",f"Line {line_id} changed from {previous_copy} to A${price:.2f}; reason: {reason.strip()}; latest cost A${cost:.2f}; market list A${list_price:.2f}; margin {margin:.1f}%; list variance {list_discount:.1f}%.")
        return {"margin":float(margin),"list_discount":float(list_discount),"latest_cost":float(cost),"list_price":float(list_price),
                "above_list":above_list,"minimum":customer["minimum_margin"],"warning":status=="PRICE_OVERRIDE_REVIEW","totals":totals}

def exclude_line(quote_id,line_id,excluded):
    with connection() as conn:
        line=conn.execute("SELECT * FROM quote_lines WHERE id=? AND quote_id=?",(line_id,quote_id)).fetchone()
        if not line: raise ValueError("Quote line not found.")
        if excluded:
            conn.execute("UPDATE quote_lines SET included=0,verification_status='REJECTED' WHERE id=?",(line_id,))
        else:
            conn.execute("UPDATE quote_lines SET included=1,verification_status='PENDING',verification_note='Returned from Unavailable parts for employee review',verified_at=NULL,resolution_note='',resolved_at=NULL WHERE id=?",(line_id,))
        conn.execute("UPDATE quotes SET allow_partial=1 WHERE id=?",(quote_id,))
        totals=recalculate_quote(conn,quote_id)
        event(conn,quote_id,"LINE_EXCLUDED" if excluded else "LINE_RESTORED",f"Line {line_id} {'excluded from' if excluded else 'restored to'} the draft by employee review.")
        return totals

def confirm_line_unavailable(quote_id,line_id,reason):
    reason=(reason or "").strip()
    if not reason: raise ValueError("Enter why the part cannot be supplied so the decision is retained in the audit record.")
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if not quote or quote["stage"] not in ("QUOTES","PRICED"): raise ValueError("Parts can only be marked unavailable during quote verification.")
        line=conn.execute("""SELECT ql.*,sl.description FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id
                             WHERE ql.id=? AND ql.quote_id=?""",(line_id,quote_id)).fetchone()
        if not line: raise ValueError("Quote line not found.")
        unavailable_status="UNAVAILABLE" if line["line_status"] in READY else line["line_status"]
        conn.execute("""UPDATE quote_lines SET included=1,line_status=?,original_price=NULL,adjusted_price=NULL,
                         verification_status='UNAVAILABLE',verification_note=?,verified_at=?,resolution_note=?,resolved_at=? WHERE id=?""",
                     (unavailable_status,reason,now_iso(),reason,now_iso(),line_id))
        conn.execute("UPDATE quotes SET allow_partial=1 WHERE id=?",(quote_id,))
        totals=recalculate_quote(conn,quote_id)
        event(conn,quote_id,"PART_CONFIRMED_UNAVAILABLE",f"{line['description']} retained as not supplied; employee reason: {reason}")
        return {"totals":totals,"line_id":line_id,"status":"CONFIRMED_UNAVAILABLE"}


def confirm_line_available(quote_id,line_id,confirmed_quantity,note):
    try:
        confirmed_quantity=int(confirmed_quantity)
    except (TypeError,ValueError):
        raise ValueError("Enter the physically confirmed stock quantity.")
    note=(note or "").strip()
    if confirmed_quantity<=0:
        raise ValueError("Confirmed stock quantity must be greater than zero.")
    if not note:
        raise ValueError("Enter a shelf-check note or stock reference for the audit history.")
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if not quote or quote["stage"] not in ("QUOTES","PRICED"):
            raise ValueError("Stock can only be confirmed during quote verification.")
        line=conn.execute("""SELECT ql.*,sl.description,sl.quantity FROM quote_lines ql
                             JOIN source_lines sl ON sl.id=ql.source_line_id
                             WHERE ql.id=? AND ql.quote_id=?""",(line_id,quote_id)).fetchone()
        if not line:
            raise ValueError("Quote line not found.")
        if line["fitment_status"]!="CHECKS_PASSED" or not line["candidate_part_number"] or not line["sku"]:
            raise ValueError("Only a fitment-passed part with an exact ERP mapping can be confirmed available.")
        if confirmed_quantity<line["quantity"]:
            raise ValueError(f"This request needs {line['quantity']} unit(s); the confirmed quantity is not enough.")
        inventory=conn.execute("SELECT * FROM inventory WHERE part_number=?",(line["candidate_part_number"],)).fetchone()
        if not inventory:
            raise ValueError("The selected part has no inventory record to update.")
        previous=int(inventory["stock"])
        new_stock=max(previous,confirmed_quantity)
        conn.execute("UPDATE inventory SET stock=?,eta='Ready for dispatch' WHERE id=?",(new_stock,inventory["id"]))
        original_price=adjusted_price=None
        pricing_copy=" Manual price entry is required before this line can be quoted."
        if quote["stage"]=="QUOTES":
            source=conn.execute("SELECT * FROM source_requests WHERE id=?",(quote["source_request_id"],)).fetchone()
            customer=conn.execute("SELECT * FROM customers WHERE id=?",(source["customer_id"],)).fetchone()
            price,rule=_price(conn,customer,inventory)
            original_price=adjusted_price=float(price)
            pricing_copy=f" Initial pricing applied using {rule}."
        checked_at=now_iso()
        conn.execute("""UPDATE quote_lines SET included=1,stock=?,eta='Ready for dispatch',line_status='READY',
                         original_price=?,adjusted_price=?,verification_status='PENDING',verification_note=?,
                         verified_at=NULL,resolution_note='',resolved_at=NULL,evidence=evidence||? WHERE id=?""",
                     (new_stock,original_price,adjusted_price,f"Physical stock confirmed: {note}",
                      f" Physical shelf check confirmed {confirmed_quantity} unit(s); {note}.{pricing_copy}",line_id))
        conn.execute("UPDATE quote_lines SET stock=? WHERE candidate_part_number=? AND id<>?",(new_stock,line["candidate_part_number"],line_id))
        customer_location=conn.execute("""SELECT c.location FROM customers c JOIN source_requests s ON s.customer_id=c.id
                                           JOIN quotes q ON q.source_request_id=s.id WHERE q.id=?""",(quote_id,)).fetchone()
        local_city=warehouse_city(customer_location["location"] if customer_location else "")
        conn.execute("""INSERT INTO warehouse_stock(part_number,city,state,stock,inbound_quantity,eta,transfer_eta)
                        VALUES(?,?,?,?,0,'Ready for dispatch','Local pickup')
                        ON CONFLICT(part_number,city) DO UPDATE SET stock=excluded.stock,eta='Ready for dispatch'""",
                     (line["candidate_part_number"],local_city,{"Melbourne":"VIC","Sydney":"NSW","Brisbane":"QLD"}.get(local_city,"VIC"),new_stock))
        conn.execute("INSERT INTO restock_events(part_number,quantity,previous_stock,new_stock,note,created_at) VALUES(?,?,?,?,?,?)",
                     (line["candidate_part_number"],max(0,new_stock-previous),previous,new_stock,"Physical verification: "+note,checked_at))
        totals=recalculate_quote(conn,quote_id)
        event(conn,quote_id,"PART_CONFIRMED_AVAILABLE",f"{line['description']} confirmed physically available ({confirmed_quantity} unit(s)); inventory updated from {previous} to {new_stock}; reference: {note}.")
        event(conn,None,"INVENTORY_PHYSICAL_CHECK",f"{line['candidate_part_number']} physical count confirmed at {new_stock}; reference: {note}.")
        return {"line_id":line_id,"part_number":line["candidate_part_number"],"previous_stock":previous,
                "new_stock":new_stock,"status":"READY","totals":totals}


def line_availability(quote_id,line_id):
    detail=row("""SELECT q.id quote_id,q.quote_number,s.repairer,s.external_id,c.location,
                         ql.id line_id,ql.candidate_part_number,ql.sku,ql.line_status,
                         sl.description requested_description,sl.quantity,cp.description candidate_description,
                         i.stock erp_stock,i.eta erp_eta
                  FROM quotes q JOIN source_requests s ON s.id=q.source_request_id
                  JOIN customers c ON c.id=s.customer_id JOIN quote_lines ql ON ql.quote_id=q.id
                  JOIN source_lines sl ON sl.id=ql.source_line_id
                  LEFT JOIN catalogue_parts cp ON cp.part_number=ql.candidate_part_number
                  LEFT JOIN inventory i ON i.part_number=ql.candidate_part_number
                  WHERE q.id=? AND ql.id=?""",(quote_id,line_id))
    if not detail: raise ValueError("Quote line not found.")
    if not detail["candidate_part_number"]: raise ValueError("Choose a catalogue candidate before checking warehouse availability.")
    warehouses=rows("""SELECT city,state,stock,inbound_quantity,eta,transfer_eta FROM warehouse_stock
                       WHERE part_number=? ORDER BY CASE city WHEN 'Melbourne' THEN 1 WHEN 'Sydney' THEN 2 ELSE 3 END""",
                    (detail["candidate_part_number"],))
    requested_city=warehouse_city(detail["location"])
    local=next((item for item in warehouses if item["city"]==requested_city),None)
    if not local:
        local={"city":requested_city,"state":"","stock":detail["erp_stock"] or 0,"inbound_quantity":0,
               "eta":detail["erp_eta"] or "No inbound order","transfer_eta":"Local pickup"}
    other=[item for item in warehouses if item["city"]!=requested_city]
    transfer_options=[item for item in other if item["stock"]>=detail["quantity"]]
    if local["stock"]>=detail["quantity"]:
        summary="Available locally"
    elif transfer_options:
        summary=f"Transfer available from {transfer_options[0]['city']}"
    elif local["inbound_quantity"]:
        summary=local["eta"]
    else:
        summary="No available stock or inbound order"
    return {"part_number":detail["candidate_part_number"],"sku":detail["sku"],
            "description":detail["candidate_description"] or detail["requested_description"],
            "requested_description":detail["requested_description"],"requested_quantity":detail["quantity"],
            "repairer":detail["repairer"],"quote_number":detail["quote_number"],
            "customer_location":detail["location"],"requested_city":requested_city,
            "erp_stock":detail["erp_stock"],"erp_eta":detail["erp_eta"],"local":local,
            "other_warehouses":other,"summary":summary}

def update_note(quote_id,note):
    with connection() as conn:
        conn.execute("UPDATE quotes SET employee_note=? WHERE id=?",(note.strip(),quote_id))
        event(conn,quote_id,"NOTE_UPDATED","Employee review note saved.")

def set_line_attention(quote_id,line_id,needs_attention):
    with connection() as conn:
        line=conn.execute("SELECT * FROM quote_lines WHERE id=? AND quote_id=?",(line_id,quote_id)).fetchone()
        if not line: raise ValueError("Quote line not found.")
        status="NEEDS_ATTENTION" if needs_attention else "PENDING"
        note="Employee flagged this line for attention" if needs_attention else "Attention flag cleared during review"
        conn.execute("UPDATE quote_lines SET verification_status=?,verification_note=? WHERE id=?",(status,note,line_id))
        event(conn,quote_id,"LINE_NEEDS_ATTENTION" if needs_attention else "LINE_ATTENTION_CLEARED",f"Line {line_id}: {note.lower()}.")
        return {"line_id":line_id,"needs_attention":bool(needs_attention)}

def select_candidate(quote_id,line_id,part_number):
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        source=conn.execute("SELECT * FROM source_requests WHERE id=?",(quote["source_request_id"],)).fetchone()
        customer=conn.execute("SELECT * FROM customers WHERE id=?",(source["customer_id"],)).fetchone()
        line=conn.execute("SELECT * FROM quote_lines WHERE id=? AND quote_id=?",(line_id,quote_id)).fetchone()
        source_line=conn.execute("SELECT * FROM source_lines WHERE id=?",(line["source_line_id"],)).fetchone()
        candidate=conn.execute("SELECT * FROM catalogue_parts WHERE part_number=? AND category=?",(part_number,category_for(source_line["description"]))).fetchone()
        if not candidate: raise ValueError("Candidate does not match the requested product category.")
        status, explanation, checks=_fitment(source,source_line,candidate)
        if status!="CHECKS_PASSED": raise ValueError("Candidate blocked: "+explanation)
        inventory=conn.execute("SELECT * FROM inventory WHERE part_number=?",(part_number,)).fetchone()
        if not inventory or not inventory["sku"]: raise ValueError("Candidate has no exact ERP SKU mapping.")
        line_status="READY" if inventory["stock"]>=source_line["quantity"] else "OUT_OF_STOCK"
        if quote["stage"] in ("QUOTES","PRICED") and inventory["stock"]>=source_line["quantity"]:
            price,rule=_price(conn,customer,inventory)
            original_price=adjusted_price=float(price)
            pricing_copy="Pricing: "+rule+"."
        elif quote["stage"] in ("QUOTES","PRICED"):
            original_price=adjusted_price=None
            pricing_copy="No price applied while this product is out of stock."
        else:
            raise ValueError("Candidates can only be changed while verifying or pricing a quote.")
        evidence=explanation+" "+", ".join(checks)+". "+candidate["evidence_source"]+". ERP exact reference match. "+pricing_copy
        conn.execute("""UPDATE quote_lines SET candidate_part_number=?,sku=?,fitment_status=?,evidence=?,stock=?,eta=?,cost=?,original_price=?,adjusted_price=?,override_reason='',line_status=?,included=1,verification_status='PENDING',verification_note='',verified_at=NULL,resolution_note='',resolved_at=NULL WHERE id=?""",
                     (part_number,inventory["sku"],status,evidence,inventory["stock"],inventory["eta"],inventory["cost"],original_price,adjusted_price,line_status,line_id))
        totals=recalculate_quote(conn,quote_id)
        event(conn,quote_id,"CANDIDATE_CHANGED",f"Line {line_id} changed to validated candidate {part_number}.")
        return totals

def finalise_quote(quote_id, selected_line_ids=None):
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if not quote or quote["stage"]!="PRICED": raise ValueError("Only priced drafts can be finalised.")
        eligible_rows=conn.execute("SELECT * FROM quote_lines WHERE quote_id=? AND included=1 AND line_status IN ('READY','PRICE_OVERRIDE_REVIEW') AND adjusted_price IS NOT NULL",(quote_id,)).fetchall()
        eligible={line["id"] for line in eligible_rows}
        selected=eligible if selected_line_ids is None else {int(value) for value in selected_line_ids}
        if not selected:
            raise ValueError("Select at least one priced part for final verification.")
        if selected-eligible:
            raise ValueError("One or more selected lines are not eligible for final approval.")
        removed_at=now_iso()
        for line in eligible_rows:
            if line["id"] not in selected:
                reason="Employee marked this line unavailable during final priced verification"
                conn.execute("""UPDATE quote_lines SET included=1,line_status='UNAVAILABLE',original_price=NULL,adjusted_price=NULL,
                                 verification_status='UNAVAILABLE',verification_note=?,resolution_note=?,resolved_at=? WHERE id=?""",
                             (reason,reason,removed_at,line["id"]))
        unavailable_rows=conn.execute("""SELECT * FROM quote_lines WHERE quote_id=? AND
          NOT (included=1 AND line_status IN ('READY','PRICE_OVERRIDE_REVIEW') AND adjusted_price IS NOT NULL)""",(quote_id,)).fetchall()
        for line in unavailable_rows:
            unavailable_status="UNAVAILABLE" if line["line_status"] in READY else line["line_status"]
            if not line["resolution_note"]:
                reason=f"Unavailable — {line['line_status'].replace('_',' ').title()}"
                conn.execute("UPDATE quote_lines SET included=1,line_status=?,verification_status='UNAVAILABLE',resolution_note=?,resolved_at=? WHERE id=?",
                             (unavailable_status,reason,removed_at,line["id"]))
            elif unavailable_status!=line["line_status"]:
                conn.execute("UPDATE quote_lines SET included=1,line_status=?,verification_status='UNAVAILABLE' WHERE id=?",
                             (unavailable_status,line["id"]))
        included=conn.execute("SELECT COUNT(*) FROM quote_lines WHERE quote_id=? AND included=1 AND line_status IN ('READY','PRICE_OVERRIDE_REVIEW') AND adjusted_price IS NOT NULL",(quote_id,)).fetchone()[0]
        if not included: raise ValueError("At least one eligible line must remain in the quotation.")
        recalculate_quote(conn,quote_id)
        conn.execute("UPDATE quotes SET stage='COMPLETED',owner_status='AWAITING_OWNER_APPROVAL',finalised_at=? WHERE id=?",(now_iso(),quote_id))
        unavailable_count=conn.execute("SELECT COUNT(*) FROM quote_lines WHERE quote_id=? AND adjusted_price IS NULL",(quote_id,)).fetchone()[0]
        event(conn,quote_id,"FINAL_VERIFICATION_APPROVED",f"Employee completed final verification for {included} priced line(s) and {unavailable_count} unavailable line(s); draft moved to owner approval.")

def return_to_priced(quote_id):
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if not quote or quote["owner_status"]!="AWAITING_OWNER_APPROVAL": raise ValueError("Only an awaiting-approval quote can be returned.")
        conn.execute("UPDATE quotes SET stage='PRICED',owner_status='RETURNED_FOR_EDITING',finalised_at=NULL WHERE id=?",(quote_id,))
        event(conn,quote_id,"RETURNED_FOR_EDITING","Owner returned the quotation to Priced for employee changes.")

def approve_and_send(quote_id,confirmed):
    if confirmed is not True: raise ValueError("Explicit owner confirmation is required.")
    with connection() as conn:
        quote=conn.execute("SELECT * FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if not quote or quote["stage"]!="COMPLETED" or quote["owner_status"]!="AWAITING_OWNER_APPROVAL": raise ValueError("Quote is not awaiting owner approval.")
        source=conn.execute("SELECT * FROM source_requests WHERE id=?",(quote["source_request_id"],)).fetchone()
        lines=conn.execute("""SELECT ql.*,sl.description,sl.quantity FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id
                              WHERE ql.quote_id=? ORDER BY ql.id""",(quote_id,)).fetchall()
        response_lines=[]
        for line in lines:
            if line["included"] and line["line_status"] in READY and line["adjusted_price"] is not None:
                response_lines.append({"description":line["description"],"part_number":line["candidate_part_number"],"sku":line["sku"],
                                       "quantity":line["quantity"],"price_ex_gst":line["adjusted_price"],"stock":line["stock"],"eta":line["eta"]})
        excluded=[{"description":line["description"],"quantity":line["quantity"],
                   "part_number":line["candidate_part_number"],"sku":line["sku"],
                   "eta":line["eta"],"status":line["line_status"],
                   "reason":line["resolution_note"] or line["evidence"]} for line in lines
                  if not (line["included"] and line["line_status"] in READY and line["adjusted_price"] is not None)]
        response={"quote_number":quote["quote_number"],"channel":source["source"],"status":"SENT","sent_at":now_iso(),
                  "lines":response_lines,"excluded":excluded,"employee_note":quote["employee_note"],"subtotal":quote["subtotal"],
                  "gst":quote["gst"],"delivery_fee":quote["delivery_fee"],"total":quote["total"],
                  "notice":"Approved response recorded against the connected source."}
        conn.execute("UPDATE quotes SET owner_status='SENT',approved_at=? WHERE id=?",(response["sent_at"],quote_id))
        conn.execute("UPDATE source_requests SET status='RESPONDED',response_json=? WHERE id=?",(json.dumps(response),source["id"]))
        event(conn,quote_id,"OWNER_APPROVED",f"Owner approved {quote['quote_number']} after explicit confirmation.")
        destination="PartsCheck request" if source["source"]=="PartsCheck" else "email outbox"
        event(conn,quote_id,"RESPONSE_RECORDED",f"Approved response recorded against the linked {destination}.")
        return response

def update_settings(payload):
    fields={"default_markup":(0,200),"minimum_margin":(0,95),"gst_rate":(0,100),"delivery_fee":(0,1000)}
    values={}
    for key,(low,high) in fields.items():
        value=float(payload[key])
        if not low<=value<=high: raise ValueError(f"{key} must be between {low} and {high}.")
        values[key]=value
    with connection() as conn:
        conn.execute("UPDATE company_settings SET default_markup=?,minimum_margin=?,gst_rate=?,delivery_fee=? WHERE id=1",
                     (values["default_markup"],values["minimum_margin"],values["gst_rate"],values["delivery_fee"]))
        conn.execute("INSERT INTO events(quote_id,event_type,message,created_at) VALUES(NULL,'PRICING_SETTINGS_UPDATED',?,?)",
                     ("Company pricing settings updated by owner.",now_iso()))
    return values


def create_manual_quote(payload):
    source=(payload.get("source") or "Phone").strip().title()
    if source not in ("Phone","Message"):
        raise ValueError("Manual quote source must be Phone or Message.")
    repairer=(payload.get("repairer") or "").strip()
    make=(payload.get("vehicle_make") or "").strip() or None
    model=(payload.get("vehicle_model") or "").strip() or None
    try:
        year=int(payload.get("vehicle_year")) if payload.get("vehicle_year") else None
    except (TypeError,ValueError):
        raise ValueError("Enter a valid vehicle year.")
    if year is not None and not 1950<=year<=datetime.now().year+2:
        raise ValueError("Enter a valid vehicle year.")
    vehicle=resolve_vehicle_details({"vehicle_make":make,"vehicle_model":model,"vehicle_year":year,
        "vin":(payload.get("vin") or "").strip().upper() or None,
        "registration":(payload.get("registration") or "").strip().upper() or None,
        "registration_state":normalise_state(payload.get("registration_state")),
        "engine":(payload.get("engine") or "").strip() or None,
        "transmission":(payload.get("transmission") or "").strip().lower() or None})
    if not repairer:
        raise ValueError("Customer or repairer name is required.")
    if not vehicle.get("vin") and not vehicle.get("registration"):
        raise ValueError("Enter either a VIN or a registration number with its state.")
    if not vehicle.get("vin") and not vehicle.get("registration_state"):
        raise ValueError("Select the registration state, or enter the VIN instead.")
    clean_parts=[]
    for item in payload.get("parts") or []:
        description=(item.get("description") or "").strip()
        if not description:
            continue
        try:
            quantity=int(item.get("quantity") or 1)
        except (TypeError,ValueError):
            raise ValueError(f"Enter a valid quantity for {description}.")
        if not 1<=quantity<=99:
            raise ValueError("Part quantities must be between 1 and 99.")
        recognition=recognise_part(description,(item.get("position") or "").strip().lower() or None)
        position=recognition["position"]
        clean_parts.append({"description":description,"quantity":quantity,"position":position})
    if not clean_parts:
        raise ValueError("Add at least one requested part.")
    created=datetime.now(timezone.utc)
    external_id=("PH" if source=="Phone" else "MSG")+"-"+uuid.uuid4().hex[:8].upper()
    with connection() as conn:
        conn.execute("""INSERT OR IGNORE INTO customers(id,name,account,location,pricing_category,markup,discount,minimum_margin,delivery_fee)
                        VALUES('MAN','Manual Enquiries','MANUAL','Phone and message intake','Manual Trade',25,10,15,0)""")
        cursor=conn.execute("""INSERT INTO source_requests(source,external_id,customer_id,repairer,vehicle_make,vehicle_model,vehicle_year,vin,registration,registration_state,engine,transmission,received_at,required_by,request_text,status)
          VALUES(?,?,'MAN',?,?,?,?,?,?,?,?,?,?,?,?,'NEW')""",
          (source,external_id,repairer,vehicle.get("vehicle_make"),vehicle.get("vehicle_model"),vehicle.get("vehicle_year"),vehicle.get("vin"),
           vehicle.get("registration"),vehicle.get("registration_state"),vehicle.get("engine"),vehicle.get("transmission"),created.isoformat(),
           (created+timedelta(hours=24)).isoformat(),(payload.get("note") or "Manual quote request").strip()+f"\nVehicle data source: {vehicle.get('vehicle_lookup_source') or 'supplied directly'}"))
        for part in clean_parts:
            conn.execute("INSERT INTO source_lines(source_request_id,description,quantity,position,requested_ref) VALUES(?,?,?,?,NULL)",
                         (cursor.lastrowid,part["description"],part["quantity"],part["position"]))
        source_row=conn.execute("SELECT * FROM source_requests WHERE id=?",(cursor.lastrowid,)).fetchone()
        quote_id,quote_number,_=_create_quote(conn,source_row)
        event(conn,quote_id,"MANUAL_QUOTE_CREATED",f"{source} enquiry entered manually and filtered before pricing.")
    detail=quote_detail(quote_id)
    return {"quote_id":quote_id,"quote_number":quote_number,"detail":detail}

def quote_detail(quote_id):
    quote=row("""SELECT q.*,s.source,s.external_id,s.repairer,s.vehicle_make,s.vehicle_model,s.vehicle_year,s.vin,s.registration,s.registration_state,s.engine,s.transmission,s.received_at,s.required_by,s.request_text,s.status source_status,
                 c.name customer_name,c.account,c.location,c.pricing_category,c.minimum_margin,c.discount rebate_percent
                 FROM quotes q JOIN source_requests s ON s.id=q.source_request_id JOIN customers c ON c.id=s.customer_id WHERE q.id=?""",(quote_id,))
    if not quote: return None
    quote["lines"]=rows("""SELECT ql.*,sl.description requested_description,sl.quantity,sl.position,sl.requested_ref,cp.description candidate_description,cp.restriction_note,cp.part_type,
                                    i.cost latest_cost,i.base_price list_price
                             FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id
                             LEFT JOIN catalogue_parts cp ON cp.part_number=ql.candidate_part_number
                             LEFT JOIN inventory i ON i.part_number=ql.candidate_part_number WHERE ql.quote_id=? ORDER BY ql.id""",(quote_id,))
    quote["events"]=rows("SELECT * FROM events WHERE quote_id=? ORDER BY id DESC",(quote_id,))
    for line in quote["lines"]:
        line["quoted"]=bool(line["included"] and line["line_status"] in READY and line["adjusted_price"] is not None)
        recognition=recognise_part(line["requested_description"],line.get("position"))
        line["normalised_description"]=recognition["canonical"]
        line["recognition_confidence"]=recognition["confidence"]
        line["recognition_percent"]=recognition["confidence_percent"]
        line["recognition_label"]=recognition["confidence_label"]
        line["recognition_review_required"]=recognition["review_required"]
        line["recognition_reason"]=recognition["reason"]
        line["matched_alias"]=recognition["matched_alias"]
        warehouse_rows=rows("""SELECT city,state,stock,inbound_quantity,eta,transfer_eta FROM warehouse_stock
                                WHERE part_number=? ORDER BY city""",(line["candidate_part_number"],)) if line["candidate_part_number"] else []
        available_states=[]
        for warehouse in warehouse_rows:
            if int(warehouse["stock"] or 0)>=int(line["quantity"]):
                available_states.append(warehouse["state"])
        local_city=warehouse_city(quote["location"])
        local=next((item for item in warehouse_rows if item["city"]==local_city),None)
        availability=("Available in "+", ".join(dict.fromkeys(available_states))) if available_states else "No branch stock"
        eta=(local["eta"] if local else line.get("eta")) or "ETA to be confirmed"
        line["availability_states"]=available_states
        line["availability_note"]=availability
        line["commercial_notes"]=" · ".join(filter(None,[line.get("part_type") or "Aftermarket",availability,eta]))
        line["alternatives"]=rows("""SELECT part_number,description,transmission,position,restriction_note FROM catalogue_parts
          WHERE category=? AND make=? AND model=? AND year_from<=? AND year_to>=? ORDER BY part_number""",
          (category_for(line["requested_description"]),quote["vehicle_make"],quote["vehicle_model"],quote["vehicle_year"],quote["vehicle_year"]))
    return quote

def dashboard_payload():
    quotes=rows("""SELECT q.*,s.source,s.external_id,s.repairer,s.vehicle_make,s.vehicle_model,s.vehicle_year,s.vin,s.registration,s.registration_state,s.required_by,s.received_at,
                  c.name customer_name,(SELECT COUNT(*) FROM quote_lines WHERE quote_id=q.id) part_count,
                  (SELECT COUNT(*) FROM quote_lines WHERE quote_id=q.id AND included=1 AND line_status IN ('READY','PRICE_OVERRIDE_REVIEW') AND adjusted_price IS NOT NULL) priced_count,
                  (SELECT COUNT(*) FROM quote_lines WHERE quote_id=q.id AND included=1 AND (line_status NOT IN ('READY','PRICE_OVERRIDE_REVIEW') OR verification_status='NEEDS_ATTENTION')) unresolved_count,
                  (SELECT COUNT(*) FROM quote_lines WHERE quote_id=q.id AND NOT (included=1 AND line_status IN ('READY','PRICE_OVERRIDE_REVIEW') AND adjusted_price IS NOT NULL)) not_supplied_count
                  FROM quotes q JOIN source_requests s ON s.id=q.source_request_id JOIN customers c ON c.id=s.customer_id ORDER BY s.required_by""")
    return {"quotes":quotes,"counts":{"quotes":sum(q["stage"]=="QUOTES" for q in quotes),"priced":sum(q["stage"]=="PRICED" for q in quotes),"completed":sum(q["stage"]=="COMPLETED" for q in quotes)},
            "settings":row("SELECT * FROM company_settings WHERE id=1"),"dictionary":dictionary_stats(),
            "events":rows("SELECT * FROM events ORDER BY id DESC LIMIT 30")}

def inventory_payload():
    items=rows("""SELECT cp.part_number,cp.description,cp.category,cp.make,cp.model,cp.year_from,cp.year_to,
                         cp.transmission,cp.position,cp.restriction_note,i.sku,i.stock,i.cost,i.base_price,i.eta
                  FROM catalogue_parts cp LEFT JOIN inventory i ON i.part_number=cp.part_number
                  ORDER BY cp.make,cp.model,cp.category,cp.part_number""")
    return {"items":items,"counts":{"parts":len(items),"in_stock":sum((item["stock"] or 0)>0 for item in items),
                                    "out_of_stock":sum((item["stock"] or 0)<=0 for item in items),
                                    "unmapped":sum(not item["sku"] for item in items)}}

def supply_payload():
    inventory=rows("""SELECT cp.part_number,cp.description,cp.category,cp.make,cp.model,i.sku,i.stock,i.eta,
      (SELECT COALESCE(SUM(sl.quantity),0) FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id
       WHERE ql.candidate_part_number=cp.part_number AND ql.line_status='OUT_OF_STOCK') demand,
      (SELECT COUNT(DISTINCT ql.quote_id) FROM quote_lines ql
       WHERE ql.candidate_part_number=cp.part_number AND ql.line_status='OUT_OF_STOCK') affected_quotes,
      (SELECT GROUP_CONCAT(DISTINCT q.quote_number) FROM quote_lines ql JOIN quotes q ON q.id=ql.quote_id
       WHERE ql.candidate_part_number=cp.part_number AND ql.line_status='OUT_OF_STOCK') quote_numbers
      FROM catalogue_parts cp JOIN inventory i ON i.part_number=cp.part_number ORDER BY i.stock,cp.part_number""")
    shortages=[]
    for item in inventory:
        stock=int(item["stock"] or 0); demand=int(item["demand"] or 0)
        if stock<=0 or demand>stock:
            item["shortage"]=max(0,demand-stock)
            item["recommended_restock"]=max(5,item["shortage"])
            shortages.append(item)
    unavailable=rows("""SELECT ql.id line_id,q.id quote_id,q.quote_number,q.stage,s.repairer,s.external_id,
      sl.description requested_description,sl.quantity,ql.candidate_part_number,ql.sku,ql.line_status,
      ql.resolution_note,ql.resolved_at,COALESCE(i.stock,0) current_stock,i.eta
      FROM quote_lines ql JOIN quotes q ON q.id=ql.quote_id JOIN source_lines sl ON sl.id=ql.source_line_id
      JOIN source_requests s ON s.id=q.source_request_id LEFT JOIN inventory i ON i.part_number=ql.candidate_part_number
      WHERE ql.resolution_note!=''
        AND NOT (ql.included=1 AND ql.line_status IN ('READY','PRICE_OVERRIDE_REVIEW') AND ql.adjusted_price IS NOT NULL)
      ORDER BY ql.resolved_at DESC""")
    return {"shortages":shortages,"unavailable":unavailable,
            "restock_history":rows("SELECT * FROM restock_events ORDER BY id DESC LIMIT 20"),
            "counts":{"shortages":len(shortages),"out_of_stock":sum((x["stock"] or 0)<=0 for x in shortages),
                      "demand_units":sum(int(x["demand"] or 0) for x in shortages),"not_supplied":len(unavailable)}}

def restock_part(part_number,quantity,note):
    try: quantity=int(quantity)
    except (TypeError,ValueError): raise ValueError("Restock quantity must be a whole number.")
    note=(note or "").strip()
    if quantity<=0: raise ValueError("Restock quantity must be greater than zero.")
    if not note: raise ValueError("Enter a restock reference or reason for the audit history.")
    with connection() as conn:
        inventory=conn.execute("SELECT * FROM inventory WHERE part_number=?",(part_number,)).fetchone()
        if not inventory: raise ValueError("Inventory part not found.")
        previous=int(inventory["stock"]); new_stock=previous+quantity
        conn.execute("UPDATE inventory SET stock=?,eta='Ready for dispatch' WHERE part_number=?",(new_stock,part_number))
        conn.execute("""UPDATE warehouse_stock SET stock=?,eta='Ready for dispatch',inbound_quantity=0
                        WHERE part_number=? AND city='Melbourne'""",(new_stock,part_number))
        affected=conn.execute("""SELECT ql.*,sl.quantity FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id
                                 WHERE ql.candidate_part_number=? AND ql.line_status='OUT_OF_STOCK'""",(part_number,)).fetchall()
        reopened=[]
        quote_ids=set()
        for line in affected:
            if line["included"] and line["fitment_status"]=="CHECKS_PASSED" and line["sku"] and new_stock>=line["quantity"]:
                conn.execute("UPDATE quote_lines SET stock=?,eta='Ready for dispatch',line_status='READY',evidence=evidence||? WHERE id=?",
                             (new_stock,f" Inventory replenished to {new_stock} units; restock reference: {note}.",line["id"]))
                reopened.append(line["id"]); quote_ids.add(line["quote_id"])
            else:
                conn.execute("UPDATE quote_lines SET stock=?,eta='Ready for dispatch' WHERE id=?",(new_stock,line["id"]))
        for quote_id in quote_ids:
            recalculate_quote(conn,quote_id)
            event(conn,quote_id,"STOCK_REPLENISHED",f"{part_number} replenished to {new_stock}; eligible out-of-stock line returned to ready review.")
        conn.execute("INSERT INTO restock_events(part_number,quantity,previous_stock,new_stock,note,created_at) VALUES(?,?,?,?,?,?)",
                     (part_number,quantity,previous,new_stock,note,now_iso()))
        event(conn,None,"INVENTORY_RESTOCKED",f"{part_number} increased from {previous} to {new_stock}; reference: {note}.")
        return {"part_number":part_number,"previous_stock":previous,"new_stock":new_stock,"reopened_lines":reopened}

def simulator_payload():
    requests=rows("""SELECT s.*,c.name customer_name,(SELECT COUNT(*) FROM source_lines WHERE source_request_id=s.id) part_count
                     FROM source_requests s JOIN customers c ON c.id=s.customer_id WHERE s.source='PartsCheck' ORDER BY s.required_by""")
    return {"requests":requests,"counts":{"new":sum(r["status"]=="NEW" for r in requests),"progress":sum(r["status"]=="IMPORTED" for r in requests),
                                            "responded":sum(r["status"]=="RESPONDED" for r in requests),"orders":0}}

def simulator_detail(request_id):
    request=row("""SELECT s.*,c.name customer_name,c.account,c.location FROM source_requests s JOIN customers c ON c.id=s.customer_id WHERE s.id=? AND s.source='PartsCheck'""",(request_id,))
    if not request: return None
    request["lines"]=rows("SELECT * FROM source_lines WHERE source_request_id=? ORDER BY id",(request_id,))
    request["response"]=json.loads(request["response_json"]) if request["response_json"] else None
    return request
