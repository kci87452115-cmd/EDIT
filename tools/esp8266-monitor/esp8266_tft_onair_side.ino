// NodeMCU v1.0(ESP8266) + AOKIN 2.0" ST7789V(240x320 세로) ON AIR 스튜디오 — 양옆 긴 미터 (C 스타일)
// - 화면 왼쪽 끝 AM, 오른쪽 끝 FM 세로 LED 미터 (24칸, 2.5dB 간격, 최고치 표시)
// - 가운데: 빨간 ON AIR(녹음 중 깜빡임), 큰 시·분, 초, 날짜, AM/FM 상태, dB·디스크
// - 녹음 PC rec_status.json 의 lvf(0.125초 단위 음량 80개)를 받아 흘려 보냄 → 빠르게 움직임
//   (lvf가 없는 예전 서버면 lv 0.25초 단위로 동작). 실제 방송보다 10~15초 늦음
// - 상태: REC(초록) / MUTE(노랑: 10초 내내 -50dB 아래) / WARN(노랑) / STOP(빨강) / OFF(회색)
// - 경고: AM·FM 중 OFF(또는 STOP)가 있으면 화면 전체가 빨강/검정으로 번쩍이고 아래에 "FM OFF" 등 표시
// - 배터리: ON AIR 오른쪽 4칸 아이콘 + % (A0, 560kΩ 또는 1MΩ). 너무 낮으면 잠자기로 배터리 보호
//
// 배선: VCC=3V3, GND=GND, SCL=D5, SDA=D7, RES=D4, DC=D2, CS=D0, BL=D1
// 라이브러리: Adafruit ST7735 and ST7789 Library, Adafruit GFX Library
// 보드: NodeMCU 1.0 (ESP-12E Module), CPU Frequency 160MHz 권장
// 녹음 PC: cd ~/edit && git pull   (상태 파일 설치: bash server/install-rec-status.sh AM 또는 FM)

#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>
#include <time.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>

// ===== 여기만 바꾸세요 =====
const char* WIFI_SSID = "MIROS";
const char* WIFI_PASS = "";                                          // 비밀번호 없으면 빈 칸
const char* AM_URL = "http://192.168.0.107/rec/rec_status.json";     // AM 녹음 PC
const char* FM_URL = "http://192.168.0.106/rec-fm/rec_status.json";  // FM 녹음 PC
const unsigned long CHECK_MS = 5000;    // 확인 간격 (서버는 10초마다 갱신)
const long OK_SEC   = 180;              // 마지막 기록 3분 이내면 정상
const long WARN_SEC = 600;              // 10분 이내면 WARN, 넘으면 STOP
const int  FAIL_MAX = 4;                // 연속 4번(20초) 응답 없으면 OFF
const unsigned long STALE_MS = 90000;   // 상태 파일 시각이 90초 넘게 그대로면 OFF (녹음 PC 상태 스크립트 멈춤)
const int  DB_FLOOR = -60;              // 미터 바닥 dB
const float FALL = 1.1;                 // 내려가는 속도 (칸/20ms). 클수록 빨리 떨어짐
const unsigned long PEAK_HOLD = 1000;   // 최고치 머무는 시간(ms)
const int  ROT = 0;                     // 세로 화면이 거꾸로면 2
const bool AIR_BLINK = true;            // 녹음 중 ON AIR 깜빡임
const unsigned long AIR_MS = 700;       // ON AIR 깜빡임 간격(ms)
const bool ALARM_FLASH = true;          // AM·FM이 OFF면 화면 전체를 빨강/검정으로 번쩍임
const bool ALARM_ON_STOP = true;        // STOP(녹음 멈춤)일 때도 번쩍임
const unsigned long ALARM_MS = 500;     // 번쩍임 간격(ms). 화면 전체를 다시 그려서 300보다 짧게는 비추천
// 배터리 (2S 리튬 8.4V → 강압 5V → Vin, 배터리+ ─ 1MΩ ─ A0)
const bool  BAT_ENABLE   = true;        // A0로 배터리 전압 표시
const float BAT_FULL_ADC = 13.2;        // 1MΩ 기준 (560kΩ이면 8.8). 테스터 값과 다르면: 13.2 × 테스터V ÷ 화면V
const int   BAT_CELLS    = 2;           // 직렬 셀 수 (8V대 = 2)
const float BAT_LOW_V    = 7.0;         // 이 아래면 BAT 빨강 깜빡임 (셀당 3.5V)
const float BAT_CUT_V    = 6.6;         // 이 아래가 30초 계속되면 화면·Wi-Fi 끄고 잠자기 (셀당 3.3V, 배터리 보호)
// ===========================

#define TFT_CS   16   // D0
#define TFT_DC    4   // D2
#define TFT_RST   2   // D4
#define TFT_BL    5   // D1

Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);

const int W = 240, H = 320;
uint16_t BG = ST77XX_BLACK;            // 바탕색 (경고 때 빨강과 번갈아 바뀜)
const uint16_t C_FLASH = 0xC060;        // 경고 번쩍임 빨강
const uint16_t C_GRAY = 0x7BEF;
const uint16_t C_DARK = 0x18E3;         // 꺼진 LED 칸
const uint16_t C_GRN  = 0x3EAB;
const uint16_t C_YEL  = 0xFE87;
const uint16_t C_RED  = 0xF9C6;
const uint16_t C_DATE = 0x369F;         // 날짜 하늘색
const uint16_t C_AIR  = 0xF8A2;         // ON AIR 켜짐
const uint16_t C_AIR0 = 0x4841;         // ON AIR 꺼짐
const uint16_t C_AIRT = 0x7186;
const char* WDAY[] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};

enum { ST_WAIT, ST_REC, ST_MUTE, ST_WARN, ST_STOP, ST_OFF };


// 미터 모양: 24칸, 칸 간격 12px(높이 10px), 맨 아래 y=302
const int NSEG = 24, SEG_STEP = 12, SEG_H = 10, METER_W = 36, METER_BASE = 302;
const int QMAX = 128;

struct Rec {
  const char* label;
  const char* url;
  int  mx;                                   // 미터 왼쪽 x
  int  pillY;                                // 가운데 상태 칸 y
  int  state = ST_WAIT, shownState = -1, fails = 0;
  long age = -1, size = 0, rr = 0, rtl = 0, disk = 0, db = -90, mute = 0;
  String srvTime;
  unsigned long lastNew = 0;                // 상태 파일 시각이 마지막으로 바뀐 때
  int  q[QMAX]; int qlen = 0;
  unsigned long stepBase = 125;              // 자료 간격 (lvf 125ms / lv 250ms)
  float lvl = 0; int target = 0;
  int  shownLit = -1, peak = 0, shownPeak = -1; unsigned long peakAt = 0;
};

Rec recs[2] = { {"AM", AM_URL, 6, 220}, {"FM", FM_URL, 198, 246} };

float batV = -1;                              // 배터리 전압 (-1: 연결 안 됨)
// 주의: Arduino IDE는 첫 함수 앞에 함수 선언을 자동으로 넣으므로, 모든 함수는 struct Rec 아래에 둔다
bool batIcon() { return BAT_ENABLE && batV >= 0; }

int  lastSecShown = -1, lastMinShown = -1, airShown = -1;
unsigned long lastCheck = 0, lastStep[2] = {0, 0}, lastTick = 0, lastBlink = 0;
bool blinkOn = true;
bool flashOn = false, alarmWas = false;
unsigned long lastFlash = 0;

// ---------- 그리기 도우미 ----------
void textAt(int x, int y, const char* s, uint8_t size, uint16_t fg, uint16_t bg) {
  tft.setTextSize(size);
  tft.setTextColor(fg, bg);
  tft.setCursor(x, y);
  tft.print(s);
}

void textCenter(int cx, int y, const char* s, uint8_t size, uint16_t fg, uint16_t bg) {
  textAt(cx - (int)strlen(s) * 3 * size, y, s, size, fg, bg);
}

uint16_t stateColor(int st) {
  switch (st) {
    case ST_REC:  return C_GRN;
    case ST_MUTE: return C_YEL;
    case ST_WARN: return C_YEL;
    case ST_STOP: return C_RED;
    case ST_OFF:  return C_GRAY;
    default:      return 0xFD20;
  }
}

uint16_t stateBg(int st) {                   // 상태 칸 바탕 (어둡게)
  switch (st) {
    case ST_REC:  return 0x0142;
    case ST_MUTE:
    case ST_WARN: return 0x2100;
    case ST_STOP: return 0x3800;
    default:      return 0x1082;
  }
}

const char* stateText(int st) {
  switch (st) {
    case ST_REC:  return "REC";
    case ST_MUTE: return "MUTE";
    case ST_WARN: return "WARN";
    case ST_STOP: return "STOP";
    case ST_OFF:  return "OFF";
    default:      return "...";
  }
}

bool recording(const Rec& r) { return r.state == ST_REC || r.state == ST_MUTE; }

int dbToSeg(int db) {
  if (db <= DB_FLOOR) return 0;
  if (db >= 0) return NSEG;
  return (long)(db - DB_FLOOR) * NSEG / (-DB_FLOOR);
}

uint16_t segColor(int i) { return i < 15 ? C_GRN : (i < 20 ? C_YEL : C_RED); }  // 아래 15 초록, 5 노랑, 위 4 빨강
int segY(int i) { return METER_BASE - (i + 1) * SEG_STEP + (SEG_STEP - SEG_H); }

// ---------- ON AIR ----------
void drawOnAir(int mode) {
  if (mode == airShown) return;
  airShown = mode;
  uint16_t bg = mode ? C_AIR : C_AIR0;
  if (batIcon()) {                             // 배터리 아이콘이 있으면 ON AIR를 줄여 오른쪽에 자리
    tft.fillRoundRect(52, 8, 96, 32, 7, bg);
    textAt(64, 16, "ON AIR", 2, mode ? ST77XX_WHITE : C_AIRT, bg);
  } else {
    tft.fillRoundRect(52, 8, 136, 32, 7, bg);
    textAt(84, 16, "ON AIR", 2, mode ? ST77XX_WHITE : C_AIRT, bg);
  }
}

void updateOnAir() {
  int n = recording(recs[0]) + recording(recs[1]);
  if (n == 0) { drawOnAir(0); return; }
  drawOnAir(AIR_BLINK ? blinkOn : 1);
}

// ---------- 미터 ----------
void drawSegs(Rec& r) {
  int lit = recording(r) ? (int)(r.lvl + 0.5f) : 0;
  int pk  = recording(r) ? r.peak : 0;
  if (lit == r.shownLit && pk == r.shownPeak) return;
  for (int i = 0; i < NSEG; i++) {
    bool on = i < lit, wasOn = i < r.shownLit;
    bool isPeak = (pk > 0 && i == pk - 1), wasPeak = (r.shownPeak > 0 && i == r.shownPeak - 1);
    if (r.shownLit >= 0 && on == wasOn && isPeak == wasPeak) continue;
    tft.fillRect(r.mx, segY(i), METER_W, SEG_H, on ? segColor(i) : (isPeak ? ST77XX_WHITE : C_DARK));
  }
  r.shownLit = lit;
  r.shownPeak = pk;
}

// 가운데 상태 칸: "AM  REC"
void drawPill(Rec& r, bool on) {
  uint16_t bg = stateBg(r.state);
  bool blink = !(r.state == ST_REC || r.state == ST_WAIT);
  if (r.state != r.shownState) {
    r.shownState = r.state;
    tft.fillRoundRect(56, r.pillY, 128, 22, 4, bg);
    r.shownLit = -1;                         // 미터도 다시
  }
  char b[12];
  snprintf(b, sizeof(b), "%s %-4s", r.label, stateText(r.state));
  textAt(66, r.pillY + 3, b, 2, (on || !blink) ? stateColor(r.state) : bg, bg);
}

bool alarmActive() {
  if (!ALARM_FLASH) return false;
  for (auto& r : recs)
    if (r.state == ST_OFF || (ALARM_ON_STOP && r.state == ST_STOP)) return true;
  return false;
}

void drawWarn() {                            // 경고 문구: "FM OFF", "AM STOP", "AM FM OFF", "NO WIFI"
  char b[24] = "";
  if (WiFi.status() != WL_CONNECTED) strcpy(b, "NO WIFI ");
  bool same = recs[0].state == recs[1].state;
  for (auto& r : recs) {
    bool bad = r.state == ST_OFF || (ALARM_ON_STOP && r.state == ST_STOP);
    if (!bad || b[0] == 'N') continue;
    if (same) { strcat(b, r.label); strcat(b, " "); }
    else { strcat(b, r.label); strcat(b, " "); strcat(b, stateText(r.state)); strcat(b, " "); }
  }
  if (same && b[0] != 'N') strcat(b, stateText(recs[0].state));
  int n = strlen(b);
  while (n > 0 && b[n - 1] == ' ') b[--n] = 0;          // 끝 공백 지우기
  tft.fillRect(46, 272, 148, 20, BG);                    // 양옆 미터(x 6~42, 198~234)와 겹치지 않는 자리
  if (n <= 12) textCenter(120, 274, b, 2, flashOn ? ST77XX_WHITE : C_RED, BG);
  else         textCenter(120, 278, b, 1, flashOn ? ST77XX_WHITE : C_RED, BG);
}

void drawInfo() {                            // 아래 작은 글씨: dB · 디스크 · SDR/녹음 프로그램
  if (alarmActive()) { drawWarn(); return; }
  char b[24];
  for (int k = 0; k < 2; k++) {
    Rec& r = recs[k];
    if (r.state == ST_OFF || r.state == ST_WAIT) snprintf(b, sizeof(b), "%s  no response  ", r.label);
    else snprintf(b, sizeof(b), "%s%4lddB D%2ld%% %s%s ", r.label, r.db, r.disk, r.rtl ? "S" : "-", r.rr ? "P" : "-");
    bool bad = r.disk >= 90 || ((r.state != ST_OFF && r.state != ST_WAIT) && (!r.rtl || !r.rr));
    textCenter(120, 274 + k * 10, b, 1, bad ? C_RED : C_GRAY, BG);
  }
}

void stepLevel(Rec& r) {
  if (!recording(r)) { r.target = 0; return; }
  if (r.qlen == 0) return;
  int v = r.q[0];
  for (int i = 1; i < r.qlen; i++) r.q[i - 1] = r.q[i];
  r.qlen--;
  r.target = dbToSeg(v);
}

void tickMeter(Rec& r) {                     // 20ms마다: 오를 땐 바로, 내릴 땐 FALL 만큼씩
  if (r.target >= r.lvl) r.lvl = r.target;
  else r.lvl = max((float)r.target, r.lvl - FALL);
  unsigned long now = millis();
  int cur = (int)(r.lvl + 0.5f);
  if (cur >= r.peak) { r.peak = cur; r.peakAt = now; }
  else if (now - r.peakAt > PEAK_HOLD && r.peak > 0) { r.peak--; r.peakAt = now - PEAK_HOLD + 60; }
  drawSegs(r);
}

// ---------- JSON 간단 읽기 ----------
long jnum(const String& s, const char* key) {
  String k = String("\"") + key + "\":";
  int i = s.indexOf(k);
  if (i < 0) return -1;
  return s.substring(i + k.length()).toInt();
}

String jstr(const String& s, const char* key) {
  String k = String("\"") + key + "\":\"";
  int i = s.indexOf(k);
  if (i < 0) return "";
  int st = i + k.length();
  int en = s.indexOf('"', st);
  return en < 0 ? "" : s.substring(st, en);
}

int jarr(const String& s, const char* key, int* out, int maxn) {
  String k = String("\"") + key + "\":[";
  int i = s.indexOf(k);
  if (i < 0) return 0;
  i += k.length();
  int n = 0;
  while (n < maxn && i < (int)s.length() && s[i] != ']') {
    out[n++] = s.substring(i).toInt();
    int c = s.indexOf(',', i), e = s.indexOf(']', i);
    if (c < 0 || (e >= 0 && e < c)) break;
    i = c + 1;
  }
  return n;
}

void fetch(Rec& r) {
  bool ok = false;
  if (WiFi.status() == WL_CONNECTED) {
    WiFiClient client;
    HTTPClient http;
    http.setTimeout(1200);              // 사내망은 보통 수십 ms 안에 응답
    if (http.begin(client, r.url)) {
      if (http.GET() == 200) {
        String body = http.getString();
        if (body.indexOf("\"age\"") >= 0) {
          ok = true; r.fails = 0;
          r.age  = jnum(body, "age");
          r.size = jnum(body, "size");
          r.rr   = jnum(body, "rr");
          r.rtl  = jnum(body, "rtl");
          r.disk = jnum(body, "disk");
          r.db   = jnum(body, "db");
          r.mute = jnum(body, "mute");
          String t = jstr(body, "time");
          if (t != r.srvTime) {                       // 새 자료일 때만 음량을 줄에 넣음
            r.srvTime = t; r.lastNew = millis();
            static int lv[96];
            int n = jarr(body, "lvf", lv, 96);        // 0.125초 단위
            r.stepBase = 125;
            if (n == 0) { n = jarr(body, "lv", lv, 48); r.stepBase = 250; }   // 예전 서버
            if (r.qlen + n > QMAX) {
              int drop = r.qlen + n - QMAX;
              for (int i = drop; i < r.qlen; i++) r.q[i - drop] = r.q[i];
              r.qlen -= drop;
            }
            for (int i = 0; i < n; i++) r.q[r.qlen++] = lv[i];
          }
        }
      }
      http.end();
    }
  }
  if (ok && r.lastNew && millis() - r.lastNew > STALE_MS) ok = false, r.fails = FAIL_MAX;   // 자료가 더 이상 안 바뀜
  if (!ok) {
    if (++r.fails >= FAIL_MAX) r.state = ST_OFF; else return;
  } else if (r.age > WARN_SEC)                       r.state = ST_STOP;
  else if (r.age > OK_SEC || !r.rtl || !r.rr)        r.state = ST_WARN;
  else if (r.mute == 1)                              r.state = ST_MUTE;
  else                                               r.state = ST_REC;
  Serial.printf("%s ok=%d age=%ld db=%ld q=%d step=%lu state=%d\n", r.label, ok, r.age, r.db, r.qlen, r.stepBase, r.state);
  drawPill(r, true);
  drawSegs(r);
  drawInfo();
}

// ---------- 배터리 ----------
int   batLowCount = 0;

float readBatteryRaw() {
  long sum = 0;
  for (int i = 0; i < 16; i++) { sum += analogRead(A0); delay(1); }
  return sum / 16.0f / 1023.0f * BAT_FULL_ADC;
}

int batteryPercent(float v) {                 // 리튬 셀 전압 → 잔량 % (대략, 쓰는 중 전압 기준)
  const float V[] = {3.30, 3.50, 3.60, 3.70, 3.75, 3.85, 4.00, 4.20};
  const int   P[] = {   0,    5,   15,   30,   40,   60,   80,  100};
  v /= BAT_CELLS;
  if (v <= V[0]) return 0;
  for (int i = 1; i < 8; i++)
    if (v <= V[i]) return P[i - 1] + (v - V[i - 1]) / (V[i] - V[i - 1]) * (P[i] - P[i - 1]);
  return 100;
}

void batterySleep() {                          // 배터리 보호: 알리고 끄기 (RST 버튼이나 전원 다시 넣으면 켜짐)
  BG = ST77XX_BLACK;
  tft.fillScreen(BG);
  textCenter(120, 120, "BATTERY", 3, C_RED, BG);
  textCenter(120, 150, "LOW", 3, C_RED, BG);
  char b[16]; snprintf(b, sizeof(b), "%.2fV", batV);
  textCenter(120, 190, b, 2, ST77XX_WHITE, BG);
  textCenter(120, 220, "charge & reset", 1, C_GRAY, BG);
  delay(5000);
  digitalWrite(TFT_BL, LOW);
  tft.enableSleep(true);
  WiFi.mode(WIFI_OFF);
  ESP.deepSleep(0);                            // 무기한 잠자기
}

void updateBattery() {                         // 10초마다
  if (!BAT_ENABLE) return;
  float v = readBatteryRaw();
  if (v < 3.0f) { batV = -1; batLowCount = 0; return; }       // A0에 아무것도 없음
  batV = (batV < 0) ? v : batV * 0.7f + v * 0.3f;              // 출렁임 줄이기
  if (batV < BAT_CUT_V) { if (++batLowCount >= 3) batterySleep(); }
  else batLowCount = 0;
}

void drawBattery(bool on) {                    // ON AIR 오른쪽: 4칸 배터리 아이콘 + %
  if (!batIcon()) return;
  int pct = batteryPercent(batV);
  uint16_t c = batV < BAT_LOW_V ? C_RED : (pct <= 15 ? C_YEL : C_GRN);
  if (BG != ST77XX_BLACK && c == C_RED) c = ST77XX_WHITE;     // 경고 번쩍임(빨강 바탕) 중에도 보이게
  tft.fillRect(152, 8, 40, 34, BG);
  if (!on && batV < BAT_LOW_V) return;                         // 부족하면 깜빡임
  tft.drawRect(154, 12, 30, 16, c);
  tft.drawRect(155, 13, 28, 14, c);
  tft.fillRect(184, 17, 3, 6, c);                              // 꼭지
  int n = (pct + 24) / 25;                                     // 1~25% 1칸 ... 76~100% 4칸
  for (int i = 0; i < 4; i++) tft.fillRect(157 + i * 7, 15, 5, 10, i < n ? c : C_DARK);
  char b[8]; snprintf(b, sizeof(b), "%d%%", pct);
  textCenter(169, 32, b, 1, c, BG);
}

// ---------- 시계 ----------
void redrawAll();

void drawClock() {
  time_t now = time(nullptr);
  char buf[24];
  if (now < 100000) {
    textCenter(120, 48, "--", 7, ST77XX_WHITE, BG);
    textCenter(120, 110, "--", 7, ST77XX_WHITE, BG);
    return;
  }
  struct tm t;
  localtime_r(&now, &t);
  if (t.tm_sec == lastSecShown) return;
  bool first = lastSecShown < 0;
  lastSecShown = t.tm_sec;
  if (first || t.tm_min != lastMinShown) {          // 시·분은 바뀔 때만 (큰 글자라 느림, 0초를 놓쳐도 갱신)
    lastMinShown = t.tm_min;
    snprintf(buf, sizeof(buf), "%02d", t.tm_hour);  textCenter(120, 48, buf, 7, ST77XX_WHITE, BG);
    snprintf(buf, sizeof(buf), "%02d", t.tm_min);   textCenter(120, 110, buf, 7, ST77XX_WHITE, BG);
    snprintf(buf, sizeof(buf), "%02d-%02d %s", t.tm_mon + 1, t.tm_mday, WDAY[t.tm_wday]);
    textCenter(120, 198, buf, 2, C_DATE, BG);              // 월-일 요일 (2배 크기)
  }
  snprintf(buf, sizeof(buf), "%02d", t.tm_sec);
  textCenter(120, 170, buf, 3, C_YEL, BG);
  if (first || t.tm_sec % 10 == 0) {
    if (WiFi.status() == WL_CONNECTED) snprintf(buf, sizeof(buf), "WiFi%4ld", (long)WiFi.RSSI());
    else snprintf(buf, sizeof(buf), "NO WiFi ");
    uint16_t wc = WiFi.status() == WL_CONNECTED ? C_GRAY : (BG == ST77XX_BLACK ? C_RED : ST77XX_WHITE);
    textCenter(120, 308, buf, 1, wc, BG);
    if (!first) {
      bool had = batIcon();
      updateBattery();
      if (had != batIcon()) { redrawAll(); return; }          // 배터리 연결/분리 → ON AIR 폭 바뀜
    }
    drawBattery(true);
  }
}

// 화면 전체 다시 그리기 (경고 번쩍임 때 바탕색을 바꿔서)
void redrawAll() {
  tft.fillScreen(BG);
  airShown = -1;
  updateOnAir();
  textCenter(24, 308, "AM", 1, ST77XX_WHITE, BG);
  textCenter(216, 308, "FM", 1, ST77XX_WHITE, BG);
  lastSecShown = -1; lastMinShown = -1;
  drawClock();
  for (auto& r : recs) { r.shownState = -1; r.shownLit = -1; r.shownPeak = -1; drawPill(r, true); drawSegs(r); }
  if (!alarmActive()) tft.fillRect(46, 272, 148, 20, BG);
  drawInfo();
}

// ---------- 시작 ----------
void setup() {
  Serial.begin(115200);
  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, HIGH);

  tft.init(240, 320);
  tft.setRotation(ROT);
  tft.fillScreen(BG);
  textAt(20, 130, "WiFi connecting", 2, ST77XX_WHITE, BG);
  textAt(20, 154, WIFI_SSID, 2, C_YEL, BG);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    tft.fillRect(20 + (i % 20) * 10, 180, 6, 6, (i / 20) % 2 ? BG : ST77XX_WHITE);
  }
  configTime(9 * 3600, 0, "pool.ntp.org", "time.google.com", "kr.pool.ntp.org");

  updateBattery();
  tft.fillScreen(BG);
  drawOnAir(0);
  textCenter(24, 308, "AM", 1, ST77XX_WHITE, BG);
  textCenter(216, 308, "FM", 1, ST77XX_WHITE, BG);
  for (auto& r : recs) { drawPill(r, true); drawSegs(r); }
  drawInfo();
  lastCheck = millis() - CHECK_MS + 1000;
}

void loop() {
  unsigned long now = millis();
  drawClock();

  if (now - lastCheck >= CHECK_MS) {
    lastCheck = now;
    for (auto& r : recs) { fetch(r); drawClock(); }
  }

  // 음량 흘리기: 쌓인 양에 따라 조금 빠르게/느리게 (끊김 없이)
  for (int k = 0; k < 2; k++) {
    Rec& r = recs[k];
    int perBatch = 10000 / r.stepBase;         // 10초에 들어오는 개수 (80 또는 40)
    unsigned long ms = r.qlen > perBatch * 3 / 4 ? r.stepBase * 4 / 5
                     : (r.qlen < 6 ? r.stepBase * 6 / 5 : r.stepBase);
    if (now - lastStep[k] >= ms) { lastStep[k] = now; stepLevel(r); }
  }

  if (now - lastTick >= 20) { lastTick = now; for (auto& r : recs) tickMeter(r); }

  // 경고: 화면 전체 빨강/검정 번쩍임
  bool alarm = alarmActive();
  if (alarm && now - lastFlash >= ALARM_MS) {
    lastFlash = now;
    flashOn = !flashOn;
    BG = flashOn ? C_FLASH : ST77XX_BLACK;
    redrawAll();
  } else if (!alarm && alarmWas) {           // 경고가 끝나면 원래 화면으로
    flashOn = false;
    BG = ST77XX_BLACK;
    redrawAll();
  }
  alarmWas = alarm;

  if (now - lastBlink >= AIR_MS) {
    lastBlink = now;
    blinkOn = !blinkOn;
    updateOnAir();
    for (auto& r : recs) if (r.state != ST_WAIT && r.state != ST_REC) drawPill(r, blinkOn);
    if (batV >= 0 && batV < BAT_LOW_V) drawBattery(blinkOn);
  }

  delay(1);
}
