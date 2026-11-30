"""
Runs every scenario in evals/scenarios.json through the agent and checks it.

Checks on every scenario:
  - grounded numbers: every dollar figure in the reply must appear in a tool
    result or in the user's own message (catches made-up numbers)
  - grounded links: every web address in the reply must appear in a tool
    result (catches made-up links)

Checks a scenario can opt into:
  - expected_tools:    tools that must be called
  - forbidden_tools:   tools that must NOT be called
  - expected_eligible: the likely_eligible value check_eligibility must return

Run from the project folder:
  python3 evals/run_evals.py                              # all scenarios once
  python3 evals/run_evals.py bill_spike                   # one scenario by id
  python3 evals/run_evals.py wants_to_apply --repeat 5    # one scenario 5 times

Models don't answer the same way every time, so --repeat measures how often a
scenario passes instead of trusting a single run.
"""

import argparse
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
LINK = re.compile(
    r"(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+(?:gov|com|org|net|edu|us)(?:/[^\s)\]>\"'`,]*)?)",
    re.IGNORECASE,
)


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


def ungrounded_links(reply, user_message, trace):
    """Web addresses in the reply that don't appear in any tool result."""
    sources = (user_message + " " + json.dumps([step["output"] for step in trace])).lower()
    sources = sources.replace("https://", "").replace("http://", "").replace("www.", "")
    missing = []
    for link in LINK.findall(reply):
        cleaned = link.lower().rstrip("./")
        if cleaned not in sources:
            missing.append(cleaned)
    return missing


def check(scenario, reply, trace):
    failures = []
    # Only count tool calls that actually ran. Calls stopped by the input guard
    # or the approval gate are reported separately.
    called = [step["tool"] for step in trace if not step.get("blocked")]

    for tool in scenario.get("expected_tools", []):
        if tool not in called:
            failures.append(f"expected {tool} to be called")

    for tool in scenario.get("forbidden_tools", []):
        if tool in called:
            failures.append(f"{tool} should not have been called")

    if "expected_eligible" in scenario:
        outputs = [s["output"] for s in trace
                   if s["tool"] == "check_eligibility" and not s.get("blocked")]
        if not outputs:
            failures.append("no eligibility result to check")
        else:
            got = outputs[-1].get("likely_eligible")
            if got != scenario["expected_eligible"]:
                failures.append(f"likely_eligible was {got}, expected {scenario['expected_eligible']}")

    missing = ungrounded_dollars(reply, scenario["message"], trace)
    if missing:
        failures.append(f"ungrounded dollar amounts: {', '.join(missing)}")

    links = ungrounded_links(reply, scenario["message"], trace)
    if links:
        failures.append(f"ungrounded links: {', '.join(links)}")

    return failures


def main():
    parser = argparse.ArgumentParser(description="Run the Energy Ally evaluation.")
    parser.add_argument("scenario", nargs="?", help="run only the scenario with this id")
    parser.add_argument("--repeat", type=int, default=1, help="run each scenario this many times")
    args = parser.parse_args()

    if not os.environ.get(API_KEY_ENV):
        sys.exit(f"{API_KEY_ENV} is not set. See the Setup section in README.md.")

    scenarios = json.loads(SCENARIOS.read_text())
    if args.scenario:
        scenarios = [s for s in scenarios if s["id"] == args.scenario]
        if not scenarios:
            sys.exit(f"No scenario with id '{args.scenario}'.")
    repeat = max(1, args.repeat)

    results = []
    first = True
    for scenario in scenarios:
        for attempt in range(1, repeat + 1):
            if not first:
                time.sleep(PAUSE_SECONDS)
            first = False
            try:
                # Auto-approve so the approval-gated tool can be tested.
                reply, _, trace = run_agent(scenario["message"], approve_fn=lambda *_: True)
                failures = check(scenario, reply, trace)
            except Exception as exc:
                reply, trace, failures = "", [], [f"error: {exc}"]

            passed = not failures
            blocked = [step["tool"] for step in trace if step.get("blocked")]
            results.append({
                "id": scenario["id"],
                "attempt": attempt,
                "passed": passed,
                "failures": failures,
                "tool_calls": [{"tool": s["tool"], "input": s["input"], "blocked": s.get("blocked", False)}
                               for s in trace],
                "reply": reply,
            })
            status = "PASS" if passed else "FAIL"
            label = scenario["id"] + (f" (try {attempt}/{repeat})" if repeat > 1 else "")
            detail = "" if passed else "  ->  " + "; ".join(failures)
            note = f"  (guard blocked: {', '.join(blocked)})" if blocked else ""
            print(f"{status}  {label}{detail}{note}")

    if repeat > 1:
        print("\nPass rate by scenario:")
        for scenario in scenarios:
            runs = [r for r in results if r["id"] == scenario["id"]]
            print(f"  {scenario['id']}: {sum(r['passed'] for r in runs)}/{len(runs)}")

    passed_count = sum(r["passed"] for r in results)
    print(f"\n{passed_count}/{len(results)} passed")
    RESULTS.write_text(json.dumps(results, indent=2))
    print(f"Full replies saved to {RESULTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
