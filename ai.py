import re
import json
import urllib.request
from core import compile_script

OLLAMA_URL = "http://localhost:11434"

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

Критически важные правила логики и наложения:
1. Буфер ленты сохраняет состояние: каждая следующая команда SET, FILL или RAND_PIXEL перезаписывает цвет пикселя в буфере.
2. Если сделать FILL 255 0 0, а сразу после этого сделать RAND_PIXEL для всех пикселей 0..5 до вызова SHOW — красный фон полностью сотрётся и никогда не отобразится! Чтобы фон был виден, либо применяй RAND_PIXEL/GRAD_PIXEL только к отдельным пикселям (например, 1..2 штукам), либо вызывай SHOW и DELAY после фона.
3. Команды SET, FILL, RAND_PIXEL, GRAD_LINE, GRAD_RANGE меняют только память — без команды SHOW светодиоды не изменятся.
4. В RAND_PIXEL обязательно 7 чисел: номер диода + по два числа (min и max) для R, G и B (например, для жёлтого R: 200..255, G: 120..220, B: 0..10).
5. Итоговый размер программы не должен превышать 960 байт (используй 6-10 шагов в GRAD_FADE/GRAD_PIXEL).
"""


def clean_llm_output(text: str) -> str:
    text = text.strip()
    match = re.search(r"```(?:\w+)?\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.replace("```", "").strip()


def find_local_qwen() -> str | None:
    """Проверяет локальную Ollama на наличие моделей Qwen."""
    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name", "") for m in data.get("models", [])]
            for preferred in ("qwen2.5-coder", "qwen2.5", "qwen"):
                for name in models:
                    if preferred in name.lower():
                        return name
    except Exception:
        pass
    return None


def _chat_ollama(model: str, messages: list[dict[str, str]]) -> str:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0.3}
    }
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data["message"]["content"]


def _get_g4f_client():
    from g4f.client import Client
    from g4f.Provider import RetryProvider
    import g4f.Provider as Providers

    candidate_names = ["PollinationsAI", "DDG", "Blackbox", "Chatai", "Free2GPT", "Liaobots"]
    available = [getattr(Providers, name) for name in candidate_names if hasattr(Providers, name)]
    if not available:
        raise RuntimeError("Бесплатные провайдеры g4f не найдены.")
    return Client(provider=RetryProvider(available, shuffle=False))


def generate_effect(prompt: str, force_g4f: bool = False, max_retries: int = 3, log_fn=print) -> tuple[str, bytearray]:
    """Генерирует код эффекта по промпту и валидирует его через компилятор."""
    local_model = None if force_g4f else find_local_qwen()
    g4f_client = None

    if local_model:
        log_fn(f"[AI] Используется локальный Ollama: {local_model}")
    else:
        log_fn("[AI] Локальный Qwen недоступен, переключение на бесплатный g4f...")
        g4f_client = _get_g4f_client()

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Создай световой эффект: {prompt}"}
    ]

    for attempt in range(1, max_retries + 1):
        log_fn(f"[AI] Генерация (попытка {attempt}/{max_retries})...")
        try:
            if local_model:
                raw_code = _chat_ollama(local_model, messages)
            else:
                response = g4f_client.chat.completions.create(
                    model="",
                    messages=messages,
                    web_search=False
                )
                raw_code = response.choices.message.content
        except Exception as e:
            if local_model:
                log_fn(f"[AI] Ошибка Ollama ({e}), переход на бесплатный g4f...")
                local_model = None
                g4f_client = _get_g4f_client()
                continue
            raise

        code = clean_llm_output(raw_code)
        try:
            bytecode = compile_script(code)
            return code, bytecode
        except Exception as e:
            log_fn(f"[Компилятор] Ошибка: {e}. Запрос на исправление...")
            messages.append({"role": "assistant", "content": code})
            messages.append({
                "role": "user",
                "content": f"Код вызвал ошибку компилятора: {e}. Исправь код и выведи ТОЛЬКО исправленные команды."
            })

    raise RuntimeError("Не удалось сгенерировать валидный код за отведённое число попыток.")

