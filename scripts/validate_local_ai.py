"""Check the configured local Ollama model against a safe sample intent."""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ai_orchestrator import ACTION_IDS, OllamaProvider, build_request, validate_decision


def main():
    model = os.environ.get("PRESENTER_AI_MODEL", "").strip()
    if not model:
        print("Set PRESENTER_AI_MODEL to an installed Ollama model, for example qwen3.5:2b.")
        return 2
    base_url = os.environ.get("PRESENTER_OLLAMA_URL", "http://127.0.0.1:11434")
    try:
        timeout = float(os.environ.get("PRESENTER_AI_TIMEOUT_SECONDS", "30"))
        provider = OllamaProvider(model, base_url=base_url, timeout=timeout)
        request = build_request("go back one", None, ("validation-sample",), "validation-session")
        started = time.monotonic()
        decision = validate_decision(provider.interpret(request))
        elapsed = time.monotonic() - started
    except Exception as error:
        print("Local model check failed: {}".format(error))
        return 1

    print("Model: {}".format(model))
    print("Latency: {:.2f} seconds".format(elapsed))
    print("Decision: {}".format(decision))
    if (decision.get("decision") != "action"
            or decision.get("action_id") != "presentation.previous_slide"
            or decision.get("action_id") not in ACTION_IDS):
        print("The model did not map the sample phrase to the expected approved action.")
        return 1
    print("Local structured-output check passed. No desktop action was executed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
