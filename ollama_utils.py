"""Thin Ollama HTTP client: chat with structured output, model unload, retries."""

import base64
import json
import re
import time
from pathlib import Path

import requests

OLLAMA_URL = "http://localhost:11434"

# Transport-level backoff between attempts inside chat(); parse-level retries
# (bad JSON) are handled by chat_json on top of these.
_BACKOFFS = [5, 15, 45]


class OllamaError(Exception):
    pass


def _is_oom(resp):
    if resp is None:
        return False
    body = (resp.text or "").lower()
    return "out of memory" in body or "cuda" in body


def loaded_models():
    r = requests.get(f"{OLLAMA_URL}/api/ps", timeout=30)
    r.raise_for_status()
    return [m.get("name", "") for m in r.json().get("models", [])]


def unload(model, timeout=150):
    """Ask Ollama to unload `model` (keep_alive: 0), then poll /api/ps until it
    is gone. Returns True if it disappeared within `timeout` seconds."""
    try:
        requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={"model": model, "keep_alive": 0},
            timeout=120,
        )
    except requests.RequestException:
        pass
    deadline = time.time() + timeout
    base = model.split(":")[0]
    while time.time() < deadline:
        try:
            names = loaded_models()
        except requests.RequestException:
            return False
        if not any(n == model or n.split(":")[0] == base for n in names):
            return True
        time.sleep(5)
    return False


def unload_all(timeout=150):
    for name in loaded_models():
        unload(name, timeout=timeout)


def image_to_b64(png_path):
    return base64.b64encode(Path(png_path).read_bytes()).decode()


def chat(
    model,
    messages,
    schema=None,
    options=None,
    think=False,
    keep_alive="30m",
    timeout=900,
    json_mode=False,
):
    """One chat completion. Returns (content, thinking).

    Transport retries with backoff on connection errors / timeouts / 5xx.
    An OOM/CUDA error unloads everything once and retries. A 400 that rejects
    the `think` parameter is retried once without it.
    """
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": keep_alive,
        "options": {"temperature": 0, **(options or {})},
    }
    if json_mode:
        payload["format"] = "json"
    elif schema is not None:
        payload["format"] = schema
    # Always send think explicitly: hybrid-thinking models otherwise default
    # to thinking ON and can spend the whole num_predict budget on reasoning,
    # returning an empty message.content.
    payload["think"] = think

    last_err = None
    oom_retried = False
    think_dropped = False
    for i in range(len(_BACKOFFS) + 1):
        try:
            resp = requests.post(
                f"{OLLAMA_URL}/api/chat", json=payload, timeout=timeout
            )
            if resp.status_code == 200:
                out = resp.json()
                if "error" in out:
                    raise OllamaError(out["error"])
                msg = out.get("message", {})
                return msg.get("content", ""), msg.get("thinking", "")
            if resp.status_code == 400 and not think_dropped and "think" in payload:
                # Some builds reject the think key for some models.
                if "think" in (resp.text or "").lower():
                    payload.pop("think")
                    think_dropped = True
                    continue
            if _is_oom(resp) and not oom_retried:
                oom_retried = True
                unload_all()
                continue
            if resp.status_code >= 500 or _is_oom(resp):
                raise requests.HTTPError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            raise OllamaError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            last_err = e
        if i < len(_BACKOFFS):
            time.sleep(_BACKOFFS[i])
    raise OllamaError(f"chat failed after {len(_BACKOFFS) + 1} attempts: {last_err}")


def salvage_json(text, require_keys=None):
    """Parse the outermost JSON object out of a model reply, tolerating
    markdown fences and surrounding prose.

    require_keys: top-level keys a candidate must contain to be preferred --
    guards against picking an earlier draft object when the final one was
    truncated mid-string by the token limit.
    """
    t = (text or "").strip()
    if not t:
        raise ValueError("empty text")
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```\s*$", "", t)
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # The reply may embed the JSON after narration (typically the final
    # answer written inside the thinking channel). Find every '{' start,
    # keep parseable objects, and prefer (in order): ones with all required
    # keys, then the largest span = outermost object.
    decoder = json.JSONDecoder()
    candidates = []  # (has_required, span, obj)
    for m in re.finditer(r"\{", t):
        try:
            obj, end = decoder.raw_decode(t, m.start())
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        span = end - m.start()
        has_required = (require_keys is None
                        or all(k in obj for k in require_keys))
        candidates.append((has_required, span, obj))
    if not candidates:
        raise ValueError("no JSON object found")
    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return candidates[0][2]


def chat_json(model, messages, schema=None, options=None, think=False,
              keep_alive="30m", timeout=900, max_attempts=3,
              require_keys=None):
    """chat() + JSON parsing with salvage; retries the whole request on
    unparseable output. Returns the parsed dict.

    Tries message.content first; some models under an output grammar put the
    final JSON in message.thinking with an empty content, so that is the
    fallback source.
    """
    last_raw = None
    for attempt in range(max_attempts):
        content, thinking = chat(
            model,
            messages,
            schema=schema,
            options=options,
            think=think and attempt == 0,  # thinking only helps once; retries are for JSON
            keep_alive=keep_alive,
            timeout=timeout,
            json_mode=schema is None,
        )
        try:
            return salvage_json(content, require_keys)
        except (ValueError, json.JSONDecodeError):
            pass
        try:
            return salvage_json(thinking, require_keys)
        except (ValueError, json.JSONDecodeError):
            last_raw = f"content={content!r} thinking={thinking!r}"
    raise OllamaError(f"unparseable JSON after {max_attempts} attempts:\n{last_raw}")
