# Imports

import cv2
import mediapipe as mp
import pyautogui
import math
import time
from queue import Empty
from pathlib import Path
from enum import IntEnum
from ctypes import cast, POINTER
from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
from google.protobuf.json_format import MessageToDict
import screen_brightness_control as sbcontrol
from interaction_models import GestureObservation
from camera_utils import open_camera_capture
from spatial_interaction import (AirPointerController, CalibrationWorkflow,
                                 HandTrackingObservation, ObservationDispatcher,
                                 PerspectiveCalibration, SpatialInteractionEngine)
from desktop_pointer import WindowsPointerOverlay

# Keep PyAutoGUI's corner fail-safe enabled so the user can stop a runaway cursor.
pyautogui.FAILSAFE = True
mp_drawing = mp.solutions.drawing_utils
mp_hands = mp.solutions.hands

# Gesture Encodings 
class Gest(IntEnum):
    # Binary Encoded
    """
    Enum for mapping all hand gesture to binary number.
    """

    FIST = 0
    PINKY = 1
    RING = 2
    MID = 4
    LAST3 = 7
    INDEX = 8
    FIRST2 = 12
    LAST4 = 15
    THUMB = 16    
    PALM = 31
    
    # Extra Mappings
    V_GEST = 33
    TWO_FINGER_CLOSED = 34
    PINCH_MAJOR = 35
    PINCH_MINOR = 36

# Multi-handedness Labels
class HLabel(IntEnum):
    MINOR = 0
    MAJOR = 1

# Convert Mediapipe Landmarks to recognizable Gestures
class HandRecog:
    """
    Convert Mediapipe Landmarks to recognizable Gestures.
    """
    
    def __init__(self, hand_label):
        """
        Constructs all the necessary attributes for the HandRecog object.

        Parameters
        ----------
            finger : int
                Represent gesture corresponding to Enum 'Gest',
                stores computed gesture for current frame.
            ori_gesture : int
                Represent gesture corresponding to Enum 'Gest',
                stores gesture being used.
            prev_gesture : int
                Represent gesture corresponding to Enum 'Gest',
                stores gesture computed for previous frame.
            frame_count : int
                total no. of frames since 'ori_gesture' is updated.
            hand_result : Object
                Landmarks obtained from mediapipe.
            hand_label : int
                Represents multi-handedness corresponding to Enum 'HLabel'.
        """

        self.finger = 0
        self.ori_gesture = Gest.PALM
        self.prev_gesture = Gest.PALM
        self.frame_count = 0
        self.hand_result = None
        self.hand_label = hand_label
    
    def update_hand_result(self, hand_result):
        self.hand_result = hand_result

    def get_signed_dist(self, point):
        """
        returns signed euclidean distance between 'point'.

        Parameters
        ----------
        point : list contaning two elements of type list/tuple which represents 
            landmark point.
        
        Returns
        -------
        float
        """
        sign = -1
        if self.hand_result.landmark[point[0]].y < self.hand_result.landmark[point[1]].y:
            sign = 1
        dist = (self.hand_result.landmark[point[0]].x - self.hand_result.landmark[point[1]].x)**2
        dist += (self.hand_result.landmark[point[0]].y - self.hand_result.landmark[point[1]].y)**2
        dist = math.sqrt(dist)
        return dist*sign
    
    def get_dist(self, point):
        """
        returns euclidean distance between 'point'.

        Parameters
        ----------
        point : list contaning two elements of type list/tuple which represents 
            landmark point.
        
        Returns
        -------
        float
        """
        dist = (self.hand_result.landmark[point[0]].x - self.hand_result.landmark[point[1]].x)**2
        dist += (self.hand_result.landmark[point[0]].y - self.hand_result.landmark[point[1]].y)**2
        dist = math.sqrt(dist)
        return dist
    
    def get_dz(self,point):
        """
        returns absolute difference on z-axis between 'point'.

        Parameters
        ----------
        point : list contaning two elements of type list/tuple which represents 
            landmark point.
        
        Returns
        -------
        float
        """
        return abs(self.hand_result.landmark[point[0]].z - self.hand_result.landmark[point[1]].z)
    
    # Function to find Gesture Encoding using current finger_state.
    # Finger_state: 1 if finger is open, else 0
    def set_finger_state(self):
        """
        set 'finger' by computing ratio of distance between finger tip 
        , middle knuckle, base knuckle.

        Returns
        -------
        None
        """
        if self.hand_result == None:
            return

        points = [[8,5,0],[12,9,0],[16,13,0],[20,17,0]]
        self.finger = 0
        self.finger = self.finger | 0 #thumb
        for idx,point in enumerate(points):
            
            dist = self.get_signed_dist(point[:2])
            dist2 = self.get_signed_dist(point[1:])
            
            ratio = round(dist / dist2, 1) if abs(dist2) > 1e-6 else 0

            self.finger = self.finger << 1
            if ratio > 0.5 :
                self.finger = self.finger | 1
    

    # Handling Fluctations due to noise
    def get_gesture(self):
        """
        returns int representing gesture corresponding to Enum 'Gest'.
        sets 'frame_count', 'ori_gesture', 'prev_gesture', 
        handles fluctations due to noise.
        
        Returns
        -------
        int
        """
        if self.hand_result == None:
            return Gest.PALM

        current_gesture = Gest.PALM
        if self.finger in [Gest.LAST3,Gest.LAST4] and self.get_dist([8,4]) < 0.05:
            if self.hand_label == HLabel.MINOR :
                current_gesture = Gest.PINCH_MINOR
            else:
                current_gesture = Gest.PINCH_MAJOR

        elif Gest.FIRST2 == self.finger :
            point = [[8,12],[5,9]]
            dist1 = self.get_dist(point[0])
            dist2 = self.get_dist(point[1])
            ratio = dist1/dist2
            if ratio > 1.7:
                current_gesture = Gest.V_GEST
            else:
                if self.get_dz([8,12]) < 0.1:
                    current_gesture =  Gest.TWO_FINGER_CLOSED
                else:
                    current_gesture =  Gest.MID
            
        else:
            current_gesture =  self.finger
        
        if current_gesture == self.prev_gesture:
            self.frame_count += 1
        else:
            self.frame_count = 0

        self.prev_gesture = current_gesture

        if self.frame_count > 4 :
            self.ori_gesture = current_gesture
        return self.ori_gesture

# Executes commands according to detected gestures
class Controller:
    """
    Executes commands according to detected gestures.

    Attributes
    ----------
    tx_old : int
        previous mouse location x coordinate
    ty_old : int
        previous mouse location y coordinate
    flag : bool
        true if V gesture is detected
    grabflag : bool
        true if FIST gesture is detected
    pinchmajorflag : bool
        true if PINCH gesture is detected through MAJOR hand,
        on x-axis 'Controller.changesystembrightness', 
        on y-axis 'Controller.changesystemvolume'.
    pinchminorflag : bool
        true if PINCH gesture is detected through MINOR hand,
        on x-axis 'Controller.scrollHorizontal', 
        on y-axis 'Controller.scrollVertical'.
    pinchstartxcoord : int
        x coordinate of hand landmark when pinch gesture is started.
    pinchstartycoord : int
        y coordinate of hand landmark when pinch gesture is started.
    pinchdirectionflag : bool
        true if pinch gesture movment is along x-axis,
        otherwise false
    prevpinchlv : int
        stores quantized magnitued of prev pinch gesture displacment, from 
        starting position
    pinchlv : int
        stores quantized magnitued of pinch gesture displacment, from 
        starting position
    framecount : int
        stores no. of frames since 'pinchlv' is updated.
    prev_hand : tuple
        stores (x, y) coordinates of hand in previous frame.
    pinch_threshold : float
        step size for quantization of 'pinchlv'.
    """

    tx_old = 0
    ty_old = 0
    trial = True
    flag = False
    grabflag = False
    pinchmajorflag = False
    pinchminorflag = False
    pinchstartxcoord = None
    pinchstartycoord = None
    pinchdirectionflag = None
    prevpinchlv = 0
    pinchlv = 0
    framecount = 0
    prev_hand = None
    pinch_threshold = 0.3
    
    def getpinchylv(hand_result):
        """returns distance beween starting pinch y coord and current hand position y coord."""
        dist = round((Controller.pinchstartycoord - hand_result.landmark[8].y)*10,1)
        return dist

    def getpinchxlv(hand_result):
        """returns distance beween starting pinch x coord and current hand position x coord."""
        dist = round((hand_result.landmark[8].x - Controller.pinchstartxcoord)*10,1)
        return dist
    
    def changesystembrightness():
        """sets system brightness based on 'Controller.pinchlv'."""
        currentBrightnessLv = sbcontrol.get_brightness(display=0)/100.0
        currentBrightnessLv += Controller.pinchlv/50.0
        if currentBrightnessLv > 1.0:
            currentBrightnessLv = 1.0
        elif currentBrightnessLv < 0.0:
            currentBrightnessLv = 0.0       
        sbcontrol.fade_brightness(int(100*currentBrightnessLv) , start = sbcontrol.get_brightness(display=0))
    
    def changesystemvolume():
        """sets system volume based on 'Controller.pinchlv'."""
        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = cast(interface, POINTER(IAudioEndpointVolume))
        currentVolumeLv = volume.GetMasterVolumeLevelScalar()
        currentVolumeLv += Controller.pinchlv/50.0
        if currentVolumeLv > 1.0:
            currentVolumeLv = 1.0
        elif currentVolumeLv < 0.0:
            currentVolumeLv = 0.0
        volume.SetMasterVolumeLevelScalar(currentVolumeLv, None)
    
    def scrollVertical():
        """scrolls on screen vertically."""
        pyautogui.scroll(120 if Controller.pinchlv>0.0 else -120)
        
    
    def scrollHorizontal():
        """scrolls on screen horizontally."""
        pyautogui.keyDown('shift')
        pyautogui.keyDown('ctrl')
        pyautogui.scroll(-120 if Controller.pinchlv>0.0 else 120)
        pyautogui.keyUp('ctrl')
        pyautogui.keyUp('shift')

    # Locate Hand to get Cursor Position
    # Stabilize cursor by Dampening
    def get_position(hand_result):
        """
        returns coordinates of current hand position.

        Locates hand to get cursor position also stabilize cursor by 
        dampening jerky motion of hand.

        Returns
        -------
        tuple(float, float)
        """
        point = 9
        position = [hand_result.landmark[point].x ,hand_result.landmark[point].y]
        sx,sy = pyautogui.size()
        x_old,y_old = pyautogui.position()
        x = int(position[0]*sx)
        y = int(position[1]*sy)
        if Controller.prev_hand is None:
            Controller.prev_hand = x,y
        delta_x = x - Controller.prev_hand[0]
        delta_y = y - Controller.prev_hand[1]

        distsq = delta_x**2 + delta_y**2
        ratio = 1
        Controller.prev_hand = [x,y]

        if distsq <= 25:
            ratio = 0
        elif distsq <= 900:
            ratio = 0.07 * (distsq ** (1/2))
        else:
            ratio = 2.1
        x , y = x_old + delta_x*ratio , y_old + delta_y*ratio
        return (x,y)

    def pinch_control_init(hand_result):
        """Initializes attributes for pinch gesture."""
        Controller.pinchstartxcoord = hand_result.landmark[8].x
        Controller.pinchstartycoord = hand_result.landmark[8].y
        Controller.pinchlv = 0
        Controller.prevpinchlv = 0
        Controller.framecount = 0

    # Hold final position for 5 frames to change status
    def pinch_control(hand_result, controlHorizontal, controlVertical):
        """
        calls 'controlHorizontal' or 'controlVertical' based on pinch flags, 
        'framecount' and sets 'pinchlv'.

        Parameters
        ----------
        hand_result : Object
            Landmarks obtained from mediapipe.
        controlHorizontal : callback function assosiated with horizontal
            pinch gesture.
        controlVertical : callback function assosiated with vertical
            pinch gesture. 
        
        Returns
        -------
        None
        """
        if Controller.framecount == 5:
            Controller.framecount = 0
            Controller.pinchlv = Controller.prevpinchlv

            if Controller.pinchdirectionflag == True:
                controlHorizontal() #x

            elif Controller.pinchdirectionflag == False:
                controlVertical() #y

        lvx =  Controller.getpinchxlv(hand_result)
        lvy =  Controller.getpinchylv(hand_result)
            
        if abs(lvy) > abs(lvx) and abs(lvy) > Controller.pinch_threshold:
            Controller.pinchdirectionflag = False
            if abs(Controller.prevpinchlv - lvy) < Controller.pinch_threshold:
                Controller.framecount += 1
            else:
                Controller.prevpinchlv = lvy
                Controller.framecount = 0

        elif abs(lvx) > Controller.pinch_threshold:
            Controller.pinchdirectionflag = True
            if abs(Controller.prevpinchlv - lvx) < Controller.pinch_threshold:
                Controller.framecount += 1
            else:
                Controller.prevpinchlv = lvx
                Controller.framecount = 0

    def handle_controls(gesture, hand_result):  
        """Impliments all gesture functionality."""      
        x,y = None,None
        if gesture != Gest.PALM :
            x,y = Controller.get_position(hand_result)
        
        # flag reset
        if gesture != Gest.FIST and Controller.grabflag:
            Controller.grabflag = False
            pyautogui.mouseUp(button = "left")

        if gesture != Gest.PINCH_MAJOR and Controller.pinchmajorflag:
            Controller.pinchmajorflag = False

        if gesture != Gest.PINCH_MINOR and Controller.pinchminorflag:
            Controller.pinchminorflag = False

        # implementation
        if gesture == Gest.V_GEST:
            Controller.flag = True
            pyautogui.moveTo(x, y, duration = 0.1)

        elif gesture == Gest.FIST:
            if not Controller.grabflag : 
                Controller.grabflag = True
                pyautogui.mouseDown(button = "left")
            pyautogui.moveTo(x, y, duration = 0.1)

        elif gesture == Gest.MID and Controller.flag:
            pyautogui.click()
            Controller.flag = False

        elif gesture == Gest.INDEX and Controller.flag:
            pyautogui.click(button='right')
            Controller.flag = False

        elif gesture == Gest.TWO_FINGER_CLOSED and Controller.flag:
            pyautogui.doubleClick()
            Controller.flag = False

        elif gesture == Gest.PINCH_MINOR:
            if Controller.pinchminorflag == False:
                Controller.pinch_control_init(hand_result)
                Controller.pinchminorflag = True
            Controller.pinch_control(hand_result,Controller.scrollHorizontal, Controller.scrollVertical)
        
        elif gesture == Gest.PINCH_MAJOR:
            if Controller.pinchmajorflag == False:
                Controller.pinch_control_init(hand_result)
                Controller.pinchmajorflag = True
            Controller.pinch_control(hand_result,Controller.changesystembrightness, Controller.changesystemvolume)
        
'''
----------------------------------------  Main Class  ----------------------------------------
    Entry point of Gesture Controller
'''


class GestureController:
    """
    Handles camera, obtain landmarks from mediapipe, entry point
    for whole program.

    Attributes
    ----------
    gc_mode : int
        indicates weather gesture controller is running or not,
        1 if running, otherwise 0.
    cap : Object
        object obtained from cv2, for capturing video frame.
    CAM_HEIGHT : int
        highet in pixels of obtained frame from camera.
    CAM_WIDTH : int
        width in pixels of obtained frame from camera.
    hr_major : Object of 'HandRecog'
        object representing major hand.
    hr_minor : Object of 'HandRecog'
        object representing minor hand.
    dom_hand : bool
        True if right hand is domaniant hand, otherwise False.
        default True.
    """
    gc_mode = 0
    cap = None
    CAM_HEIGHT = None
    CAM_WIDTH = None
    hr_major = None # Right Hand by default
    hr_minor = None # Left hand by default
    dom_hand = True

    def __init__(self, camera_index=0, camera_resolution=None,
                 tracking_confidence=0.5, smoothing_alpha=0.45,
                 calibration_profile="spatial_calibration.json",
                 lifecycle_callback=None):
        """Open the selected camera; preserve the no-argument legacy call."""
        self.camera_index = camera_index
        self.camera_resolution = camera_resolution
        self.tracking_confidence = tracking_confidence
        self.smoothing_alpha = smoothing_alpha
        self.calibration_profile = calibration_profile
        self.lifecycle_callback = lifecycle_callback
        try:
            GestureController.cap, self.camera_backend = open_camera_capture(
                cv2, camera_index)
        except RuntimeError as error:
            GestureController.cap = None
            GestureController.gc_mode = 0
            self._emit_lifecycle("camera_unavailable", {
                "message": str(error), "camera_index": camera_index})
            raise
        if camera_resolution is not None:
            GestureController.cap.set(cv2.CAP_PROP_FRAME_WIDTH, camera_resolution[0])
            GestureController.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, camera_resolution[1])
        GestureController.gc_mode = 1
        GestureController.CAM_HEIGHT = GestureController.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        GestureController.CAM_WIDTH = GestureController.cap.get(cv2.CAP_PROP_FRAME_WIDTH)
        self._emit_lifecycle("camera_connected", {
            "camera_index": camera_index,
            "backend": self.camera_backend,
            "resolution": [int(GestureController.CAM_WIDTH),
                           int(GestureController.CAM_HEIGHT)],
            "fps": GestureController.cap.get(cv2.CAP_PROP_FPS),
        })

    def _emit_lifecycle(self, event_type, payload=None, callback=None):
        callback = callback or self.lifecycle_callback
        if callback is not None:
            callback(event_type, payload or {})

    def stop(self):
        """Request a clean loop exit; resource release stays in start()'s finally."""
        GestureController.gc_mode = 0
    
    def classify_hands(results):
        """
        sets 'hr_major', 'hr_minor' based on classification(left, right) of 
        hand obtained from mediapipe, uses 'dom_hand' to decide major and
        minor hand.
        """
        left , right = None,None
        try:
            handedness_dict = MessageToDict(results.multi_handedness[0])
            if handedness_dict['classification'][0]['label'] == 'Right':
                right = results.multi_hand_landmarks[0]
            else :
                left = results.multi_hand_landmarks[0]
        except:
            pass

        try:
            handedness_dict = MessageToDict(results.multi_handedness[1])
            if handedness_dict['classification'][0]['label'] == 'Right':
                right = results.multi_hand_landmarks[1]
            else :
                left = results.multi_hand_landmarks[1]
        except:
            pass
        
        if GestureController.dom_hand == True:
            GestureController.hr_major = right
            GestureController.hr_minor = left
        else :
            GestureController.hr_major = left
            GestureController.hr_minor = right

    def start(self, presenter_mode=None, spatial_observer=None, control_queue=None,
              runtime_callback=None):
        """
        Entry point of whole programm, caputres video frame and passes, obtains
        landmark from mediapipe and passes it to 'handmajor' and 'handminor' for
        controlling.
        """
        
        handmajor = HandRecog(HLabel.MAJOR)
        handminor = HandRecog(HLabel.MINOR)
        Controller.flag = False
        Controller.prev_hand = None
        Controller.pinchmajorflag = False
        Controller.pinchminorflag = False
        last_presenter_gesture = None
        profile_path = Path(__file__).resolve().parents[1] / self.calibration_profile
        try:
            display_size = tuple(int(value) for value in pyautogui.size())
        except Exception as error:
            self.stop()
            if GestureController.cap is not None:
                try:
                    GestureController.cap.release()
                finally:
                    GestureController.cap = None
            self._emit_lifecycle("runtime_error", {
                "code": "display_initialization_failed",
                "message": "Could not read the Windows display dimensions."}, runtime_callback)
            raise RuntimeError("Could not read the Windows display dimensions.") from error
        runtime = {"pointer": None, "overlay": None,
                   "status": "Spatial pointer is not calibrated.",
                   "disconnect_reason": "session_closed"}

        def emit(event_type, payload=None):
            self._emit_lifecycle(event_type, payload, runtime_callback)

        def install_calibration(calibration):
            overlay = None
            try:
                overlay = WindowsPointerOverlay()
                pointer = AirPointerController(SpatialInteractionEngine(
                    calibration, smoothing_alpha=self.smoothing_alpha), overlay)
                runtime["overlay"], runtime["pointer"] = overlay, pointer
                runtime["status"] = "Calibration ready. Press P to arm; pinch to point."
                emit("overlay_initialized", {})
                emit("calibration_status", {"status": "ready"})
            except (OSError, RuntimeError) as error:
                if overlay is not None:
                    overlay.close()
                runtime["overlay"], runtime["pointer"] = None, None
                runtime["status"] = "Pointer overlay unavailable: {}".format(error)
                emit("runtime_error", {"code": "overlay_initialization_failed",
                                       "message": runtime["status"]})

        if profile_path.exists():
            try:
                install_calibration(PerspectiveCalibration.load(
                    profile_path, expected_display_size=display_size))
            except (OSError, ValueError) as error:
                runtime["status"] = "Saved calibration is unavailable: {}. Press C to recalibrate.".format(
                    error)
                emit("calibration_status", {"status": "invalid"})
        else:
            runtime["status"] = "Not calibrated. Press C to calibrate."
            emit("calibration_status", {"status": "missing"})

        def receive_spatial_observation(observation):
            pointer = runtime["pointer"]
            if pointer is not None:
                state = pointer.process(observation)
                active = state.value == "active"
                if active and not runtime.get("pointer_active", False):
                    emit("air_pointer_active")
                elif not active and runtime.get("pointer_active", False):
                    emit("air_pointer_inactive")
                runtime["pointer_active"] = active
                if pointer.armed:
                    runtime["status"] = {
                        "active": "Air Pointer active. Release pinch to stop.",
                        "ready": "Air Pointer ready. Pinch and hold to point.",
                        "suspended": "Air Pointer suspended. Waiting for a tracked hand.",
                        "inactive": "Air Pointer is disarmed.",
                    }.get(state.value, "Air Pointer state: {}".format(state.value))

        def dispatch_observation(observation):
            receive_spatial_observation(observation)
            if spatial_observer is not None:
                spatial_observer(observation)

        observation_dispatcher = (ObservationDispatcher(
            dispatch_observation,
            on_error=lambda error: print(
                "Spatial observation consumer failed: {}".format(error)))
            )
        calibration_workflow = None

        def begin_calibration():
            nonlocal calibration_workflow
            if presenter_mode is not None and presenter_mode.is_armed():
                runtime["status"] = "Disarm Presenter Mode before spatial calibration."
                emit("calibration_failed", {"message": runtime["status"]})
                return False
            if runtime["pointer"] is not None:
                runtime["pointer"].disarm()
                emit("air_pointer_disarmed")
            if Controller.grabflag:
                pyautogui.mouseUp(button='left')
                Controller.grabflag = False
            Controller.prev_hand = None
            calibration_workflow = CalibrationWorkflow()
            runtime["status"] = "Calibration in progress."
            emit("calibration_started")
            return True

        def arm_pointer():
            pointer = runtime["pointer"]
            if pointer is None:
                runtime["status"] = "Calibrate first. Press C to start calibration."
                return False
            if calibration_workflow is not None:
                runtime["status"] = "Finish or cancel calibration before arming pointer."
                return False
            if presenter_mode is not None and presenter_mode.is_armed():
                runtime["status"] = "Disarm Presenter Mode before arming Air Pointer."
                return False
            pointer.arm()
            runtime["status"] = "Air Pointer armed. Pinch and hold to move; release to stop."
            emit("air_pointer_armed")
            return True

        def disarm_pointer():
            pointer = runtime["pointer"]
            if pointer is not None and pointer.armed:
                pointer.disarm()
                runtime["status"] = "Air Pointer disarmed."
                emit("air_pointer_disarmed")
                return True
            return False

        def process_control_commands():
            if control_queue is None:
                return
            while True:
                try:
                    item = control_queue.get_nowait()
                except Empty:
                    return
                command = item.get("command") if isinstance(item, dict) else None
                if command == "start_calibration":
                    begin_calibration()
                elif command == "arm_air_pointer":
                    arm_pointer()
                elif command == "disarm_air_pointer":
                    disarm_pointer()
                elif command == "stop":
                    self.stop()
                    return

        try:
            with mp_hands.Hands(max_num_hands=2,
                                min_detection_confidence=self.tracking_confidence,
                                min_tracking_confidence=self.tracking_confidence) as hands:
                emit("tracking_started")
                while GestureController.cap.isOpened() and GestureController.gc_mode:
                    process_control_commands()
                    if not GestureController.gc_mode:
                        break
                    success, image = GestureController.cap.read()

                    if not success:
                        print("Camera disconnected or frame unavailable. Gesture recognition stopped; "
                              "restart gesture recognition to reconnect.")
                        runtime["disconnect_reason"] = "frame_read_failed"
                        break
                    if not GestureController.gc_mode:
                        break

                    # Timestamp the observation after the blocking camera read so
                    # freshness checks reflect when this frame actually arrived.
                    frame_timestamp = time.monotonic()
                
                    image = cv2.cvtColor(cv2.flip(image, 1), cv2.COLOR_BGR2RGB)
                    image.flags.writeable = False
                    results = hands.process(image)
                    tracked = []
                    if results.multi_hand_landmarks:
                        for hand_index, landmarks in enumerate(results.multi_hand_landmarks):
                            label = "hand_{}".format(hand_index)
                            try:
                                handedness = MessageToDict(results.multi_handedness[hand_index])
                                label = handedness['classification'][0]['label'].lower()
                            except (IndexError, KeyError, TypeError, ValueError):
                                pass
                            fingertip = landmarks.landmark[8]
                            # The frame was flipped before hands.process(), so
                            # these normalized coordinates already match preview
                            # space; do not apply a second x-axis mirror here.
                            tracked.append((label, (fingertip.x, fingertip.y)))
                
                    image.flags.writeable = True
                    image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)

                    if results.multi_hand_landmarks:
                        GestureController.classify_hands(results)
                        handmajor.update_hand_result(GestureController.hr_major)
                        handminor.update_hand_result(GestureController.hr_minor)

                        handmajor.set_finger_state()
                        handminor.set_finger_state()
                        minor_gesture = handminor.get_gesture()
                        major_gesture = handmajor.get_gesture()
                        if minor_gesture == Gest.PINCH_MINOR:
                            gest_name = minor_gesture
                            selected_hand = handminor
                        else:
                            gest_name = major_gesture
                            selected_hand = handmajor

                        tracked_ids = {hand_id for hand_id, _ in tracked}
                        major_id = "right" if GestureController.dom_hand else "left"
                        minor_id = "left" if GestureController.dom_hand else "right"
                        gesture_events = []
                        if GestureController.hr_major is not None and major_id in tracked_ids:
                            name = (Gest(major_gesture).name
                                    if major_gesture in Gest._value2member_map_ else "UNKNOWN")
                            gesture_events.append((major_id, name))
                        if GestureController.hr_minor is not None and minor_id in tracked_ids:
                            name = (Gest(minor_gesture).name
                                    if minor_gesture in Gest._value2member_map_ else "UNKNOWN")
                            gesture_events.append((minor_id, name))
                        observation = HandTrackingObservation(
                            timestamp=frame_timestamp, hands=tuple(tracked),
                            gestures=tuple(gesture_events))
                        if calibration_workflow is not None:
                            calibration_workflow.observe(observation)
                        observation_dispatcher.submit(observation)

                        if presenter_mode is not None:
                            mode_state, session_id, context_generation = presenter_mode.input_token()
                        else:
                            mode_state, session_id, context_generation = None, None, 0
                        if mode_state == 'armed':
                            if calibration_workflow is not None:
                                calibration_workflow = None
                                runtime["status"] = (
                                    "Calibration cancelled because Presenter Mode was armed.")
                                emit("calibration_cancelled")
                            pointer = runtime["pointer"]
                            if pointer is not None and pointer.armed:
                                disarm_pointer()
                                runtime["status"] = "Presenter Mode active; Air Pointer disarmed."
                            if Controller.grabflag:
                                pyautogui.mouseUp(button='left')
                                Controller.grabflag = False
                            gesture_name = (Gest(gest_name).name
                                            if gest_name in Gest._value2member_map_
                                            else 'UNKNOWN_{}'.format(gest_name))
                            if gesture_name != last_presenter_gesture:
                                presenter_mode.submit_gesture(GestureObservation(
                                    gesture=gesture_name,
                                    timestamp=time.monotonic(),
                                    stable_frames=selected_hand.frame_count,
                                    session_id=session_id,
                                    context_generation=context_generation))
                            last_presenter_gesture = gesture_name
                        else:
                            last_presenter_gesture = None
                            pointer = runtime["pointer"]
                            if calibration_workflow is None and (pointer is None or not pointer.armed):
                                Controller.handle_controls(gest_name, selected_hand.hand_result)
                        for hand_landmarks in results.multi_hand_landmarks:
                            mp_drawing.draw_landmarks(image, hand_landmarks, mp_hands.HAND_CONNECTIONS)
                    else:
                        observation = HandTrackingObservation(
                            timestamp=frame_timestamp, hands=())
                        if calibration_workflow is not None:
                            calibration_workflow.observe(observation)
                        observation_dispatcher.submit(observation)
                        Controller.prev_hand = None
                        Controller.flag = False
                        Controller.pinchmajorflag = False
                        Controller.pinchminorflag = False
                        if (presenter_mode is not None and last_presenter_gesture is not None):
                            mode_state, session_id, context_generation = presenter_mode.input_token()
                        else:
                            mode_state = None
                        if mode_state == 'armed' and last_presenter_gesture is not None:
                            presenter_mode.submit_gesture(GestureObservation(
                                gesture=Gest.PALM.name,
                                timestamp=time.monotonic(),
                                session_id=session_id,
                                context_generation=context_generation))
                        last_presenter_gesture = None
                        if Controller.grabflag:
                            pyautogui.mouseUp(button='left')
                            Controller.grabflag = False

                    if calibration_workflow is not None:
                        target = calibration_workflow.target
                        if target is not None:
                            target_x, target_y = int(target[0] * image.shape[1]), int(
                                target[1] * image.shape[0])
                            cv2.circle(image, (target_x, target_y), 24, (0, 255, 255), 3)
                            cv2.drawMarker(image, (target_x, target_y), (0, 255, 255),
                                           cv2.MARKER_CROSS, 32, 2)
                        done, total = calibration_workflow.progress
                        calibration_text = "Calibration {}/{}: hold fingertip on target; Space captures".format(
                            done + (0 if calibration_workflow.complete else 1), total)
                        cv2.putText(image, calibration_text, (12, 28),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
                        cv2.putText(image, calibration_workflow.error, (12, 54),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
                    else:
                        cv2.putText(image, runtime["status"], (12, 28),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
                        cv2.putText(image, "C calibrate | P arm/disarm pointer | Enter exit",
                                    (12, 52), cv2.FONT_HERSHEY_SIMPLEX, 0.48,
                                    (255, 255, 255), 1)
                    cv2.imshow('Gesture Controller', image)
                    key = cv2.waitKey(5) & 0xFF
                    if key == 13:
                        break
                    elif key in (ord('c'), ord('C')):
                        begin_calibration()
                    elif key == 32 and calibration_workflow is not None:
                        if calibration_workflow.capture():
                            if calibration_workflow.complete:
                                try:
                                    profile = calibration_workflow.build(display_size)
                                    profile.save(profile_path)
                                    if runtime["overlay"] is not None:
                                        runtime["pointer"].disarm()
                                        runtime["overlay"].close()
                                        emit("overlay_closed", {})
                                        runtime["overlay"], runtime["pointer"] = None, None
                                    install_calibration(profile)
                                    emit("calibration_completed", {
                                        "profile": profile_path.name,
                                        "display_size": list(profile.display_size),
                                    })
                                    calibration_workflow = None
                                except (OSError, ValueError, RuntimeError) as error:
                                    calibration_workflow.error = "Could not save calibration: {}".format(error)
                                    emit("calibration_failed", {
                                        "message": "Calibration could not be saved."})
                    elif key == 27:
                        if calibration_workflow is not None:
                            calibration_workflow = None
                            runtime["status"] = "Calibration cancelled."
                            emit("calibration_cancelled")
                        pointer = runtime["pointer"]
                        if pointer is not None:
                            disarm_pointer()
                    elif key in (ord('p'), ord('P')):
                        pointer = runtime["pointer"]
                        if pointer is None:
                            runtime["status"] = "Calibrate first. Press C to start calibration."
                        elif calibration_workflow is not None:
                            runtime["status"] = "Finish or cancel calibration before arming pointer."
                        elif presenter_mode is not None and presenter_mode.is_armed():
                            runtime["status"] = "Disarm Presenter Mode before arming Air Pointer."
                        elif pointer.armed:
                            disarm_pointer()
                        else:
                            arm_pointer()
        finally:
            try:
                observation_dispatcher.close()
            except Exception as error:
                emit("runtime_error", {"code": "observation_shutdown_failed",
                                       "message": "Observation worker did not stop cleanly."})
            if runtime["pointer"] is not None:
                try:
                    runtime["pointer"].disarm()
                    emit("air_pointer_disarmed")
                except Exception:
                    emit("runtime_error", {"code": "pointer_cleanup_failed",
                                           "message": "Air Pointer could not be closed cleanly."})
            if runtime["overlay"] is not None:
                try:
                    runtime["overlay"].close()
                    emit("overlay_closed", {})
                except Exception:
                    emit("runtime_error", {"code": "overlay_cleanup_failed",
                                           "message": "Windows pointer overlay cleanup failed."})
            GestureController.gc_mode = 0
            if Controller.grabflag:
                try:
                    pyautogui.mouseUp(button='left')
                except Exception:
                    pass
                Controller.grabflag = False
            if GestureController.cap is not None:
                try:
                    GestureController.cap.release()
                except Exception:
                    pass
                GestureController.cap = None
            try:
                cv2.destroyAllWindows()
            except Exception:
                pass
            emit("camera_disconnected", {"reason": runtime["disconnect_reason"]})

# uncomment to run directly
# gc1 = GestureController()
# gc1.start()
