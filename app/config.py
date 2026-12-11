import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

def _int(name: str, default: int = 0) -> int:
    try:
        return int(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default

def _float(name: str, default: float = 0) -> float:
    try:
        return float(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default

API_ID = _int("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH", "").strip()
SESSION = os.getenv("TELEGRAM_SESSION", "job_filter_session").strip()
CHANNEL = os.getenv("TELEGRAM_CHANNEL", "").strip()
DB_PATH = Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "jobs.db")))

MIN_SALARY = _float("MIN_SALARY_LPA", 0)
MAX_SALARY = _float("MAX_SALARY_LPA", 0)
MIN_EXP = _float("MIN_EXPERIENCE_YEARS", 0)
MAX_EXP = _float("MAX_EXPERIENCE_YEARS", 0)
ROLES = [x.strip().lower() for x in os.getenv("ROLES", "").split(",") if x.strip()]

TARGET_BATCH = _int("TARGET_BATCH", 2026)
MIN_CTC_LPA = _float("MIN_CTC_LPA", 10)
MIN_STIPEND_MONTHLY = _float("MIN_STIPEND_MONTHLY", 50000)
DEFAULT_DAYS = _int("DEFAULT_DAYS", 2)
MAX_DAYS = _int("MAX_DAYS", 14)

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
ROLE_KEYWORDS = [
    x.strip().lower()
    for x in os.getenv("ROLE_KEYWORDS", ",".join(DEFAULT_ROLE_KEYWORDS)).split(",")
    if x.strip()
]

TEMPLATES_DIR = BASE_DIR / "app" / "templates"
STATIC_DIR = BASE_DIR / "app" / "static"
DOWNLOADS_DIR = Path(os.getenv("DOWNLOADS_PATH", str(BASE_DIR / "downloads")))

DB_PATH.parent.mkdir(parents=True, exist_ok=True)
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

if not API_ID or not API_HASH:
    pass
