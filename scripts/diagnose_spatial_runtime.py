"""Report whether the Air Pointer runtime can initialize on this computer.

Run from the project root with the target virtualenv:
    .venv\\Scripts\\python.exe scripts\\diagnose_spatial_runtime.py

Use --skip-camera to check software initialization without opening a camera.
"""

import argparse
import importlib.metadata
import platform
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from camera_utils import open_camera_capture


def report(label, value):
    print("{:<35} {}".format(label + ":", value))


def package_version(distribution):
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "NOT INSTALLED"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-index", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=5.0,
                        help="camera sampling duration (default: 5 seconds)")
    parser.add_argument("--skip-camera", action="store_true",
                        help="do not open a camera")
    parser.add_argument("--skip-overlay", action="store_true",
                        help="do not create a native Windows overlay window")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")

    errors = []
    report("Python", sys.version.replace("\n", " "))
    report("Executable", sys.executable)
    report("Platform", "{} {} {}-bit".format(
        platform.platform(), platform.machine(), 64 if sys.maxsize > 2**32 else 32))
    for dist in ("opencv-contrib-python", "mediapipe", "numpy", "protobuf",
                 "pyautogui", "comtypes", "pycaw", "PyAudio"):
        report(dist, package_version(dist))

    try:
        import pyaudio
        audio = pyaudio.PyAudio()
        try:
            report("Microphone devices", "{} detected".format(
                audio.get_device_count()))
        finally:
            audio.terminate()
    except Exception as error:
        errors.append("Microphone backend: {}".format(error))
        report("Microphone backend", "FAILED ({})".format(error))

    try:
        import cv2
        report("OpenCV import", "OK ({})".format(cv2.__version__))
    except Exception as error:
        cv2 = None
        errors.append("OpenCV import: {}".format(error))
        report("OpenCV import", "FAILED ({})".format(error))

    try:
        import mediapipe as mp
        hands_factory = mp.solutions.hands.Hands
        report("MediaPipe solutions API", "available")
        with hands_factory(max_num_hands=2, min_detection_confidence=0.5,
                           min_tracking_confidence=0.5) as hands:
            report("MediaPipe Hands init", "OK")
            if args.skip_camera:
                report("Camera", "SKIPPED by request")
            elif cv2 is None:
                report("Camera", "SKIPPED (OpenCV unavailable)")
            else:
                probe_camera(cv2, hands, args, report, errors)
    except Exception as error:
        errors.append("MediaPipe initialization: {}".format(error))
        report("MediaPipe initialization", "FAILED ({})".format(error))

    profile_path = ROOT / "spatial_calibration.json"
    try:
        from spatial_interaction import PerspectiveCalibration
        import pyautogui
        display_size = tuple(int(value) for value in pyautogui.size())
        report("Primary display size", "{} (PyAutoGUI)".format(display_size))
        if profile_path.exists():
            try:
                calibration = PerspectiveCalibration.load(
                    profile_path, expected_display_size=display_size)
                report("Spatial calibration", "VALID for current primary display")
                report("Calibration screen bounds", str(calibration.display_size))
            except (OSError, ValueError) as error:
                errors.append("Spatial calibration: {}".format(error))
                report("Spatial calibration", "INVALID ({})".format(error))
        else:
            report("Spatial calibration", "NOT FOUND; run camera preview and press C")
    except Exception as error:
        errors.append("Display/calibration check: {}".format(error))
        report("Display/calibration check", "FAILED ({})".format(error))

    if args.skip_overlay:
        report("Windows overlay lifecycle", "SKIPPED by request")
    else:
        try:
            from desktop_pointer import WindowsPointerOverlay
            overlay = WindowsPointerOverlay()
            overlay.hide()
            overlay.close()
            report("Windows overlay lifecycle", "initialized, hidden, closed")
        except Exception as error:
            errors.append("Windows overlay: {}".format(error))
            report("Windows overlay lifecycle", "FAILED/UNAVAILABLE ({})".format(error))

    try:
        import Gesture_Controller
        report("Gesture controller imports", "OK")
    except Exception as error:
        errors.append("Gesture controller import: {}".format(error))
        report("Gesture controller imports", "FAILED ({})".format(error))

    report("Observation freshness threshold", "250 ms; monotonic timestamps")
    report("Diagnostics result", "{} error(s)".format(len(errors)))
    for error in errors:
        report("Runtime error", error)
    return 1 if errors else 0


def probe_camera(cv2, hands, args, report, errors):
    capture = None
    frame_count = 0
    hand_frames = 0
    tracking_losses = 0
    last_had_hand = False
    timestamps = []
    last_error = ""
    try:
        capture, backend = open_camera_capture(cv2, args.camera_index)
        report("Camera backend", backend)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        declared_fps = capture.get(cv2.CAP_PROP_FPS)
        report("Camera", "OPEN (index {})".format(args.camera_index))
        report("Camera resolution", "{}x{}".format(width, height))
        report("Camera reported FPS", "{}".format(declared_fps))
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            success, frame = capture.read()
            captured_at = time.monotonic()
            if not success:
                last_error = "camera read returned no frame"
                break
            frame_count += 1
            timestamps.append(captured_at)
            # App behavior mirrors the frame before MediaPipe; landmarks therefore
            # already use preview coordinates and must not be mirrored a second time.
            rgb = cv2.cvtColor(cv2.flip(frame, 1), cv2.COLOR_BGR2RGB)
            rgb.flags.writeable = False
            result = hands.process(rgb)
            had_hand = bool(result.multi_hand_landmarks)
            hand_frames += int(had_hand)
            tracking_losses += int(last_had_hand and not had_hand)
            last_had_hand = had_hand
    except Exception as error:
        last_error = str(error)
    finally:
        if capture is not None:
            capture.release()

    measured_fps = ((frame_count - 1) / (timestamps[-1] - timestamps[0])
                    if len(timestamps) > 1 and timestamps[-1] > timestamps[0] else 0.0)
    age = time.monotonic() - timestamps[-1] if timestamps else None
    report("Camera frames sampled", frame_count)
    report("Measured sampling FPS", "{:.1f}".format(measured_fps))
    report("Hand tracking", "{} hand-bearing frames / {}".format(hand_frames, frame_count))
    report("Tracking-loss transitions", tracking_losses)
    report("Observation freshness", "{:.0f} ms after last frame".format(age * 1000)
           if age is not None else "NO FRAME")
    report("Camera released", "yes")
    if last_error:
        errors.append("Camera: {}".format(last_error))
        report("Camera runtime error", last_error)


if __name__ == "__main__":
    raise SystemExit(main())
