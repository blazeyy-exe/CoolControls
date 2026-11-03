import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from interaction_context import InteractionContext  # noqa: E402
from interaction_models import (  # noqa: E402
    ActionExecution,
    ActionProposal,
    ActionResult,
    ActionValidation,
    GestureObservation,
    IntentInterpretation,
    SpeechObservation,
)


class InteractionModelTests(unittest.TestCase):
    def test_observations_validate_source_timestamp_and_confidence(self):
        with self.assertRaises(ValueError):
            SpeechObservation("next", 10.0, source="", context_generation=0)
        with self.assertRaises(ValueError):
            GestureObservation("V_GEST", float("nan"))
        with self.assertRaises(ValueError):
            GestureObservation("V_GEST", 10.0, confidence=1.5)

    def test_unknown_confidence_is_explicitly_allowed(self):
        observation = GestureObservation("V_GEST", 10.0, confidence=None)
        self.assertIsNone(observation.confidence)


class InteractionContextTests(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.context = InteractionContext(
            clock=lambda: self.now[0], speech_ttl=5.0, gesture_ttl=2.0,
            record_ttl=10.0, capacity=5)

    def active_observation(self, event):
        return self.context.record_observation(event)

    def test_session_assigns_id_orders_events_and_expires_by_type(self):
        session_id = self.context.start_session()
        late = self.active_observation(SpeechObservation(
            "next slide", 100.2, context_generation=self.context.generation))
        early = self.active_observation(GestureObservation(
            "V_GEST", 100.1, session_id=session_id,
            context_generation=self.context.generation))
        self.assertEqual(early.session_id, session_id)
        self.assertEqual([event.timestamp for event in self.context.snapshot().observations],
                         [100.1, 100.2])

        self.now[0] = 102.5
        snapshot = self.context.snapshot()
        self.assertEqual([event.event_id for event in snapshot.observations], [late.event_id])
        self.now[0] = 105.3
        self.assertEqual(self.context.snapshot().observations, ())

    def test_stale_duplicate_and_wrong_generation_events_are_rejected(self):
        self.context.start_session()
        current = self.context.generation
        event = SpeechObservation("next", 100.0, context_generation=current)
        self.assertIsNotNone(self.active_observation(event))
        self.assertIsNone(self.active_observation(event))
        self.assertIsNone(self.active_observation(GestureObservation(
            "V_GEST", 100.0, context_generation=current - 1)))
        self.now[0] = 106.0
        self.assertIsNone(self.active_observation(SpeechObservation(
            "previous", 100.0, context_generation=current)))

    def test_session_end_clears_context_and_advances_generation(self):
        self.context.start_session()
        generation = self.context.generation
        event = self.active_observation(SpeechObservation(
            "next", self.now[0], context_generation=generation))
        result = ActionResult("presenter.disarm", True, "disarmed", timestamp=self.now[0])
        self.context.end_session(result)
        snapshot = self.context.snapshot()
        self.assertEqual(snapshot.mode, "inactive")
        self.assertIsNone(snapshot.session_id)
        self.assertEqual(snapshot.observations, ())
        self.assertGreater(snapshot.generation, generation)
        self.assertEqual(snapshot.results, (result,))
        self.assertIsNotNone(event)

    def test_pipeline_records_interpretation_proposal_validation_and_result(self):
        self.context.start_session()
        event = self.active_observation(SpeechObservation(
            "next slide", self.now[0], context_generation=self.context.generation))
        interpretation = IntentInterpretation(
            "presentation.next_slide", (event.event_id,), self.now[0], event.session_id)
        proposal = ActionProposal("presentation.next_slide", source_event_ids=(event.event_id,),
                                 session_id=event.session_id, created_at=self.now[0])
        validation = ActionValidation(proposal.proposal_id, True, "", self.now[0])
        execution = ActionExecution(proposal.proposal_id, proposal.action_id,
                                    self.now[0], self.now[0], "sent", "pagedown")
        result = ActionResult(proposal.action_id, True, "sent", proposal.proposal_id, self.now[0])
        self.context.record_interpretation(interpretation)
        self.context.record_proposal(proposal)
        self.context.record_validation(validation)
        self.context.record_execution(execution)
        self.context.record_result(result)
        snapshot = self.context.snapshot()
        self.assertEqual(snapshot.interpretations, (interpretation,))
        self.assertEqual(snapshot.proposals, (proposal,))
        self.assertEqual(snapshot.validations, (validation,))
        self.assertEqual(snapshot.executions, (execution,))
        self.assertEqual(snapshot.results, (result,))


if __name__ == "__main__":
    unittest.main()
