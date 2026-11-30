"""
Energy Ally agent: one LLM agent with four tools and a human approval gate.

How a turn works:
  1. Send the conversation and tool list to the model.
  2. If the model asks to use tools, run them and send the results back.
  3. Repeat until the model replies with plain text (or MAX_STEPS is hit).

The agent uses the OpenAI-compatible chat format, pointed at Google's Gemini
API (which has a free tier). To switch providers, change BASE_URL, MODEL, and
API_KEY_ENV below; the rest of the code stays the same.

Run:  python3 agent.py
"""

import json
import os
import re
import sys

import openai

from tools import TOOL_SCHEMAS, run_tool

# --- Provider settings -------------------------------------------------------
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
API_KEY_ENV = "GEMINI_API_KEY"
# Check which models have free-tier limits on the Rate Limit page in Google AI
# Studio. If you hit the daily cap, switch to another model listed there.
MODEL = "gemini-3.1-flash-lite"
# -----------------------------------------------------------------------------

MAX_STEPS = 8  # safety limit on tool-call rounds per user message

# Tools that must be approved by the human before they run. The gate lives in
# code, so the model cannot skip it even if it ignores the system prompt.
NEEDS_APPROVAL = {"prepare_application"}

SYSTEM_PROMPT = """You are Energy Ally, an assistant that helps Maryland households understand their electricity bills and find energy assistance programs.

Rules:
1. For any eligibility question, call check_eligibility. Never decide eligibility yourself.
2. check_eligibility needs household size and income. If either is missing, ask the user for it. Never guess or assume a value.
3. Say "likely eligible" or "likely not eligible", never a final yes or no. OHEP makes the final decision.
4. Every number you state (income limits, bill estimates, benefit amounts) must come from a tool result or from the user. If no tool gave you a number, do not state one. Say you don't know and point the user to the official source.
5. Only share website links, phone numbers, and form numbers that appear word for word in a tool result. Never build, shorten, or guess a link.
6. For questions about what a program is or how it works, call search_programs and answer only from what it returns.
7. For questions about a high or rising bill, call estimate_bill.
8. Call prepare_application as soon as the user says they want to apply. Do not ask for confirmation in chat first; the app asks the user to approve it before it runs.
9. Never ask for Social Security numbers, account numbers, or passwords.
10. If a question is not about home energy costs or assistance, say briefly that you can only help with energy bills and assistance programs.

Keep answers short, warm, and in plain language. Write plain text for a terminal: no markdown, no asterisks or bold, and use simple dashes for lists. End with one clear next step."""


def _to_chat_tools(schemas):
    """Convert the tool schemas in tools.py to the OpenAI-compatible format."""
    converted = []
    for schema in schemas:
        function = {"name": schema["name"], "description": schema["description"]}
        # Some providers reject an empty parameter object, so tools that take
        # no arguments (like estimate_bill) leave "parameters" out entirely.
        if schema["input_schema"].get("properties"):
            function["parameters"] = schema["input_schema"]
        converted.append({"type": "function", "function": function})
    return converted


CHAT_TOOLS = _to_chat_tools(TOOL_SCHEMAS)


# --- Input guard ---------------------------------------------------------
# The prompt tells the model never to guess household size or income, but in
# testing it sometimes did anyway. This check enforces the rule in code:
# check_eligibility only runs if both values actually appear in something the
# user said. It is deliberately strict. It may make the agent ask a question it
# didn't strictly need to, but it can't let the agent run on a guessed number.
NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}
LIVES_ALONE = ("alone", "just me", "only me", "by myself", "single person", "one person")


def _user_text(convo):
    return " ".join(m["content"] for m in convo
                    if m.get("role") == "user" and isinstance(m.get("content"), str)).lower()


def household_size_mentioned(size, user_text):
    try:
        size = int(size)
    except (TypeError, ValueError):
        return False
    if size == 1 and any(phrase in user_text for phrase in LIVES_ALONE):
        return True
    numbers = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", user_text)}
    words = {NUMBER_WORDS[w] for w in re.findall(r"[a-z]+", user_text) if w in NUMBER_WORDS}
    return size in numbers or size in words


def eligibility_input_problem(args, user_text):
    """Return an error message if an eligibility input isn't from the user, else None."""
    if not household_size_mentioned(args.get("household_size"), user_text):
        return ("The user has not said how many people live in their household. "
                "Ask them; do not assume a number.")
    amount = args.get("income")
    if amount is None:
        return "The user has not said their income. Ask them; do not assume a number."
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return "Income must be a number the user stated."
    said = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", user_text)}
    if not any(abs(amount - n) <= 1 for n in said):
        return ("Pass the income exactly as the user stated it, with period set to monthly "
                "or annual. If they haven't said it, ask them.")
    return None
# -----------------------------------------------------------------------------


def make_client():
    # max_retries makes the library wait and retry on rate-limit errors,
    # which matters on a free tier.
    return openai.OpenAI(api_key=os.environ.get(API_KEY_ENV), base_url=BASE_URL, max_retries=2, timeout=60)


def run_agent(user_message, history=None, approve_fn=None, client=None):
    """Run one user turn. Returns (reply_text, updated_history, trace).

    trace is a list of {"tool", "input", "output"} dicts, used for the demo
    printout and by the evaluation script.
    """
    client = client or make_client()
    approve_fn = approve_fn or (lambda name, args: False)
    history = list(history or [])
    convo = history + [{"role": "user", "content": user_message}]
    trace = []

    for _ in range(MAX_STEPS):
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}] + convo,
            tools=CHAT_TOOLS,
        )
        message = response.choices[0].message

        if not message.tool_calls:
            reply = (message.content or "").strip()
            convo.append({"role": "assistant", "content": reply})
            return reply, convo, trace

        # Keep the tool calls exactly as returned (including any extra fields
        # the provider adds), so the model can follow its own earlier steps.
        convo.append({
            "role": "assistant",
            "content": message.content,
            "tool_calls": [call.model_dump(exclude_none=True) for call in message.tool_calls],
        })

        for call in message.tool_calls:
            name = call.function.name
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = None

            blocked = True
            if args is None:
                output = {"error": "Tool arguments were not valid JSON. Try again."}
                args = {}
            elif name == "check_eligibility" and eligibility_input_problem(args, _user_text(convo)):
                output = {"error": eligibility_input_problem(args, _user_text(convo))}
            elif name in NEEDS_APPROVAL and not approve_fn(name, args):
                output = {"error": "The user declined this action. Do not retry it; "
                                   "ask what they would like to do instead."}
            else:
                output = run_tool(name, args)
                blocked = False

            trace.append({"tool": name, "input": args, "output": output, "blocked": blocked})
            convo.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(output),
            })

    # Hit the step limit: drop this turn from history so the next one starts clean.
    return "Sorry, I couldn't finish that. Could you rephrase?", history, trace


def ask_approval(name, args):
    programs = ", ".join(args.get("programs", [])) or "energy assistance"
    answer = input(f"\n  [approval needed] Energy Ally wants to prepare an "
                   f"application checklist for {programs}. Allow? (y/n) ")
    return answer.strip().lower().startswith("y")


def main():
    if not os.environ.get(API_KEY_ENV):
        sys.exit(f"{API_KEY_ENV} is not set. See the Setup section in README.md.")

    show_tools = "--quiet" not in sys.argv
    print("Energy Ally (type 'quit' to exit)\n")
    history = []

    while True:
        try:
            user = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if user.lower() in {"quit", "exit"}:
            break
        if not user:
            continue

        try:
            reply, history, trace = run_agent(user, history, approve_fn=ask_approval)
        except openai.APIError as exc:
            print(f"\n[API error] {exc}\n")
            continue

        if show_tools:
            for step in trace:
                tag = "[blocked]" if step.get("blocked") else "[tool]"
                print(f"  {tag} {step['tool']}({json.dumps(step['input'])})")
        print(f"\nEnergy Ally: {reply}\n")


if __name__ == "__main__":
    main()
