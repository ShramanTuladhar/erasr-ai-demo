"""Australian automotive quotation shorthand recognition.

The dictionary is deliberately deterministic so the client demo works without an
LLM.  It translates common repairer, catalogue and collision-estimating language
into a canonical product name, while keeping the original wording for review.

Sources used to curate the vocabulary include the Crashzone Parts Ordering
manual, RCAR panel-name guide, Mackay Automotive catalogues, Australian parts
retailers, and the NSW motor-parts register abbreviations.  Matching is still a
quotation aid, not a fitment guarantee; the UI always leaves the employee in the
approval loop.
"""
from __future__ import annotations

import re


DICTIONARY_VERSION = "AU collision shorthand v2026.1"


# Canonical product -> recognised workshop, estimating and catalogue terms.
# More specific phrases are intentionally included so they win over a shorter
# overlapping term (for example "rad support" wins over "rad").
PART_ALIASES = {
    "headlight": [
        "headlight assembly", "headlamp assembly", "head light assembly", "head lamp assembly",
        "headlight assy", "headlamp assy", "head light", "head lamp", "headlight", "headlamp",
        "h/light", "h/lamp", "h/l assy", "h/l", "hdlt", "hl assy", "hl",
    ],
    "tail light": [
        "rear combination lamp", "combination lamp", "rear lamp assembly", "tail light assembly",
        "tail lamp assembly", "rear light assembly", "rear combination light", "tail light",
        "tail lamp", "taillight", "rear lamp", "rear light", "stop tail lamp", "t/lamp", "t/l", "tl",
    ],
    "fog light": [
        "fog light assembly", "fog lamp assembly", "foglight", "fog light", "fog lamp", "f/lamp", "f/l",
    ],
    "daytime running light": [
        "daytime running lamp", "daytime running light", "day light", "drl lamp", "drl light", "drl",
    ],
    "indicator": [
        "turn signal lamp", "turn signal", "indicator lamp", "indicator light", "corner lamp",
        "corner light", "blinker", "flasher lamp", "indicator", "ind lamp", "ind",
    ],
    "radiator support": [
        "radiator support assembly", "radiator support panel", "radiator core support", "headlight support panel",
        "radiator panel", "core support", "rad support", "rad supp", "rad panel", "r/s assy", "r/s panel", "rsa",
    ],
    "radiator": [
        "engine cooling radiator", "coolant radiator", "radiator assembly", "radiator assy", "water radiator",
        "radiator", "rad assy", "rad.", "rad",
    ],
    "cooling fan": [
        "radiator cooling fan", "radiator fan assembly", "condenser fan assembly", "cooling fan assembly",
        "radiator fan", "condenser fan", "cooling fan", "thermo fan", "fan assembly", "fan assy",
        "rad fan", "cond fan", "c/fan", "fan",
    ],
    "fan shroud": ["radiator fan shroud", "cooling fan shroud", "fan cowling", "fan cowl", "fan shroud"],
    "condenser": [
        "air conditioning condenser", "air-conditioning condenser", "air con condenser", "a/c condenser",
        "ac condenser", "condenser assembly", "condenser assy", "condenser", "a/c cond", "ac cond", "cond.", "cond",
    ],
    "intercooler": ["charge air cooler", "inter cooler", "intercooler assembly", "intercooler", "i/cooler", "i/c"],
    "air conditioning compressor": [
        "air conditioning compressor", "air-conditioning compressor", "air con compressor", "a/c compressor",
        "ac compressor", "compressor assembly", "compressor assy", "a/c comp", "ac comp",
    ],
    "mirror": [
        "exterior rear view mirror", "exterior mirror assembly", "door mirror assembly", "side mirror assembly",
        "wing mirror", "door mirror", "side mirror", "exterior mirror", "mirror assembly", "mirror assy",
        "rear view mirror", "r/v mirror", "o/s mirror", "mirror",
    ],
    "front bumper": [
        "front bumper cover", "front bumper assembly", "front bar cover", "front bumper", "front bar",
        "f bumper", "f/bumper", "f bar", "f/bar", "fr bumper", "frt bumper", "fb", "buf",
    ],
    "rear bumper": [
        "rear bumper cover", "rear bumper assembly", "rear bar cover", "rear bumper", "rear bar",
        "r bumper", "r/bumper", "r bar", "r/bar", "rr bumper", "rb", "bur",
    ],
    "bumper reinforcement": [
        "bumper reinforcement bar", "bumper reinforcement", "bumper impact beam", "bumper beam",
        "reinforcement bar", "crash bar", "reo bar", "reo", "bumper rebar",
    ],
    "bonnet": ["engine hood assembly", "bonnet assembly", "bonnet panel", "engine hood", "bonnet", "hood", "bon"],
    "boot lid": [
        "luggage compartment lid", "deck lid assembly", "boot lid assembly", "trunk lid", "deck lid",
        "boot lid", "bootlid", "boot door", "dickey lid", "bl",
    ],
    "tailgate": ["liftgate assembly", "tailgate assembly", "rear hatch door", "hatchback door", "lift gate", "tail gate", "tailgate", "rear hatch", "hatch door", "t/gate", "tgate", "hd"],
    "front guard": [
        "front fender panel", "front mudguard", "front quarter panel", "front fender", "front wing",
        "front guard", "fender", "mudguard", "wing", "f guard", "f/guard", "fr guard", "fg",
    ],
    "quarter panel": [
        "rear quarter panel", "quarter panel assembly", "rear fender", "rear wing", "quarter panel",
        "rear quarter", "qtr panel", "qtr pnl", "quarter pnl", "qtr", "r/quarter",
    ],
    "guard liner": [
        "inner fender liner", "inner guard liner", "wheel arch liner", "splash shield", "splash guard",
        "guard liner", "fender liner", "inner guard", "wheel liner",
    ],
    "door": [
        "door shell assembly", "door assembly", "complete door", "door shell", "door assy", "door",
        "dlf", "dlr", "drf", "drr",
    ],
    "door skin": ["outer door panel", "door outer skin", "door skin panel", "door skin", "door panel"],
    "grille": ["radiator grille assembly", "front grille assembly", "radiator grille", "front grille", "grille assembly", "grille assy", "grille", "grill"],
    "front apron": ["front apron panel", "front valance panel", "front valance", "apron panel", "front apron", "apron", "apr"],
    "sill panel": ["rocker panel", "side sill panel", "side sill", "sill panel", "rocker", "sill"],
    "pillar": ["a pillar", "b pillar", "c pillar", "d pillar", "a post", "b post", "c post", "d post", "centre pillar", "center pillar", "pillar", "post"],
    "firewall": ["front bulkhead", "dash panel", "bulkhead panel", "fire wall", "firewall", "bulkhead"],
    "windscreen": ["front windscreen", "front windshield", "windshield glass", "windscreen glass", "windshield", "windscreen", "w/screen", "w/shield", "w/s"],
    "rear glass": ["rear windscreen", "rear windshield", "back window glass", "back glass", "rear glass", "backlite", "back light"],
    "complete engine": [
        "complete engine assembly", "complete motor assembly", "engine long motor", "engine long block",
        "complete engine", "complete motor", "engine assembly", "engine assy", "motor assembly", "motor assy",
        "long motor", "long block", "engine", "motor", "eng assy", "eng",
    ],
    "transmission": [
        "automatic transmission", "manual transmission", "transmission assembly", "gearbox assembly",
        "transmission assy", "gearbox assy", "transmission", "gear box", "gearbox", "g/box", "trans assy", "trans", "t/g",
    ],
    "steering rack": ["rack and pinion assembly", "power steering rack", "steering gear assembly", "steering rack assembly", "steering rack", "rack assembly", "rack assy", "steer rack"],
    "control arm": ["lower control arm", "upper control arm", "control arm assembly", "control arm", "wishbone", "lower arm", "upper arm", "lca", "uca"],
    "strut": ["suspension strut assembly", "macpherson strut", "front strut", "rear strut", "strut assembly", "strut assy", "strut"],
    "shock absorber": ["shock absorber assembly", "shock absorber", "shock assembly", "shock assy", "damper", "shock"],
    "driveshaft": ["constant velocity shaft", "drive shaft assembly", "driveshaft assembly", "cv axle", "cv shaft", "drive shaft", "driveshaft", "half shaft", "d/shaft"],
    "wheel hub": ["wheel hub assembly", "hub and bearing assembly", "wheel bearing hub", "hub assembly", "hub assy", "wheel hub"],
    "brake caliper": ["brake caliper assembly", "caliper assembly", "brake caliper", "caliper assy", "caliper"],
    "brake rotor": ["brake disc rotor", "brake rotor", "brake disc", "disc rotor", "rotor", "disc"],
    "brake pads": ["brake pad set", "disc pad set", "brake pads", "disc pads", "pad set", "pads"],
    "alternator": ["alternator assembly", "generator assembly", "alternator assy", "alternator", "generator", "alt"],
    "starter motor": ["starter motor assembly", "starter assembly", "starter motor", "starter assy", "starter"],
    "battery": ["vehicle battery", "starting battery", "12v battery", "battery assembly", "battery"],
    "engine control module": ["engine control module", "engine control unit", "powertrain control module", "ecu module", "ecm module", "pcm module", "ecu", "ecm", "pcm"],
    "airbag": ["supplemental restraint airbag", "air bag assembly", "airbag assembly", "air bag", "airbag", "srs bag", "srs", "ab"],
    "instrument cluster": ["instrument cluster assembly", "instrument panel cluster", "instrument cluster", "speedometer cluster", "dash cluster", "cluster", "ic"],
    "catalytic converter": ["catalytic converter assembly", "catalytic converter", "catalyst assembly", "cat converter", "cat conv", "catalyst"],
    "muffler": ["rear muffler assembly", "rear silencer", "exhaust muffler", "muffler assembly", "muffler", "silencer"],
}


SIDE_SENSITIVE = {"headlight", "tail light", "fog light", "indicator", "mirror", "front guard", "quarter panel", "door", "door skin"}


POSITION_PATTERNS = [
    ("left front", [r"\bl\s*[/.-]?\s*h\s*[/.-]?\s*f\b", r"\blhf\b", r"\blf\b", r"\bnsf\b", r"\bnear\s*side\s*front\b", r"\bpassenger(?:'s)?\s*side\s*front\b", r"\bleft\s*(?:hand\s*)?front\b"]),
    ("right front", [r"\br\s*[/.-]?\s*h\s*[/.-]?\s*f\b", r"\brhf\b", r"\brf\b", r"\bosf\b", r"\boff\s*side\s*front\b", r"\bdriver(?:'s)?\s*side\s*front\b", r"\bright\s*(?:hand\s*)?front\b"]),
    ("left rear", [r"\bl\s*[/.-]?\s*h\s*[/.-]?\s*r\b", r"\blhr\b", r"\blr\b", r"\brl\b", r"\bnsr\b", r"\bnear\s*side\s*rear\b", r"\bpassenger(?:'s)?\s*side\s*rear\b", r"\bleft\s*(?:hand\s*)?rear\b"]),
    ("right rear", [r"\br\s*[/.-]?\s*h\s*[/.-]?\s*r\b", r"\brhr\b", r"\brr\b", r"\bosr\b", r"\boff\s*side\s*rear\b", r"\bdriver(?:'s)?\s*side\s*rear\b", r"\bright\s*(?:hand\s*)?rear\b"]),
    ("left", [r"\bl\s*[/.-]?\s*h\b", r"\blh\b", r"\blft\b", r"\bleft\s*hand\b", r"\bleft\b", r"\bn\s*[/.-]?\s*s\b", r"\bp\s*[/.-]\s*s\b", r"\bnear\s*side\b", r"\bnearside\b", r"\bpassenger(?:'s)?\s*side\b", r"\bpassenger\s*side\b"]),
    ("right", [r"\br\s*[/.-]?\s*h\b", r"\brh\b", r"\brgt\b", r"\bright\s*hand\b", r"\bright\b", r"\bo\s*[/.-]?\s*s\b", r"\bd\s*[/.-]\s*s\b", r"\boff\s*side\b", r"\boffside\b", r"\bdriver(?:'s)?\s*side\b", r"\bdriver\s*side\b"]),
    ("front", [r"\bfront\b", r"\bfrt\b", r"\bfr\b", r"\bfnt\b"]),
    ("rear", [r"\brear\b", r"\brr\b"]),
]


def _alias_pattern(alias: str) -> re.Pattern:
    tokens = re.findall(r"[a-z0-9]+", alias.lower())
    body = r"[\s./_-]*".join(re.escape(token) for token in tokens)
    return re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])", re.I)


ALIAS_INDEX = sorted(
    [(alias, canonical, _alias_pattern(alias)) for canonical, aliases in PART_ALIASES.items() for alias in aliases],
    key=lambda item: (len(re.findall(r"[a-z0-9]+", item[0])), len(item[0])),
    reverse=True,
)


def _alias_confidence(alias: str, canonical: str) -> float:
    compact = re.sub(r"[^a-z0-9]", "", alias.lower())
    if alias.lower() == canonical or len(alias.split()) >= 2:
        return 0.97
    if compact in {"fan", "motor", "mirror", "wing", "post", "disc", "pads", "shock", "srs", "ic", "hd", "bl", "ab"}:
        return 0.72
    if len(compact) <= 2:
        return 0.82
    if len(compact) <= 4:
        return 0.89
    return 0.94


def _find_position(text: str) -> str | None:
    for position, patterns in POSITION_PATTERNS:
        if any(re.search(pattern, text, re.I) for pattern in patterns):
            return position
    return None


def _side(position: str | None) -> str | None:
    if not position:
        return None
    if position.startswith("left"):
        return "left"
    if position.startswith("right"):
        return "right"
    return position


def _confidence_label(value: float) -> str:
    return "High" if value >= 0.90 else "Medium" if value >= 0.75 else "Low"


def recognise_part(description: str, explicit_position: str | None = None) -> dict:
    """Recognise one requested part while preserving its original wording."""
    original = (description or "").strip()
    position_detail = _find_position(original)
    explicit = (explicit_position or "").strip().lower() or None
    position = explicit or _side(position_detail)
    matches = []
    for alias, canonical, pattern in ALIAS_INDEX:
        found = pattern.search(original)
        if found:
            matches.append((found.start(), found.end(), alias, canonical, _alias_confidence(alias, canonical)))
    matches.sort(key=lambda item: (item[4], item[1] - item[0]), reverse=True)
    best = matches[0] if matches else None
    if not best:
        fallback = re.sub(r"\b(left|right|front|rear|lh|rh|lhf|rhf|lhr|rhr|lf|rf|lr|rl)\b", "", original, flags=re.I)
        fallback = re.sub(r"\s+", " ", fallback).strip().lower()
        return {
            "original": original, "canonical": fallback or original.lower(), "category": fallback or original.lower(),
            "position": position, "position_detail": position_detail, "matched_alias": None,
            "confidence": 0.35, "confidence_percent": 35, "confidence_label": "Low",
            "review_required": True, "dictionary_version": DICTIONARY_VERSION,
            "reason": "No known shorthand or synonym matched; employee identification required.",
        }
    _, _, alias, canonical, confidence = best
    best_span = (best[0], best[1])
    distinct = {best[3]} | {item[3] for item in matches
                            if item[3] != best[3] and not (item[0] < best_span[1] and best_span[0] < item[1])}
    if len(distinct) > 1:
        confidence = max(0.55, confidence - 0.12)
    if canonical in SIDE_SENSITIVE and position:
        confidence = min(0.98, confidence + 0.08)
    if canonical in SIDE_SENSITIVE and not position:
        confidence = min(confidence, 0.78)
    prefix = position_detail or position
    if prefix and prefix.endswith("front") and canonical.startswith("front "):
        prefix = prefix[:-5].strip()
    if prefix and prefix.endswith("rear") and canonical.startswith("rear "):
        prefix = prefix[:-4].strip()
    canonical_description = f"{prefix} {canonical}" if prefix else canonical
    canonical_description = re.sub(r"\s+", " ", canonical_description).strip()
    label = _confidence_label(confidence)
    reason = f"Matched ‘{alias}’ to {canonical} using {DICTIONARY_VERSION}."
    if canonical in SIDE_SENSITIVE and not position:
        reason += " Left/right position still needs confirmation."
    if len(distinct) > 1:
        reason += " More than one product term was present, so confidence was reduced."
    return {
        "original": original, "canonical": canonical_description, "category": canonical,
        "position": position, "position_detail": position_detail, "matched_alias": alias,
        "confidence": round(confidence, 2), "confidence_percent": round(confidence * 100),
        "confidence_label": label, "review_required": confidence < 0.90,
        "dictionary_version": DICTIONARY_VERSION, "reason": reason,
    }


def _overlaps(span: tuple[int, int], accepted: list[tuple[int, int]]) -> bool:
    return any(span[0] < other[1] and other[0] < span[1] for other in accepted)


def _quantity_near(text: str, start: int, end: int) -> int:
    before = text[max(0, start - 18):start]
    after = text[end:min(len(text), end + 18)]
    patterns = [r"(?:qty\s*[:x-]?\s*|quantity\s*[:x-]?\s*|\b)(\d{1,2})\s*[x×]\s*$", r"(\d{1,2})\s*[x×]\s*$"]
    for pattern in patterns:
        match = re.search(pattern, before, re.I)
        if match:
            return min(99, max(1, int(match.group(1))))
    match = re.search(r"^\s*(?:x\s*)?(\d{1,2})\b", after, re.I)
    return min(99, max(1, int(match.group(1)))) if match else 1


def extract_parts(text: str) -> list[dict]:
    """Extract multiple non-overlapping part mentions from free-form text."""
    candidates = []
    for alias, canonical, pattern in ALIAS_INDEX:
        for match in pattern.finditer(text or ""):
            candidates.append((match.start(), match.end(), alias, canonical, _alias_confidence(alias, canonical)))
    candidates.sort(key=lambda item: (item[1] - item[0], item[4]), reverse=True)
    accepted_spans: list[tuple[int, int]] = []
    accepted = []
    seen = set()
    for start, end, alias, canonical, _ in candidates:
        if _overlaps((start, end), accepted_spans):
            continue
        source = text or ""
        before = source[:start]
        after = source[end:]
        left_matches = list(re.finditer(r"(?:,|;|\n|\+|\band\b|\bplus\b)", before, re.I))
        right_match = re.search(r"(?:,|;|\n|\+|\band\b|\bplus\b)", after, re.I)
        left = left_matches[-1].end() if left_matches else max(0, start - 24)
        right = end + (right_match.start() if right_match else min(24, len(after)))
        context = source[left:right]
        position = _side(_find_position(context))
        key = (canonical, position)
        if key in seen:
            continue
        raw_context = (text or "")[start:end]
        recognised = recognise_part(raw_context, position)
        recognised["original"] = raw_context.strip()
        recognised["quantity"] = _quantity_near(text or "", start, end)
        accepted.append((start, recognised))
        accepted_spans.append((start, end))
        seen.add(key)
    return [item for _, item in sorted(accepted, key=lambda value: value[0])]


def dictionary_stats() -> dict:
    return {
        "canonical_products": len(PART_ALIASES),
        "aliases": sum(len(items) for items in PART_ALIASES.values()),
        "version": DICTIONARY_VERSION,
    }
