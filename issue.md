# AirSpace Project Issues

**Review date:** 2026-11-03

This report records the concrete issues identified during a broad review of
the first-party project files and an installation/runtime check. Severity is
based on user impact. Line references point to the reviewed source.

## Findings

### 1. A wake-word-only input can terminate the application loop — Medium

**Locations:** [src/Proton.py:170-181](src/Proton.py#L170-L181),
[src/Proton.py:334-339](src/Proton.py#L334-L339),
[src/interaction_models.py:26-43](src/interaction_models.py#L26-L43)

`respond()` removes the word `proton` before constructing a
`SpeechObservation`. If the input is just `proton`, the resulting text is
empty, and `SpeechObservation` raises `ValueError` because it requires
non-empty speech text. The main loop catches `SystemExit` only, so this
exception escapes and terminates the application instead of prompting for a
command or ignoring the empty input.

**Reproduction:** Submit or recognize the input `proton` while the assistant is
awake.

### 2. Hand tracking loss can leave a click-arming flag set — Medium

**Locations:** [src/Gesture_Controller.py:273-283](src/Gesture_Controller.py#L273-L283),
[src/Gesture_Controller.py:425-463](src/Gesture_Controller.py#L425-L463),
[src/Gesture_Controller.py:857-863](src/Gesture_Controller.py#L857-L863)

`Controller.flag` is set by `V_GEST` and enables a subsequent `MID`, `INDEX`,
or `TWO_FINGER_CLOSED` gesture to click, right-click, or double-click.
When no hand is detected, the tracking loop clears `Controller.prev_hand` but
does not clear this click-arming flag. If the hand returns with one of those
gestures, the click can occur without a fresh `V_GEST`.

**Reproduction:** Show `V_GEST`, remove the hand from camera view, then return
with `MID`, `INDEX`, or `TWO_FINGER_CLOSED`.

### 3. The default dependency installation omits the microphone backend — Medium

**Locations:** [requirements.txt:2](requirements.txt#L2),
[src/Proton.py:107-127](src/Proton.py#L107-L127),
[src/Proton.py:131-141](src/Proton.py#L131-L141)

The app uses `SpeechRecognition.Microphone`, which requires PyAudio, but
`requirements.txt` does not install PyAudio. In the reviewed environment,
starting the app repeatedly printed `I could not access a microphone: Could not
find PyAudio`, so microphone input/voice commands were unavailable despite the
rest of the app starting.

### 4. A stray source file has invalid Python syntax — Low

**Location:** [src/tempCodeRunnerFile.py:1-8](src/tempCodeRunnerFile.py#L1-L8)

This file raises `IndentationError` at line 2 when compiled. It is not imported
by the main application, but compiling all Python source files in `src` fails
because it is present in the source tree.

**Verification:** `python -m py_compile src/tempCodeRunnerFile.py` fails with
`IndentationError: unexpected indent (tempCodeRunnerFile.py, line 2)`.

## Checks and scope

- The project unit suite passed: **65 tests**.
- The runtime diagnostic passed with camera access skipped, including MediaPipe
  initialization and Windows overlay lifecycle checks.
- The local UI responded with HTTP 200 during the launch check.
- A calibration profile was not present. Calibration is a first-use setup
  requirement, not counted here as a code defect.
- Live camera interaction was not exercised. Microphone input was attempted by
  the app and failed because PyAudio is missing.
- This review focused on first-party source, setup, and tests; generated
  dependency files and binary assets were excluded. It was not a security
  audit.
