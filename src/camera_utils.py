"""OpenCV camera opening helpers shared by the app and runtime diagnostic."""


class CameraOpenError(RuntimeError):
    """Raised when none of the available OpenCV capture backends can open a device."""


def open_camera_capture(cv2, camera_index):
    """Try Windows capture backends before OpenCV's automatic backend selection.

    DirectShow and Media Foundation can behave differently across webcam
    drivers. Keeping the fallback here makes the app and diagnostic test the
    same opening strategy. The returned backend name is suitable for status
    output and does not contain device-specific data.
    """
    backend_candidates = []
    for name in ("DSHOW", "MSMF", "ANY"):
        backend_id = getattr(cv2, "CAP_" + name, None)
        if backend_id is not None and all(existing_id != backend_id
                                          for _, existing_id in backend_candidates):
            backend_candidates.append((name, backend_id))

    failures = []
    for name, backend_id in backend_candidates:
        capture = None
        opened = False
        try:
            capture = (cv2.VideoCapture(camera_index) if name == "ANY"
                       else cv2.VideoCapture(camera_index, backend_id))
            opened = capture is not None and capture.isOpened()
            if opened:
                return capture, name
            failures.append("{} did not open device {}".format(name, camera_index))
        except Exception as error:
            failures.append("{}: {}".format(name, error))
        finally:
            if capture is not None and not opened:
                try:
                    capture.release()
                except Exception:
                    pass

    raise CameraOpenError("Could not open camera {}. Tried {}. Check the camera index, "
                          "Windows camera permissions, and whether another app is "
                          "using the camera.".format(camera_index, "; ".join(failures)))
