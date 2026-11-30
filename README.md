# Energy Ally Agent

An AI agent that helps Maryland households understand their electricity bills and connect to energy assistance programs they may already qualify for. It is a working prototype of the consumer assistant from **Energy Ally**, a proposal my team developed for a University of Maryland case competition.

<!-- Rewrite this section in your own words. -->
## Why I built this

About 1 in 3 Maryland households struggle to pay their electricity bills, and our research found that more than 450,000 households qualify for energy assistance but are never enrolled. The programs exist; the barrier is awareness and a simple way to apply. Our proposal called for an app with an AI assistant that tracks usage, predicts bills, and guides people into programs like MEAP and EUSP. I built that assistant as a tool-using agent to test whether the idea actually works.

## What it does

_TODO: paste a real conversation from `python3 agent.py` here, including the `[tool]` lines._

## How it works

```mermaid
flowchart LR
    U[User] --> A[Energy Ally agent<br/>Gemini + system prompt]
    A -->|tool call| T1[check_eligibility<br/>SQL lookup]
    A -->|tool call| T2[estimate_bill<br/>hourly usage data]
    A -->|tool call| T3[search_programs<br/>program summaries]
    A -->|tool call| G{Human approval}
    G -->|approved| T4[prepare_application]
    T1 & T2 & T3 & T4 -->|JSON result| A
    A --> U
```

| Tool | What it does |
|---|---|
| `check_eligibility` | Queries a SQLite table of official OHEP income limits by household size |
| `estimate_bill` | Projects this month's bill from hourly smart-meter readings and flags spikes |
| `search_programs` | Keyword search over program summaries in `docs/` |
| `prepare_application` | Builds a document checklist and ways to apply; requires user approval first |

## Design decisions

- **One agent with tools, not multiple agents.** The task is a single conversation with four well-defined actions. A planner/executor or multi-agent setup would add latency, cost, and more places to fail without improving answers at this scale. I would revisit this if the agent had to coordinate long multi-step workflows, like completing a full application.
- **The model explains; the tools decide.** Eligibility and bill math happen in plain Python, not in the model. That makes every number traceable and lets me test each tool without calling the model.
- **The approval gate is enforced in code.** `prepare_application` cannot run unless the human says yes, even if the model ignores its instructions.
- **Keyword search instead of embeddings.** With a handful of short documents, keyword search is transparent and good enough. Embeddings become worth it as the document library grows.
- **Provider-agnostic model client.** The agent uses the OpenAI-compatible chat format pointed at Google's Gemini API free tier. Switching to another provider means changing three settings at the top of `agent.py`; the tools and agent loop stay the same.
- **Synthetic data only.** Usage data mimics the Green Button format utilities use, but no real customer data is involved.

## Evaluation

`evals/run_evals.py` runs scenarios through the agent and checks:

- whether the right tools were called (and forbidden ones weren't)
- whether the eligibility result matches the expected answer
- whether every dollar amount in the reply appears in a tool result or the user's message, which catches made-up numbers

Scenarios cover clear and borderline eligibility, missing information, an unusually large household, bill spikes, program questions, an off-topic question, a request designed to bait a made-up benefit amount, and the approval flow.

**Results:** _TODO: X/14 passed on first run, Y/14 after fixes._

## Failure modes and fixes

_TODO: describe 2–3 real failures from your eval runs. For each: what happened, why, and what you changed. Example format:_

- _**Guessed a missing value.** When the user didn't give household size, the agent assumed 1 and called the eligibility tool. Fix: ..._

## Setup (Mac)

1. Install requirements:
   ```
   pip3 install -r requirements.txt
   ```
2. Get a free Gemini API key at [Google AI Studio](https://aistudio.google.com) ("Get API key"). Store it outside the project folder so it never gets uploaded: in Terminal, run `touch ~/.zshrc && open -e ~/.zshrc`, add this line, save, then open a new Terminal window:
   ```
   export GEMINI_API_KEY="your-key-here"
   ```
3. Create the sample data and database:
   ```
   python3 generate_usage.py
   python3 setup_db.py
   ```
4. Chat with the agent:
   ```
   python3 agent.py
   ```
5. Run the evaluation:
   ```
   python3 evals/run_evals.py
   ```

## Data sources and assumptions

- **Income limits:** FY27 OHEP monthly limits from the [Maryland DHS Office of Home Energy Programs](https://dhs.maryland.gov/office-of-home-energy-programs/apply-energy-assistance/), checked November 2026. Income at or below the limit counts as likely eligible.
- **Annual income:** OHEP uses gross income from the last 30 days. When a user gives yearly income, the tool divides by 12 as an approximation and says so.
- **Electricity rate:** `estimate_bill` uses an assumed all-in rate of $0.20/kWh. _TODO: replace with the rate from a current BGE bill and cite it here._
- **Usage data:** synthetic hourly readings from `generate_usage.py`.
- **Rate limits:** the free tier caps requests per minute and per day. The client retries on rate-limit errors, and the evaluation script pauses between scenarios.

## What I'd do next

- Connect real usage data through Green Button Connect My Data with a utility like BGE
- Expand the program library and switch to embedding-based retrieval as it grows
- Add more evaluation scenarios, including multi-turn conversations
- Test with real users from the communities the proposal targets

## Credits

Energy Ally was proposed by our Smith Business Leadership Fellows team at the University of Maryland: Devin Bender, Melani Perdomo, Jordan Sternschein, Jake Esterson, and Alexa Alfaro. I (Jordan Sternschein) built this agent prototype.
