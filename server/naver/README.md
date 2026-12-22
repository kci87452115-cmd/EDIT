# 네이버 입점 검수실 (rec.local/naver/)

기사 엑셀을 불러와 양식 오류를 찾고, 여러 사람이 나눠 검수한 뒤 제출용 엑셀로 저장하는 웹입니다. AI는 쓰지 않습니다.

- **설치 (메인 녹음 PC에서 한 번):** `cd ~/edit && git pull && bash server/naver/install.sh`
- **업데이트:** GitHub에 올리면 녹음 PC가 1시간 안에 받아 적용합니다. 바로 받으려면 `cd ~/edit && git pull`
- **사이트 관리자 만들기 / 비밀번호 다시 정하기:** `python3 ~/edit/server/naver/naver_review.py admin 이름`
- **사이트 관리자:** 모든 계정을 추가하고 관리합니다. 기사는 보기만 합니다.
- **프로젝트 관리자:** 기사 불러오기, 설정, 담당 나누기, 제출본 저장을 하고 검수자 계정을 관리합니다.
- **검수자:** 있는 기사를 고치고 승인합니다.
- 검수자의 초기 비밀번호는 모두 `12345678`이고, 관리자 계정은 임시 비밀번호가 한 번만 보입니다. 둘 다 처음 들어올 때 바꿔야 합니다.
- **끄기:** `bash ~/edit/server/naver/install.sh remove` (자료는 남음)
- **자료:** `~/naver-review/review.db`, 매일 사본 14개는 `~/naver-review/backup/`. 최근 사본은 기존 설정 백업 zip에도 들어갑니다.
- **붙은 글자 찾기:** `words.txt`는 기사에 자주 나오는 낱말 목록입니다. 두 낱말이 붙어 있는지 볼 때만 씁니다.
- **상태 보기:** `systemctl status naver-review`, `journalctl -u naver-review -n 50`

이 저장소는 공개입니다. 기사 자료, 기자 명단, 비밀번호, TF 내부 현황은 올리지 마세요.
