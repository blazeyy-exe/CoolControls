"""Send one minimal structured request to Groq and print its real reply."""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ai_orchestrator import GroqProvider, build_request, load_secret


def main():
    api_key = load_secret("GROQ_API_KEY")
    if not api_key:
        print("Not tested yet: GROQ_API_KEY is not configured.")
        return 2
    try:
        timeout = float(os.environ.get("PRESENTER_AI_TIMEOUT_SECONDS", "30"))
        provider = GroqProvider(api_key, model="openai/gpt-oss-120b", timeout=timeout)
        request = build_request("go back one", None, ("groq-validation-sample",),
                                "groq-validation-session")
        started = time.monotonic()
        reply = provider.interpret(request)
        elapsed = time.monotonic() - started
    except Exception as error:
        status = getattr(error, "code", None)
        if status in (401, 402, 404, 429):
            print("Groq returned HTTP {}. No retry was sent.".format(status))
        else:
            print("Groq request failed: {}".format(error))
        return 1

    print(reply)
    print("Latency: {:.2f} seconds".format(elapsed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
