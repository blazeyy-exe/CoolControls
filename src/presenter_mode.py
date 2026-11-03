"""Deterministic Presenter Mode interaction and validated key actions."""

import queue
import re
import threading
import time
from collections import deque
from dataclasses import replace
from typing import Callable, Optional

from interaction_context import InteractionContext
from ai_orchestrator import AiOrchestrator, build_request
from interaction_models import (ActionExecution, ActionProposal, ActionResult, ActionValidation,
                                GestureObservation, IntentInterpretation,
                                SpeechObservation)


class PresenterMode:
    """Routes structured observations through context and an action allowlist."""

    _ACTIONS = {
        "presentation.next_slide": ("pagedown", "Sent PageDown to the foreground window."),
        "presentation.previous_slide": ("pageup", "Sent PageUp to the foreground window."),
        "presentation.start": ("f5", "Sent F5 to the foreground window."),
        "presentation.exit": ("esc", "Sent Escape to the foreground window."),
    }
    _SPEECH_ACTIONS = {
        "next": "presentation.next_slide",
        "next slide": "presentation.next_slide",
        "go to next slide": "presentation.next_slide",
        "go to the next slide": "presentation.next_slide",
        "move to the next slide": "presentation.next_slide",
        "advance": "presentation.next_slide",
        "advance slide": "presentation.next_slide",
        "advance one slide": "presentation.next_slide",
        "go forward one slide": "presentation.next_slide",
        "move forward one slide": "presentation.next_slide",
        "forward one slide": "presentation.next_slide",
        "show the next slide": "presentation.next_slide",
        "take me to the next slide": "presentation.next_slide",
        "previous": "presentation.previous_slide",
        "previous slide": "presentation.previous_slide",
        "go to previous slide": "presentation.previous_slide",
        "go to the previous slide": "presentation.previous_slide",
        "move to the previous slide": "presentation.previous_slide",
        "go back one": "presentation.previous_slide",
        "go back one slide": "presentation.previous_slide",
        "back one slide": "presentation.previous_slide",
        "one slide back": "presentation.previous_slide",
        "move back one": "presentation.previous_slide",
        "move back one slide": "presentation.previous_slide",
        "go to prior slide": "presentation.previous_slide",
        "return to the previous slide": "presentation.previous_slide",
        "show the previous slide": "presentation.previous_slide",
        "take me to the previous slide": "presentation.previous_slide",
        "start presentation": "presentation.start",
        "begin presentation": "presentation.start",
        "start slideshow": "presentation.start",
        "start the presentation": "presentation.start",
        "begin the presentation": "presentation.start",
        "begin slideshow": "presentation.start",
        "begin the slideshow": "presentation.start",
        "exit presentation": "presentation.exit",
        "end presentation": "presentation.exit",
        "stop presentation": "presentation.exit",
        "exit the presentation": "presentation.exit",
        "end the presentation": "presentation.exit",
        "stop the presentation": "presentation.exit",
        "exit slideshow": "presentation.exit",
        "end slideshow": "presentation.exit",
        "stop slideshow": "presentation.exit",
        "finish presentation": "presentation.exit",
    }
    _GESTURE_ACTIONS = {
        "V_GEST": "presentation.next_slide",
        "TWO_FINGER_CLOSED": "presentation.previous_slide",
    }

    def __init__(self, key_press: Optional[Callable[[str], None]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 gesture_max_age: float = 1.5,
                 proposal_max_age: float = 2.0,
                 context: Optional[InteractionContext] = None,
                 ai_provider=None, fusion_window: float = 0.4):
        if proposal_max_age <= 0:
            raise ValueError("proposal_max_age must be positive")
        self._key_press = key_press or self._pyautogui_press
        self._clock = clock
        self._gesture_max_age = gesture_max_age
        self._proposal_max_age = proposal_max_age
        if fusion_window < 0:
            raise ValueError("fusion_window must be non-negative")
        self._fusion_window = fusion_window
        self._orchestrator = AiOrchestrator(ai_provider)
        self._pending_events = deque(maxlen=16)
        self._active_ai = None
        self._context = context or InteractionContext(clock=clock, gesture_ttl=gesture_max_age)
        self._lock = threading.RLock()
        self._gesture_events = queue.Queue(maxsize=8)
        self._last_gesture_action = None
        self._processed_proposals = deque(maxlen=128)
        self._processed_proposal_ids = set()

    @staticmethod
    def _pyautogui_press(key):
        # Import lazily so routing logic can be tested without desktop dependencies.
        import pyautogui
        pyautogui.press(key)

    @property
    def context(self):
        return self._context.snapshot()

    @property
    def session_id(self):
        return self._context.session_id

    @property
    def generation(self):
        return self._context.generation

    def input_token(self):
        return self._context.token()

    def status_message(self, exclude_event_id=None):
        snapshot = self._context.snapshot()
        mode_text = "armed" if snapshot.mode == "armed" else "disarmed"
        parts = ["Presenter Mode is {}.".format(mode_text)]
        metrics = self.session_metrics(snapshot, exclude_event_id=exclude_event_id)
        parts.append(
            "Session inputs: {} voice, {} gestures; {} actions sent; {} clarifications.".format(
                metrics["speech_inputs"], metrics["gesture_inputs"],
                metrics["actions_sent"], metrics["clarifications"]))
        if metrics["last_dispatch_latency_seconds"] is not None:
            parts.append("Last input-to-key latency: {:.2f}s.".format(
                metrics["last_dispatch_latency_seconds"]))
        recent_observation = next((item for item in reversed(snapshot.observations)
                                   if item.event_id != exclude_event_id), None)
        if isinstance(recent_observation, SpeechObservation):
            parts.append('Recent input from {}: "{}".'.format(
                recent_observation.source, recent_observation.text[:160]))
        elif isinstance(recent_observation, GestureObservation):
            parts.append("Recent gesture: {}.".format(recent_observation.gesture))
        if snapshot.results:
            last_result = snapshot.results[-1]
            parts.append("Last result: {}".format(last_result.message))
        else:
            parts.append("No presentation action has run in this session.")
        return " ".join(parts)

    def session_metrics(self, snapshot=None, exclude_event_id=None):
        """Return bounded, privacy-preserving counts and dispatch timing."""
        if snapshot is None:
            snapshot = self._context.snapshot()
        observations = [item for item in snapshot.observations
                        if item.event_id != exclude_event_id]
        speech_inputs = sum(isinstance(item, SpeechObservation) for item in observations)
        gesture_inputs = sum(isinstance(item, GestureObservation) for item in observations)
        proposal_by_id = {proposal.proposal_id: proposal for proposal in snapshot.proposals}
        timestamps_by_id = {item.event_id: item.timestamp for item in observations}
        dispatch_latencies = []
        for execution in snapshot.executions:
            if execution.status != "sent":
                continue
            proposal = proposal_by_id.get(execution.proposal_id)
            if proposal is None:
                continue
            timestamps = [timestamps_by_id[event_id]
                          for event_id in proposal.source_event_ids
                          if event_id in timestamps_by_id]
            if timestamps:
                latency = execution.completed_at - min(timestamps)
                if latency >= 0:
                    dispatch_latencies.append(latency)
        clarification_count = sum(
            result.action_id in ("interaction.clarify", "interaction.conflict")
            for result in snapshot.results)
        return {
            "speech_inputs": speech_inputs,
            "gesture_inputs": gesture_inputs,
            "actions_sent": sum(execution.status == "sent"
                                 for execution in snapshot.executions),
            "action_failures": sum(execution.status == "failed"
                                    for execution in snapshot.executions),
            "clarifications": clarification_count,
            "last_dispatch_latency_seconds": (dispatch_latencies[-1]
                                                if dispatch_latencies else None),
            "mean_dispatch_latency_seconds": (
                sum(dispatch_latencies) / len(dispatch_latencies)
                if dispatch_latencies else None),
        }

    def is_armed(self):
        return self._context.is_armed()

    def _reject_observation(self, action_id, message):
        result = ActionResult(action_id, False, message, timestamp=self._clock())
        self._context.record_result(result)
        return result

    def handle_speech(self, observation: SpeechObservation) -> Optional[ActionResult]:
        command = re.sub(r"[^a-z0-9 ]", " ", observation.text.lower())
        command = " ".join(command.split())
        arm_command = command in ("presenter mode", "start presenter mode",
                                  "enable presenter mode", "presenter mode on")
        disarm_command = command in ("stop presenter mode", "disable presenter mode",
                                     "presenter mode off")

        # A queued event from before stop/restart cannot be rebound to a new session.
        if observation.context_generation != self._context.generation:
            return self._reject_observation(
                "observation.rejected", "Ignored speech from an earlier interaction generation.")

        if arm_command and not self.is_armed():
            self._context.start_session()
            observation = replace(observation,
                                  context_generation=self._context.generation,
                                  session_id=self._context.session_id)

        recorded = self._context.record_observation(observation)
        if recorded is None:
            return self._reject_observation(
                "observation.rejected", "Ignored a duplicate, stale, or out-of-session speech event.")

        if arm_command:
            interpretation = IntentInterpretation(
                "presenter.arm", (recorded.event_id,), self._clock(), recorded.session_id)
            self._context.record_interpretation(interpretation)
            self._last_gesture_action = None
            result = ActionResult(
                "presenter.arm", True,
                "Presenter Mode armed. Focus your presentation; commands go to the foreground window.",
                timestamp=self._clock())
            self._context.record_result(result)
            return result

        if disarm_command:
            interpretation = IntentInterpretation(
                "presenter.disarm", (recorded.event_id,), self._clock(), recorded.session_id)
            self._context.record_interpretation(interpretation)
            result = ActionResult("presenter.disarm", True, "Presenter Mode disarmed.",
                                 timestamp=self._clock())
            with self._lock:
                self._last_gesture_action = None
                self._clear_gesture_events()
                self._pending_events.clear()
                self._context.end_session(result)
            return result

        if command in ("presenter status", "status presenter mode"):
            return ActionResult("presenter.status", True,
                                self.status_message(exclude_event_id=recorded.event_id),
                                timestamp=self._clock())

        action_id = self._SPEECH_ACTIONS.get(command)
        if action_id is not None and not self.is_armed():
            interpretation = IntentInterpretation(
                action_id, (recorded.event_id,), self._clock(), recorded.session_id)
            self._context.record_interpretation(interpretation)
            return self.execute(ActionProposal(
                action_id, source_event_ids=(recorded.event_id,),
                session_id=recorded.session_id, created_at=self._clock()))

        if command in ("next", "next slide", "go to next slide", "previous",
                       "previous slide", "go to previous slide", "start presentation",
                       "begin presentation", "start slideshow", "exit presentation",
                       "end presentation", "stop presentation") or self.is_armed():
            self._queue_event(recorded)
            # Inputs are resolved by poll() after the brief multimodal window.
            return ActionResult("interaction.pending", True, "", timestamp=self._clock())
        return None

    def _queue_event(self, observation):
        with self._lock:
            self._pending_events.append(observation)

    def _clear_gesture_events(self):
        while True:
            try:
                self._gesture_events.get_nowait()
            except queue.Empty:
                return

    def submit_gesture(self, observation: GestureObservation):
        """Record and queue a gesture transition; called by camera perception."""
        if not self.is_armed():
            return
        observation = self._context.record_observation(observation)
        if observation is None:
            return
        self._queue_event(observation)

    def process_next_gesture(self) -> Optional[ActionResult]:
        """Interpret one fresh gesture event and pass it to action validation."""
        try:
            observation = self._gesture_events.get_nowait()
        except queue.Empty:
            return None
        self._queue_event(observation)
        return None

    def poll(self) -> Optional[ActionResult]:
        """Resolve one fresh speech/gesture group or one completed AI decision."""
        completed = self._orchestrator.poll()
        if completed is not None:
            request, decision = completed
            active = self._active_ai
            self._active_ai = None
            if (active is None or active["request_id"] != request["request_id"]
                    or active["session_id"] != self._context.session_id
                    or active["generation"] != self._context.generation
                    or not self.is_armed()):
                return None
            if decision["decision"] == "action":
                proposal = ActionProposal(
                    decision["action_id"], source_event_ids=tuple(request["source_event_ids"]),
                    session_id=request["session_id"], created_at=self._clock())
                self._context.record_interpretation(IntentInterpretation(
                    decision["action_id"], tuple(request["source_event_ids"]),
                    self._clock(), request["session_id"]))
                return self.execute(proposal)
            message = decision.get("clarification") or "Could you clarify what you want to do?"
            return self._record_interaction_result(
                "interaction.clarify", message[:240])

        with self._lock:
            if not self._pending_events:
                return None
            ordered = sorted(self._pending_events, key=lambda event: event.timestamp)
            first = ordered[0]
            if self._clock() - first.timestamp < self._fusion_window:
                return None
            group = [event for event in ordered
                     if abs(event.timestamp - first.timestamp) <= self._fusion_window]
            for event in group:
                self._pending_events.remove(event)

        fresh = [event for event in group if self._event_is_fresh(event)]
        if not fresh:
            return None
        speech = [event for event in fresh if isinstance(event, SpeechObservation)]
        gestures = [event for event in fresh if isinstance(event, GestureObservation)]
        if gestures and any(event.gesture not in self._GESTURE_ACTIONS for event in gestures):
            with self._lock:
                self._last_gesture_action = None
            gestures = [event for event in gestures if event.gesture in self._GESTURE_ACTIONS]
        gesture_actions = {self._GESTURE_ACTIONS[event.gesture] for event in gestures}
        speech_actions = {self._SPEECH_ACTIONS.get(self._normalize(event.text))
                          for event in speech}
        speech_actions.discard(None)
        all_actions = gesture_actions | speech_actions
        if len(all_actions) > 1:
            return self._record_interaction_result(
                "interaction.conflict",
                "Your speech and gesture suggest different actions. Please repeat one input.")

        # Preserve the gesture edge behavior: holding the same gesture is one action.
        if gestures:
            gesture_action = next(iter(gesture_actions), None)
            if gesture_action and gesture_action == self._last_gesture_action:
                gestures = []
                if not speech:
                    return None
            elif gesture_action:
                self._last_gesture_action = gesture_action

        event_ids = tuple(event.event_id for event in fresh)
        # When free-form speech arrives with a gesture, let the orchestrator
        # interpret both signals together instead of silently ignoring speech.
        paired_flexible_input = bool(speech and gestures and not speech_actions)
        if all_actions and not paired_flexible_input:
            action_id = next(iter(all_actions))
            self._context.record_interpretation(IntentInterpretation(
                action_id, event_ids, self._clock(), self._context.session_id))
            return self.execute(ActionProposal(action_id, source_event_ids=event_ids,
                                               session_id=self._context.session_id,
                                               created_at=self._clock()))

        if not speech:
            return None
        transcript = " ".join(event.text[:240] for event in speech)
        gesture = gestures[-1].gesture if gestures else None
        request = build_request(transcript, gesture, event_ids, self._context.session_id)
        if self._orchestrator.submit(request):
            self._active_ai = {"request_id": request["request_id"],
                               "session_id": self._context.session_id,
                               "generation": self._context.generation}
            return None
        message = ("I didn't recognize that phrase. Try next slide, go back one, "
                   "start presentation, or exit presentation."
                   if self._orchestrator.provider is None else
                   "I am still resolving another request. Please try again shortly.")
        return self._record_interaction_result("interaction.clarify", message)

    def _record_interaction_result(self, action_id, message):
        result = ActionResult(action_id, False, message, timestamp=self._clock())
        self._context.record_result(result)
        return result

    @staticmethod
    def _normalize(text):
        return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())

    def _event_is_fresh(self, event):
        max_age = self._gesture_max_age if isinstance(event, GestureObservation) else 8.0
        return (self.is_armed() and event.session_id == self._context.session_id
                and event.context_generation == self._context.generation
                and -1.0 <= self._clock() - event.timestamp <= max_age)
        if (not self.is_armed() or observation.session_id != self._context.session_id
                or observation.context_generation != self._context.generation
                or self._clock() - observation.timestamp > self._gesture_max_age):
            return None
        action_id = self._GESTURE_ACTIONS.get(observation.gesture)
        if action_id is None:
            with self._lock:
                self._last_gesture_action = None
            return None
        with self._lock:
            if action_id == self._last_gesture_action:
                return None
            interpretation = IntentInterpretation(
                action_id, (observation.event_id,), self._clock(), observation.session_id)
            self._context.record_interpretation(interpretation)
            proposal = ActionProposal(
                action_id=action_id,
                source_event_ids=(observation.event_id,),
                session_id=observation.session_id,
                created_at=self._clock())
            result = self.execute(proposal)
            self._last_gesture_action = action_id
            return result

    def execute(self, proposal: ActionProposal) -> ActionResult:
        """Validate the proposal, execute a registered key, and record each stage."""
        with self._lock:
            return self._execute_once(proposal)

    def _execute_once(self, proposal):
        now = self._clock()
        current_session = self._context.session_id
        if proposal.created_at is None or proposal.session_id is None:
            proposal = replace(proposal,
                               created_at=proposal.created_at if proposal.created_at is not None else now,
                               session_id=proposal.session_id or current_session)

        if proposal.proposal_id in self._processed_proposal_ids:
            result = ActionResult(proposal.action_id, False,
                                  "Duplicate action proposal ignored.",
                                  proposal.proposal_id, self._clock())
            self._context.record_result(result)
            return result
        self._context.record_proposal(proposal)
        if len(self._processed_proposals) == self._processed_proposals.maxlen:
            expired_id = self._processed_proposals.popleft()
            self._processed_proposal_ids.discard(expired_id)
        self._processed_proposals.append(proposal.proposal_id)
        self._processed_proposal_ids.add(proposal.proposal_id)

        reason = ""
        if proposal.action_id not in self._ACTIONS:
            reason = "That presentation action is not supported."
        elif proposal.arguments:
            reason = "This action does not accept arguments."
        elif not self.is_armed():
            reason = "Arm Presenter Mode before using presentation controls."
        elif proposal.session_id != current_session:
            reason = "This action belongs to an expired Presenter Mode session."
        elif now - proposal.created_at > self._proposal_max_age:
            reason = "This action proposal expired before execution."
        elif now - proposal.created_at < -1.0:
            reason = "This action proposal has an invalid future timestamp."
        elif not self._context.has_observations(proposal.source_event_ids, proposal.session_id):
            reason = "This action is not linked to a recent observation in the current session."

        validation = ActionValidation(proposal.proposal_id, not reason, reason, now)
        self._context.record_validation(validation)
        if reason:
            result = ActionResult(proposal.action_id, False, reason,
                                  proposal.proposal_id, self._clock())
            self._context.record_result(result)
            return result

        key, message = self._ACTIONS[proposal.action_id]
        started_at = self._clock()
        try:
            self._key_press(key)
        except Exception as error:
            message = "Could not send the presentation key: {}".format(error)
            self._context.record_execution(ActionExecution(
                proposal.proposal_id, proposal.action_id, started_at,
                self._clock(), "failed", message))
            result = ActionResult(proposal.action_id, False, message,
                                  proposal.proposal_id, self._clock())
            self._context.record_result(result)
            return result

        completed_at = self._clock()
        self._context.record_execution(ActionExecution(
            proposal.proposal_id, proposal.action_id, started_at,
            completed_at, "sent", key))
        if proposal.action_id == "presentation.start":
            message = "Sent F5 to the foreground window. I cannot confirm the presentation started."
        elif proposal.action_id == "presentation.exit":
            message = "Sent Escape to the foreground window. I cannot confirm the presentation ended."
        else:
            message += " I cannot confirm the slide changed."
        result = ActionResult(proposal.action_id, True, message,
                              proposal.proposal_id, self._clock())
        self._context.record_result(result)
        return result
