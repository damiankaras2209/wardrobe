"""One vocabulary for worker predictions, corrections and garment proportions."""
from starlette.exceptions import HTTPException

HEMS = ["mini", "knee", "midi", "maxi"]
LEGS = ["short", "knee", "cropped", "ankle", "full"]
TOPS = ["cropped", "waist", "hip", "longline"]
TYPES = {
    **{t: ("top", TOPS) for t in ("T-shirt", "shirt", "blouse", "sweater", "hoodie", "tank top", "cardigan")},
    **{t: ("outerwear", TOPS + ["knee", "midi", "maxi"]) for t in ("coat", "trench coat", "jacket", "blazer", "puffer jacket")},
    **{t: ("bottom", LEGS) for t in ("jeans", "trousers", "leggings", "shorts")},
    "skirt": ("bottom", HEMS), "dress": ("one-piece", HEMS), "jumpsuit": ("one-piece", LEGS),
}
PATTERNS = ["solid", "polka dots", "stripes", "floral", "plaid", "graphic", "other"]
DETAILS = ("garment_type", "garment_length", "pattern", "length_cm")
SCHEMA = {"types": TYPES, "patterns": PATTERNS}


def details(data, category, old=None):
    old = dict(old or {})
    same_category = category == old.get("category")
    kind = data.get("garment_type", old.get("garment_type") if same_category else "") or ""
    if not isinstance(kind, str) or (kind and (kind not in TYPES or TYPES[kind][0] != category)):
        raise HTTPException(400, "Garment type does not match the category.")
    length = data.get("garment_length", old.get("garment_length") if kind == old.get("garment_type") else "") or ""
    if length and (not kind or length not in TYPES[kind][1]):
        raise HTTPException(400, "Choose a length for this garment type.")
    pattern = data.get("pattern", old.get("pattern")) or ""
    if pattern and pattern not in PATTERNS:
        raise HTTPException(400, "Unknown pattern.")
    cm = data.get("length_cm", old.get("length_cm"))
    if cm in (None, ""):
        cm = None
    else:
        try:
            cm = float(cm)
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(400, "Enter a length in centimetres.")
        if not 1 <= cm <= 300:
            raise HTTPException(400, "Length must be between 1 and 300 cm.")
    return dict(garment_type=kind, garment_length=length, pattern=pattern, length_cm=cm)


def store(conn, iid, values):
    conn.execute("UPDATE items SET garment_type=?,garment_length=?,pattern=?,length_cm=? WHERE id=?",
                 (*(values[k] for k in DETAILS), iid))
