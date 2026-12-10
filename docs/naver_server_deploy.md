# 네이버 클라우드 새 서버에 앱 올리기 (심사용 본 링크, 2026-12-07)

목표: 심사(12/11~14) 동안 **국내 서버**에서 앱을 열어 실시간 공공 API(병원 검색·날씨·대중교통)가 동작하게 한다.
예비 링크는 지금 Streamlit Cloud 그대로 둔다.

- 서버 공인 IP와 접속 주소는 **이 저장소에 적지 않는다**(공개 저장소). 아래 `<공인IP>` 자리에 직접 넣는다.
- 비밀번호·인증키·`.pem` 파일 내용은 대화창에 붙여넣지 않는다. 메뉴가 헷갈리면 화면을 캡처해 보낸다.
- 예상 시간: 서버 만들기 30분 + 설치·설정 2~3시간 + 점검 1시간.

---

## 1. 서버 만들기 (콘솔, 사용자께서 직접)

ncloud.com → 콘솔 → **Services → Compute → Server → [서버 생성]**

| 항목 | 고를 것 | 이유 |
|---|---|---|
| 서버 이미지 | **Ubuntu 24.04** | 12/5 Micro 시험과 같은 운영체제(파이썬 3.12 기본) |
| VPC · Subnet | Micro 때 만든 VPC와 **Public Subnet** | 공인 IP를 붙이려면 Public Subnet이어야 함 |
| 서버 타입 · 스펙 | **vCPU 2개 · 메모리 4GB 이상** (여유를 두려면 4개 · 8GB) | 여러 명이 동시에 AI 배정을 돌려도 버티게 |
| 스토리지 | SSD, 기본 크기 | 앱·자료 합쳐 수백 MB |
| 인증키 | Micro 때 받은 `.pem` 그대로 쓰거나 새로 만들기 | root 비밀번호를 꺼낼 때 필요 |
| 공인 IP | 화면에 항목이 있으면 **새로 할당**. 없으면 만든 뒤 **Server → Public IP → [공인 IP 신청]**에서 이 서버에 할당 | 인터넷에서 들어오는 주소 |

### 접근 제어(ACG) — 들어오는 길 열기

**Server → ACG**에서 이 서버의 ACG를 고르고 **Inbound 규칙**을 아래처럼 둔다.

| 프로토콜 | 접근 소스 | 포트 | 용도 |
|---|---|---|---|
| TCP | **내 IP만**(화면의 [myIp] 단추) | 22 | 서버 접속(SSH) |
| TCP | 0.0.0.0/0 | 80 | 인증서 발급·https로 넘기기 |
| TCP | 0.0.0.0/0 | 443 | 심사위원 접속(https) |

8501(Streamlit) 포트는 **열지 않는다**. 바깥에서는 443(Caddy)으로만 들어오고, Caddy가 서버 안에서 8501로 넘긴다.

### 접속

12/5와 같다. 서버 선택 → [서버 관리 및 설정 변경] → [관리자 비밀번호 확인]에 `.pem`을 올려 root 비밀번호를 꺼낸 뒤:

```bash
ssh root@<공인IP>
```

Windows 명령 프롬프트는 비밀번호 붙여넣기가 잘 안 될 수 있다. 앱 터미널(Ctrl+V)을 쓴다.

---

## 2. 앱 설치 (서버 안에서)

```bash
timedatectl set-timezone Asia/Seoul
apt-get update && apt-get install -y git python3-venv
git clone https://github.com/kimseoro2026-create/seoron-dispatch.git
cd seoron-dispatch
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

### 비밀값 넣기 (사용자께서 직접)

**인증키** — 12/5와 같은 방법. 키만 붙여넣는다.

```bash
read -rp "KEY: " K && echo "KOREACONNECT_API_USER_KEY_ID=$K" > .env && unset K && clear
```

PC와 같은 키인지 길이·해시 앞 8자리로 비교(키 값은 나오지 않음):

```bash
python -c "import hashlib,dotenv;v=dotenv.dotenv_values('.env')['KOREACONNECT_API_USER_KEY_ID'];print(len(v),hashlib.sha256(v.encode()).hexdigest()[:8])"
```

**로그인 아이디** — Streamlit Cloud 앱 설정의 Secrets 내용을 그대로 옮긴다(형식은 `docs/trial_login.md`).

```bash
nano .streamlit/secrets.toml
```

### API 시험

```bash
python -m tools.check_api_access
```

4개 모두 '정상'이어야 다음으로 넘어간다.

---

## 3. 앱 상시 실행 (서버가 재시작돼도 저절로 켜짐)

```bash
cat > /etc/systemd/system/seoron.service <<'EOF'
[Unit]
Description=seoron-dispatch streamlit
After=network-online.target

[Service]
WorkingDirectory=/root/seoron-dispatch
ExecStart=/root/seoron-dispatch/.venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1 --server.port 8501 --server.headless true
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload && systemctl enable --now seoron
systemctl status seoron --no-pager
```

`active (running)`이 보이면 된다.

---

## 4. https 주소 (도메인 없이 sslip.io + Caddy)

주소는 `https://<공인IP의 점을 -로 바꾼 것>.sslip.io` 이다. 예: IP가 `1.2.3.4` 면 `https://1-2-3-4.sslip.io`.

```bash
apt-get install -y caddy
cat > /etc/caddy/Caddyfile <<'EOF'
<공인IP의 점을 -로>.sslip.io {
    reverse_proxy 127.0.0.1:8501
}
EOF
systemctl restart caddy
systemctl status caddy --no-pager
```

- Caddy가 인증서(Let's Encrypt)를 받고 자동으로 갱신한다. 처음 1~2분 걸릴 수 있다.
- `apt-get install caddy`가 패키지를 못 찾으면 Caddy 공식 설치 안내(caddyserver.com/docs/install의 Debian/Ubuntu 항목)를 따른다.
- 인증서 발급이 실패하면 ACG 80·443이 열렸는지 먼저 본다.

---

## 5. 점검 (휴대폰·PC 브라우저에서)

1. `https://...sslip.io` 가 열리고 로그인 화면이 나온다(자물쇠 표시, 경고 없음).
2. 오늘의 현황 → 날씨 칸: **"기상청 단기예보 API에서 방금 받은 예보입니다(실시간 호출 성공)"**, 오늘·내일 표.
3. 요청 접수 → 병원 찾기: 실시간 검색 결과가 나온다(방화벽 안내가 나오면 안 됨).
4. 하루 배정 비교 → AI 계산이 30초 안에 끝난다. 두세 명이 동시에 눌러도 멈추지 않는다.

---

## 6. 운영 중 할 일

| 일 | 언제 | 명령 |
|---|---|---|
| 새 코드 반영 | push 했을 때만(12/10 이후 멈춤) | `cd /root/seoron-dispatch && git pull && systemctl restart seoron` |
| 앱 기록 보기 | 이상할 때 | `journalctl -u seoron -n 50 --no-pager` |
| 앱 다시 켜기 | 멈췄을 때 | `systemctl restart seoron` |
| 접속 확인 | 심사 기간 하루 한 번 | 휴대폰으로 링크 열기 |

- 화면이 받은 날씨 예보는 `data/raw/weather_forecast_live.csv`(git 밖)에 저장된다. 그래서 `git pull`이 "로컬 변경" 때문에 멈추지 않는다.
- 이 수정(2026-12-07) 전 코드로 받은 예보가 남아 있어 한 번 더 멈추면, 그때만
  `git checkout -- data/raw/weather_forecast.csv && git pull && systemctl restart seoron`

## 7. 끝나면

- 계속 쓰지 않으면 `rm /root/seoron-dispatch/.env /root/seoron-dispatch/.streamlit/secrets.toml` 후 콘솔에서 **서버와 공인 IP를 둘 다** 반납한다.
- 예전 Micro 서버도 같은 방법으로 반납한다.

## 8. 웹 신청 페이지 (/apply, 2026-12-09)

본 앱과 따로 작은 Streamlit 하나를 8502에 띄우고, Caddy가 `/apply`만 그쪽으로 넘깁니다. ACG(포트)는 바꾸지 않습니다.

```bash
cd /root/seoron-dispatch && git pull
cat > /etc/systemd/system/seoron-apply.service <<'UNIT'
[Unit]
Description=seoron-dispatch apply page
After=network-online.target

[Service]
WorkingDirectory=/root/seoron-dispatch
ExecStart=/root/seoron-dispatch/.venv/bin/python -m streamlit run app/apply.py --server.address 127.0.0.1 --server.port 8502 --server.baseUrlPath apply --server.headless true
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable --now seoron-apply
systemctl restart seoron
```

Caddyfile은 `handle /apply*`를 본 앱보다 **앞에** 둡니다.

```
<공인IP의 점을 -로>.sslip.io {
    handle /apply* {
        reverse_proxy 127.0.0.1:8502
    }
    handle {
        reverse_proxy 127.0.0.1:8501
    }
}
```

`systemctl restart caddy` 후 휴대폰으로 `https://...sslip.io/apply` 를 열어 가상 정보로 1건 내고, 본 앱 지원자 리스트에 1분 안에 들어오는지 봅니다.

- 수신함 `data/store/web_applications.db`는 git 밖이라 `git pull`이 멈추지 않습니다.
- 예비 링크(Streamlit Cloud)에는 신청 페이지를 두지 않습니다. 다시 켜질 때 파일이 지워져 신청이 사라집니다.
- 끝나면 `systemctl disable --now seoron-apply` 하고 수신함 파일을 지웁니다.

## 9. 탭 아이콘·링크 미리보기 (2026-12-09)

- **탭 아이콘·탭 제목**은 앱 코드에 들어 있습니다(`git pull` + 재시작만 하면 됨). 탭 제목은 `오늘의 현황 · 서로ON`, 신청 페이지는 `돌봄인력 지원 · 서로ON`.
- **링크 미리보기(카카오톡 공유 카드)**는 서버 설정이 필요합니다. Streamlit은 화면을 자바스크립트로 그려서, 카카오톡 미리보기 봇은 앱이 넣는 설정을 읽지 못합니다. 그래서 Caddy가 **미리보기 봇에게만** `web/og/*.html`(제목·설명·그림만 있는 작은 페이지)을 줍니다. 사람에게는 앱이 그대로 열립니다.
- 그림·아이콘 파일은 저장소 `web/` 폴더에 있습니다. Caddy는 `/root` 아래를 읽을 수 없어서 `/srv/seoron-web`으로 복사합니다.

```bash
cd /root/seoron-dispatch && git pull
SITE=https://<공인IP의 점을 -로>.sslip.io          # 예: https://1-2-3-4.sslip.io (끝에 / 없이)
mkdir -p /srv/seoron-web && cp -r web/. /srv/seoron-web/
sed -i "s#__SITE__#$SITE#g" /srv/seoron-web/og/*.html
chmod -R a+rX /srv/seoron-web
systemctl restart seoron seoron-apply
```

Caddyfile 전체(8절의 /apply 포함). `route` 안은 적힌 순서대로 봅니다.

```
<공인IP의 점을 -로>.sslip.io {
    header X-Robots-Tag "noindex, nofollow"

    @preview_bot header_regexp User-Agent (?i)(kakaotalk-scrap|facebookexternalhit|twitterbot|slackbot|discordbot|telegrambot|linkedinbot|whatsapp)
    @static path /og/* /favicon.ico /apple-touch-icon.png /apple-touch-icon-precomposed.png /icon-512.png /robots.txt
    @bot_apply {
        header_regexp User-Agent (?i)(kakaotalk-scrap|facebookexternalhit|twitterbot|slackbot|discordbot|telegrambot|linkedinbot|whatsapp)
        path /apply*
    }

    route {
        handle @static {
            root * /srv/seoron-web
            rewrite /apple-touch-icon-precomposed.png /apple-touch-icon.png
            file_server
        }
        handle @bot_apply {
            root * /srv/seoron-web
            rewrite * /og/apply.html
            file_server
        }
        handle @preview_bot {
            root * /srv/seoron-web
            rewrite * /og/main.html
            file_server
        }
        handle /apply* {
            reverse_proxy 127.0.0.1:8502
        }
        handle {
            reverse_proxy 127.0.0.1:8501
        }
    }
}
```

```bash
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && systemctl reload caddy
```

**점검**

```bash
curl -s -A "kakaotalk-scrap/1.0" $SITE/apply | grep og:          # og:title "돌봄인력 지원서 · 서로ON" 등이 보이면 됨
curl -s -A "kakaotalk-scrap/1.0" $SITE/ | grep og:title           # "서로ON 돌봄배정"
curl -sI $SITE/og/apply.png | head -1                             # HTTP/2 200
curl -s $SITE/ | grep -c og:title                                 # 0 (사람에게는 앱 그대로)
```

- 카카오톡은 미리보기를 한동안 저장해 둡니다. 설정 전에 링크를 한 번 보냈다면, 카카오 디벨로퍼스의 **공유 디버거**(developers.kakao.com/tool/debugger/sharing)에서 주소를 넣고 "캐시 초기화"를 누릅니다(카카오 계정 로그인 필요).
- `X-Robots-Tag`와 `robots.txt`는 검색 엔진에 이 서버가 나오지 않게 합니다. 미리보기 봇은 `robots.txt`에서 따로 허용합니다.
- 코드를 다시 받은 뒤 `web/`의 그림을 바꿨다면 위의 `cp`·`sed` 두 줄만 다시 합니다.

## 10. 도메인 연결 (on2care.com, 2026-12-10)

심사·시연 주소를 `https://www.on2care.com`으로 쓴다. sslip.io 주소도 그대로 열린다(같은 서버, 같은 앱).

1. **가비아 DNS 관리툴**(`dns.gabia.com`, 도메인 상세의 'DNS 호스트' 메뉴가 아님) → `on2care.com` 설정 → 레코드 수정:
   A `@` → `<공인IP>`, A `www` → `<공인IP>`, TTL 600. 네임서버는 가비아 기본값 그대로 둔다.
2. 반영 확인(PC): `nslookup www.on2care.com 8.8.8.8` 의 Address 가 공인 IP 이면 다음으로. 반영 전에 3을 하면 인증서 발급이 실패한다.
3. 서버(SSH 접속 후, 프롬프트가 `root@...#` 인지 확인):

```bash
cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-1210
sed -i -E 's#^([0-9-]+\.sslip\.io) \{#\1, on2care.com, www.on2care.com {#' /etc/caddy/Caddyfile
grep -n sslip /etc/caddy/Caddyfile        # 1:<…>.sslip.io, on2care.com, www.on2care.com {
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && systemctl reload caddy
cd /root/seoron-dispatch && rm -rf /srv/seoron-web && mkdir -p /srv/seoron-web && cp -r web/. /srv/seoron-web/ \
  && sed -i "s#__SITE__#https://www.on2care.com#g" /srv/seoron-web/og/*.html && chmod -R a+rX /srv/seoron-web
```

- Caddy가 새 주소의 인증서를 자동으로 받고 갱신한다. 되돌리기: `cp /etc/caddy/Caddyfile.bak-1210 /etc/caddy/Caddyfile && systemctl reload caddy`.
- 링크 미리보기(9절)의 주소는 이제 `https://www.on2care.com`이다. `web/`을 다시 복사할 때 `SITE`도 이 주소로 쓴다.
- 도메인 만기 2027-12-10(가비아). 계속 쓰지 않으면 연장하지 않으면 된다.
