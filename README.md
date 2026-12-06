# Erasr AI — Client Demonstration Prototype

A local, fictional end-to-end demonstration of automotive quotation automation. It includes a supplier-channel simulator, intake automation, catalogue and fitment checks, ERP-style inventory matching, customer pricing, employee review, explicit owner approval, and a simulated response written back to the source record.

The shared deterministic part-language dictionary recognises 400+ common workshop terms and abbreviations across PartsCheck, email, phone, message and voice intake. Customer wording such as `LH H/L`, `RAD`, `A/C COND`, `D/S MIRROR` and `LHF GUARD` is preserved beside the normalised product name and a confidence score. Low- or medium-confidence interpretations stay visible for employee review and are never a fitment guarantee.

## Start the demo

On Windows, double-click `Start Erasr Demo.cmd`.

Or open PowerShell in this folder and run:

```powershell
python -m pip install -r requirements.txt
python app.py
```

Then open:

- Erasr AI: <http://localhost:5051>
- PartsCheck simulator: <http://localhost:5051/partscheck-demo>

The browser URL works only while `python app.py` (or the launcher window) remains running.

## Recommended Melbourne demo sequence

1. Open the PartsCheck simulator and select `PC-48021` to show the untouched request.
2. Open Erasr AI and click **Fetch & filter quotes**. The system imports new PartsCheck and email requests, prevents duplicates, and runs catalogue, fitment and inventory checks before pricing.
3. In **Initial verification**, select the parts physically confirmed as available (or use **Select all available**) and approve them for pricing. Click an **Out of stock** badge to compare the local warehouse, inbound ETA and fictional interstate branch stock. If the ERP count is stale, use **Physical stock found locally** or **Confirm available** to record the shelf count and return the line to the selectable list. Filtered and unselected lines remain recorded as not supplied.
4. In **Final priced verification**, review customer prices, select the lines to keep, and finalise the draft for owner approval.
5. Use **Create new quote** for structured Phone or Message enquiries; they enter the same pre-pricing verification flow.
4. Open `Harbour Panel Works` in **Priced** to show a compatible automatic radiator and left headlight.
5. Open `Northside Collision Demo` to show the manual-only radiator blocked for an automatic vehicle.
6. Expand a line to show evidence. Adjust the A$150 radiator to A$145 and enter an override reason.
7. Finalise the clean quote. Open **Completed**, review it, tick the explicit confirmation and approve the simulated send.
8. Return to the PartsCheck simulator, select `PC-48021`, and show the response on the original request.
9. Use the settings panel to reset all demo data before the next presentation.

## Verification

```powershell
python -m unittest discover -s tests -v
```

The automated suite covers launch, seed data, shorthand translation and confidence scoring, idempotent intake, real catalogue/fitment/ERP/pricing logic, incompatibilities, missing transmission, stock and ERP exceptions, override audit history, owner confirmation, response routing, persistence, return-to-editing and reset.

The header also includes an inventory browser, printable/CSV quotation exports, email triage and a disabled-by-default Retell voice-intake preview.

## Deliberately simulated

- PartsCheck and email are fictional local records, not live integrations.
- Catalogue, inventory, prices, VINs, customers and repairers are fictional.
- “Send” writes a response to the linked demo source record; it never contacts a real customer.
- Fitment rules demonstrate workflow behaviour and are not real-world fitment guarantees.

The SQLite database is `erasr_demo.sqlite3` and is created automatically. The core demo has no authentication or cloud-infrastructure dependency; Gmail and Gemini are optional adapters.

## Render founder-preview deployment

The included `render.yaml` deploys this prototype as a free Python web service in Render's Singapore region.

- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn --workers 1 --threads 4 --timeout 120 --bind 0.0.0.0:$PORT app:app`
- Health check: `/api/health`
- Gmail and Gemini credentials are deliberately not included in the repository.

The free service is for feedback only. It sleeps after inactivity and its SQLite data is ephemeral, so demo changes can reset after a restart, spin-down or redeploy. Use a paid persistent disk or a managed database only after deciding that persistent multi-user feedback data is required.

## Optional Gmail + Gemini email agent

The envelope button in the Erasr header opens the email agent. Without credentials, its two sample buttons demonstrate both paths:

- A complete email becomes a new source request that can be imported with **Fetch & filter quotes**.
- An incomplete email produces a clarification draft and does not silently enter quoting.

To use a dedicated real Gmail demo mailbox:

1. Copy `.env.example` to `.env`.
2. Add `GMAIL_ADDRESS` and a Google App Password. Use a dedicated demonstration mailbox and never commit this file. Google requires 2-Step Verification for App Passwords and recommends Sign in with Google for production applications.
3. Add `GEMINI_API_KEY` to enable Gemini structured extraction. Without it, the deterministic parser remains active.
4. Restart `python app.py`, open the envelope panel, and click **Sync Gmail inbox**.

The default Gmail search is limited to unread messages with `QUOTE REQUEST` in the subject and uses `BODY.PEEK`, so syncing does not mark messages as read. Message IDs prevent duplicate intake.

`GMAIL_DELIVERY_MODE=send` transmits the final confirmation only after the existing explicit owner-approval step in Erasr. Gemini prepares the customer-friendly opening and closing, while Erasr inserts every requested line, exact price and unavailable status deterministically. Use `draft` to save final confirmations as Gmail drafts instead.

No email password or Gemini API key is stored in SQLite, returned by an API endpoint, or displayed in the website.

## Optional Retell voice agent

The phone icon opens a **Coming soon** voice-intake panel. A local sample call exercises the same quotation pipeline without contacting Retell. Live intake remains disabled until a public HTTPS URL, Retell agent ID and private intake token are configured. See `RETELL_SETUP.md` for the prepared Custom Function schema and activation checklist.
