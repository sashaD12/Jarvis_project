"""Check the selected provider and manage only Ollama processes owned by Jarvis."""
import logging
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

import requests

from jarvis import net
from jarvis.agent.chat import _llm_config, groq_config, groq_error


@contextmanager
def model_service() -> Iterator[None]:
    config = _llm_config()
    if config["provider"] == "ollama":
        with local_model():
            yield
        return
    if config["provider"] != "groq":
        raise RuntimeError("LLM_PROVIDER должен быть groq или ollama")
    cloud = groq_config(config["model"])
    try:
        response = net.get(
            f"{cloud['base_url']}/models",
            headers={"Authorization": f"Bearer {cloud['api_key']}"},
            timeout=(5, 15), allow_redirects=False,
        )
        response.raise_for_status()
        available = {entry["id"] for entry in response.json()["data"]}
    except (requests.RequestException, KeyError, TypeError, ValueError) as error:
        raise RuntimeError(groq_error(error)) from None
    if config["model"] not in available:
        raise RuntimeError("Модель недоступна в Groq. Проверьте GROQ_MODEL в .env")
    logging.info("Groq готов, текст и история отправляются в %s", config["model"])
    yield


def _models(url: str) -> set[str] | None:
    try:
        response = requests.get(f"{url}/api/tags", timeout=(3, 30), allow_redirects=False)
        response.raise_for_status()
        return {item["name"] for item in response.json()["models"]}
    except requests.ConnectionError as error:
        # Only spawn on a refused connection, not if a running service closed the request.
        # Windows needs about 2 s to report a refused loopback connection.
        try:
            with socket.create_connection(("127.0.0.1", urlsplit(url).port), timeout=5):
                pass
        except ConnectionRefusedError:
            return None
        raise RuntimeError("Порт 11434 занят, но Ollama не ответила") from error
    except (requests.RequestException, KeyError, TypeError, ValueError) as error:
        raise RuntimeError("Ollama принимает подключения, но не возвращает список моделей") from error


@contextmanager
def local_model() -> Iterator[None]:
    config = _llm_config()
    url = config["base_url"]
    if url not in {"http://127.0.0.1:11434", "http://localhost:11434"}:
        raise RuntimeError("Для гарнитуры задайте LLM_BASE_URL=http://127.0.0.1:11434")
    process = None
    try:
        models = _models(url)
        if models is None:
            executable = shutil.which("ollama")
            if not executable:
                raise RuntimeError("Установите Ollama или запустите ollama serve")
            logging.info("Запускаю локальную Ollama")
            env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"}
            env.pop("GROQ_API_KEY", None)
            env.pop("OPENAI_API_KEY", None)
            process = subprocess.Popen(
                [executable, "serve"],
                env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            deadline = time.monotonic() + 30
            while models is None and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.5)
                try:
                    models = _models(url)
                except RuntimeError:
                    continue  # The port can open between the request and the probe.
        if models is None:
            raise RuntimeError("Ollama не отвечает. Проверьте ollama serve")
        name = config["model"]
        if name not in models and f"{name}:latest" not in models:
            raise RuntimeError(f"В Ollama нет модели {name}. Проверьте LLM_MODEL и ollama list")
        logging.info("Ollama готова, модель %s", name)
        yield
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
