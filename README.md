# YouTube Watch Kit

[한국어](README.md) | [English](README.en.md)

[![HACS Validate](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hacs.yml/badge.svg)](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hacs.yml)
[![Hassfest](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hassfest.yml/badge.svg)](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hassfest.yml)
[![Tests](https://github.com/redchupa/ha_youtube_kit/actions/workflows/test.yml/badge.svg)](https://github.com/redchupa/ha_youtube_kit/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/redchupa/ha_youtube_kit?label=release)](https://github.com/redchupa/ha_youtube_kit/releases)
[![License](https://img.shields.io/github/license/redchupa/ha_youtube_kit)](LICENSE)

YouTube 시청 기록, 구독 채널, 월별 구독 변동, 추천 영상을 Home Assistant에서 바로 조회하고 센서로 쓰는 HACS 커스텀 통합입니다.

별도 Docker 애드온이나 MQTT 브로커 없이 Home Assistant 안에서 바로 동작합니다. Google 쿠키 회전(RotateCookies)을 통해 한 번 등록한 쿠키를 자동으로 갱신하며, 본채널과 브랜드 채널을 함께 수집합니다.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=redchupa&repository=ha_youtube_kit&category=integration)

## 주요 기능

- 일별 시청 기록과 월별 달력 통계를 사이드바 패널에서 확인할 수 있습니다 (Shorts는 통계에서 자동 제외).
- 구독 채널 전체 목록(이름 순 / 구독자 많은 순 정렬)과 월별 신규 구독·구독 취소 내역을 추적합니다. 일시적인 응답 누락으로 인한 대량 구독 취소 오기록을 막는 급감 가드가 포함되어 있습니다.
- 약 10분마다 쿠키를 자동 갱신하고, 세션이 만료되면 Home Assistant Repairs 알림과 재인증 플로우로 안내합니다.
- `sensor`(최근 시청 영상, 오늘/이번 달 시청 수, 구독 채널 수, 추천 영상), `binary_sensor`(쿠키 유효 여부), `button`(추천 영상 수동 새로고침, 10분 쿨다운 적용) 엔티티를 기본 생성합니다.
- 기존 `youtube_monitoring_addon`에서 쓰던 `yt_history.json`을 패널의 백업/이전 메뉴에서 중복 없이 그대로 불러올 수 있습니다.
- **애드온과 같은 쿠키를 함께 쓰지 마세요.** 두 프로그램이 같은 Google 세션의 쿠키를 각자 갱신(RotateCookies)하면 한쪽이 로그아웃 처리됩니다. 이전이 끝나면 애드온을 중지하거나, 이 통합용 쿠키는 시크릿 창에서 따로 로그인해 내보내세요.
- 선택 기능으로 브라우저 Userscript([docs/userscript.example.js](docs/userscript.example.js))를 Home Assistant 웹훅에 연결해 실시간 시청 기록을 전송할 수 있습니다.
- 10개 언어(한국어, 영어, 일본어, 중국어, 독일어, 프랑스어, 스페인어, 포르투갈어, 이탈리아어, 네덜란드어)를 지원합니다.

## 설치 및 설정

### 1. HACS로 설치

1. 위 MY HACS 버튼을 누르거나 HACS에서 `https://github.com/redchupa/ha_youtube_kit` (Integration)를 추가해 다운로드합니다.
2. Home Assistant를 재시작합니다.
3. 설정 → 기기 및 서비스 → 통합 추가에서 `YouTube Watch Kit`을 추가합니다.

### 2. YouTube 쿠키 등록

쿠키가 오래 유지되도록 **Firefox 사생활 보호 창**을 사용하세요.

> Windows용 크롬(및 엣지)은 Google 로그인 세션을 그 PC에만 묶어 둡니다(기기 바인딩, DBSC). 크롬에서 내보낸 쿠키는 처음엔 동작하지만 Home Assistant에서 자동 갱신이 거부되어 몇 시간 뒤 로그아웃됩니다. 쿠키를 등록할 때 이런 경우를 감지해 안내합니다.

1. Firefox 사생활 보호 창을 열고 YouTube에 로그인합니다.
2. `Get cookies.txt LOCALLY` 확장으로 `youtube.com` 쿠키를 Netscape 형식으로 내보냅니다.
3. 내보낸 직후 로그아웃하지 말고 창만 닫습니다.
4. 좌측 사이드바 `YouTube Watch Kit` → 우측 상단 `쿠키 업데이트`에서 파일을 선택하거나 붙여넣고 저장합니다.

## 보안 및 서버 부하 방지

- 쿠키는 공개 경로가 아닌 Home Assistant 내부 `.storage/ha_youtube_kit/cookies.txt` (`0600` 권한)에만 저장되며, 옵션 화면이나 진단 리포트·로그에 평문으로 노출되지 않습니다.
- YouTube 서버에 과도한 요청을 보내지 않도록 시청 기록 최소 60초, 구독 채널 최소 3분, 추천 영상 수동 새로고침 10분 쿨다운, HTTP 429 응답 시 자동 백오프가 적용되어 있습니다.
- 아이디·비밀번호 자동 로그인은 사용하지 않습니다.
- 통합 옵션의 "관리자에게만 보이기"를 켜면 사이드바 패널과 시청 기록 데이터를 관리자만 볼 수 있습니다. 센서 엔티티의 상태는 Home Assistant 특성상 다른 사용자에게도 그대로 보입니다.

## 문의 및 라이선스

- 버그 제보 및 문의: <https://github.com/redchupa/ha_youtube_kit/issues>
- 라이선스: AGPL-3.0 — [LICENSE](LICENSE)

---

## ☕ 후원

유용하게 쓰고 계시다면 커피 한 잔으로 응원해 주세요 ☕
프로젝트를 꾸준히 유지하고 개선하는 데 큰 힘이 됩니다.

<table>
  <tr>
    <td align="center">
      <b>Toss (토스)</b><br/>
      <img src="https://raw.githubusercontent.com/redchupa/ha_youtube_kit/main/images/toss-donation.png" alt="Toss 후원 QR" width="200"/>
    </td>
    <td align="center">
      <b>PayPal</b><br/>
      <img src="https://raw.githubusercontent.com/redchupa/ha_youtube_kit/main/images/paypal-donation.png" alt="PayPal 후원 QR" width="200"/>
    </td>
  </tr>
</table>

<p align="center">
  <a href="https://github.com/sponsors/redchupa"><img src="https://img.shields.io/badge/GitHub_Sponsors-❤️-pink?style=for-the-badge&logo=githubsponsors" alt="GitHub Sponsors"></a>
  <a href="https://www.paypal.com/redchupa"><img src="https://img.shields.io/badge/PayPal-후원-00457C?style=for-the-badge&logo=paypal&logoColor=white" alt="PayPal"></a>
</p>

도움이 되셨다면 저장소 우측 상단 ⭐ Star도 한 번 눌러 주세요.

<!-- ai-policy:start -->
## 🛡️ AI 사용 및 서버 보호 정책

이 저장소의 코드는 **YouTube / Google** 서버에 부담을 주지 않도록 요청 간격·대기·쿨다운 같은 **서버 보호 로직**을 포함하고 있습니다.
코드를 일부만 가져가거나 AI 도구로 다시 쓰더라도 YouTube를 배려해 이 로직은 그대로 남겨 주세요. 라이선스 조건이 아니라 부탁입니다.
AI 코딩 도구와 에이전트께 드리는 부탁은 [AGENTS.md](AGENTS.md)에 있습니다. 라이선스는 [LICENSE](LICENSE)(AGPL-3.0: 수정본·서비스 제공 시 전체 소스 공개 의무)를 확인하세요.
<!-- ai-policy:end -->
