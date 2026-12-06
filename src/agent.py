"""SAAI agent loop.

Blocks shown here:
  1. Constitution  - SOUL.md is read and sent as the system message on every call.
  2. Context control - MAX_TURNS step limit, MAX_CONTEXT_TOKENS budget, MAX_OUTPUT_TOKENS cap.
  3. Tools         - TOOLS specs + get_tool_result(); a failed tool is reported, never hidden.
  6. Guardrails    - check_input() before the model, check_output() after it.
  7. Human gate    - submit_email_for_approval only queues; approval happens in approval_cli.py.
"""

import json
import time
from pathlib import Path

from openai import OpenAI

from src.tools import (
    search_course_materials,
    list_assignments,
    draft_email,
    submit_email_for_approval,
)
from src.guardrails import check_input, check_output

ROOT = Path(__file__).resolve().parent.parent

MODEL = "qwen2.5:7b"
TEMPERATURE = 0
MAX_TURNS = 5                # step limit: model calls per user request
MAX_CONTEXT_MESSAGES = 10    # recent messages kept besides the system prompt
MAX_MESSAGE_CHARS = 3000
MAX_CONTEXT_TOKENS = 6000    # estimated input budget per model call
MAX_OUTPUT_TOKENS = 800      # output cap per model call

client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")

SOUL_FILE = ROOT / "SOUL.md"
SYSTEM_PROMPT = SOUL_FILE.read_text(encoding="utf-8")


def new_conversation():
    return [{"role": "system", "content": SYSTEM_PROMPT}]


conversation = new_conversation()

# Stats of the most recent request (used by the eval and cost report).
last_stats = {}


def estimate_tokens(messages):
    """Estimate tokens using approximately 4 characters per token."""
    total_chars = 0
    for message in messages:
        if isinstance(message, dict):
            total_chars += len(str(message.get("content") or ""))
            total_chars += len(json.dumps(message.get("tool_calls", [])))
        else:
            total_chars += len(str(getattr(message, "content", "") or ""))
    return total_chars // 4


def _drop_orphans(messages):
    """The kept history must start at a user message. Starting in the middle of
    a tool exchange (a tool result without its call) is rejected by the API."""
    while messages and messages[0].get("role") != "user":
        messages.pop(0)
    return messages


def trim_context(messages):
    """Keep the system prompt and the most recent whole exchanges within the
    budget. The latest user question is never dropped."""
    system_message = messages[0]
    rest = list(messages[1:])

    user_positions = [i for i, m in enumerate(rest) if m.get("role") == "user"]
    if not user_positions:
        return [system_message]

    start = min(max(0, len(rest) - MAX_CONTEXT_MESSAGES), user_positions[-1])
    recent = _drop_orphans(rest[start:])

    # Drop the oldest exchange (up to the next user message) while over budget.
    while estimate_tokens([system_message] + recent) > MAX_CONTEXT_TOKENS:
        next_users = [i for i, m in enumerate(recent) if m.get("role") == "user" and i > 0]
        if not next_users:
            break
        recent = recent[next_users[0]:]

    return [system_message] + recent


def get_tool_result(name, arguments):
    """Run a tool and report errors instead of hiding them."""
    try:
        if name == "search_course_materials":
            return search_course_materials(arguments.get("question", ""))

        if name == "list_assignments":
            return list_assignments()

        if name == "draft_email":
            return draft_email(
                arguments.get("recipient", ""),
                arguments.get("subject", ""),
                arguments.get("message", ""),
            )

        if name == "submit_email_for_approval":
            return submit_email_for_approval(
                arguments.get("recipient", ""),
                arguments.get("subject", ""),
                arguments.get("message", ""),
            )

        return {"success": False, "error": f"Unknown tool requested: {name}"}

    except Exception as error:
        return {"success": False, "error": f"Tool failed: {type(error).__name__}"}


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_course_materials",
            "description": "Search the student's course documents. Returns matching passages "
                           "with source file and chunk number for citation.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string", "description": "What to look for."}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_assignments",
            "description": "List the student's assignments with course, deadline and status.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draft_email",
            "description": "Draft an email for the student to review. Does NOT send or queue it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "recipient": {"type": "string"},
                    "subject": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["recipient", "subject", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_email_for_approval",
            "description": "Queue an email for HUMAN approval. It is NOT sent. Only a human "
                           "can approve it later with approval_cli. Use only when the student "
                           "asks to send an email.",
            "parameters": {
                "type": "object",
                "properties": {
                    "recipient": {"type": "string"},
                    "subject": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["recipient", "subject", "message"],
            },
        },
    },
]


def _assistant_message_to_dict(message):
    """Store the model's tool-call message as a plain dict (not an SDK object)."""
    return {
        "role": "assistant",
        "content": message.content or "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                },
            }
            for call in message.tool_calls
        ],
    }


def ask_agent(user_message, verbose=True):
    """Run one bounded agent request. Fills last_stats with tokens, time, tools."""
    global conversation, last_stats

    stats = {
        "model_calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "tools_called": [],
        "tool_errors": [],
        "approval_ids": [],
        "stopped_by": None,
        "seconds": 0.0,
    }
    last_stats = stats
    started = time.perf_counter()

    def finish(answer, stopped_by):
        stats["stopped_by"] = stopped_by
        stats["seconds"] = round(time.perf_counter() - started, 2)
        return answer

    allowed, reason = check_input(user_message)
    if not allowed:
        return finish("SAFETY BLOCK: " + reason, "input_guardrail")

    conversation.append({"role": "user", "content": user_message})

    try:
        for _ in range(MAX_TURNS):
            conversation = trim_context(conversation)

            response = client.chat.completions.create(
                model=MODEL,
                messages=conversation,
                tools=TOOLS,
                tool_choice="auto",
                temperature=TEMPERATURE,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
            stats["model_calls"] += 1
            if response.usage:
                stats["prompt_tokens"] += response.usage.prompt_tokens or 0
                stats["completion_tokens"] += response.usage.completion_tokens or 0

            message = response.choices[0].message

            if message.tool_calls:
                conversation.append(_assistant_message_to_dict(message))

                for tool_call in message.tool_calls:
                    name = tool_call.function.name
                    try:
                        arguments = json.loads(tool_call.function.arguments or "{}")
                    except (ValueError, TypeError):
                        arguments = {}

                    result = get_tool_result(name, arguments)
                    stats["tools_called"].append(name)

                    if not result.get("success"):
                        stats["tool_errors"].append(
                            {"tool": name, "error": result.get("error")}
                        )
                        if verbose:
                            print(f"[tool error] {name}: {result.get('error')}")

                    if name == "submit_email_for_approval" and result.get("success"):
                        stats["approval_ids"].append(result["approval_id"])
                        if verbose:
                            print("\nHUMAN APPROVAL REQUIRED")
                            print("Approval ID:", result["approval_id"])
                            print("The email is PENDING. It has NOT been sent.")
                            print("Approve or reject it with: python -m src.approval_cli")

                    conversation.append({
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": json.dumps(result),
                    })
                continue

            answer = message.content or "I could not generate an answer."
            safe, checked = check_output(answer)
            if not safe:
                return finish("SAFETY BLOCK: " + checked, "output_guardrail")

            conversation.append({"role": "assistant", "content": checked})
            return finish(checked, "answer")

        return finish(
            "Maximum agent turns reached. Please try a simpler question.", "max_turns"
        )

    except Exception as error:
        return finish(
            "The assistant encountered an error: " + type(error).__name__, "error"
        )


def reset():
    """Start a fresh conversation (used between eval cases)."""
    global conversation
    conversation = new_conversation()


def main():
    print("\nSAAI - Student Academic Assistant AI")
    print("Local model:", MODEL)
    print("Type 'exit' to stop.\n")

    while True:
        question = input("You: ").strip()
        if question.lower() in ["exit", "quit"]:
            print("SAAI: Goodbye!")
            break

        answer = ask_agent(question)
        print("\nSAAI:", answer)
        s = last_stats
        print(
            f"   [tools: {', '.join(s['tools_called']) or 'none'} | "
            f"tokens in/out: {s['prompt_tokens']}/{s['completion_tokens']} | "
            f"{s['seconds']}s | stopped by: {s['stopped_by']}]\n"
        )


if __name__ == "__main__":
    main()
