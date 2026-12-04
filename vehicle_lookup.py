"""Fictional VIN and registration lookup used by the local demonstration."""
from database import row


STATE_ALIASES = {
    "VIC": "VIC", "VICTORIA": "VIC", "NSW": "NSW", "NEW SOUTH WALES": "NSW",
    "QLD": "QLD", "QUEENSLAND": "QLD", "SA": "SA", "SOUTH AUSTRALIA": "SA",
    "WA": "WA", "WESTERN AUSTRALIA": "WA", "TAS": "TAS", "TASMANIA": "TAS",
    "NT": "NT", "NORTHERN TERRITORY": "NT", "ACT": "ACT",
    "AUSTRALIAN CAPITAL TERRITORY": "ACT",
}


DEMO_STATE_DEFAULTS = {
    "VIC": {"vehicle_make": "Toyota", "vehicle_model": "Corolla", "vehicle_year": 2018, "transmission": "automatic", "engine": "1.8L petrol"},
    "NSW": {"vehicle_make": "Mazda", "vehicle_model": "3", "vehicle_year": 2019, "transmission": "automatic", "engine": "2.0L petrol"},
    "QLD": {"vehicle_make": "Toyota", "vehicle_model": "Hilux", "vehicle_year": 2020, "transmission": "automatic", "engine": "2.8L diesel"},
}


def normalise_state(value):
    value = str(value or "").strip().upper()
    return STATE_ALIASES.get(value) or None


def _catalogue_profile(make, model):
    if not make or not model:
        return None
    match = row("""SELECT make,model,MIN(year_from) year_from,MAX(year_to) year_to,
                          MAX(CASE WHEN transmission='automatic' THEN 1 ELSE 0 END) has_automatic
                   FROM catalogue_parts WHERE lower(make)=lower(?) AND lower(model)=lower(?)""", (make, model))
    if not match or match["year_from"] is None:
        return None
    return {"vehicle_make": match["make"], "vehicle_model": match["model"],
            "vehicle_year": round((match["year_from"] + match["year_to"]) / 2),
            "transmission": "automatic" if match["has_automatic"] else None}


def resolve_vehicle_details(extracted):
    """Fill missing demo vehicle fields after an acceptable identifier is supplied.

    This intentionally simulates a registration/VIN provider. It never calls a real
    registry and all returned data is fictional.
    """
    resolved = dict(extracted)
    resolved["registration_state"] = normalise_state(resolved.get("registration_state"))
    vin = str(resolved.get("vin") or "").strip().upper()
    registration = str(resolved.get("registration") or "").strip().upper()
    has_identifier = bool(vin or (registration and resolved["registration_state"]))
    if not has_identifier:
        return resolved

    profile = _catalogue_profile(resolved.get("vehicle_make"), resolved.get("vehicle_model"))
    if not profile:
        profile = DEMO_STATE_DEFAULTS.get(resolved["registration_state"], DEMO_STATE_DEFAULTS["VIC"])
    for key, value in profile.items():
        if not resolved.get(key) and value is not None:
            resolved[key] = value
    resolved["vehicle_lookup_source"] = "Simulated VIN lookup" if vin else f"Simulated {resolved['registration_state']} registration lookup"
    return resolved
