import os
import re
import ssl
import time
import uuid
import json
import urllib.request
import urllib.parse
from core import compile_script, load_dotenv

GIGACHAT_OAUTH_URL = "https://" "ngw.devices.sberbank.ru:9443/api/v2/oauth"
GIGACHAT_CHAT_URL = "https://" "gigachat.devices.sberbank.ru/api/v1/chat/completions"

SYSTEM_PROMPT = """Ты — инженер световых эффектов для адресной ленты из 6 светодиодов (индексы 0..5).
Перед написанием кода мысленно просимулируй, как команды последовательно меняют цвета пикселей в буфере, чтобы нужные цвета не затирали друг друга!
Выводи ТОЛЬКО чистый код сценария без markdown-блоков (без ```), без пояснений и лишнего текста.

Доступные команды (строго соблюдай количество аргументов!):
SET <idx> <R> <G> <B>                         (4 числа)  Пример: SET 0 255 0 0
FILL <R> <G> <B>                              (3 числа)  Пример: FILL 180 0 0
BRIGHTNESS <0..255>                           (1 число)  Пример: BRIGHTNESS 200
RAND_PIXEL <idx> <r1> <r2> <g1> <g2> <b1> <b2> (7 чисел!) Пример: RAND_PIXEL 2 180 255 50 150 0 20
RAND_FILL <r1> <r2> <g1> <g2> <b1> <b2>       (6 чисел!) Пример: RAND_FILL 150 255 20 80 0 0
SHOW                                          (0 чисел)  Отобразить кадр (нужно после SET/FILL/RAND_*/GRAD_LINE/GRAD_RANGE!)
DELAY <ms>                                    (1 число)  Пример: DELAY 80
GRAD_LINE <R1> <G1> <B1> <R2> <G2> <B2>       (6 чисел)  Градиент по всем 6 диодам (требует SHOW)
GRAD_RANGE <s_idx> <e_idx> <R1> <G1> <B1> <R2> <G2> <B2> (8 чисел) Градиент на участке диодов (требует SHOW)
GRAD_FADE <R1> <G1> <B1> <R2> <G2> <B2> <steps> <delay_ms> (8 чисел) Плавный перелив всей ленты (SHOW и DELAY уже внутри!)
GRAD_PIXEL <idx> <R1> <G1> <B1> <R2> <G2> <B2> <steps> <delay_ms> (9 чисел!) Плавный перелив ОДНОГО пикселя (SHOW и DELAY уже внутри!)
REPEAT <N>                                    (1 число)  Повторить блок N раз
END                                           (0 чисел)  Закрыть REPEAT
RESTART                                       (0 чисел)  Всегда ставь в самом конце

Критически важные правила:
1. Буфер ленты сохраняет состояние: каждая следующая команда SET, FILL или RAND_PIXEL перезаписывает цвет пикселя.
2. Не перезаписывай сразу все 6 пикселей после FILL до вызова SHOW — иначе фон сотрётся.
3. Без команды SHOW изменения на ленте не отобразятся.
4. В RAND_PIXEL обязательно 7 чисел: индекс пикселя + по два числа (min и max) для R, G и B.
5. Итоговый размер программы не должен превышать 960 байт (используй 6-10 шагов в GRAD_FADE/GRAD_PIXEL).
"""

_cached_token: str | None = None
_token_expires_at: float = 0.0


def clean_llm_output(text: str) -> str:
    text = text.strip()
    match = re.search(r"```(?:\w+)?\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.replace("```", "").strip()


def find_local_qwen(base_url: str) -> str | None:
    """Проверяет сервер Ollama (локальный или по Hamachi) и ищет модель Qwen."""
    try:
        req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name", "") for m in data.get("models", [])]
            for preferred in ("qwen2.5-coder", "qwen2.5", "qwen"):
                for name in models:
                    if preferred in name.lower():
                        return name
            return next(iter(models), None)
    except Exception:
        return None


def _chat_ollama(base_url: str, model: str, messages: list[dict[str, str]]) -> str:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0.3},
    }
    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data["message"]["content"]


def _get_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _get_access_token(auth_key: str, scope: str = "GIGACHAT_API_PERS") -> str:
    global _cached_token, _token_expires_at

    if _cached_token and time.time() < _token_expires_at - 60:
        return _cached_token

    body = urllib.parse.urlencode({"scope": scope}).encode("utf-8")
    req = urllib.request.Request(
        GIGACHAT_OAUTH_URL,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "RqUID": str(uuid.uuid4()),
            "Authorization": f"Basic {auth_key}",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, context=_get_ssl_context(), timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        _cached_token = data["access_token"]
        expires_ms = data.get("expires_at")
        if expires_ms:
            _token_expires_at = float(expires_ms) / 1000.0
        else:
            _token_expires_at = time.time() + 1700
        return _cached_token


def _chat_gigachat(access_token: str, messages: list[dict[str, str]], model: str = "GigaChat") -> str:
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.3,
    }
    req = urllib.request.Request(
        GIGACHAT_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, context=_get_ssl_context(), timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        first_choice = next(iter(choices), {})
        return first_choice.get("message", {}).get("content", "")


def generate_effect(prompt: str, max_retries: int = 3, log_fn=print) -> tuple[str, bytearray]:
    """Сначала ищет локальный/сетевой Qwen в Ollama, при недоступности переключается на GigaChat."""
    load_dotenv()

    ollama_url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    local_model = find_local_qwen(ollama_url)

    auth_key = os.getenv("GIGACHAT_AUTH_KEY", "").strip()
    scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS").strip()
    giga_model = os.getenv("GIGACHAT_MODEL", "GigaChat").strip()
    giga_token: str | None = None

    if local_model:
        log_fn(f"[AI] Используется Ollama ({ollama_url}): {local_model}")
    else:
        if not auth_key:
            raise RuntimeError(
                "Локальный Qwen недоступен и не задан GIGACHAT_AUTH_KEY в .env!"
            )
        log_fn("[AI] Локальный Qwen не найден, переключение на GigaChat...")
        giga_token = _get_access_token(auth_key, scope=scope)

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Создай световой эффект: {prompt}"},
    ]

    for attempt in range(1, max_retries + 1):
        try:
            if local_model:
                log_fn(f"[AI] Запрос к {local_model} (попытка {attempt}/{max_retries})...")
                raw_code = _chat_ollama(ollama_url, local_model, messages)
            else:
                log_fn(f"[AI] Запрос к {giga_model} (попытка {attempt}/{max_retries})...")
                raw_code = _chat_gigachat(giga_token, messages, model=giga_model)
        except Exception as e:
            if local_model and auth_key:
                log_fn(f"[AI] Ошибка Ollama ({e}), переключение на GigaChat...")
                local_model = None
                giga_token = _get_access_token(auth_key, scope=scope)
                continue
            raise

        if not raw_code.strip():
            raise ValueError("Модель вернула пустой ответ.")

        code = clean_llm_output(raw_code)

        try:
            bytecode = compile_script(code)
            return code, bytecode
        except Exception as e:
            log_fn(f"[Компилятор] Ошибка: {e}. Запрос на исправление...")
            messages.append({"role": "assistant", "content": code})
            messages.append({
                "role": "user",
                "content": (
                    f"Ошибка компиляции: {e}. "
                    "Уменьши количество шагов в GRAD_PIXEL/GRAD_FADE до 6-8 и проверь число аргументов. "
                    "Выведи ТОЛЬКО исправленный код без пояснений."
                ),
            })

    raise RuntimeError("Не удалось получить корректный код за отведённое число попыток.")

