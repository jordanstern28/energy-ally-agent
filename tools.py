"""
Tools the Energy Ally agent can call.

Each tool is a plain Python function that returns a dict. The language model
never does eligibility logic or bill math itself: it calls these functions and
explains the results. That keeps every number grounded in data, and it means
each tool can be tested on its own without calling the model.
"""

import calendar
import csv
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
DB_PATH = ROOT / "energy_ally.db"
USAGE_CSV = ROOT / "data" / "sample_usage.csv"
DOCS_DIR = ROOT / "docs"

INCOME_SOURCE = (
    "Maryland DHS Office of Home Energy Programs, FY27 income limits: "
    "https://dhs.maryland.gov/office-of-home-energy-programs/apply-energy-assistance/"
)

# ASSUMPTION: all-in residential price per kWh (supply + delivery).
# Replace with the rate from a current BGE bill and note the source in the README.
ASSUMED_RATE_PER_KWH = 0.20

# A projected bill 25% or more above the recent average counts as a spike.
SPIKE_THRESHOLD = 1.25

SCREENING_NOTE = (
    "This is a screening estimate only. OHEP makes the final eligibility decision "
    "based on gross household income from the last 30 days."
)


# ---------------------------------------------------------------------------
# Tool 1: check_eligibility
# ---------------------------------------------------------------------------
def check_eligibility(household_size, income=None, period=None):
    """Compare a household's income to the OHEP limit for its size (SQL lookup)."""
    if income is None or period is None:
        return {"error": "Need income and whether it is monthly or annual. Ask the user; do not guess."}
    period = str(period).strip().lower()
    if period not in ("monthly", "annual"):
        return {"error": "period must be 'monthly' or 'annual'."}

    try:
        household_size = int(household_size)
    except (TypeError, ValueError):
        return {"error": "household_size must be a whole number."}
    if household_size < 1:
        return {"error": "household_size must be 1 or more."}

    converted = period == "annual"
    monthly_income = float(income) / 12 if converted else float(income)
    if monthly_income < 0:
        return {"error": "Income cannot be negative."}

    if not DB_PATH.exists():
        from setup_db import build_db
        build_db()

    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT max_monthly_income FROM income_limits WHERE household_size = ?",
        (household_size,),
    ).fetchone()
    conn.close()

    if row is None:
        return {
            "household_size": household_size,
            "likely_eligible": None,
            "message": "No published limit for this household size. "
                       "The user should contact their local OHEP office.",
            "source": INCOME_SOURCE,
        }

    limit = row[0]
    eligible = monthly_income <= limit
    note = SCREENING_NOTE
    if converted:
        note += " Monthly income was estimated as annual income divided by 12."

    result = {
        "household_size": household_size,
        "monthly_income_used": round(monthly_income, 2),
        "monthly_income_limit": limit,
        "likely_eligible": eligible,
        "programs_to_apply_for": ["MEAP", "EUSP"] if eligible else [],
        "note": note,
        "source": INCOME_SOURCE,
    }
    if eligible:
        result["arrearage_note"] = (
            "If the household has a past-due balance, it may also qualify for "
            "arrearage (past-due bill) help. Use search_programs for details."
        )
    return result


# ---------------------------------------------------------------------------
# Tool 2: estimate_bill
# ---------------------------------------------------------------------------
def estimate_bill():
    """Project this month's bill from hourly usage so far and flag spikes."""
    if not USAGE_CSV.exists():
        return {"error": "No usage data found. Run generate_usage.py first."}

    kwh_by_month = defaultdict(float)
    hours_by_month = Counter()
    kwh_by_hour_current = defaultdict(list)
    readings = []

    with open(USAGE_CSV, newline="") as f:
        for row in csv.DictReader(f):
            readings.append((datetime.fromisoformat(row["timestamp"]), float(row["kwh"])))
    if not readings:
        return {"error": "Usage file is empty."}

    last_ts = max(ts for ts, _ in readings)
    current = (last_ts.year, last_ts.month)

    for ts, kwh in readings:
        key = (ts.year, ts.month)
        kwh_by_month[key] += kwh
        hours_by_month[key] += 1
        if key == current:
            kwh_by_hour_current[ts.hour].append(kwh)

    hours_in_month = calendar.monthrange(*current)[1] * 24
    kwh_so_far = kwh_by_month[current]
    projected_kwh = kwh_so_far / hours_by_month[current] * hours_in_month
    projected_bill = projected_kwh * ASSUMED_RATE_PER_KWH

    def label(key):
        return f"{calendar.month_name[key[1]]} {key[0]}"

    prior = sorted(k for k in kwh_by_month if k != current)[-3:]
    recent = [
        {"month": label(k), "kwh": round(kwh_by_month[k]),
         "bill": round(kwh_by_month[k] * ASSUMED_RATE_PER_KWH, 2)}
        for k in prior
    ]

    busiest = sorted(
        kwh_by_hour_current,
        key=lambda h: sum(kwh_by_hour_current[h]) / len(kwh_by_hour_current[h]),
        reverse=True,
    )[:3]

    result = {
        "as_of": last_ts.strftime("%Y-%m-%d"),
        "month": label(current),
        "kwh_so_far": round(kwh_so_far),
        "projected_kwh": round(projected_kwh),
        "projected_bill": round(projected_bill, 2),
        "rate_per_kwh_assumed": ASSUMED_RATE_PER_KWH,
        "recent_months": recent,
        "highest_usage_hours": [datetime(2000, 1, 1, h).strftime("%I %p").lstrip("0") for h in busiest],
        "note": "Estimate from usage so far and an assumed rate. The real bill also "
                "includes fixed charges and taxes.",
    }

    if prior:
        avg_kwh = sum(kwh_by_month[k] for k in prior) / len(prior)
        ratio = projected_kwh / avg_kwh
        result["average_recent_bill"] = round(avg_kwh * ASSUMED_RATE_PER_KWH, 2)
        result["percent_vs_recent_average"] = round((ratio - 1) * 100)
        result["spike_alert"] = ratio >= SPIKE_THRESHOLD

    return result


# ---------------------------------------------------------------------------
# Tool 3: search_programs
# ---------------------------------------------------------------------------
STOPWORDS = {
    "a", "an", "and", "are", "can", "do", "does", "for", "how", "i", "if", "in",
    "is", "it", "me", "my", "of", "on", "or", "the", "to", "what", "who", "with",
    "we", "you", "your", "about", "get", "program",
}


def _tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower())
            if w not in STOPWORDS and len(w) > 1]


def search_programs(query, top_k=3):
    """Keyword search over the program summaries in docs/."""
    docs = sorted(DOCS_DIR.glob("*.txt"))
    if not docs:
        return {"results": [], "message": "No program documents found in docs/."}

    query_terms = set(_tokens(query))
    if not query_terms:
        return {"results": [], "message": "The query had no searchable words."}

    top_k = max(1, min(int(top_k), 5))
    scored = []
    for path in docs:
        text = path.read_text(encoding="utf-8")
        counts = Counter(_tokens(text))
        title_terms = set(_tokens(path.stem.replace("_", " ")))
        # Body matches count once each; a match in the file name counts extra.
        score = sum(counts[t] for t in query_terms) + 5 * len(query_terms & title_terms)
        if score > 0:
            scored.append((score, path.name, text))

    if not scored:
        return {
            "results": [],
            "message": "No matching documents. Tell the user you don't have that "
                       "information and point them to the official program website.",
        }

    scored.sort(key=lambda item: item[0], reverse=True)
    return {
        "results": [
            {"document": name, "score": score, "text": text[:2000]}
            for score, name, text in scored[:top_k]
        ]
    }


# ---------------------------------------------------------------------------
# Tool 4: prepare_application  (requires human approval; see agent.py)
# ---------------------------------------------------------------------------
APPLICATION_SOURCE = (
    "https://dhs.maryland.gov/office-of-home-energy-programs/apply-energy-assistance/"
)


def prepare_application(programs, household_size):
    """Build an application checklist. Never submits anything."""
    return {
        "programs": programs,
        "household_size": household_size,
        "documents_to_gather": [
            "Photo ID for the applicant",
            "Proof of residency",
            "Social Security cards for everyone in the household",
            "Proof of gross income for the last 30 days",
            "A recent utility bill and heating bill",
        ],
        "ways_to_apply": [
            "Online at benefits.maryland.gov",
            "By mail or at a local office drop box using form DHS-FIA-9780",
            "By phone at 1-800-332-6347",
            "In person at a local OHEP office (find yours at "
            "https://dhs.maryland.gov/office-of-home-energy-programs/local-home-energy-program-office/)",
        ],
        "check_status": "myohepstatus.maryland.gov",
        "reminder": "Energy Ally does not submit applications. The user applies "
                    "through one of the options above.",
        "source": APPLICATION_SOURCE,
    }


# ---------------------------------------------------------------------------
# Tool schemas (what the model sees) and a safe dispatcher
# ---------------------------------------------------------------------------
TOOL_SCHEMAS = [
    {
        "name": "check_eligibility",
        "description": (
            "Screens whether a Maryland household is likely income-eligible for "
            "OHEP energy assistance (MEAP and EUSP). Requires household size, gross "
            "income, and whether that income is monthly or annual. Only call this "
            "when the user has given all of them; never fill in assumed values."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "household_size": {"type": "integer", "description": "Number of people in the household, as the user stated it."},
                "income": {"type": "number", "description": "Gross household income in dollars, exactly as the user stated it."},
                "period": {"type": "string", "enum": ["monthly", "annual"], "description": "Whether the income the user stated is per month or per year."},
            },
            "required": ["household_size", "income", "period"],
        },
    },
    {
        "name": "estimate_bill",
        "description": (
            "Reads the user's connected hourly smart-meter usage (a synthetic sample "
            "in this prototype), projects this month's bill, compares it to recent "
            "months, flags spikes, and reports the highest-usage hours of the day."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "search_programs",
        "description": (
            "Searches Energy Ally's library of Maryland energy assistance program "
            "summaries. Use for any question about what a program is, who it helps, "
            "how to apply, or benefit details. Answer only from the returned text."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search words, e.g. 'EUSP electric bill help'."},
                "top_k": {"type": "integer", "description": "How many documents to return (1-5). Default 3."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "prepare_application",
        "description": (
            "Prepares an application checklist and the ways to apply for OHEP "
            "programs. Call it in the same turn the user says they want to apply. "
            "The app shows the user its own approval prompt before this runs, so "
            "do not ask for permission in chat."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "programs": {"type": "array", "items": {"type": "string"}, "description": "Programs to apply for, e.g. ['MEAP', 'EUSP']."},
                "household_size": {"type": "integer"},
            },
            "required": ["programs", "household_size"],
        },
    },
]

TOOLS = {
    "check_eligibility": check_eligibility,
    "estimate_bill": estimate_bill,
    "search_programs": search_programs,
    "prepare_application": prepare_application,
}


def run_tool(name, tool_input):
    """Run a tool by name. Errors come back as data so the agent can recover."""
    func = TOOLS.get(name)
    if func is None:
        return {"error": f"Unknown tool: {name}"}
    try:
        return func(**tool_input)
    except TypeError as exc:
        return {"error": f"Bad arguments for {name}: {exc}"}
    except Exception as exc:  # keep the conversation alive on unexpected failures
        return {"error": f"{name} failed: {exc}"}
