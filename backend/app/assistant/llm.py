"""Optional LLM-based question router (OpenAI-compatible chat completions API).

Disabled unless CDR_LLM_URL is set. Only the investigator's question and the
suspect labels are sent - never telecom records. The LLM only returns an intent
and parameters; all answers are still computed from the data by the engine.

Environment:
  CDR_LLM_URL    e.g. https://api.openai.com/v1/chat/completions (or a local Ollama / vLLM endpoint)
  CDR_LLM_KEY    API key (optional for local endpoints)
  CDR_LLM_MODEL  model name
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

INTENTS = ["top", "common", "between", "window", "number", "first_last", "summary", "night", "location", "colocation",
           "devices", "towerdump", "gaps", "unusual", "ip", "apps", "explain_network", "explain_activity", "help", "unknown"]

PROMPT = """You route questions from police investigators about telecom call records (CDR/IPDR) to analysis functions.
Return ONLY a JSON object: {{"intent": one of {intents}, "parties": [10-digit phone numbers mentioned or implied by suspect label], "start": "YYYY-MM-DD HH:MM:SS" or null, "end": same or null}}.
Suspects: {suspects}
Question: {q}"""


def enabled() -> bool:
    return bool(os.environ.get("CDR_LLM_URL"))


def model_name() -> str:
    return os.environ.get("CDR_LLM_MODEL", "gpt-4o-mini")


def route(question: str, suspects: list[dict]) -> dict | None:
    if not enabled():
        return None
    body = {
        "model": model_name(),
        "temperature": 0,
        "messages": [{"role": "user", "content": PROMPT.format(intents=INTENTS, suspects=json.dumps(suspects), q=question)}],
    }
    req = urllib.request.Request(os.environ["CDR_LLM_URL"], data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {os.environ['CDR_LLM_KEY']}"} if os.environ.get("CDR_LLM_KEY") else {})})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            data = json.loads(r.read())
        content = data["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        out = json.loads(m.group(0)) if m else None
        if out and out.get("intent") in INTENTS:
            return out
    except Exception:
        return None
    return None
