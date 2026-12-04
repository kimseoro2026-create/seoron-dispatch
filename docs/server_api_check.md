# 국내 서버에서 플랫폼 API 접속 시험 (2026-12-04)

배포 앱(Streamlit Cloud, 해외 서버)은 플랫폼 웹 방화벽에 막혀 실시간 API를 못 씁니다(2026-12-02 확인).
네이버 클라우드 같은 국내 서버로 옮기기 전에, **그 서버에서 API가 실제로 되는지** 이 시험으로 확정합니다.

시험 도구: `tools/check_api_access.py`

- 네 API(심평원 병원기본목록 · 행안부 인구 · 기상청 단기예보 · ODsay 길찾기)를 한 번씩만 부릅니다.
- 결과를 **정상 / 방화벽 차단 / 키 문제 / 공급자 서버 오류 / 연결 실패**로 나눠 보여줍니다.
- 키 값은 화면과 결과 파일에 쓰지 않습니다.
- 하나라도 정상이 아니면 끝 코드가 1입니다.

2026-12-04 국내 PC에서 시험한 결과: 4개 모두 정상. 인구 API가 처음 한 번 HTTP 503(공급자 서버 오류)을 냈고, 20초 뒤 다시 하니 정상이었습니다.

2026-12-05 네이버 클라우드 Micro Server(KR-1, Ubuntu 24.04)에서 시험한 결과: **4개 모두 정상**. 허용 IP 등록 없이 개발단계 키로 호출되었습니다.

---

## 1. 서버 만들기 (사용자께서 직접)

1. ncloud.com에 가입하고 결제 수단을 등록합니다(Micro Server 1년 무료 조건).
2. 콘솔에서 Micro Server를 만듭니다. 운영체제는 Ubuntu를 고릅니다.
3. 접속: 콘솔에서 서버 선택 → [서버 관리 및 설정 변경] → [관리자 비밀번호 확인]에 `.pem` 파일을 올려 root 비밀번호를 꺼낸 뒤 `ssh root@공인IP`로 접속합니다(.pem 으로 바로 로그인되지는 않았습니다).
   - Windows 명령 프롬프트에서는 비밀번호 붙여넣기가 잘 안 될 수 있습니다. 메모장에서 글자만 복사해 오른쪽 클릭으로 붙여넣거나, Ctrl+V가 되는 터미널을 씁니다.

비밀번호와 접속 키는 대화창에 붙여넣지 마세요. 메뉴가 헷갈리면 화면을 캡처해 보내 주시면 됩니다.

## 2. 서버에서 실행할 명령

SSH로 서버에 들어간 뒤 한 줄씩 실행합니다.

```bash
sudo apt-get update && sudo apt-get install -y git python3-venv
git clone https://github.com/kimseoro2026-create/seoron-dispatch.git
cd seoron-dispatch
python3 -m venv .venv && . .venv/bin/activate
pip install requests pyyaml python-dotenv pandas
```

인증키는 서버 안에서 직접 넣습니다(저장소에는 들어가지 않습니다).

```bash
nano .env
```

열린 화면에 아래 한 줄을 적고 저장합니다(Ctrl+O, Enter, Ctrl+X). `=` 뒤에 플랫폼 인증키를 따옴표 없이 넣습니다.
nano 화면이 제대로 안 보이면 대신 `read -rp "KEY: " K && echo "KOREACONNECT_API_USER_KEY_ID=$K" > .env && unset K && clear` 를 실행하고 `KEY:` 뒤에 키만 붙여넣습니다.
키가 PC와 같은지는 길이와 해시 앞 8자리로 비교합니다(키 값은 나오지 않음):
`python -c "import hashlib,dotenv;v=dotenv.dotenv_values('.env')['KOREACONNECT_API_USER_KEY_ID'];print(len(v),hashlib.sha256(v.encode()).hexdigest()[:8])"`

```bash
KOREACONNECT_API_USER_KEY_ID=
```

시험을 실행합니다.

```bash
python -m tools.check_api_access --show-ip --json check_result.json
```

- `--show-ip`: 이 서버의 공인 IP를 보여줍니다(api.ipify.org에 한 번 물어봅니다). 운영처에 허용 IP 등록을 문의할 때 씁니다.
- `--json`: 결과를 파일로도 남깁니다. 키는 들어가지 않습니다.

## 3. 결과 읽기

| 표시 | 뜻 | 할 일 |
|---|---|---|
| 정상 | 이 서버에서 그 API를 쓸 수 있음 | 없음 |
| 방화벽 차단 | 플랫폼이 이 서버의 IP를 막음 | 표시된 공인 IP를 운영처에 알리고 허용 등록이 필요한지 문의 |
| 키 문제 | 키가 없거나, 그 API 사용 승인이 안 됨 | 플랫폼 마이페이지에서 키와 승인 상태 확인 |
| 공급자 서버 오류 | 플랫폼 쪽 일시 오류(HTTP 5xx) | 잠시 뒤 다시 실행 |
| 연결 실패 / 시간 초과 | 서버가 바깥으로 나가지 못함 | 서버 네트워크(ACG 바깥 방향)·DNS 확인 |

화면에 나온 결과를 복사해 보내 주시면, 다음 단계(앱을 옮길지, 어떤 방식으로 옮길지)를 같이 정하겠습니다.

## 4. 시험이 끝나면

- 계속 쓰지 않을 서버라면 `.env`를 지우고(`rm .env`) 콘솔에서 서버를 반납합니다. 무료 1년이 지나 반납하지 않은 Micro Server는 자동으로 요금이 나갑니다.
- 앱을 옮기기로 하면 이 서버를 그대로 써도 됩니다.
