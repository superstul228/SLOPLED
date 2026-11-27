import os
import glob
from core import (
    compile_script,
    upload_bytecode,
    send_var,
    bytecode_to_hex,
    load_dotenv,
    MAX_PROG_SIZE,
)
from ai import generate_effect

DEFAULT_PORT = "/dev/ttyUSB0"
DEFAULT_BAUD = 115200


def detect_ports() -> list[str]:
    return sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))


def print_header(port: str, baud: int) -> None:
    print("\n" + "=" * 56)
    print(f"  NeoPixel Studio | Порт: {port} ({baud} бод)")
    print("=" * 56)
    print("  1. Сгенерировать эффект через ИИ (Qwen -> GigaChat)")
    print("  2. Скомпилировать и загрузить .txt файл")
    print("  3. Загрузить режим шкалы уведомлений (BAR %0)")
    print("  4. Отправить число в регистр V0..V3 (тест шкалы)")
    print("  5. Выключить ленту (очистить EEPROM-эффект)")
    print("  6. Сменить COM/USB порт")
    print("  0. Выход")
    print("-" * 56)


def action_ai_generate(port: str, baud: int) -> None:
    prompt = input("\nОпишите желаемый эффект: ").strip()
    if not prompt:
        return

    try:
        code, bytecode = generate_effect(prompt)
        print(f"\n--- Результат ({len(bytecode)} / {MAX_PROG_SIZE} байт) ---")
        print(code)
        print("-" * 45)

        with open("last_generated.txt", "w", encoding="utf-8") as f:
            f.write(code + "\n")
        print("Сохранено в last_generated.txt")

        ans = input("Загрузить в Arduino? [Y/n]: ").strip().lower()
        if ans in ("", "y", "yes", "д", "да"):
            if upload_bytecode(port, baud, bytecode):
                print("Успешно сохранено в EEPROM!")
            else:
                print("Не удалось подтвердить запись в EEPROM.")
    except Exception as e:
        print(f"Ошибка: {e}")


def action_upload_file(port: str, baud: int) -> None:
    txt_files = sorted(glob.glob("*.txt"))
    if txt_files:
        print("\nНайденные .txt файлы:", ", ".join(txt_files))
    path = input("Введите имя или путь к файлу: ").strip()
    if not path or not os.path.exists(path):
        print("Файл не найден.")
        return

    try:
        with open(path, "r", encoding="utf-8") as f:
            bytecode = compile_script(f.read())
        print(f"Скомпилировано: {len(bytecode)} / {MAX_PROG_SIZE} байт")
        print(f"HEX: {bytecode_to_hex(bytecode)}")

        if upload_bytecode(port, baud, bytecode):
            print("Успешно загружено и сохранено в EEPROM!")
        else:
            print("Ошибка загрузки на плату.")
    except Exception as e:
        print(f"Ошибка: {e}")


def action_setup_notify_mode(port: str, baud: int) -> None:
    script = (
        "BAR %0 0 140 255\n"
        "SHOW\n"
        "DELAY 100\n"
        "RESTART\n"
    )
    try:
        bytecode = compile_script(script)
        if upload_bytecode(port, baud, bytecode):
            print("Режим индикатора (V0) активирован и сохранён в EEPROM!")
    except Exception as e:
        print(f"Ошибка: {e}")


def action_send_var(port: str, baud: int) -> None:
    try:
        reg = int(input("Номер регистра (0..3) [Enter = 0]: ").strip() or "0")
        val = int(input("Значение (0..255, для шкалы 0..6): ").strip())
        send_var(port, baud, reg, val)
    except Exception as e:
        print(f"Ошибка: {e}")


def action_turn_off(port: str, baud: int) -> None:
    try:
        bytecode = compile_script("FILL 0 0 0\nSHOW\nDELAY 1000\nRESTART\n")
        if upload_bytecode(port, baud, bytecode):
            print("Лента выключена.")
    except Exception as e:
        print(f"Ошибка: {e}")


def action_select_port(current_port: str) -> str:
    ports = detect_ports()
    if ports:
        print("\nДоступные порты:", ", ".join(ports))
    else:
        print("\nАвтоматически порты /dev/ttyUSB* или /dev/ttyACM* не найдены.")
    new_port = input(f"Введите порт [{current_port}]: ").strip()
    return new_port if new_port else current_port


def main() -> None:
    load_dotenv()
    ports = detect_ports()
    auto_port = next(iter(ports), DEFAULT_PORT)

    port = os.getenv("SERIAL_PORT", "").strip() or auto_port
    baud = int(os.getenv("SERIAL_BAUD", str(DEFAULT_BAUD)).strip())

    while True:
        print_header(port, baud)
        choice = input("Выберите действие: ").strip()

        if choice == "1":
            action_ai_generate(port, baud)
        elif choice == "2":
            action_upload_file(port, baud)
        elif choice == "3":
            action_setup_notify_mode(port, baud)
        elif choice == "4":
            action_send_var(port, baud)
        elif choice == "5":
            action_turn_off(port, baud)
        elif choice == "6":
            port = action_select_port(port)
        elif choice == "0":
            print("Выход.")
            break
        else:
            print("Неизвестный пункт меню.")


if __name__ == "__main__":
    main()

