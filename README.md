# AIRSPACE

### Control your computer with your hands. No mouse, no touching, just a webcam
 
Airspace uses your camera to track your hand and turns the space in front of it into a touchscreen. Point to move the cursor. Pinch to interact. Draw directly over your screen without physically touching a device.

Powered by real-time computer vision, hand landmark tracking, gesture recognition, and spatial mapping, Airspace brings a new dimension to everyday computer interaction.

---

### Your hands. Your controls.

| Interaction | What it does |
|---|---|
| **Air Pointer** | Point with your index finger and move a cursor across your desktop. Pinch and hold to engage, release to disengage. |
| **Air Draw** | Draw and annotate directly over presentation content using fingertip movement. |
| **Air Erase** | Remove annotations through hand gestures |
| **Air Selection** | Pinch to select digital elements and regions |
| **Air Zoom** | Pinch and spread your hands to enlarge or reduce content |
| **Air Pan** | Navigate enlarged content through natural hand movement |
| **Gesture Navigation** | Navigate slides and trigger presentation controls without a physical clicker |


## MORE THAN A VIRTUAL MOUSE

Airspace isn't built around replacing one input device with another.

It's built around a different interaction model.

- **Touchless desktop interaction:** Control digital interfaces through movement in front of a camera.
- **Spatial pointing:** Translate fingertip movement into calibrated screen coordinates.
- **Natural gesture control:** Use deliberate hand configurations and movements to interact with digital content.
- **Presentation interaction:** Point, annotate, select, and navigate while presenting.
- **Two-hand interaction:** Explore simultaneous hand movements for spatial manipulation.
- **Extensible interaction engine:** Build new interaction experiences on top of the same perception and spatial mapping foundation.


---

## HOW IT WORKS

Airspace combines computer vision, spatial mathematics, gesture interpretation and desktop integration into one real-time interaction pipeline.

<escape>
CAMERA INPUT
     |
     v
HAND TRACKING
     |
     v
LANDMARK EXTRACTION
     |
     v
SPATIAL MAPPING
     |
     v
GESTURE RECOGNITION
     |
     v
INTERACTION STATE ENGINE
     |
     v
DESKTOP INTERACTION
</escape>

### Computer Vision & Hand Tracking
Airspace uses a camera feed to detect hands and extract hand landmarks in real time.

The tracking pipeline identifies relevant fingertip positions and hand configurations, providing the spatial observations needed to interpret movement.

### Spatial Mapping & Calibration
Camera coordinates and desktop coordinates are not the same thing.

Airspace uses a calibration process to establish a mapping between a selected region of the camera image and the display coordinate system.

The spatial engine transforms tracked fingertip positions into corresponding desktop positions, with smoothing to reduce unwanted movement.

Calibration profiles can be saved and loaded for subsequent sessions.

The current approach uses calibrated 2D image-space mapping. It does not claim accurate physical 3D pointing or depth reconstruction. 
### Gesture Recognition
Airspace distinguishes between hand configurations and movements over time.

The interaction system is designed around:
- Static hand configurations.
- Dynamic gestures and movement patterns.
- Pinch detection and release.
- One-hand and two-hand interaction.
- Gesture stabilization to reduce accidental activation.
Rather than treating every gesture as an unrelated command, the system organizes interactions around deliberate modes and interaction states.

### Interaction State Management
Recognizing a gesture isn't enough. The system also needs to understand when an interaction begins, remains active, ends, or should be cancelled.

Airspace uses an interaction state machine to manage activation, release, tracking loss, recovery, and conflicting inputs.

This helps prevent accidental interactions and ensures that the system can safely suspend input when tracking becomes unreliable.

### Desktop Integration
The interaction engine translates spatial input into desktop-level actions.

The current Air Pointer implementation includes a Windows desktop pointer overlay, allowing the interaction to appear outside the camera preview itself.

The broader platform is being designed to support presentation and desktop interaction without requiring every application to be rebuilt specifically for Airspace.

---

## TECHNOLOGY STACK

| Technology | Role |
|---|---|
| Python | Core application and interaction logic |
| OpenCV | Camera capture and image processing |
| MediaPipe | Real-time hand landmark detection |
| NumPy | Coordinate transformations and spatial calculations |
| PyAutoGUI | Desktop input automation |
| Windows APIs | Native desktop integration and pointer overlay |
| Eel | Existing desktop application interface |
| HTML, CSS, JavaScript | Frontend interface |

### Application controls and runtime status

The existing Eel window uses a versioned Python bridge rather than calling
camera code from JavaScript. `airspace_command(command, payload)` starts or
stops the combined camera/tracking session, requests calibration, arms or
disarms Air Pointer, and saves validated preferences.
`airspace_get_snapshot()` returns current application, camera, calibration,
interaction, and preference state. Python publishes timestamped
`airspace_on_event(event)` notifications for lifecycle changes. Camera code
adds events to a bounded queue; the Eel UI loop sends them to the browser.

Camera capture and hand tracking remain one session because the existing
`GestureController` owns both in one loop. User preferences are stored in
`airspace_config.json`; calibration remains a separate profile. Logs are
rotated under `logs/`. Application-layer tests use a mock camera; live Eel,
camera, and MediaPipe integration still needs validation in the supported
Windows runtime.

### Run on Windows

Use 64-bit Python 3.8 for the pinned camera and hand-tracking dependencies.
From PowerShell at the project root, install the environment, run the diagnostic,
then launch Proton:

```powershell
.\scripts\setup_spatial_runtime.ps1
.\.venv\Scripts\python.exe .\scripts\diagnose_spatial_runtime.py
.\.venv\Scripts\python.exe .\src\Proton.py
```

If the camera check cannot open the default device, close other camera apps and
try another index (for example, `--camera-index 1`). Select the same index in
Airspace preferences before starting tracking. The runtime tries DirectShow,
Media Foundation, and OpenCV automatic backend selection in turn. Check Windows
Settings → Privacy & security → Camera to allow desktop apps to access the camera.
Voice input requires a working microphone and the PyAudio dependency installed
by the setup script.

### System Architecture

```text
┌─────────────────────────────────────┐
│           CAMERA INPUT              │
│          RGB Webcam                 │
└─────────────────┬───────────────────┘
                  |
┌─────────────────v───────────────────┐
│          PERCEPTION LAYER           │
│                                     │
│  OpenCV · MediaPipe · Hand Landmarks│
└─────────────────┬───────────────────┘
                  |
┌─────────────────v───────────────────┐
│         SPATIAL ENGINE              │
│                                     │
│ Calibration · Mapping · Smoothing  │
└─────────────────┬───────────────────┘
                  |
┌─────────────────v───────────────────┐
│         GESTURE ENGINE              │
│                                     │
│ Recognition · Stabilization         │
│ Interaction State Management        │
└─────────────────┬───────────────────┘
                  |
┌─────────────────v───────────────────┐
│       INTERACTION CONTROLLERS       │
│                                     │
│ Pointer · Drawing · Selection       │
│ Zoom · Pan · Navigation             │
└─────────────────┬───────────────────┘
                  |
┌─────────────────v───────────────────┐
│        DESKTOP INTEGRATION          │
│                                     │
│ Windows Overlay · Desktop Input     │
└─────────────────────────────────────┘
```

---

## HARDWARE

- A standard webcam.
- A Windows desktop or laptop.
- A display.
- Your hands.

---

## THE SPACE BETWEEN YOU AND YOUR SCREEN

We interact with computers through surfaces. Airspace explores what happens when that surface disappears.

Your hands become the controls. Your movement becomes the input. The space around you becomes the interface.

**Airspace — Touch without contact.**
