#!/bin/bash
# 녹음 상태 파일(rec_status.json) 자동 갱신 설치 — ESP8266 LCD 모니터용
#   AM 녹음 PC:  bash ~/edit/server/install-rec-status.sh AM
#   FM 녹음 PC:  bash ~/edit/server/install-rec-status.sh FM
# 1분마다 rec_status.sh 를 실행하는 systemd 타이머(rec-status.timer)를 만든다.
# 스크립트는 저장소 안의 것을 바로 쓰므로 GitHub 업데이트가 자동으로 반영된다.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ME="$(whoami)"
NAME="$1"
if [ -z "$NAME" ]; then          # 안 적으면 예비 서버(FM PC)는 FM, 아니면 AM
    if grep -q '"role": *"backup"' "$HOME/edit-mirror/config.json" 2>/dev/null; then NAME=FM; else NAME=AM; fi
fi
case "$NAME" in AM|FM) ;; *) echo "사용법: bash install-rec-status.sh AM|FM"; exit 1;; esac

chmod +x "$HERE/rec_status.sh"
mkdir -p "$HOME/Recordings"

# 예전에 손으로 넣은 cron 줄(~/radio/rec_status.sh)은 지운다 (두 번 돌지 않게)
if crontab -l 2>/dev/null | grep -q rec_status.sh; then
    crontab -l 2>/dev/null | grep -v rec_status.sh | crontab -
    echo "   예전 cron 등록 지움"
fi

sudo tee /etc/systemd/system/rec-status.service >/dev/null <<UNIT
[Unit]
Description=녹음 상태 파일 쓰기 ($NAME, ESP8266 모니터용)
[Service]
Type=oneshot
User=$ME
Environment=REC_DIR=$HOME/Recordings
ExecStart=/bin/bash $HERE/rec_status.sh $NAME
Nice=19
UNIT
sudo tee /etc/systemd/system/rec-status.timer >/dev/null <<UNIT
[Unit]
Description=녹음 상태 파일 1분마다
[Timer]
OnCalendar=*-*-* *:*:00
AccuracySec=1s
Persistent=false
[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now rec-status.timer >/dev/null 2>&1
sudo systemctl start --no-block rec-status.service
sleep 2
echo "== 녹음 상태 파일 ($NAME)"
systemctl is-active rec-status.timer
cat "$HOME/Recordings/rec_status.json" 2>/dev/null || echo "   (몇 초 뒤 생깁니다)"
if [ "$NAME" = FM ]; then P=rec-fm; else P=rec; fi
echo "   웹 주소: http://$(hostname -I | awk '{print $1}')/$P/rec_status.json"
