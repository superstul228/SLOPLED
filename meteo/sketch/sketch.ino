#include <DHT.h>

#define DHTPIN 2       // Сигнальный пин DHT11 подключён к D2
#define DHTTYPE DHT11  // Модель датчика (DHT11)

DHT dht(DHTPIN, DHTTYPE);

void setup() {
  Serial.begin(115200);
  dht.begin();
  
  // Встроенный светодиод L на 13-м пине мигнёт при каждом успешном замере
  pinMode(LED_BUILTIN, OUTPUT);
  
  // Даём датчику DHT11 стабилизироваться после подачи питания
  delay(1500);
}

void loop() {
  float h = dht.readHumidity();
  float t = dht.readTemperature();

  if (isnan(h) || isnan(t)) {
    Serial.println("ERR");
  } else {
    digitalWrite(LED_BUILTIN, HIGH);
    
    Serial.print("T=");
    Serial.print((int)round(t));
    Serial.print(";H=");
    Serial.println((int)round(h));
    
    delay(100);
    digitalWrite(LED_BUILTIN, LOW);
  }

  // Минимальный интервал опроса для DHT11 — 1.5–2 секунды
  delay(1900);
}
