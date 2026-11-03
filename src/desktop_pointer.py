"""Small click-through Windows pointer overlay for Air Pointer feedback."""

import os
import threading
import uuid


class WindowsPointerOverlay:
    """Render a colored dot over the desktop without intercepting input."""
    _SIZE = 26

    def __init__(self, colorref=0x00D7FF):
        if os.name != "nt":
            raise OSError("Air Pointer overlay is currently supported on Windows only")
        self._colorref = colorref
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._lock = threading.RLock()
        self._hwnd = None
        self._error = None
        self._thread = threading.Thread(target=self._run, name="air-pointer-overlay", daemon=True)
        self._thread.start()
        if not self._ready.wait(3.0):
            raise RuntimeError("Air Pointer overlay window did not initialize")
        if self._error is not None:
            raise RuntimeError("Air Pointer overlay could not initialize: {}".format(self._error))

    def _run(self):
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # Create the HWND in a per-monitor-aware thread context so Windows
            # does not scale its desktop coordinates through legacy DPI virtualization.
            set_dpi_context = getattr(user32, "SetThreadDpiAwarenessContext", None)
            if set_dpi_context is not None:
                set_dpi_context.argtypes = [ctypes.c_void_p]
                set_dpi_context.restype = ctypes.c_void_p
                set_dpi_context(ctypes.c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                         wintypes.WPARAM, wintypes.LPARAM)
            class PAINTSTRUCT(ctypes.Structure):
                _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL),
                            ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
                            ("fIncUpdate", wintypes.BOOL),
                            ("rgbReserved", ctypes.c_byte * 32)]
            class WNDCLASS(ctypes.Structure):
                _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                            ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                            # ctypes.wintypes does not define HCURSOR on all Python
                            # builds; both cursor and brush are pointer-sized handles.
                            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

            user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
            user32.RegisterClassW.restype = wintypes.ATOM
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
            user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR,
                wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                wintypes.HINSTANCE, wintypes.LPVOID]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF,
                wintypes.BYTE, wintypes.DWORD]
            user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
            user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user32.SetWindowPos.restype = wintypes.BOOL
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.ShowWindow.restype = wintypes.BOOL
            user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
            user32.BeginPaint.restype = wintypes.HDC
            user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
            user32.EndPaint.restype = wintypes.BOOL
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = ctypes.c_int
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.TranslateMessage.restype = wintypes.BOOL
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.restype = LRESULT
            user32.DestroyWindow.argtypes = [wintypes.HWND]
            user32.DestroyWindow.restype = wintypes.BOOL
            user32.PostQuitMessage.argtypes = [ctypes.c_int]
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
            gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
            gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
            gdi32.CreatePen.restype = wintypes.HPEN
            gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            gdi32.SelectObject.restype = wintypes.HGDIOBJ
            gdi32.Ellipse.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int]
            gdi32.Ellipse.restype = wintypes.BOOL
            gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            gdi32.DeleteObject.restype = wintypes.BOOL
            gdi32.PatBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.DWORD]
            gdi32.PatBlt.restype = wintypes.BOOL

            class_name = "CodexAirPointerOverlay_{}".format(uuid.uuid4().hex)
            instance = kernel32.GetModuleHandleW(None)

            def window_proc(hwnd, message, wparam, lparam):
                if message == 0x000F:  # WM_PAINT
                    paint = PAINTSTRUCT()
                    hdc = user32.BeginPaint(hwnd, ctypes.byref(paint))
                    gdi32.PatBlt(hdc, 0, 0, self._SIZE, self._SIZE, 0x00000042)  # BLACKNESS
                    brush = gdi32.CreateSolidBrush(self._colorref)
                    pen = gdi32.CreatePen(0, 2, 0x00FFFFFF)
                    old_brush, old_pen = gdi32.SelectObject(hdc, brush), gdi32.SelectObject(hdc, pen)
                    gdi32.Ellipse(hdc, 3, 3, self._SIZE - 3, self._SIZE - 3)
                    gdi32.SelectObject(hdc, old_brush)
                    gdi32.SelectObject(hdc, old_pen)
                    gdi32.DeleteObject(brush)
                    gdi32.DeleteObject(pen)
                    user32.EndPaint(hwnd, ctypes.byref(paint))
                    return 0
                if message == 0x0084:  # WM_NCHITTEST: pass through mouse hit tests
                    return -1  # HTTRANSPARENT
                if message == 0x0010:  # WM_CLOSE
                    user32.DestroyWindow(hwnd)
                    return 0
                if message == 0x0002:  # WM_DESTROY
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, message, wparam, lparam)

            self._wndproc = WNDPROC(window_proc)
            wndclass = WNDCLASS(0, self._wndproc, 0, 0, instance, None, None, None,
                                None, class_name)
            if not user32.RegisterClassW(ctypes.byref(wndclass)):
                error = ctypes.get_last_error()
                if error != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                    raise ctypes.WinError(error)
            ex_style = 0x00080000 | 0x00000020 | 0x00000080 | 0x00000008 | 0x08000000
            hwnd = user32.CreateWindowExW(
                ex_style, class_name, "", 0x80000000, 0, 0, self._SIZE, self._SIZE,
                None, None, instance, None)
            if not hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            with self._lock:
                self._hwnd = hwnd
            if not user32.SetLayeredWindowAttributes(hwnd, 0x000000, 0, 0x00000001):
                raise ctypes.WinError(ctypes.get_last_error())
            self._ready.set()
            message = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
        except Exception as error:
            self._error = error
            self._ready.set()
        finally:
            self._closed.set()

    def show_at(self, x, y):
        with self._lock:
            hwnd = self._hwnd
        if hwnd is None or self._closed.is_set():
            return False
        import ctypes
        x = int(round(x - self._SIZE / 2))
        y = int(round(y - self._SIZE / 2))
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowPos.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.wintypes.UINT]
        user32.SetWindowPos.restype = ctypes.wintypes.BOOL
        return bool(user32.SetWindowPos(
            hwnd, -1, x, y, self._SIZE, self._SIZE, 0x0010 | 0x0040))

    def hide(self):
        with self._lock:
            hwnd = self._hwnd
        if hwnd is None or self._closed.is_set():
            return False
        import ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.ShowWindow.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.wintypes.BOOL
        return bool(user32.ShowWindow(hwnd, 0))

    def close(self):
        with self._lock:
            hwnd = self._hwnd
        if hwnd is not None and not self._closed.is_set():
            import ctypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostMessageW.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT,
                ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM]
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
            self._thread.join(timeout=1.0)

