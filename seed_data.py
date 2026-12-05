"""Fictional Australian demo data. No record represents a real person or vehicle."""
from datetime import datetime, timedelta, timezone
import json
from database import connection, initialise

CUSTOMERS = [
    ("SYD", "Sydney Smash Repairs", "SSR-1042", "Alexandria NSW", "Standard Trade", 25, 12, 15, 0),
    ("MET", "Metro Collision Centre", "MCC-2088", "Richmond VIC", "Premium Trade", 18, 20, 15, 0),
    ("WST", "Western Auto Repairs", "WAR-3140", "Sunshine VIC", "Partner Trade", 30, 15, 18, 12),
    ("CTY", "City Fleet Services", "CFS-4015", "Port Melbourne VIC", "Fleet Contract", 22, 10, 12, 0),
]

PART_SPECS = [
    ("RAD-AUTO-001", "Corolla automatic radiator", "radiator", "Toyota", "Corolla", 2017, 2019, "automatic", None, "Automatic/CVT variants only", 120, 200, 12),
    ("RAD-MAN-001", "Corolla manual radiator", "radiator", "Toyota", "Corolla", 2017, 2019, "manual", None, "Manual variants only", 108, 184, 8),
    ("RAD-HYB-001", "Corolla hybrid radiator", "radiator", "Toyota", "Corolla", 2018, 2021, "hybrid", None, "Hybrid powertrain only", 146, 239, 3),
    ("HL-COR-L-01", "Corolla left headlamp assembly", "headlight", "Toyota", "Corolla", 2017, 2019, None, "left", "Left side; halogen specification", 92, 162, 6),
    ("HL-COR-R-01", "Corolla right headlamp assembly", "headlight", "Toyota", "Corolla", 2017, 2019, None, "right", "Right side; halogen specification", 92, 162, 5),
    ("FAN-COR-001", "Corolla cooling fan assembly", "cooling fan", "Toyota", "Corolla", 2017, 2019, "automatic", None, "1.8L automatic specification", 68, 119, 9),
    ("COND-COR-01", "Corolla air-conditioning condenser", "condenser", "Toyota", "Corolla", 2017, 2019, None, None, "Standard condenser; verify fittings", 101, 177, 0),
    ("MIR-COR-L01", "Corolla left power mirror", "mirror", "Toyota", "Corolla", 2017, 2019, None, "left", "Power fold excluded", 74, 129, 4),
    ("MIR-COR-R01", "Corolla right power mirror", "mirror", "Toyota", "Corolla", 2017, 2019, None, "right", "Power fold excluded", 74, 129, 4),
    ("RAD-MAZ-001", "Mazda 3 automatic radiator", "radiator", "Mazda", "3", 2018, 2020, "automatic", None, "2.0L automatic variants", 131, 218, 7),
    ("RAD-MAZ-M01", "Mazda 3 manual radiator", "radiator", "Mazda", "3", 2018, 2020, "manual", None, "Manual variants only", 126, 210, 2),
    ("HL-MAZ-L01", "Mazda 3 left headlamp", "headlight", "Mazda", "3", 2018, 2020, None, "left", "LED signature excluded", 118, 199, 3),
    ("HL-MAZ-R01", "Mazda 3 right headlamp", "headlight", "Mazda", "3", 2018, 2020, None, "right", "LED signature excluded", 118, 199, 3),
    ("FAN-MAZ-001", "Mazda 3 cooling fan", "cooling fan", "Mazda", "3", 2018, 2020, None, None, "2.0L petrol", 79, 139, 11),
    ("COND-MAZ-01", "Mazda 3 condenser", "condenser", "Mazda", "3", 2018, 2020, None, None, "Verify receiver drier", 112, 188, 6),
    ("RAD-HIL-A01", "Hilux 2.8 automatic radiator", "radiator", "Toyota", "Hilux", 2019, 2021, "automatic", None, "2.8L diesel automatic", 164, 273, 5),
    ("RAD-HIL-M01", "Hilux 2.8 manual radiator", "radiator", "Toyota", "Hilux", 2019, 2021, "manual", None, "2.8L diesel manual", 158, 265, 4),
    ("HL-HIL-L01", "Hilux SR5 left headlamp", "headlight", "Toyota", "Hilux", 2019, 2021, None, "left", "SR5 halogen; LED excluded", 141, 239, 2),
    ("HL-HIL-R01", "Hilux SR5 right headlamp", "headlight", "Toyota", "Hilux", 2019, 2021, None, "right", "SR5 halogen; LED excluded", 141, 239, 2),
    ("FAN-HIL-001", "Hilux condenser fan", "cooling fan", "Toyota", "Hilux", 2019, 2021, None, None, "2.8L diesel", 97, 169, 0),
    ("RAD-RAV-001", "RAV4 petrol radiator", "radiator", "Toyota", "RAV4", 2019, 2021, "automatic", None, "2.0L petrol only", 153, 259, 4),
    ("RAD-RAV-H01", "RAV4 hybrid radiator", "radiator", "Toyota", "RAV4", 2019, 2021, "hybrid", None, "Hybrid only", 181, 298, 2),
    ("HL-RAV-L01", "RAV4 left headlamp", "headlight", "Toyota", "RAV4", 2019, 2021, None, "left", "GX halogen specification", 152, 258, 3),
    ("FAN-RAV-001", "RAV4 cooling fan", "cooling fan", "Toyota", "RAV4", 2019, 2021, "automatic", None, "2.0L petrol", 89, 154, 5),
    ("COND-RAV-01", "RAV4 condenser", "condenser", "Toyota", "RAV4", 2019, 2021, None, None, "Petrol and hybrid fittings differ", 137, 229, 1),
    ("RAD-I30-001", "i30 automatic radiator", "radiator", "Hyundai", "i30", 2018, 2020, "automatic", None, "2.0L automatic", 116, 194, 7),
    ("HL-I30-L01", "i30 left headlamp", "headlight", "Hyundai", "i30", 2018, 2020, None, "left", "Active trim halogen", 109, 185, 5),
]

REQUESTS = [
    ("PartsCheck", "PC-48021", "SYD", "Harbour Panel Works", "Toyota", "Corolla", 2018, "ERASR18COR0000001", "ABC123", "1.8L petrol", "automatic", -7, 12, "RAD, LH H/L, RAD FAN, A/C COND and ENG required. A/M acceptable.", [("RAD",1,None,None),("LH H/L",1,"left",None),("RAD FAN",1,None,None),("A/C COND",1,None,None),("ENG",1,None,None)]),
    ("PartsCheck", "PC-48022", "MET", "Northside Collision", "Toyota", "Corolla", 2018, "ERASR18COR0000002", "VIC218", "1.8L petrol", "automatic", -6, 18, "Please quote nominated radiator reference.", [("radiator",1,None,"RAD-MAN-001")]),
    ("PartsCheck", "PC-48023", "WST", "Westgate Bodyworks", "Mazda", "3", 2019, "ERASR19MZD0000003", "MZD319", "2.0L petrol", "automatic", -5, 28, "Front cooling pack parts required.", [("radiator",1,None,None),("cooling fan",1,None,None),("condenser",1,None,None)]),
    ("PartsCheck", "PC-48024", "CTY", "Fleet Repair Network", "Toyota", "Hilux", 2020, "ERASR20HLX0000004", "HIL420", "2.8L diesel", "automatic", -18, -3, "Quote radiator and cooling fan urgently.", [("radiator",1,None,None),("cooling fan",1,None,None)]),
    ("PartsCheck", "PC-48025", "MET", "Melbourne Prestige Panels", "Toyota", "RAV4", 2020, "ERASR20RAV0000005", "RAV520", "2.0L petrol", "automatic", -4, 35, "Left headlamp and radiator.", [("left headlight",1,"left",None),("radiator",1,None,None)]),
    ("PartsCheck", "PC-48026", "SYD", "Central Motor Repairs", "Hyundai", "i30", 2019, "ERASR19HYD0000006", "I3O619", "2.0L petrol", "automatic", -3, 42, "Radiator replacement required.", [("radiator",1,None,None)]),
    ("PartsCheck", "PC-48027", "WST", "Sunshine Accident Repair", "Toyota", "Corolla", 2018, "ERASR18COR0000007", "COR718", "1.8L petrol", None, -2, 55, "Cooling fan and radiator; transmission not confirmed.", [("cooling fan",1,None,None),("radiator",1,None,None)]),
    ("PartsCheck", "PC-48028", "CTY", "Docklands Fleet Repair", "Mazda", "3", 2019, "ERASR19MZD0000008", "MZD819", "2.0L petrol", "automatic", -1, 65, "Right headlight required.", [("right headlight",2,"right",None)]),
    ("Email", "EM-9301", "MET", "Richmond Auto Care", "Toyota", "Corolla", 2018, None, "EMA301", "1.8L petrol", "automatic", -13, 22, "Hi, can I get prices for a radiator and condenser for a 2018 Corolla automatic? Please advise availability.", [("radiator",1,None,None),("condenser",1,None,None)]),
    ("Email", "EM-9302", "SYD", "Cityline Smash", "Mazda", "3", 2019, None, "EMA302", None, None, -10, 38, "Need a left headlight for a 2019 Mazda 3. Transmission unknown.", [("left headlight",1,"left",None)]),
    ("Email", "EM-9303", "WST", "Western Trade Workshop", "Toyota", "Hilux", 2020, None, "EMA303", "2.8L diesel", "manual", -9, 48, "Please price radiator for 2020 Hilux manual plus front bumper.", [("radiator",1,None,None),("front bumper",1,"front",None)]),
    ("Email", "EM-9304", "CTY", "Southbank Fleet", "Toyota", "RAV4", 2020, None, "EMA304", "2.5L hybrid", "hybrid", -8, 72, "Pricing and availability for hybrid radiator and condenser.", [("radiator",1,None,None),("condenser",1,None,None)]),
]


def _warehouse_rows(part_number, stock, index):
    """Create fictional branch availability for the client demonstration."""
    if part_number == "FAN-HIL-001":
        return [
            ("Melbourne", "VIC", 0, 6, "Inbound in 3 business days", "Local pickup"),
            ("Sydney", "NSW", 4, 0, "Ready for dispatch", "1–2 business days"),
            ("Brisbane", "QLD", 1, 0, "Ready for dispatch", "2–3 business days"),
        ]
    if part_number == "COND-COR-01":
        return [
            ("Melbourne", "VIC", 0, 4, "Inbound in 5 business days", "Local pickup"),
            ("Sydney", "NSW", 2, 0, "Ready for dispatch", "1–2 business days"),
            ("Brisbane", "QLD", 0, 0, "No inbound order", "2–3 business days"),
        ]
    inbound = 4 if stock == 0 else 0
    local_eta = "Inbound in 4 business days" if stock == 0 else "Ready for dispatch"
    return [
        ("Melbourne", "VIC", stock, inbound, local_eta, "Local pickup"),
        ("Sydney", "NSW", (index * 2) % 6, 0, "Ready for dispatch", "1–2 business days"),
        ("Brisbane", "QLD", (index + 1) % 4, 0, "Ready for dispatch", "2–3 business days"),
    ]


def ensure_warehouse_stock():
    """Backfill warehouse rows when an existing demo database is upgraded."""
    initialise()
    with connection() as conn:
        if conn.execute("SELECT COUNT(*) FROM warehouse_stock").fetchone()[0]:
            return
        inventory = conn.execute("SELECT part_number,stock FROM inventory ORDER BY id").fetchall()
        for index, item in enumerate(inventory, start=1):
            for city, state, stock, inbound, eta, transfer_eta in _warehouse_rows(item["part_number"], item["stock"], index):
                conn.execute("""INSERT INTO warehouse_stock(part_number,city,state,stock,inbound_quantity,eta,transfer_eta)
                                VALUES(?,?,?,?,?,?,?)""",
                             (item["part_number"], city, state, stock, inbound, eta, transfer_eta))

def reset_demo_data(now=None):
    initialise()
    now = now or datetime.now(timezone.utc)
    with connection() as conn:
        for table in ["restock_events","voice_calls","email_messages","events","quote_lines","quotes","source_lines","source_requests","contract_prices","warehouse_stock","inventory","catalogue_parts","customers","company_settings"]:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence")
        conn.execute("INSERT INTO company_settings VALUES(1,?,?,?,?,?)", ("Erasr Parts",25,15,10,0))
        conn.executemany("INSERT INTO customers VALUES(?,?,?,?,?,?,?,?,?)", CUSTOMERS)
        for index, spec in enumerate(PART_SPECS, start=1):
            pn, desc, cat, make, model, yf, yt, trans, pos, note, cost, base, stock = spec
            part_type = "Genuine" if pn in {"HL-COR-L-01","HL-MAZ-R01","RAD-HIL-A01","HL-RAV-L01","RAD-I30-001"} else "Aftermarket"
            conn.execute("""INSERT INTO catalogue_parts(part_number,description,category,make,model,year_from,year_to,transmission,position,restriction_note,evidence_source,part_type)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (pn,desc,cat,make,model,yf,yt,trans,pos,note,"Connected Catalogue · verified 2026.1",part_type))
            sku = None if pn == "COND-RAV-01" else f"ERP-{pn}"
            eta = "5 business days" if stock == 0 else "Ready for dispatch"
            conn.execute("INSERT INTO inventory(part_number,sku,stock,cost,base_price,eta) VALUES(?,?,?,?,?,?)", (pn,sku,stock,cost,base,eta))
            for city, state, branch_stock, inbound, branch_eta, transfer_eta in _warehouse_rows(pn, stock, index):
                conn.execute("""INSERT INTO warehouse_stock(part_number,city,state,stock,inbound_quantity,eta,transfer_eta)
                                VALUES(?,?,?,?,?,?,?)""",
                             (pn,city,state,branch_stock,inbound,branch_eta,transfer_eta))
        conn.execute("INSERT INTO contract_prices VALUES(?,?,?)", ("CTY","ERP-RAD-HIL-A01",202.00))
        conn.execute("INSERT INTO contract_prices VALUES(?,?,?)", ("MET","ERP-RAD-AUTO-001",142.00))
        for source, external, customer, repairer, make, model, year, vin, reg, engine, trans, received_delta, due_delta, text, lines in REQUESTS:
            received=(now+timedelta(minutes=received_delta)).isoformat()
            required=(now+timedelta(minutes=due_delta)).isoformat()
            registration_state={"SYD":"NSW","MET":"VIC","WST":"VIC","CTY":"VIC"}.get(customer,"VIC")
            cursor=conn.execute("""INSERT INTO source_requests(source,external_id,customer_id,repairer,vehicle_make,vehicle_model,vehicle_year,vin,registration,registration_state,engine,transmission,received_at,required_by,request_text,status)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'NEW')""",(source,external,customer,repairer,make,model,year,vin,reg,registration_state,engine,trans,received,required,text))
            for description, qty, position, ref in lines:
                conn.execute("INSERT INTO source_lines(source_request_id,description,quantity,position,requested_ref) VALUES(?,?,?,?,?)",(cursor.lastrowid,description,qty,position,ref))
        conn.execute("INSERT INTO events(quote_id,event_type,message,created_at) VALUES(NULL,'WORKSPACE_RESET',?,?)",("Workspace restored: 8 PartsCheck and 4 Email requests available.",now.isoformat()))
