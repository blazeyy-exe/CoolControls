"""Provider-neutral, bounded AI intent orchestration for Presenter Mode."""

import json
import os
import queue
import threading
import urllib.request
import uuid


ACTION_IDS = (
    "presentation.next_slide",
    "presentation.previous_slide",
    "presentation.start",
    "presentation.exit",
)


def load_project_value(name, env_file=None):
    """Read a named setting from the process environment or project .env."""
    if not isinstance(name, str) or not name or not name.replace("_", "").isalnum():
        raise ValueError("secret name must contain only letters, digits, and underscores")
    secret_name = name
    configured = os.environ.get(secret_name, "").strip()
    if configured:
        return configured
    if env_file is None:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env_file = os.path.join(project_root, ".env")
    try:
        with open(env_file, "r", encoding="utf-8") as secret_file:
            for line in secret_file:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                entry_name, value = stripped.split("=", 1)
                if entry_name.strip() != secret_name:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                return value.strip()
    except OSError:
        pass
    return ""


def load_ollama_api_key(env_file=None):
    """Backward-compatible helper for the Ollama Cloud credential."""
    return load_project_value("OLLAMA_API_KEY", env_file)


def load_secret(name, env_file=None):
    """Read a named secret from the process environment or project .env."""
    return load_project_value(name, env_file)


def build_request(transcript, gesture, event_ids, session_id):
    """Build a minimal JSON-safe request; raw audio/video are not accepted."""
    return {
        "request_id": str(uuid.uuid4()),
        "session_id": session_id,
        "transcript": transcript,
        "gesture": gesture,
        "source_event_ids": list(event_ids),
        "allowed_actions": list(ACTION_IDS),
        "response_schema": {
            "type": "object",
            "required": ["decision", "action_id", "clarification"],
            "properties": {
                "decision": {"type": "string", "enum": ["action", "clarify", "ignore"]},
                "action_id": {"type": ["string", "null"],
                              "enum": list(ACTION_IDS) + [None]},
                "clarification": {"type": ["string", "null"], "maxLength": 240},
            },
            "additionalProperties": False,
        },
    }


def validate_decision(decision):
    if not isinstance(decision, dict) or decision.get("decision") not in (
            "action", "clarify", "ignore"):
        return {"decision": "clarify", "clarification": "I could not safely interpret that. Please rephrase."}
    if decision["decision"] == "action":
        if (decision.get("action_id") not in ACTION_IDS
                or set(decision) - {"decision", "action_id", "clarification"}
                or decision.get("clarification") is not None):
            return {"decision": "clarify", "clarification": "That action is not supported."}
        return {"decision": "action", "action_id": decision["action_id"]}
    if (set(decision) - {"decision", "clarification", "action_id"}
            or decision.get("action_id") is not None):
        return {"decision": "clarify", "clarification": "I could not safely interpret that. Please rephrase."}
    message = decision.get("clarification", "")
    if not isinstance(message, str):
        message = ""
    return {"decision": decision["decision"], "clarification": message[:240]}


class OllamaProvider:
    """Optional local Ollama HTTP adapter; no package or hosted API required."""

    def __init__(self, model, base_url="http://127.0.0.1:11434", timeout=30.0):
        if not model or timeout <= 0:
            raise ValueError("model and a positive timeout are required")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def interpret(self, request):
        payload = {
            "model": self.model,
            "stream": False,
            "format": request["response_schema"],
            "messages": [
                {"role": "system", "content": (
                    "Map presenter intent to exactly one approved action, or clarify/ignore. "
                    "Never invent actions. Return only the requested JSON object.")},
                {"role": "user", "content": json.dumps(request, separators=(",", ":"))},
            ],
        }
        encoded = json.dumps(payload).encode("utf-8")
        http_request = urllib.request.Request(
            self.base_url + "/api/chat", data=encoded,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(http_request, timeout=self.timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
        return json.loads(result["message"]["content"])


class OllamaCloudProvider:
    """Ollama Cloud adapter; the API key stays in this server-side client."""

    def __init__(self, api_key, model="glm-5.3-flash", timeout=30.0):
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("OLLAMA_API_KEY is required")
        if not model or timeout <= 0:
            raise ValueError("model and a positive timeout are required")
        self._api_key = api_key.strip()
        self.model = model
        self.timeout = timeout

    def interpret(self, request):
        payload = {
            "model": self.model,
            "stream": False,
            "format": request["response_schema"],
            "messages": [
                {"role": "system", "content": (
                    "Map presenter intent to exactly one approved action, or clarify/ignore. "
                    "Never invent actions. Return only the requested JSON object.")},
                {"role": "user", "content": json.dumps(request, separators=(",", ":"))},
            ],
        }
        encoded = json.dumps(payload).encode("utf-8")
        http_request = urllib.request.Request(
            "https://ollama.com/api/chat", data=encoded,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self._api_key},
            method="POST")
        with urllib.request.urlopen(http_request, timeout=self.timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
        return json.loads(result["message"]["content"])


class GroqProvider:
    """Groq Chat Completions adapter using a server-side bearer credential."""

    def __init__(self, api_key, model="openai/gpt-oss-120b", timeout=30.0):
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("GROQ_API_KEY is required")
        if not model or timeout <= 0:
            raise ValueError("model and a positive timeout are required")
        self._api_key = api_key.strip()
        self.model = model
        self.timeout = timeout

    def interpret(self, request):
        payload = {
            "model": self.model,
            "temperature": 1,
            "max_completion_tokens": 2048,
            "top_p": 1,
            "reasoning_effort": "medium",
            # Groq structured outputs currently require a non-streamed response.
            "stream": False,
            "messages": [
                {"role": "system", "content": (
                    "Map presenter intent to exactly one approved action, or clarify/ignore. "
                    "Never invent actions. Return only the requested JSON object.")},
                {"role": "user", "content": json.dumps(request, separators=(",", ":"))},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "presenter_intent",
                    "strict": True,
                    "schema": request["response_schema"],
                },
            },
        }
        encoded = json.dumps(payload).encode("utf-8")
        http_request = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions", data=encoded,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self._api_key},
            method="POST")
        with urllib.request.urlopen(http_request, timeout=self.timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
        return json.loads(result["choices"][0]["message"]["content"])


class AiOrchestrator:
    """Runs at most one bounded provider request off the UI/action loop."""

    def __init__(self, provider=None):
        self.provider = provider
        self._results = queue.Queue(maxsize=4)
        self._lock = threading.Lock()
        self._busy = False

    def submit(self, request):
        if self.provider is None:
            return False
        with self._lock:
            if self._busy:
                return False
            self._busy = True
        thread = threading.Thread(target=self._run, args=(request,), daemon=True)
        thread.start()
        return True

    def _run(self, request):
        try:
            response = validate_decision(self.provider.interpret(request))
        except Exception:
            response = {"decision": "clarify", "clarification":
                        "The intent service is unavailable. Please use a supported command."}
        try:
            self._results.put_nowait((request, response))
        except queue.Full:
            pass
        finally:
            with self._lock:
                self._busy = False

    def poll(self):
        try:
            return self._results.get_nowait()
        except queue.Empty:
            return None
