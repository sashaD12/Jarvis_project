import subprocess
import urllib.parse
import webbrowser
from collections.abc import Callable
from datetime import datetime
from typing import Any

import requests

from jarvis import net
from jarvis.config.loader import load_settings
from jarvis.host.programs import launch_program

ConfirmFn = Callable[[str, str], bool]


class ActionResult:
    def __init__(self, message: str, ok: bool = True) -> None:
        self.message = message
        self.ok = ok


def action_open_url(params: dict[str, Any], context: dict[str, Any]) -> ActionResult:
    url = params.get("url")
    if not url:
        return ActionResult("URL не вказано", ok=False)
    webbrowser.open(str(url))
    return ActionResult(f"Відкрито: {url}")


def action_youtube_search(params: dict[str, Any], context: dict[str, Any]) -> ActionResult:
    song = context.get("song")
    if song:
        query = urllib.parse.quote_plus(str(song))
        url = f"https://www.youtube.com/results?search_query={query}"
        webbrowser.open(url)
        return ActionResult(f"Шукаю на YouTube: {song}")
    fallback = params.get("fallback_url", "https://www.youtube.com")
    webbrowser.open(str(fallback))
    return ActionResult("Відкрито YouTube")


def action_show_time(params: dict[str, Any], context: dict[str, Any]) -> ActionResult:
    now = datetime.now().strftime("%H:%M:%S")
    return ActionResult(f"Поточний час: {now}")


def action_weather(params: dict[str, Any], context: dict[str, Any]) -> ActionResult:
    settings = context.get("settings")
    if not isinstance(settings, dict):
        settings = load_settings()
    weather_cfg = settings.get("weather", {"lat": 50.45, "lon": 30.52})
    if not isinstance(weather_cfg, dict):
        weather_cfg = {"lat": 50.45, "lon": 30.52}
    lat = weather_cfg.get("lat", 50.45)
    lon = weather_cfg.get("lon", 30.52)
    city = str(settings.get("default_city", "Kyiv"))
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m"
        "&timezone=auto"
    )
    try:
        resp = net.get(url, timeout=8)
        resp.raise_for_status()
        data = resp.json()
        current = data.get("current", {})
        temp = current.get("temperature_2m")
        humidity = current.get("relative_humidity_2m")
        wind = current.get("wind_speed_10m")
        msg = f"Погода ({city}): {temp}°C, вологість {humidity}%, вітер {wind} км/г"
        return ActionResult(msg)
    except (OSError, requests.RequestException, ValueError, KeyError) as error:
        return ActionResult(f"Не вдалося отримати погоду: {error}", ok=False)


ACTIONS: dict[str, Callable[[dict[str, Any], dict[str, Any]], ActionResult]] = {
    "open_url": action_open_url,
    "youtube_search": action_youtube_search,
    "show_time": action_show_time,
    "weather": action_weather,
}


def run_action(action_name: str, params: dict[str, Any], context: dict[str, Any]) -> ActionResult:
    handler = ACTIONS.get(action_name)
    if handler is None:
        return ActionResult(f"Невідома дія: {action_name}", ok=False)
    return handler(params, context)