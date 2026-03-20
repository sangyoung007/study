# Jira + Confluence 업무보고 자동화

다음 스크립트는 아래 절차를 자동 수행합니다.

1. Jira에서 현재 사용자(`currentUser()`) 기준 최근 1일(기본 24시간) 작업 조회
2. 작업을 `완료 / 진행 / 이슈`로 자동 분류
3. 업무보고 형식 HTML 생성
4. 지정한 Confluence 페이지에 결과 반영(자동 갱신)

## 1) 준비

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

`.env` 값을 실제 Atlassian 계정 정보로 설정하세요.

## 2) 실행

```bash
python3 scripts/jira_confluence_report.py
```

옵션:

- `--dry-run`: Confluence 업데이트 없이 HTML만 출력
- `--lookback-hours 24`: 조회 시간 범위(기본 24)
- `--report-timezone Asia/Seoul`: 보고서 표기 시간대

예시:

```bash
python3 scripts/jira_confluence_report.py --lookback-hours 24 --report-timezone Asia/Seoul
```

## 3) 분류 규칙

- `완료`: Jira `statusCategory=done` 또는 상태명에 완료 계열 키워드 포함
- `이슈`: 상태/제목/라벨/이슈타입에 `block`, `imped`, `bug`, `incident`, `장애`, `리스크` 등 키워드 포함
- `진행`: 위 두 조건에 해당하지 않는 항목

## 4) Confluence 반영 방식

Confluence 페이지 본문에 아래 마커 구간을 유지/갱신합니다.

- `<!-- AUTO_WORK_REPORT_START -->`
- `<!-- AUTO_WORK_REPORT_END -->`

마커가 이미 있으면 구간만 교체하고, 없으면 페이지 하단에 자동 추가합니다.
