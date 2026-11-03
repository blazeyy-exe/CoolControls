"""Camera-independent spatial primitives for the interaction engine.

Coordinates in this module are normalized camera-image coordinates (origin at
the upper-left). They become display coordinates only after calibration.
"""

from dataclasses import dataclass
from enum import Enum
import json
import math
import queue
import threading
import time
from pathlib import Path
from typing import Iterable, Optional, Tuple

Point = Tuple[float, float]


def _point(value, name):
    if len(value) != 2 or any(not math.isfinite(float(v)) for v in value):
        raise ValueError("{} must be a finite (x, y) point".format(name))
    return float(value[0]), float(value[1])


def _solve(matrix, values):
    """Solve a small linear system using pivoted Gaussian elimination."""
    rows = [list(map(float, row)) + [float(value)]
            for row, value in zip(matrix, values)]
    size = len(rows)
    if size == 0 or any(len(row) != size + 1 for row in rows):
        raise ValueError("calibration system must be square")
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(rows[row][column]))
        if abs(rows[pivot][column]) < 1e-10:
            raise ValueError("calibration points are degenerate")
        rows[column], rows[pivot] = rows[pivot], rows[column]
        divisor = rows[column][column]
        rows[column] = [value / divisor for value in rows[column]]
        for row in range(size):
            if row == column:
                continue
            factor = rows[row][column]
            rows[row] = [a - factor * b for a, b in zip(rows[row], rows[column])]
    return tuple(row[-1] for row in rows)


@dataclass(frozen=True)
class PerspectiveCalibration:
    """Homography from four camera points to a display rectangle."""
    source_corners: Tuple[Point, Point, Point, Point]
    display_size: Tuple[int, int]
    matrix: Tuple[float, ...]

    @classmethod
    def from_corners(cls, source_corners: Iterable[Point], display_size):
        corners = tuple(_point(point, "source corner") for point in source_corners)
        if len(corners) != 4:
            raise ValueError("exactly four calibration corners are required")
        if any(not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) for x, y in corners):
            raise ValueError("normalized camera calibration corners must be within [0, 1]")
        cross_products = []
        for index in range(4):
            first, second, third = (corners[index], corners[(index + 1) % 4],
                                    corners[(index + 2) % 4])
            cross_products.append((second[0] - first[0]) * (third[1] - second[1])
                                  - (second[1] - first[1]) * (third[0] - second[0]))
        if any(abs(value) < 1e-10 for value in cross_products) or not (
                all(value > 0 for value in cross_products)
                or all(value < 0 for value in cross_products)):
            raise ValueError("calibration corners must form a convex ordered quadrilateral")
        area = abs(sum(corners[index][0] * corners[(index + 1) % 4][1]
                       - corners[(index + 1) % 4][0] * corners[index][1]
                       for index in range(4))) / 2.0
        if area < 0.02:
            raise ValueError("calibration region is too small for reliable mapping")
        if len(display_size) != 2 or any(isinstance(v, bool) or int(v) <= 0 for v in display_size):
            raise ValueError("display_size must contain positive width and height")
        width, height = int(display_size[0]), int(display_size[1])
        target = ((0.0, 0.0), (width - 1.0, 0.0),
                  (width - 1.0, height - 1.0), (0.0, height - 1.0))
        equations, values = [], []
        for (x, y), (u, v) in zip(corners, target):
            equations.append([x, y, 1.0, 0.0, 0.0, 0.0, -u*x, -u*y])
            values.append(u)
            equations.append([0.0, 0.0, 0.0, x, y, 1.0, -v*x, -v*y])
            values.append(v)
        matrix = _solve(equations, values) + (1.0,)
        return cls(corners, (width, height), matrix)

    def map_point(self, point: Point, clamp=True) -> Point:
        x, y = _point(point, "point")
        a, b, c, d, e, f, g, h, i = self.matrix
        denominator = g*x + h*y + i
        if abs(denominator) < 1e-10:
            raise ValueError("point maps to an invalid projective position")
        sx = (a*x + b*y + c) / denominator
        sy = (d*x + e*y + f) / denominator
        if not math.isfinite(sx) or not math.isfinite(sy):
            raise ValueError("point maps to a non-finite display position")
        if clamp:
            sx = min(max(sx, 0.0), self.display_size[0] - 1.0)
            sy = min(max(sy, 0.0), self.display_size[1] - 1.0)
        return sx, sy

    def save(self, path):
        """Persist calibration corners and display geometry as versioned JSON."""
        payload = {
            "schema_version": 1,
            "source_corners": [list(point) for point in self.source_corners],
            "display_size": list(self.display_size),
        }
        Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path, expected_display_size=None):
        """Load calibration and reject unsupported or mismatched display setup."""
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("schema_version") != 1:
                raise ValueError("unsupported calibration schema")
            size = tuple(payload["display_size"])
            if expected_display_size is not None and size != tuple(expected_display_size):
                raise ValueError("calibration display size does not match current display")
            return cls.from_corners(payload["source_corners"], size)
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("could not load calibration: {}".format(error)) from error


class ExponentialSmoother:
    """Low-cost coordinate smoothing. alpha=1 disables smoothing."""
    def __init__(self, alpha=0.45):
        if not math.isfinite(alpha) or not 0.0 < alpha <= 1.0:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = float(alpha)
        self._value: Optional[Point] = None

    def reset(self):
        self._value = None

    def update(self, point: Point) -> Point:
        x, y = _point(point, "point")
        if self._value is None:
            self._value = (x, y)
        else:
            old_x, old_y = self._value
            self._value = (old_x + self.alpha * (x - old_x),
                           old_y + self.alpha * (y - old_y))
        return self._value


@dataclass(frozen=True)
class HandTrackingObservation:
    """One timestamped frame's tracked hand positions; confidence stays unknown."""
    timestamp: float
    hands: Tuple[Tuple[str, Point], ...]
    source: str = "camera_0"
    gestures: Tuple[Tuple[str, str], ...] = ()

    def __post_init__(self):
        if not math.isfinite(self.timestamp):
            raise ValueError("timestamp must be finite")
        if not self.source.strip():
            raise ValueError("source must be non-empty")
        ids = set()
        for hand_id, point in self.hands:
            if not hand_id or hand_id in ids:
                raise ValueError("hand ids must be unique and non-empty")
            ids.add(hand_id)
            _point(point, "hand position")
        if any(hand_id not in ids or not gesture for hand_id, gesture in self.gestures):
            raise ValueError("gesture observations must refer to a tracked hand")


class CalibrationWorkflow:
    """Collect stable real camera-space samples for four displayed targets."""
    TARGETS = ((0.10, 0.10), (0.90, 0.10), (0.90, 0.90), (0.10, 0.90))

    def __init__(self, required_frames=12, target_tolerance=0.10, max_jitter=0.018):
        if required_frames < 3 or target_tolerance <= 0 or max_jitter <= 0:
            raise ValueError("invalid calibration stability settings")
        self.required_frames = required_frames
        self.target_tolerance = target_tolerance
        self.max_jitter = max_jitter
        self.reset()

    def reset(self):
        self._index = 0
        self._samples = []
        self._corners = []
        self.error = ""

    @property
    def target_index(self):
        return self._index

    @property
    def target(self):
        return self.TARGETS[self._index] if self._index < len(self.TARGETS) else None

    @property
    def progress(self):
        return len(self._corners), len(self.TARGETS)

    @property
    def stable_frames(self):
        return len(self._samples)

    @property
    def complete(self):
        return self._index == len(self.TARGETS)

    @staticmethod
    def _distance(first, second):
        return math.hypot(first[0] - second[0], first[1] - second[1])

    def observe(self, observation: HandTrackingObservation):
        if self.complete:
            return
        target = self.target
        if not observation.hands:
            self._samples.clear()
            self.error = "Hand not detected. Return your fingertip to the target."
            return
        _hand_id, point = min(observation.hands,
                              key=lambda item: self._distance(item[1], target))
        if self._distance(point, target) > self.target_tolerance:
            self._samples.clear()
            self.error = "Move the index fingertip onto the target marker."
            return
        proposed = self._samples + [point]
        center = (sum(p[0] for p in proposed) / len(proposed),
                  sum(p[1] for p in proposed) / len(proposed))
        if any(self._distance(sample, center) > self.max_jitter for sample in proposed):
            self._samples = [point]
            self.error = "Hold your fingertip steady."
            return
        self._samples = proposed[-self.required_frames:]
        self.error = "Stable: press Space to capture this target."

    def capture(self):
        if self.complete:
            self.error = "Calibration is already complete."
            return False
        if len(self._samples) < self.required_frames:
            self.error = "Not enough stable camera observations yet."
            return False
        average = (sum(p[0] for p in self._samples) / len(self._samples),
                   sum(p[1] for p in self._samples) / len(self._samples))
        if self._distance(average, self.target) > self.target_tolerance:
            self._samples.clear()
            self.error = "Sample missed the target. Please hold on the marker again."
            return False
        if any(self._distance(average, corner) < 0.05 for corner in self._corners):
            self._samples.clear()
            self.error = "Calibration targets are too close together; restart calibration."
            return False
        self._corners.append(average)
        self._index += 1
        self._samples.clear()
        self.error = "Target captured. Continue to the next marker."
        return True

    def build(self, display_size):
        if not self.complete:
            raise ValueError("calibration is incomplete")
        return PerspectiveCalibration.from_corners(self._corners, display_size)


@dataclass(frozen=True)
class MappedHandObservation:
    """Screen-pixel hand positions produced from a timestamped camera frame."""
    timestamp: float
    hands: Tuple[Tuple[str, Point], ...]
    interaction_state: "InteractionState"


class SpatialInteractionEngine:
    """Map and smooth one/two-hand observations without desktop side effects."""
    def __init__(self, calibration: PerspectiveCalibration, smoothing_alpha=0.45):
        if not isinstance(calibration, PerspectiveCalibration):
            raise ValueError("a valid perspective calibration is required")
        self.calibration = calibration
        self.smoothing_alpha = smoothing_alpha
        self.state_machine = InteractionStateMachine()
        self._smoothers = {}
        self._last_timestamp = None

    @property
    def state(self):
        return self.state_machine.state

    def arm(self):
        return self.state_machine.arm()

    def disarm(self):
        self._smoothers.clear()
        return self.state_machine.disarm()

    def clutch(self, engaged):
        return self.state_machine.clutch(engaged)

    def process(self, observation: HandTrackingObservation, now=None,
                max_age_seconds=None) -> MappedHandObservation:
        if not isinstance(observation, HandTrackingObservation):
            raise ValueError("observation must be a HandTrackingObservation")
        if self._last_timestamp is not None and observation.timestamp <= self._last_timestamp:
            raise ValueError("hand observations must have strictly increasing timestamps")
        self._last_timestamp = observation.timestamp
        if max_age_seconds is not None:
            if (now is None or not math.isfinite(now) or not math.isfinite(max_age_seconds)
                    or max_age_seconds <= 0):
                raise ValueError("valid now and positive max_age_seconds are required together")
            if observation.timestamp > now + 0.05 or now - observation.timestamp > max_age_seconds:
                self.state_machine.tracking(False)
                self._smoothers.clear()
                return MappedHandObservation(observation.timestamp, (), self.state)
        self.state_machine.tracking(bool(observation.hands))
        present = {hand_id for hand_id, _ in observation.hands}
        for stale_id in set(self._smoothers) - present:
            del self._smoothers[stale_id]
        mapped = []
        for hand_id, point in observation.hands:
            screen_point = self.calibration.map_point(point)
            smoother = self._smoothers.get(hand_id)
            if smoother is None:
                smoother = ExponentialSmoother(self.smoothing_alpha)
                self._smoothers[hand_id] = smoother
            mapped.append((hand_id, smoother.update(screen_point)))
        return MappedHandObservation(observation.timestamp, tuple(mapped), self.state)


class AirPointerController:
    """Intentional pinch-clutched pointer controller over the spatial engine."""
    _CLUTCH_GESTURES = frozenset(("PINCH_MAJOR", "PINCH_MINOR"))

    def __init__(self, engine: SpatialInteractionEngine, pointer_sink,
                 max_observation_age=0.25):
        if not isinstance(engine, SpatialInteractionEngine) or max_observation_age <= 0:
            raise ValueError("valid engine and positive observation age are required")
        if not callable(getattr(pointer_sink, "show_at", None)) or not callable(
                getattr(pointer_sink, "hide", None)):
            raise ValueError("pointer_sink must provide show_at() and hide()")
        self.engine = engine
        self.pointer_sink = pointer_sink
        self.max_observation_age = max_observation_age
        self._armed = False
        self._lock = threading.RLock()

    @property
    def armed(self):
        with self._lock:
            return self._armed

    @property
    def state(self):
        return self.engine.state

    def arm(self):
        with self._lock:
            self._armed = True
            self.engine.arm()
            self.pointer_sink.hide()
            return self.engine.state

    def disarm(self):
        with self._lock:
            self._armed = False
            self.engine.disarm()
            self.pointer_sink.hide()
            return self.engine.state

    def process(self, observation: HandTrackingObservation, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self._armed:
                self.pointer_sink.hide()
                return self.engine.state
            try:
                mapped = self.engine.process(observation, now=now,
                                             max_age_seconds=self.max_observation_age)
            except ValueError:
                self.engine.state_machine.tracking(False)
                self.engine._smoothers.clear()
                self.pointer_sink.hide()
                return self.engine.state
            if not mapped.hands:
                self.pointer_sink.hide()
                return mapped.interaction_state
            pinch_ids = {hand_id for hand_id, gesture in observation.gestures
                         if gesture in self._CLUTCH_GESTURES}
            # Two simultaneous clutch gestures are ambiguous; require a neutral release.
            self.engine.clutch(len(pinch_ids) == 1)
            if self.engine.state.value != "active":
                self.pointer_sink.hide()
                return self.engine.state
            selected = next(((hand_id, point) for hand_id, point in mapped.hands
                             if hand_id in pinch_ids), None)
            if selected is None:
                self.pointer_sink.hide()
            else:
                try:
                    shown = self.pointer_sink.show_at(*selected[1])
                except Exception:
                    shown = False
                if shown is False:
                    self.engine.state_machine.tracking(False)
                    self.engine._smoothers.clear()
                    self.pointer_sink.hide()
            return self.engine.state


class ObservationDispatcher:
    """Deliver observations off the camera thread with bounded latest-frame data."""
    def __init__(self, consumer, capacity=2, on_error=None):
        if not callable(consumer):
            raise ValueError("consumer must be callable")
        if isinstance(capacity, bool) or capacity < 1:
            raise ValueError("capacity must be positive")
        self._consumer = consumer
        self._on_error = on_error
        self._queue = queue.Queue(maxsize=capacity)
        self._closed = threading.Event()
        self._submit_lock = threading.Lock()
        self._worker = threading.Thread(target=self._run,
                                        name="spatial-observations", daemon=True)
        self._worker.start()

    def submit(self, observation):
        with self._submit_lock:
            if self._closed.is_set():
                return False
            try:
                self._queue.put_nowait(observation)
            except queue.Full:
                # Prefer recent position to stale position for real-time interaction.
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(observation)
                except queue.Full:
                    return False
            return True

    def _run(self):
        while not self._closed.is_set():
            try:
                observation = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if observation is None:
                return
            try:
                self._consumer(observation)
            except Exception as error:
                if self._on_error is not None:
                    try:
                        self._on_error(error)
                    except Exception:
                        pass

    def close(self, timeout=0.5):
        with self._submit_lock:
            self._closed.set()
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                try:
                    self._queue.get_nowait()
                    self._queue.put_nowait(None)
                except queue.Empty:
                    pass
        if threading.current_thread() is not self._worker:
            self._worker.join(timeout=max(0.0, timeout))


class InteractionState(str, Enum):
    INACTIVE = "inactive"
    READY = "ready"
    ACTIVE = "active"
    SUSPENDED = "suspended"


class InteractionStateMachine:
    """Small explicit lifecycle state machine with a deliberate clutch."""
    def __init__(self):
        self.state = InteractionState.INACTIVE
        self._has_tracking = False

    def arm(self):
        self.state = (InteractionState.READY if self._has_tracking
                      else InteractionState.SUSPENDED)
        return self.state

    def disarm(self):
        self.state = InteractionState.INACTIVE
        return self.state

    def tracking(self, available: bool):
        self._has_tracking = bool(available)
        if self.state == InteractionState.INACTIVE:
            return self.state
        if not available:
            self.state = InteractionState.SUSPENDED
        elif self.state == InteractionState.SUSPENDED:
            self.state = InteractionState.READY
        return self.state

    def clutch(self, engaged: bool):
        if self.state == InteractionState.INACTIVE:
            return self.state
        if not self._has_tracking:
            self.state = InteractionState.SUSPENDED
        elif engaged:
            self.state = InteractionState.ACTIVE
        elif self.state == InteractionState.ACTIVE:
            self.state = InteractionState.READY
        return self.state


@dataclass(frozen=True)
class GestureTransition:
    previous: Optional[str]
    current: Optional[str]
    stable_frames: int


class GestureStabilizer:
    """Require consecutive observations before publishing a gesture edge."""
    def __init__(self, required_frames=5):
        if isinstance(required_frames, bool) or required_frames < 1:
            raise ValueError("required_frames must be at least one")
        self.required_frames = required_frames
        self.current: Optional[str] = None
        self._candidate: Optional[str] = None
        self._count = 0

    def update(self, gesture: Optional[str]) -> Optional[GestureTransition]:
        if gesture is not None and not gesture.strip():
            raise ValueError("gesture must be non-empty or None")
        if gesture == self._candidate:
            self._count += 1
        else:
            self._candidate, self._count = gesture, 1
        if self._count < self.required_frames or gesture == self.current:
            return None
        previous, self.current = self.current, gesture
        return GestureTransition(previous, self.current, self._count)
