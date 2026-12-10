from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class GiteePRInfo:
    number: int
    html_url: str
    title: str
    state: str


def parse_gitee_remote(remote_url: str) -> tuple[str, str] | None:
    """Parse owner/repo from HTTPS or SSH Gitee remote URL."""
    url = remote_url.strip()
    patterns = (
        r"https?://gitee\.com/([^/]+)/([^/]+?)(?:\.git)?/?$",
        r"git@gitee\.com:([^/]+)/([^/]+?)(?:\.git)?$",
    )
    for pat in patterns:
        m = re.match(pat, url)
        if m:
            return m.group(1), m.group(2)
    return None


def build_new_pr_web_url(owner: str, repo: str, head_branch: str, base_branch: str = "master") -> str:
    head = urllib.parse.quote(f"{owner}:{head_branch}", safe=":/")
    base = urllib.parse.quote(f"{owner}:{base_branch}", safe=":/")
    return f"https://gitee.com/{owner}/{repo}/pull/new/{head}...{base}"


def create_gitee_pr(
    *,
    owner: str,
    repo: str,
    access_token: str,
    title: str,
    head_branch: str,
    base_branch: str = "master",
    body: str = "",
    timeout_sec: int = 30,
) -> GiteePRInfo:
    """Create a Pull Request via Gitee OpenAPI v5."""
    endpoint = f"https://gitee.com/api/v5/repos/{owner}/{repo}/pulls"
    payload = json.dumps(
        {
            "access_token": access_token,
            "title": title,
            "head": head_branch,
            "base": base_branch,
            "body": body,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json;charset=UTF-8", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gitee 创建 PR 失败 (HTTP {exc.code}): {err_body}") from exc

    return GiteePRInfo(
        number=int(data["number"]),
        html_url=str(data["html_url"]),
        title=str(data.get("title", title)),
        state=str(data.get("state", "open")),
    )


def merge_gitee_pr(
    *,
    owner: str,
    repo: str,
    access_token: str,
    pr_number: int,
    merge_method: str = "merge",
    prune_source_branch: bool = True,
    title: str | None = None,
    description: str | None = None,
    timeout_sec: int = 30,
) -> dict:
    """Merge an open Pull Request via Gitee OpenAPI v5."""
    endpoint = f"https://gitee.com/api/v5/repos/{owner}/{repo}/pulls/{pr_number}/merge"
    body_obj: dict[str, object] = {
        "access_token": access_token,
        "merge_method": merge_method,
        "prune_source_branch": prune_source_branch,
    }
    if title:
        body_obj["title"] = title
    if description:
        body_obj["description"] = description

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body_obj).encode("utf-8"),
        headers={"Content-Type": "application/json;charset=UTF-8", "Accept": "application/json"},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {"merged": True}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gitee 合并 PR #{pr_number} 失败 (HTTP {exc.code}): {err_body}") from exc
