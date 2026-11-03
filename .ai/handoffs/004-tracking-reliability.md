# Handoff 004 — Hand-tracking reliability

## Objective
Review the supplied `Gesture_Controller.py`, `Gesture_Controller_Gloved.py`, and
`spatial_interaction.py`, trace the active AirSpace tracking path, and implement only
evidence-backed hand-tracking reliability improvements.

## Constraints
- Preserve architecture and gesture mappings; no new hardware or dependencies.
- Keep perception separate from action execution.
- Add focused synthetic tests and run relevant checks.
- Do not claim physical-camera performance without hardware validation.

## Data flow
AirSpace runs `Camera.latest()` -> `MediaPipeTracker.detect()` -> `GesturePipeline` (hand
identity and geometric features) -> `GestureEngine` -> `IntentEngine` -> generation-gated
`Actuator`. Presenter/voice command code is separate and does not detect landmarks.

## Supplied files
- `Gesture_Controller.py`: legacy MediaPipe `Hands` loop. It extracts landmarks and feeds
  older gesture controls; a newer path forwards timestamped observations to the separate
  spatial pointer observer. It is not AirSpace's active tracker.
- `Gesture_Controller_Gloved.py`: marker/HSV/ROI and CSRT route that expects a glove/marker
  setup. It would add hardware and a parallel tracking stack, so no code was reused.
- `spatial_interaction.py`: standalone calibration, exponential coordinate smoothing,
  freshness gating, pinch clutch, and state machine. Its stale-observation behavior informed
  snapshot gating; AirSpace already has a One-Euro cursor filter and richer temporal engine.

## Evidence and changes
- Reproduced in synthetic scenarios that stale hands remained cursor-driving and could keep
  publishing stale drag targets; snapshots now freeze cursor, drag, and resize output while
  relevant observations are stale.
- Reproduced that a fist hold could fire early after a dropout because elapsed wall time was
  counted as continuous observed holding. Recovery shifts pose/hold timers by the lost interval.
- A pinch that may have opened during tracking loss now cancels on reacquisition unless a fresh
  pinch is observed first; this prevents inferring click/throw from an unobserved transition.
- Reset velocity and transient swipe/throw histories on reacquisition while preserving the
  identity and active interaction through the configured brief grace period.
- Camera capture exceptions are reported through `Camera.error`, logged once per failure
  episode, retried, and cleared when a valid frame returns.

## Tests and checks
- Combined focused run: `tests/test_camera.py`, `tests/test_engine.py`, `tests/test_filters.py`,
  `tests/test_review_regressions.py`, `tests/test_intent.py`, and `tests/test_actuator.py`:
  90 passed.
- `git diff --check`: clean.
- Dependencies (`pytest`, `numpy`) were installed under the temporary directory solely to run
  tests. No camera, MediaPipe model, or physical webcam was exercised.
- Claude Code was unavailable as a command in this environment; no external review was run.

## Risks / limitations
- Synthetic tests prove state/output invariants, not real-camera accuracy, false-positive rates,
  or latency.
- If a pinch release happens during an unobserved interval, the interaction is intentionally
  cancelled and must be re-established rather than guessing the release intent.

## Promising work not implemented
- Motion-predicted multi-hand identity association could help during crossings, but there is no
  real recording evidence of identity swaps and adding prediction could also misassociate hands.
- The supplied glove/marker route is incompatible with the no-new-hardware constraint.

## Confidence
High for the tested stale-output and elapsed-time invariants; unverified for physical tracking
quality and user feel.
