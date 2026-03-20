#!/usr/bin/env python3
"""Automate Jira worklog summary and Confluence page updates."""

from __future__ import annotations

import argparse
import html
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Tuple
from zoneinfo import ZoneInfo

import requests


START_MARKER = "<!-- AUTO_WORK_REPORT_START -->"
END_MARKER = "<!-- AUTO_WORK_REPORT_END -->"
BLOCKER_KEYWORDS = ("block", "blocked", "imped", "장애", "이슈", "risk", "리스크")
DONE_KEYWORDS = ("done", "resolved", "closed", "완료", "배포")
ISSUE_TYPE_KEYWORDS = ("bug", "incident", "장애")


@dataclass
class JiraIssue:
    key: str
    summary: str
    status: str
    status_category: str
    issue_type: str
    labels: List[str]
    priority: str
    updated_raw: str
    url: str


def load_env_file(path: str = ".env") -> None:
    """Load KEY=VALUE pairs from an env file if it exists."""
    if not os.path.exists(path):
        return

    with open(path, "r", encoding="utf-8") as env_file:
        for line in env_file:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            os.environ.setdefault(key, value)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch recent Jira work and update a Confluence page."
    )
    parser.add_argument("--jira-base-url", default=os.getenv("JIRA_BASE_URL"))
    parser.add_argument("--jira-email", default=os.getenv("JIRA_EMAIL"))
    parser.add_argument("--jira-api-token", default=os.getenv("JIRA_API_TOKEN"))
    parser.add_argument(
        "--confluence-base-url",
        default=os.getenv("CONFLUENCE_BASE_URL") or os.getenv("JIRA_BASE_URL"),
    )
    parser.add_argument(
        "--confluence-email",
        default=os.getenv("CONFLUENCE_EMAIL") or os.getenv("JIRA_EMAIL"),
    )
    parser.add_argument(
        "--confluence-api-token",
        default=os.getenv("CONFLUENCE_API_TOKEN") or os.getenv("JIRA_API_TOKEN"),
    )
    parser.add_argument(
        "--confluence-page-id",
        default=os.getenv("CONFLUENCE_PAGE_ID"),
        required=os.getenv("CONFLUENCE_PAGE_ID") is None,
    )
    parser.add_argument(
        "--lookback-hours",
        type=int,
        default=int(os.getenv("JIRA_LOOKBACK_HOURS", "24")),
        help="How many hours back to search Jira issues.",
    )
    parser.add_argument(
        "--report-timezone",
        default=os.getenv("REPORT_TIMEZONE", "Asia/Seoul"),
        help="IANA timezone string for report display.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and print report HTML without updating Confluence.",
    )
    args = parser.parse_args()

    required = {
        "jira-base-url": args.jira_base_url,
        "jira-email": args.jira_email,
        "jira-api-token": args.jira_api_token,
        "confluence-base-url": args.confluence_base_url,
        "confluence-email": args.confluence_email,
        "confluence-api-token": args.confluence_api_token,
        "confluence-page-id": args.confluence_page_id,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        parser.error(f"Missing required arguments/env vars: {', '.join(missing)}")

    return args


class AtlassianClient:
    def __init__(
        self,
        jira_base_url: str,
        jira_email: str,
        jira_api_token: str,
        confluence_base_url: str,
        confluence_email: str,
        confluence_api_token: str,
    ):
        self.jira_base_url = self._normalize_jira_base(jira_base_url)
        self.confluence_base_url = self._normalize_confluence_base(confluence_base_url)
        self.jira_session = requests.Session()
        self.jira_session.auth = (jira_email, jira_api_token)
        self.jira_session.headers.update(
            {"Accept": "application/json", "Content-Type": "application/json"}
        )

        self.confluence_session = requests.Session()
        self.confluence_session.auth = (confluence_email, confluence_api_token)
        self.confluence_session.headers.update(
            {"Accept": "application/json", "Content-Type": "application/json"}
        )

    @staticmethod
    def _normalize_jira_base(base_url: str) -> str:
        base = base_url.rstrip("/")
        if base.endswith("/wiki"):
            return base[:-5]
        return base

    @staticmethod
    def _normalize_confluence_base(base_url: str) -> str:
        base = base_url.rstrip("/")
        if base.endswith("/wiki"):
            return base
        return f"{base}/wiki"

    def _raise_for_status(self, response: requests.Response, context: str) -> None:
        if response.ok:
            return
        raise RuntimeError(
            f"{context} failed ({response.status_code}): {response.text[:500]}"
        )

    def get_current_user(self) -> Dict:
        response = self.jira_session.get(f"{self.jira_base_url}/rest/api/3/myself")
        self._raise_for_status(response, "Jira current user request")
        return response.json()

    def search_recent_issues(self, lookback_hours: int = 24) -> List[JiraIssue]:
        issues: List[JiraIssue] = []
        start_at = 0
        max_results = 50
        jql = f"assignee = currentUser() AND updated >= -{lookback_hours}h ORDER BY updated DESC"
        fields = "summary,status,issuetype,labels,priority,updated"

        while True:
            params = {
                "jql": jql,
                "fields": fields,
                "startAt": start_at,
                "maxResults": max_results,
            }
            response = self.jira_session.get(
                f"{self.jira_base_url}/rest/api/3/search", params=params
            )
            self._raise_for_status(response, "Jira issue search")
            payload = response.json()

            for raw_issue in payload.get("issues", []):
                issue_fields = raw_issue.get("fields", {})
                issue = JiraIssue(
                    key=raw_issue.get("key", ""),
                    summary=issue_fields.get("summary", ""),
                    status=issue_fields.get("status", {}).get("name", ""),
                    status_category=issue_fields.get("status", {})
                    .get("statusCategory", {})
                    .get("key", ""),
                    issue_type=issue_fields.get("issuetype", {}).get("name", ""),
                    labels=issue_fields.get("labels", []) or [],
                    priority=issue_fields.get("priority", {}).get("name", ""),
                    updated_raw=issue_fields.get("updated", ""),
                    url=f"{self.jira_base_url}/browse/{raw_issue.get('key', '')}",
                )
                issues.append(issue)

            total = int(payload.get("total", 0))
            start_at += max_results
            if start_at >= total:
                break

        return issues

    def get_confluence_page(self, page_id: str) -> Dict:
        response = self.confluence_session.get(
            f"{self.confluence_base_url}/rest/api/content/{page_id}",
            params={"expand": "version,title,body.storage"},
        )
        self._raise_for_status(response, "Confluence page fetch")
        return response.json()

    def update_confluence_page(self, page_id: str, title: str, body_storage: str, version: int) -> Dict:
        payload = {
            "id": str(page_id),
            "type": "page",
            "title": title,
            "version": {"number": version + 1},
            "body": {"storage": {"value": body_storage, "representation": "storage"}},
        }
        response = self.confluence_session.put(
            f"{self.confluence_base_url}/rest/api/content/{page_id}", json=payload
        )
        self._raise_for_status(response, "Confluence page update")
        return response.json()


def parse_jira_datetime(value: str) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        try:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return datetime.now(timezone.utc)


def classify_issue(issue: JiraIssue) -> str:
    status_text = issue.status.lower()
    summary_text = issue.summary.lower()
    label_text = " ".join(issue.labels).lower()
    issue_type = issue.issue_type.lower()

    if issue.status_category == "done" or any(keyword in status_text for keyword in DONE_KEYWORDS):
        return "완료"

    is_issue = (
        any(keyword in status_text for keyword in BLOCKER_KEYWORDS)
        or any(keyword in summary_text for keyword in BLOCKER_KEYWORDS)
        or any(keyword in label_text for keyword in BLOCKER_KEYWORDS)
        or any(keyword in issue_type for keyword in ISSUE_TYPE_KEYWORDS)
    )
    if is_issue:
        return "이슈"
    return "진행"


def build_issue_table(issues: List[JiraIssue], timezone_name: str) -> str:
    if not issues:
        return "<p>해당 항목 없음</p>"

    tz = ZoneInfo(timezone_name)
    rows = [
        "<table><tbody>"
        "<tr>"
        "<th>이슈 키</th><th>제목</th><th>상태</th><th>우선순위</th><th>수정시각</th>"
        "</tr>"
    ]
    for issue in issues:
        updated = parse_jira_datetime(issue.updated_raw).astimezone(tz).strftime("%Y-%m-%d %H:%M")
        rows.append(
            "<tr>"
            f"<td><a href=\"{html.escape(issue.url)}\">{html.escape(issue.key)}</a></td>"
            f"<td>{html.escape(issue.summary)}</td>"
            f"<td>{html.escape(issue.status)}</td>"
            f"<td>{html.escape(issue.priority or '-')}</td>"
            f"<td>{html.escape(updated)}</td>"
            "</tr>"
        )
    rows.append("</tbody></table>")
    return "".join(rows)


def generate_report_html(
    user_name: str,
    grouped: Dict[str, List[JiraIssue]],
    lookback_hours: int,
    timezone_name: str,
) -> str:
    tz = ZoneInfo(timezone_name)
    generated_at = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S %Z")
    completed = grouped["완료"]
    in_progress = grouped["진행"]
    issues = grouped["이슈"]

    return (
        f"{START_MARKER}"
        "<h1>자동 업무보고</h1>"
        f"<p><strong>보고 대상:</strong> {html.escape(user_name)}</p>"
        f"<p><strong>조회 범위:</strong> 최근 {lookback_hours}시간</p>"
        f"<p><strong>생성 시각:</strong> {html.escape(generated_at)}</p>"
        "<h2>요약</h2>"
        "<table><tbody>"
        "<tr><th>구분</th><th>건수</th></tr>"
        f"<tr><td>완료</td><td>{len(completed)}</td></tr>"
        f"<tr><td>진행</td><td>{len(in_progress)}</td></tr>"
        f"<tr><td>이슈</td><td>{len(issues)}</td></tr>"
        f"<tr><td><strong>총계</strong></td><td><strong>{len(completed) + len(in_progress) + len(issues)}</strong></td></tr>"
        "</tbody></table>"
        "<h2>완료</h2>"
        f"{build_issue_table(completed, timezone_name)}"
        "<h2>진행</h2>"
        f"{build_issue_table(in_progress, timezone_name)}"
        "<h2>이슈</h2>"
        f"{build_issue_table(issues, timezone_name)}"
        f"{END_MARKER}"
    )


def upsert_auto_report(existing_body: str, new_report_html: str) -> str:
    if START_MARKER in existing_body and END_MARKER in existing_body:
        prefix = existing_body.split(START_MARKER, 1)[0]
        suffix = existing_body.split(END_MARKER, 1)[1]
        return f"{prefix}{new_report_html}{suffix}"
    separator = "<hr />" if existing_body.strip() else ""
    return f"{existing_body}{separator}{new_report_html}"


def main() -> None:
    load_env_file()
    args = parse_args()

    client = AtlassianClient(
        jira_base_url=args.jira_base_url,
        jira_email=args.jira_email,
        jira_api_token=args.jira_api_token,
        confluence_base_url=args.confluence_base_url,
        confluence_email=args.confluence_email,
        confluence_api_token=args.confluence_api_token,
    )

    print("1/4 Jira 사용자 정보 조회")
    current_user = client.get_current_user()
    user_name = current_user.get("displayName") or current_user.get("emailAddress") or "currentUser"

    print("2/4 Jira 최근 작업 조회")
    issues = client.search_recent_issues(args.lookback_hours)
    grouped: Dict[str, List[JiraIssue]] = {"완료": [], "진행": [], "이슈": []}
    for issue in issues:
        grouped[classify_issue(issue)].append(issue)

    print("3/4 업무보고 HTML 생성")
    report_html = generate_report_html(
        user_name=user_name,
        grouped=grouped,
        lookback_hours=args.lookback_hours,
        timezone_name=args.report_timezone,
    )

    if args.dry_run:
        print(report_html)
        print("dry-run 완료: Confluence 업데이트는 수행하지 않았습니다.")
        return

    print("4/4 Confluence 페이지 업데이트")
    page = client.get_confluence_page(args.confluence_page_id)
    current_body = page.get("body", {}).get("storage", {}).get("value", "")
    next_body = upsert_auto_report(current_body, report_html)
    updated = client.update_confluence_page(
        page_id=args.confluence_page_id,
        title=page.get("title", "자동 업무보고"),
        body_storage=next_body,
        version=page.get("version", {}).get("number", 1),
    )
    print(
        "Confluence 업데이트 완료:",
        f"pageId={updated.get('id')}, version={updated.get('version', {}).get('number')}",
    )


if __name__ == "__main__":
    main()
