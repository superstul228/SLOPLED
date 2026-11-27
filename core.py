import os
import time
import struct
from operator import itemgetter

NUM_PIXELS = 6
MAX_PROG_SIZE = 960

first = itemgetter(0)
second = itemgetter(1)


def load_dotenv(path: str = ".env") -> None:
    """Подгружает переменные из файла .env в os.environ."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


def expand_loops(lines: list[str]) -> list[tuple[int, list[str]]]:
    """Разворачивает блоки REPEAT N ... END в плоский список команд."""
    stack: list[tuple[int, list[tuple[int, list[str]]]]] = [(1, [])]
    for line_num, raw_line in enumerate(lines, 1):
        before_comment, _, _ = raw_line.partition('#')
        line = before_comment.strip()
        if not line:
            continue

        parts = line.split()
        cmd = first(parts).upper()

        if cmd == 'REPEAT':
            if len(parts) != 2:
                raise SyntaxError(f"Строка {line_num}: ожидается REPEAT <число>")
            count = int(second(parts))
            stack.append((count, []))
        elif cmd == 'END':
            if len(stack) == 1:
                raise SyntaxError(f"Строка {line_num}: лишний END без REPEAT")
            count, block = stack.pop()
            parent_block = second(stack[-1])
            parent_block.extend(block * count)
        else:
            current_block = second(stack[-1])
            current_block.append((line_num, parts))

    if len(stack) > 1:
        raise SyntaxError("Незакрытый блок REPEAT (отсутствует END)")
    return second(first(stack))


def parse_reg(token: str) -> int:
    if token.startswith('%') or token.upper().startswith('V'):
        val = int(token[1:])
        if 0 <= val <= 3:
            return val
    raise ValueError(f"Ожидался регистр %0..%3 (или V0..V3), получено '{token}'")


def compile_script(text: str) -> bytearray:
    """Компилирует читаемый текст сценария в байткод для ВМ Arduino."""
    expanded = expand_loops(text.splitlines())
    bytecode = bytearray()

    for line_num, parts in expanded:
        cmd = first(parts).upper()
        args = parts[1:]
        try:
            if cmd == 'SET':
                if len(args) != 4:
                    raise ValueError("SET требует 4 аргумента: idx r g b")
                idx, r, g, b = map(int, args)
                bytecode += bytes([0x01, idx & 0xFF, r & 0xFF, g & 0xFF, b & 0xFF])

            elif cmd == 'FILL':
                if len(args) != 3:
                    raise ValueError("FILL требует 3 аргумента: r g b")
                r, g, b = map(int, args)
                bytecode += bytes([0x02, r & 0xFF, g & 0xFF, b & 0xFF])

            elif cmd == 'SHOW':
                bytecode += bytes([0x03])

            elif cmd == 'DELAY':
                if len(args) != 1:
                    raise ValueError("DELAY требует 1 аргумент: мс")
                ms = int(first(args))
                bytecode += bytes([0x04]) + struct.pack('>H', ms & 0xFFFF)

            elif cmd == 'SET_REG':
                if len(args) != 4:
                    raise ValueError("SET_REG требует 4 аргумента: %reg r g b")
                reg = parse_reg(first(args))
                r, g, b = map(int, args[1:])
                bytecode += bytes([0x05, reg, r & 0xFF, g & 0xFF, b & 0xFF])

            elif cmd == 'BAR':
                if len(args) != 4:
                    raise ValueError("BAR требует 4 аргумента: %reg r g b")
                reg = parse_reg(first(args))
                r, g, b = map(int, args[1:])
                bytecode += bytes([0x06, reg, r & 0xFF, g & 0xFF, b & 0xFF])

            elif cmd == 'BRIGHTNESS':
                if len(args) != 1:
                    raise ValueError("BRIGHTNESS требует 1 аргумент: 0..255")
                val = int(first(args))
                bytecode += bytes([0x07, val & 0xFF])

            elif cmd == 'RAND_PIXEL':
                if len(args) != 7:
                    raise ValueError("RAND_PIXEL требует 7 аргументов: idx r_min r_max g_min g_max b_min b_max")
                vals = [int(x) & 0xFF for x in args]
                bytecode += bytes([0x08] + vals)

            elif cmd == 'RAND_FILL':
                if len(args) != 6:
                    raise ValueError("RAND_FILL требует 6 аргументов: r_min r_max g_min g_max b_min b_max")
                vals = [int(x) & 0xFF for x in args]
                bytecode += bytes([0x09] + vals)

            elif cmd == 'GRAD_LINE':
                if len(args) != 6:
                    raise ValueError("GRAD_LINE требует 6 аргументов: r1 g1 b1 r2 g2 b2")
                r1, g1, b1, r2, g2, b2 = map(int, args)
                for i in range(NUM_PIXELS):
                    t = i / max(1, NUM_PIXELS - 1)
                    bytecode += bytes([0x01, i, lerp(r1, r2, t), lerp(g1, g2, t), lerp(b1, b2, t)])

            elif cmd == 'GRAD_RANGE':
                if len(args) != 8:
                    raise ValueError("GRAD_RANGE требует 8 аргументов: start_idx end_idx r1 g1 b1 r2 g2 b2")
                start_idx, end_idx, r1, g1, b1, r2, g2, b2 = map(int, args)
                step = 1 if end_idx >= start_idx else -1
                indices = list(range(start_idx, end_idx + step, step))
                span = max(1, len(indices) - 1)
                for pos, idx in enumerate(indices):
                    t = pos / span
                    bytecode += bytes([0x01, idx & 0xFF, lerp(r1, r2, t), lerp(g1, g2, t), lerp(b1, b2, t)])

            elif cmd == 'GRAD_FADE':
                if len(args) != 8:
                    raise ValueError("GRAD_FADE требует 8 аргументов: r1 g1 b1 r2 g2 b2 steps delay_ms")
                r1, g1, b1, r2, g2, b2, steps, delay_ms = map(int, args)
                for s in range(steps):
                    t = s / max(1, steps - 1)
                    bytecode += bytes([0x02, lerp(r1, r2, t), lerp(g1, g2, t), lerp(b1, b2, t)])
                    bytecode += bytes([0x03])
                    bytecode += bytes([0x04]) + struct.pack('>H', delay_ms & 0xFFFF)

            elif cmd == 'GRAD_PIXEL':
                if len(args) != 9:
                    raise ValueError("GRAD_PIXEL требует 9 аргументов: idx r1 g1 b1 r2 g2 b2 steps delay_ms")
                idx, r1, g1, b1, r2, g2, b2, steps, delay_ms = map(int, args)
                for s in range(steps):
                    t = s / max(1, steps - 1)
                    bytecode += bytes([0x01, idx & 0xFF, lerp(r1, r2, t), lerp(g1, g2, t), lerp(b1, b2, t)])
                    bytecode += bytes([0x03])
                    bytecode += bytes([0x04]) + struct.pack('>H', delay_ms & 0xFFFF)

            elif cmd == 'RESTART':
                bytecode += bytes([0xFF])

            else:
                raise ValueError(f"Неизвестная команда '{cmd}'")
        except Exception as e:
            raise SyntaxError(f"Строка {line_num} ({' '.join(parts)}): {e}")

    if not bytecode or bytecode[-1] != 0xFF:
        bytecode += bytes([0xFF])

    if len(bytecode) > MAX_PROG_SIZE:
        raise OverflowError(f"Размер программы ({len(bytecode)} байт) превышает лимит {MAX_PROG_SIZE} байт!")

    return bytecode


def bytecode_to_hex(bytecode: bytes | bytearray) -> str:
    return " ".join(f"{b:02X}" for b in bytecode)


def _wait_arduino_ready(ser, log_fn=print) -> bool:
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if ser.in_waiting:
            line = ser.readline().decode('ascii', errors='ignore').strip()
            if line:
                log_fn(f"[Arduino] {line}")
            if "RESTORED" in line or "READY" in line:
                return True
    return False


def upload_bytecode(port: str, baud: int, bytecode: bytes | bytearray, log_fn=print) -> bool:
    """Загружает скомпилированный байткод в Arduino с сохранением в EEPROM."""
    import serial
    hex_str = bytecode_to_hex(bytecode)

    with serial.Serial(port, baud, timeout=1) as ser:
        log_fn(f"Подключение к {port}... Ожидание старта Arduino...")
        if not _wait_arduino_ready(ser, log_fn):
            log_fn("Предупреждение: сигнал READY не получен, отправка принудительно...")

        payload = (hex_str + '\n').encode('ascii')
        for i in range(0, len(payload), 32):
            ser.write(payload[i:i + 32])
            ser.flush()
            time.sleep(0.015)

        deadline = time.time() + 4.0
        while time.time() < deadline:
            if ser.in_waiting:
                resp = ser.readline().decode('ascii', errors='ignore').strip()
                if resp:
                    log_fn(f"[Arduino] {resp}")
                if "SAVED TO EEPROM" in resp:
                    return True
    return False


def send_var(port: str, baud: int, reg_idx: int, value: int, log_fn=print) -> bool:
    """Записывает число (0..255) в виртуальный регистр V0..V3 на лету."""
    import serial
    if not (0 <= reg_idx <= 3):
        raise ValueError("Индекс регистра должен быть от 0 до 3")

    cmd = f"V{reg_idx}={int(value) & 0xFF}\n".encode('ascii')
    with serial.Serial(port, baud, timeout=1) as ser:
        _wait_arduino_ready(ser, log_fn)
        ser.write(cmd)
        ser.flush()
        resp = ser.readline().decode('ascii', errors='ignore').strip()
        if resp:
            log_fn(f"[Arduino] {resp}")
            return True
    return False

