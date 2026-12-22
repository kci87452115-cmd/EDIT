#!/bin/bash
# 네이버 입점 검수실 설치 (메인 녹음 PC에서 한 번)
#   cd ~/edit && git pull && bash server/naver/install.sh
# 녹음 프로그램과 녹음 파일은 건드리지 않는다. 지우기: bash server/naver/install.sh remove
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ME="$(whoami)"
UNIT=/etc/systemd/system/naver-review.service
CONF=/etc/nginx/edit-extra/naver.conf
[ "$ME" != root ] || { echo "sudo 없이 rec 계정으로 실행하세요."; exit 1; }
[ "$HERE" = "$HOME/edit/server/naver" ] || { echo "$HOME/edit 저장소에서 실행하세요 (지금: $HERE)"; exit 1; }

if [ "$1" = remove ]; then
    sudo systemctl disable --now naver-review 2>/dev/null || true
    sudo rm -f "$UNIT" "$CONF" && sudo systemctl daemon-reload
    sudo nginx -t -q && sudo systemctl reload nginx
    rm -f "$HOME/naver-review/installed"
    echo "검수실을 껐습니다. 자료는 $HOME/naver-review 에 그대로 있습니다."; exit 0
fi

grep -q edit-extra /etc/nginx/sites-available/edit 2>/dev/null || { echo "먼저 bash ~/edit/server/install.sh 를 실행하세요."; exit 1; }
if ! systemctl is-active -q naver-review && ss -ltnH 'sport = :8091' | grep -q .; then
    echo "8091 포트를 다른 프로그램이 쓰고 있어 멈춥니다."; exit 1
fi

echo "== 1. 사이트 관리자 (나머지 계정은 나중에 웹의 관리 메뉴에서 추가)"
mkdir -p "$HOME/naver-review" && chmod 700 "$HOME/naver-review"
grep -q '"users"' "$HOME/naver-review/auth.json" 2>/dev/null || python3 "$HERE/naver_review.py" admin

echo "== 2. 서비스 (녹음보다 낮은 우선순위, 메모리 1GB까지)"
sudo tee "$UNIT" >/dev/null <<U
[Unit]
Description=네이버 입점 검수실 (rec.local/naver/)
After=network.target
[Service]
User=$ME
ExecStart=/usr/bin/python3 $HERE/naver_review.py
Restart=always
RestartSec=5
Nice=15
IOSchedulingClass=idle
CPUWeight=20
MemoryMax=1G
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
sudo systemctl daemon-reload
sudo systemctl enable naver-review >/dev/null 2>&1
sudo systemctl restart naver-review

echo "== 3. 웹 주소 /naver/"
sudo tee "$CONF" >/dev/null <<'N'
# 네이버 입점 검수실 — server/naver/install.sh 가 만듦
location = /naver { return 301 /naver/; }
location ^~ /naver/ {
    proxy_pass http://127.0.0.1:8091/;
    proxy_set_header X-Real-IP $remote_addr;
    client_max_body_size 60m;
    proxy_read_timeout 120s;
}
N
if sudo nginx -t -q; then sudo systemctl reload nginx
else sudo rm -f "$CONF"; echo "!! nginx 설정 오류라 연결을 되돌렸습니다. 녹음 웹은 그대로입니다."; exit 1; fi

echo "== 4. rec.local 바로가기"
touch "$HOME/naver-review/installed"
sudo systemctl restart edit-mirror
sleep 3
curl -s -o /dev/null -w "검수실: HTTP %{http_code}\n" http://localhost/naver/
curl -s -o /dev/null -w "녹음 웹 첫 화면: HTTP %{http_code}\n" http://localhost/
echo "둘 다 200이면 끝. http://$(hostname).local/ 의 바로가기 > 네이버 입점 검수실"
