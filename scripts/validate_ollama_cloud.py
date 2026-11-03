"""Send one minimal structured request to Ollama Cloud and print its reply."""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ai_orchestrator import OllamaCloudProvider, build_request, load_ollama_api_key


def main():
    api_key = load_ollama_api_key()
    if not api_key:
        print("Not tested yet: OLLAMA_API_KEY is not configured in this process.")
        return 2
    try:
        timeout = float(os.environ.get("PRESENTER_AI_TIMEOUT_SECONDS", "30"))
        provider = OllamaCloudProvider(api_key, model="glm-5.3-flash", timeout=timeout)
        request = build_request("go back one", None, ("cloud-validation-sample",),
                                "cloud-validation-session")
        started = time.monotonic()
        reply = provider.interpret(request)
        elapsed = time.monotonic() - started
    except Exception as error:
        # urllib HTTP errors report their status; no request headers or key are shown.
        status = getattr(error, "code", None)
        if status in (401, 402, 404, 429):
            print("Ollama Cloud returned HTTP {}. No retry was sent.".format(status))
        else:
            print("Ollama Cloud request failed: {}".format(error))
        return 1

    print(reply)
    print("Latency: {:.2f} seconds".format(elapsed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
