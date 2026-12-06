import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


TEST_DIR = tempfile.TemporaryDirectory()
os.environ["ERASR_FLASK_DB"] = str(Path(TEST_DIR.name) / "erasr_test.sqlite3")
os.environ["GMAIL_ADDRESS"] = ""
os.environ["GMAIL_APP_PASSWORD"] = ""
os.environ["GEMINI_API_KEY"] = ""

from app import create_app  # noqa: E402
from database import connection, row, rows  # noqa: E402
import email_agent  # noqa: E402
import services  # noqa: E402
from email_agent import ingest_email  # noqa: E402
from seed_data import reset_demo_data  # noqa: E402


class ErasrWorkflowTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        TEST_DIR.cleanup()

    def setUp(self):
        reset_demo_data()
        self.client = create_app({"TESTING": True}).test_client()

    def post(self, url, data=None):
        response = self.client.post(url, json=data or {})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()["data"]

    def fetch_and_process(self):
        fetched = self.post("/api/fetch")
        processed = self.post("/api/process")
        self.verify_all_ready_quotes()
        return fetched, processed

    def verify_all_ready_quotes(self):
        for quote in rows("SELECT * FROM quotes WHERE stage='QUOTES' ORDER BY id"):
            line_ids = [line["id"] for line in rows(
                "SELECT * FROM quote_lines WHERE quote_id=? AND included=1 AND line_status='READY' ORDER BY id",
                (quote["id"],),
            )]
            if line_ids:
                self.post(f"/api/quotes/{quote['id']}/verify", {"selected_line_ids": line_ids})

    def quote_for_external_id(self, external_id):
        return row("""SELECT q.* FROM quotes q JOIN source_requests s
                      ON s.id=q.source_request_id WHERE s.external_id=?""", (external_id,))

    def test_pages_and_health_launch(self):
        erasr_page = self.client.get("/").data
        self.assertIn(b"Quotation Intelligence", erasr_page)
        self.assertIn(b'id="theme-button"', erasr_page)
        self.assertIn(b'id="voice-agent-button"', erasr_page)
        self.assertIn(b'id="create-quote-button"', erasr_page)
        self.assertIn(b'id="manual-quote-form"', erasr_page)
        self.assertIn(b'id="available-form"', erasr_page)
        self.assertIn(b'id="unavailable-form"', erasr_page)
        self.assertIn(b'id="warehouse-modal"', erasr_page)
        self.assertNotIn(b'id="unavailable-parts-drawer"', erasr_page)
        self.assertIn(b'DUE WITHIN 30 MIN', erasr_page)
        self.assertIn(b'TOTAL VALUE QUOTED', erasr_page)
        self.assertNotIn(b'CUSTOMER RULE', erasr_page)
        self.assertIn(b'href="/inventory"', erasr_page)
        self.assertIn(b"Supplier Portal", self.client.get("/partscheck-demo").data)
        self.assertIn(b"Inventory browser", self.client.get("/inventory").data)
        self.assertIn(b"Supply & Restock", self.client.get("/supply").data)
        self.assertEqual(self.client.get("/api/health").get_json()["mode"], "PROTOTYPE")

    def test_inventory_and_quote_exports(self):
        inventory = self.client.get("/api/inventory").get_json()["data"]
        self.assertGreaterEqual(inventory["counts"]["parts"], 20)
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        printable = self.client.get(f"/quotes/{quote['id']}/print")
        self.assertEqual(printable.status_code, 200)
        self.assertIn(b"Print / Save as PDF", printable.data)
        export = self.client.get(f"/api/quotes/{quote['id']}/csv")
        self.assertEqual(export.status_code, 200)
        self.assertIn(b"Requested part", export.data)

    def test_seed_has_required_fictional_data(self):
        self.assertEqual(row("SELECT COUNT(*) count FROM source_requests")["count"], 12)
        self.assertEqual(row("SELECT COUNT(*) count FROM source_requests WHERE source='PartsCheck'")["count"], 8)
        self.assertEqual(row("SELECT COUNT(*) count FROM source_requests WHERE source='Email'")["count"], 4)
        self.assertGreaterEqual(row("SELECT COUNT(*) count FROM catalogue_parts")["count"], 20)
        self.assertGreaterEqual(row("SELECT COUNT(*) count FROM warehouse_stock")["count"], 60)
        seeded_vins = rows("SELECT vin FROM source_requests WHERE vin IS NOT NULL")
        self.assertTrue(seeded_vins)
        self.assertTrue(all(len(item["vin"]) == 17 and "DEMO" not in item["vin"] for item in seeded_vins))

    def test_fetch_imports_12_and_is_idempotent(self):
        first = self.post("/api/fetch")
        second = self.post("/api/fetch")
        self.assertEqual(first["imported"], 12)
        self.assertEqual(second["imported"], 0)
        self.assertEqual(row("SELECT COUNT(*) count FROM quotes")["count"], 12)

    def test_fetch_filters_before_pricing_and_requires_initial_verification(self):
        self.post("/api/fetch")
        quote = self.quote_for_external_id("PC-48021")
        self.assertEqual(quote["stage"], "QUOTES")
        self.assertEqual(quote["processing_status"], "AWAITING_VERIFICATION")
        lines = rows("SELECT * FROM quote_lines WHERE quote_id=? ORDER BY id", (quote["id"],))
        self.assertTrue(any(line["line_status"] == "READY" for line in lines))
        ready = [line for line in lines if line["line_status"] == "READY"]
        self.assertTrue(all(line["adjusted_price"] is not None for line in ready))
        self.assertGreater(quote["total"], 0)

    def test_five_item_demo_separates_not_sold_from_out_of_stock(self):
        self.post("/api/fetch")
        quote = self.quote_for_external_id("PC-48021")
        lines = rows("SELECT ql.*,sl.description FROM quote_lines ql JOIN source_lines sl ON sl.id=ql.source_line_id WHERE ql.quote_id=? ORDER BY ql.id", (quote["id"],))
        self.assertEqual(len(lines), 5)
        self.assertEqual(len([line for line in lines if line["line_status"] == "READY"]), 3)
        self.assertEqual(len([line for line in lines if line["line_status"] == "OUT_OF_STOCK"]), 1)
        not_sold = next(line for line in lines if line["line_status"] == "NOT_SOLD")
        self.assertEqual(not_sold["description"], "ENG")
        self.assertEqual(services.category_for(not_sold["description"]), "complete engine")
        self.assertEqual(not_sold["included"], 1)
        self.assertIsNone(not_sold["adjusted_price"])
        self.assertIn("Not sold by this business", not_sold["resolution_note"])

    def test_not_sold_part_stays_visible_in_the_same_quote(self):
        self.post("/api/fetch")
        quote = self.quote_for_external_id("PC-48021")
        not_sold = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='NOT_SOLD'", (quote["id"],))
        self.assertEqual(not_sold["included"], 1)
        ready_ids = [line["id"] for line in rows(
            "SELECT * FROM quote_lines WHERE quote_id=? AND line_status='READY'", (quote["id"],))]
        self.post(f"/api/quotes/{quote['id']}/verify", {"selected_line_ids": ready_ids})
        retained = row("SELECT * FROM quote_lines WHERE id=?", (not_sold["id"],))
        self.assertEqual(retained["included"], 1)
        self.assertEqual(retained["line_status"], "NOT_SOLD")
        self.assertIsNone(retained["adjusted_price"])

    def test_initial_verification_prices_only_selected_available_lines(self):
        self.post("/api/fetch")
        quote = self.quote_for_external_id("PC-48021")
        ready = rows("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='READY' ORDER BY id", (quote["id"],))
        self.assertGreaterEqual(len(ready), 1)
        result = self.post(f"/api/quotes/{quote['id']}/verify", {"selected_line_ids": [ready[0]["id"]]})
        self.assertEqual(result["approved"], 1)
        updated = row("SELECT * FROM quotes WHERE id=?", (quote["id"],))
        self.assertEqual(updated["stage"], "PRICED")
        selected = row("SELECT * FROM quote_lines WHERE id=?", (ready[0]["id"],))
        self.assertEqual(selected["verification_status"], "APPROVED")
        self.assertIsNotNone(selected["adjusted_price"])
        remaining = rows("SELECT * FROM quote_lines WHERE quote_id=? AND id<>?", (quote["id"], ready[0]["id"]))
        self.assertTrue(all(line["included"] for line in remaining))
        self.assertTrue(all(line["adjusted_price"] is None for line in remaining))
        self.assertTrue(all(line["verification_status"] == "UNAVAILABLE" for line in remaining))

    def test_manual_phone_quote_runs_same_prepricing_filter(self):
        result = self.post("/api/quotes/manual", {
            "source": "Phone", "repairer": "Melbourne Repairs", "vehicle_year": 2018,
            "vehicle_make": "Toyota", "vehicle_model": "Corolla", "transmission": "automatic",
            "registration": "CALL18", "registration_state": "VIC", "parts": [
                {"description": "radiator", "quantity": 1, "position": ""},
                {"description": "left headlight", "quantity": 1, "position": "left"},
            ],
        })
        quote = row("SELECT * FROM quotes WHERE id=?", (result["quote_id"],))
        source = row("SELECT * FROM source_requests WHERE id=?", (quote["source_request_id"],))
        self.assertEqual(source["source"], "Phone")
        self.assertEqual(quote["stage"], "QUOTES")
        self.assertTrue(rows("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='READY'", (quote["id"],)))
        self.assertTrue(all(line["adjusted_price"] is not None for line in rows(
            "SELECT * FROM quote_lines WHERE quote_id=? AND line_status='READY'", (quote["id"],))))

    def test_processing_uses_catalogue_fitment_erp_and_pricing(self):
        _, result = self.fetch_and_process()
        self.assertEqual(result["processed"], 12)
        quote = self.quote_for_external_id("PC-48021")
        lines = rows("SELECT * FROM quote_lines WHERE quote_id=? ORDER BY id", (quote["id"],))
        self.assertEqual(lines[0]["candidate_part_number"], "RAD-AUTO-001")
        self.assertEqual(lines[0]["sku"], "ERP-RAD-AUTO-001")
        self.assertEqual(lines[0]["fitment_status"], "CHECKS_PASSED")
        self.assertEqual(lines[0]["adjusted_price"], 132.0)

    def test_customer_specific_pricing_changes_the_same_part(self):
        self.fetch_and_process()
        standard = self.quote_for_external_id("PC-48021")
        premium = self.quote_for_external_id("EM-9301")
        standard_price = row("SELECT adjusted_price FROM quote_lines WHERE quote_id=? AND candidate_part_number='RAD-AUTO-001'", (standard["id"],))["adjusted_price"]
        premium_price = row("SELECT adjusted_price FROM quote_lines WHERE quote_id=? AND candidate_part_number='RAD-AUTO-001'", (premium["id"],))["adjusted_price"]
        self.assertEqual(standard_price, 132.0)
        self.assertEqual(premium_price, 142.0)

    def test_priced_line_exposes_latest_cost_and_market_list_price(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        detail = self.client.get(f"/api/quotes/{quote['id']}").get_json()["data"]
        radiator = next(line for line in detail["lines"] if line["candidate_part_number"] == "RAD-AUTO-001")
        self.assertEqual(radiator["latest_cost"], 120.0)
        self.assertEqual(radiator["list_price"], 200.0)
        self.assertEqual(radiator["adjusted_price"], 132.0)
        self.assertIn(radiator["part_type"], ("Genuine", "Aftermarket"))
        self.assertTrue(radiator["availability_note"])
        self.assertTrue(radiator["commercial_notes"])
        self.assertGreater(detail["rebate_percent"], 0)
        self.assertTrue(detail["location"])

    def test_part_can_be_flagged_for_attention_and_cleared(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        line = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='READY' ORDER BY id", (quote["id"],))
        self.post(f"/api/quotes/{quote['id']}/lines/{line['id']}/attention", {"needs_attention": True})
        flagged = row("SELECT verification_status FROM quote_lines WHERE id=?", (line["id"],))
        self.assertEqual(flagged["verification_status"], "NEEDS_ATTENTION")
        dashboard = self.client.get("/api/dashboard").get_json()["data"]
        card = next(item for item in dashboard["quotes"] if item["id"] == quote["id"])
        self.assertGreater(card["unresolved_count"], 0)
        self.post(f"/api/quotes/{quote['id']}/lines/{line['id']}/attention", {"needs_attention": False})
        cleared = row("SELECT verification_status FROM quote_lines WHERE id=?", (line["id"],))
        self.assertEqual(cleared["verification_status"], "PENDING")

    def test_cost_plus_price_is_capped_at_market_list_price(self):
        with connection() as conn:
            conn.execute("UPDATE inventory SET cost=190,base_price=200 WHERE part_number='RAD-AUTO-001'")
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        radiator = row("SELECT * FROM quote_lines WHERE quote_id=? AND candidate_part_number='RAD-AUTO-001'", (quote["id"],))
        self.assertEqual(radiator["adjusted_price"], 200.0)
        self.assertIn("capped at market list A$200.00", radiator["evidence"])

    def test_manual_override_uses_live_inventory_cost_and_list_price(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        line = row("SELECT * FROM quote_lines WHERE quote_id=? AND candidate_part_number='RAD-AUTO-001'", (quote["id"],))
        with connection() as conn:
            conn.execute("UPDATE inventory SET cost=130,base_price=205 WHERE part_number='RAD-AUTO-001'")
        result = self.post(f"/api/quotes/{quote['id']}/price", {
            "line_id": line["id"], "price": 170, "reason": "Use current warehouse cost",
        })
        self.assertEqual(result["latest_cost"], 130.0)
        self.assertEqual(result["list_price"], 205.0)
        self.assertAlmostEqual(result["margin"], (170 - 130) / 170 * 100)

    def test_manual_radiator_is_blocked_for_automatic_vehicle(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48022")
        line = row("SELECT * FROM quote_lines WHERE quote_id=?", (quote["id"],))
        self.assertEqual(line["fitment_status"], "MISMATCH")
        self.assertIn("manual-only", line["evidence"])
        blocked = self.client.post(f"/api/quotes/{quote['id']}/finalise", json={})
        self.assertEqual(blocked.status_code, 400)

    def test_missing_transmission_requires_clarification(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48027")
        lines = rows("SELECT * FROM quote_lines WHERE quote_id=?", (quote["id"],))
        self.assertTrue(any(line["fitment_status"] == "NEEDS_CLARIFICATION" for line in lines))

    def test_out_of_stock_and_no_erp_mapping_are_not_quoted(self):
        self.fetch_and_process()
        out = self.quote_for_external_id("PC-48024")
        no_erp = self.quote_for_external_id("EM-9304")
        self.assertTrue(rows("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='OUT_OF_STOCK'", (out["id"],)))
        self.assertTrue(rows("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='NO_ERP_SKU'", (no_erp["id"],)))

    def test_supply_shortage_can_be_restocked_and_reopens_eligible_line(self):
        self.post("/api/fetch")
        self.post("/api/process")
        quote = self.quote_for_external_id("PC-48024")
        fan = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='OUT_OF_STOCK'", (quote["id"],))
        supply = self.client.get("/api/supply").get_json()["data"]
        shortage = next(item for item in supply["shortages"] if item["part_number"] == fan["candidate_part_number"])
        self.assertEqual(shortage["stock"], 0)
        result = self.post("/api/inventory/restock", {"part_number": fan["candidate_part_number"], "quantity": 5,
                                                       "note": "PO-1042 received and shelf checked"})
        self.assertEqual(result["new_stock"], 5)
        self.assertIn(fan["id"], result["reopened_lines"])
        updated = row("SELECT * FROM quote_lines WHERE id=?", (fan["id"],))
        self.assertEqual(updated["line_status"], "READY")
        self.assertEqual(updated["stock"], 5)
        self.assertTrue(row("SELECT * FROM restock_events WHERE part_number=?", (fan["candidate_part_number"],)))

    def test_physical_stock_check_makes_out_of_stock_line_selectable(self):
        self.post("/api/fetch")
        quote = self.quote_for_external_id("PC-48024")
        fan = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='OUT_OF_STOCK'", (quote["id"],))
        self.assertIsNotNone(fan)
        rejected = self.client.post(f"/api/quotes/{quote['id']}/available", json={
            "line_id": fan["id"], "confirmed_quantity": 0, "note": "Shelf check",
        })
        self.assertEqual(rejected.status_code, 400)
        result = self.post(f"/api/quotes/{quote['id']}/available", {
            "line_id": fan["id"], "confirmed_quantity": 3,
            "note": "Bay A3 physically checked — three units found",
        })
        self.assertEqual(result["status"], "READY")
        updated = row("SELECT * FROM quote_lines WHERE id=?", (fan["id"],))
        self.assertEqual(updated["line_status"], "READY")
        self.assertEqual(updated["included"], 1)
        self.assertEqual(updated["stock"], 3)
        self.assertEqual(row("SELECT stock FROM inventory WHERE part_number=?", (fan["candidate_part_number"],))["stock"], 3)
        self.assertEqual(row("SELECT stock FROM warehouse_stock WHERE part_number=? AND city='Melbourne'", (fan["candidate_part_number"],))["stock"], 3)
        self.assertTrue(row("SELECT * FROM events WHERE quote_id=? AND event_type='PART_CONFIRMED_AVAILABLE'", (quote["id"],)))

    def test_priced_quote_requires_manual_price_after_stock_is_found(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48024")
        self.assertEqual(quote["stage"], "PRICED")
        fan = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='OUT_OF_STOCK'", (quote["id"],))
        self.post(f"/api/quotes/{quote['id']}/available", {
            "line_id": fan["id"], "confirmed_quantity": 2,
            "note": "Warehouse shelf check found two units",
        })
        available = row("SELECT * FROM quote_lines WHERE id=?", (fan["id"],))
        self.assertEqual(available["line_status"], "READY")
        self.assertIsNone(available["adjusted_price"])
        detail = self.client.get(f"/api/quotes/{quote['id']}").get_json()["data"]
        self.assertFalse(next(line for line in detail["lines"] if line["id"] == fan["id"])["quoted"])
        self.post(f"/api/quotes/{quote['id']}/unavailable", {
            "line_id": fan["id"],
            "reason": "Shelf correction — unit allocated to another order",
        })
        unavailable_again = row("SELECT * FROM quote_lines WHERE id=?", (fan["id"],))
        self.assertEqual(unavailable_again["line_status"], "UNAVAILABLE")
        self.assertIsNone(unavailable_again["adjusted_price"])
        self.assertIn("allocated to another order", unavailable_again["resolution_note"])
        self.post(f"/api/quotes/{quote['id']}/available", {
            "line_id": fan["id"], "confirmed_quantity": 2,
            "note": "Second shelf check reconfirmed two free units",
        })
        available_again = row("SELECT * FROM quote_lines WHERE id=?", (fan["id"],))
        self.assertEqual(available_again["line_status"], "READY")
        self.assertIsNone(available_again["adjusted_price"])
        self.post(f"/api/quotes/{quote['id']}/price", {
            "line_id": fan["id"], "price": 185,
            "reason": "Manual selling price after physical stock verification",
        })
        priced = self.client.get(f"/api/quotes/{quote['id']}").get_json()["data"]
        restored = next(line for line in priced["lines"] if line["id"] == fan["id"])
        self.assertTrue(restored["quoted"])
        self.assertEqual(restored["adjusted_price"], 185.0)

    def test_out_of_stock_popup_shows_local_eta_and_interstate_stock(self):
        self.post("/api/fetch")
        quote = self.quote_for_external_id("PC-48024")
        fan = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='OUT_OF_STOCK'", (quote["id"],))
        response = self.client.get(f"/api/quotes/{quote['id']}/lines/{fan['id']}/availability")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data["requested_city"], "Melbourne")
        self.assertEqual(data["local"]["stock"], 0)
        self.assertEqual(data["local"]["inbound_quantity"], 6)
        self.assertIn("3 business days", data["local"]["eta"])
        sydney = next(item for item in data["other_warehouses"] if item["city"] == "Sydney")
        self.assertEqual(sydney["stock"], 4)
        self.assertIn("Transfer available from Sydney", data["summary"])

    def test_partial_quote_retains_verified_unavailable_part(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48024")
        unavailable = row("SELECT * FROM quote_lines WHERE quote_id=? AND line_status='OUT_OF_STOCK'", (quote["id"],))
        missing_reason = self.client.post(f"/api/quotes/{quote['id']}/unavailable", json={"line_id": unavailable["id"], "reason": ""})
        self.assertEqual(missing_reason.status_code, 400)
        self.post(f"/api/quotes/{quote['id']}/unavailable", {
            "line_id": unavailable["id"],
            "reason": "Physical shelf check confirmed zero stock",
        })
        saved = row("SELECT * FROM quote_lines WHERE id=?", (unavailable["id"],))
        self.assertEqual(saved["included"], 1)
        self.assertIsNone(saved["adjusted_price"])
        self.assertEqual(saved["resolution_note"], "Physical shelf check confirmed zero stock")
        self.assertIsNotNone(saved["resolved_at"])
        supply = self.client.get("/api/supply").get_json()["data"]
        self.assertTrue(any(item["line_id"] == unavailable["id"] for item in supply["unavailable"]))
        self.post(f"/api/quotes/{quote['id']}/finalise")
        result = self.post(f"/api/quotes/{quote['id']}/approve-send", {"confirmed": True})
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(result["excluded"][0]["status"], "OUT_OF_STOCK")
        self.assertEqual(result["excluded"][0]["reason"], "Physical shelf check confirmed zero stock")
        self.assertTrue(row("SELECT * FROM events WHERE quote_id=? AND event_type='PART_CONFIRMED_UNAVAILABLE'", (quote["id"],)))

    def test_price_override_recalculates_total_and_audits_reason(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        line = row("SELECT * FROM quote_lines WHERE quote_id=? AND candidate_part_number='RAD-AUTO-001'", (quote["id"],))
        result = self.post(f"/api/quotes/{quote['id']}/price", {"line_id": line["id"], "price": 125, "reason": "Melbourne customer negotiation"})
        self.assertLess(result["totals"]["total"], quote["total"])
        event = row("SELECT message FROM events WHERE quote_id=? AND event_type='PRICE_OVERRIDE'", (quote["id"],))
        self.assertIn("A$132.00 to A$125.00", event["message"])
        self.assertIn("Melbourne customer negotiation", event["message"])

    def test_unresolved_line_can_be_explicitly_excluded(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48022")
        line = row("SELECT * FROM quote_lines WHERE quote_id=?", (quote["id"],))
        self.post(f"/api/quotes/{quote['id']}/exclude", {"line_id": line["id"], "excluded": True})
        blocked = self.client.post(f"/api/quotes/{quote['id']}/finalise", json={})
        self.assertEqual(blocked.status_code, 400)  # no eligible lines remain

    def test_full_owner_approval_round_trip_updates_correct_source(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        self.post(f"/api/quotes/{quote['id']}/finalise")
        rejected = self.client.post(f"/api/quotes/{quote['id']}/approve-send", json={"confirmed": False})
        self.assertEqual(rejected.status_code, 400)
        response = self.post(f"/api/quotes/{quote['id']}/approve-send", {"confirmed": True})
        self.assertEqual(response["status"], "SENT")
        source = row("SELECT * FROM source_requests WHERE external_id='PC-48021'")
        other = row("SELECT * FROM source_requests WHERE external_id='PC-48022'")
        self.assertEqual(source["status"], "RESPONDED")
        self.assertIsNotNone(source["response_json"])
        self.assertNotEqual(other["status"], "RESPONDED")

    def test_final_priced_verification_can_keep_selected_subset(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        eligible = rows("SELECT * FROM quote_lines WHERE quote_id=? AND included=1 AND line_status='READY' ORDER BY id", (quote["id"],))
        self.assertGreaterEqual(len(eligible), 2)
        self.post(f"/api/quotes/{quote['id']}/finalise", {"selected_line_ids": [eligible[0]["id"]]})
        saved = row("SELECT * FROM quotes WHERE id=?", (quote["id"],))
        self.assertEqual(saved["stage"], "COMPLETED")
        self.assertEqual(row("SELECT included FROM quote_lines WHERE id=?", (eligible[0]["id"],))["included"], 1)
        remaining = rows("SELECT * FROM quote_lines WHERE quote_id=? AND id<>?", (quote["id"], eligible[0]["id"]))
        self.assertTrue(all(line["included"] for line in remaining))
        self.assertTrue(all(line["adjusted_price"] is None for line in remaining))

    def test_completed_state_persists_across_new_client(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        self.post(f"/api/quotes/{quote['id']}/finalise")
        self.post(f"/api/quotes/{quote['id']}/approve-send", {"confirmed": True})
        fresh = create_app({"TESTING": True}).test_client()
        dashboard = fresh.get("/api/dashboard").get_json()["data"]
        saved = next(q for q in dashboard["quotes"] if q["id"] == quote["id"])
        self.assertEqual(saved["stage"], "COMPLETED")
        self.assertEqual(saved["owner_status"], "SENT")

    def test_return_to_priced_preserves_audit_history(self):
        self.fetch_and_process()
        quote = self.quote_for_external_id("PC-48021")
        self.post(f"/api/quotes/{quote['id']}/finalise")
        self.post(f"/api/quotes/{quote['id']}/return")
        updated = row("SELECT * FROM quotes WHERE id=?", (quote["id"],))
        self.assertEqual(updated["stage"], "PRICED")
        self.assertTrue(row("SELECT * FROM events WHERE quote_id=? AND event_type='RETURNED_FOR_EDITING'", (quote["id"],)))

    def test_reset_requires_confirmation_and_restores_original_state(self):
        self.fetch_and_process()
        denied = self.client.post("/api/reset", json={"confirmation": "no"})
        self.assertEqual(denied.status_code, 400)
        self.post("/api/reset", {"confirmation": "RESET WORKSPACE"})
        self.assertEqual(row("SELECT COUNT(*) count FROM quotes")["count"], 0)
        self.assertEqual(row("SELECT COUNT(*) count FROM source_requests WHERE status='NEW'")["count"], 12)

    def test_email_agent_reports_safe_unconfigured_mode(self):
        status = self.client.get("/api/email-agent").get_json()["data"]
        self.assertFalse(status["configuration"]["gmail_configured"])
        self.assertFalse(status["configuration"]["gemini_configured"])
        self.assertEqual(status["configuration"]["delivery_mode"], "send")

    def test_complete_email_is_extracted_into_real_quote_intake(self):
        message = self.post("/api/email-agent/sample", {"kind": "complete"})
        self.assertEqual(message["status"], "READY_TO_IMPORT")
        self.assertIsNotNone(message["source_request_id"])
        fetched = self.post("/api/fetch")
        self.assertEqual(fetched["imported"], 13)
        live = row("SELECT * FROM source_requests WHERE id=?", (message["source_request_id"],))
        self.assertEqual(live["vehicle_model"], "Corolla")
        self.assertEqual(live["transmission"], "automatic")
        self.assertEqual(row("SELECT COUNT(*) count FROM source_lines WHERE source_request_id=?", (live["id"],))["count"], 2)

    def test_shorthand_email_is_translated_before_catalogue_matching(self):
        record, _ = ingest_email(
            "Shortcut Smash", "shortcuts@example.invalid", "QUOTE REQUEST — RAD + LH H/L",
            "2018 Toyota Corolla auto. Rego SHD018, VIC. Need 1 x RAD, 1 x LH H/L and A/C COND.",
            "<shortcuts@example.invalid>", create_external_draft=False,
        )
        self.assertEqual(record["status"], "READY_TO_IMPORT")
        self.post("/api/fetch")
        quote = row("SELECT * FROM quotes WHERE source_request_id=?", (record["source_request_id"],))
        detail = self.client.get(f"/api/quotes/{quote['id']}").get_json()["data"]
        self.assertEqual([line["normalised_description"] for line in detail["lines"]],
                         ["radiator", "left headlight", "condenser"])
        self.assertEqual([line["position"] for line in detail["lines"]], [None, "left", None])
        self.assertTrue(all(line["recognition_percent"] >= 89 for line in detail["lines"]))

    def test_missing_email_creates_clarification_draft_not_quote(self):
        message = self.post("/api/email-agent/sample", {"kind": "missing"})
        self.assertEqual(message["status"], "CLARIFICATION_READY_LOCAL")
        self.assertIsNone(message["source_request_id"])
        self.assertIn("registration state", message["missing_fields"])
        self.assertNotIn("vehicle year", message["missing_fields"])
        self.assertIn("reviewed before sending", message["clarification_body"])
        self.assertNotIn("DEMO", message["clarification_body"])

    def test_vin_without_year_is_accepted_and_enriched(self):
        record, _ = ingest_email("VIN Customer", "vin@example.invalid", "QUOTE REQUEST — radiator",
                                 "Please quote a radiator. VIN JTDDEM018CR000001.",
                                 "<vin-only@example.invalid>", create_external_draft=False)
        self.assertEqual(record["status"], "READY_TO_IMPORT")
        source = row("SELECT * FROM source_requests WHERE id=?", (record["source_request_id"],))
        self.assertEqual(source["vehicle_year"], 2018)
        self.assertIsNone(source["registration_state"])

    def test_registration_and_state_without_year_is_accepted(self):
        record, _ = ingest_email("Rego Customer", "rego@example.invalid", "QUOTE REQUEST — radiator",
                                 "Toyota Corolla radiator required. Rego VIC018, Victoria.",
                                 "<rego-state@example.invalid>", create_external_draft=False)
        self.assertEqual(record["status"], "READY_TO_IMPORT")
        source = row("SELECT * FROM source_requests WHERE id=?", (record["source_request_id"],))
        self.assertEqual(source["registration_state"], "VIC")
        self.assertEqual(source["vehicle_year"], 2019)

    def test_registration_without_state_requests_only_state(self):
        record, _ = ingest_email("Rego Customer", "rego2@example.invalid", "QUOTE REQUEST — radiator",
                                 "Toyota Corolla radiator required. Rego NOSTATE1.",
                                 "<rego-no-state@example.invalid>", create_external_draft=False)
        self.assertEqual(record["status"], "CLARIFICATION_READY_LOCAL")
        self.assertEqual(record["missing_fields"], "registration state")

    def test_old_year_clarification_can_be_reprocessed_under_identifier_rule(self):
        record, _ = ingest_email("Legacy Customer", "legacy@example.invalid", "QUOTE REQUEST — radiator",
                                 "Toyota Corolla radiator required. Rego LEG018.",
                                 "<legacy-rule@example.invalid>", create_external_draft=False)
        self.assertEqual(record["status"], "CLARIFICATION_READY_LOCAL")
        with connection() as conn:
            conn.execute("UPDATE email_messages SET body=body||' Registration state VIC.' WHERE id=?", (record["id"],))
        self.assertEqual(email_agent.reprocess_clarifications(), 1)
        refreshed = row("SELECT * FROM email_messages WHERE id=?", (record["id"],))
        self.assertEqual(refreshed["status"], "READY_TO_IMPORT")
        self.assertIsNotNone(refreshed["source_request_id"])

    def test_manual_vin_only_intake_does_not_require_year(self):
        result = self.post("/api/quotes/manual", {
            "source": "Message", "repairer": "VIN Only Workshop", "vin": "JTDDEM018CR000001",
            "parts": [{"description": "radiator", "quantity": 1, "position": ""}],
        })
        quote = row("SELECT * FROM quotes WHERE id=?", (result["quote_id"],))
        source = row("SELECT * FROM source_requests WHERE id=?", (quote["source_request_id"],))
        self.assertEqual(source["vehicle_year"], 2018)
        self.assertEqual(source["vehicle_make"], "Toyota")

    def test_email_message_id_prevents_duplicate_intake(self):
        args = ("Casey", "casey@example.invalid", "QUOTE REQUEST — Corolla", "2018 Toyota Corolla automatic, reg DEM018, radiator", "<same@example.invalid>")
        _, first = ingest_email(*args, create_external_draft=False)
        _, second = ingest_email(*args, create_external_draft=False)
        self.assertTrue(first)
        self.assertFalse(second)

    def test_spam_email_is_ignored_without_reply_or_quote(self):
        record, created = ingest_email("Promotions", "spam@example.invalid", "QUOTE REQUEST urgent",
                                       "Crypto casino gift card investment opportunity", "<spam@example.invalid>",
                                       create_external_draft=False)
        self.assertTrue(created)
        self.assertEqual(record["status"], "IGNORED_SPAM")
        self.assertEqual(record["classification"], "SPAM")
        self.assertIsNone(record["source_request_id"])
        self.assertIsNone(record["clarification_body"])

    def test_complete_follow_up_merges_into_incomplete_email(self):
        original, _ = ingest_email("Casey", "casey@followup.invalid", "QUOTE REQUEST Corolla radiator",
                                   "Please quote a Corolla radiator", "<first@followup.invalid>",
                                   create_external_draft=False)
        self.assertIn("CLARIFICATION", original["status"])
        reply, _ = ingest_email("Casey", "casey@followup.invalid",
                                "Re: Information required — QUOTE REQUEST Corolla radiator",
                                "It is a Toyota Corolla, registration FUP018, VIC. Radiator required.",
                                "<second@followup.invalid>", create_external_draft=False)
        self.assertEqual(reply["status"], "MERGED_FOLLOW_UP")
        self.assertIsNotNone(reply["source_request_id"])
        parent = row("SELECT * FROM email_messages WHERE id=?", (original["id"],))
        self.assertEqual(parent["status"], "FOLLOW_UP_COMPLETED")

    def test_sync_lock_rejects_concurrent_sync(self):
        email_agent._SYNC_LOCK.acquire()
        try:
            response = self.client.post("/api/email-agent/sync", json={})
            self.assertEqual(response.status_code, 400)
            self.assertIn("already running", response.get_json()["error"])
        finally:
            email_agent._SYNC_LOCK.release()

    def test_voice_sample_uses_same_intake_and_live_endpoint_stays_disabled(self):
        disabled = self.client.post("/api/voice-agent/intake", json={"args": {}})
        self.assertEqual(disabled.status_code, 400)
        sample = self.post("/api/voice-agent/sample")
        self.assertEqual(sample["status"], "READY_TO_IMPORT")
        self.assertIsNotNone(sample["source_request_id"])
        self.assertEqual(row("SELECT source FROM source_requests WHERE id=?", (sample["source_request_id"],))["source"], "Voice")

    def test_approved_live_email_prepares_quote_email_safely(self):
        message = self.post("/api/email-agent/sample", {"kind": "complete"})
        self.post("/api/fetch")
        self.post("/api/process")
        self.verify_all_ready_quotes()
        quote = row("SELECT * FROM quotes WHERE source_request_id=?", (message["source_request_id"],))
        self.post(f"/api/quotes/{quote['id']}/finalise")
        result = self.post(f"/api/quotes/{quote['id']}/approve-send", {"confirmed": True})
        self.assertEqual(result["email_delivery"]["action"], "QUOTE_READY_LOCAL")
        saved = row("SELECT * FROM email_messages WHERE id=?", (message["id"],))
        self.assertEqual(saved["status"], "QUOTE_READY_LOCAL")

    def test_configured_email_sends_priced_and_unavailable_lines_together(self):
        message = self.post("/api/email-agent/sample", {"kind": "complete"})
        self.post("/api/fetch")
        quote = row("SELECT * FROM quotes WHERE source_request_id=?", (message["source_request_id"],))
        response = {
            "quote_number": quote["quote_number"],
            "lines": [{"description": "radiator", "part_number": "RAD-AUTO-001",
                       "sku": "ERP-RAD-AUTO-001", "price_ex_gst": 132.0}],
            "excluded": [{"description": "cooling fan", "status": "OUT_OF_STOCK",
                          "reason": "No stock at the requested warehouse"}],
            "subtotal": 132.0, "gst": 13.2, "total": 145.2, "employee_note": "",
        }
        with patch.object(email_agent, "configuration", return_value={"gmail_configured": True, "delivery_mode": "send"}), \
             patch.object(email_agent, "_gemini_quote_copy", return_value={
                 "opening": "Your requested quotation is ready.",
                 "closing": "Reply if you have any questions.",
             }), \
             patch.object(email_agent, "send_gmail", return_value="GMAIL_SENT") as sender:
            delivery = email_agent.handle_approved_quote(quote["id"], response)
        self.assertEqual(delivery["action"], "QUOTE_SENT")
        self.assertEqual(delivery["copy_provider"], "Gemini quote email")
        body = sender.call_args.args[2]
        self.assertIn("radiator", body)
        self.assertIn("Unavailable requested items (not priced)", body)
        self.assertIn("cooling fan", body)
        self.assertIn("unavailable and not priced", body)

    def test_email_quote_can_be_kept_as_draft_without_affecting_other_sources(self):
        message = self.post("/api/email-agent/sample", {"kind": "complete"})
        self.post("/api/fetch")
        quote = row("SELECT * FROM quotes WHERE source_request_id=?", (message["source_request_id"],))
        response = {
            "quote_number": quote["quote_number"],
            "lines": [{"description": "radiator", "quantity": 1, "part_number": "RAD-AUTO-001",
                       "sku": "ERP-RAD-AUTO-001", "price_ex_gst": 132.0}],
            "excluded": [], "subtotal": 132.0, "gst": 13.2, "total": 145.2, "employee_note": "",
        }
        with patch.object(email_agent, "configuration", return_value={"gmail_configured": True, "delivery_mode": "draft"}), \
             patch.object(email_agent, "_gemini_quote_copy", return_value=None), \
             patch.object(email_agent, "create_gmail_draft", return_value="GMAIL_DRAFT_CREATED") as drafter, \
             patch.object(email_agent, "send_gmail") as sender:
            delivery = email_agent.handle_approved_quote(quote["id"], response)
        self.assertEqual(delivery["action"], "QUOTE_DRAFTED")
        drafter.assert_called_once()
        sender.assert_not_called()

        partscheck = self.quote_for_external_id("PC-48024")
        with patch.object(email_agent, "send_gmail") as sender:
            untouched = email_agent.handle_approved_quote(partscheck["id"], response)
        self.assertEqual(untouched["action"], "LOCAL_RECORD")
        sender.assert_not_called()


if __name__ == "__main__":
    unittest.main()
