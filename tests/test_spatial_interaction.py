import pathlib
import sys
import threading
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from spatial_interaction import (  # noqa: E402
    CalibrationWorkflow,
    AirPointerController,
    ExponentialSmoother,
    GestureStabilizer,
    HandTrackingObservation,
    InteractionState,
    InteractionStateMachine,
    SpatialInteractionEngine,
    ObservationDispatcher,
    PerspectiveCalibration,
)


class PerspectiveCalibrationTests(unittest.TestCase):
    def test_rectangle_maps_its_four_corners_to_display(self):
        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.2), (0.9, 0.2), (0.9, 0.8), (0.1, 0.8)), (1000, 500))
        expected = ((0, 0), (999, 0), (999, 499), (0, 499))
        for source, target in zip(calibration.source_corners, expected):
            mapped = calibration.map_point(source)
            self.assertAlmostEqual(mapped[0], target[0], places=5)
            self.assertAlmostEqual(mapped[1], target[1], places=5)

    def test_perspective_quadrilateral_maps_and_clamps(self):
        calibration = PerspectiveCalibration.from_corners(
            ((0.2, 0.1), (0.8, 0.2), (0.9, 0.9), (0.1, 0.8)), (800, 600))
        self.assertEqual(calibration.map_point((0.0, 0.0)), (0.0, 0.0))
        mapped = calibration.map_point((0.8, 0.2))
        self.assertAlmostEqual(mapped[0], 799.0, places=5)
        self.assertAlmostEqual(mapped[1], 0.0, places=5)

    def test_rejects_invalid_calibration(self):
        with self.assertRaises(ValueError):
            PerspectiveCalibration.from_corners(((0, 0),) * 4, (800, 600))
        with self.assertRaises(ValueError):
            PerspectiveCalibration.from_corners(((0, 0),) * 3, (800, 600))
        with self.assertRaises(ValueError):
            PerspectiveCalibration.from_corners(
                ((0, 0), (1, 1), (1, 0), (0, 1)), (800, 600))

    def test_versioned_calibration_round_trip_and_geometry_check(self):
        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.2), (0.9, 0.2), (0.9, 0.8), (0.1, 0.8)), (1000, 500))
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "calibration.json"
            calibration.save(path)
            loaded = PerspectiveCalibration.load(path, expected_display_size=(1000, 500))
            self.assertEqual(loaded.source_corners, calibration.source_corners)
            with self.assertRaises(ValueError):
                PerspectiveCalibration.load(path, expected_display_size=(1920, 1080))

    def test_invalid_calibration_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "calibration.json"
            path.write_text("not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                PerspectiveCalibration.load(path)
            path.write_text('{"schema_version": 99}', encoding="utf-8")
            with self.assertRaises(ValueError):
                PerspectiveCalibration.load(path)
            path.write_text(
                '{"schema_version": 1, "source_corners": [[0,0],[1,1],[1,0],[0,1]], '
                '"display_size": [800,600]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                PerspectiveCalibration.load(path)

    def test_coordinate_boundaries_are_clamped_to_pixel_bounds(self):
        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (320, 200))
        self.assertEqual(calibration.map_point((0.0, 0.0)), (0.0, 0.0))
        self.assertEqual(calibration.map_point((1.0, 1.0)), (319.0, 199.0))
        self.assertEqual(calibration.map_point((1.5, -0.5)), (319.0, 0.0))

    def test_mirrored_preview_coordinates_are_not_mirrored_twice(self):
        # MediaPipe receives the already-flipped preview image in the camera
        # pipeline; its normalized landmark coordinates map directly to that view.
        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (100, 100))
        self.assertEqual(calibration.map_point((0.1, 0.1)), (0.0, 0.0))
        self.assertEqual(calibration.map_point((0.9, 0.1)), (99.0, 0.0))


class SpatialInteractionTests(unittest.TestCase):
    def test_air_pointer_requires_arm_tracking_and_pinched_clutch(self):
        class Sink:
            def __init__(self):
                self.positions = []
                self.visible = False

            def show_at(self, x, y):
                self.positions.append((x, y))
                self.visible = True

            def hide(self):
                self.visible = False

        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (100, 100))
        sink = Sink()
        pointer = AirPointerController(
            SpatialInteractionEngine(calibration, smoothing_alpha=1.0), sink)
        pinch = HandTrackingObservation(1.0, (("right", (0.5, 0.5)),),
                                        gestures=(("right", "PINCH_MAJOR"),))
        pointer.process(pinch, now=1.0)
        self.assertFalse(sink.visible)
        pointer.arm()
        pointer.process(HandTrackingObservation(1.1, (("right", (0.5, 0.5)),)), now=1.1)
        self.assertFalse(sink.visible)
        pointer.process(HandTrackingObservation(
            1.2, (("right", (0.5, 0.5)),), gestures=(("right", "PINCH_MAJOR"),)), now=1.2)
        self.assertTrue(sink.visible)
        pointer.process(HandTrackingObservation(
            1.25, (("left", (0.3, 0.4)), ("right", (0.5, 0.5))),
            gestures=(("left", "PINCH_MINOR"), ("right", "PINCH_MAJOR"))), now=1.25)
        self.assertFalse(sink.visible)
        self.assertEqual(pointer.state, InteractionState.READY)
        pointer.process(HandTrackingObservation(
            1.27, (("right", (0.5, 0.5)),), gestures=(("right", "PINCH_MAJOR"),)), now=1.27)
        self.assertTrue(sink.visible)
        pointer.process(HandTrackingObservation(1.3, ()), now=1.3)
        self.assertFalse(sink.visible)
        self.assertEqual(pointer.state, InteractionState.SUSPENDED)
        pointer.disarm()
        self.assertEqual(pointer.state, InteractionState.INACTIVE)

    def test_spatial_engine_rejects_out_of_order_and_stale_observations(self):
        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (100, 100))
        engine = SpatialInteractionEngine(calibration)
        engine.arm()
        engine.process(HandTrackingObservation(2.0, (("right", (0.5, 0.5)),)),
                       now=2.0, max_age_seconds=0.25)
        with self.assertRaises(ValueError):
            engine.process(HandTrackingObservation(2.0, ()), now=2.0,
                           max_age_seconds=0.25)
        stale_engine = SpatialInteractionEngine(calibration)
        stale_engine.arm()
        stale = stale_engine.process(
            HandTrackingObservation(1.0, (("right", (0.5, 0.5)),)),
            now=2.0, max_age_seconds=0.25)
        self.assertEqual(stale.hands, ())
        self.assertEqual(stale.interaction_state, InteractionState.SUSPENDED)

    def test_pointer_hides_and_suspends_for_stale_observation(self):
        class Sink:
            visible = False
            def show_at(self, *_point):
                self.visible = True
            def hide(self):
                self.visible = False

        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (100, 100))
        sink = Sink()
        pointer = AirPointerController(SpatialInteractionEngine(calibration), sink)
        pointer.arm()
        state = pointer.process(HandTrackingObservation(
            1.0, (("right", (0.5, 0.5)),), gestures=(("right", "PINCH_MAJOR"),)), now=2.0)
        self.assertFalse(sink.visible)
        self.assertEqual(state, InteractionState.SUSPENDED)

    def test_tracking_loss_hides_pointer_and_requires_fresh_pinch_after_recovery(self):
        class Sink:
            def __init__(self):
                self.positions = []
                self.visible = False
            def show_at(self, x, y):
                self.positions.append((x, y))
                self.visible = True
            def hide(self):
                self.visible = False

        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (100, 100))
        sink = Sink()
        pointer = AirPointerController(
            SpatialInteractionEngine(calibration, smoothing_alpha=1.0), sink)
        pointer.arm()
        def observation(timestamp, hands, gestures=()):
            return HandTrackingObservation(timestamp, hands, gestures=gestures)
        pointer.process(observation(1.0, (("right", (0.5, 0.5)),),
                                   (("right", "PINCH_MAJOR"),)), now=1.0)
        self.assertTrue(sink.visible)
        pointer.process(observation(1.1, ()), now=1.1)
        self.assertFalse(sink.visible)
        previous_count = len(sink.positions)
        pointer.process(observation(1.2, (("right", (0.9, 0.9)),)), now=1.2)
        self.assertFalse(sink.visible)
        self.assertEqual(len(sink.positions), previous_count)
        pointer.process(observation(1.3, (("right", (0.9, 0.9)),),
                                   (("right", "PINCH_MAJOR"),)), now=1.3)
        self.assertTrue(sink.visible)
        self.assertEqual(sink.positions[-1], (99.0, 99.0))

    def test_calibration_requires_stable_observations_at_all_targets(self):
        wizard = CalibrationWorkflow(required_frames=3, max_jitter=0.01)
        with self.assertRaises(ValueError):
            wizard.build((800, 600))
        for index, target in enumerate(wizard.TARGETS):
            for frame in range(3):
                wizard.observe(HandTrackingObservation(
                    float(index * 3 + frame), (("right", target),)))
            self.assertEqual(wizard.stable_frames, 3)
            self.assertTrue(wizard.capture())
        self.assertTrue(wizard.complete)
        calibration = wizard.build((800, 600))
        self.assertEqual(calibration.display_size, (800, 600))

    def test_calibration_rejects_missing_unstable_or_missed_target_samples(self):
        wizard = CalibrationWorkflow(required_frames=3, max_jitter=0.005)
        wizard.observe(HandTrackingObservation(0.0, ()))
        self.assertFalse(wizard.capture())
        target = wizard.target
        for index, point in enumerate((target, (0.2, 0.2), target)):
            wizard.observe(HandTrackingObservation(float(index), (("right", point),)))
        self.assertEqual(wizard.stable_frames, 1)
        self.assertFalse(wizard.capture())

    def test_engine_maps_both_hands_and_suspends_on_tracking_loss(self):
        calibration = PerspectiveCalibration.from_corners(
            ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), (100, 100))
        engine = SpatialInteractionEngine(calibration, smoothing_alpha=1.0)
        engine.arm()
        frame = engine.process(HandTrackingObservation(
            1.0, (("left", (0.1, 0.1)), ("right", (0.9, 0.9)))))
        self.assertEqual(frame.interaction_state, InteractionState.READY)
        self.assertEqual(frame.hands, (("left", (0.0, 0.0)), ("right", (99.0, 99.0))))
        engine.clutch(True)
        missing = engine.process(HandTrackingObservation(2.0, ()))
        self.assertEqual(missing.interaction_state, InteractionState.SUSPENDED)
        self.assertEqual(missing.hands, ())
        recovered = engine.process(HandTrackingObservation(3.0, (("left", (0.1, 0.1)),)))
        self.assertEqual(recovered.interaction_state, InteractionState.READY)

    def test_dispatcher_keeps_slow_consumer_off_publisher_thread(self):
        entered = threading.Event()
        release = threading.Event()

        def consume(_observation):
            entered.set()
            release.wait(1.0)

        dispatcher = ObservationDispatcher(consume, capacity=1)
        try:
            observation = HandTrackingObservation(1.0, ())
            self.assertTrue(dispatcher.submit(observation))
            self.assertTrue(entered.wait(1.0))
            self.assertTrue(dispatcher.submit(observation))
            self.assertTrue(dispatcher.submit(observation))
        finally:
            release.set()
            dispatcher.close()

    def test_dispatcher_overflow_drops_oldest_pending_observation(self):
        entered = threading.Event()
        release = threading.Event()
        newest_consumed = threading.Event()
        consumed = []
        def consume(observation):
            consumed.append(observation.timestamp)
            if observation.timestamp == 3.0:
                newest_consumed.set()
            if observation.timestamp == 1.0:
                entered.set()
                release.wait(1.0)

        dispatcher = ObservationDispatcher(consume, capacity=1)
        try:
            dispatcher.submit(HandTrackingObservation(1.0, ()))
            self.assertTrue(entered.wait(1.0))
            dispatcher.submit(HandTrackingObservation(2.0, ()))
            dispatcher.submit(HandTrackingObservation(3.0, ()))
            release.set()
            self.assertTrue(newest_consumed.wait(1.0))
            dispatcher.close(timeout=1.0)
            self.assertEqual(consumed, [1.0, 3.0])
            self.assertFalse(dispatcher.submit(HandTrackingObservation(4.0, ())))
        finally:
            release.set()
            dispatcher.close(timeout=1.0)

    def test_smoother_is_configurable_and_resets(self):
        smoother = ExponentialSmoother(alpha=0.5)
        self.assertEqual(smoother.update((0, 0)), (0, 0))
        self.assertEqual(smoother.update((10, 4)), (5, 2))
        smoother.reset()
        self.assertEqual(smoother.update((10, 4)), (10, 4))

    def test_state_machine_requires_tracking_and_clutch(self):
        machine = InteractionStateMachine()
        self.assertEqual(machine.arm(), InteractionState.SUSPENDED)
        self.assertEqual(machine.clutch(True), InteractionState.SUSPENDED)
        self.assertEqual(machine.tracking(True), InteractionState.READY)
        self.assertEqual(machine.clutch(True), InteractionState.ACTIVE)
        self.assertEqual(machine.tracking(False), InteractionState.SUSPENDED)
        self.assertEqual(machine.tracking(True), InteractionState.READY)
        self.assertEqual(machine.disarm(), InteractionState.INACTIVE)

    def test_stabilizer_emits_edges_only_after_consistent_frames(self):
        stabilizer = GestureStabilizer(required_frames=3)
        self.assertIsNone(stabilizer.update("PINCH"))
        self.assertIsNone(stabilizer.update(None))
        self.assertIsNone(stabilizer.update("PINCH"))
        self.assertIsNone(stabilizer.update("PINCH"))
        event = stabilizer.update("PINCH")
        self.assertEqual((event.previous, event.current, event.stable_frames),
                         (None, "PINCH", 3))
        self.assertIsNone(stabilizer.update("PINCH"))
        release = stabilizer.update(None)
        self.assertIsNone(release)
        self.assertIsNone(stabilizer.update(None))
        release = stabilizer.update(None)
        self.assertEqual((release.previous, release.current), ("PINCH", None))

    def test_hand_observation_is_structured_and_validated(self):
        observation = HandTrackingObservation(1.0, (("left", (0.25, 0.75)),))
        self.assertEqual(observation.hands[0][0], "left")
        with self.assertRaises(ValueError):
            HandTrackingObservation(float("nan"), ())


if __name__ == "__main__":
    unittest.main()
