// NodeMCU v1.0(ESP8266) + AOKIN 2.0" ST7789V(240x320 세로) AM/FM 레벨 미터 모니터
// - 녹음 PC의 rec_status.json(10초마다 갱신)에서 최근 10초 음량(0.25초 단위 40개)을 받아
//   막대 24개가 흘러가듯 보여 준다 (실제 방송보다 10~15초 늦음)
// - 상태: REC(초록) / MUTE(노랑: 10초 내내 -50dB 아래, 무음) / WARN / STOP(빨강) / OFF(회색)
// - 위쪽 큰 시계(인터넷 시간, 한국시간)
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
const int  DB_FLOOR = -60;              // 막대 바닥 (이 값 이하는 0)
const int  ROT = 0;                     // 세로 화면이 거꾸로면 2
// ===========================

#define TFT_CS   16   // D0
#define TFT_DC    4   // D2
#define TFT_RST   2   // D4
#define TFT_BL    5   // D1

Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);

const int W = 240, H = 320;
const uint16_t BG     = ST77XX_BLACK;
const uint16_t C_HEAD = 0x10A8;         // 짙은 파랑
const uint16_t C_GRAY = 0x7BEF;
const uint16_t C_DARK = 0x18E3;         // 막대 빈 칸
const uint16_t C_GRN  = 0x3EAB;
const uint16_t C_YEL  = 0xFE87;
const uint16_t C_RED  = 0xF9C6;
const char* WDAY[] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};

enum { ST_WAIT, ST_REC, ST_MUTE, ST_WARN, ST_STOP, ST_OFF };

const int NBAR = 24, BAR_X = 12, BAR_STEP = 9, BAR_W = 7, BAR_H = 64;
const int QMAX = 64;

struct Rec {
  const char* label;
  const char* url;
  int  y;                                   // 카드 위쪽
  int  state = ST_WAIT, shownState = -1, fails = 0;
  long age = -1, size = 0, rr = 0, rtl = 0, disk = 0, db = -90, mute = 0;
  String srvTime;
  unsigned long lastNew = 0;                // 상태 파일 시각이 마지막으로 바뀐 때
  int  bars[NBAR];                          // 화면에 있는 막대 (dB)
  int  shown[NBAR];                         // 마지막으로 그린 높이(px)
  int  q[QMAX]; int qlen = 0;               // 앞으로 흘려 보낼 음량
  int  peak = 0; unsigned long peakAt = 0;  // 최고치 표시
};

Rec recs[2] = { {"AM", AM_URL, 42}, {"FM", FM_URL, 178} };
const int CARD_H = 132;

int  lastSecShown = -1;
unsigned long lastCheck = 0, lastStep = 0, lastBlink = 0;
bool blinkOn = true;

// ---------- 그리기 도우미 ----------
void textAt(int x, int y, const char* s, uint8_t size, uint16_t fg, uint16_t bg) {
  tft.setTextSize(size);
  tft.setTextColor(fg, bg);
  tft.setCursor(x, y);
  tft.print(s);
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

int dbToPx(int db) {
  if (db <= DB_FLOOR) return 0;
  if (db >= 0) return BAR_H;
  return (long)(db - DB_FLOOR) * BAR_H / (-DB_FLOOR);
}

// ---------- 카드 ----------
void drawStateMark(Rec& r, bool on) {           // 오른쪽 위 ● REC (깜빡임)
  uint16_t c = stateColor(r.state);
  uint16_t dot = (r.state == ST_REC) ? C_RED : c;
  tft.fillCircle(W - 74, r.y + 19, 7, on ? dot : BG);
  textAt(W - 60, r.y + 12, stateText(r.state), 2, (on || r.state == ST_REC) ? c : BG, BG);
}

void drawFrame(Rec& r) {
  uint16_t c = stateColor(r.state);
  tft.fillRect(2, r.y, W - 4, CARD_H, BG);
  tft.drawRoundRect(2, r.y, W - 4, CARD_H, 8, c);
  tft.drawRoundRect(3, r.y + 1, W - 6, CARD_H - 2, 8, c);
  textAt(12, r.y + 8, r.label, 3, ST77XX_WHITE, BG);
  drawStateMark(r, true);
  for (int i = 0; i < NBAR; i++) r.shown[i] = -1;   // 막대 전부 다시
  if (r.state == ST_OFF || r.state == ST_WAIT) {
    textAt(24, r.y + 64, r.state == ST_OFF ? "NO RESPONSE" : "CONNECTING", 2, C_GRAY, BG);
  }
}

void drawBar(Rec& r, int i) {
  int h = dbToPx(r.bars[i]);
  if (h == r.shown[i]) return;
  r.shown[i] = h;
  int x = BAR_X + i * BAR_STEP, base = r.y + 40 + BAR_H;
  int g = BAR_H * 65 / 100, yl = BAR_H * 85 / 100;
  tft.fillRect(x, base - BAR_H, BAR_W, BAR_H - h, C_DARK);              // 빈 칸
  int hg = min(h, g);                 if (hg > 0) tft.fillRect(x, base - hg, BAR_W, hg, C_GRN);
  int hy = min(h, yl) - g;            if (hy > 0) tft.fillRect(x, base - g - hy, BAR_W, hy, C_YEL);
  int hr = h - yl;                    if (hr > 0) tft.fillRect(x, base - yl - hr, BAR_W, hr, C_RED);
}

void drawPeak(Rec& r) {                         // 막대 오른쪽 가는 최고치 선
  int x = BAR_X + NBAR * BAR_STEP - 1, base = r.y + 40 + BAR_H;
  tft.fillRect(x, r.y + 40, 2, BAR_H, BG);
  int h = dbToPx(r.peak);
  if (h > 0) tft.fillRect(x, base - h, 2, 2, ST77XX_WHITE);
}

void drawInfo(Rec& r) {
  char line[24];
  snprintf(line, sizeof(line), "%4lddB %4ldMB D%2ld%%", r.db, r.size / 1048576L, r.disk);
  uint16_t c = (r.disk >= 90) ? C_RED : C_GRAY;
  textAt(12, r.y + 112, line, 1, c, BG);
  snprintf(line, sizeof(line), "SDR%s P%s  %-8s", r.rtl ? "+" : "-", r.rr ? "+" : "-", r.srvTime.c_str());
  textAt(126, r.y + 112, line, 1, (r.rtl && r.rr) ? C_GRAY : C_RED, BG);
}

void drawCard(Rec& r) {
  if (r.state != r.shownState) { r.shownState = r.state; drawFrame(r); }
  if (r.state == ST_OFF || r.state == ST_WAIT) return;
  for (int i = 0; i < NBAR; i++) drawBar(r, i);
  drawPeak(r);
  drawInfo(r);
}

// 0.25초마다 음량 한 칸씩 왼쪽으로 흘려 보냄
void stepBars(Rec& r) {
  if (r.state == ST_OFF || r.state == ST_WAIT || r.qlen == 0) return;
  int v = r.q[0];
  for (int i = 1; i < r.qlen; i++) r.q[i - 1] = r.q[i];
  r.qlen--;
  for (int i = 1; i < NBAR; i++) r.bars[i - 1] = r.bars[i];
  r.bars[NBAR - 1] = v;
  unsigned long now = millis();
  if (v > r.peak || now - r.peakAt > 3000) { r.peak = v; r.peakAt = now; }
  for (int i = 0; i < NBAR; i++) drawBar(r, i);
  drawPeak(r);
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
  bool ok = false, fresh = false;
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
            r.srvTime = t; r.lastNew = millis(); fresh = true;
            int lv[48];
            int n = jarr(body, "lv", lv, 48);
            if (r.qlen + n > QMAX) {                  // 밀리면 오래된 것 버림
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
  Serial.printf("%s ok=%d fresh=%d age=%ld db=%ld q=%d state=%d\n", r.label, ok, fresh, r.age, r.db, r.qlen, r.state);
  drawCard(r);
}

// ---------- 시계 ----------
void drawHeader() { tft.fillRect(0, 0, W, 38, C_HEAD); }

void drawClock() {
  time_t now = time(nullptr);
  if (now < 100000) { textAt(24, 4, "--:--:--", 4, C_YEL, C_HEAD); return; }
  struct tm t;
  localtime_r(&now, &t);
  if (t.tm_sec == lastSecShown) return;
  bool first = lastSecShown < 0;
  lastSecShown = t.tm_sec;
  char buf[24];
  snprintf(buf, sizeof(buf), "%02d:%02d:%02d", t.tm_hour, t.tm_min, t.tm_sec);
  textAt(24, 4, buf, 4, C_YEL, C_HEAD);
  if (first || t.tm_sec % 10 == 0) {
    snprintf(buf, sizeof(buf), "%04d-%02d-%02d %s", t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, WDAY[t.tm_wday]);
    textAt(6, 312, buf, 1, C_GRAY, BG);
    if (WiFi.status() == WL_CONNECTED) snprintf(buf, sizeof(buf), "WiFi %4lddBm", (long)WiFi.RSSI());
    else snprintf(buf, sizeof(buf), "WiFi LOST   ");
    textAt(W - 78, 312, buf, 1, WiFi.status() == WL_CONNECTED ? C_GRAY : C_RED, BG);
  }
}

// ---------- 시작 ----------
void setup() {
  Serial.begin(115200);
  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, HIGH);
  for (auto& r : recs) for (int i = 0; i < NBAR; i++) { r.bars[i] = -90; r.shown[i] = -1; }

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
  drawHeader();
  for (auto& r : recs) drawCard(r);
  lastCheck = millis() - CHECK_MS + 1000;
}

void loop() {
  unsigned long now = millis();
  drawClock();

  if (now - lastCheck >= CHECK_MS) {
    lastCheck = now;
    for (auto& r : recs) { fetch(r); drawClock(); }
  }

  // 막대 흘리기: 줄이 많이 쌓이면 조금 빨리, 적으면 조금 천천히 (끊김 없이)
  int qmax = max(recs[0].qlen, recs[1].qlen);
  unsigned long stepMs = qmax > 30 ? 200 : (qmax < 8 ? 300 : 250);
  if (now - lastStep >= stepMs) {
    lastStep = now;
    for (auto& r : recs) stepBars(r);
  }

  // ● REC 점 깜빡임, STOP·OFF·MUTE는 글자도 깜빡임
  if (now - lastBlink >= 600) {
    lastBlink = now;
    blinkOn = !blinkOn;
    for (auto& r : recs) if (r.state != ST_WAIT) drawStateMark(r, blinkOn);
  }

  delay(2);
}
