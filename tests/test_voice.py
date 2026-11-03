import sys
from types import SimpleNamespace

from vector.voice import PresenterVoiceCommands
from vector.voice import MicrophoneListener


def test_voice_commands_require_arm_and_only_accept_explicit_phrases():
    commands = PresenterVoiceCommands()

    assert commands.handle("next slide") == ("", None)
    assert commands.handle("start presenter mode") == (
        "Presenter voice controls armed.", None)
    assert commands.handle("please go to the next slide") == ("", None)
    assert commands.handle("GO TO THE NEXT SLIDE!") == (
        "Moving to the next slide.", "pagedown")
    assert commands.handle("stop presenter mode") == (
        "Presenter voice controls disarmed.", None)
    assert commands.handle("previous slide") == ("", None)


def test_voice_actions_are_rate_limited(monkeypatch):
    now = [10.0]
    monkeypatch.setattr("vector.voice.time.monotonic", lambda: now[0])
    commands = PresenterVoiceCommands()
    commands.handle("presenter mode")

    assert commands.handle("next") == ("Moving to the next slide.", "pagedown")
    now[0] = 10.5
    assert commands.handle("previous") == ("", None)
    now[0] = 10.81
    assert commands.handle("previous") == ("Moving to the previous slide.", "pageup")


def test_microphone_listener_transcribes_and_stops(monkeypatch):
    class Recognizer:
        pause_threshold = 0.0
        callback = None
        stop_wait = None

        def listen_in_background(self, microphone, callback, phrase_time_limit):
            self.callback = callback
            assert microphone == "microphone"
            assert phrase_time_limit == 5
            return self.stop

        def recognize_google(self, audio, language):
            assert audio == "audio"
            assert language == "en-GB"
            return "next slide"

        def stop(self, wait_for_stop):
            self.stop_wait = wait_for_stop

    recognizer = Recognizer()
    fake_sr = SimpleNamespace(
        Recognizer=lambda: recognizer,
        Microphone=lambda: "microphone",
        UnknownValueError=type("UnknownValueError", (Exception,), {}),
        RequestError=type("RequestError", (Exception,), {}),
    )
    monkeypatch.setitem(sys.modules, "speech_recognition", fake_sr)
    callbacks = []
    listener = MicrophoneListener(lambda text, captured_at: callbacks.append((text, captured_at)),
                                  language="en-GB")

    listener.start()
    assert recognizer.pause_threshold == 0.8
    recognizer.callback(recognizer, "audio")
    listener.stop()

    assert callbacks[0][0] == "next slide"
    assert isinstance(callbacks[0][1], float)
    assert recognizer.stop_wait is False
