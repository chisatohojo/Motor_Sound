
const int STEP[] = {0, 4};
const int DIR[]  = {1, 5};
const int EN[]   = {2, 6};

void setup() {
  for (int i = 0; i < 2; i++) {
    digitalWrite(EN[i], HIGH);
    pinMode(EN[i], OUTPUT);

    digitalWrite(STEP[i], LOW);
    pinMode(STEP[i], OUTPUT);

    digitalWrite(DIR[i], LOW);
    pinMode(DIR[i], OUTPUT);
  }

  Serial.begin(115200);
}

void play(int motor, int freq, int ms) {
  unsigned long halfPeriod = 500000UL / freq;
  unsigned long pulses = (unsigned long)freq * ms / 1000;

  digitalWrite(EN[motor], LOW);
  delay(20);

  for (unsigned long i = 0; i < pulses; i++) {
    digitalWrite(STEP[motor], HIGH);
    delayMicroseconds(halfPeriod);
    digitalWrite(STEP[motor], LOW);
    delayMicroseconds(halfPeriod);
  }

  digitalWrite(EN[motor], HIGH);
}

void scale(int motor) {
  int notes[] = {
    262, 294, 330, 349,
    392, 440, 494, 523
  };

  for (int freq : notes) {
    play(motor, freq, 400);
    delay(50);
  }
}

void loop() {
  if (Serial.available()) {
    char cmd = Serial.read();

    switch (cmd) {
      case '1':
        play(0, 50, 2000);
        break;

      case '2':
        play(1, 50, 2000);
        break;

      case '3':
        play(0, 440, 1000);
        break;

      case '4':
        play(1, 440, 1000);
        break;

      case '5':
        scale(0);
        break;

      case '6':
        scale(1);
        break;

      default:
        return;
    }

    Serial.println("Test completed");
  }
}
