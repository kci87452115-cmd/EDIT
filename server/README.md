# 녹음 PC 서버 (자료 모으기)

라디오 운행표 편집기·TV 편성표 편집기에서 **저장한 내용을 녹음 PC(Debian)에 자동으로 모아**,
편집기 PC가 꺼져 있어도 사내 어느 PC에서나 웹으로 볼 수 있게 합니다. (모두 읽기 전용)

```
[라디오 편집기 PC] 조회 웹 ──┐   사내망 알림(UDP 50808)으로 서로 찾음 — IP가 바뀌어도 됨
[TV 편성표 PC]     조회 웹 ──┤   1분마다 바뀐 것만 가져옴
                              ▼
        녹음 PC  http://녹음PC/
          /        첫 화면
          /radio/  운행표 달력 · 정산 · 검색 · 미리보기 (편집기와 같은 화면)
          /tv/     TV 주간 편성표 PDF
          /rec/    녹음 듣기 (player.html)
```

## 편집기 쪽 준비
- 운행표 편집기 **2.12.0 이상** + ⚙️ 설정에서 **다른 PC 조회 허용** 켜기 (편집기 또는 런처가 켜져 있어야 함)
- TV 편성표 편집기 설정에서 **다른 PC에서 보기** 켜기 (TV PC 런처가 켜져 있어야 함)
- 엑셀 TV/DMB 편성표 편집기 **1.3.0 이상**: ⚙ 설정의 **📺 서버로 보내기** (같은 설정). PDF 저장할 때마다 PDF가 올라가고,
  그때 프로젝트·즐겨찾기·설정 백업도 받아 `~/edit-mirror/backup/editors/tv-save` 에 따로 보관 (기본 30개, `config.json` 의 `editors_save_keep`)

## 설치 (녹음 PC, 처음 한 번)
```bash
git clone https://github.com/kci87452115-cmd/EDIT.git ~/edit
bash ~/edit/server/install.sh
```
- 6시간마다 저장소를 새로 받아, 조회 화면이 편집기와 같은 버전으로 유지됩니다.
- 상태 보기: `journalctl -u edit-mirror -f`
- 데이터 위치: `~/edit-mirror/` (radio / tv / state.json)

## 공유기 안쪽에 있거나 사내망 알림이 막힌 경우
알림(UDP)은 공유기를 넘지 못합니다. `~/edit-mirror/config.json` 에 편집기 주소를 직접 적고 `sudo systemctl restart edit-mirror`.
```json
{"radio": ["10.10.5.31:8080"], "tv": ["10.10.5.42:8081"], "public_host": "10.10.5.20"}
```
- `public_host`: 사무실 PC가 녹음 PC 웹에 들어오는 주소 (공유기의 회사망 쪽 주소). 운행표 화면의 'TV 주간 편성표' 탭에 씁니다.
- 공유기에서 녹음 PC에 **DHCP 고정 할당** + **포트 포워딩 80 → 녹음 PC:80** 을 해 두세요.

## 왼쪽 아래 '🔗 바로가기' 상자 (고르면 새 창으로 열림)
기본 목록은 `edit_mirror.py` 의 `DEFAULT_LINKS` (TV SB 송출 관리 · 통합정보시스템 · 아따 아카이브) — GitHub 업데이트로 AM·FM 서버에 같이 들어갑니다.
그 PC에만 더하거나 주소를 바꾸려면 `~/edit-mirror/config.json` 의 `links` 에 넣으세요 (같은 이름이면 config 쪽이 우선, 1분 안에 반영).
```json
{"links": [{"name": "다른 사이트", "url": "http://...", "icon": "🔗"}]}
```

## 업데이트 (Ctrl+F5 필요 없음)
- 녹음 PC 서버가 **1시간마다** GitHub에서 새 버전을 받아 스스로 다시 시작하고, 녹음 플레이어도 새 것으로 바꿉니다.
- 열려 있는 브라우저는 1분 안에 새 버전을 알아채고 **스스로 새로 고칩니다**.
  녹음을 듣는 중이거나 멈춘 지 15분이 안 됐으면 기다렸다가 새로 고칩니다.
- 바로 받고 싶으면: `cd ~/edit && git pull && bash server/install.sh` (nginx 설정이 바뀐 경우에도 이것)

## 관리자 · 접속 기록 (http://녹음PC/admin/)
누가(PC·IP) 언제 무엇을 봤는지 확인합니다. 들어가는 곳: 첫 화면 왼쪽 위 **📡 을 3초 안에 3번** 누르기 (비밀번호 필요).
1. 처음 한 번 (녹음 PC): `cd ~/edit && git pull && bash server/install.sh` — nginx 가 접속 기록을 남기도록 바꿉니다.
2. 비밀번호 정하기·바꾸기 (녹음 PC): `bash ~/edit/server/admin-password.sh` — 웹에서는 비밀번호를 만들 수 없습니다.
- 보이는 것: 첫 화면 · 라디오 운행표 · 운행표 PDF · TV 편성표 · AM/FM 녹음 듣기 · 녹음 구간 저장 · 관리자 로그인
  (화면이 1분마다 묻는 상태 확인 등은 숨김 — '모든 요청'을 켜면 보임)
- 녹음 듣기는 같은 PC·같은 파일을 30분 안에 다시 받으면 한 줄로 묶어 횟수로 보여 줍니다.
- IP를 누르면 이름(예: 라디오 편집 PC)을 붙일 수 있습니다 (`config.json` 의 `ip_names`).
- 비밀번호를 10분에 5번 틀리면 그 PC는 10분 동안 잠깁니다. 로그인은 12시간 유지.
- 기록 파일: `/var/log/nginx/edit-access.log` (nginx 기본 정리로 14일 보관), 관리자 기록: `~/edit-mirror/admin-events.log`

## 녹음 기록 (관리자 화면 📻 녹음 기록 탭)
AM·FM 녹음 프로그램(rr_rec.py)의 기록과 녹음 상태를 한 화면에서 봅니다. 녹음 프로그램은 고치지 않고 기록 파일을 읽기만 합니다.
- 한눈에: 녹음 중 / 멈춤(파일이 5분째 안 커짐) / 프로그램 꺼짐, 지금 파일, 오늘 파일 수·빠진 시간·짧은 파일, 오류·경고 수, 디스크 남은 용량
- 시간표: 최근 7일 × 24시간 (초록 정상 · 주황 50분 미만 · 빨강 없음 · 파랑 녹음 중). 칸을 누르면 그 시간 기록과 녹음 파일
- 기록: 날짜 · AM/FM/둘 다 · 전체/경고 이상/오류만 · 찾기, 10초마다 새로 고침, [기록 파일 받기]
- 읽는 곳: `~/.local/share/radio_recorder/logs/log_날짜.txt` (없으면 `~/Recordings/recording_logs`), 녹음 `~/Recordings/날짜/`
- 상대 PC(AM↔FM) 기록은 상대 서버 8081 에서 바로 받습니다. 상대 서버 주소에서 온 요청만 대답합니다 (nginx 설정 바꿀 것 없음).
- 바꿀 수 있는 값 (`config.json`): `rec_short_min`(50) `rec_stall_min`(5) `rec_kbps`(128) `rec_label` `rec_log_dirs` `rec_own_dir`

## 예비 서버 (FM PC) · 백업
FM 녹음 PC를 **예비 웹서버**로: 운행표 · TV 편성표 · 관리자 화면이 본 서버와 같고, AM 녹음은 최근 2일만 들어 있습니다.
1. FM PC: `cd ~/edit && git pull && bash server/install-backup.sh 본서버IP` (본 서버 계정 비밀번호를 한 번 물음)
2. AM PC: `cd ~/edit && git pull && bash server/install.sh && bash server/add-fm.sh FM_PC_IP` (FM 녹음 주소가 /rec-fm/ 으로 바뀜)
- 매시 10분: AM 녹음 최근 2일을 FM PC `~/Backup/AM` 으로 (녹음 중인 파일 빼고, 초당 5MB, 가장 낮은 우선순위)
- 매일 04:00: 설정 백업 zip (웹 설정 · 녹음 프로그램 · 자동 실행 · 운행표 사본 DB · 편집기 설정) — 최근 7개, 서로 백업
- 하루 한 번: 라디오·TV 편집기 PC의 설정(즐겨찾기 · 설정 · 뱃지 · 엑셀 편성표 프로젝트)을 가져와 보관 (바뀐 것만, 14개)
  — 운행표 편집기 2.14.4 · 런처 1.2.4 이상
- 관리자 화면 **💾 백업** 탭: 상태 · 문제 알림 · [지금 복사] [지금 백업] [지금 가져오기] · 백업 파일 받기 · 보관 설정 · 기록
- 백업 zip 의 `복원방법.txt` 에 새 SSD·새 PC에 다시 꾸미는 순서가 있습니다.

## 녹음 구간 저장 (플레이어의 ✂ 구간 저장)
- 시작·끝을 정하면 그 부분만 새 MP3로 내려받습니다. **원본 녹음 파일은 건드리지 않습니다.**
- 구간 고르기: 시간 입력 · [지금 위치로] · −1초/+1초 · 진행바에서 Shift+드래그 · 노란 구간 양 끝 끌기
- 앞뒤 부드럽게(0.3초 페이드)가 기본으로 켜져 있습니다. 듣는 볼륨을 100%보다 올리면 '소리 크기'가 비슷한 칸으로 맞춰집니다.
- 다른 파일을 열면 구간 저장 창은 닫히고 처음 상태로 돌아갑니다.
- 소리 크기: 그대로(다시 압축 안 함, 1초 안에 끝남) / 조금 크게(+6dB) / 크게(+12dB) / 자동 맞춤(방송 기준 -16 LUFS)
- 녹음에 영향이 없도록 가장 낮은 우선순위로 처리하고, 길이·동시 처리 수를 제한합니다.
  `~/edit-mirror/config.json` 에서 바꿀 수 있습니다 (서버 다시 시작 필요 없음).
```json
{"clip_max_min": 30, "clip_workers": 1}
```
- 같은 구간을 10분 안에 다시 받으면 만들어 둔 것을 바로 줍니다.

## FM 녹음 PC 연결 (AM 녹음 PC 웹에서 FM 녹음도 듣기)
1. FM 녹음 PC: `git clone https://github.com/kci87452115-cmd/EDIT.git ~/edit && bash ~/edit/server/install-fm-pc.sh`
2. AM 녹음 PC(웹 서버): `cd ~/edit && git pull && bash server/install.sh && bash server/add-fm.sh FM_PC_IP`
3. 첫 화면 왼쪽에 **📻 FM 녹음 듣기**가 생깁니다 (FM PC가 꺼져 있으면 메뉴가 숨겨짐).

## 웹 '다운로드' (엑셀 TV 편성표 편집기 배포판)
왼쪽 메뉴 아래 **다운로드 → 엑셀 TV 편성표 편집기 (배포판)** 하나만 받을 수 있습니다 (런처 없이 실행하는 exe, 서버로 보내기 없음).
- GitHub 빌드가 `excel-tv-public` 릴리스에 배포판을 덮어써 올리면, 녹음 PC 서버가 **1시간마다** 확인해 지문이 맞을 때만 바꿉니다.
- 파일은 웹 폴더 밖 `~/edit-mirror/dist/` 에 있고, 웹에서는 `/tv/download/excel-tv` 주소로만 내려받습니다 (실제 경로·폴더 목록은 보이지 않음).
- 설치된 배포판은 켤 때 새 버전을 스스로 확인합니다 (F12: 지금 확인). 서명이 맞을 때만 받아서, 닫으면 바뀌고 다시 켜집니다.
- 배포판이 아직 없으면 메뉴가 보이지 않습니다. nginx 설정은 바꿀 것 없음.

## 관리자 화면 📦 설치 파일 (마지막으로 성공한 런처 설치 파일)
관리자 화면(/admin/)의 **📦 설치 파일** 탭에서 GitHub 빌드가 성공한 런처 설치 파일(`EDIT_setup_r###.exe`)을 받습니다.
- 1시간마다(또는 [지금 확인]) GitHub 릴리스를 확인해 **최신과 직전 2개**를 `~/edit-mirror/dist/launcher/` 에 둡니다 (웹 폴더 밖).
- GitHub가 알려 주는 지문(sha256)이 맞을 때만 저장합니다. 빌드가 실패하면 릴리스가 생기지 않으므로 늘 '마지막 성공'만 남습니다.
- 관리자 로그인해야 받을 수 있고, 받은 기록은 관리자 기록에 남습니다. 사내판이므로 외부에는 웹 '다운로드'의 배포판을 주세요.

## 녹음 상태 LCD 모니터 (ESP8266 + 2.0" TFT)
AM·FM 녹음 PC가 1분마다 `~/Recordings/rec_status.json` 을 씁니다 (10초 간격 갱신, `rec-status.timer`).
LCD 모니터(`tools/esp8266-monitor/esp8266_tft_monitor.ino`)가 이 파일을 읽어 REC/WARN/STOP/OFF 로 보여 줍니다.
```bash
cd ~/edit && git pull
bash server/install-rec-status.sh AM     # AM 녹음 PC (FM 녹음 PC에서는 FM)
```
- 주소: AM `http://녹음PC/rec/rec_status.json` · FM `http://FM PC/rec-fm/rec_status.json`
- 내용: `age`(마지막 녹음 파일이 바뀐 뒤 초) · `size` · `rr`(rr_rec.py 실행) · `rtl`(rtl_fm 수신) · `disk`(%)
  · `lv`(최근 10초 음량, 0.25초마다 dB 40개, ffmpeg) · `lvf`(같은 것 0.125초마다 80개) · `db`(평균) · `mute`(10초 내내 -50dB 아래면 1)
- 레벨 미터 화면: `tools/esp8266-monitor/esp8266_tft_meter.ino` · ON AIR 스튜디오(세로 LED 미터): `esp8266_tft_onair.ino` · 양옆 긴 미터(0.125초 lvf): `esp8266_tft_onair_side.ino`
- `install.sh` 를 다시 돌려도 같이 설치됩니다.
