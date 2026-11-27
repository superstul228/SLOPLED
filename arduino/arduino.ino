#include <Adafruit_NeoPixel.h>
#include <EEPROM.h>

#define NUMPIXELS 6
#define PIN 2
#define PROG_SIZE 960
#define VREG_COUNT 4
#define RX_BUF_SIZE 16

#define EE_MAGIC_ADDR 0
#define EE_LEN_ADDR   2
#define EE_PROG_ADDR  4
#define EE_MAGIC_VAL  0x55AA

Adafruit_NeoPixel LED(NUMPIXELS, PIN, NEO_GRB + NEO_KHZ800);

uint8_t prog[PROG_SIZE];
uint16_t progLen = 0;
uint16_t pc = 0;
bool isRunning = false;

uint32_t waitStart = 0;
uint16_t waitDuration = 0;
bool isWaiting = false;

uint8_t vRegs[VREG_COUNT] = {0, 0, 0, 0};

char rxBuf[RX_BUF_SIZE];
uint8_t rxBufLen = 0;
uint16_t hexCount = 0;
int8_t hexHighNibble = -1;
bool isVarCmd = false;

uint8_t randRange(uint8_t lo, uint8_t hi) {
  if (lo >= hi) return lo;
  return (uint8_t)random(lo, hi + 1);
}

void runSelfTest() {
  LED.setBrightness(255);
  LED.clear();
  for (int i = 0; i < NUMPIXELS; i++) { LED.setPixelColor(i, LED.Color(150, 0, 0)); LED.show(); delay(35); }
  for (int i = 0; i < NUMPIXELS; i++) { LED.setPixelColor(i, LED.Color(0, 150, 0)); LED.show(); delay(35); }
  for (int i = 0; i < NUMPIXELS; i++) { LED.setPixelColor(i, LED.Color(0, 0, 150)); LED.show(); delay(35); }
  delay(100);
  LED.clear();
  LED.show();
}

void saveToEEPROM() {
  EEPROM.put(EE_MAGIC_ADDR, (uint16_t)EE_MAGIC_VAL);
  EEPROM.put(EE_LEN_ADDR, progLen);
  for (uint16_t i = 0; i < progLen; i++) EEPROM.update(EE_PROG_ADDR + i, prog[i]);
  Serial.println("SAVED TO EEPROM");
}

bool loadFromEEPROM() {
  uint16_t magic = 0;
  EEPROM.get(EE_MAGIC_ADDR, magic);
  if (magic != EE_MAGIC_VAL) return false;
  uint16_t savedLen = 0;
  EEPROM.get(EE_LEN_ADDR, savedLen);
  if (savedLen == 0 || savedLen > PROG_SIZE) return false;
  for (uint16_t i = 0; i < savedLen; i++) prog[i] = EEPROM.read(EE_PROG_ADDR + i);
  progLen = savedLen;
  pc = 0;
  isWaiting = false;
  isRunning = true;
  return true;
}

int8_t hexVal(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

void setup() {
  Serial.begin(115200);
  randomSeed(analogRead(A0));
  LED.begin();
  runSelfTest();

  if (loadFromEEPROM()) {
    Serial.print("RESTORED: "); Serial.println(progLen);
  } else {
    Serial.println("READY");
  }
}

void handleVarCommand() {
  rxBuf[rxBufLen] = '\0';
  char c0 = rxBuf[0];
  char c1 = rxBuf[1];
  char c2 = rxBuf[2];
  if (rxBufLen >= 4 && (c0 == 'V' || c0 == 'v') && c2 == '=') {
    uint8_t idx = c1 - '0';
    if (idx < VREG_COUNT) {
      vRegs[idx] = (uint8_t)atoi(rxBuf + 3);
      Serial.print("V"); Serial.print(idx); Serial.print("="); Serial.println(vRegs[idx]);
    }
  }
}

void checkSerial() {
  while (Serial.available() > 0) {
    char c = Serial.read();

    if (c == '\n' || c == '\r') {
      if (isVarCmd) {
        handleVarCommand();
      } else if (hexCount > 0) {
        progLen = hexCount;
        pc = 0;
        isWaiting = false;
        isRunning = true;
        LED.setBrightness(255);
        Serial.print("LOADED: "); Serial.println(progLen);
        saveToEEPROM();
      }
      rxBufLen = 0;
      hexCount = 0;
      hexHighNibble = -1;
      isVarCmd = false;
      continue;
    }

    if (rxBufLen == 0 && hexCount == 0 && (c == 'V' || c == 'v')) {
      isVarCmd = true;
    }

    if (isVarCmd) {
      if (rxBufLen < RX_BUF_SIZE - 1) rxBuf[rxBufLen++] = c;
      continue;
    }

    int8_t v = hexVal(c);
    if (v < 0) continue;

    if (hexHighNibble < 0) {
      hexHighNibble = v;
    } else {
      if (hexCount < PROG_SIZE) prog[hexCount++] = (hexHighNibble << 4) | v;
      hexHighNibble = -1;
    }
  }
}

void stepVM() {
  if (!isRunning || progLen == 0) return;

  if (isWaiting) {
    if (millis() - waitStart >= waitDuration) {
      isWaiting = false;
    } else {
      return;
    }
  }

  if (pc >= progLen) pc = 0;

  uint8_t op = prog[pc++];
  switch (op) {
    case 0x01: { // SET_PIXEL: idx, r, g, b
      if (pc + 4 > progLen) { pc = 0; return; }
      uint8_t i = prog[pc++];
      uint8_t r = prog[pc++];
      uint8_t g = prog[pc++];
      uint8_t b = prog[pc++];
      if (i < NUMPIXELS) LED.setPixelColor(i, LED.Color(r, g, b));
      break;
    }
    case 0x02: { // FILL_ALL: r, g, b
      if (pc + 3 > progLen) { pc = 0; return; }
      uint8_t r = prog[pc++];
      uint8_t g = prog[pc++];
      uint8_t b = prog[pc++];
      for (int i = 0; i < NUMPIXELS; i++) LED.setPixelColor(i, LED.Color(r, g, b));
      break;
    }
    case 0x03: // SHOW
      LED.show();
      break;

    case 0x04: { // DELAY: ms_hi, ms_lo
      if (pc + 2 > progLen) { pc = 0; return; }
      waitDuration = ((uint16_t)prog[pc++] << 8) | prog[pc++];
      waitStart = millis();
      isWaiting = true;
      break;
    }
    case 0x05: { // SET_REG: reg_idx, r, g, b
      if (pc + 4 > progLen) { pc = 0; return; }
      uint8_t reg = prog[pc++] & 0x03;
      uint8_t r = prog[pc++];
      uint8_t g = prog[pc++];
      uint8_t b = prog[pc++];
      uint8_t idx = vRegs[reg];
      if (idx < NUMPIXELS) LED.setPixelColor(idx, LED.Color(r, g, b));
      break;
    }
    case 0x06: { // BAR_REG: reg_idx, r, g, b
      if (pc + 4 > progLen) { pc = 0; return; }
      uint8_t reg = prog[pc++] & 0x03;
      uint8_t r = prog[pc++];
      uint8_t g = prog[pc++];
      uint8_t b = prog[pc++];
      uint8_t count = vRegs[reg];
      for (int i = 0; i < NUMPIXELS; i++) {
        LED.setPixelColor(i, (i < count) ? LED.Color(r, g, b) : 0);
      }
      break;
    }
    case 0x07: { // BRIGHTNESS: val (0..255)
      if (pc + 1 > progLen) { pc = 0; return; }
      LED.setBrightness(prog[pc++]);
      break;
    }
    case 0x08: { // RAND_PIXEL: idx, r_min, r_max, g_min, g_max, b_min, b_max
      if (pc + 7 > progLen) { pc = 0; return; }
      uint8_t idx = prog[pc++];
      uint8_t r = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t g = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t b = randRange(prog[pc], prog[pc + 1]); pc += 2;
      if (idx < NUMPIXELS) LED.setPixelColor(idx, LED.Color(r, g, b));
      break;
    }
    case 0x09: { // RAND_FILL: r_min, r_max, g_min, g_max, b_min, b_max
      if (pc + 6 > progLen) { pc = 0; return; }
      uint8_t r = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t g = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t b = randRange(prog[pc], prog[pc + 1]); pc += 2;
      for (int i = 0; i < NUMPIXELS; i++) LED.setPixelColor(i, LED.Color(r, g, b));
      break;
    }
    case 0xFF: // RESTART
      pc = 0;
      break;
  }
}

void loop() {
  checkSerial();
  stepVM();
}
