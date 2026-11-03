import eel
import os
from queue import Queue
from application_controller import ApplicationController

class ChatBot:

    started = False
    userinputQueue = Queue()
    airspace_controller = None

    def isUserInput():
        return not ChatBot.userinputQueue.empty()

    def popUserInput():
        return ChatBot.userinputQueue.get()

    def close_callback(route, websockets):
        ChatBot.started = False
        if ChatBot.airspace_controller is not None:
            ChatBot.airspace_controller.shutdown()

    @eel.expose
    def getUserInput(msg):
        ChatBot.userinputQueue.put(msg)
        print(msg)
    
    def close():
        ChatBot.started = False
        if ChatBot.airspace_controller is not None:
            ChatBot.airspace_controller.shutdown()

    def configure_airspace(controller):
        ChatBot.airspace_controller = controller

    @eel.expose
    def airspace_command(command, payload=None):
        if ChatBot.airspace_controller is None:
            return {"ok": False, "code": "not_initialized",
                    "message": "Airspace controller is not initialized."}
        if command == "shutdown":
            ChatBot.close()
            return {"ok": True, "code": "shutdown", "message": "Airspace is shutting down."}
        return ChatBot.airspace_controller.command(command, payload)

    @eel.expose
    def airspace_get_snapshot():
        if ChatBot.airspace_controller is None:
            return {"schema_version": 1, "state": "initializing",
                    "error": "Airspace controller is not initialized."}
        return ChatBot.airspace_controller.snapshot()

    @staticmethod
    def dispatch_airspace_events(limit=32):
        if ChatBot.airspace_controller is None:
            return 0
        events = ChatBot.airspace_controller.drain_events(limit)
        for event in events:
            try:
                # Fire-and-forget: do not synchronously wait for browser work.
                eel.airspace_on_event(event)
            except Exception:
                # The page may not have finished loading; it can request a fresh snapshot.
                pass
        return len(events)
    
    def addUserMsg(msg):
        eel.addUserMsg(msg)
    
    def addAppMsg(msg):
        eel.addAppMsg(msg)

    def start():
        path = os.path.dirname(os.path.abspath(__file__))
        eel.init(os.path.join(path, 'web'), allowed_extensions=['.js', '.html'])
        try:
            eel.start('index.html', mode='chrome',
                                    host='localhost',
                                    port=27005,
                                    block=False,
                                    size=(470, 780),
                                    position=(10,100),
                                    disable_cache=True,
                                    close_callback=ChatBot.close_callback)
            ChatBot.started = True
            while ChatBot.started:
                ChatBot.dispatch_airspace_events()
                eel.sleep(0.1)
        except (OSError, RuntimeError) as error:
            ChatBot.started = False
            print('Could not start Proton chat window: {}'.format(error))
