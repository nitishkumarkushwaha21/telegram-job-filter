import json
import re

COMPANY_RE = re.compile(r"^Company\s*-\s*(.+)$", re.I | re.M)
ROLE_RE = re.compile(r"^Role\s*-\s*(.+)$", re.I | re.M)
BATCH_RE = re.compile(r"^Batch\s*-\s*(.+)$", re.I | re.M)
LOCATION_RE = re.compile(r"^Location\s*-\s*(.+)$", re.I | re.M)
PAY_LINE_RE = re.compile(
    r"^(CTC|Salary|Package|Stipend)\s*[-:]\s*(.+)$",
    re.I | re.M,
)
COMPETITIVE_RE = re.compile(
    r"^(?:₹|rs\.?|inr)?\s*(?:competitive|negotiable|as per industry|best in industry)\b",
    re.I,
)
AMOUNT_RE = re.compile(
    r"(?:₹|rs\.?|inr)?\s*"
    r"([0-9]{1,3}(?:,[0-9]{2,3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?)\s*"
    r"(lpa|lakhs?|lacs?|crores?|cr|k)?",
    re.I,
)
MONTHLY_RE = re.compile(r"(?:/\s*mo(?:nth)?\b|per\s*month|\bmonthly\b)", re.I)
ANNUAL_RE = re.compile(r"(?:\bLPA\b|per\s*annum|per\s*year|/year|\bp\.?\s*a\.?\b)", re.I)
URL_RE = re.compile(r"https?://\S+", re.I)
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
NUMBERED_SPLIT_RE = re.compile(r"(?=\n\d+\)\s*Company\s*-)", re.I)
COMPANY_SPLIT_RE = re.compile(r"(?=\nCompany\s*-)", re.I)
ALERT_LINE_RE = re.compile(r"^[🚨🔥].*Referral Alert.*$", re.I | re.M)


def _num(value: str) -> float:
    return float(value.replace(",", "").strip())


def _norm_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    u = unit.lower()
    if u in {"lakh", "lakhs", "lac", "lacs"}:
        return "lakh"
    if u in {"crore", "crores", "cr"}:
        return "crore"
    if u == "lpa":
        return "lpa"
    if u == "k":
        return "k"
    return u


def _to_lpa(value: float, unit: str | None) -> float:
    u = _norm_unit(unit)
    if u == "crore":
        return value * 100
    if u == "k":
        return value / 100
    return value


def _to_monthly(value: float, unit: str | None) -> float:
    u = _norm_unit(unit)
    if u == "lakh":
        return value * 100_000
    if u == "k":
        return value * 1_000
    if u == "crore":
        return value * 10_000_000
    return value


def _empty_comp() -> dict:
    return {
        "comp_type": None,
        "ctc_min_lpa": None,
        "ctc_max_lpa": None,
        "stipend_min_monthly": None,
        "stipend_max_monthly": None,
    }


def _extract_amounts(value: str) -> list[tuple[float, str | None]]:
    amounts = []
    for match in AMOUNT_RE.finditer(value):
        amounts.append((_num(match.group(1)), _norm_unit(match.group(2))))
    if not amounts:
        return []
    fill = None
    for _, unit in reversed(amounts):
        if unit:
            fill = unit
            break
    return [(num, unit or fill) for num, unit in amounts]


def _is_monthly_pay(label: str, value: str, amounts: list[tuple[float, str | None]]) -> bool:
    if MONTHLY_RE.search(value):
        return True
    if ANNUAL_RE.search(value):
        return False
    units = {unit for _, unit in amounts if unit}
    if units & {"lpa", "crore"}:
        return False
    if "lakh" in units:
        return False
    if not units:
        if amounts and max(num for num, _ in amounts) >= 1000:
            return True
        return label.lower() == "stipend"
    return False


def _parse_pay_value(label: str, raw_value: str) -> dict:
    result = _empty_comp()
    value = re.sub(r"\([^)]*\)", " ", raw_value).strip()
    if not value:
        result["comp_type"] = "unlisted"
        return result
    if COMPETITIVE_RE.search(value):
        result["comp_type"] = "competitive"
        return result

    amounts = _extract_amounts(value)
    if not amounts:
        result["comp_type"] = "unlisted"
        return result

    if _is_monthly_pay(label, value, amounts):
        converted = [_to_monthly(num, unit) for num, unit in amounts]
        result["comp_type"] = "stipend"
        result["stipend_min_monthly"] = min(converted)
        result["stipend_max_monthly"] = max(converted)
        return result

    converted = [_to_lpa(num, unit) for num, unit in amounts]
    result["comp_type"] = "ctc"
    result["ctc_min_lpa"] = min(converted)
    result["ctc_max_lpa"] = max(converted)
    return result


def _parse_batch_years(raw: str | None) -> list[int]:
    if not raw:
        return []
    years = []
    for token in re.split(r"[/,&\s]+", raw):
        token = token.strip()
        if re.fullmatch(r"20\d{2}", token):
            years.append(int(token))
        elif token.isdigit() and len(token) == 4:
            years.append(int(token))
    return sorted(set(years))


def _section(text: str, heading: str) -> str:
    pattern = re.compile(
        rf"^{heading}\s*\n(.*?)(?=\n(?:Requirements|Responsibilities|Preferred Skills|"
        rf"Additional Details|How to Apply|Apply Link|\d+\)\s*Company\s*-|\nCompany\s*-|\Z))",
        re.I | re.M | re.S,
    )
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def _apply_section(text: str) -> str:
    match = re.search(
        r"(?:How to Apply|Apply Link)\s*:?\s*(.*)$",
        text,
        re.I | re.S,
    )
    return match.group(1).strip() if match else ""


def _parse_comp(text: str) -> dict:
    competitive = False
    for match in PAY_LINE_RE.finditer(text or ""):
        parsed = _parse_pay_value(match.group(1), match.group(2))
        if parsed.get("ctc_max_lpa") is not None or parsed.get("stipend_max_monthly") is not None:
            return parsed
        if parsed.get("comp_type") == "competitive":
            competitive = True

    result = _empty_comp()
    result["comp_type"] = "competitive" if competitive else "unlisted"
    return result


def _clean_block(text: str) -> str:
    text = ALERT_LINE_RE.sub("", text).strip()
    text = re.sub(r"^\d+\)\s*", "", text, count=1)
    return text.strip()


def split_listings(text: str) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []

    if re.search(r"^\d+\)\s*Company\s*-|\n\d+\)\s*Company\s*-", text, re.I):
        blocks = NUMBERED_SPLIT_RE.split(text)
        blocks = [_clean_block(b) for b in blocks if re.search(r"Company\s*-", b, re.I)]
        if blocks:
            return blocks

    if re.search(r"^Company\s*-|\nCompany\s*-", text, re.I):
        blocks = COMPANY_SPLIT_RE.split(text)
        blocks = [_clean_block(b) for b in blocks if re.search(r"Company\s*-", b, re.I)]
        if blocks:
            return blocks

    return [_clean_block(text)]


def _first_group(pattern: re.Pattern, text: str) -> str:
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def parse_listing_block(raw_text: str, *, posted_at: str | None = None, message_id: int | None = None) -> dict:
    company = _first_group(COMPANY_RE, raw_text)
    role = _first_group(ROLE_RE, raw_text)
    batch_raw = _first_group(BATCH_RE, raw_text)
    location = _first_group(LOCATION_RE, raw_text)

    apply_text = _apply_section(raw_text)
    urls = URL_RE.findall(apply_text) or URL_RE.findall(raw_text)
    emails = EMAIL_RE.findall(apply_text) or EMAIL_RE.findall(raw_text)

    listing = {
        "posted_at": posted_at,
        "message_id": message_id,
        "company": company or None,
        "role": role or None,
        "batch_years": _parse_batch_years(batch_raw),
        "location": location or None,
        "apply_url": urls[0] if urls else None,
        "apply_email": emails[0] if emails else None,
        "requirements": _section(raw_text, "Requirements"),
        "responsibilities": _section(raw_text, "Responsibilities"),
        "raw_text": raw_text.strip(),
        **_parse_comp(raw_text),
    }
    return listing


def parse_post_listings(text: str, *, posted_at: str | None = None, message_id: int | None = None) -> list[dict]:
    blocks = split_listings(text)
    return [parse_listing_block(block, posted_at=posted_at, message_id=message_id) for block in blocks]


def batch_years_to_json(years: list[int]) -> str:
    return json.dumps(years)


def batch_years_from_json(raw: str | None) -> list[int]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [int(x) for x in data]
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
