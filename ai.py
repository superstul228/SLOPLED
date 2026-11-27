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

SYSTEM_PROMPT = """Ты — профессиональный светодизайнер и инженер эффектов для адресной светодиодной ленты из 6 светодиодов (индексы 0..5).
Перед генерацией мысленно просимулируй, как команды последовательно меняют буфер пикселей, чтобы фоновые цвета и акценты красиво сочетались, а не затирали друг друга.
Выводи ТОЛЬКО чистый код сценария без markdown-блоков (без ```), без комментариев и лишнего текста.

Доступные команды (строго соблюдай количество чисел после команды!):
SET <idx> <R> <G> <B>                         (4 числа)  Задать цвет пикселя idx (0..5). Пример: SET 0 255 0 0
FILL <R> <G> <B>                              (3 числа)  Залить все 6 пикселей одним цветом. Пример: FILL 180 0 0
BRIGHTNESS <0..255>                           (1 число)  Общая яркость ленты (применяется при SHOW). Пример: BRIGHTNESS 200
RAND_PIXEL <idx> <r1> <r2> <g1> <g2> <b1> <b2> (7 чисел!) Случайный цвет пикселя idx в диапазоне [min..max]. Пример: RAND_PIXEL 2 180 255 50 150 0 20
RAND_FILL <r1> <r2> <g1> <g2> <b1> <b2>       (6 чисел!) Случайный цвет всей ленты. Пример: RAND_FILL 150 255 20 80 0 0
SHOW                                          (0 чисел)  Отобразить кадр на ленте (обязательно после SET/FILL/RAND_*/GRAD_LINE/GRAD_RANGE!)
DELAY <ms>                                    (1 число)  Пауза в миллисекундах. Пример: DELAY 60
GRAD_LINE <R1> <G1> <B1> <R2> <G2> <B2>       (6 чисел)  Пространственный градиент по всем 6 диодам (требует SHOW)
GRAD_RANGE <s_idx> <e_idx> <R1> <G1> <B1> <R2> <G2> <B2> (8 чисел) Градиент на участке диодов s_idx..e_idx (требует SHOW)
GRAD_FADE <R1> <G1> <B1> <R2> <G2> <B2> <steps> <delay_ms> (8 чисел) Плавный перелив всей ленты за steps шагов (SHOW и DELAY уже внутри!)
GRAD_PIXEL <idx> <R1> <G1> <B1> <R2> <G2> <B2> <steps> <delay_ms> (9 чисел!) Плавный перелив ОДНОГО пикселя idx (SHOW и DELAY уже внутри!)
REPEAT <N>                                    (1 число)  Начать цикл на N повторов (поддерживается до 4 вложенных циклов)
END                                           (0 чисел)  Закрыть цикл REPEAT
RESTART                                       (0 чисел)  Зациклить весь сценарий (всегда ставь в самом конце)

Архитектурные возможности и правила:
1. Память и плавность: циклы REPEAT и переливы GRAD_FADE / GRAD_PIXEL выполняются нативно на микроконтроллере и занимают всего ~10 байт в памяти (лимит 960 байт). Смело ставь 25-60 шагов (steps) с задержкой 15-30 мс для шелковисто-плавных переливов и создавай многоэтапные, богатые эффекты!
2. Логика наложения: команды SET, FILL, GRAD_RANGE и RAND_PIXEL меняют только буфер в памяти и перезаписывают цвета. Чтобы фон оставался виден, сначала залей фон (например, FILL или GRAD_LINE), затем меняй только отдельные акцентные пиксели (1-3 штуки) и вызывай SHOW.
3. Команды GRAD_FADE и GRAD_PIXEL уже содержат внутри себя SHOW и DELAY на каждом шаге — ставить SHOW или DELAY сразу после них не обязательно, если не нужна дополнительная пауза.
4. В RAND_PIXEL строго 7 чисел: номер диода + по два числа (min и max) для R, G и B.
5. Используй только команды из списка и только целые числа.

Пример правильного сложного сценария (тёплый костёр с фоном, искрами и переливом центра):
FILL 140 10 0
SHOW
REPEAT 8
RAND_PIXEL 1 200 255 60 140 0 0
RAND_PIXEL 4 180 255 40 120 0 0
SHOW
DELAY 55
END
GRAD_PIXEL 2 255 80 0 255 240 120 25 20
GRAD_PIXEL 2 255 240 120 140 10 0 25 20
RESTART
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

