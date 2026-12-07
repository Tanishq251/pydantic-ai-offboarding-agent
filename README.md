# Offboarding Agent

An AI agent that plans IT offboarding when an employee leaves: which accounts to disable, whose data goes where, and what happens to the laptop. The model **plans**; code **decides** what is allowed and what needs a human.

Built with **Pydantic AI**, **Pydantic** and **httpx**. Runs fully offline with a scripted demo model, or with a real LLM.

![tests](https://github.com/Tanishq251/pydantic-ai-offboarding-agent/actions/workflows/tests.yml/badge.svg)

## Why this design

Letting a language model directly disable accounts or wipe laptops is risky: models can forget a step, invent an account, or send someone's mailbox to the wrong person. This project splits the work so the model's strengths (reading context, writing a plan and a summary) are used, while every safety decision stays in plain, tested Python.

| Layer | Who decides | File |
| --- | --- | --- |
| Read the directory, propose a plan | the LLM, through **read only** tools | `agent.py` |
| Shape of every step (laptops only wipe or retain, transfers need a target...) | Pydantic models | `models.py` |
| Hard rules (identity disabled, no account forgotten, valid transfer targets...) | output validator; the model must retry until the plan passes | `agent.py` |
| Which steps need human approval | deterministic policy, never the model | `policy.py` |
| Running the steps | executor; dry run by default | `executor.py` |

The agent has **no tool that changes anything**. Even a perfectly convincing plan only runs after the policy review, and risky steps wait for explicit approval.

## How it works

```mermaid
flowchart TD
    A[HR request: email, reason, last day] --> B[Agent calls get_employee and list_accounts]
    B --> C[Agent proposes a plan]
    C --> D{Output validator: hard rules}
    D -- problems found --> E[Problems sent back to the model] --> C
    D -- valid --> F[Policy marks risky steps]
    F --> G[Executor]
    G -- safe step --> H[Run it]
    G -- risky step, not approved --> I[Wait for approval]
```

### The hard rules (`plan_problems` in `agent.py`)

- The company identity (`entra_id`) must be disabled.
- Every active account gets exactly one step: nothing forgotten, nothing repeated.
- No steps for systems the person does not have.
- Data is transferred only to an active employee, never to the person leaving.
- Contractors' data is never transferred.

If the model breaks any of them, Pydantic AI sends the list of problems back (`ModelRetry`) and the model must return a corrected plan. After 3 failed attempts the run stops instead of accepting a bad plan.

### The approval policy (`policy.py`)

| Step | Needs a human? | Why |
| --- | --- | --- |
| `disable` | no | reversible |
| `delete`, `wipe` | **yes** | cannot be undone |
| `transfer` | **yes** | moves someone's data to another person |
| anything except `disable` on `github` or `admin_portal` | **yes** | privileged systems |
| `retain` | no action | kept on purpose |

The identity step always runs first, so sign in is cut everywhere before anything else happens.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
```

### Offline demo (no API key)

```bash
# Plan only (dry run)
python -m offboarding_agent bob@example.com --reason resigned --last-day 5

# Watch the validator reject a bad plan and force a correction
python -m offboarding_agent carol@example.com --reason contract_end --show-retry

# Run the safe steps, and approve one risky step
python -m offboarding_agent bob@example.com --execute --approve laptop:wipe

# Keep the laptop
python -m offboarding_agent dan@example.com --notes "legal hold on the laptop"

# Machine readable output
python -m offboarding_agent bob@example.com --json
```

Example output:

```text
Offboarding plan for bob@example.com  (model calls: 2)

Bob Kumar (employee, Engineering) is leaving. 7 accounts are covered: sign in is disabled first, work files go to maya@example.com.

🔎 entra_id      disable                         would run (dry run)
🔎 teams         disable                         would run (dry run)
⏸  outlook       transfer  -> maya@example.com   moves data to maya@example.com
⏸  sharepoint    transfer  -> maya@example.com   moves data to maya@example.com
🔎 vpn           disable                         would run (dry run)
🔎 github        disable                         would run (dry run)
⏸  laptop        wipe                            'wipe' cannot be undone

Waiting for approval. To run them: --approve outlook:transfer --approve sharepoint:transfer --approve laptop:wipe
Dry run: nothing was changed. Add --execute to run the steps.
```

The sample company (in `directory.py`): **bob** (engineer), **carol** (contractor), **dan** (IT admin), and their manager **maya**.

### With a real LLM: Gemini or OpenAI

Both providers are installed with the requirements. Set the key for the one you want and pick it with `--model`:

```bash
# Gemini (key from https://aistudio.google.com/apikey)
export GEMINI_API_KEY="..."          # never commit keys
python -m offboarding_agent bob@example.com --model gemini

# OpenAI
export OPENAI_API_KEY="..."
python -m offboarding_agent bob@example.com --model openai
```

| `--model` | Uses | Key needed |
| --- | --- | --- |
| `demo` (default) | scripted offline model | none |
| `gemini` | `gemini-3.5-flash-lite` | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) |
| `gemini:<name>` | any Gemini model, e.g. `gemini:gemini-3.5-flash` | same |
| `openai` | `gpt-4o-mini` | `OPENAI_API_KEY` |
| `openai:<name>` | any OpenAI model, e.g. `openai:gpt-4o` | same |

To avoid typing it every time, set a default: `export OFFBOARDING_MODEL=gemini`. If the key is missing, the command stops with a message saying which variable to set. Model names change over time, so check the provider's current list. The same validator and policy apply to every model.

## Run the tests

```bash
pytest -v
ruff check .
```

42 tests, none of which call a real LLM. Scripted models (`FunctionModel`) make every run predictable, including a model that keeps breaking the rules (the run must stop) and one that fixes its plan after feedback. A safety switch (`ALLOW_MODEL_REQUESTS = False`) makes any accidental real model call fail.

## Project structure

```text
offboarding_agent/
  config.py       systems, actions, risk categories
  models.py       HR request, planned steps (with validation), results
  directory.py    REST client for the directory + an in-memory fake directory
  agent.py        Pydantic AI agent: read only tools, instructions, hard rule validator
  policy.py       which steps need approval; identity first
  executor.py     runs steps, dry run by default, never stops on one failure
  demo_model.py   scripted model for offline runs and tests
  cli.py          command line interface
tests/
  test_models_policy_executor.py
  test_agent.py
  test_cli_models.py
```

## From demo to production

- `DirectoryClient` speaks REST in the style of **Microsoft Graph** (JSON, `value` lists, bearer tokens). Pointing it at a real service means setting `DIRECTORY_BASE_URL` and `DIRECTORY_TOKEN`, plus mapping the endpoints to the real API.
- The token would come from an OAuth 2.0 client credentials flow, with only the permissions this tool needs.
- Approvals would come from a ticketing system or a web page instead of `--approve` flags.
- Every plan, approval and result would be written to an audit log.
