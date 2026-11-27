#include <Adafruit_NeoPixel.h>
#include <EEPROM.h>

#define NUMPIXELS 6
#define PIN 2
#define PROG_SIZE 960
#define VREG_COUNT 4
#define RX_BUF_SIZE 16
#define LOOP_STACK_SIZE 4

#define EE_MAGIC_ADDR 0
#define EE_LEN_ADDR   2
#define EE_PROG_ADDR  4
#define EE_MAGIC_VAL  0x55AB // Обновили сигнатуру под новую версию ВМ

Adafruit_NeoPixel LED(NUMPIXELS, PIN, NEO_GRB + NEO_KHZ800);

uint8_t prog[PROG_SIZE];
uint16_t progLen = 0;
uint16_t pc = 0;
bool isRunning = false;

// Таймер обычной задержки
uint32_t waitStart = 0;
uint16_t waitDuration = 0;
bool isWaiting = false;

// Стек нативных циклов REPEAT ... END
uint16_t loopStartPc[LOOP_STACK_SIZE];
uint8_t loopRemain[LOOP_STACK_SIZE];
int8_t loopSp = -1;

// Состояние нативного плавного градиента (GRAD_FADE / GRAD_PIXEL)
bool isFading = false;
bool fadeSinglePixel = false;
uint8_t fadeIdx = 0;
uint8_t fadeR1, fadeG1, fadeB1;
uint8_t fadeR2, fadeG2, fadeB2;
uint8_t fadeSteps = 0;
uint8_t fadeStepCur = 0;
uint16_t fadeDelay = 0;
uint32_t fadeLastTick = 0;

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

uint8_t lerpByte(uint8_t a, uint8_t b, uint8_t step, uint8_t maxStep) {
  if (maxStep == 0) return b;
  int16_t diff = (int16_t)b - (int16_t)a;
  return (uint8_t)(a + (diff * (int32_t)step) / maxStep);
}

void resetVMState() {
  pc = 0;
  isWaiting = false;
  isFading = false;
  loopSp = -1;
}

void runSelfTest() {
  LED.setBrightness(255);
  LED.clear();
  for (int i = 0; i < NUMPIXELS; i++) { LED.setPixelColor(i, LED.Color(150, 0, 0)); LED.show(); delay(30); }
  for (int i = 0; i < NUMPIXELS; i++) { LED.setPixelColor(i, LED.Color(0, 150, 0)); LED.show(); delay(30); }
  for (int i = 0; i < NUMPIXELS; i++) { LED.setPixelColor(i, LED.Color(0, 0, 150)); LED.show(); delay(30); }
  delay(80);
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
  resetVMState();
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
  char c0 = rxBuf;
  char c1 = rxBuf;
  char c2 = rxBuf;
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
        resetVMState();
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

void stepFade() {
  if (millis() - fadeLastTick < fadeDelay) return;
  fadeLastTick = millis();

  uint8_t maxStep = (fadeSteps > 1) ? (fadeSteps - 1) : 1;
  uint8_t r = lerpByte(fadeR1, fadeR2, fadeStepCur, maxStep);
  uint8_t g = lerpByte(fadeG1, fadeG2, fadeStepCur, maxStep);
  uint8_t b = lerpByte(fadeB1, fadeB2, fadeStepCur, maxStep);

  if (fadeSinglePixel) {
    if (fadeIdx < NUMPIXELS) LED.setPixelColor(fadeIdx, LED.Color(r, g, b));
  } else {
    for (int i = 0; i < NUMPIXELS; i++) LED.setPixelColor(i, LED.Color(r, g, b));
  }
  LED.show();

  fadeStepCur++;
  if (fadeStepCur >= fadeSteps) {
    isFading = false;
  }
}

void stepVM() {
  if (!isRunning || progLen == 0) return;

  if (isFading) {
    stepFade();
    return;
  }

  if (isWaiting) {
    if (millis() - waitStart >= waitDuration) {
      isWaiting = false;
    } else {
      return;
    }
  }

  if (pc >= progLen) {
    resetVMState();
  }

  uint8_t op = prog[pc++];
  switch (op) {
    case 0x01: { // SET_PIXEL: idx, r, g, b
      if (pc + 4 > progLen) { resetVMState(); return; }
      uint8_t i = prog[pc++];
      uint8_t r = prog[pc++];
      uint8_t g = prog[pc++];
      uint8_t b = prog[pc++];
      if (i < NUMPIXELS) LED.setPixelColor(i, LED.Color(r, g, b));
      break;
    }
    case 0x02: { // FILL_ALL: r, g, b
      if (pc + 3 > progLen) { resetVMState(); return; }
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
      if (pc + 2 > progLen) { resetVMState(); return; }
      waitDuration = ((uint16_t)prog[pc++] << 8) | prog[pc++];
      waitStart = millis();
      isWaiting = true;
      break;
    }
    case 0x05: { // SET_REG: reg_idx, r, g, b
      if (pc + 4 > progLen) { resetVMState(); return; }
      uint8_t reg = prog[pc++] & 0x03;
      uint8_t r = prog[pc++];
      uint8_t g = prog[pc++];
      uint8_t b = prog[pc++];
      uint8_t idx = vRegs[reg];
      if (idx < NUMPIXELS) LED.setPixelColor(idx, LED.Color(r, g, b));
      break;
    }
    case 0x06: { // BAR_REG: reg_idx, r, g, b
      if (pc + 4 > progLen) { resetVMState(); return; }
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
    case 0x07: { // BRIGHTNESS: val
      if (pc + 1 > progLen) { resetVMState(); return; }
      LED.setBrightness(prog[pc++]);
      break;
    }
    case 0x08: { // RAND_PIXEL: idx, r1, r2, g1, g2, b1, b2
      if (pc + 7 > progLen) { resetVMState(); return; }
      uint8_t idx = prog[pc++];
      uint8_t r = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t g = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t b = randRange(prog[pc], prog[pc + 1]); pc += 2;
      if (idx < NUMPIXELS) LED.setPixelColor(idx, LED.Color(r, g, b));
      break;
    }
    case 0x09: { // RAND_FILL: r1, r2, g1, g2, b1, b2
      if (pc + 6 > progLen) { resetVMState(); return; }
      uint8_t r = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t g = randRange(prog[pc], prog[pc + 1]); pc += 2;
      uint8_t b = randRange(prog[pc], prog[pc + 1]); pc += 2;
      for (int i = 0; i < NUMPIXELS; i++) LED.setPixelColor(i, LED.Color(r, g, b));
      break;
    }
    case 0x0A: { // NATIVE GRAD_FADE: r1, g1, b1, r2, g2, b2, steps, delay_hi, delay_lo (9 байт!)
      if (pc + 9 > progLen) { resetVMState(); return; }
      fadeSinglePixel = false;
      fadeR1 = prog[pc++]; fadeG1 = prog[pc++]; fadeB1 = prog[pc++];
      fadeR2 = prog[pc++]; fadeG2 = prog[pc++]; fadeB2 = prog[pc++];
      fadeSteps = prog[pc++];
      fadeDelay = ((uint16_t)prog[pc++] << 8) | prog[pc++];
      fadeStepCur = 0;
      fadeLastTick = 0;
      isFading = true;
      break;
    }
    case 0x0B: { // NATIVE GRAD_PIXEL: idx, r1, g1, b1, r2, g2, b2, steps, delay_hi, delay_lo (10 байт!)
      if (pc + 10 > progLen) { resetVMState(); return; }
      fadeSinglePixel = true;
      fadeIdx = prog[pc++];
      fadeR1 = prog[pc++]; fadeG1 = prog[pc++]; fadeB1 = prog[pc++];
      fadeR2 = prog[pc++]; fadeG2 = prog[pc++]; fadeB2 = prog[pc++];
      fadeSteps = prog[pc++];
      fadeDelay = ((uint16_t)prog[pc++] << 8) | prog[pc++];
      fadeStepCur = 0;
      fadeLastTick = 0;
      isFading = true;
      break;
    }
    case 0x0C: { // LOOP_START: count (1 байт)
      if (pc + 1 > progLen) { resetVMState(); return; }
      uint8_t count = prog[pc++];
      if (loopSp + 1 < LOOP_STACK_SIZE) {
        loopSp++;
        loopStartPc[loopSp] = pc;
        loopRemain[loopSp] = (count > 0) ? count : 1;
      }
      break;
    }
    case 0x0D: { // LOOP_END
      if (loopSp >= 0) {
        loopRemain[loopSp]--;
        if (loopRemain[loopSp] > 0) {
          pc = loopStartPc[loopSp];
        } else {
          loopSp--;
        }
      }
      break;
    }
    case 0xFF: // RESTART
      resetVMState();
      break;
  }
}

void loop() {
  checkSerial();
  stepVM();
}
