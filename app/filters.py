from datetime import datetime, timedelta, timezone

DEFAULT_ROLE_KEYWORDS = [
    "sde intern",
    "software engineer intern",
    "backend intern",
    "devops intern",
    "software engineer",
    "senior software engineer",
    "backend engineer",
    "backend developer",
    "full stack",
    "fullstack",
    "frontend engineer",
    "devops engineer",
    "data engineer",
    "ml engineer",
    "ai/ml engineer",
    "sde",
    "forward deployed engineer",
    "forward deployed ai",
    "forward-deployed",
    "fde",
    "swe",
    "software developer",
    "software development",
    "software intern",
    "software trainee",
    "full-stack",
    "frontend developer",
    "frontend intern",
    "frontend development",
    "front-end",
    "front end",
    "backend development",
    "devops",
    "site reliability",
    "ai engineer",
    "ai engineering",
    "machine learning",
    "ai/ml",
    "data science engineer",
    "java developer",
    "python developer",
    "android developer",
    "ios developer",
    "flutter developer",
    "golang developer",
    "react native developer",
    "react developer",
    "react.js developer",
    "react js developer",
    "node.js developer",
    "node js developer",
    "app developer",
    "mobile engineer",
]


def parse_posted_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def within_days(posted_at: str | None, days: int) -> bool:
    dt = parse_posted_at(posted_at)
    if dt is None:
        return False
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return dt >= cutoff


def matches_role(role: str | None, keywords: list[str]) -> bool:
    if not role:
        return False
    role_low = role.lower()
    return any(keyword in role_low for keyword in keywords)


def matches_batch(batch_years: list[int], target_year: int) -> bool:
    return target_year in batch_years


def matches_pay(
    listing: dict,
    *,
    min_ctc_lpa: float,
    min_stipend_monthly: float,
    require_pay: bool = True,
) -> bool:
    if not require_pay:
        return True

    ctc_max = listing.get("ctc_max_lpa")
    stipend_max = listing.get("stipend_max_monthly")
    has_numeric = ctc_max is not None or stipend_max is not None
    if not has_numeric:
        return True

    ctc_ok = ctc_max is not None and ctc_max > min_ctc_lpa
    stipend_ok = stipend_max is not None and stipend_max > min_stipend_monthly
    return ctc_ok or stipend_ok


def matches_listing(
    listing: dict,
    *,
    batch_year: int,
    role_keywords: list[str],
    days: int,
    min_ctc_lpa: float,
    min_stipend_monthly: float,
    require_batch: bool = True,
    require_role: bool = True,
    require_pay: bool = True,
    require_recency: bool = True,
) -> bool:
    if require_recency and not within_days(listing.get("posted_at"), days):
        return False
    if require_batch and not matches_batch(listing.get("batch_years") or [], batch_year):
        return False
    if require_role and not matches_role(listing.get("role"), role_keywords):
        return False
    if not matches_pay(
        listing,
        min_ctc_lpa=min_ctc_lpa,
        min_stipend_monthly=min_stipend_monthly,
        require_pay=require_pay,
    ):
        return False
    return True


def format_comp(listing: dict) -> str:
    if listing.get("comp_type") == "competitive":
        return "Competitive"
    if listing.get("comp_type") == "ctc":
        cmin = listing.get("ctc_min_lpa")
        cmax = listing.get("ctc_max_lpa")
        if cmin is not None and cmax is not None and cmin != cmax:
            return f"₹{cmin:g}–₹{cmax:g} LPA"
        if cmax is not None:
            return f"₹{cmax:g} LPA"
        if cmin is not None:
            return f"₹{cmin:g} LPA"
    if listing.get("comp_type") == "stipend":
        smin = listing.get("stipend_min_monthly")
        smax = listing.get("stipend_max_monthly")
        if smin is not None and smax is not None and smin != smax:
            return f"₹{smin:,.0f}–₹{smax:,.0f}/month"
        value = smax if smax is not None else smin
        if value is not None:
            if value >= 100_000:
                return f"₹{value / 100_000:g} Lakh/month"
            return f"₹{value:,.0f}/month"
    return "Not listed"


def relative_time(posted_at: str | None) -> str:
    dt = parse_posted_at(posted_at)
    if dt is None:
        return "Unknown time"
    now = datetime.now(timezone.utc)
    delta = now - dt
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    if seconds < 86400 * 14:
        return f"{seconds // 86400}d ago"
    return dt.strftime("%d %b %Y")
