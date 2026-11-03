"""Application-level coordination for Airspace's existing desktop subsystems.

The camera/gesture/spatial/overlay code remains in its existing modules. This
controller owns lifecycle policy, validated configuration, and a bounded event
queue that the Eel UI loop drains outside the camera-processing thread.
"""

import json
import logging
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from airspace_config import AirspaceConfig


class ApplicationState(str, Enum):
    INITIALIZING = "initializing"
    READY = "ready"
    CAMERA_UNAVAILABLE = "camera_unavailable"
    TRACKING = "tracking"
    CALIBRATING = "calibrating"
    INTERACTION_ARMED = "interaction_armed"
    INTERACTION_SUSPENDED = "interaction_suspended"
    ERROR = "error"
    STOPPING = "stopping"
    STOPPED = "stopped"


class ApplicationStateMachine:
    """Explicitly validate lifecycle transitions before publishing them."""
    _ALLOWED = {
        ApplicationState.INITIALIZING: {
            ApplicationState.READY, ApplicationState.CAMERA_UNAVAILABLE,
            ApplicationState.TRACKING, ApplicationState.CALIBRATING,
            ApplicationState.INTERACTION_ARMED, ApplicationState.INTERACTION_SUSPENDED,
            ApplicationState.ERROR, ApplicationState.STOPPING,
        },
        ApplicationState.READY: {
            ApplicationState.INITIALIZING, ApplicationState.CAMERA_UNAVAILABLE,
            ApplicationState.TRACKING, ApplicationState.CALIBRATING,
            ApplicationState.INTERACTION_ARMED, ApplicationState.INTERACTION_SUSPENDED,
            ApplicationState.ERROR, ApplicationState.STOPPING, ApplicationState.STOPPED,
        },
        ApplicationState.CAMERA_UNAVAILABLE: {
            ApplicationState.INITIALIZING, ApplicationState.READY,
            ApplicationState.ERROR, ApplicationState.STOPPING,
        },
        ApplicationState.TRACKING: {
            ApplicationState.READY, ApplicationState.CALIBRATING,
            ApplicationState.INTERACTION_ARMED, ApplicationState.INTERACTION_SUSPENDED,
            ApplicationState.ERROR, ApplicationState.STOPPING,
        },
        ApplicationState.CALIBRATING: {
            ApplicationState.READY, ApplicationState.TRACKING,
            ApplicationState.INTERACTION_ARMED, ApplicationState.INTERACTION_SUSPENDED,
            ApplicationState.ERROR, ApplicationState.STOPPING,
        },
        ApplicationState.INTERACTION_ARMED: {
            ApplicationState.READY, ApplicationState.TRACKING,
            ApplicationState.CALIBRATING, ApplicationState.INTERACTION_SUSPENDED,
            ApplicationState.ERROR, ApplicationState.STOPPING,
        },
        ApplicationState.INTERACTION_SUSPENDED: {
            ApplicationState.READY, ApplicationState.TRACKING,
            ApplicationState.CALIBRATING, ApplicationState.INTERACTION_ARMED,
            ApplicationState.ERROR, ApplicationState.STOPPING,
        },
        ApplicationState.ERROR: {
            ApplicationState.INITIALIZING, ApplicationState.CAMERA_UNAVAILABLE,
            ApplicationState.READY, ApplicationState.STOPPING,
        },
        ApplicationState.STOPPING: {ApplicationState.STOPPED, ApplicationState.ERROR},
        ApplicationState.STOPPED: {ApplicationState.INITIALIZING},
    }

    def __init__(self, state=ApplicationState.READY):
        self.state = state

    def transition(self, state):
        state = state if isinstance(state, ApplicationState) else ApplicationState(state)
        if state == self.state:
            return False
        if state not in self._ALLOWED[self.state]:
            raise ValueError("invalid application state transition: {} -> {}".format(
                self.state.value, state.value))
        self.state = state
        return True


@dataclass(frozen=True)
class ApplicationEvent:
    event_id: str
    event_type: str
    timestamp: str
    payload: dict
    schema_version: int = 1

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "payload": dict(self.payload),
        }


def create_application_logger(path):
    """Create a rotating, privacy-conscious runtime log; never log image data."""
    logger = logging.getLogger("airspace.application")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(getattr(handler, "baseFilename", None) == str(Path(path).resolve())
               for handler in logger.handlers):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3,
                                           encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s"))
        log_queue = queue.SimpleQueue()

        class DaemonQueueListener(QueueListener):
            def start(self):
                self._thread = threading.Thread(target=self._monitor,
                                                name="airspace-log-writer", daemon=True)
                self._thread.start()

        listener = DaemonQueueListener(log_queue, file_handler,
                                       respect_handler_level=True)
        listener.start()
        logger.addHandler(QueueHandler(log_queue))
        logger._airspace_listener = listener
    return logger


class ApplicationController:
    """Coordinate camera lifecycle, interaction ownership, and UI status."""
    COMMANDS = frozenset((
        "start_camera", "stop_camera", "start_tracking", "stop_tracking", "start_calibration",
        "arm_air_pointer", "disarm_air_pointer", "update_preferences",
        "shutdown",
    ))
    _FRONTEND_PREFERENCE_FIELDS = frozenset((
        "camera_index", "camera_width", "camera_height", "tracking_confidence",
        "pointer_smoothing_alpha", "preferred_interaction_mode",
    ))

    def __init__(self, presenter_mode=None, config_path=None, log_path=None,
                 camera_factory=None, event_capacity=128, clock=time.monotonic,
                 logger=None):
        if isinstance(event_capacity, bool) or not isinstance(event_capacity, int) \
                or event_capacity < 1:
            raise ValueError("event_capacity must be a positive integer")
        root = Path(__file__).resolve().parents[1]
        self.config_path = Path(config_path or root / "airspace_config.json")
        self.log_path = Path(log_path or root / "logs" / "airspace.log")
        self.logger = logger or create_application_logger(self.log_path)
        self._log_listener = getattr(self.logger, "_airspace_listener", None)
        self._log_listener_closed = False
        self.presenter_mode = presenter_mode
        self._camera_factory = camera_factory
        self._clock = clock
        self._lock = threading.RLock()
        self._events = queue.Queue(maxsize=event_capacity)
        self._commands = queue.Queue(maxsize=16)
        self._stop_requested = threading.Event()
        self._worker = None
        self._camera = None
        self._machine = ApplicationStateMachine()
        self._camera_connected = False
        self._tracking_started = False
        self._hand_detected = False
        self._calibrating = False
        self._calibration_status = "unknown"
        self._pointer_armed = False
        self._pointer_active = False
        self._camera_failed = False
        self._error_message = None
        self._stopping = False
        self._shutdown = False
        self._last_status_event = 0.0
        self._device_info = {"camera_index": None, "resolution": None, "fps": None}
        try:
            self.config = AirspaceConfig.load(self.config_path)
        except ValueError as error:
            self.config = AirspaceConfig()
            self.logger.exception("configuration_load_failed")
            self._error_message = "Preferences could not be loaded; using safe defaults."
            self._emit("runtime_error", {
                "message": self._error_message, "code": "configuration_load_failed"})
            self._transition(ApplicationState.ERROR)

    @property
    def state(self):
        with self._lock:
            return self._machine.state

    @property
    def tracking_active(self):
        with self._lock:
            return self._camera_connected and self._tracking_started

    @property
    def pointer_armed(self):
        with self._lock:
            return self._pointer_armed

    def _emit(self, event_type, payload=None):
        event = ApplicationEvent(
            event_id="airspace-{}".format(time.time_ns()),
            event_type=event_type,
            timestamp=datetime.now(timezone.utc).isoformat(),
            payload=payload or {},
        )
        self.logger.info("event=%s payload=%s", event_type,
                         json.dumps(event.payload, sort_keys=True, default=str))
        try:
            self._events.put_nowait(event)
        except queue.Full:
            try:
                self._events.get_nowait()
            except queue.Empty:
                pass
            try:
                self._events.put_nowait(event)
            except queue.Full:
                pass
        return event

    def _transition(self, new_state):
        old_state = self._machine.state
        try:
            changed = self._machine.transition(new_state)
        except ValueError:
            self.logger.exception("invalid_state_transition old=%s new=%s",
                                  old_state.value, new_state.value)
            return False
        if changed:
            self._emit("app_state_changed", {
                "previous": old_state.value, "state": new_state.value})
        return changed

    def _refresh_state(self):
        if self._shutdown:
            next_state = ApplicationState.STOPPED
        elif self._stopping:
            next_state = ApplicationState.STOPPING
        elif self._error_message and not self._camera_failed:
            next_state = ApplicationState.ERROR
        elif self._camera_failed:
            next_state = ApplicationState.CAMERA_UNAVAILABLE
        elif self._calibrating:
            next_state = ApplicationState.CALIBRATING
        elif self._pointer_armed and not self._hand_detected:
            next_state = ApplicationState.INTERACTION_SUSPENDED
        elif self._pointer_armed:
            next_state = ApplicationState.INTERACTION_ARMED
        elif self.presenter_mode is not None and self.presenter_mode.is_armed():
            next_state = ApplicationState.INTERACTION_ARMED
        elif self._hand_detected:
            next_state = ApplicationState.TRACKING
        elif self._camera_connected or (self._worker and self._worker.is_alive()):
            next_state = ApplicationState.READY
        else:
            next_state = ApplicationState.READY
        self._transition(next_state)

    def snapshot(self):
        with self._lock:
            presenter_armed = bool(self.presenter_mode and self.presenter_mode.is_armed())
            mode = ("air_pointer" if self._pointer_armed else
                    "presenter_mode" if presenter_armed else
                    "legacy_mouse" if self._camera_connected else "none")
            return {
                "schema_version": 1,
                "state": self._machine.state.value,
                "camera": {
                    "connected": self._camera_connected,
                    "tracking_started": self._tracking_started,
                    "hand_detected": self._hand_detected,
                    "device": dict(self._device_info),
                },
                "calibration": {
                    "status": self._calibration_status,
                    "profile": self.config.calibration_profile,
                },
                "interaction": {
                    "active_mode": mode,
                    "air_pointer_armed": self._pointer_armed,
                    "air_pointer_active": self._pointer_active,
                },
                "error": self._error_message,
                "preferences": self.config.public_dict(),
            }

    def drain_events(self, limit=32):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("event limit must be a positive integer")
        events = []
        for _ in range(limit):
            try:
                events.append(self._events.get_nowait().to_dict())
            except queue.Empty:
                break
        return events

    def _default_camera_factory(self):
        from Gesture_Controller import GestureController
        resolution = ((self.config.camera_width, self.config.camera_height)
                      if self.config.camera_width is not None else None)
        return GestureController(
            camera_index=self.config.camera_index,
            camera_resolution=resolution,
            tracking_confidence=self.config.tracking_confidence,
            smoothing_alpha=self.config.pointer_smoothing_alpha,
            calibration_profile=self.config.calibration_profile,
            lifecycle_callback=self._camera_event,
        )

    def start_tracking(self):
        with self._lock:
            if self._shutdown:
                return self._result(False, "application_stopped", "Airspace is shutting down.")
            if self._worker is not None and self._worker.is_alive():
                return self._result(False, "already_running", "Hand tracking is already running.")
            self._stop_requested.clear()
            self._stopping = False
            self._camera_failed = False
            self._error_message = None
            self._camera_connected = False
            self._tracking_started = False
            self._hand_detected = False
            self._calibrating = False
            self._pointer_armed = False
            self._pointer_active = False
            while True:
                try:
                    self._commands.get_nowait()
                except queue.Empty:
                    break
            self._transition(ApplicationState.INITIALIZING)
            self.logger.info("camera_start_requested camera_index=%d", self.config.camera_index)
            self._worker = threading.Thread(
                target=self._run_camera, name="airspace-camera-session", daemon=True)
            self._worker.start()
        return self._result(True, "starting", "Camera and hand tracking are starting.")

    def start_camera(self):
        """Start the current atomic camera-plus-tracking session."""
        return self.start_tracking()

    def _run_camera(self):
        camera = None
        failed_during_start = False
        try:
            factory = self._camera_factory or self._default_camera_factory
            camera = factory()
            with self._lock:
                self._camera = camera
            if self._stop_requested.is_set():
                camera.stop()
                return
            camera.start(
                presenter_mode=self.presenter_mode,
                spatial_observer=self._on_observation,
                control_queue=self._commands,
                runtime_callback=self._camera_event,
            )
        except Exception as error:
            failed_during_start = not self._camera_connected
            self.logger.exception("camera_session_failed")
            with self._lock:
                if failed_during_start and "Could not open camera" in str(error):
                    self._error_message = str(error)
                elif failed_during_start:
                    self._error_message = ("Camera could not be initialized. Check the selected "
                                           "camera and its permissions.")
                else:
                    self._error_message = "Hand tracking stopped after a runtime error."
                self._camera_failed = failed_during_start
                self._emit("runtime_error", {
                    "code": "camera_initialization_failed" if failed_during_start
                    else "camera_runtime_error",
                    "message": self._error_message,
                })
                self._refresh_state()
        finally:
            with self._lock:
                was_connected = self._camera_connected
                self._camera = None
                self._camera_connected = False
                self._tracking_started = False
                self._hand_detected = False
                self._pointer_active = False
                self._pointer_armed = False
                self._calibrating = False
                if was_connected:
                    self._emit("camera_disconnected", {"reason": "session_ended"})
                if self._stopping or self._shutdown:
                    self._stopping = False
                    self._transition(ApplicationState.STOPPED)
                elif failed_during_start:
                    self._transition(ApplicationState.CAMERA_UNAVAILABLE)
                elif self._error_message:
                    self._transition(ApplicationState.ERROR)
                else:
                    self._transition(ApplicationState.READY)
                self.logger.info("camera_session_stopped")
                if self._shutdown:
                    self._close_log_listener()

    def stop_tracking(self):
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                return self._result(False, "not_running", "Hand tracking is not running.")
            self._stopping = True
            self._stop_requested.set()
            self._transition(ApplicationState.STOPPING)
            camera = self._camera
            if camera is not None:
                camera.stop()
            self.logger.info("camera_stop_requested")
        return self._result(True, "stopping", "Hand tracking is stopping.")

    def stop_camera(self):
        """Stop the shared camera-plus-tracking session and release its resources."""
        return self.stop_tracking()

    def start_calibration(self):
        with self._lock:
            if not self.tracking_active:
                return self._result(False, "not_running", "Start hand tracking before calibration.")
            if self.presenter_mode is not None and self.presenter_mode.is_armed():
                return self._result(False, "mode_conflict", "Disarm Presenter Mode first.")
            if self._calibrating:
                return self._result(False, "already_calibrating", "Calibration is already active.")
            self._calibrating = True
            self._refresh_state()
            if not self._queue_control("start_calibration"):
                self._calibrating = False
                self._refresh_state()
                return self._result(False, "command_queue_full",
                                    "Camera is busy. Try calibration again shortly.")
        return self._result(True, "calibration_started", "Calibration was requested.")

    def arm_air_pointer(self):
        with self._lock:
            if not self.tracking_active:
                return self._result(False, "not_running", "Start hand tracking first.")
            if self._calibration_status != "ready":
                return self._result(False, "not_calibrated", "Complete calibration before arming Air Pointer.")
            if self.presenter_mode is not None and self.presenter_mode.is_armed():
                return self._result(False, "mode_conflict", "Disarm Presenter Mode first.")
            if self._pointer_armed:
                return self._result(False, "already_armed", "Air Pointer is already armed.")
            if not self._queue_control("arm_air_pointer"):
                return self._result(False, "command_queue_full",
                                    "Camera is busy. Try arming Air Pointer again shortly.")
            # Reserve mode ownership immediately before the camera worker drains
            # the queue, so Presenter Mode cannot arm during that brief interval.
            self._pointer_armed = True
            self._refresh_state()
            self._emit("interaction_mode_changed", {"active_mode": "air_pointer"})
        return self._result(True, "arming", "Air Pointer is being armed.")

    def disarm_air_pointer(self):
        with self._lock:
            if not self._pointer_armed:
                return self._result(False, "not_armed", "Air Pointer is not armed.")
            if not self._queue_control("disarm_air_pointer"):
                return self._result(False, "command_queue_full",
                                    "Camera is busy. Try disarming Air Pointer again shortly.")
        return self._result(True, "disarming", "Air Pointer is being disarmed.")

    def handle_presenter_speech(self, observation):
        """Serialize Presenter Mode arming with Air Pointer ownership changes."""
        command = " ".join(observation.text.lower().split())
        arm_commands = ("presenter mode", "start presenter mode",
                        "enable presenter mode", "presenter mode on")
        with self._lock:
            if command in arm_commands and self._pointer_armed:
                return True, None
            result = self.presenter_mode.handle_speech(observation)
            if result is not None and result.action_id in ("presenter.arm", "presenter.disarm"):
                self._emit("interaction_mode_changed", {
                    "active_mode": "presenter_mode" if result.action_id == "presenter.arm"
                    else ("legacy_mouse" if self._camera_connected else "none")})
                self._refresh_state()
            return False, result

    def _queue_control(self, command):
        try:
            self._commands.put_nowait({"command": command})
            return True
        except queue.Full:
            self.logger.warning("camera_command_queue_full command=%s", command)
            return False

    def update_preferences(self, preferences):
        if not isinstance(preferences, dict):
            return self._result(False, "invalid_preferences", "Preferences must be an object.")
        unexpected = set(preferences) - self._FRONTEND_PREFERENCE_FIELDS
        if unexpected:
            return self._result(False, "invalid_preferences", "Unsupported preference field.")
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return self._result(False, "tracking_active",
                                    "Stop tracking before changing camera preferences.")
            try:
                updated = AirspaceConfig.from_mapping(
                    dict(self.config.public_dict(), **preferences))
                updated.save(self.config_path)
            except (OSError, ValueError) as error:
                self.logger.exception("preference_update_failed")
                return self._result(False, "invalid_preferences", str(error))
            self.config = updated
            self._emit("preferences_updated", {"preferences": updated.public_dict()})
        return self._result(True, "preferences_updated", "Preferences saved.")

    def command(self, command, payload=None):
        """Stable Eel command contract; return JSON-safe results for every call."""
        if not isinstance(command, str) or command not in self.COMMANDS:
            return self._result(False, "unknown_command", "Unsupported Airspace command.")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return self._result(False, "invalid_payload", "Command payload must be an object.")
        handlers = {
            "start_camera": self.start_camera,
            "stop_camera": self.stop_camera,
            "start_tracking": self.start_tracking,
            "stop_tracking": self.stop_tracking,
            "start_calibration": self.start_calibration,
            "arm_air_pointer": self.arm_air_pointer,
            "disarm_air_pointer": self.disarm_air_pointer,
            "update_preferences": lambda: self.update_preferences(payload),
            "shutdown": self.shutdown,
        }
        if command != "update_preferences" and payload:
            return self._result(False, "invalid_payload", "This command takes no options.")
        try:
            return handlers[command]()
        except Exception:
            self.logger.exception("frontend_command_failed command=%s", command)
            return self._result(False, "runtime_error",
                                "Airspace could not complete that request. Check the runtime log.")

    def shutdown(self):
        with self._lock:
            if self._shutdown:
                return self._result(True, "already_stopped", "Airspace is already stopped.")
            if (self._machine.state == ApplicationState.STOPPED
                    and (self._worker is None or not self._worker.is_alive())):
                self._shutdown = True
                self.logger.info("application_shutdown")
                self._close_log_listener()
                return self._result(True, "shutdown", "Airspace is stopped.")
            self._shutdown = True
            self._stopping = True
            self._stop_requested.set()
            camera = self._camera
            self._transition(ApplicationState.STOPPING)
            if camera is not None:
                camera.stop()
            worker = self._worker
            self.logger.info("application_shutdown_requested")
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=1.0)
        with self._lock:
            if worker is None or not worker.is_alive():
                self._stopping = False
                self._transition(ApplicationState.STOPPED)
                self._close_log_listener()
        return self._result(True, "shutdown", "Airspace is shutting down.")

    def _close_log_listener(self):
        if self._log_listener is not None and not self._log_listener_closed:
            self._log_listener_closed = True
            self._log_listener.stop()

    def _on_observation(self, observation):
        has_hand = bool(observation.hands)
        now = self._clock()
        with self._lock:
            changed = has_hand != self._hand_detected
            self._hand_detected = has_hand
            self._refresh_state()
            if changed:
                self._emit("hand_detected" if has_hand else "tracking_lost", {
                    "hand_count": len(observation.hands),
                    "active_mode": self.snapshot()["interaction"]["active_mode"],
                })
            if now - self._last_status_event >= 1.0:
                self._last_status_event = now
                self._emit("status_update", self.snapshot())

    def _camera_event(self, event_type, payload=None):
        payload = payload if isinstance(payload, dict) else {}
        with self._lock:
            if event_type == "camera_connected":
                self._camera_connected = True
                self._device_info.update(payload)
                self._camera_failed = False
                self._emit("camera_connected", payload)
            elif event_type == "camera_unavailable":
                self._camera_failed = True
                self._error_message = payload.get("message", "Camera is unavailable.")
                self._emit("camera_unavailable", {"message": self._error_message})
            elif event_type == "tracking_started":
                self._tracking_started = True
                self._emit("tracking_started", {})
            elif event_type == "calibration_status":
                self._calibration_status = payload.get("status", "unknown")
                self._emit("calibration_status", {"status": self._calibration_status})
            elif event_type == "calibration_started":
                self._calibrating = True
                self._emit("calibration_started", {})
            elif event_type == "calibration_completed":
                self._calibrating = False
                self._calibration_status = "ready"
                self._emit("calibration_completed", payload)
            elif event_type == "calibration_failed":
                self._calibrating = False
                self._calibration_status = "invalid"
                self._emit("calibration_failed", {
                    "message": payload.get("message", "Calibration failed.")})
            elif event_type == "calibration_cancelled":
                self._calibrating = False
                self._emit("calibration_cancelled", {})
            elif event_type == "air_pointer_armed":
                self._pointer_armed = True
                self._refresh_state()
                self._emit("interaction_mode_changed", {"active_mode": "air_pointer"})
            elif event_type == "air_pointer_disarmed":
                self._pointer_armed = False
                self._pointer_active = False
                self._refresh_state()
                self._emit("interaction_mode_changed", {
                    "active_mode": self.snapshot()["interaction"]["active_mode"]})
            elif event_type == "air_pointer_active":
                self._pointer_active = True
                self._emit("air_pointer_activated", {})
            elif event_type == "air_pointer_inactive":
                was_active = self._pointer_active
                self._pointer_active = False
                if was_active:
                    self._emit("air_pointer_deactivated", {})
            elif event_type == "runtime_error":
                self._error_message = payload.get("message", "An unexpected runtime error occurred.")
                self._emit("runtime_error", {
                    "code": payload.get("code", "runtime_error"),
                    "message": self._error_message,
                })
                self._transition(ApplicationState.ERROR)
                return
            elif event_type == "camera_disconnected":
                self._camera_connected = False
                self._tracking_started = False
                self._emit("camera_disconnected", payload)
            else:
                self._emit(event_type, payload)
            self._refresh_state()

    def _result(self, ok, code, message):
        return {"ok": bool(ok), "code": code, "message": message,
                "snapshot": self.snapshot()}
