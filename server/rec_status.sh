#!/bin/bash
# 녹음 상태를 ~/Recordings/rec_status.json 으로 남긴다 (ESP8266 LCD 모니터가 읽음)
#   rec_status.sh AM   (또는 FM)  — 10초 간격으로 6번 쓰고 끝남. rec-status.timer 가 1분마다 실행
#   웹 주소: AM PC http://녹음PC/rec/rec_status.json , FM PC http://FM PC/rec-fm/rec_status.json
# 내용: age=마지막 녹음 파일이 바뀐 뒤 지난 초, size=그 파일 크기, rr=rr_rec.py 실행 중,
#       rtl=rtl_fm 수신 중, disk=녹음 디스크 사용률(%)
NAME="${1:-AM}"
REC_DIR="${REC_DIR:-$HOME/Recordings}"
OUT="$REC_DIR/rec_status.json"

write_status() {
  now=$(date +%s)
  newest=$(find "$REC_DIR" -maxdepth 3 -type f -name '*.mp3' -printf '%T@ %s %p\n' 2>/dev/null | sort -n | tail -1)
  if [ -n "$newest" ]; then
    mtime=${newest%%.*}
    size=$(echo "$newest" | awk '{print $2}')
    file=$(basename "$(echo "$newest" | cut -d' ' -f3-)" | tr -d '"\\')
    age=$((now - mtime))
  else
    size=0; file=""; age=999999
  fi
  pgrep -f 'python[0-9.]* .*rr_rec\.py' >/dev/null && rr=1 || rr=0
  pgrep -x rtl_fm >/dev/null && rtl=1 || rtl=0
  disk=$(df --output=pcent "$REC_DIR" 2>/dev/null | tail -1 | tr -dc '0-9')
  printf '{"name":"%s","age":%d,"size":%d,"rr":%d,"rtl":%d,"disk":%d,"time":"%s","file":"%s"}\n' "$NAME" "$age" "${size:-0}" "$rr" "$rtl" "${disk:-0}" "$(date +%H:%M:%S)" "$file" > "$OUT.tmp" && mv -f "$OUT.tmp" "$OUT"
}

for i in 1 2 3 4 5 6; do
  write_status
  [ "$i" -lt 6 ] && sleep 10
done
exit 0
