"""Small, time-limited context store for a single Presenter Mode session."""

import threading
import time
import uuid
import math
from collections import deque
from dataclasses import dataclass
from dataclasses import replace
from typing import Optional, Tuple

from interaction_models import (ActionExecution, ActionProposal, ActionResult, ActionValidation,
                                GestureObservation, IntentInterpretation,
                                SpeechObservation)


@dataclass(frozen=True)
class ContextSnapshot:
    mode: str
    session_id: Optional[str]
    generation: int
    observations: Tuple[object, ...]
    interpretations: Tuple[IntentInterpretation, ...]
    proposals: Tuple[ActionProposal, ...]
    validations: Tuple[ActionValidation, ...]
    executions: Tuple[ActionExecution, ...]
    results: Tuple[ActionResult, ...]


class InteractionContext:
    """Retains only recent events and action records; no long-term memory."""

    def __init__(self, clock=time.monotonic, speech_ttl=8.0, gesture_ttl=1.5,
                 record_ttl=30.0, capacity=40):
        if (any(not isinstance(ttl, (int, float)) or not math.isfinite(ttl) or ttl <= 0
                for ttl in (speech_ttl, gesture_ttl, record_ttl))
                or not isinstance(capacity, int) or capacity < 1):
            raise ValueError("TTLs and capacity must be positive")
        self._clock = clock
        self._speech_ttl = speech_ttl
        self._gesture_ttl = gesture_ttl
        self._record_ttl = record_ttl
        self._lock = threading.RLock()
        self._mode = "inactive"
        self._session_id = None
        self._generation = 0
        self._observations = deque(maxlen=capacity)
        self._interpretations = deque(maxlen=capacity)
        self._proposals = deque(maxlen=capacity)
        self._validations = deque(maxlen=capacity)
        self._executions = deque(maxlen=capacity)
        self._results = deque(maxlen=capacity)

    @property
    def mode(self):
        with self._lock:
            return self._mode

    @property
    def session_id(self):
        with self._lock:
            return self._session_id

    @property
    def generation(self):
        with self._lock:
            return self._generation

    def token(self):
        """Return mode/session/generation atomically for timestamped input capture."""
        with self._lock:
            return self._mode, self._session_id, self._generation

    def is_armed(self):
        return self.mode == "armed"

    def start_session(self):
        with self._lock:
            self._clear_records()
            self._session_id = str(uuid.uuid4())
            self._generation += 1
            self._mode = "armed"
            return self._session_id

    def end_session(self, result=None):
        with self._lock:
            self._clear_records()
            self._session_id = None
            self._generation += 1
            self._mode = "inactive"
            if result is not None:
                self._results.append((self._clock(), result))

    def record_observation(self, observation):
        with self._lock:
            if not isinstance(observation, (SpeechObservation, GestureObservation)):
                raise TypeError("unsupported observation type")
            self._expire()
            if observation.context_generation != self._generation:
                return None
            if any(item.event_id == observation.event_id for _, item in self._observations):
                return None
            if observation.session_id and observation.session_id != self._session_id:
                return None
            session_observation = replace(observation, session_id=self._session_id)
            if self._is_expired(session_observation.timestamp, self._ttl_for(session_observation)):
                return None
            self._observations.append((self._clock(), session_observation))
            return session_observation

    def has_observations(self, event_ids, session_id):
        with self._lock:
            self._expire()
            available = {item.event_id for _, item in self._observations
                         if item.session_id == session_id}
            return bool(event_ids) and set(event_ids).issubset(available)

    def record_interpretation(self, interpretation):
        with self._lock:
            self._expire()
            self._interpretations.append((self._clock(), interpretation))

    def record_proposal(self, proposal):
        with self._lock:
            self._expire()
            self._proposals.append((self._clock(), proposal))

    def record_validation(self, validation):
        with self._lock:
            self._expire()
            self._validations.append((self._clock(), validation))

    def record_result(self, result):
        with self._lock:
            self._expire()
            self._results.append((self._clock(), result))

    def record_execution(self, execution):
        with self._lock:
            self._expire()
            self._executions.append((self._clock(), execution))

    def snapshot(self):
        with self._lock:
            self._expire()
            return ContextSnapshot(
                mode=self._mode,
                session_id=self._session_id,
                generation=self._generation,
                observations=tuple(sorted((item for _, item in self._observations),
                                          key=lambda item: item.timestamp)),
                interpretations=tuple(item for _, item in self._interpretations),
                proposals=tuple(item for _, item in self._proposals),
                validations=tuple(item for _, item in self._validations),
                executions=tuple(item for _, item in self._executions),
                results=tuple(item for _, item in self._results),
            )

    def _clear_records(self):
        for records in (self._observations, self._interpretations, self._proposals,
                        self._validations, self._executions, self._results):
            records.clear()

    def _expire(self):
        now = self._clock()
        fresh_observations = [
            (stored_at, item) for stored_at, item in self._observations
            if not self._is_expired(item.timestamp, self._ttl_for(item))
        ]
        self._observations.clear()
        self._observations.extend(fresh_observations)
        for records in (self._interpretations, self._proposals,
                        self._validations, self._executions, self._results):
            # These records use their creation time, unlike sensor observations
            # whose original capture timestamp determines expiration.
            while records:
                stored_at, _ = records[0]
                if now - stored_at <= self._record_ttl:
                    break
                records.popleft()

    def _ttl_for(self, observation):
        if isinstance(observation, SpeechObservation):
            return self._speech_ttl
        if isinstance(observation, GestureObservation):
            return self._gesture_ttl
        raise TypeError("unsupported observation type")

    def _is_expired(self, timestamp, ttl):
        age = self._clock() - timestamp
        return age > ttl or age < -1.0
