#!/bin/bash
# 네이버 입점 검수실: 예비 PC(FM 녹음 PC)에서 쓰는 도구
#   bash ~/edit/server/naver/standby.sh setup      한 번만: 본 PC의 사본을 10분마다 가져오게 예약
#   bash ~/edit/server/naver/standby.sh            지금 상태 보기
#   bash ~/edit/server/naver/standby.sh on         본 PC가 멈췄을 때: 가장 최근 사본으로 이 PC에서 검수실 켜기
#   bash ~/edit/server/naver/standby.sh off        본 PC가 살아난 뒤: 예비 검수실 끄기 (자료는 남김)
#   bash ~/edit/server/naver/standby.sh file 사본.zip   사본 파일 하나로 이 PC에 검수실 되살리기 (새 PC로 옮길 때)
# 저절로 바뀌지 않는다. 두 PC에서 따로 저장하면 자료가 갈라지므로 사람이 켠다.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ME="$(whoami)"
KEEP="$HOME/naver-review-standby"
DATA="$HOME/naver-review"
CFG="${EDIT_MIRROR_HOME:-$HOME/edit-mirror}/config.json"
SSHO="-o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new"
cfg() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2]) or sys.argv[3])' "$CFG" "$1" "$2" 2>/dev/null || echo "$2"; }
PEER="$(cfg peer "")"; PUSER="$(cfg peer_user rec)"; ROLE="$(cfg role "")"
newest() { ls -1 "$KEEP"/live_*.zip 2>/dev/null | sort | tail -n 1; }
about() { python3 - "$1" <<'P'
import json, sys, time, zipfile
d = json.loads(zipfile.ZipFile(sys.argv[1]).read("info.json"))
print(f"{time.strftime('%m월 %d일 %H:%M', time.localtime(d['at']))} 자료, 기사 {d['arts']}건, 승인 {d['ok']}건")
P
}
[ "$ME" != root ] || { echo "sudo 없이 실행하세요."; exit 1; }
need_backup() { [ "$ROLE" = backup ] && [ -n "$PEER" ] || { echo "이 PC는 예비 서버로 설정되어 있지 않습니다. 예비 PC에서 실행하세요."; exit 1; }; }

pull() {
    mkdir -p "$KEEP" && chmod 700 "$KEEP"
    nice -n 19 rsync -a --ignore-existing --include='live_*.zip' --exclude='*' --bwlimit=5000 -e "ssh $SSHO" "$PUSER@$PEER:naver-review/backup/live/" "$KEEP/" || return 1
    chmod 700 "$KEEP"
    [ -n "$(newest)" ] || { echo "본 PC에 아직 사본이 없습니다."; return 1; }
    python3 -B "$HERE/naver_review.py" thin "$KEEP" || return 1
    ssh $SSHO "$PUSER@$PEER" 'touch ~/naver-review/backup/peer_ok'
}

bring_up() {    # $1 사본 zip
    [ ! -e "$DATA/review.db" ] || { echo "이 PC에 이미 검수실 자료($DATA)가 있어 멈춥니다. 먼저 off 를 하거나 폴더 이름을 바꾸세요."; exit 1; }
    mkdir -p "$DATA" && chmod 700 "$DATA"
    python3 - "$1" "$DATA" <<'P'
import os, sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
for n in ("review.db", "auth.json"):
    if n not in z.namelist():
        sys.exit("계정이 들어 있지 않은 파일입니다. 웹에서 받은 [전체 자료 받기] 파일은 웹의 '되살리기'에서 쓰세요.")
    fd = os.open(os.path.join(sys.argv[2], n), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(z.read(n))
P
}

case "$1" in
setup)
    need_backup
    echo "== 1. 본 PC($PUSER@$PEER)에서 사본 가져오기"
    pull || { echo "!! 가져오지 못해 멈춥니다. 본 PC가 켜져 있는지, 본 PC 검수실이 최신인지(cd ~/edit && git pull, 10분 뒤) 확인하고 다시 실행하세요."; exit 1; }
    echo "   가져왔습니다: $(about "$(newest)")"
    echo "== 2. 10분마다 가져오도록 예약"
    sudo tee /etc/systemd/system/naver-standby.service >/dev/null <<U
[Unit]
Description=검수실 사본 가져오기 (예비 PC)
After=network-online.target
[Service]
Type=oneshot
User=$ME
ExecStart=/bin/bash $HERE/standby.sh pull
Nice=19
IOSchedulingClass=idle
TimeoutStartSec=10min
U
    sudo tee /etc/systemd/system/naver-standby.timer >/dev/null <<U
[Unit]
Description=검수실 사본 가져오기 (10분마다)
[Timer]
OnBootSec=3min
OnUnitActiveSec=10min
[Install]
WantedBy=timers.target
U
    sudo systemctl daemon-reload
    sudo systemctl enable --now naver-standby.timer >/dev/null 2>&1
    echo "끝. 본 PC 검수실의 관리 메뉴 > 백업에 '예비 PC 복사' 시각이 나오면 정상입니다."
    echo "본 PC가 멈추면 이 PC에서:  bash ~/edit/server/naver/standby.sh on"
    ;;
pull)
    need_backup
    [ ! -e "$DATA/standby" ] || { echo "예비 검수실이 켜져 있어 가져오지 않습니다."; exit 0; }
    pull ;;
on)
    need_backup
    if [ "$2" != force ] && curl -fsS -m 6 -o /dev/null "http://$PEER/naver/" 2>/dev/null; then
        echo "본 PC의 검수실(http://$PEER/naver/)이 아직 살아 있습니다. 둘 다 켜면 자료가 갈라집니다."
        echo "정말 켜려면:  bash ~/edit/server/naver/standby.sh on force"; exit 1
    fi
    [ -e "$DATA/standby" ] || pull >/dev/null 2>&1 || true      # 본 PC가 켜져 있으면 마지막 사본까지
    F="$(newest)"; [ -n "$F" ] || { echo "가져온 사본이 없습니다. 본 PC가 살아 있을 때 setup 을 먼저 해야 합니다."; exit 1; }
    echo "이 자료로 켭니다: $(about "$F")"
    bring_up "$F"
    touch "$DATA/standby"
    bash "$HERE/install.sh" || echo "!! 마지막 확인이 끝나지 않았습니다. 아래 주소가 열리는지 직접 확인하세요."
    echo
    echo "검수자에게 이 주소를 알려 주세요:  http://$(hostname -I | awk '{print $1}')/naver/"
    echo "이름과 비밀번호는 그대로입니다. 본 PC가 살아나면 옮기는 방법은 화면 위 안내를 보세요."
    ;;
off)
    [ -e "$DATA/standby" ] || { echo "예비 검수실이 켜져 있지 않습니다."; exit 1; }
    bash "$HERE/install.sh" remove
    T="$HOME/naver-review-used-$(date +%Y%m%d-%H%M)"
    mv "$DATA" "$T"
    echo "예비 검수실을 껐습니다. 쓰던 자료는 $T 에 있습니다."
    ;;
file)
    [ -f "$2" ] || { echo "사본 파일을 적어 주세요: standby.sh file 사본.zip"; exit 1; }
    echo "이 자료로 되살립니다: $(about "$2")"
    bring_up "$2"
    bash "$HERE/install.sh"
    ;;
*)
    F="$(newest)"
    if [ -n "$F" ]; then echo "가장 최근 사본: $(about "$F")"; echo "가진 사본: $(ls -1 "$KEEP"/live_*.zip | wc -l)개 ($KEEP)"; else echo "가져온 사본이 없습니다."; fi
    systemctl is-active -q naver-standby.timer 2>/dev/null && echo "10분마다 가져오기: 켜짐" || echo "10분마다 가져오기: 꺼짐 (setup 필요)"
    [ -e "$DATA/standby" ] && echo "예비 검수실: 켜져 있음" || echo "예비 검수실: 꺼져 있음"
    ;;
esac
