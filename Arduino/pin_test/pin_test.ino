// =====================================================
// Pin D4 diagnostic blink test
// Toggle D4 every 1s. Watch:
//   - Relay LED on the module (should blink HIGH/LOW)
//   - Or use multimeter on D4 vs GND (should swing 0V <-> 5V)
// =====================================================

static const uint8_t PIN = 4;

void setup() {
  pinMode(PIN, OUTPUT);
  Serial.begin(115200);
  Serial.println("=== D4 BLINK TEST ===");
  Serial.println("Watch the relay LED — it should blink every second.");
}

void loop() {
  digitalWrite(PIN, HIGH);
  Serial.println(">>> D4 = HIGH (Relay should be ON)");
  delay(1500);

  digitalWrite(PIN, LOW);
  Serial.println(">>> D4 = LOW  (Relay should be OFF)");
  delay(1500);
}
