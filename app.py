import os
import csv
import io
from functools import wraps
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request

import services
import email_agent
import voice_agent
from database import initialise, row
from seed_data import ensure_warehouse_stock, reset_demo_data

APP_VERSION = "2026.12.07.3"


def load_local_env():
    """Load simple KEY=VALUE entries without adding a dotenv dependency."""
    env_file = Path(__file__).with_name(".env")
    if not env_file.exists():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


load_local_env()


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="erasr-demo-only", JSON_SORT_KEYS=False)
    if test_config:
        app.config.update(test_config)

    initialise()
    if row("SELECT COUNT(*) AS count FROM source_requests")["count"] == 0:
        reset_demo_data()
    else:
        ensure_warehouse_stock()

    def api_action(func):
        @wraps(func)
        def wrapped(*args, **kwargs):
            try:
                result = func(*args, **kwargs)
                return jsonify({"ok": True, "data": result})
            except (ValueError, KeyError, TypeError) as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
        return wrapped

    @app.get("/")
    def erasr():
        return render_template("erasr.html")

    @app.get("/partscheck-demo")
    def partscheck_demo():
        return render_template("partscheck_demo.html")

    @app.get("/inventory")
    def inventory_page():
        return render_template("inventory.html")

    @app.get("/supply")
    def supply_page():
        return render_template("supply.html")

    @app.get("/quotes/<int:quote_id>/print")
    def printable_quote(quote_id):
        detail = services.quote_detail(quote_id)
        if not detail:
            return "Quote not found", 404
        return render_template("quotation_print.html", quote=detail)

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "service": "Erasr AI", "mode": "PROTOTYPE", "version": APP_VERSION})

    @app.get("/api/dashboard")
    @api_action
    def dashboard():
        return services.dashboard_payload()

    @app.get("/api/quotes/<int:quote_id>")
    @api_action
    def quote_detail(quote_id):
        detail = services.quote_detail(quote_id)
        if not detail:
            raise ValueError("Quote not found.")
        return detail

    @app.get("/api/quotes/<int:quote_id>/lines/<int:line_id>/availability")
    @api_action
    def quote_line_availability(quote_id, line_id):
        return services.line_availability(quote_id, line_id)

    @app.get("/api/quotes/<int:quote_id>/csv")
    def quote_csv(quote_id):
        detail = services.quote_detail(quote_id)
        if not detail:
            return jsonify({"ok": False, "error": "Quote not found."}), 404
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Quote", "Requested part", "Quantity", "Part number", "SKU", "Status", "Unit price ex GST", "Reason"])
        for line in detail["lines"]:
            quoted = line["quoted"]
            writer.writerow([detail["quote_number"], line["requested_description"], line["quantity"],
                             line["candidate_part_number"] or "", line["sku"] or "",
                             "QUOTED" if quoted else line["line_status"].replace("_", " "),
                             line["adjusted_price"] if quoted else "",
                             line["evidence"] if quoted else (line["resolution_note"] or line["evidence"])])
        response = Response(output.getvalue(), mimetype="text/csv")
        response.headers["Content-Disposition"] = f'attachment; filename="{detail["quote_number"]}.csv"'
        return response

    @app.get("/api/inventory")
    @api_action
    def inventory_api():
        return services.inventory_payload()

    @app.get("/api/supply")
    @api_action
    def supply_api():
        return services.supply_payload()

    @app.post("/api/inventory/restock")
    @api_action
    def restock_inventory():
        payload = request.get_json(force=True)
        return services.restock_part(payload.get("part_number"), payload.get("quantity"), payload.get("note"))

    @app.post("/api/fetch")
    @api_action
    def fetch_quotes():
        return services.fetch_new_quotes()

    @app.post("/api/process")
    @api_action
    def process_quotes():
        return services.process_pending_quotes()

    @app.post("/api/quotes/manual")
    @api_action
    def create_manual_quote():
        return services.create_manual_quote(request.get_json(force=True))

    @app.post("/api/quotes/<int:quote_id>/verify")
    @api_action
    def verify_quote(quote_id):
        payload = request.get_json(force=True)
        return services.verify_quote_lines(quote_id, payload.get("selected_line_ids"))

    @app.post("/api/quotes/<int:quote_id>/price")
    @api_action
    def update_price(quote_id):
        payload = request.get_json(force=True)
        return services.update_price(quote_id, int(payload["line_id"]), payload["price"], payload["reason"])

    @app.post("/api/quotes/<int:quote_id>/exclude")
    @api_action
    def exclude_line(quote_id):
        payload = request.get_json(force=True)
        return services.exclude_line(quote_id, int(payload["line_id"]), bool(payload["excluded"]))

    @app.post("/api/quotes/<int:quote_id>/unavailable")
    @api_action
    def confirm_unavailable(quote_id):
        payload = request.get_json(force=True)
        return services.confirm_line_unavailable(quote_id, int(payload["line_id"]), payload.get("reason", ""))

    @app.post("/api/quotes/<int:quote_id>/available")
    @api_action
    def confirm_available(quote_id):
        payload = request.get_json(force=True)
        return services.confirm_line_available(
            quote_id, int(payload["line_id"]), payload.get("confirmed_quantity"), payload.get("note", "")
        )

    @app.post("/api/quotes/<int:quote_id>/candidate")
    @api_action
    def candidate(quote_id):
        payload = request.get_json(force=True)
        return services.select_candidate(quote_id, int(payload["line_id"]), payload["part_number"])

    @app.post("/api/quotes/<int:quote_id>/note")
    @api_action
    def note(quote_id):
        payload = request.get_json(force=True)
        services.update_note(quote_id, payload.get("note", ""))
        return services.quote_detail(quote_id)

    @app.post("/api/quotes/<int:quote_id>/lines/<int:line_id>/attention")
    @api_action
    def line_attention(quote_id, line_id):
        payload = request.get_json(force=True)
        return services.set_line_attention(quote_id, line_id, bool(payload.get("needs_attention")))

    @app.post("/api/quotes/<int:quote_id>/finalise")
    @api_action
    def finalise(quote_id):
        payload = request.get_json(silent=True) or {}
        services.finalise_quote(quote_id, payload.get("selected_line_ids"))
        return services.quote_detail(quote_id)

    @app.post("/api/quotes/<int:quote_id>/return")
    @api_action
    def return_quote(quote_id):
        services.return_to_priced(quote_id)
        return services.quote_detail(quote_id)

    @app.post("/api/quotes/<int:quote_id>/approve-send")
    @api_action
    def approve_send(quote_id):
        payload = request.get_json(force=True)
        result = services.approve_and_send(quote_id, payload.get("confirmed"))
        result["email_delivery"] = email_agent.handle_approved_quote(quote_id, result)
        return result

    @app.get("/api/email-agent")
    @api_action
    def email_agent_status():
        return email_agent.status_payload()

    @app.post("/api/email-agent/sync")
    @api_action
    def email_agent_sync():
        return email_agent.sync_gmail()

    @app.post("/api/email-agent/sample")
    @api_action
    def email_agent_sample():
        payload = request.get_json(force=True)
        return email_agent.inject_sample(payload.get("kind", "complete"))

    @app.get("/api/voice-agent")
    @api_action
    def voice_agent_status():
        return voice_agent.status_payload()

    @app.post("/api/voice-agent/sample")
    @api_action
    def voice_agent_sample():
        return voice_agent.inject_sample()

    @app.post("/api/voice-agent/intake")
    @api_action
    def voice_agent_intake():
        config = voice_agent.configuration()
        if not config["enabled"]:
            raise ValueError("Retell voice intake is disabled. Complete the Coming Soon setup before enabling it.")
        expected = os.getenv("RETELL_WEBHOOK_TOKEN", "").strip()
        supplied = request.headers.get("X-Erasr-Voice-Token", "")
        if not expected or supplied != expected:
            raise ValueError("Voice intake authentication failed.")
        return voice_agent.ingest(request.get_json(force=True))

    @app.post("/api/pricing")
    @api_action
    def pricing():
        return services.update_settings(request.get_json(force=True))

    @app.post("/api/reset")
    @api_action
    def reset():
        payload = request.get_json(force=True)
        if payload.get("confirmation") != "RESET WORKSPACE":
            raise ValueError('Type "RESET WORKSPACE" to confirm the reset.')
        reset_demo_data()
        return {"message": "Workspace data restored to its original state."}

    @app.get("/api/simulator")
    @api_action
    def simulator():
        return services.simulator_payload()

    @app.get("/api/simulator/<int:request_id>")
    @api_action
    def simulator_request(request_id):
        detail = services.simulator_detail(request_id)
        if not detail:
            raise ValueError("PartsCheck request not found.")
        return detail

    return app


app = create_app()

if __name__ == "__main__":
    # Listen on every local interface so the demo works whether the browser
    # resolves localhost through IPv4, IPv6, or the machine's LAN address.
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5051")), debug=False)
