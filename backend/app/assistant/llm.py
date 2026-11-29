"""Optional AI-model question router (any OpenAI-compatible chat-completions API: Google Gemini, OpenAI, Ollama, ...).

Off unless configured - in Admin -> Settings -> AI model, or with environment variables / .env:
  CDR_LLM_URL    e.g. https://generativelanguage.googleapis.com/v1beta/openai/chat/completions  (Gemini)
                      https://api.openai.com/v1/chat/completions  (OpenAI)   http://127.0.0.1:11434/v1/chat/completions (Ollama)
  CDR_LLM_KEY    API key (optional for local servers)
  CDR_LLM_MODEL  model name, e.g. gemini-3.8-flash
  or simply GEMINI_API_KEY (+ optional GEMINI_MODEL) to use Google Gemini.

Only the investigator's question and the suspect labels/numbers are sent - never telecom records. The model only returns
an intent and parameters; every answer is still computed from the data by the engine, with citations.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from urllib.parse import quote

from .. import settings

INTENTS = ["top", "common", "between", "window", "number", "first_last", "summary", "night", "location", "colocation",
           "devices", "towerdump", "gaps", "risk_rank", "unusual", "ip", "apps", "explain_network", "explain_activity", "help", "unknown"]

PROMPT = """You route questions from police investigators about telecom call records (CDR/IPDR) to analysis functions.
Return ONLY a JSON object: {{"intent": one of {intents}, "parties": [10-digit phone numbers mentioned or implied by suspect label], "start": "YYYY-MM-DD HH:MM:SS" or null, "end": same or null}}.
Intent guidance:
- Use "risk_rank" for questions asking which suspect/number is most or least suspicious, riskiest, safest, or requesting a ranking/comparison of suspicious indicators.
- Use "unusual" to list unusual patterns for selected suspects, not to rank them.
- Use "ip" for lookup/attribution of a specific IPv4/IPv6 address; use "apps" for app/service usage.
- Never infer guilt or claim a communications pattern proves criminal activity.
- Return only entities explicitly named or clearly identified by suspect label. Do not invent dates or phone numbers.
Suspects: {suspects}
Question: {q}"""

TIMEOUT = 60
logger = logging.getLogger(__name__)


def config() -> dict:
    return settings.llm_config()


def enabled() -> bool:
    c = config()
    return c["provider"] != "off" and bool(c["url"]) and bool(c["model"])


def model_name() -> str:
    return config()["model"]


def _post(cfg: dict, messages: list[dict], extra: dict | None = None) -> str:
    if cfg["provider"] == "gemini":
        # Use Google's native Gemini API rather than the OpenAI compatibility layer.
        # This avoids compatibility-layer response-shape differences and uses the
        # documented x-goog-api-key authentication header for AI Studio keys.
        system_text = "\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") == "system"
        ).strip()
        contents = []
        for message in messages:
            role = message.get("role", "user")
            if role == "system":
                continue
            text = str(message.get("content", ""))
            if role not in ("user", "assistant"):
                role = "user"
            contents.append({
                "role": "model" if role == "assistant" else "user",
                "parts": [{"text": text}]
            })
        if system_text and contents:
            contents[0]["parts"].insert(0, {"text": "Instructions:\n" + system_text})
        body = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json"
            }
        }
        url = "https://generativelanguage.googleapis.com/v1beta/models/" + quote(cfg["model"], safe="") + ":generateContent"
        headers = {"Content-Type": "application/json"}
        if cfg.get("key"):
            headers["x-goog-api-key"] = cfg["key"]
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            data = json.loads(response.read())
        try:
            parts = data["candidates"][0]["content"]["parts"]
            content = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
        except (KeyError, IndexError, TypeError):
            prompt_feedback = data.get("promptFeedback") or {}
            block_reason = prompt_feedback.get("blockReason")
            raise RuntimeError(
                "Gemini returned no text" + (f" (block reason: {block_reason})" if block_reason else "")
            ) from None
        if not content.strip():
            finish = (data.get("candidates") or [{}])[0].get("finishReason", "unknown")
            raise RuntimeError(f"Gemini returned no text (finish reason: {finish})")
        return content.strip()

    body = {"model": cfg["model"], "temperature": 0, "messages": messages, **(extra or {})}
    headers = {"Content-Type": "application/json"}
    if cfg.get("key"):
        headers["Authorization"] = f"Bearer {cfg['key']}"
    req = urllib.request.Request(cfg["url"], data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        data = json.loads(response.read())
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("The server answered, but not in the OpenAI chat-completions format") from None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    if not isinstance(content, str) or not content.strip():
        finish = (data.get("choices") or [{}])[0].get("finish_reason", "unknown")
        raise RuntimeError(f"The model returned no text (finish reason: {finish})")
    return content.strip()


def chat(cfg: dict, messages: list[dict]) -> str:
    """Call Gemini's native generateContent API or another provider's chat-completions API."""
    try:
        return _post(cfg, messages)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            j = json.loads(e.read() or b"{}")
            j = j[0] if isinstance(j, list) and j else j
            detail = (j.get("error") or {}).get("message", "") if isinstance(j, dict) else ""
        except Exception:
            pass
        hint = {400: "bad request – check the model name", 401: "the API key was rejected", 403: "the API key is not allowed to use this model",
                404: "model or address not found – check the model name / URL", 429: "quota or rate limit reached"}.get(e.code, "")
        raise RuntimeError(f"HTTP {e.code}{' – ' + hint if hint else ''}{': ' + detail[:300] if detail else ''}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot reach {cfg['url']} ({e.reason})") from None
    except TimeoutError:
        raise RuntimeError(f"no answer within {TIMEOUT} s") from None
    except (KeyError, IndexError, ValueError):
        raise RuntimeError("the server answered, but not in the OpenAI chat-completions format") from None


def route_with(cfg: dict, question: str, suspects: list[dict]) -> dict | None:
    content = chat(cfg, [{"role": "user", "content": PROMPT.format(intents=INTENTS, suspects=json.dumps(suspects), q=question)}])
    # Accept a JSON object even when the model wraps it in Markdown or a short preamble.
    start = content.find("{")
    if start < 0:
        return None
    try:
        out, _ = json.JSONDecoder().raw_decode(content[start:])
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(out, dict) or out.get("intent") not in INTENTS:
        return None
    parties = out.get("parties") or []
    if not isinstance(parties, list):
        parties = []
    out["parties"] = [re.sub(r"\D", "", str(n))[-10:] for n in parties
                      if re.fullmatch(r"(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}", str(n))]
    for key in ("start", "end"):
        value = out.get(key)
        if value is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", str(value)):
            out[key] = None
    return out


def route(question: str, suspects: list[dict]) -> dict | None:
    if not enabled():
        return None
    try:
        result = route_with(config(), question, suspects)
        if result is None:
            logger.warning("AI question router returned an invalid intent payload")
        return result
    except Exception as exc:
        # Preserve deterministic fallback, but make provider failures visible in server logs.
        logger.warning("AI question routing failed: %s", exc)
        return None


def list_models(cfg: dict) -> list[str]:
    """List usable text models for the configured provider."""
    if cfg["provider"] == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        headers = {"x-goog-api-key": cfg["key"]} if cfg.get("key") else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as response:
                data = json.loads(response.read())
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                payload = json.loads(e.read() or b"{}")
                detail = (payload.get("error") or {}).get("message", "")
            except Exception:
                pass
            raise RuntimeError(f"HTTP {e.code}" + (f": {detail[:300]}" if detail else "")) from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"cannot reach {url} ({e.reason})") from None
        ids = [
            str(model.get("name", "")).removeprefix("models/")
            for model in data.get("models", [])
            if isinstance(model, dict)
            and "generateContent" in model.get("supportedGenerationMethods", [])
        ]
    else:
        base = cfg["url"].rsplit("/chat/completions", 1)[0]
        headers = {"Authorization": f"Bearer {cfg['key']}"} if cfg.get("key") else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/models", headers=headers), timeout=TIMEOUT) as response:
                data = json.loads(response.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}" + (" – the API key was rejected" if e.code in (401, 403) else "")) from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"cannot reach {base} ({e.reason})") from None
        ids = [str(model.get("id", "")) for model in data.get("data", []) if isinstance(model, dict)]

    ids = [model for model in ids if model]
    if cfg["provider"] == "gemini":
        ids = [model for model in ids if model.startswith("gemini") and not re.search(
            r"embedding|image|tts|audio|live|veo|imagen", model, re.I
        )]
    ids = set(ids)
    return sorted((model for model in ids if "flash" in model), reverse=True) + sorted(
        (model for model in ids if "flash" not in model), reverse=True
    )
