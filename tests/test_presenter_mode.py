import pathlib
import sys
import unittest
import time
import io
import json
import os
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from interaction_models import (  # noqa: E402
    ActionProposal,
    GestureObservation,
    SpeechObservation,
)
from presenter_mode import PresenterMode  # noqa: E402
from ai_orchestrator import (GroqProvider, OllamaCloudProvider, OllamaProvider,
                             build_request, load_ollama_api_key, load_project_value,
                             load_secret)  # noqa: E402


class PresenterModeTests(unittest.TestCase):
    def setUp(self):
        self.keys = []
        self.now = [100.0]
        self.mode = PresenterMode(key_press=self.keys.append, clock=lambda: self.now[0])

    def speech(self, text):
        result = self.mode.handle_speech(SpeechObservation(
            text, self.now[0], session_id=self.mode.session_id,
            context_generation=self.mode.generation))
        if result is not None and result.action_id == "interaction.pending":
            self.now[0] += 0.41
            return self.mode.poll()
        return result

    def gesture(self, name, timestamp=None):
        return GestureObservation(
            name, self.now[0] if timestamp is None else timestamp,
            session_id=self.mode.session_id,
            context_generation=self.mode.generation)

    def test_mode_must_be_armed_before_actions(self):
        result = self.speech("next slide")
        self.assertFalse(result.succeeded)
        self.assertEqual(self.keys, [])

    def test_voice_commands_map_only_to_allowlisted_keys(self):
        self.speech("start presenter mode")
        expected = {
            "next slide": "pagedown",
            "previous slide": "pageup",
            "start presentation": "f5",
            "exit presentation": "esc",
        }
        for command, key in expected.items():
            with self.subTest(command=command):
                result = self.speech(command)
                self.assertTrue(result.succeeded)
                self.assertEqual(self.keys[-1], key)

    def test_common_natural_variations_use_deterministic_path_without_ai(self):
        class UnexpectedProvider:
            def interpret(self, request):
                raise AssertionError("common commands must not call AI")

        self.mode = PresenterMode(key_press=self.keys.append, clock=lambda: self.now[0],
                                  ai_provider=UnexpectedProvider())
        self.speech("presenter mode")
        for phrase, expected_key in (
                ("advance one slide", "pagedown"),
                ("go back one", "pageup"),
                ("begin the presentation", "f5"),
                ("stop slideshow", "esc")):
            with self.subTest(phrase=phrase):
                result = self.speech(phrase)
                self.assertTrue(result.succeeded)
                self.assertEqual(self.keys[-1], expected_key)

    def test_unknown_language_is_not_guessed(self):
        self.speech("start presenter mode")
        self.assertIn("I didn't recognize that phrase", self.speech("make this bigger").message)
        self.assertEqual(self.keys, [])

    def test_context_links_observation_to_interpretation_and_result(self):
        self.speech("start presenter mode")
        result = self.speech("next slide")
        snapshot = self.mode.context
        proposal = snapshot.proposals[-1]
        interpretation = snapshot.interpretations[-1]
        self.assertEqual(proposal.source_event_ids, interpretation.source_event_ids)
        self.assertEqual(snapshot.validations[-1].proposal_id, proposal.proposal_id)
        self.assertEqual(snapshot.executions[-1].proposal_id, proposal.proposal_id)
        self.assertEqual(snapshot.results[-1].proposal_id, proposal.proposal_id)
        self.assertEqual(snapshot.results[-1].result_id, result.result_id)

    def test_status_reports_mode_recent_input_and_result(self):
        self.speech("start presenter mode")
        self.speech("next slide")
        result = self.speech("presenter status")
        self.assertIn("Presenter Mode is armed", result.message)
        self.assertIn('Recent input from speech: "next slide"', result.message)
        self.assertIn("Last result: Sent PageDown", result.message)
        self.assertIn("Session inputs: 2 voice, 0 gestures; 1 actions sent; 0 clarifications.",
                      result.message)
        self.assertIn("Last input-to-key latency: 0.41s.", result.message)

    def test_unregistered_action_and_arguments_are_rejected(self):
        self.speech("presenter mode")
        unknown = self.mode.execute(ActionProposal("desktop.run_command"))
        with_arguments = self.mode.execute(
            ActionProposal("presentation.next_slide", (("command", "unsafe"),)))
        self.assertFalse(unknown.succeeded)
        self.assertFalse(with_arguments.succeeded)
        self.assertEqual(self.keys, [])

    def test_duplicate_proposal_executes_at_most_once(self):
        self.speech("presenter mode")
        source = self.speech("next slide")
        proposal = self.mode.context.proposals[-1]
        duplicate_result = self.mode.execute(proposal)
        self.assertTrue(source.succeeded)
        self.assertFalse(duplicate_result.succeeded)
        self.assertIn("Duplicate", duplicate_result.message)
        self.assertEqual(self.keys, ["pagedown"])

    def test_stale_proposal_is_rejected(self):
        self.speech("presenter mode")
        event = SpeechObservation("next slide", self.now[0],
                                  session_id=self.mode.session_id,
                                  context_generation=self.mode.generation)
        self.speech("next slide")
        proposal = self.mode.context.proposals[-1]
        self.now[0] += 3.0
        result = self.mode.execute(ActionProposal(
            proposal.action_id, source_event_ids=proposal.source_event_ids,
            session_id=proposal.session_id, created_at=proposal.created_at))
        self.assertFalse(result.succeeded)
        self.assertIn("expired", result.message)
        self.assertEqual(self.keys, ["pagedown"])

    def test_gesture_is_queued_then_routed_and_neutral_rearms_edge(self):
        self.speech("presenter mode")
        self.mode.submit_gesture(self.gesture("V_GEST"))
        self.assertEqual(self.keys, [])  # perception only queues an observation
        self.mode.process_next_gesture()
        self.now[0] += 0.41
        result = self.mode.poll()
        self.assertTrue(result.succeeded)
        self.assertEqual(self.keys, ["pagedown"])

        self.mode.submit_gesture(self.gesture("PALM"))
        self.mode.process_next_gesture()
        self.now[0] += 0.41
        self.assertIsNone(self.mode.poll())
        self.mode.submit_gesture(self.gesture("V_GEST"))
        self.mode.process_next_gesture()
        self.now[0] += 0.41
        self.assertTrue(self.mode.poll().succeeded)
        self.assertEqual(self.keys, ["pagedown", "pagedown"])

    def test_neutral_transition_does_not_overwrite_pending_action(self):
        self.speech("presenter mode")
        self.mode.submit_gesture(self.gesture("V_GEST"))
        self.mode.submit_gesture(self.gesture("PALM"))
        self.mode.process_next_gesture()
        self.now[0] += 0.41
        self.assertTrue(self.mode.poll().succeeded)
        self.assertEqual(self.keys, ["pagedown"])
        self.assertIsNone(self.mode.process_next_gesture())

    def test_stale_gesture_is_discarded(self):
        self.speech("presenter mode")
        self.mode.submit_gesture(self.gesture("V_GEST"))
        self.now[0] += 2.0
        self.mode.process_next_gesture()
        self.assertIsNone(self.mode.process_next_gesture())
        self.assertIsNone(self.mode.poll())
        self.assertEqual(self.keys, [])

    def test_disarming_clears_pending_gestures(self):
        self.speech("presenter mode")
        self.mode.submit_gesture(self.gesture("V_GEST"))
        self.speech("stop presenter mode")
        self.mode.process_next_gesture()
        self.assertIsNone(self.mode.poll())
        self.assertEqual(self.keys, [])

    def test_old_gesture_cannot_cross_session_restart(self):
        self.speech("presenter mode")
        old_event = self.gesture("V_GEST")
        self.speech("stop presenter mode")
        self.speech("presenter mode")
        self.mode.submit_gesture(old_event)
        self.mode.process_next_gesture()
        self.assertIsNone(self.mode.process_next_gesture())
        self.assertIsNone(self.mode.poll())
        self.assertEqual(self.keys, [])

    def test_old_speech_cannot_cross_session_restart(self):
        self.speech("presenter mode")
        old_speech = SpeechObservation(
            "next slide", self.now[0], session_id=self.mode.session_id,
            context_generation=self.mode.generation)
        self.speech("stop presenter mode")
        self.speech("presenter mode")
        result = self.mode.handle_speech(old_speech)
        self.assertFalse(result.succeeded)
        self.assertEqual(self.keys, [])

    def test_matching_voice_and_gesture_execute_once_with_both_event_ids(self):
        self.speech("presenter mode")
        event = self.gesture("V_GEST")
        self.mode.submit_gesture(event)
        spoken = SpeechObservation("next slide", self.now[0], session_id=self.mode.session_id,
                                   context_generation=self.mode.generation)
        self.mode.handle_speech(spoken)
        self.now[0] += 0.41
        self.mode.process_next_gesture()
        result = self.mode.poll()
        self.assertTrue(result.succeeded)
        self.assertEqual(self.keys, ["pagedown"])
        self.assertEqual(set(self.mode.context.proposals[-1].source_event_ids),
                         {event.event_id, spoken.event_id})

    def test_conflicting_voice_and_gesture_ask_for_clarification_without_action(self):
        self.speech("presenter mode")
        event = self.gesture("TWO_FINGER_CLOSED")
        self.mode.submit_gesture(event)
        self.mode.handle_speech(SpeechObservation(
            "next slide", self.now[0], session_id=self.mode.session_id,
            context_generation=self.mode.generation))
        self.now[0] += 0.41
        self.mode.process_next_gesture()
        result = self.mode.poll()
        self.assertEqual(result.action_id, "interaction.conflict")
        self.assertEqual(self.keys, [])

    def test_ambiguous_voice_and_gesture_are_sent_together_for_interpretation(self):
        class ClarifyProvider:
            def __init__(self):
                self.request = None

            def interpret(self, request):
                self.request = request
                return {"decision": "clarify", "clarification": "Which slide do you mean?"}

        provider = ClarifyProvider()
        self.mode = PresenterMode(key_press=self.keys.append, clock=lambda: self.now[0],
                                  ai_provider=provider)
        self.speech("presenter mode")
        gesture = self.gesture("V_GEST")
        self.mode.submit_gesture(gesture)
        speech = SpeechObservation("return to the slide before this one", self.now[0], session_id=self.mode.session_id,
                                   context_generation=self.mode.generation)
        self.mode.handle_speech(speech)
        self.now[0] += 0.41
        self.mode.process_next_gesture()
        self.mode.poll()
        for _ in range(100):
            result = self.mode.poll()
            if result is not None:
                break
            time.sleep(0.005)
        self.assertEqual(result.message, "Which slide do you mean?")
        self.assertEqual(provider.request["gesture"], "V_GEST")
        self.assertEqual(set(provider.request["source_event_ids"]),
                         {gesture.event_id, speech.event_id})
        self.assertEqual(self.keys, [])

    def test_flexible_phrase_uses_only_safe_structured_request(self):
        class FakeProvider:
            def __init__(self):
                self.request = None

            def interpret(self, request):
                self.request = request
                return {"decision": "action", "action_id": "presentation.previous_slide"}

        provider = FakeProvider()
        self.mode = PresenterMode(key_press=self.keys.append, clock=lambda: self.now[0],
                                  ai_provider=provider)
        self.speech("presenter mode")
        self.mode.handle_speech(SpeechObservation(
            "take me to the slide from just before", self.now[0], session_id=self.mode.session_id,
            context_generation=self.mode.generation))
        self.now[0] += 0.41
        self.assertIsNone(self.mode.poll())
        for _ in range(100):
            result = self.mode.poll()
            if result is not None:
                break
            time.sleep(0.005)
        self.assertTrue(result.succeeded)
        self.assertEqual(self.keys, ["pageup"])
        self.assertEqual(provider.request["transcript"], "take me to the slide from just before")
        self.assertNotIn("video", provider.request)
        self.assertNotIn("audio", provider.request)
        self.assertEqual(provider.request["allowed_actions"], list(
            __import__("ai_orchestrator").ACTION_IDS))

    def test_ai_cannot_request_arbitrary_action_or_arguments(self):
        class UnsafeProvider:
            def interpret(self, request):
                return {"decision": "action", "action_id": "desktop.run_command",
                        "command": "unsafe"}

        self.mode = PresenterMode(key_press=self.keys.append, clock=lambda: self.now[0],
                                  ai_provider=UnsafeProvider())
        self.speech("presenter mode")
        self.mode.handle_speech(SpeechObservation(
            "do something", self.now[0], session_id=self.mode.session_id,
            context_generation=self.mode.generation))
        self.now[0] += 0.41
        self.mode.poll()
        for _ in range(100):
            result = self.mode.poll()
            if result is not None:
                break
            time.sleep(0.005)
        self.assertEqual(result.action_id, "interaction.clarify")
        self.assertEqual(self.keys, [])

    def test_provider_failure_returns_feedback_without_blocking_or_action(self):
        class FailingProvider:
            def interpret(self, request):
                raise RuntimeError("offline")

        self.mode = PresenterMode(key_press=self.keys.append, clock=lambda: self.now[0],
                                  ai_provider=FailingProvider())
        self.speech("presenter mode")
        self.mode.handle_speech(SpeechObservation(
            "return to an earlier slide", self.now[0], session_id=self.mode.session_id,
            context_generation=self.mode.generation))
        self.now[0] += 0.41
        self.mode.poll()
        for _ in range(100):
            result = self.mode.poll()
            if result is not None:
                break
            time.sleep(0.005)
        self.assertIn("unavailable", result.message)
        self.assertEqual(self.keys, [])

    def test_ollama_adapter_uses_local_structured_chat_api(self):
        request = build_request("go back one", None, ("event-1",), "session-1")
        api_response = json.dumps({"message": {"content": json.dumps({
            "decision": "action", "action_id": "presentation.previous_slide"})}}).encode()
        with patch("ai_orchestrator.urllib.request.urlopen",
                   return_value=io.BytesIO(api_response)) as open_url:
            decision = OllamaProvider("test-model").interpret(request)
        self.assertEqual(decision["action_id"], "presentation.previous_slide")
        sent = json.loads(open_url.call_args.args[0].data.decode())
        self.assertEqual(sent["model"], "test-model")
        self.assertFalse(sent["stream"])
        self.assertEqual(sent["format"], request["response_schema"])

    def test_cloud_adapter_uses_bearer_auth_and_requested_model(self):
        request = build_request("go back one", None, ("event-1",), "session-1")
        api_response = json.dumps({"message": {"content": json.dumps({
            "decision": "action", "action_id": "presentation.previous_slide"})}}).encode()
        with patch("ai_orchestrator.urllib.request.urlopen",
                   return_value=io.BytesIO(api_response)) as open_url:
            decision = OllamaCloudProvider("unit-test-secret").interpret(request)
        http_request = open_url.call_args.args[0]
        sent = json.loads(http_request.data.decode())
        self.assertEqual(http_request.full_url, "https://ollama.com/api/chat")
        self.assertEqual(http_request.get_header("Authorization"),
                         "Bearer unit-test-secret")
        self.assertEqual(sent["model"], "glm-5.3-flash")
        self.assertEqual(decision["action_id"], "presentation.previous_slide")

    def test_api_key_loader_reads_env_file_and_environment_without_displaying_value(self):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as secret_file:
            secret_file.write("OTHER_SETTING=ignored\nOLLAMA_API_KEY='file-secret'\n")
            path = secret_file.name
        try:
            with patch.dict("os.environ", {"OLLAMA_API_KEY": ""}):
                self.assertEqual(load_ollama_api_key(path), "file-secret")
            with patch.dict("os.environ", {"OLLAMA_API_KEY": "environment-secret"}):
                self.assertEqual(load_ollama_api_key(path), "environment-secret")
        finally:
            os.unlink(path)

    def test_groq_adapter_uses_openai_compatible_chat_completions(self):
        request = build_request("go back one", None, ("event-1",), "session-1")
        completion = {"choices": [{"message": {"content": json.dumps({
            "decision": "action", "action_id": "presentation.previous_slide",
            "clarification": None})}}]}
        api_response = json.dumps(completion).encode()
        with patch("ai_orchestrator.urllib.request.urlopen",
                   return_value=io.BytesIO(api_response)) as open_url:
            decision = GroqProvider("unit-test-key").interpret(request)
        http_request = open_url.call_args.args[0]
        sent = json.loads(http_request.data.decode())
        self.assertEqual(http_request.full_url,
                         "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(http_request.get_header("Authorization"),
                         "Bearer unit-test-key")
        self.assertEqual(sent["model"], "openai/gpt-oss-120b")
        self.assertEqual(sent["reasoning_effort"], "medium")
        self.assertEqual(sent["max_completion_tokens"], 2048)
        self.assertFalse(sent["stream"])
        self.assertTrue(sent["response_format"]["json_schema"]["strict"])
        self.assertEqual(decision["action_id"], "presentation.previous_slide")

    def test_groq_secret_loads_by_name(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": "groq-test-key"}):
            self.assertEqual(load_secret("GROQ_API_KEY"), "groq-test-key")

    def test_project_setting_loads_from_env_file(self):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as env_file:
            env_file.write("PRESENTER_AI_PROVIDER=groq\n")
            path = env_file.name
        try:
            with patch.dict("os.environ", {"PRESENTER_AI_PROVIDER": ""}):
                self.assertEqual(load_project_value("PRESENTER_AI_PROVIDER", path), "groq")
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
