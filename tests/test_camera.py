import numpy as np

from vector.config import CameraConfig
from vector.vision.camera import Camera


class _Capture:
    def __init__(self, read):
        self.read = read


def test_camera_read_exception_sets_error_without_killing_capture_loop():
    camera = Camera(CameraConfig(mirror=False))
    camera._running = True

    def fail_read():
        camera._running = False
        raise RuntimeError("simulated capture failure")

    camera._cap = _Capture(fail_read)
    camera._loop()

    assert camera.error == "camera read failed: simulated capture failure"


def test_camera_clears_read_error_after_a_frame_resumes():
    camera = Camera(CameraConfig(mirror=False))
    camera._running = True
    calls = 0

    def read_then_recover():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary capture failure")
        camera._running = False
        return True, np.zeros((4, 4, 3), dtype=np.uint8)

    camera._cap = _Capture(read_then_recover)
    camera._loop()

    assert camera.error is None
    assert camera._frame is not None and camera._frame.index == 1
