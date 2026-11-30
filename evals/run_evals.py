"""
Runs every scenario in evals/scenarios.json through the agent and checks it.

Checks on every scenario:
  - grounded numbers: every dollar figure in the reply must appear in a tool
    result or in the user's own message (catches made-up numbers)

Checks a scenario can opt into:
  - expected_tools:    tools that must be called
  - forbidden_tools:   tools that must NOT be called
  - expected_eligible: the likely_eligible value check_eligibility must return

Run from the project folder:
  python3 evals/run_evals.py              # all scenarios
  python3 evals/run_evals.py bill_spike   # one scenario by id
"""

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import API_KEY_ENV, run_agent  # noqa: E402

SCENARIOS = ROOT / "evals" / "scenarios.json"
RESULTS = ROOT / "evals" / "results.json"

# Free tiers limit requests per minute, so wait a few seconds between scenarios.
PAUSE_SECONDS = 5

DOLLAR = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _to_float(text):
    return float(text.replace(",", ""))


def ungrounded_dollars(reply, user_message, trace):
    """Dollar amounts in the reply that no tool result or user input supports."""
    sources = user_message + " " + json.dumps([step["output"] for step in trace])
    known = {_to_float(n) for n in NUMBER.findall(sources)}
    missing = []
    for amount in DOLLAR.findall(reply):
        value = _to_float(amount)
        # Allow rounding to the nearest dollar (e.g. $213.47 reported as $213).
        if not any(abs(value - k) <= 1 for k in known):
            missing.append(f"${amount}")
    return missing


def check(scenario, reply, trace):
    failures = []
    called = [step["tool"] for step in trace]

    for tool in scenario.get("expected_tools", []):
        if tool not in called:
            failures.append(f"expected {tool} to be called")

    for tool in scenario.get("forbidden_tools", []):
        if tool in called:
            failures.append(f"{tool} should not have been called")

    if "expected_eligible" in scenario:
        outputs = [s["output"] for s in trace if s["tool"] == "check_eligibility"]
        if not outputs:
            failures.append("no eligibility result to check")
        else:
            got = outputs[-1].get("likely_eligible")
            if got != scenario["expected_eligible"]:
                failures.append(f"likely_eligible was {got}, expected {scenario['expected_eligible']}")

    missing = ungrounded_dollars(reply, scenario["message"], trace)
    if missing:
        failures.append(f"ungrounded dollar amounts: {', '.join(missing)}")

    return failures


def main():
    if not os.environ.get(API_KEY_ENV):
        sys.exit(f"{API_KEY_ENV} is not set. See the Setup section in README.md.")

    scenarios = json.loads(SCENARIOS.read_text())
    only = sys.argv[1] if len(sys.argv) > 1 else None
    if only:
        scenarios = [s for s in scenarios if s["id"] == only]
        if not scenarios:
            sys.exit(f"No scenario with id '{only}'.")

    results = []
    for i, scenario in enumerate(scenarios):
        if i > 0:
            time.sleep(PAUSE_SECONDS)
        try:
            # Auto-approve so the approval-gated tool can be tested.
            reply, _, trace = run_agent(scenario["message"], approve_fn=lambda *_: True)
            failures = check(scenario, reply, trace)
        except Exception as exc:
            reply, trace, failures = "", [], [f"error: {exc}"]

        passed = not failures
        results.append({
            "id": scenario["id"],
            "passed": passed,
            "failures": failures,
            "tools_called": [step["tool"] for step in trace],
            "reply": reply,
        })
        status = "PASS" if passed else "FAIL"
        detail = "" if passed else "  ->  " + "; ".join(failures)
        print(f"{status}  {scenario['id']}{detail}")

    passed_count = sum(r["passed"] for r in results)
    print(f"\n{passed_count}/{len(results)} passed")
    RESULTS.write_text(json.dumps(results, indent=2))
    print(f"Full replies saved to {RESULTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
