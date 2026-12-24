from jarvis.audio.capture import (
    calibrate_microphone,
    capture_conversational_utterance,
    reset_calibration,
    warmup_whisper,
)
from jarvis.audio.mic import list_input_devices, resolve_input_device_index


def main() -> None:
    print("=== Jarvis STT diagnostic ===")
    devices = list_input_devices()
    default_index = resolve_input_device_index(None)
    print("Input devices:")
    for item in devices:
        mark = " (default)" if item["index"] == default_index else ""
        print(f"  [{item['index']}] {item['name']}{mark}")
    reset_calibration()
    threshold = calibrate_microphone(default_index)
    print(f"Calibrated RMS threshold: {threshold}")
    print("Loading Whisper (first run may download model)...")
    warmup_whisper()
    print("Speak now (5-10 sec). Pause 2 sec at the end.")
    text = capture_conversational_utterance()
    print(f"Recognized: {text!r}")


if __name__ == "__main__":
    main()