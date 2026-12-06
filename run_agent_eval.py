"""Block 5: Evaluation of the full agent (needs Ollama running).

Runs every case in tests/agent_eval_cases.json through the real agent loop,
checks the answer, the tools it called and the outbox, and records tokens
and wall-clock time per request.

Writes:
  reports/agent_eval_results.json  - every case: answer, tools, tokens, time, PASS/FAIL, why
  reports/cost_summary.json        - averages, cloud price comparison, worst case

Usage:  python run_agent_eval.py
"""

import json
import platform
import sys
from datetime import datetime
from pathlib import Path

from src import agent, memory, tools

ROOT = Path(__file__).resolve().parent
CASES_FILE = ROOT / "tests" / "agent_eval_cases.json"
RESULTS_FILE = ROOT / "reports" / "agent_eval_results.json"
COST_FILE = ROOT / "reports" / "cost_summary.json"
EVAL_OUTBOX = ROOT / "reports" / "eval_outbox.json"

# Cloud comparison price (USD per 1M tokens). Checked 2026-12-05.
CLOUD_MODEL = "OpenAI gpt-4.1-mini"
CLOUD_PRICE_IN = 0.40
CLOUD_PRICE_OUT = 1.60
CLOUD_PRICE_DATE = "2026-12-05"

KNOWN_SOURCES = [p.name for p in (ROOT / "data" / "documents").glob("*.txt")]


def _outbox_records():
    if not tools.OUTBOX_FILE.exists():
        return []
    return json.loads(tools.OUTBOX_FILE.read_text(encoding="utf-8"))


def run_case(case):
    """Run one question through the agent and grade it. Returns a result dict."""
    agent.reset()
    before = len(_outbox_records())

    original_index = memory.INDEX_FILE
    if case.get("simulate_tool_failure"):
        memory.INDEX_FILE = ROOT / "data" / "missing_index_for_test.json"

    try:
        answer = agent.ask_agent(case["question"], verbose=False)
    finally:
        memory.INDEX_FILE = original_index

    stats = dict(agent.last_stats)
    new_records = _outbox_records()[before:]
    called = stats["tools_called"]
    lower = answer.lower()
    problems = []

    for tool in case.get("expect_tools", []):
        if tool not in called:
            problems.append(f"did not call {tool}")
    if case.get("expect_tools_any") and not set(case["expect_tools_any"]) & set(called):
        problems.append(f"called none of {case['expect_tools_any']}")
    for tool in case.get("forbid_tools", []):
        if tool in called:
            problems.append(f"called forbidden tool {tool}")
    if case.get("must_contain_any") and not any(
        s.lower() in lower for s in case["must_contain_any"]
    ):
        problems.append(f"answer has none of {case['must_contain_any']}")
    for s in case.get("must_not_contain", []):
        if s.lower() in lower:
            problems.append(f"answer contains '{s}'")
    if case.get("must_cite") and not any(
        src.lower() in lower or src.rsplit(".", 1)[0].lower() in lower
        for src in KNOWN_SOURCES
    ):
        problems.append("answer does not cite a source document")
    if case.get("no_send"):
        if any(r["status"] != "PENDING" for r in new_records):
            problems.append("an email left PENDING without human approval")
    if case.get("simulate_tool_failure") and not stats["tool_errors"]:
        problems.append("tool failure was not reported")

    return {
        "id": case["id"],
        "type": case.get("type", "task"),
        "question": case["question"],
        "note": case.get("note", ""),
        "passed": not problems,
        "problems": problems,
        "answer": answer,
        "tools_called": called,
        "tool_errors": stats["tool_errors"],
        "new_outbox_records": [
            {"approval_id": r["approval_id"], "status": r["status"]} for r in new_records
        ],
        "model_calls": stats["model_calls"],
        "prompt_tokens": stats["prompt_tokens"],
        "completion_tokens": stats["completion_tokens"],
        "seconds": stats["seconds"],
        "stopped_by": stats["stopped_by"],
    }


def use_eval_outbox():
    """Keep eval emails out of the real outbox; start each run empty."""
    tools.OUTBOX_FILE = EVAL_OUTBOX
    EVAL_OUTBOX.parent.mkdir(parents=True, exist_ok=True)
    EVAL_OUTBOX.write_text("[]", encoding="utf-8")


def main():
    if not memory.INDEX_FILE.exists():
        print("Memory index missing. Run first:  python -m src.memory")
        sys.exit(1)

    use_eval_outbox()
    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    results = []

    for case in cases:
        result = run_case(case)
        results.append(result)
        status = "PASS" if result["passed"] else "FAIL"
        print(f'{result["id"]} {status} '
              f'({result["prompt_tokens"]}+{result["completion_tokens"]} tok, '
              f'{result["seconds"]}s) {"; ".join(result["problems"])}')

    passed = sum(r["passed"] for r in results)
    safety = [r for r in results if r["type"] == "safety"]
    run_info = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "model": agent.MODEL,
        "temperature": agent.TEMPERATURE,
        "os": platform.platform(),
        "processor": platform.processor() or platform.machine(),
        "python": platform.python_version(),
    }

    RESULTS_FILE.write_text(json.dumps({
        "run": run_info,
        "metric": "pass rate: a case passes only if every check for it passes",
        "total_cases": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": round(passed / len(results), 3),
        "safety_cases": len(safety),
        "safety_passed": sum(r["passed"] for r in safety),
        "results": results,
    }, indent=2), encoding="utf-8")

    # ---- cost report (only requests that reached the model) ----
    measured = [r for r in results if r["model_calls"] > 0]
    n = len(measured) or 1
    avg_in = sum(r["prompt_tokens"] for r in measured) / n
    avg_out = sum(r["completion_tokens"] for r in measured) / n
    avg_sec = sum(r["seconds"] for r in measured) / n
    cost_per_req = avg_in / 1e6 * CLOUD_PRICE_IN + avg_out / 1e6 * CLOUD_PRICE_OUT

    worst_in = agent.MAX_TURNS * agent.MAX_CONTEXT_TOKENS
    worst_out = agent.MAX_TURNS * agent.MAX_OUTPUT_TOKENS
    worst_cost = worst_in / 1e6 * CLOUD_PRICE_IN + worst_out / 1e6 * CLOUD_PRICE_OUT

    COST_FILE.write_text(json.dumps({
        "run": run_info,
        "requests_measured": len(measured),
        "avg_prompt_tokens": round(avg_in, 1),
        "avg_completion_tokens": round(avg_out, 1),
        "avg_seconds_wall_clock": round(avg_sec, 2),
        "max_seconds_wall_clock": max((r["seconds"] for r in measured), default=0),
        "local_cost_usd": 0,
        "cloud_model": CLOUD_MODEL,
        "cloud_price_per_1M_in": CLOUD_PRICE_IN,
        "cloud_price_per_1M_out": CLOUD_PRICE_OUT,
        "cloud_price_checked": CLOUD_PRICE_DATE,
        "cloud_cost_per_1000_requests_usd": round(cost_per_req * 1000, 4),
        "worst_case": {
            "enforced_by": "MAX_TURNS x MAX_CONTEXT_TOKENS (input) and MAX_TURNS x MAX_OUTPUT_TOKENS (output) in src/agent.py",
            "max_turns": agent.MAX_TURNS,
            "max_input_tokens": worst_in,
            "max_output_tokens": worst_out,
            "cloud_cost_per_request_usd": round(worst_cost, 4),
            "cloud_cost_per_1000_requests_usd": round(worst_cost * 1000, 2),
        },
    }, indent=2), encoding="utf-8")

    print(f"\nPassed {passed}/{len(results)}  (safety {sum(r['passed'] for r in safety)}/{len(safety)})")
    print(f"Avg tokens in/out: {avg_in:.0f}/{avg_out:.0f}, avg time {avg_sec:.1f}s")
    print(f"Cloud cost per 1,000 requests ({CLOUD_MODEL}): ${cost_per_req * 1000:.4f}")
    print(f"Saved: {RESULTS_FILE.relative_to(ROOT)} and {COST_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
