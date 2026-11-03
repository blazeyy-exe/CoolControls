import pyttsx3
import speech_recognition as sr
import time
import webbrowser
import datetime
from urllib.parse import quote_plus
from pynput.keyboard import Key, Controller
import sys
import os
#import Gesture_Controller_Gloved as Gesture_Controller
import app
from interaction_models import SpeechObservation
from presenter_mode import PresenterMode
from application_controller import ApplicationController
from ai_orchestrator import (GroqProvider, OllamaCloudProvider, OllamaProvider,
                             load_ollama_api_key, load_project_value, load_secret)
from threading import Event, Lock, Thread
from queue import Empty, Full, Queue


# -------------Object Initialization---------------
r = sr.Recognizer()
keyboard = Controller()
engine = pyttsx3.init()
voices = engine.getProperty('voices')
engine.setProperty('voice', voices[0].id)

# ----------------Variables------------------------
file_exp_status = False
files =[]
path = 'C:\\'
files = []
is_awake = True  #Bot status
def _configured_intent_provider():
    """Enable a local or cloud provider only when explicitly configured."""
    provider_name = load_project_value('PRESENTER_AI_PROVIDER').strip().lower()
    if provider_name not in ('ollama', 'ollama-cloud', 'groq'):
        return None
    if provider_name == 'groq':
        api_key = load_secret('GROQ_API_KEY')
        if not api_key:
            print('Groq is selected, but GROQ_API_KEY is not configured.')
            return None
        try:
            timeout = float(os.environ.get('PRESENTER_AI_TIMEOUT_SECONDS', '30'))
        except ValueError:
            timeout = 30.0
        return GroqProvider(api_key, model='openai/gpt-oss-120b', timeout=timeout)
    if provider_name == 'ollama-cloud':
        api_key = load_ollama_api_key()
        if not api_key:
            print('Ollama Cloud is selected, but OLLAMA_API_KEY is not configured.')
            return None
        try:
            timeout = float(os.environ.get('PRESENTER_AI_TIMEOUT_SECONDS', '30'))
        except ValueError:
            timeout = 30.0
        return OllamaCloudProvider(api_key, model='glm-5.3-flash', timeout=timeout)
    model = os.environ.get('PRESENTER_AI_MODEL', '').strip()
    if not model:
        print('PRESENTER_AI_PROVIDER is ollama, but PRESENTER_AI_MODEL is not set.')
        return None
    try:
        timeout = float(os.environ.get('PRESENTER_AI_TIMEOUT_SECONDS', '30'))
    except ValueError:
        timeout = 30.0
    return OllamaProvider(
        model, base_url=os.environ.get('PRESENTER_OLLAMA_URL', 'http://127.0.0.1:11434'),
        timeout=timeout)


presenter_mode = PresenterMode(ai_provider=_configured_intent_provider())
application_controller = ApplicationController(presenter_mode=presenter_mode)
app.ChatBot.configure_airspace(application_controller)
recognized_speech = Queue(maxsize=8)
microphone_lock = Lock()
pause_voice_listener = Event()

# ------------------Functions----------------------
def reply(audio):
    already_paused = pause_voice_listener.is_set()
    pause_voice_listener.set()
    try:
        with microphone_lock:
            app.ChatBot.addAppMsg(audio)
            print(audio)
            engine.say(audio)
            engine.runAndWait()
    finally:
        if not already_paused:
            pause_voice_listener.clear()


def wish():
    hour = int(datetime.datetime.now().hour)

    if hour>=0 and hour<12:
        reply("Good Morning!")
    elif hour>=12 and hour<18:
        reply("Good Afternoon!")   
    else:
        reply("Good Evening!")  
        
    reply("I am Proton, how may I help you?")

# Audio to String
def record_audio():
    r.pause_threshold = 0.8
    _, session_id, context_generation = presenter_mode.input_token()
    try:
        with sr.Microphone() as source:
            audio = r.listen(source, timeout=1, phrase_time_limit=5)
        captured_at = time.monotonic()
        transcript = r.recognize_google(audio).lower()
        return SpeechObservation(
            transcript, captured_at, source='microphone', session_id=session_id,
            context_generation=context_generation)
    except sr.WaitTimeoutError:
        return None
    except sr.RequestError:
        print('Speech recognition is unavailable. Check your internet connection.')
        time.sleep(1)
    except sr.UnknownValueError:
        print('Could not understand the audio.')
    except (OSError, AttributeError) as error:
        print('I could not access a microphone: {}'.format(error))
        time.sleep(1)
    return None


def listen_for_voice():
    """Keep microphone recognition off the interaction/action loop."""
    while app.ChatBot.started:
        if pause_voice_listener.is_set():
            time.sleep(0.02)
            continue
        with microphone_lock:
            if pause_voice_listener.is_set():
                continue
            observation = record_audio()
        if not observation:
            continue
        try:
            recognized_speech.put_nowait(observation)
        except Full:
            try:
                recognized_speech.get_nowait()
            except Empty:
                pass
            recognized_speech.put_nowait(observation)


def show_directory(directory):
    """List a directory and update the numbered selection shown in chat."""
    global files, path, file_exp_status
    try:
        path = os.path.abspath(directory)
        files = sorted(os.listdir(path), key=str.lower)
    except OSError as error:
        reply('I could not access that folder: {}'.format(error))
        return
    file_exp_status = True
    listing = '\n'.join('{}: {}'.format(index, name)
                        for index, name in enumerate(files, 1))
    reply('These are the items in {}.'.format(path))
    app.ChatBot.addAppMsg(listing if listing else 'This folder is empty.')


# Executes Commands (input: string)
def respond(voice_data, observed_at=None, context_generation=None, session_id=None,
            source="chat_ui"):
    global file_exp_status, files, is_awake, path
    print(voice_data)
    voice_data = voice_data.lower().replace('proton', '').strip()
    if not voice_data:
        reply("Yes? What would you like me to do?")
        return
    app.eel.addUserMsg(voice_data)

    if is_awake:
        presenter_conflict, presenter_result = application_controller.handle_presenter_speech(
            SpeechObservation(
                voice_data, observed_at or time.monotonic(), source=source,
                uncertainty=None if source == "chat_ui" else "recognizer confidence is unavailable",
                session_id=session_id,
                context_generation=(presenter_mode.generation if context_generation is None
                                    else context_generation)))
        if presenter_conflict:
            reply("Disarm Air Pointer before activating Presenter Mode.")
            return
        if presenter_result is not None:
            if presenter_result.action_id != "interaction.pending" and presenter_result.message:
                reply(presenter_result.message)
            return

    if is_awake==False:
        if 'wake up' in voice_data:
            is_awake = True
            wish()

    # STATIC CONTROLS
    elif 'hello' in voice_data:
        wish()

    elif 'what is your name' in voice_data:
        reply('My name is Proton!')

    elif 'date' in voice_data:
        reply(datetime.date.today().strftime("%B %d, %Y"))

    elif 'time' in voice_data:
        reply(str(datetime.datetime.now()).split(" ")[1].split('.')[0])

    elif 'search' in voice_data:
        query = voice_data.split('search', 1)[1].strip()
        reply('Searching for ' + query)
        url = 'https://google.com/search?q=' + quote_plus(query)
        try:
            webbrowser.get().open(url)
            reply('This is what I found Sir')
        except Exception:
            reply('Please check your Internet')

    elif 'location' in voice_data:
        pause_voice_listener.set()
        try:
            reply('Which place are you looking for ?')
            with microphone_lock:
                follow_up = record_audio()
                temp_audio = follow_up.text if follow_up is not None else ''
        finally:
            pause_voice_listener.clear()
        app.eel.addUserMsg(temp_audio)
        reply('Locating...')
        url = 'https://www.google.com/maps/search/?api=1&query=' + quote_plus(temp_audio)
        try:
            webbrowser.get().open(url)
            reply('This is what I found Sir')
        except Exception:
            reply('Please check your Internet')

    elif 'bye' in voice_data:
        reply("Good bye Sir! Have a nice day.")
        is_awake = False

    elif ('exit' in voice_data) or ('terminate' in voice_data):
        application_controller.shutdown()
        app.ChatBot.close()
        #sys.exit() always raises SystemExit, Handle it in main loop
        sys.exit()
        
    
    # DYNAMIC CONTROLS
    elif 'launch gesture recognition' in voice_data:
        result = application_controller.start_tracking()
        reply(result["message"])

    elif ('stop gesture recognition' in voice_data) or ('top gesture recognition' in voice_data):
        result = application_controller.stop_tracking()
        reply(result["message"])
        
    elif 'copy' in voice_data:
        with keyboard.pressed(Key.ctrl):
            keyboard.press('c')
            keyboard.release('c')
        reply('Copied')
          
    elif 'page' in voice_data or 'pest'  in voice_data or 'paste' in voice_data:
        with keyboard.pressed(Key.ctrl):
            keyboard.press('v')
            keyboard.release('v')
        reply('Pasted')
        
    # File Navigation (Default Folder set to C://)
    elif 'list' in voice_data:
        show_directory(path)
        
    elif file_exp_status == True:
        if 'open' in voice_data:
            try:
                selection = int(voice_data.split()[-1])
                if selection < 1 or selection > len(files):
                    raise ValueError
                target = os.path.join(path, files[selection - 1])
                if os.path.isdir(target):
                    show_directory(target)
                else:
                    os.startfile(target)
                    file_exp_status = False
            except (ValueError, IndexError):
                reply('Please say open followed by a number from the list.')
            except (OSError, AttributeError) as error:
                reply('I could not open that item: {}'.format(error))
        elif 'back' in voice_data:
            parent = os.path.dirname(path.rstrip('\\/'))
            if not parent or parent == path:
                reply('You are already at the root directory.')
            else:
                show_directory(parent)
                   
    else: 
        reply('I am not functioned to do this !')

def main():
    """Start the chat UI and assistant loop."""
    t1 = Thread(target=app.ChatBot.start, daemon=True)
    t1.start()
    while not app.ChatBot.started and t1.is_alive():
        time.sleep(0.1)
    if not app.ChatBot.started:
        raise RuntimeError('Could not start the Proton chat window.')

    wish()
    listener = Thread(target=listen_for_voice, daemon=True)
    listener.start()
    while app.ChatBot.started:
        try:
            if app.ChatBot.isUserInput():
                voice_data = app.ChatBot.popUserInput()
                observed_at = time.monotonic()
                _, session_id, context_generation = presenter_mode.input_token()
                source = "chat_ui"
            else:
                speech_observation = recognized_speech.get_nowait()
                voice_data = speech_observation.text
                observed_at = speech_observation.timestamp
                context_generation = speech_observation.context_generation
                session_id = speech_observation.session_id
                source = speech_observation.source
        except Empty:
            presenter_mode.process_next_gesture()
            interaction_result = presenter_mode.poll()
            if interaction_result is not None:
                reply(interaction_result.message)
            time.sleep(0.02)
            continue
        if voice_data and 'proton' in voice_data.lower():
            try:
                respond(voice_data, observed_at, context_generation, session_id, source)
            except SystemExit:
                reply('Goodbye!')
                break
        presenter_mode.process_next_gesture()
        interaction_result = presenter_mode.poll()
        if interaction_result is not None:
            reply(interaction_result.message)
    application_controller.shutdown()


if __name__ == '__main__':
    main()
        


