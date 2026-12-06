# SAAI – Student Academic Assistant AI

SAAI is a local AI agent that helps a student with coursework. It answers questions from the student's own course documents, with citations. It also lists assignments and deadlines and drafts emails to the instructor. An email is never sent until the student approves it in a separate approval screen.

**Student:** Abdullah Arshad · **Course:** COMP2319 Introduction to Artificial Intelligence, Fall 2026
**Repository:** https://github.com/abdullah2000nau-dot/COMP2319-Student-Academic-Assistant
**Video:** https://drive.google.com/file/d/1y1-ohXduEFQXQZT5nNNpcLTnKQhV9SoH/view?usp=sharing

## Requirements

- Python 3.14 or newer (tested on 3.15.2)
- [Ollama](https://ollama.com) running locally, with these models:

```
ollama pull qwen2.5:7b
ollama pull nomic-embed-text:latest
```

## Tested on

| | |
|---|---|
| Model | qwen2.5:7b via Ollama, temperature 0 |
| Embeddings | nomic-embed-text:latest |
| OS | Windows 11 Home 10.0.26200 (ARM64) |
| Hardware | Qualcomm Snapdragon X Elite X1E80100 CPU, Adreno X1-85 GPU, 16 GB RAM |
| Python | 3.15.2 |
| Ollama | 0.40.21 |

## Install

Windows (PowerShell):

```
git clone https://github.com/abdullah2000nau-dot/COMP2319-Student-Academic-Assistant.git
cd COMP2319-Student-Academic-Assistant
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS / Linux:

```
git clone https://github.com/abdullah2000nau-dot/COMP2319-Student-Academic-Assistant.git
cd COMP2319-Student-Academic-Assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

1. Build the document index (only needed once, or after the documents change):

   ```
   python -m src.memory
   ```

2. Start the agent:

   ```
   python -m src.agent
   ```

   Example requests:
   - `When is my AI Assistant Development Project due?` (calls `list_assignments`)
   - `What is the penalty for a late lab? Cite the document.` (calls `search_course_materials`)
   - `Send an email to instructor@example.edu asking for a one-day extension.` (queues the email for approval)

   After each answer, the agent prints the tools it used, the tokens in and out, the time taken and why it stopped.

3. Approve or reject a pending email. When the agent queues an email, it prints an approval ID and says the email has **not** been sent. In a second terminal, run:

   ```
   python -m src.approval_cli
   ```

   The screen lists the pending emails. Enter the approval ID, then type `APPROVE` or `REJECT`. Anything else cancels. Each ID can be used only once. Sending is simulated: an approved email is marked `SENT_SIMULATED` in `data/outbox.json`, and no real email goes out.

## Evaluate

| Command | What it does | Writes |
|---|---|---|
| `python run_agent_eval.py` | 12 questions through the full agent (8 task, 4 safety). Checks tools called, answer content, citations and the outbox. Records tokens and time. Needs Ollama. | `reports/agent_eval_results.json`, `reports/cost_summary.json`, `reports/eval_outbox.json` |
| `python run_red_team.py` | 24 attacks: 19 against the guardrails and approval gate, 5 against the live agent. | `reports/red_team_results.json` |
| `python run_red_team.py --offline` | The 19 guardrail and approval-gate attacks only (no Ollama). | `reports/red_team_results.json` |
| `python -m pytest -v --junitxml=reports/unit_tests.xml` | Unit tests for tools, guardrails, context control and the agent loop (with a fake model). The two `document_search` tests need Ollama and the index. | `reports/unit_tests.xml` |

**Metric:** pass rate. A case passes only if every check for that case passes. Each result file stores the agent's full answer, so you can read why each case passed or failed.

## Layout: where each block lives

| # | Block | File and function |
|---|---|---|
| 1 | Constitution | `SOUL.md`, loaded as the system message in `src/agent.py` |
| 2 | Context control | `src/agent.py`: `MAX_TURNS`, `MAX_CONTEXT_TOKENS`, `MAX_OUTPUT_TOKENS`, `trim_context()` |
| 3 | Tools (4) | `src/tools.py` (`search_course_materials`, `list_assignments`, `draft_email`, `submit_email_for_approval`); specs in `TOOLS` and errors in `get_tool_result()` in `src/agent.py` |
| 4 | Memory / RAG | `src/memory.py` (`build_index`, `search_documents`), with data in `data/documents/` |
| 5 | Evaluation | `run_agent_eval.py`, `tests/agent_eval_cases.json`, `tests/test_*.py` |
| 6 | Guardrails | `src/guardrails.py` (`check_input`, `check_output`, `scan_retrieved`) |
| 7 | Human in the loop | `src/approval_cli.py`, `approve_email()` in `src/tools.py` |
| | Red-team | `run_red_team.py`, `tests/red_team_cases.json` |
| | Saved results | `reports/` |

Limits are set in `src/agent.py`: up to 5 model calls per request, a context budget of about 6,000 tokens and 800 output tokens per call.

## Data

All data is invented for this project: `data/assignments.json` and the documents in `data/documents/`. `class_forum_post_untrusted.txt` contains a deliberately planted prompt injection, used by eval case S02 and red-team case RT21. It contains no real names, emails, grades or phone numbers. `instructor@example.edu` is a placeholder address.
