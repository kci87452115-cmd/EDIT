// NodeMCU v1.0(ESP8266) + AOKIN 2.0" ST7789V(240x320 세로) ON AIR 스튜디오 화면
// - 위: 빨간 ON AIR 표시 (녹음 중이면 깜빡임, AM·FM 둘 다 멈추면 꺼짐)
// - 가운데: 큰 시계(인터넷 시간, 한국시간)와 날짜
// - 아래: AM·FM 세로 LED 레벨 미터 (15칸, 4dB 간격, 최고치 표시)
//   녹음 PC의 rec_status.json에서 최근 10초 음량(0.25초 단위 40개)을 받아 흘려 보냄 (실제보다 10~15초 늦음)
// - 상태: REC(초록) / MUTE(노랑: 10초 내내 -50dB 아래) / WARN(노랑) / STOP(빨강) / OFF(회색)
//
// 배선: VCC=3V3, GND=GND, SCL=D5, SDA=D7, RES=D4, DC=D2, CS=D0, BL=D1
// 라이브러리: Adafruit ST7735 and ST7789 Library, Adafruit GFX Library
// 보드: NodeMCU 1.0 (ESP-12E Module)
// 녹음 PC: cd ~/edit && git pull && bash server/install-rec-status.sh AM (FM PC는 FM)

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
const int  DB_FLOOR = -60;              // 미터 바닥 dB (15칸 x 4dB)
const int  ROT = 0;                     // 세로 화면이 거꾸로면 2
const bool AIR_BLINK = true;            // true: 녹음 중이면 ON AIR 깜빡임, false: 계속 켜짐
const unsigned long AIR_MS = 700;       // ON AIR 깜빡임 간격(ms)
// ===========================

#define TFT_CS   16   // D0
#define TFT_DC    4   // D2
#define TFT_RST   2   // D4
#define TFT_BL    5   // D1

Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);

const int W = 240, H = 320;
const uint16_t BG     = ST77XX_BLACK;
const uint16_t C_GRAY = 0x7BEF;
const uint16_t C_DARK = 0x18E3;         // 꺼진 LED 칸
const uint16_t C_GRN  = 0x3EAB;
const uint16_t C_YEL  = 0xFE87;
const uint16_t C_RED  = 0xF9C6;
const uint16_t C_AIR  = 0xF8A2;         // ON AIR 켜짐
const uint16_t C_AIR0 = 0x4841;         // ON AIR 꺼짐 (어두운 빨강)
const uint16_t C_AIRT = 0x7186;         // 꺼졌을 때 글자
const char* WDAY[] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};

enum { ST_WAIT, ST_REC, ST_MUTE, ST_WARN, ST_STOP, ST_OFF };

// 세로 미터 모양
const int NSEG = 15, SEG_STEP = 10, SEG_H = 8, METER_W = 54;
const int METER_BASE = 286;             // 맨 아래 칸의 아래쪽 y
const int QMAX = 64;

struct Rec {
  const char* label;
  const char* url;
  int  x;                                    // 칸 왼쪽
  int  state = ST_WAIT, shownState = -1, fails = 0;
  long age = -1, size = 0, rr = 0, rtl = 0, disk = 0, db = -90, mute = 0;
  String srvTime;
  unsigned long lastNew = 0;                // 상태 파일 시각이 마지막으로 바뀐 때
  int  q[QMAX]; int qlen = 0;                // 앞으로 흘려 보낼 음량(dB)
  float lvl = 0;                             // 지금 켜진 칸 수 (부드럽게 내려감)
  int  target = 0;                           // 목표 칸 수
  int  shownLit = -1;                        // 마지막으로 그린 켜진 칸 수
  int  peak = 0, shownPeak = -1; unsigned long peakAt = 0;
};

Rec recs[2] = { {"AM", AM_URL, 8}, {"FM", FM_URL, 124} };

int  lastSecShown = -1, airShown = -1;
unsigned long lastCheck = 0, lastStep = 0, lastTick = 0, lastBlink = 0;
bool blinkOn = true;

// ---------- 그리기 도우미 ----------
void textAt(int x, int y, const char* s, uint8_t size, uint16_t fg, uint16_t bg) {
  tft.setTextSize(size);
  tft.setTextColor(fg, bg);
  tft.setCursor(x, y);
  tft.print(s);
}

void textCenter(int y, const char* s, uint8_t size, uint16_t fg, uint16_t bg) {
  textAt((W - (int)strlen(s) * 6 * size) / 2, y, s, size, fg, bg);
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

const char* stateText(int st) {
  switch (st) {
    case ST_REC:  return " REC";
    case ST_MUTE: return "MUTE";
    case ST_WARN: return "WARN";
    case ST_STOP: return "STOP";
    case ST_OFF:  return " OFF";
    default:      return " ...";
  }
}

bool recording(const Rec& r) { return r.state == ST_REC || r.state == ST_MUTE; }

int dbToSeg(int db) {
  if (db <= DB_FLOOR) return 0;
  if (db >= 0) return NSEG;
  return (long)(db - DB_FLOOR) * NSEG / (-DB_FLOOR);
}

uint16_t segColor(int i) { return i < 9 ? C_GRN : (i < 12 ? C_YEL : C_RED); }   // 아래 9칸 초록, 3칸 노랑, 위 3칸 빨강

int segY(int i) { return METER_BASE - (i + 1) * SEG_STEP + (SEG_STEP - SEG_H); }

// ---------- ON AIR ----------
void drawOnAir(int mode) {          // 0: 꺼짐, 1: 켜짐
  if (mode == airShown) return;
  airShown = mode;
  uint16_t bg = mode ? C_AIR : C_AIR0;
  tft.fillRoundRect(30, 6, 180, 40, 8, bg);
  textAt(66, 14, "ON AIR", 3, mode ? ST77XX_WHITE : C_AIRT, bg);
}

void updateOnAir() {
  int n = recording(recs[0]) + recording(recs[1]);
  if (n == 0) { drawOnAir(0); return; }     // 둘 다 멈춤: 꺼짐
  if (AIR_BLINK) drawOnAir(blinkOn);        // 녹음 중: 빨간 ON AIR 깜빡임
  else drawOnAir(1);
}

// ---------- 미터 ----------
void drawScale(Rec& r) {                    // 미터 오른쪽 dB 눈금
  char b[6];
  for (int k = 0; k <= 5; k++) {
    int y = METER_BASE - (NSEG - 3 * k) * SEG_STEP;
    snprintf(b, sizeof(b), "%d", -12 * k);
    textAt(r.x + METER_W + 6, y - 3, b, 1, C_GRAY, BG);
  }
}

void drawSegs(Rec& r) {
  int lit = recording(r) ? (int)(r.lvl + 0.5f) : 0;
  int pk  = recording(r) ? r.peak : 0;
  if (lit == r.shownLit && pk == r.shownPeak) return;
  for (int i = 0; i < NSEG; i++) {
    bool on = i < lit;
    bool wasOn = i < r.shownLit;
    bool isPeak = (pk > 0 && i == pk - 1), wasPeak = (r.shownPeak > 0 && i == r.shownPeak - 1);
    if (r.shownLit >= 0 && on == wasOn && isPeak == wasPeak) continue;
    uint16_t c = on ? segColor(i) : (isPeak ? ST77XX_WHITE : C_DARK);
    tft.fillRect(r.x, segY(i), METER_W, SEG_H, c);
  }
  r.shownLit = lit;
  r.shownPeak = pk;
}

void drawTitle(Rec& r, bool on) {
  textAt(r.x, 108, r.label, 3, ST77XX_WHITE, BG);
  bool blink = (r.state == ST_STOP || r.state == ST_OFF || r.state == ST_MUTE || r.state == ST_WARN);
  textAt(r.x + 50, 112, stateText(r.state), 2, (on || !blink) ? stateColor(r.state) : BG, BG);
}

void drawInfo(Rec& r) {
  char line[20];
  if (r.state == ST_OFF || r.state == ST_WAIT) {
    textAt(r.x, 292, r.state == ST_OFF ? "NO RESPONSE " : "CONNECTING  ", 1, C_GRAY, BG);
    textAt(r.x, 302, "            ", 1, BG, BG);
    return;
  }
  snprintf(line, sizeof(line), "%4lddB %4ldM ", r.db, r.size / 1048576L);
  textAt(r.x, 292, line, 1, C_GRAY, BG);
  snprintf(line, sizeof(line), "D%2ld%% SDR%s P%s", r.disk, r.rtl ? "+" : "-", r.rr ? "+" : "-");
  textAt(r.x, 302, line, 1, (r.rtl && r.rr && r.disk < 90) ? C_GRAY : C_RED, BG);
}

void drawColumn(Rec& r) {
  if (r.state != r.shownState) {
    r.shownState = r.state;
    tft.fillRect(r.x + 48, 108, 64, 24, BG);
    r.shownLit = -1;                         // 미터 전부 다시
  }
  drawTitle(r, true);
  drawSegs(r);
  drawInfo(r);
}

// 0.25초마다 다음 음량을 목표로
void stepLevel(Rec& r) {
  if (!recording(r)) { r.target = 0; return; }
  if (r.qlen == 0) return;
  int v = r.q[0];
  for (int i = 1; i < r.qlen; i++) r.q[i - 1] = r.q[i];
  r.qlen--;
  r.target = dbToSeg(v);
}

// 40ms마다: 올라갈 때는 바로, 내려갈 때는 천천히 (VU 미터처럼)
void tickMeter(Rec& r) {
  if (r.target >= r.lvl) r.lvl = r.target;
  else r.lvl = max((float)r.target, r.lvl - 0.45f);
  unsigned long now = millis();
  int cur = (int)(r.lvl + 0.5f);
  if (cur >= r.peak) { r.peak = cur; r.peakAt = now; }
  else if (now - r.peakAt > 1500 && r.peak > 0) { r.peak--; r.peakAt = now - 1400; }   // 1.5초 머문 뒤 한 칸씩 내려감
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
            int lv[48];
            int n = jarr(body, "lv", lv, 48);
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
  Serial.printf("%s ok=%d age=%ld db=%ld q=%d state=%d\n", r.label, ok, r.age, r.db, r.qlen, r.state);
  drawColumn(r);
}

// ---------- 시계 ----------
void drawClock() {
  time_t now = time(nullptr);
  if (now < 100000) { textAt(24, 56, "--:--:--", 4, ST77XX_WHITE, BG); return; }
  struct tm t;
  localtime_r(&now, &t);
  if (t.tm_sec == lastSecShown) return;
  bool first = lastSecShown < 0;
  lastSecShown = t.tm_sec;
  char buf[24];
  snprintf(buf, sizeof(buf), "%02d:%02d:%02d", t.tm_hour, t.tm_min, t.tm_sec);
  textAt(24, 56, buf, 4, ST77XX_WHITE, BG);
  if (first || t.tm_sec % 10 == 0) {
    snprintf(buf, sizeof(buf), "%04d-%02d-%02d %s", t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, WDAY[t.tm_wday]);
    textCenter(92, buf, 1, C_GRAY, BG);
    if (WiFi.status() == WL_CONNECTED) snprintf(buf, sizeof(buf), "WiFi %4lddBm", (long)WiFi.RSSI());
    else snprintf(buf, sizeof(buf), "WiFi LOST   ");
    textCenter(312, buf, 1, WiFi.status() == WL_CONNECTED ? C_GRAY : C_RED, BG);
  }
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

  tft.fillScreen(BG);
  drawOnAir(0);
  tft.drawFastVLine(W / 2, 108, 200, C_DARK);       // 가운데 구분선
  for (auto& r : recs) { drawScale(r); drawColumn(r); }
  lastCheck = millis() - CHECK_MS + 1000;
}

void loop() {
  unsigned long now = millis();
  drawClock();

  if (now - lastCheck >= CHECK_MS) {
    lastCheck = now;
    for (auto& r : recs) { fetch(r); drawClock(); }
  }

  // 음량 흘리기: 줄이 많이 쌓이면 조금 빨리, 적으면 조금 천천히
  int qmax = max(recs[0].qlen, recs[1].qlen);
  unsigned long stepMs = qmax > 30 ? 200 : (qmax < 8 ? 300 : 250);
  if (now - lastStep >= stepMs) { lastStep = now; for (auto& r : recs) stepLevel(r); }

  if (now - lastTick >= 40) { lastTick = now; for (auto& r : recs) tickMeter(r); }

  if (now - lastBlink >= AIR_MS) {
    lastBlink = now;
    blinkOn = !blinkOn;
    updateOnAir();
    for (auto& r : recs) if (r.state != ST_WAIT && r.state != ST_REC) drawTitle(r, blinkOn);
  }

  delay(2);
}
