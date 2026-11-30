#!/bin/bash
# 녹음 상태를 ~/Recordings/rec_status.json 으로 남긴다 (ESP8266 LCD 모니터가 읽음)
#   rec_status.sh AM   (또는 FM)  — 10초 간격으로 6번 쓰고 끝남. rec-status.timer 가 1분마다 실행
#   웹 주소: AM PC http://녹음PC/rec/rec_status.json , FM PC http://FM PC/rec-fm/rec_status.json
# 내용: age=마지막 녹음 파일이 바뀐 뒤 지난 초, size=그 파일 크기, rr=rr_rec.py 실행 중,
#       rtl=rtl_fm 수신 중, disk=녹음 디스크 사용률(%),
#       lv=최근 10초 음량(0.25초마다 RMS dB, -90~0, 40개) · lvf=같은 것 0.125초마다(80개)
#       db=평균 · mute=10초 내내 -50dB 아래면 1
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
    path=$(echo "$newest" | cut -d' ' -f3-)
  else
    size=0; file=""; age=999999; path=""
  fi
  lv=""; lvf=""; db=-90; mute=0
  if [ -n "$path" ] && [ "$age" -lt 120 ] && command -v ffmpeg >/dev/null; then
    # 0.125초마다 RMS dB (lvf, 약 80개) → 두 개씩 묶어 0.25초 값(lv, 약 40개)
    lvf=$(timeout 8 nice -n 19 ffmpeg -nostdin -hide_banner -loglevel error -sseof -10.5 -i "$path" -t 10 -ac 1 \
         -af "aresample=8000,asetnsamples=n=1000:p=0,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-" \
         -f null - 2>/dev/null | grep -o 'RMS_level=[-0-9.inf]*' | cut -d= -f2 \
         | awk '{v=($1=="-inf")?-90:int($1); if(v<-90)v=-90; if(v>0)v=0; printf "%s%d",(NR>1?",":""),v}')
    if [ -n "$lvf" ]; then
      lv=$(echo "$lvf" | tr ',' '\n' | awk 'NR%2==1{a=$1;next}{p=(10^(a/10)+10^($1/10))/2; v=int(10*log(p)/log(10)); if(v<-90)v=-90; printf "%s%d",(n++?",":""),v}')
      read -r db mute < <(echo "$lvf" | tr ',' '\n' | awk '{s+=$1; if($1>m||NR==1)m=$1} END{printf "%d %d", (NR?s/NR:-90), (m<-50)}')
    fi
  fi
  pgrep -f 'python[0-9.]* .*rr_rec\.py' >/dev/null && rr=1 || rr=0
  pgrep -x rtl_fm >/dev/null && rtl=1 || rtl=0
  disk=$(df --output=pcent "$REC_DIR" 2>/dev/null | tail -1 | tr -dc '0-9')
  printf '{"name":"%s","age":%d,"size":%d,"rr":%d,"rtl":%d,"disk":%d,"db":%d,"mute":%d,"time":"%s","file":"%s","lv":[%s],"lvf":[%s]}\n' "$NAME" "$age" "${size:-0}" "$rr" "$rtl" "${disk:-0}" "${db:--90}" "${mute:-0}" "$(date +%H:%M:%S)" "$file" "$lv" "$lvf" > "$OUT.tmp" && mv -f "$OUT.tmp" "$OUT"
}

for i in 1 2 3 4 5 6; do
  write_status
  [ "$i" -lt 6 ] && sleep 10
done
exit 0
