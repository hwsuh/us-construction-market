# us-construction-market

미국 건설 시황 통합 대시보드(Logicwon Workspace 의 `labor-market.html`)가 열릴 때 불러오는 **자동 수집 자료**입니다.
점심 메뉴(`milyway-menu`)와 같은 방식: GitHub Actions 가 하루 2번 자료를 모아 `data/feed.json` 에 저장하고,
대시보드는 `cdn.jsdelivr.net/gh/hwsuh/us-construction-market@main/data/feed.json` → `raw.githubusercontent.com` 순으로 받습니다.

이 저장소에는 **공개 자료만** 둡니다(뉴스 제목 · BLS · 환율 · 날씨). 대시보드 본체와 회사 자료(OCIP 명단 등)는 여기에 올리지 않습니다.

| 항목 | 출처 | 대시보드에서 쓰는 곳 |
|---|---|---|
| `updates` | Google News RSS (기업별 한국어 · 영어 검색) | 타 PJT 동향 탭의 최근 동향 표, 종합의 Texas 內 타사 PJT 표 ('자동 수집' 표시) |
| `tx_news` | Google News RSS | TeraFab 본공장 · 연구용 팹 · TI Sherman 카드 |
| `bls` | BLS Public API (시급 · CPI · 실업률 · PPI · 장비 임대) | 인건비 · 자재비 · 주요지표 카드 |
| `fx` | open.er-api.com | 원/달러 환율 |
| `om` | Open-Meteo (Taylor Fab 격자) | 주간 날씨 (브라우저가 직접 못 받을 때) |

- 수동 실행: Actions 탭 → "미국 건설 시황 자료 수집" → Run workflow
- BLS 하루 한도가 걸리면 Settings → Secrets → Actions 에 `BLS_KEY`(무료 등록 키)를 넣으면 v2 로 받습니다.
- 검색어 · 기업 추가: `scripts/collect.py` 의 `COMPANIES` · `TX_KEYS`.
- 자동 수집 기사는 제목만 모읍니다. 일정 변경 반영(게이트 매트릭스 노란 칸)은 사람이 확인한 뒤 대시보드 파일에 넣습니다.
