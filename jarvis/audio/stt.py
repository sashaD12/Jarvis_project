from jarvis.audio.capture import StopCheckFn, capture_conversational_utterance


def listen_once(should_stop: StopCheckFn | None = None) -> str:
    return capture_conversational_utterance(should_stop=should_stop)