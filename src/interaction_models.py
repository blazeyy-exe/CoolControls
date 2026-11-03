"""Validated records passed between Presenter Mode components."""

import math
import uuid
from dataclasses import dataclass, field
from typing import ClassVar, Optional, Tuple


def _validate_observation(timestamp, source, confidence):
    if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
        raise ValueError("observation timestamp must be a finite number")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("observation source must be a non-empty string")
    if confidence is not None and (isinstance(confidence, bool)
                                   or not isinstance(confidence, (int, float))
                                   or not math.isfinite(confidence)
                                   or confidence < 0.0 or confidence > 1.0):
        raise ValueError("confidence must be between 0 and 1, or None when unknown")


def _validate_session(session_id):
    if session_id is not None and (not isinstance(session_id, str) or not session_id.strip()):
        raise ValueError("session_id must be a non-empty string or None")


@dataclass(frozen=True)
class SpeechObservation:
    text: str
    timestamp: float
    source: str = "speech"
    confidence: Optional[float] = None
    uncertainty: Optional[str] = "recognizer confidence is unavailable"
    session_id: Optional[str] = None
    context_generation: int = 0
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    event_type: ClassVar[str] = "input.transcript"

    def __post_init__(self):
        _validate_observation(self.timestamp, self.source, self.confidence)
        if self.uncertainty is not None and not isinstance(self.uncertainty, str):
            raise ValueError("uncertainty must be a string or None")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("speech text must be a non-empty string")
        _validate_session(self.session_id)
        if not isinstance(self.context_generation, int) or self.context_generation < 0:
            raise ValueError("context_generation must be a non-negative integer")


@dataclass(frozen=True)
class GestureObservation:
    gesture: str
    timestamp: float
    source: str = "camera_0"
    stable_frames: int = 0
    confidence: Optional[float] = None
    uncertainty: Optional[str] = "classifier confidence is not calibrated"
    session_id: Optional[str] = None
    context_generation: int = 0
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    event_type: ClassVar[str] = "gesture.classified"

    def __post_init__(self):
        _validate_observation(self.timestamp, self.source, self.confidence)
        if self.uncertainty is not None and not isinstance(self.uncertainty, str):
            raise ValueError("uncertainty must be a string or None")
        if not isinstance(self.gesture, str) or not self.gesture.strip():
            raise ValueError("gesture must be a non-empty string")
        if not isinstance(self.stable_frames, int) or self.stable_frames < 0:
            raise ValueError("stable_frames must be a non-negative integer")
        if not isinstance(self.context_generation, int) or self.context_generation < 0:
            raise ValueError("context_generation must be a non-negative integer")
        _validate_session(self.session_id)


@dataclass(frozen=True)
class IntentInterpretation:
    intent_id: str
    source_event_ids: Tuple[str, ...]
    timestamp: float
    session_id: Optional[str] = None
    confidence: Optional[float] = None
    interpretation_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self):
        if (not isinstance(self.intent_id, str) or not self.intent_id.strip()
                or not isinstance(self.timestamp, (int, float))
                or not math.isfinite(self.timestamp)):
            raise ValueError("intent and finite timestamp are required")
        if (not isinstance(self.source_event_ids, tuple)
                or any(not isinstance(item, str) or not item for item in self.source_event_ids)):
            raise ValueError("source_event_ids must be a tuple of non-empty event ids")
        _validate_session(self.session_id)
        if self.confidence is not None and (isinstance(self.confidence, bool)
                                            or not isinstance(self.confidence, (int, float))
                                            or not math.isfinite(self.confidence)
                                            or not 0.0 <= self.confidence <= 1.0):
            raise ValueError("confidence must be between 0 and 1, or None when unknown")


@dataclass(frozen=True)
class ActionProposal:
    action_id: str
    arguments: Tuple[Tuple[str, object], ...] = ()
    source_event_ids: Tuple[str, ...] = ()
    session_id: Optional[str] = None
    created_at: Optional[float] = None
    proposal_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self):
        if not isinstance(self.action_id, str) or not self.action_id.strip():
            raise ValueError("action_id must be a non-empty string")
        if not isinstance(self.arguments, tuple) or any(
                not isinstance(item, tuple) or len(item) != 2 or not isinstance(item[0], str)
                for item in self.arguments):
            raise ValueError("arguments must be a tuple of (name, value) pairs")
        if len({item[0] for item in self.arguments}) != len(self.arguments):
            raise ValueError("argument names must be unique")
        if (not isinstance(self.source_event_ids, tuple)
                or any(not isinstance(item, str) or not item for item in self.source_event_ids)):
            raise ValueError("source_event_ids must be a tuple of non-empty event ids")
        _validate_session(self.session_id)
        if self.created_at is not None and (not isinstance(self.created_at, (int, float))
                                            or not math.isfinite(self.created_at)):
            raise ValueError("created_at must be finite when provided")


@dataclass(frozen=True)
class ActionValidation:
    proposal_id: str
    accepted: bool
    reason: str
    timestamp: float

    def __post_init__(self):
        if (not isinstance(self.timestamp, (int, float)) or not math.isfinite(self.timestamp)
                or not isinstance(self.accepted, bool)):
            raise ValueError("validation timestamp must be finite")
        if not isinstance(self.reason, str):
            raise ValueError("validation reason must be a string")


@dataclass(frozen=True)
class ActionExecution:
    proposal_id: str
    action_id: str
    started_at: float
    completed_at: float
    status: str
    detail: str = ""

    def __post_init__(self):
        if (not self.proposal_id or not self.action_id
                or not isinstance(self.started_at, (int, float))
                or not isinstance(self.completed_at, (int, float))
                or not math.isfinite(self.started_at) or not math.isfinite(self.completed_at)
                or self.completed_at < self.started_at
                or self.status not in ("sent", "failed")):
            raise ValueError("invalid action execution record")


@dataclass(frozen=True)
class ActionResult:
    action_id: str
    succeeded: bool
    message: str
    proposal_id: Optional[str] = None
    timestamp: Optional[float] = None
    result_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self):
        if (not isinstance(self.action_id, str) or not self.action_id.strip()
                or not isinstance(self.succeeded, bool) or not isinstance(self.message, str)):
            raise ValueError("action result requires an id, boolean status, and message")
        if self.timestamp is not None and (not isinstance(self.timestamp, (int, float))
                                           or not math.isfinite(self.timestamp)):
            raise ValueError("result timestamp must be finite when provided")
