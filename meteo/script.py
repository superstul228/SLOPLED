import time
import serial

UNO_PORT = "/dev/ttyACM0"   # Порт Arduino Uno с DHT11
NANO_PORT = "/dev/ttyUSB0"  # Порт Arduino Nano со светодиодной лестницей
BAUD = 115200

# Параметры шкалы 0..6, где 3 — идеальная комнатная норма
TEMP_NORM = 22.0   # °C (центр шкалы = 3)
TEMP_STEP = 2.0    # °C на одно деление

HUM_NORM = 45.0    # % (центр шкалы = 3)
HUM_STEP = 8.0     # % на одно деление


def map_centered(val: float, norm: float, step: float, leds: int = 6) -> int:
    """Переводит значение в шкалу 0..6, где 3 соответствует норме."""
    center = leds // 2
    level = center + round((val - norm) / step)
    return max(0, min(leds, int(level)))


def parse_sensor_line(raw: str) -> tuple[int, int] | None:
    """Разбирает строку вида 'T=22;H=45' без использования индексов списка."""
    if not raw.startswith("T=") or ";H=" not in raw:
        return None
    t_part, h_part = raw.split(";", 1)
    _, t_str = t_part.split("=", 1)
    _, h_str = h_part.split("=", 1)
    return int(t_str), int(h_str)


def main() -> None:
    print(f"Подключение к Uno ({UNO_PORT}) и Nano ({NANO_PORT})...")
    with serial.Serial(UNO_PORT, BAUD, timeout=2) as uno, serial.Serial(NANO_PORT, BAUD, timeout=2) as nano:
        # Ждём завершения стартовой анимации runSelfTest на Nano
        time.sleep(2.5)
        uno.reset_input_buffer()
        nano.reset_input_buffer()
        print("Мост запущен! Шкала 0..6 (3 = норма). Нажмите Ctrl+C для выхода.")

        while True:
            raw = uno.readline().decode("ascii", errors="ignore").strip()
            parsed = parse_sensor_line(raw)
            if parsed is None:
                continue

            temp, hum = parsed
            t_level = map_centered(temp, TEMP_NORM, TEMP_STEP)
            h_level = map_centered(hum, HUM_NORM, HUM_STEP)

            print(f"[DHT11] T: {temp}°C -> [{t_level}/6] | H: {hum}% -> [{h_level}/6]")

            nano.write(f"V0={t_level}\n".encode("ascii"))
            nano.flush()
            time.sleep(0.05)

            nano.write(f"V1={h_level}\n".encode("ascii"))
            nano.flush()

            while nano.in_waiting:
                nano.readline()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nРабота моста остановлена.")

