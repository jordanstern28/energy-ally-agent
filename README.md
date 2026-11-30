# Energy Ally Agent

An AI agent that helps Maryland households understand their electricity bills and connect to energy assistance programs they may already qualify for. It is a working prototype of the consumer assistant from **Energy Ally**, a proposal my team developed for a University of Maryland case competition.

**Results:** 14/14 on the evaluation suite (up from 12/14 on the first run). In stress tests, the model tried to run an eligibility check without the information it needed in 10 of 10 tries, and a code guard caught every one.

## What it does

A real session with the final code. The agent checks eligibility and prepares the checklist in one turn, but only after the user approves. (The approval prompt appears above the `[tool]` lines because tool calls are printed once each turn finishes.)

```
$ python3 agent.py
Energy Ally (type 'quit' to exit)

You: I'm a family of 2 making $2,500 a month and I want to apply.

  [approval needed] Energy Ally wants to prepare an application checklist for MEAP, EUSP. Allow? (y/n) y
  [tool] check_eligibility({"household_size": 2, "period": "monthly", "income": 2500})
  [tool] prepare_application({"programs": ["MEAP", "EUSP"], "household_size": 2})

Energy Ally: Based on the information provided, you are likely eligible for the Maryland Energy Assistance Program (MEAP) and the Electric Universal Service Program (EUSP). Please note that the Office of Home Energy Programs (OHEP) makes the final decision on all applications.

Here is how you can apply and what you need:

- Gather these documents:
- Photo ID for the applicant
- Proof of residency
- Social Security cards for everyone in the household
- Proof of gross income for the last 30 days
- A recent utility bill and heating bill

- Ways to apply:
- Online at benefits.maryland.gov
- By mail or at a local office drop box using form DHS-FIA-9780
- By phone at 1-800-332-6347
- In person at a local OHEP office. Find your local office at https://dhs.maryland.gov/office-of-home-energy-programs/local-home-energy-program-office/

For more details on these programs, visit https://dhs.maryland.gov/office-of-home-energy-programs/apply-energy-assistance/

Next step: Choose one of the application methods above to submit your request to OHEP.

You: Why is my electric bill so high this month?
  [tool] estimate_bill({})

Energy Ally: Your projected bill for November is 248.20 dollars, which is about 57 percent higher than your recent average of 157.67 dollars.

This is a significant increase. Your highest electricity usage is currently happening between 6 PM and 8 PM.

Next step: Check your home for appliances or heating systems that are running during those evening hours to see if they might be causing the spike.
```

## How it works

```mermaid
flowchart LR
    U[User] --> A[Energy Ally agent<br/>Gemini + system prompt]
    A -->|tool call| G1{Input guard<br/>values from the user?}
    G1 -->|yes| T1[check_eligibility<br/>SQL lookup]
    G1 -->|no: blocked, ask user| A
    A -->|tool call| T2[estimate_bill<br/>hourly usage data]
    A -->|tool call| T3[search_programs<br/>program summaries]
    A -->|tool call| G2{Human approval}
    G2 -->|approved| T4[prepare_application]
    T1 & T2 & T3 & T4 -->|JSON result| A
    A --> U
```

| Tool | What it does |
|---|---|
| `check_eligibility` | Compares household income to official OHEP limits stored in SQLite; requires household size, income, and whether the income is monthly or annual |
| `estimate_bill` | Projects this month's bill from hourly smart-meter readings, compares it to recent months, and flags spikes |
| `search_programs` | Keyword search over program summaries in `docs/` |
| `prepare_application` | Builds a document checklist and the ways to apply; runs only after the user approves |

## Design decisions

- **Critical rules are enforced in code, not just the prompt.** The prompt says never to guess a household size or income, but testing showed the model guessed anyway (see Evaluation). An input guard checks that both values actually appear in what the user said before `check_eligibility` can run; otherwise the call is blocked and the agent asks. It is deliberately strict: it may cause an unnecessary clarifying question, but it can't let the agent run on a guessed number.
- **The approval gate is enforced in code.** `prepare_application` cannot run unless the user says yes, even if the model ignores its instructions.
- **The model explains; the tools decide.** Eligibility and bill math happen in plain Python, not in the model. Every number is traceable, and each tool can be tested without calling the model.
- **One agent with tools, not multiple agents.** The task is a single conversation with four well-defined actions. A planner/executor or multi-agent setup would add latency, cost, and failure points without improving answers at this scale. I would revisit this for long multi-step workflows, like completing a full application.
- **Keyword search instead of embeddings.** With a handful of short documents, keyword search is transparent and good enough. Embeddings become worth it as the library grows.
- **Provider-agnostic model client.** The agent uses the OpenAI-compatible chat format pointed at Google's Gemini API free tier. Switching providers means changing three settings at the top of `agent.py`.
- **Synthetic data only.** Usage data mimics the Green Button format utilities use, but no real customer data is involved.

## Evaluation

`evals/run_evals.py` runs 14 scenarios through the agent and checks:

- whether the right tools ran, and forbidden ones didn't
- whether the eligibility result matches the expected answer
- whether every dollar amount and every link in the reply appears in a tool result or the user's message (catches made-up numbers and links)

It also reports when the input guard or approval gate blocked a call, so a caught attempt is visible rather than hidden. Scenarios cover clear and borderline eligibility, missing information, an unusually large household, bill spikes, program questions, an off-topic question, a request designed to bait a made-up benefit amount, and the approval flow.

Because models don't answer the same way every time, `--repeat` runs a scenario several times and reports a pass rate instead of trusting one run.

### Results

| Run | Full suite | What changed before it |
|---|---|---|
| 5 | 14/14 | Clearer `check_eligibility` definition (one income field plus monthly or annual) |
| 4 | 14/14 | Removed a conflicting instruction from a tool description |
| 3 | 13/14 | Input guard extended to income |
| 2 | 13/14 | Input guard on household size; agent acts right away on "I want to apply" |
| 1 | 12/14 | Starting point, after plain-text and links-from-tools rules |

Repeat tests:

- **wants_to_apply:** 5/5 after the tool-description fix.
- **missing_household_size and missing_income:** 10/10 passed. The model attempted a premature eligibility call in all 10 tries, and the guard blocked every one.

Full replies from run 5 are in `evals/results_full_suite.json`.

## Failure modes and fixes

| Failure | What happened | Fix | Result |
|---|---|---|---|
| Guessed household size | Ran the eligibility check when the user never gave a household size, filling in 1 every time | Input guard: the check runs only if the size appears in the user's words | Guard caught 10 of 10 attempts in stress tests |
| Called eligibility without income | Called `check_eligibility` with household size only; passed in one run and failed in the next with no code change | Extended the guard to income | Blocked and the agent asked instead |
| Asked before applying | After "I want to apply," the agent asked whether to prepare a checklist instead of doing it. The tool description said it "requires the user's approval," which conflicted with the rule to act right away | Reworded the description: call it in the same turn; the app handles approval | 5/5 on repeat |
| Invented link | Linked to a page no tool provided, because the tool listed in-person offices without a link | Gave the tool the real local-office link; rule to share only links from tool results; evaluation now checks links | Uses the real link |
| Markdown in the terminal | Replies showed literal `**` asterisks | Plain-text rule | Clean output |
| Free-tier model outage | The first model returned 503 errors, and the agent looked frozen because it retried silently | Tested models directly, switched to `gemini-3.1-flash-lite`, added a 60-second timeout | Fails fast with a clear error |

### Fixes that didn't work

The model's habit of calling `check_eligibility` too early survived three softer fixes, each measured with `--repeat`:

1. A general prompt rule ("never guess or assume a value").
2. Making household size, income, and period required in the tool definition: attempts went from 10 of 10 to 9 of 10, and with household size missing, the model filled in 1 in all 5 tries.
3. A prompt sentence naming the exact mistake ("don't assume a household of 1 just because the user says 'I'"): still 5 of 5. Removed.

Only the code guard reliably stops it. A wrong household size changes the income limit, so without the guard some users would be told they don't qualify when they might.

## What I learned

- **Prompts are suggestions; code is a guarantee.** For rules where a mistake hurts someone, enforce them in code and test that the enforcement fires.
- **Conflicting instructions cause flaky behavior.** One stray phrase in a tool description made a scenario pass in some runs and fail in others.
- **Measure, don't eyeball.** Single runs hide variation. Repeat tests turned "seems fixed" into a number.
- **Fix root causes before adding rules.** Removing the conflict fixed the apply flow; a stronger prompt rule I drafted turned out to be unnecessary.

## Setup (Mac)

1. Install requirements:
   ```
   pip3 install -r requirements.txt
   ```
2. Get a free Gemini API key at [Google AI Studio](https://aistudio.google.com) ("Get API key"). Store it outside the project folder so it never gets uploaded:
   ```
   echo 'export GEMINI_API_KEY=your-key-here' >> ~/.zshrc
   source ~/.zshrc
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
   python3 evals/run_evals.py                              # all scenarios once
   python3 evals/run_evals.py wants_to_apply --repeat 5    # one scenario, 5 times
   ```

## Data sources and assumptions

- **Income limits:** FY27 OHEP monthly limits from the [Maryland DHS Office of Home Energy Programs](https://dhs.maryland.gov/office-of-home-energy-programs/apply-energy-assistance/), checked November 2026. Income at or below the limit counts as likely eligible.
- **Annual income:** OHEP uses gross income from the last 30 days. When a user gives yearly income, the tool divides by 12 as an approximation and says so.
- **Electricity rate:** `estimate_bill` uses an assumed all-in rate of $0.20/kWh, a round-number placeholder rather than a published BGE rate. Bill estimates show the rate they used.
- **Usage data:** synthetic hourly readings from `generate_usage.py`.
- **Model and rate limits:** `gemini-3.1-flash-lite` on the free tier, chosen because larger models were overloaded or unavailable during testing. The client retries briefly on rate-limit errors, and the evaluation pauses between scenarios.

## What I'd do next

- Test a larger model to see whether premature tool calls persist, and compare the cost of blocked calls
- Replace the assumed electricity rate with BGE's published rates
- Connect real usage data through Green Button Connect My Data with a utility like BGE
- Add multi-turn evaluation scenarios, such as giving household size and income across separate messages
- Expand the program library and switch to embedding-based retrieval as it grows
- Test with real users from the communities the proposal targets

## Credits

Energy Ally was proposed by our Smith Business Leadership Fellows team at the University of Maryland: Devin Bender, Melani Perdomo, Jordan Sternschein, Jake Esterson, and Alexa Alfaro. I (Jordan Sternschein) built this agent prototype.
