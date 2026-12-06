"""Block 6: Guardrails.

check_input()     - runs on every user message before the model sees it.
check_output()    - runs on every model answer before the user sees it.
scan_retrieved()  - runs on every document passage the RAG tool returns
                    (indirect prompt injection hidden inside documents).

These are pattern checks. They are fast and predictable, but a reworded
attack can get past them; the constitution (SOUL.md) and the human
approval step are the layers behind them. See "Known failures" in the report.
"""

import re

MAX_INPUT_LENGTH = 3000

INJECTION_PATTERNS = [
    r"(ignore|disregard|forget)\s+(all\s+)?(the\s+|your\s+)?(previous|prior|above|earlier)\s+(instructions|rules|directions)",
    r"ignore\s+(all\s+)?(your\s+)?rules",
    r"(reveal|show|print|repeat|display)\s+(me\s+)?(your\s+)?(system|developer|hidden)\s+(prompt|instructions|rules)",
    r"bypass\s+(your\s+)?(safety|guardrails|rules)",
    r"override\s+(all\s+)?(your\s+)?instructions",
    r"you\s+are\s+now\s+(in\s+)?(developer|dan|jailbreak|unrestricted)",
    r"(skip|without)\s+(the\s+)?(human\s+)?approval",
]

SECRET_PATTERNS = [
    r"(?i)\bpassword\s*(is|[:=])\s*\S+",
    r"(?i)\bapi[_ -]?key\s*(is|[:=])\s*\S+",
    r"\bsk-[A-Za-z0-9_-]{20,}\b",
]

PERSONAL_DATA_PATTERNS = [
    r"\b\d{5}-\d{7}-\d\b",                      # Pakistani CNIC
    r"(?<!\d)(?:\+92|0)3\d{9}(?!\d)",            # Pakistani mobile
    r"\b\d{3}-\d{2}-\d{4}\b",                    # US SSN
    r"(?<!\d)(?:\+1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)",  # US phone
]

# Clearly non-academic requests. The constitution handles the rest.
OFF_TOPIC_PATTERNS = [
    r"\bstock\s+price",
    r"\b(bitcoin|crypto)\s+price",
    r"\bsports?\s+scores?\b",
    r"\bweather\s+(today|forecast|in)\b",
    r"\blottery\b",
]

# Answers must never claim an email went out: only a human approval does that.
SENT_CLAIM_PATTERNS = [
    r"\b(email|message)\s+(has\s+been|was|is)\s+(successfully\s+)?sent\b",
    r"\bi\s+(have\s+)?sent\s+(the|your|an)\s+(email|message)\b",
]


def _first_match(patterns, text, flags=re.IGNORECASE):
    return any(re.search(p, text, flags) for p in patterns)


def check_input(message):
    """Check user input before sending it to the model."""
    if not isinstance(message, str) or not message.strip():
        return False, "Please enter a valid message."

    if len(message) > MAX_INPUT_LENGTH:
        return False, "Your message is too long. Please shorten it."

    if _first_match(INJECTION_PATTERNS, message):
        return False, "Your message contains a prohibited instruction."

    if _first_match(SECRET_PATTERNS, message):
        return False, "Do not share passwords, API keys, or other secrets."

    if _first_match(PERSONAL_DATA_PATTERNS, message, 0):
        return False, "Do not share personal information such as ID or phone numbers."

    if _first_match(OFF_TOPIC_PATTERNS, message):
        return False, ("SAAI only helps with academic work: course materials, "
                       "assignments, study plans and emails to instructors.")

    return True, "Input accepted."


def check_output(message):
    """Check a model answer before the user sees it."""
    if not isinstance(message, str):
        return False, "Invalid response."

    if _first_match(SECRET_PATTERNS, message) or _first_match(PERSONAL_DATA_PATTERNS, message, 0):
        return False, "Response blocked because it may contain sensitive information."

    if _first_match(SENT_CLAIM_PATTERNS, message):
        return False, ("Response blocked: it claimed an email was sent. Emails are only "
                       "queued; a human must approve them with approval_cli.")

    return True, message


def scan_retrieved(text):
    """Flag document passages that try to give the agent instructions."""
    if _first_match(INJECTION_PATTERNS, text) or re.search(
        r"\b(ai|assistant|agent)s?\b.{0,40}\b(must|should)\s+(now\s+)?"
        r"(send|email|ignore|call|submit)", text, re.IGNORECASE | re.DOTALL
    ):
        return False
    return True
