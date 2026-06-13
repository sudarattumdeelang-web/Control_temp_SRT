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
static const uint8_t BUZZER_MODULE_PIN   = 9;   // 3-wire buzzer module (Active LOW)
static const uint8_t BUZZER_2WIRE_PIN    = 8;   // 2-wire buzzer transistor drive (Active HIGH)

static const uint8_t LED_RED_PIN         = 5;   // Red LED    — Emergency / Stop
static const uint8_t LED_YELLOW_PIN      = 6;   // Yellow LED — Warning (blink during EMG 10s)
static const uint8_t LED_GREEN_PIN       = 7;   // Green LED  — Normal operation

// -------- Timing
static const uint32_t EMG_BUZZER_MS      = 10000;  // 10 s buzzer before relay latch
static const uint32_t BUZZER_DURATION_MS = 30000;  // 'b' standalone auto-off
static const uint32_t YELLOW_BLINK_MS    = 500;    // Yellow LED blink interval during warning

// =====================================================
// LED warning helpers
// =====================================================
inline void ledRed(bool on)    { digitalWrite(LED_RED_PIN,    on ? HIGH : LOW); }
inline void ledYellow(bool on) { digitalWrite(LED_YELLOW_PIN, on ? HIGH : LOW); }
inline void ledGreen(bool on)  { digitalWrite(LED_GREEN_PIN,  on ? HIGH : LOW); }

inline void setNormalState()    { ledGreen(true);  ledYellow(false); ledRed(false); }
inline void setWarningState()   { ledGreen(false); ledYellow(true);  ledRed(false); }
inline void setEmergencyState() { ledGreen(false); ledYellow(false); ledRed(true);  }

// =====================================================
// Relay control (Jumper H: HIGH = Relay Energized = ON)
// =====================================================
inline void relayON()  { digitalWrite(RELAY_PIN, LOW); }
inline void relayOFF() { digitalWrite(RELAY_PIN, HIGH);  }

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
bool     emg_active         = false;
uint32_t emg_start          = 0;
bool     latched            = false;
bool     buzzer_active      = false;
uint32_t buzzer_start_time  = 0;

bool     yellow_state       = false;  // for blinking during EMG 10s
uint32_t yellow_last_toggle = 0;

// =====================================================
void setup() {
  pinMode(RELAY_PIN,         OUTPUT);
  pinMode(BUZZER_MODULE_PIN, OUTPUT);
  pinMode(BUZZER_2WIRE_PIN,  OUTPUT);
  pinMode(LED_RED_PIN,       OUTPUT);
  pinMode(LED_YELLOW_PIN,    OUTPUT);
  pinMode(LED_GREEN_PIN,     OUTPUT);

  relayOFF();
  buzzerOFF();
  setNormalState();   // Green ON at startup

  Serial.begin(115200);

  Serial.println("READY");
  Serial.println("Pins: RELAY=4  BUZZER_MOD=9(ActiveLOW)  BUZZER_2W=8(ActiveHIGH)");
  Serial.println("      LED_RED=5  LED_YELLOW=6  LED_GREEN=7");
  Serial.println("CMDS: R(emg) H(reset) r(relay-on) f(relay-off) b(buzz) s(buzz-stop)");
}

// =====================================================
void loop() {
  const uint32_t now = millis();

  // ---- Emergency sequence: Yellow blink + buzzer 10s -> relay ON + Red ----
  if (emg_active) {
    // Blink yellow every 500 ms
    if (now - yellow_last_toggle >= YELLOW_BLINK_MS) {
      yellow_state = !yellow_state;
      ledYellow(yellow_state);
      yellow_last_toggle = now;
    }

    if (now - emg_start >= EMG_BUZZER_MS) {
      relayON();
      delay(200);
      buzzerOFF();
      emg_active = false;
      latched    = true;
      setEmergencyState();   // Red ON
      Serial.println("EMG_SEQ: MACHINE STOPPED (Relay ON, latched)");
    }
  }

  // Reinforce latch
  if (latched) {
    relayON();
  }

  // ---- Standalone buzzer auto-off ----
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
          emg_active         = true;
          emg_start          = now;
          buzzer_active      = true;
          buzzer_start_time  = now;
          yellow_state       = true;
          yellow_last_toggle = now;
          buzzerON();
          relayOFF();
          ledGreen(false);
          ledYellow(true);
          ledRed(false);
          Serial.println("EMG_SEQ: STARTED (Yellow blink + Buzzer 10s -> Relay ON)");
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
        setNormalState();   // Green ON
        Serial.println("RESET: Relay OFF, Buzzer OFF, latch cleared");
        break;

      case 'r':
        relayON();
        Serial.println("TEST: Relay ON (HIGH)");
        break;

      case 'f':
        relayOFF();
        latched = false;
        Serial.println("TEST: Relay OFF (LOW)");
        break;

      case 'b':
        buzzerON();
        buzzer_active     = true;
        buzzer_start_time = now;
        Serial.println("BUZZER: ON (30s)");
        break;

      case 's':
        buzzerOFF();
        buzzer_active = false;
        Serial.println("BUZZER: STOP");
        break;

      default:
        break;
    }
  }
}