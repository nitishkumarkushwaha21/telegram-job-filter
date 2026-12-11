import re

# Salary patterns are intentionally conservative. We keep the raw text so this
# parser can be upgraded later without recollecting messages.

SALARY_RE = re.compile(
    r"(?:₹|rs\.?|inr)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:-|to|–|—)\s*"
    r"([0-9]+(?:\.[0-9]+)?)\s*(lpa|lakhs?|lac|lacs?|cr|crore|k)?",
    re.I
)
SINGLE_SALARY_RE = re.compile(
    r"(?:₹|rs\.?|inr)\s*([0-9]+(?:\.[0-9]+)?)\s*(lpa|lakhs?|lac|lacs?|cr|crore|k)?",
    re.I
)
EXP_RE = re.compile(
    r"(?:(\d+(?:\.\d+)?)\s*(?:\+)?\s*(?:years?|yrs?)\s*(?:of\s*)?(?:experience|exp)?"
    r"|(\d+(?:\.\d+)?)\s*(?:-|to|–|—)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?))",
    re.I
)

ROLE_HINTS = [
    "software engineer", "software developer", "backend engineer",
    "backend developer", "java developer", "python developer",
    "full stack developer", "fullstack developer", "frontend developer",
    "frontend engineer", "senior software engineer", "sde",
    "engineering manager", "tech lead", "technical lead", "data engineer",
    "devops engineer", "qa engineer", "test engineer"
]

def _to_lpa(value: float, unit: str | None) -> float:
    u = (unit or "lpa").lower()
    if u in {"cr", "crore"}:
        return value * 100
    if u == "k":
        return value / 100
    return value

def parse_salary(text: str):
    m = SALARY_RE.search(text)
    if m:
        a, b, unit = float(m.group(1)), float(m.group(2)), m.group(3)
        return _to_lpa(a, unit), _to_lpa(b, unit)

    m = SINGLE_SALARY_RE.search(text)
    if m:
        value = _to_lpa(float(m.group(1)), m.group(2))
        return value, value
    return None, None

def parse_experience(text: str):
    m = EXP_RE.search(text)
    if not m:
        return None, None
    if m.group(2) and m.group(3):
        return float(m.group(2)), float(m.group(3))
    value = float(m.group(1))
    # "5+ years" means 5 minimum, with no known maximum.
    return value, None

def parse_role(text: str):
    low = text.lower()
    for hint in ROLE_HINTS:
        if hint in low:
            return hint
    # Fallback: first line is often the title in job channels.
    first = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return first[:200] if first else None

def parse_location(text: str):
    low = text.lower()
    for label in ["remote", "work from home", "wfh", "bangalore", "bengaluru",
                  "hyderabad", "pune", "mumbai", "delhi", "gurgaon",
                  "gurugram", "noida", "chennai"]:
        if label in low:
            return label
    return None

def parse_links(text: str):
    return ", ".join(re.findall(r"https?://\S+", text))

def parse_job(text: str):
    smin, smax = parse_salary(text)
    emin, emax = parse_experience(text)
    return {
        "salary_min_lpa": smin,
        "salary_max_lpa": smax,
        "experience_min": emin,
        "experience_max": emax,
        "role": parse_role(text),
        "location": parse_location(text),
        "links": parse_links(text),
    }
