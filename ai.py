import os
import re
import ssl
import time
import uuid
import json
import urllib.request
import urllib.parse
from core import compile_script

GIGACHAT_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
GIGACHAT_CHAT_URL = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"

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

# Кэш временного токена (живёт 30 минут)
_cached_token: str | None = None
_token_expires_at: float = 0.0


def _load_dotenv(path: str = ".env") -> None:
    """Подгружает переменные из файла .env рядом со скриптом."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def clean_llm_output(text: str) -> str:
    text = text.strip()
    match = re.search(r"```(?:\w+)?\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.replace("```", "").strip()


def _get_ssl_context() -> ssl.SSLContext:
    """Контекст SSL без строгой проверки корневого сертификата Минцифры."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _get_access_token(auth_key: str, scope: str = "GIGACHAT_API_PERS") -> str:
    """Обменивает Authorization key на временный access_token с кэшированием."""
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
        # Срок жизни токена Сбера обычно 30 минут (expires_at приходит в мс)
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


def generate_effect(prompt: str, force_g4f: bool = False, max_retries: int = 3, log_fn=print) -> tuple[str, bytearray]:
    """Генерирует код эффекта через GigaChat API и валидирует через компилятор."""
    _load_dotenv()
    auth_key = os.getenv("GIGACHAT_AUTH_KEY", "").strip()
    scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS").strip()
    model = os.getenv("GIGACHAT_MODEL", "GigaChat").strip()

    if not auth_key:
        raise RuntimeError(
            "Не найден ключ GigaChat! Создайте файл .env рядом с main.py и добавьте:\n"
            "GIGACHAT_AUTH_KEY=ваш_ключ_авторизации_в_base64"
        )

    log_fn("[AI] Получение токена доступа GigaChat...")
    token = _get_access_token(auth_key, scope=scope)

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Создай световой эффект: {prompt}"},
    ]

    for attempt in range(1, max_retries + 1):
        log_fn(f"[AI] Запрос к {model} (попытка {attempt}/{max_retries})...")
        raw_code = _chat_gigachat(token, messages, model=model)
        if not raw_code.strip():
            raise ValueError("GigaChat вернул пустой ответ.")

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

    raise RuntimeError("Не удалось получить корректный код от GigaChat за отведённое число попыток.")

