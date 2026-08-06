#include <Arduino.h>

const int enPin = 8;

const int stepXPin = 2, dirXPin = 5;
const int stepYPin = 3, dirYPin = 6;
const int stepZPin = 4, dirZPin = 7;

const int relayActuatorBasePush = 22, relayActuatorBasePull = 23;
const int relayActuatorIrisPush = 25, relayActuatorIrisPull = 24;

const int enableCoinSlotPin = 28;
const int enableBillAcceptorPin = 29;

const int xLimitPin = 9, yLimitPin = 10, zLimitPin = 11;

const int relayVacuum = 26;
const int relaySolenoid = 27;

const int coinSlotPin = 18;
const int billAcceptorPin = 19;

const int storageIRSensor = 52;
const int footIRSensor = 50;

const int pulseWidthMicros = 300;
const int millisBtwnSteps = 1000;

volatile int coinImpulsCount = 0;
volatile int billImpulsCount = 0;
volatile int coinI = 0;
volatile int billI = 0;

volatile unsigned long lastCoinPulseTime = 0;
volatile unsigned long lastBillPulseTime = 0;

float coinBill = 0;
int totalCredit = 0;

unsigned long startTime;
bool isRunning = false;

enum PaymentMethod { NONE, COIN_BILL_MODE };
PaymentMethod method = NONE;

// ── Interrupt handlers ────────────────────────────────────────────────────
unsigned long coinSettleTime = 0;

void coinInterrupt() {
  unsigned long now = millis();
  if (now - lastCoinPulseTime > 120) {
    coinImpulsCount++;
    coinI = 0;
    lastCoinPulseTime = now;
  }
  coinSettleTime = now;
}

unsigned long billSettleTime = 0;

void billInterrupt() {
  unsigned long now = millis();
  if (now - lastBillPulseTime > 15) {
    billImpulsCount++;
    billI = 0;
    lastBillPulseTime = now;
  }
  billSettleTime = now;
}

// ── Forward declarations ──────────────────────────────────────────────────
bool checkProductAvailable();
bool checkFootandCoverAvailable_dispensing();
bool checkFootandCoverAvailable_wearing();
void enableCoinMode();
void enableBillMode();
void disableCoinMode();
void disableBillMode();
void resetAllOutputs();
void stepMotor(int stepPin, int dirPin, bool forward, int steps);
void stepTwoMotors(int stepPin1, int dirPin1, int stepPin2, int dirPin2, bool forward, int steps);
void homingAxis(int stepPin, int dirPin, int limitPin, int backoffSteps, const char* label);
void homingY();
void homingZ();
void homingX();
void actuate(int pushPin, int pullPin, bool push, unsigned long ms);
void openIris();
void closeIris();
void openBase();
void closeBase();
void runDispenseCycle(const char* doneMsgFoot, const char* doneMsgWear);
void runHardwareInit();

// ── Sensor checks ─────────────────────────────────────────────────────────
bool checkProductAvailable() {
  int val = digitalRead(storageIRSensor);
  Serial.println(val);
  if (val == LOW) {
    Serial.println(F("PRODUCT_AVAILABLE"));
    return true;
  }
  Serial.println(F("REFILL_PRODUCT"));
  return false;
}

bool checkFootandCoverAvailable_dispensing() {
  int val = digitalRead(footIRSensor);
  Serial.println(val);
  if (val == HIGH) {
    Serial.println(("DISPENSE_SHOE_COVER_AND_FOOT_NOT_DETECTED"));
    return true;
  }
  Serial.println(F("DISPENSE_SHOE_COVER_AND_FOOT_DETECTED"));
  return false;
}

bool checkFootandCoverAvailable_wearing() {
  int val = digitalRead(footIRSensor);
  Serial.println(val);
  if (val == HIGH) {
    Serial.println(F("WEARING_SHOE_COVER_AND_FOOT_NOT_DETECTED"));
    return true;
  }
  Serial.println(F("WEARING_SHOE_COVER_AND_FOOT_DETECTED"));
  return false;
}

// ── Coin/Bill mode enable/disable ─────────────────────────────────────────
void enableBillMode() {
  attachInterrupt(digitalPinToInterrupt(billAcceptorPin), billInterrupt, FALLING);
  digitalWrite(enableBillAcceptorPin, LOW);
  billImpulsCount = 0;
  billI = 0;
}

void enableCoinMode() {
  attachInterrupt(digitalPinToInterrupt(coinSlotPin), coinInterrupt, FALLING);
  digitalWrite(enableCoinSlotPin, HIGH);
  coinImpulsCount = 0;
  coinI = 0;
}

void disableBillMode() {
  detachInterrupt(digitalPinToInterrupt(billAcceptorPin));
  digitalWrite(enableBillAcceptorPin, HIGH);
}

void disableCoinMode() {
  detachInterrupt(digitalPinToInterrupt(coinSlotPin));
  digitalWrite(enableCoinSlotPin, LOW);
}

// ── Reset all outputs to safe idle state ─────────────────────────────────
void resetAllOutputs() {
  disableCoinMode();
  disableBillMode();
  digitalWrite(relayVacuum, LOW);
  digitalWrite(relaySolenoid, LOW);
  digitalWrite(enableCoinSlotPin, LOW);
  digitalWrite(enableBillAcceptorPin, HIGH);
  digitalWrite(relayActuatorIrisPush, HIGH);
  digitalWrite(relayActuatorIrisPull, HIGH);
  digitalWrite(relayActuatorBasePush, HIGH);
  digitalWrite(relayActuatorBasePull, HIGH);
  coinImpulsCount = 0;
  billImpulsCount = 0;
  coinI = 0;
  billI = 0;
  method = NONE;
  isRunning = false;
  totalCredit = 0;
}

// ── Stepper motors ────────────────────────────────────────────────────────
void stepMotor(int stepPin, int dirPin, bool forward, int steps) {
  digitalWrite(dirPin, forward ? HIGH : LOW);
  for (int i = 0; i < steps; i++) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(pulseWidthMicros);
    digitalWrite(stepPin, LOW);
    delayMicroseconds(millisBtwnSteps);
  }
}

void stepTwoMotors(int stepPin1, int dirPin1, int stepPin2, int dirPin2, bool forward, int steps) {
  digitalWrite(dirPin1, forward ? HIGH : LOW);
  digitalWrite(dirPin2, forward ? HIGH : LOW);
  for (int i = 0; i < steps; i++) {
    digitalWrite(stepPin1, HIGH);
    digitalWrite(stepPin2, HIGH);
    delayMicroseconds(pulseWidthMicros);
    digitalWrite(stepPin1, LOW);
    digitalWrite(stepPin2, LOW);
    delayMicroseconds(millisBtwnSteps);
  }
}

// ── Homing ────────────────────────────────────────────────────────────────
void homingAxis(int stepPin, int dirPin, int limitPin, int backoffSteps, const char* label) {
  Serial.print(F("Homing "));
  Serial.print(label);
  Serial.println(F("..."));

  digitalWrite(dirPin, LOW);
  while (digitalRead(limitPin) == HIGH) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(pulseWidthMicros);
    digitalWrite(stepPin, LOW);
    delayMicroseconds(millisBtwnSteps);
  }
  delay(200);

  digitalWrite(dirPin, HIGH);
  for (int i = 0; i < backoffSteps; i++) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(pulseWidthMicros);
    digitalWrite(stepPin, LOW);
    delayMicroseconds(millisBtwnSteps);
  }

  Serial.print(label);
  Serial.println(F(" Homing complete"));
}

void homingY() {
  homingAxis(stepYPin, dirYPin, yLimitPin, 3500, "Y");
}
void homingZ() {
  homingAxis(stepZPin, dirZPin, zLimitPin, 200, "Z");
}
void homingX() {
  homingAxis(stepXPin, dirXPin, xLimitPin, 300, "X");
}  //800

// ── Actuators ─────────────────────────────────────────────────────────────
void actuate(int pushPin, int pullPin, bool push, unsigned long ms) {
  digitalWrite(pushPin, push ? LOW : HIGH);
  digitalWrite(pullPin, push ? HIGH : LOW);
  delay(ms);
  digitalWrite(pushPin, HIGH);
  digitalWrite(pullPin, HIGH);
}

void openIris() {
  Serial.println(F("Opening iris"));
  actuate(relayActuatorIrisPush, relayActuatorIrisPull, false, 5700);
  Serial.println(F("Iris opened"));
}
void closeIris() {
  Serial.println(F("Closing iris"));
  actuate(relayActuatorIrisPush, relayActuatorIrisPull, true, 4700);
  Serial.println(F("Iris closed"));
}
void openBase() {
  Serial.println(F("Opening base"));
  actuate(relayActuatorBasePush, relayActuatorBasePull, true, 15000);
  Serial.println(F("Base opened"));
}
void closeBase() {
  Serial.println(F("Closing base"));
  actuate(relayActuatorBasePush, relayActuatorBasePull, false, 16000);
  Serial.println(F("Base closed"));
}

// ── Dispense cycle ────────────────────────────────────────────────────────
void runDispenseCycle(const char* doneMsgFoot, const char* doneMsgWear) {
  digitalWrite(relayVacuum, HIGH);
  Serial.println(F("Vacuum ON"));
  delay(500);

  stepMotor(stepZPin, dirZPin, true, 5200);
  delay(500);
  stepMotor(stepZPin, dirZPin, false, 4300);
  delay(500);  //4500
  stepMotor(stepXPin, dirXPin, true, 7000);
  delay(500);  //6450

  digitalWrite(relaySolenoid, HIGH);
  Serial.println(F("Solenoid ON"));
  delay(500);

  stepMotor(stepZPin, dirZPin, true, 4000);
  delay(500);  //4750
  stepMotor(stepZPin, dirZPin, false, 3500);
  delay(500);  //4000
  stepTwoMotors(stepXPin, dirXPin, stepYPin, dirYPin, true, 2550);
  delay(500);

  digitalWrite(relaySolenoid, LOW);
  Serial.println(F("Solenoid OFF"));
  delay(500);

  //stepMotor(stepYPin, dirYPin, false, 2750); delay(500);
  //stepMotor(stepZPin, dirZPin, false, 1900); delay(500);
  homingY();
  delay(500);
  homingZ();
  delay(500);

  digitalWrite(relayVacuum, LOW);
  Serial.println(F("Vacuum OFF"));
  delay(1500);

  openIris();
  delay(1000);

  while (checkFootandCoverAvailable_dispensing()) { delay(200); }
  delay(1000);

  openBase();
  delay(500);
  Serial.println(doneMsgFoot);

  while (!checkFootandCoverAvailable_wearing()) { delay(200); }
  Serial.println(doneMsgWear);
  delay(5000);

  closeBase();
  delay(1000);
  closeIris();
  delay(500);

  delay(500);

  // homingZ(); delay(500);
  homingX();
  delay(500);
}

// ── Hardware init ─────────────────────────────────────────────────────────
void runHardwareInit() {
  Serial.println(F("Checking product at startup..."));
  if (!checkProductAvailable()) {
    Serial.println(F("WARNING: machine empty at startup"));
  }

  Serial.println(F("Init base..."));
  //actuate(relayActuatorBasePush, relayActuatorBasePull, false, 12000);
  closeBase();
  delay(500);

  Serial.println(F("Init iris..."));
  //actuate(relayActuatorIrisPush, relayActuatorIrisPull, false, 1950);
  openIris();
  delay(500);
  closeIris();
  delay(500);
  Serial.println(F("IRIS_OK"));

  homingY();
  delay(500);
  homingZ();
  delay(500);
  homingX();
  delay(500);
  Serial.println(F("STEPPER_OK"));

  digitalWrite(enableCoinSlotPin, LOW);
  digitalWrite(enableBillAcceptorPin, HIGH);
  startTime = millis();
  coinImpulsCount = 0;
  billImpulsCount = 0;
  Serial.println(F("COINBILL_OK"));

  Serial.println(F("Init done"));
}

// ── Setup ─────────────────────────────────────────────────────────────────
void setup() {
  Serial.begin(9600);

  pinMode(xLimitPin, INPUT_PULLUP);
  pinMode(yLimitPin, INPUT_PULLUP);
  pinMode(zLimitPin, INPUT_PULLUP);
  pinMode(coinSlotPin, INPUT_PULLUP);
  pinMode(billAcceptorPin, INPUT_PULLUP);
  pinMode(footIRSensor, INPUT);
  pinMode(storageIRSensor, INPUT);

  const int outputs[] = {
    enPin,
    stepXPin, dirXPin, stepYPin, dirYPin, stepZPin, dirZPin,
    relayActuatorIrisPush, relayActuatorIrisPull,
    relayActuatorBasePush, relayActuatorBasePull,
    enableCoinSlotPin, enableBillAcceptorPin,
    relayVacuum, relaySolenoid
  };
  for (int p : outputs) pinMode(p, OUTPUT);

  digitalWrite(enPin, LOW);
  digitalWrite(relayVacuum, LOW);
  digitalWrite(relaySolenoid, LOW);
  digitalWrite(enableCoinSlotPin, LOW);
  digitalWrite(enableBillAcceptorPin, HIGH);
  digitalWrite(relayActuatorIrisPush, HIGH);
  digitalWrite(relayActuatorIrisPull, HIGH);
  digitalWrite(relayActuatorBasePush, HIGH);
  digitalWrite(relayActuatorBasePull, HIGH);

  detachInterrupt(digitalPinToInterrupt(coinSlotPin));
  detachInterrupt(digitalPinToInterrupt(billAcceptorPin));

  Serial.println(F("ARDUINO_READY"));

  // Wait for START_INIT on first boot
  while (true) {
    if (Serial.available()) {
      String cmd = Serial.readStringUntil('\n');
      cmd.trim();
      if (cmd == "START_INIT") break;
    }
  }

  runHardwareInit();
}

// ── Loop ──────────────────────────────────────────────────────────────────
void loop() {
  String cmd = "";
  if (Serial.available()) {
    cmd = Serial.readStringUntil('\n');
    cmd.trim();
  }

  if (cmd == "START_INIT") {
    Serial.println(F("Reinitializing after maintenance..."));
    resetAllOutputs();
    delay(300);
    runHardwareInit();
    return;
  }

  if (cmd == "MAINTENANCE_MODE") {
    Serial.println(F("MAINTENANCE_MODE_ACK"));
    disableCoinMode();
    disableBillMode();
    isRunning = false;
    method = NONE;
    return;
  }

  if (cmd == "COIN_MODE") {
    disableBillMode();
    Serial.print(F("COIN MODE"));
    enableCoinMode();
    method = COIN_BILL_MODE;
    startTime = millis();
    
  } else if (cmd == "BILL_MODE") {
    disableCoinMode();
    Serial.print(F("BILL MODE"));
    enableBillMode();
    method = COIN_BILL_MODE;
    startTime = millis();

  } else if (cmd == "QR_CODE_MODE") {
    disableCoinMode();
    disableBillMode();

  } else if (cmd == "DISABLE_BILL_MODE" || cmd == "DISABLE_COIN_MODE" || cmd == "DISABLE_QR_CODE_MODE") {
    disableCoinMode();
    disableBillMode();

  } else if (cmd == "CHECK_PRODUCT") {
    if (!checkProductAvailable()) {
      disableCoinMode();
      disableBillMode();
      delay(500);
      return;
    }
  } else if (cmd.startsWith("SETCREDIT:")) {
    totalCredit = cmd.substring(10).toInt();
    Serial.print(F("Credit synced: "));
    Serial.println(totalCredit);

  } else if (cmd == "DISPENSE_LEFT") {
    isRunning = true;
    disableCoinMode();
    disableBillMode();
    runDispenseCycle("LFOOT_DONE", "LWEAR_DONE");
    isRunning = false;
    delay(1000);
    coinImpulsCount = 0;
    billImpulsCount = 0;
    Serial.println(F("LEFT_OPERATION_DONE"));
    return;

  } else if (cmd == "DISPENSE_RIGHT") {
    isRunning = true;
    disableCoinMode();
    disableBillMode();
    runDispenseCycle("RFOOT_DONE", "RWEAR_DONE");
    isRunning = false;
    delay(1000);
    coinImpulsCount = 0;
    billImpulsCount = 0;
    Serial.println(F("OPERATION_DONE"));
    Serial.print(F("Total:"));
    Serial.println(totalCredit);
    return;

  } else if (cmd == "SUSPEND_DISPENSE") {
    isRunning = false;
  }

  if (method == COIN_BILL_MODE && !isRunning) {

    // coinI++;
    // if (coinI >= 30 && coinImpulsCount > 0) {
    //   if (coinImpulsCount <= 50) {
    //     coinBill = coinImpulsCount;
    //     Serial.print(F("COINBILL:"));
    //     Serial.println((int)(coinBill * 100));
    //   }
    //   coinImpulsCount = 0;
    //   coinI = 0;
    // }

    unsigned long now = millis();

    if (coinImpulsCount > 0 && (now - coinSettleTime) > 300) {
      if (coinImpulsCount <= 50) {
        Serial.print(F("COIN:"));
        Serial.println(coinImpulsCount * 100);
      }
      coinImpulsCount = 0;
    }

    // billI++;
    // if (billI >= 150 && billImpulsCount > 0) {
    //   if (billImpulsCount <= 50) {
    //     coinBill = billImpulsCount;
    //     Serial.print(F("BILL:"));
    //     Serial.println((int)((coinBill)*100));
    //   }
    //   billImpulsCount = 0;
    //   billI = 0;
    // }
    if (billImpulsCount > 0 && (now - billSettleTime) > 300) {
      if (billImpulsCount <= 50) {
        Serial.print(F("BILL:"));
        Serial.println(billImpulsCount * 100);
      }
      billImpulsCount = 0;
    }
  }
}