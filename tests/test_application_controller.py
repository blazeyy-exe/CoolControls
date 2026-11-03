import json
import logging
import pathlib
import queue
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from airspace_config import AirspaceConfig
from application_controller import (
    ApplicationController,
    ApplicationEvent,
    ApplicationState,
    ApplicationStateMachine,
)
from spatial_interaction import HandTrackingObservation


class FakeCamera:
    def __init__(self, fail=False):
        self.fail = fail
        self.stop_event = threading.Event()
        self.started = threading.Event()
        self.cleaned = threading.Event()

    def start(self, presenter_mode=None, spatial_observer=None, control_queue=None,
              runtime_callback=None):
        if self.fail:
            raise RuntimeError("mock camera initialization failure")
        runtime_callback("camera_connected", {
            "camera_index": 1, "resolution": [640, 480], "fps": 30.0})
        runtime_callback("tracking_started", {})
        runtime_callback("calibration_status", {"status": "ready"})
        spatial_observer(HandTrackingObservation(
            time.monotonic(), (("right", (0.5, 0.5)),)))
        self.started.set()
        self.stop_event.wait(2.0)
        self.cleaned.set()
        runtime_callback("camera_disconnected", {"reason": "mock_stopped"})

    def stop(self):
        self.stop_event.set()


class ApplicationConfigTests(unittest.TestCase):
    def test_defaults_and_versioned_round_trip(self):
        defaults = AirspaceConfig()
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "airspace_config.json"
            defaults.save(path)
            loaded = AirspaceConfig.load(path)
        self.assertEqual(loaded, defaults)
        self.assertEqual(loaded.public_dict()["camera_index"], 0)

    def test_rejects_unsafe_or_out_of_range_preferences(self):
        for values in (
                {"camera_index": -1},
                {"camera_index": True},
                {"camera_width": 1920},
                {"tracking_confidence": 2},
                {"pointer_smoothing_alpha": 0},
                {"preferred_interaction_mode": "desktop_shell"},
                {"calibration_profile": "..\\outside.json"},
                {"unknown_internal_option": 1}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                AirspaceConfig.from_mapping(values)

    def test_rejects_invalid_persisted_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "bad.json"
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError):
                AirspaceConfig.load(path)


class ApplicationStateTests(unittest.TestCase):
    def test_state_machine_rejects_impossible_transition(self):
        machine = ApplicationStateMachine(ApplicationState.READY)
        self.assertTrue(machine.transition(ApplicationState.INITIALIZING))
        with self.assertRaises(ValueError):
            machine.transition(ApplicationState.STOPPED)

    def test_event_contract_is_versioned_and_json_serializable(self):
        event = ApplicationEvent("evt-1", "camera_connected", "2026-11-03T00:00:00+00:00",
                                 {"camera_index": 0})
        value = event.to_dict()
        self.assertEqual(value["schema_version"], 1)
        self.assertEqual(value["event_type"], "camera_connected")
        json.dumps(value)


class ApplicationControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.camera = FakeCamera()
        self.controller = ApplicationController(
            config_path=pathlib.Path(self.temp_dir.name) / "settings.json",
            log_path=pathlib.Path(self.temp_dir.name) / "airspace.log",
            camera_factory=lambda: self.camera,
            logger=logging.getLogger("airspace.test.{}".format(id(self))),
        )

    def tearDown(self):
        self.controller.shutdown()
        self.temp_dir.cleanup()

    def wait_for(self, predicate, timeout=1.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.005)
        return bool(predicate())

    def start_camera(self):
        result = self.controller.start_tracking()
        self.assertTrue(result["ok"])
        self.assertTrue(self.camera.started.wait(1.0))

    def test_start_stop_lifecycle_and_device_snapshot(self):
        self.start_camera()
        snapshot = self.controller.snapshot()
        self.assertEqual(snapshot["state"], "tracking")
        self.assertTrue(snapshot["camera"]["connected"])
        self.assertEqual(snapshot["camera"]["device"]["resolution"], [640, 480])
        self.assertEqual(self.controller.start_tracking()["code"], "already_running")
        self.assertTrue(self.controller.stop_tracking()["ok"])
        self.assertTrue(self.wait_for(lambda: self.controller.state == ApplicationState.STOPPED))
        self.assertTrue(self.camera.cleaned.is_set())
        self.assertFalse(self.controller.snapshot()["camera"]["connected"])

    def test_calibration_and_air_pointer_commands_use_camera_worker_queue(self):
        self.start_camera()
        self.assertTrue(self.controller.start_calibration()["ok"])
        self.assertEqual(self.controller.snapshot()["state"], "calibrating")
        self.controller._camera_event("calibration_completed", {"profile": "spatial_calibration.json"})
        arm = self.controller.arm_air_pointer()
        self.assertTrue(arm["ok"])
        self.assertEqual(self.controller.snapshot()["interaction"]["active_mode"], "air_pointer")
        self.assertEqual(self.controller.arm_air_pointer()["code"], "already_armed")
        self.assertTrue(self.controller.disarm_air_pointer()["ok"])

    def test_pointer_reservation_prevents_concurrent_presenter_mode_arming(self):
        class Presenter:
            armed = False
            def is_armed(self):
                return self.armed
            def handle_speech(self, _observation):
                self.armed = True
                return SimpleNamespace(action_id="presenter.arm")

        presenter = Presenter()
        self.controller.presenter_mode = presenter
        self.start_camera()
        self.assertTrue(self.controller.arm_air_pointer()["ok"])
        conflict, result = self.controller.handle_presenter_speech(
            SimpleNamespace(text="start presenter mode"))
        self.assertTrue(conflict)
        self.assertIsNone(result)
        self.assertFalse(presenter.armed)

    def test_presenter_mode_conflicts_with_calibration_and_air_pointer(self):
        class Presenter:
            armed = True
            def is_armed(self):
                return self.armed

        presenter = Presenter()
        controller = ApplicationController(
            presenter_mode=presenter,
            config_path=pathlib.Path(self.temp_dir.name) / "other.json",
            log_path=pathlib.Path(self.temp_dir.name) / "other.log",
            camera_factory=lambda: self.camera,
            logger=logging.getLogger("airspace.conflict.{}".format(id(self))),
        )
        try:
            self.assertTrue(controller.start_tracking()["ok"])
            self.assertTrue(self.camera.started.wait(1.0))
            self.assertEqual(controller.start_calibration()["code"], "mode_conflict")
            self.assertEqual(controller.arm_air_pointer()["code"], "mode_conflict")
        finally:
            controller.shutdown()

    def test_invalid_commands_preferences_and_frontend_contract(self):
        self.assertEqual(self.controller.command("run_shell")["code"], "unknown_command")
        self.assertEqual(self.controller.command("start_tracking", {"extra": True})["code"],
                         "invalid_payload")
        invalid = self.controller.command("update_preferences", {"tracking_confidence": 3})
        self.assertEqual(invalid["code"], "invalid_preferences")
        saved = self.controller.command("update_preferences", {"camera_index": 2})
        self.assertTrue(saved["ok"])
        self.assertEqual(AirspaceConfig.load(self.controller.config_path).camera_index, 2)
        javascript = (ROOT / "src" / "web" / "js" / "main.js").read_text(encoding="utf-8")
        python_api = (ROOT / "src" / "app.py").read_text(encoding="utf-8")
        self.assertIn("eel.airspace_command", javascript)
        self.assertIn("eel.airspace_get_snapshot", javascript)
        self.assertIn("def airspace_command", python_api)
        self.assertIn("def airspace_get_snapshot", python_api)
        self.assertIn("eel.airspace_on_event", python_api)
        for command in ("start_tracking", "stop_tracking", "start_calibration",
                        "arm_air_pointer", "disarm_air_pointer", "update_preferences"):
            self.assertIn(command, javascript)

    def test_event_queue_is_bounded_and_delivers_timestamped_events(self):
        controller = ApplicationController(
            config_path=pathlib.Path(self.temp_dir.name) / "events.json",
            log_path=pathlib.Path(self.temp_dir.name) / "events.log",
            event_capacity=2,
            logger=logging.getLogger("airspace.events.{}".format(id(self))),
        )
        controller._emit("one")
        controller._emit("two")
        controller._emit("three")
        events = controller.drain_events()
        self.assertEqual([event["event_type"] for event in events], ["two", "three"])
        self.assertTrue(all(event["timestamp"] for event in events))

    def test_camera_initialization_failure_reports_safe_error(self):
        failed = ApplicationController(
            config_path=pathlib.Path(self.temp_dir.name) / "fail.json",
            log_path=pathlib.Path(self.temp_dir.name) / "fail.log",
            camera_factory=lambda: (_ for _ in ()).throw(RuntimeError("mock no camera")),
            logger=logging.getLogger("airspace.failure.{}".format(id(self))),
        )
        failed.start_tracking()
        self.assertTrue(self.wait_for(
            lambda: failed.state == ApplicationState.CAMERA_UNAVAILABLE))
        snapshot = failed.snapshot()
        self.assertEqual(snapshot["state"], "camera_unavailable")
        self.assertIn("Check the selected camera", snapshot["error"])
        self.assertTrue(any(event["event_type"] == "runtime_error"
                            for event in failed.drain_events()))
        failed.shutdown()


if __name__ == "__main__":
    unittest.main()
