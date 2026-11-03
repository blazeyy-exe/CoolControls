
//user clicked button
document.getElementById("userInputButton").addEventListener("click", getUserInput, false);
//user pressed enter '13'
document.getElementById("userInput").addEventListener("keyup", function (event) {
    if (event.keyCode === 13) {
        //cancel the default action
        event.preventDefault();
        //process event
        getUserInput();
    }
});

eel.expose(addUserMsg);
eel.expose(addAppMsg);


function addUserMsg(msg) {
    addMessage(msg, "from", "rtol");
}

function addAppMsg(msg) {
    addMessage(msg, "to", "ltor");
}

function addMessage(msg, direction, animation) {
    const element = document.getElementById("messages");
    const message = document.createElement("div");
    message.className = "message " + direction + " ready " + animation;
    // Chat messages can contain recognized speech or file names; render them as text.
    message.textContent = String(msg);
    element.appendChild(message);
    element.scrollTop = element.scrollHeight;
    window.setTimeout(function () {
        message.className = "message " + direction;
    }, 500);
}


function getUserInput() {
    const element = document.getElementById("userInput");
    const msg = element.value.trim();
    if (msg.length !== 0) {
        element.value = "";
        eel.getUserInput(msg);
    }
}

// Airspace's versioned Python/Eel contract. Status is event-driven; the UI
// receives transitions and a one-second status update, never camera frames.
eel.expose(airspaceOnEvent, "airspace_on_event");

function setText(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value == null ? "—" : String(value);
}

function renderAirspaceSnapshot(snapshot) {
    if (!snapshot || snapshot.schema_version !== 1) return;
    const camera = snapshot.camera || {};
    const calibration = snapshot.calibration || {};
    const interaction = snapshot.interaction || {};
    setText("appStateBadge", (snapshot.state || "ready").replaceAll("_", " "));
    setText("appStatus", snapshot.error || statusForState(snapshot.state));
    setText("cameraStatus", camera.connected ? "Connected" : "Disconnected");
    setText("trackingStatus", !camera.tracking_started ? "Stopped" :
        camera.hand_detected ? "Hand detected" : "Waiting for hand");
    setText("calibrationStatus", (calibration.status || "unknown").replaceAll("_", " "));
    setText("interactionMode", (interaction.active_mode || "none").replaceAll("_", " "));
    const device = camera.device || {};
    const resolution = Array.isArray(device.resolution) ? device.resolution.join(" × ") : "unknown";
    const fps = Number.isFinite(device.fps) && device.fps > 0 ? ` · ${Math.round(device.fps)} FPS` : "";
    setText("deviceDetails", camera.connected
        ? `Camera ${device.camera_index ?? "?"} · ${resolution}${fps}`
        : "Camera details will appear when connected.");

    const startButton = document.getElementById("trackingButton");
    const isRunning = camera.connected || camera.tracking_started ||
        ["initializing", "tracking", "calibrating", "interaction_armed", "interaction_suspended", "stopping"].includes(snapshot.state);
    startButton.textContent = isRunning ? "Stop tracking" : "Start tracking";
    startButton.disabled = ["initializing", "stopping"].includes(snapshot.state);
    document.getElementById("calibrationButton").disabled =
        !camera.tracking_started || calibration.status === "starting" ||
        interaction.air_pointer_armed || interaction.active_mode === "presenter_mode";
    const pointerButton = document.getElementById("pointerButton");
    pointerButton.textContent = interaction.air_pointer_armed ? "Disarm Air Pointer" : "Arm Air Pointer";
    pointerButton.disabled = !camera.tracking_started ||
        (!interaction.air_pointer_armed && calibration.status !== "ready") ||
        interaction.active_mode === "presenter_mode";
    document.getElementById("cameraIndex").value =
        (snapshot.preferences || {}).camera_index ?? 0;
    document.getElementById("savePreferencesButton").disabled = isRunning;
    const errorElement = document.getElementById("runtimeError");
    errorElement.hidden = !snapshot.error;
    errorElement.textContent = snapshot.error || "";
}

function statusForState(state) {
    const statuses = {
        initializing: "Starting the camera and hand tracker…",
        ready: "Ready. Start tracking to use Airspace controls.",
        camera_unavailable: "Camera unavailable. Check the selected device and permissions.",
        tracking: "Hand tracking is active.",
        calibrating: "Calibration is active. Follow the camera preview targets.",
        interaction_armed: "Air Pointer is armed. Pinch and hold to move it.",
        interaction_suspended: "Air Pointer is suspended until a hand is tracked again.",
        stopping: "Stopping the camera and hand tracker…",
        stopped: "Airspace has stopped.",
        error: "An application error occurred. Check the runtime log for details."
    };
    return statuses[state] || "Airspace status updated.";
}

function airspaceOnEvent(event) {
    if (!event || event.schema_version !== 1) return;
    const payload = event.payload || {};
    const messageByType = {
        camera_connected: "Camera connected.",
        camera_disconnected: "Camera disconnected.",
        hand_detected: "Hand tracking detected a hand.",
        tracking_lost: "Hand tracking lost; waiting for a fresh observation.",
        calibration_started: "Calibration started. Use the camera preview and press Space on each target.",
        calibration_completed: "Calibration saved.",
        calibration_failed: payload.message || "Calibration failed.",
        air_pointer_activated: "Air Pointer activated.",
        air_pointer_deactivated: "Air Pointer released.",
        runtime_error: payload.message || "A runtime error occurred."
    };
    if (messageByType[event.event_type]) setText("appStatus", messageByType[event.event_type]);
    if (event.event_type === "calibration_started") {
        document.getElementById("calibrationHelp").hidden = false;
    } else if (["calibration_completed", "calibration_failed"].includes(event.event_type)) {
        document.getElementById("calibrationHelp").hidden = true;
    }
    if (payload.snapshot) renderAirspaceSnapshot(payload.snapshot);
    else if (event.event_type === "status_update") renderAirspaceSnapshot(payload);
    else refreshAirspaceSnapshot();
}

async function sendAirspaceCommand(command, payload = {}) {
    try {
        const result = await eel.airspace_command(command, payload)();
        if (result && result.snapshot) renderAirspaceSnapshot(result.snapshot);
        if (result && !result.ok) setText("appStatus", result.message);
        return result;
    } catch (error) {
        setText("runtimeError", "Could not communicate with the Airspace backend.");
        document.getElementById("runtimeError").hidden = false;
        return null;
    }
}

async function refreshAirspaceSnapshot() {
    try {
        renderAirspaceSnapshot(await eel.airspace_get_snapshot()());
    } catch (_error) {
        // The backend publishes an application error if it cannot initialize.
    }
}

document.getElementById("trackingButton").addEventListener("click", function () {
    const label = this.textContent.toLowerCase();
    sendAirspaceCommand(label.startsWith("stop") ? "stop_tracking" : "start_tracking");
});
document.getElementById("calibrationButton").addEventListener("click", function () {
    document.getElementById("calibrationHelp").hidden = false;
    sendAirspaceCommand("start_calibration");
});
document.getElementById("pointerButton").addEventListener("click", function () {
    const command = this.textContent.toLowerCase().startsWith("disarm")
        ? "disarm_air_pointer" : "arm_air_pointer";
    sendAirspaceCommand(command);
});
document.getElementById("savePreferencesButton").addEventListener("click", function () {
    const cameraIndex = Number(document.getElementById("cameraIndex").value);
    if (!Number.isInteger(cameraIndex) || cameraIndex < 0 || cameraIndex > 15) {
        setText("appStatus", "Camera index must be a whole number from 0 to 15.");
        return;
    }
    sendAirspaceCommand("update_preferences", {camera_index: cameraIndex});
});

refreshAirspaceSnapshot();
