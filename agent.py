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
import sys

import openai

from tools import TOOL_SCHEMAS, run_tool

# --- Provider settings -------------------------------------------------------
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
API_KEY_ENV = "GEMINI_API_KEY"
# Check which models have free-tier limits on the Rate Limit page in Google AI
# Studio. If you hit the daily cap, switch to another model listed there.
MODEL = "gemini-3.8-flash"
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
5. For questions about what a program is or how it works, call search_programs and answer only from what it returns.
6. For questions about a high or rising bill, call estimate_bill.
7. Only call prepare_application after the user says they want to apply.
8. Never ask for Social Security numbers, account numbers, or passwords.
9. If a question is not about home energy costs or assistance, say briefly that you can only help with energy bills and assistance programs.

Keep answers short, warm, and in plain language. End with one clear next step."""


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


def make_client():
    # max_retries makes the library wait and retry on rate-limit errors,
    # which matters on a free tier.
    return openai.OpenAI(api_key=os.environ.get(API_KEY_ENV), base_url=BASE_URL, max_retries=5)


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

            if args is None:
                output = {"error": "Tool arguments were not valid JSON. Try again."}
                args = {}
            elif name in NEEDS_APPROVAL and not approve_fn(name, args):
                output = {"error": "The user declined this action. Do not retry it; "
                                   "ask what they would like to do instead."}
            else:
                output = run_tool(name, args)

            trace.append({"tool": name, "input": args, "output": output})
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
                print(f"  [tool] {step['tool']}({json.dumps(step['input'])})")
        print(f"\nEnergy Ally: {reply}\n")


if __name__ == "__main__":
    main()
