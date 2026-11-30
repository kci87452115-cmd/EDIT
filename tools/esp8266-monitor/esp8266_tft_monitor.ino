// NodeMCU v1.0(ESP8266) + AOKIN 2.0" ST7789V(240x320) AM/FM 녹음 모니터
// - AM 녹음 PC, FM 녹음 PC의 rec_status.json을 10초마다 읽어 두 칸으로 표시
//   (녹음 PC마다 bash ~/edit/server/install-rec-status.sh AM|FM 로 설치)
// - 상태: REC(초록) / WARN(노랑) / STOP(빨강) / OFF(회색) — STOP·OFF면 그 카드 제목줄만 깜빡임
// - 위쪽에 인터넷 시간(NTP, 한국시간)
//
// 배선: VCC=3V3, GND=GND, SCL=D5, SDA=D7, RES=D4, DC=D2, CS=D0, BL=D1
// 라이브러리: Adafruit ST7735 and ST7789 Library, Adafruit GFX Library
// 보드: NodeMCU 1.0 (ESP-12E Module)

#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>
#include <time.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>

// ===== 여기만 바꾸세요 =====
const char* WIFI_SSID = "MIROS";
const char* WIFI_PASS = "";                                   // 비밀번호 없으면 빈 칸
const char* AM_URL = "http://192.168.0.107/rec/rec_status.json";     // AM 녹음 PC
const char* FM_URL = "http://192.168.0.106/rec-fm/rec_status.json";  // FM 녹음 PC
const unsigned long CHECK_MS = 10000;   // 확인 간격 10초
const long OK_SEC   = 180;              // 마지막 기록이 3분 이내면 REC
const long WARN_SEC = 600;              // 10분 이내면 WARN, 넘으면 STOP
const int  FAIL_MAX = 3;                // 연속 3번(30초) 응답 없을 때만 OFF로 바꿈
const bool BL_BLINK = false;            // true면 경고 때 백라이트 전체 깜빡임(기본: 끔)
const bool PORTRAIT = true;             // true: 세로(240x320, AM 위·FM 아래)  false: 가로(320x240, 좌우)
// ===========================

#define TFT_CS   16   // D0
#define TFT_DC    4   // D2
#define TFT_RST   2   // D4
#define TFT_BL    5   // D1

Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);

int W = 320, H = 240;                  // setup()에서 방향에 맞춰 정함
const uint16_t BG     = ST77XX_BLACK;
const uint16_t C_HEAD = ST77XX_BLUE;
const uint16_t C_GRAY = 0x7BEF;
const uint16_t C_ORNG = 0xFD20;
const char* WDAY[] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};

enum { ST_WAIT, ST_REC, ST_WARN, ST_STOP, ST_OFF };

struct Rec {
  const char* label;
  const char* url;
  int  x = 0, y = 0, w = 0, h = 0;   // 카드 위치·크기 (setup()에서 정함)
  int  state = ST_WAIT, shownState = -1, fails = 0;
  long age = -1, size = 0, rr = 0, rtl = 0, disk = 0;
  String file, srvTime;
};

Rec recs[2] = { {"AM", AM_URL}, {"FM", FM_URL} };

const int HEAD_H = 40;                 // 위쪽 시계 줄 높이
struct Pos { int x, y; };
Pos P_LAST, P_SIZE, P_DISK, P_SDR, P_FILE;   // 카드 안 글자 위치 (카드 왼쪽 위 기준)
int INFO_Y, BAR_Y, CLOCK_X, FILE_CHARS;

void setLayout() {
  if (PORTRAIT) {
    W = 240; H = 320;
    recs[0].x = 2; recs[0].y = 44;  recs[0].w = 236; recs[0].h = 120;
    recs[1].x = 2; recs[1].y = 168; recs[1].w = 236; recs[1].h = 120;
    P_LAST = {10, 40}; P_DISK = {130, 40}; P_SIZE = {10, 62}; P_SDR = {10, 84}; P_FILE = {8, 106};
    INFO_Y = 294; BAR_Y = 308; CLOCK_X = (240 - 192) / 2; FILE_CHARS = 37;
  } else {
    W = 320; H = 240;
    recs[0].x = 4;   recs[0].y = 44; recs[0].w = 154; recs[0].h = 150;
    recs[1].x = 162; recs[1].y = 44; recs[1].w = 154; recs[1].h = 150;
    P_LAST = {10, 42}; P_SIZE = {10, 64}; P_DISK = {10, 86}; P_SDR = {10, 108}; P_FILE = {8, 134};
    INFO_Y = 206; BAR_Y = 222; CLOCK_X = 320 - 198; FILE_CHARS = 24;
  }
}
int  lastSecShown = -1, barX = 0;
unsigned long lastCheck = 0, lastBar = 0, lastBlink = 0;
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
    case ST_REC:  return ST77XX_GREEN;
    case ST_WARN: return ST77XX_YELLOW;
    case ST_STOP: return ST77XX_RED;
    case ST_OFF:  return C_GRAY;
    default:      return C_ORNG;
  }
}

const char* stateText(int st) {
  switch (st) {
    case ST_REC:  return "REC";
    case ST_WARN: return "WARN";
    case ST_STOP: return "STOP";
    case ST_OFF:  return "OFF";
    default:      return "...";
  }
}

void fmtAge(long a, char* out, size_t n) {
  if (a < 0 || a >= 999999) snprintf(out, n, "-");
  else if (a < 60)          snprintf(out, n, "%lds", a);
  else if (a < 3600)        snprintf(out, n, "%ldm", a / 60);
  else if (a < 86400)       snprintf(out, n, "%ldh", a / 3600);
  else                      snprintf(out, n, "%ldd", a / 86400);
}

// ---------- 카드 ----------
// 제목줄(AM REC 등). 경고 때는 이 줄만 색을 바꿔 깜빡여서 화면 전체가 번쩍이지 않게 함
void drawTitle(Rec& r, bool on) {
  uint16_t c  = on ? stateColor(r.state) : BG;
  uint16_t tc = on ? ((r.state == ST_WARN || r.state == ST_REC) ? BG : ST77XX_WHITE)
                   : stateColor(r.state);
  tft.fillRoundRect(r.x + 2, r.y + 2, r.w - 4, 32, 5, c);
  textAt(r.x + 10, r.y + 7, r.label, 3, tc, c);
  const char* st = stateText(r.state);
  int w = strlen(st) * 18;
  textAt(r.x + r.w - 10 - w, r.y + 7, st, 3, tc, c);
}

void drawCard(Rec& r) {
  uint16_t c = stateColor(r.state);

  if (r.state != r.shownState) {            // 상태가 바뀔 때만 테두리·제목줄 다시 그림
    r.shownState = r.state;
    tft.fillRect(r.x, r.y, r.w, r.h, BG);
    tft.drawRoundRect(r.x, r.y, r.w, r.h, 6, c);
    tft.drawRoundRect(r.x + 1, r.y + 1, r.w - 2, r.h - 2, 6, c);
    drawTitle(r, true);
    if (r.state == ST_OFF || r.state == ST_WAIT)
      textAt(r.x + P_LAST.x, r.y + P_LAST.y, r.state == ST_OFF ? "NO RESPONSE" : "CHECKING", 2, C_GRAY, BG);
  }
  if (r.state == ST_OFF || r.state == ST_WAIT) return;

  char line[48], a[12];
  fmtAge(r.age, a, sizeof(a));
  snprintf(line, sizeof(line), "LAST %-5s", a);
  textAt(r.x + P_LAST.x, r.y + P_LAST.y, line, 2, r.state == ST_REC ? ST77XX_WHITE : stateColor(r.state), BG);

  snprintf(line, sizeof(line), "SIZE %3ldMB ", r.size / 1048576L);
  textAt(r.x + P_SIZE.x, r.y + P_SIZE.y, line, 2, ST77XX_WHITE, BG);

  snprintf(line, sizeof(line), "DISK %3ld%%", r.disk);
  textAt(r.x + P_DISK.x, r.y + P_DISK.y, line, 2, r.disk >= 90 ? ST77XX_RED : ST77XX_WHITE, BG);

  snprintf(line, sizeof(line), "SDR %-3s P%-3s", r.rtl ? "ON" : "OFF", r.rr ? "ON" : "OFF");
  textAt(r.x + P_SDR.x, r.y + P_SDR.y, line, 2, (r.rtl && r.rr) ? ST77XX_CYAN : ST77XX_RED, BG);

  snprintf(line, sizeof(line), "%-*.*s", FILE_CHARS, FILE_CHARS, r.file.c_str());   // 최근 녹음 파일 이름
  textAt(r.x + P_FILE.x, r.y + P_FILE.y, line, 1, C_GRAY, BG);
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

void fetch(Rec& r) {
  bool ok = false;
  if (WiFi.status() == WL_CONNECTED) {
    WiFiClient client;
    HTTPClient http;
    http.setTimeout(2500);
    if (http.begin(client, r.url)) {
      int code = http.GET();
      if (code == 200) {
        String body = http.getString();
        if (body.indexOf("\"age\"") >= 0) {
          r.fails = 0;
          r.age  = jnum(body, "age");
          r.size = jnum(body, "size");
          r.rr   = jnum(body, "rr");
          r.rtl  = jnum(body, "rtl");
          r.disk = jnum(body, "disk");
          r.file = jstr(body, "file");
          r.srvTime = jstr(body, "time");
          ok = true;
        }
      }
      http.end();
    }
  }
  if (!ok) {
    r.fails++;
    if (r.fails >= FAIL_MAX) r.state = ST_OFF;   // 한두 번 놓친 건 무시
    else return;                                  // 이전 화면 그대로 둠
  }
  else if (r.age <= OK_SEC && r.rtl && r.rr) r.state = ST_REC;
  else if (r.age <= WARN_SEC)   r.state = ST_WARN;
  else                          r.state = ST_STOP;
  Serial.printf("%s ok=%d age=%ld rr=%ld rtl=%ld state=%d\n", r.label, ok, r.age, r.rr, r.rtl, r.state);
  drawCard(r);
}

// ---------- 화면 위·아래 ----------
void drawHeader() {
  tft.fillRect(0, 0, W, HEAD_H, C_HEAD);
  if (!PORTRAIT) textAt(6, 13, "AM/FM", 2, ST77XX_WHITE, C_HEAD);
}

void drawClock() {
  time_t now = time(nullptr);
  if (now < 100000) { textAt(CLOCK_X, 4, "--:--:--", 4, ST77XX_YELLOW, C_HEAD); return; }
  struct tm t;
  localtime_r(&now, &t);
  if (t.tm_sec == lastSecShown) return;
  bool first = (lastSecShown < 0);
  lastSecShown = t.tm_sec;

  char buf[24];
  snprintf(buf, sizeof(buf), "%02d:%02d:%02d", t.tm_hour, t.tm_min, t.tm_sec);
  textAt(CLOCK_X, 4, buf, 4, ST77XX_YELLOW, C_HEAD);   // 큰 시계 (글자 24x32)

  if (t.tm_sec % 10 == 0 || first) {
    snprintf(buf, sizeof(buf), "%04d-%02d-%02d %s", t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, WDAY[t.tm_wday]);
    textAt(6, INFO_Y, buf, 1, ST77XX_WHITE, BG);
    if (WiFi.status() == WL_CONNECTED) snprintf(buf, sizeof(buf), "WiFi %4lddBm ", (long)WiFi.RSSI());
    else snprintf(buf, sizeof(buf), "WiFi LOST    ");
    textAt(W - 84, INFO_Y, buf, 1, WiFi.status() == WL_CONNECTED ? ST77XX_WHITE : ST77XX_RED, BG);
  }
}

void stepBar() {
  const int x0 = 6, w = W - 12;
  if (barX >= w) { tft.fillRect(x0, BAR_Y, w, 6, BG); barX = 0; }
  tft.fillRect(x0 + barX, BAR_Y, 4, 6, ST77XX_MAGENTA);
  barX += 4;
}

// ---------- 시작 ----------
void setup() {
  Serial.begin(115200);
  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, HIGH);

  tft.init(240, 320);
  setLayout();
  tft.setRotation(PORTRAIT ? 0 : 1);   // 세로 화면이 거꾸로면 0을 2로 바꾸기
  tft.fillScreen(BG);
  textAt(20, 100, "WiFi connecting", 2, ST77XX_WHITE, BG);
  textAt(20, 124, WIFI_SSID, 2, ST77XX_YELLOW, BG);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    tft.fillRect(20 + (i % 18) * 10, 150, 6, 6, (i / 18) % 2 ? BG : ST77XX_WHITE);
  }

  configTime(9 * 3600, 0, "pool.ntp.org", "time.google.com", "kr.pool.ntp.org");

  tft.fillScreen(BG);
  drawHeader();
  for (auto& r : recs) drawCard(r);
  lastCheck = millis() - CHECK_MS + 1500;
}

void loop() {
  unsigned long now = millis();

  drawClock();

  if (now - lastCheck >= CHECK_MS) {
    lastCheck = now;
    for (auto& r : recs) { fetch(r); drawClock(); }
  }

  if (now - lastBar >= 60) { lastBar = now; stepBar(); }

  // STOP 또는 OFF인 카드는 제목줄만 1초 간격으로 깜빡임
  if (now - lastBlink >= 1000) {
    lastBlink = now;
    blinkOn = !blinkOn;
    bool alarm = false;
    for (auto& r : recs) {
      if (r.state == ST_STOP || r.state == ST_OFF) { alarm = true; drawTitle(r, blinkOn); }
    }
    digitalWrite(TFT_BL, (BL_BLINK && alarm) ? blinkOn : HIGH);
  }

  delay(5);
}
