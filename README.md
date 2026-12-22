# devteam

A team of AI agents that takes an idea from Jira ticket to a tested, reviewed app.

**Status: in progress.** The whole flow runs end to end with scripted agents. The Claude and Jira
connections are written and tested against stand-ins, and the first live run is next.

| Agent | Job |
|---|---|
| Product manager | Reads the board, writes tickets and assigns them |
| Software architect | Designs the API and writes the contract everyone builds from |
| Backend developer | Writes the FastAPI server |
| Frontend developer | Writes the page, when the product needs one |
| QA tester | Writes tests from the contract, tracks down failures and files bugs |
| Code reviewer | Approves the work or sends it back |

```mermaid
flowchart LR
    Idea --> PM[Product manager] --> Arch[Architect]
    Arch --> BE[Backend] & FE[Frontend] & QA[QA]
    BE & FE & QA --> T{Tests pass?}
    T -- no --> Triage[QA files bugs] --> Fix[Owners fix] --> T
    T -- yes --> R{Reviewer approves?}
    R -- no --> Fix
    R -- yes --> Ship[Tickets done]
```

## Try it

```
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e .
devteam demo                   # scripted agents, no key needed
devteam serve runs/<run>/app   # open what it built on http://localhost:8000
```

The demo replays pre-written agent turns. The board, files, messages, parallel build, tests and fix
loops are the real thing.

## Run the real agents

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
devteam run "A habit tracker with streaks"
```

This uses the paid Claude API. A run stops once it passes `--max-output-tokens` (300,000 by
default). `DEVTEAM_MODEL` and `DEVTEAM_EFFORT` change the model and how hard it thinks.

## Use Jira

Copy `.env.example` to `.env`, fill it in with an
[Atlassian API token](https://id.atlassian.com/manage-profile/security/api-tokens), then:

```
set -a; source .env; set +a
devteam run --jira "A habit tracker with streaks"
devteam run --jira --ticket ABC-12
```

The product manager creates one ticket per teammate, labelled `agent-backend`, `agent-qa` and so
on. Tickets move through To Do, In Progress and Done, so the project needs those statuses.

## How it works

- **Agents talk through one channel.** Any agent can ask a teammate a question mid-task and get an
  answer from that agent. Every question, bug, review and handoff is saved in `messages.jsonl`.
- **The contract makes parallel work possible.** Backend, frontend and QA start together from
  `docs/api.md`, and nobody waits to see the server's code.
- **Nobody grades their own work.** Each agent can write only in its own folder, so the backend
  developer cannot edit the tests. The pipeline runs the tests itself.
- **It knows when to stop.** After four rounds without passing tests and an approval, the work is
  reported as not shipped and the tickets stay open.

## Before you run it

The tests run code that an AI wrote, on your computer. It runs in a separate process without your
API keys, but that is not a sandbox. Use a container if you give the team requests you don't trust.

## Tests

```
pytest
```

## Credits

A project by Folu Longe, built with help from Claude, Anthropic's AI assistant.
