# Handoff 003 — Presenter voice controls

## Objective
Adapt `D:\Gesture-Controlled-Virtual-Mouse-main\src\presenter_mode.py` so AirSpace can
listen through a microphone and issue presenter commands.

## Constraints
- No unrelated source project imports or arbitrary AI-generated desktop actions.
- Use AirSpace's actuator, activation checks, and protected-window policy.
- Keep microphone work off the camera and UI execution path.

## Relevant files
- `vector/voice.py` — microphone listener and fixed phrase parser.
- `vector/app.py` — worker queue, ACTIVE and target checks, actuator dispatch, shutdown.
- `vector/config.py`, `pyproject.toml`, `README.md` — enablement, dependency extra, usage/privacy.

## Decisions
- Reused the source's presenter phrase-to-key behavior and explicit arm/disarm phrases.
- Kept only deterministic, allowlisted presentation commands. The source AI/context
  orchestration does not fit AirSpace's package or actuator architecture.
- Uses SpeechRecognition's Google recognizer. Audio is sent to Google for transcription;
  microphone support is an optional `voice` dependency extra and can be disabled in config.
- Presenter commands require voice mode armed, AirSpace ACTIVE, and an eligible foreground
  window. Commands go through the generation-gated actuator. Emergency stop disarms voice mode.
- Transcripts older than 8 seconds are dropped and repeated actions have an 0.8-second cooldown.

## Tests and review
- Tests were not run; the user did not ask for test verification.
- Claude Code was not available as a command in this environment, so no Claude consultation
  or review was performed.

## Risks / uncertainties
- Voice dependencies must be installed with `pip install -e ".[voice]"`.
- Transcription needs network access and transmits microphone audio to Google.
- Microphone availability and real-device recognition were not exercised here.

## Recommendation
Install the voice extra, launch AirSpace, activate it with the open-palm gesture, then say
"start presenter mode" followed by a supported presentation phrase. Say "stop presenter mode"
to disarm. Set `voice.enabled` to `false` to stop microphone use.

## Alternatives considered
- Copying the full source file was rejected because it depends on a different app's context,
  action models, AI providers, and direct keypress behavior.
- Unrestricted speech-to-action or AI interpretation was rejected in favor of exact phrases.

## Confidence
Medium. The code path was reviewed statically; microphone hardware and transcription service
behavior remain unverified.
