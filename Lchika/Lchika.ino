
void setup() {
  // Disable both A4988 drivers
  digitalWrite(2, HIGH);
  pinMode(2, OUTPUT);
  digitalWrite(6, HIGH);
  pinMode(6, OUTPUT);

  digitalWrite(0, LOW);
  pinMode(0, OUTPUT);
  digitalWrite(4, LOW);
  pinMode(4, OUTPUT);

  pinMode(LED_BUILTIN, OUTPUT);
  Serial.begin(115200);
}

void loop() {
  digitalWrite(LED_BUILTIN, HIGH);
  Serial.println("Pico 2 OK");
  delay(500);

  digitalWrite(LED_BUILTIN, LOW);
  delay(500);
}
