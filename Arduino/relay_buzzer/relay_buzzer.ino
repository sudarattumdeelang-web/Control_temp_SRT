#include <Arduino.h>

// =====================================================
// Relay + Buzzer Controller for SRT Temperature Project
// (Temperature is read by WAGO PLC via Modbus TCP — this
//  sketch only handles the relay + buzzer trigger.)
//
// Hardware:
//   - Relay Module: 5V 30A 1-Channel with Optocoupler + H/L jumper
//                   (e.g. DiyMore SLA-05VDC-SL-C)
//     * Set jumper to "H" -> Active HIGH (HIGH = Relay ON)
//     * Wiring: DC+ -> Arduino 5V, DC- -> Arduino GND, IN -> D4
//     * Load (24V/220V) goes through COM + NO/NC (galvanic isolated)
//     * Recommended: use NC + COM so machine RUNS when relay OFF
//       (fail-safe: power loss / Arduino crash -> machine stops)
//   - Buzzer Module: Active LOW (LOW = ON, HIGH = OFF) on pin 9
//     * Wiring: VCC -> Arduino 5V, GND -> Arduino GND, I/O -> D9
//   - 2-wire Buzzer 3-24VDC: switched through transistor/MOSFET on pin 8
//     * Wiring: external +V -> buzzer red wire
//               buzzer black wire -> transistor collector/drain
//               transistor emitter/source -> GND
//               Arduino D8 -> 1k resistor -> transistor base/gate
//               Arduino GND must be common with external supply GND
//
// Serial protocol (115200 baud, single-char commands):
//   'R' = EMERGENCY SEQUENCE
//         Buzzer ON 10s -> Relay ON (latched until 'H')
//   'H' / 'h' = FULL RESET (Relay OFF + Buzzer OFF + clear latch)
//   'r' = Force Relay ON (manual test)
//   'f' = Force Relay OFF (manual test)
//   'b' = Buzzer ON (auto-off after BUZZER_DURATION_MS)
//   's' = Buzzer STOP
// =====================================================

// -------- Pins
static const uint8_t RELAY_PIN           = 4;   // IN of relay module
static const uint8_t BUZZER_MODULE_PIN   = 9;   // 3-wire buzzer module I/O (Active LOW)
static const uint8_t BUZZER_2WIRE_PIN    = 8;   // 2-wire buzzer transistor drive (Active HIGH)

// -------- Timing
static const uint32_t EMG_BUZZER_MS      = 10000;  // 10 s buzzer before relay latch
static const uint32_t BUZZER_DURATION_MS = 30000;  // 'b' standalone auto-off

// =====================================================
// Relay control (Jumper H: HIGH = Relay Energized = ON)
// =====================================================
inline void relayON()  { digitalWrite(RELAY_PIN, HIGH); }
inline void relayOFF() { digitalWrite(RELAY_PIN, LOW);  }

// =====================================================
// Buzzer control
//   - 3-wire module on D9: Active LOW  (LOW = ON, HIGH = OFF)
//   - 2-wire buzzer on D8: Active HIGH (HIGH = transistor ON)
// =====================================================
inline void buzzerON() {
  digitalWrite(BUZZER_MODULE_PIN, LOW);
  digitalWrite(BUZZER_2WIRE_PIN, HIGH);
}

inline void buzzerOFF() {
  digitalWrite(BUZZER_MODULE_PIN, HIGH);
  digitalWrite(BUZZER_2WIRE_PIN, LOW);
}

// =====================================================
// State
// =====================================================
bool     emg_active        = false;   // 10 s buzzer countdown in progress
uint32_t emg_start         = 0;
bool     latched           = false;   // relay latched ON after EMG sequence
bool     buzzer_active     = false;   // standalone buzzer 'b' command
uint32_t buzzer_start_time = 0;

// =====================================================
void setup() {
  pinMode(RELAY_PIN,  OUTPUT);
  pinMode(BUZZER_MODULE_PIN, OUTPUT);
  pinMode(BUZZER_2WIRE_PIN, OUTPUT);

  relayOFF();   // Start safe: relay OFF (machine RUN via NC contact)
  buzzerOFF();

  delay(100);
  Serial.begin(115200);
  delay(300);

  Serial.println("READY");
  Serial.println("RELAY/BUZZER controller (1-Channel 5V 30A, Active HIGH)");
  Serial.println("Pins: RELAY=4 (set jumper H)  BUZZER_MODULE=9 (Active LOW)  BUZZER_2WIRE=8 (Active HIGH)");
  Serial.println("CMDS: R(emg) H(reset) r(relay-on) f(relay-off) b(buzz) s(buzz-stop)");
}

// =====================================================
void loop() {
  const uint32_t now = millis();

  // ---- Emergency sequence: buzzer 10s -> relay ON latched ----
  if (emg_active) {
    if (now - emg_start >= EMG_BUZZER_MS) {
      relayON();          // Stop machine (NC contact opens)
      delay(200);
      buzzerOFF();
      emg_active = false;
      latched    = true;
      Serial.println("EMG_SEQ: MACHINE STOPPED (Relay ON, latched)");
    }
  }

  // Reinforce latch every loop (in case something flips the pin)
  if (latched) {
    relayON();
  }

  // ---- Standalone buzzer auto-off (only when not in EMG seq) ----
  if (buzzer_active && !emg_active && buzzer_start_time > 0 &&
      (now - buzzer_start_time >= BUZZER_DURATION_MS)) {
    buzzerOFF();
    buzzer_active = false;
    Serial.println("BUZZER: AUTO-OFF (30s)");
  }

  // ---- Serial commands ----
  if (Serial.available()) {
    const char cmd = Serial.read();

    switch (cmd) {
      case 'R':  // Emergency sequence
        if (!emg_active && !latched) {
          emg_active        = true;
          emg_start         = now;
          buzzer_active     = true;
          buzzer_start_time = now;
          buzzerON();
          relayOFF();   // keep machine running during 10 s warning
          Serial.println("EMG_SEQ: STARTED (Buzzer 10s -> Relay ON)");
        } else {
          Serial.println("EMG_SEQ: ignored (already active or latched)");
        }
        break;

      case 'H':  // Full reset
      case 'h':
        emg_active    = false;
        latched       = false;
        buzzer_active = false;
        relayOFF();
        buzzerOFF();
        Serial.println("RESET: Relay OFF, Buzzer OFF, latch cleared");
        break;

      case 'r':  // Force relay ON (manual test)
        relayON();
        Serial.println("TEST: Relay ON (HIGH)");
        break;

      case 'f':  // Force relay OFF (manual test)
        relayOFF();
        latched = false;
        Serial.println("TEST: Relay OFF (LOW)");
        break;

      case 'b':  // Buzzer ON (auto-off 30s)
        buzzerON();
        buzzer_active     = true;
        buzzer_start_time = now;
        Serial.println("BUZZER: ON (30s)");
        break;

      case 's':  // Buzzer STOP
        buzzerOFF();
        buzzer_active = false;
        Serial.println("BUZZER: STOP");
        break;

      default:
        // ignore newlines / unknown chars silently
        break;
    }
  }
}
