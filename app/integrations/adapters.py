"""Modular integration adapters.

Each adapter implements ``test_connection`` (real API call; no fake success),
``create_issue`` (issue trackers) and/or ``notify`` (chat/email/webhook).
External writes only happen on explicit user action, or automatically when an
administrator enabled ``auto_notify`` for that integration. Credentials are
decrypted only in memory; all destinations pass the SSRF guard.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.core.http import BlockedDestination, guarded_request
from app.security.url_guard import check_destination

KINDS = {
    "jira": {"label": "Jira", "fields": ["base_url", "email", "project_key", "issue_type"], "secret": "api_token", "issues": True},
    "github": {"label": "GitHub Issues", "fields": ["api_base", "repo", "labels"], "secret": "token", "issues": True},
    "gitlab": {"label": "GitLab Issues", "fields": ["base_url", "project_id", "labels"], "secret": "token", "issues": True},
    "azure_devops": {"label": "Azure DevOps", "fields": ["org_url", "project", "work_item_type"], "secret": "pat", "issues": True},
    "slack": {"label": "Slack", "fields": [], "secret": "webhook_url", "issues": False},
    "teams": {"label": "Microsoft Teams", "fields": [], "secret": "webhook_url", "issues": False},
    "email": {"label": "Email (SMTP)", "fields": ["host", "port", "username", "from_addr", "to_addrs", "starttls"], "secret": "password", "issues": False},
    "webhook": {"label": "Webhook", "fields": ["url"], "secret": "signing_secret", "issues": False},
}


@dataclass
class Outcome:
    ok: bool
    detail: str
    external_ref: str | None = None


def issue_body(f: dict) -> str:
    lines = [f"**Severity:** {f.get('severity')}  |  **Category:** {f.get('category')}  |  **Confidence:** {f.get('confidence')}",
             "", f.get("description", ""), "", f"**Expected:** {f.get('expected', '')}", f"**Actual:** {f.get('actual', '')}", "",
             "**Reproduction steps:**"] + [f"{i + 1}. {s}" for i, s in enumerate(f.get("reproduction_steps") or [])]
    if f.get("affected_pages"):
        lines += ["", "**Affected pages:** " + ", ".join(f["affected_pages"][:10])]
    if f.get("possible_cause"):
        lines += ["", f"**Possible cause ({f.get('possible_cause_source') or 'unverified'}, not confirmed):** {f['possible_cause']}"]
    if f.get("recommendation"):
        lines += [f"**Recommendation:** {f['recommendation']}"]
    lines += ["", f"_Reported by TestPilot AI ({f.get('key')})._"]
    return "\n".join(lines)


class Adapter:
    kind = ""

    def __init__(self, config: dict, secret: str | None, client: httpx.AsyncClient | None = None):
        self.config = config or {}
        self.secret = secret
        self.client = client

    async def _req(self, method: str, url: str, **kw):
        return await guarded_request(method, url, client=self.client, timeout=20, max_bytes=2_000_000, **kw)

    async def test_connection(self) -> Outcome:
        raise NotImplementedError

    async def create_issue(self, finding: dict) -> Outcome:
        return Outcome(False, f"{self.kind} does not support issue creation")

    async def notify(self, title: str, text: str, payload: dict | None = None) -> Outcome:
        return Outcome(False, f"{self.kind} does not support notifications")


def _ok(r) -> bool:
    return 200 <= r.status < 300


def _err(r) -> str:
    return f"HTTP {r.status}: {r.body[:300].decode('utf-8', 'replace')}"


class JiraAdapter(Adapter):
    kind = "jira"

    def _h(self):
        import base64
        tok = base64.b64encode(f"{self.config.get('email', '')}:{self.secret or ''}".encode()).decode()
        return {"Authorization": f"Basic {tok}", "Accept": "application/json"}

    async def test_connection(self):
        r = await self._req("GET", self.config["base_url"].rstrip("/") + "/rest/api/3/myself", headers=self._h())
        return Outcome(_ok(r), "Authenticated with Jira" if _ok(r) else _err(r))

    async def create_issue(self, f):
        body = {"fields": {"project": {"key": self.config["project_key"]}, "summary": f"[{f['severity']}] {f['title']}"[:250],
                           "issuetype": {"name": self.config.get("issue_type") or "Bug"},
                           "description": {"type": "doc", "version": 1, "content": [
                               {"type": "paragraph", "content": [{"type": "text", "text": line or " "}]}
                               for line in issue_body(f).splitlines()[:80]]}}}
        r = await self._req("POST", self.config["base_url"].rstrip("/") + "/rest/api/3/issue", headers=self._h(), json=body)
        if not _ok(r):
            return Outcome(False, _err(r))
        key = json.loads(r.body).get("key")
        return Outcome(True, f"Created {key}", f"{self.config['base_url'].rstrip('/')}/browse/{key}")


class GitHubAdapter(Adapter):
    kind = "github"

    def _base(self):
        return (self.config.get("api_base") or "https://api.github.com").rstrip("/")

    def _h(self):
        return {"Authorization": f"Bearer {self.secret}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    async def test_connection(self):
        r = await self._req("GET", f"{self._base()}/repos/{self.config['repo']}", headers=self._h())
        return Outcome(_ok(r), f"Repository {self.config['repo']} reachable" if _ok(r) else _err(r))

    async def create_issue(self, f):
        labels = [x.strip() for x in str(self.config.get("labels") or "").split(",") if x.strip()]
        r = await self._req("POST", f"{self._base()}/repos/{self.config['repo']}/issues", headers=self._h(),
                            json={"title": f"[{f['severity']}] {f['title']}"[:250], "body": issue_body(f), "labels": labels})
        if not _ok(r):
            return Outcome(False, _err(r))
        d = json.loads(r.body)
        return Outcome(True, f"Created issue #{d.get('number')}", d.get("html_url"))


class GitLabAdapter(Adapter):
    kind = "gitlab"

    def _url(self, suffix=""):
        return f"{(self.config.get('base_url') or 'https://gitlab.com').rstrip('/')}/api/v4/projects/{quote(str(self.config['project_id']), safe='')}{suffix}"

    async def test_connection(self):
        r = await self._req("GET", self._url(), headers={"PRIVATE-TOKEN": self.secret or ""})
        return Outcome(_ok(r), "GitLab project reachable" if _ok(r) else _err(r))

    async def create_issue(self, f):
        r = await self._req("POST", self._url("/issues"), headers={"PRIVATE-TOKEN": self.secret or ""},
                            json={"title": f"[{f['severity']}] {f['title']}"[:250], "description": issue_body(f),
                                  "labels": self.config.get("labels") or ""})
        if not _ok(r):
            return Outcome(False, _err(r))
        d = json.loads(r.body)
        return Outcome(True, f"Created issue !{d.get('iid')}", d.get("web_url"))


class AzureDevOpsAdapter(Adapter):
    kind = "azure_devops"

    def _h(self, ct="application/json"):
        import base64
        return {"Authorization": "Basic " + base64.b64encode(f":{self.secret or ''}".encode()).decode(), "Content-Type": ct}

    async def test_connection(self):
        url = f"{self.config['org_url'].rstrip('/')}/_apis/projects/{quote(self.config['project'])}?api-version=7.1"
        r = await self._req("GET", url, headers=self._h())
        return Outcome(_ok(r), "Azure DevOps project reachable" if _ok(r) else _err(r))

    async def create_issue(self, f):
        wit = quote(self.config.get("work_item_type") or "Bug")
        url = f"{self.config['org_url'].rstrip('/')}/{quote(self.config['project'])}/_apis/wit/workitems/${wit}?api-version=7.1"
        patch = [{"op": "add", "path": "/fields/System.Title", "value": f"[{f['severity']}] {f['title']}"[:250]},
                 {"op": "add", "path": "/fields/Microsoft.VSTS.TCM.ReproSteps", "value": issue_body(f).replace("\n", "<br>")}]
        r = await self._req("POST", url, headers=self._h("application/json-patch+json"), content=json.dumps(patch).encode())
        if not _ok(r):
            return Outcome(False, _err(r))
        d = json.loads(r.body)
        return Outcome(True, f"Created work item {d.get('id')}", (d.get("_links") or {}).get("html", {}).get("href"))


class SlackAdapter(Adapter):
    kind = "slack"

    async def test_connection(self):
        # Incoming webhooks have no read-only endpoint; validate the URL shape and reachability guard only.
        url = self.secret or ""
        g = await check_destination(url)
        if not g.allowed:
            return Outcome(False, g.reason)
        if not url.startswith("https://"):
            return Outcome(False, "Webhook URL must use https")
        return Outcome(True, "Webhook URL is valid. Use 'Send test message' to verify delivery (posts a message).")

    async def notify(self, title, text, payload=None):
        r = await self._req("POST", self.secret or "", json={"text": f"*{title}*\n{text}"})
        return Outcome(_ok(r), "Delivered" if _ok(r) else _err(r))


class TeamsAdapter(SlackAdapter):
    kind = "teams"

    async def notify(self, title, text, payload=None):
        card = {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": {
            "type": "AdaptiveCard", "version": "1.4", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "body": [{"type": "TextBlock", "text": title, "weight": "Bolder", "wrap": True},
                     {"type": "TextBlock", "text": text, "wrap": True}]}}]}
        r = await self._req("POST", self.secret or "", json=card)
        return Outcome(_ok(r), "Delivered" if _ok(r) else _err(r))


class WebhookAdapter(Adapter):
    kind = "webhook"

    def _sign(self, body: bytes) -> dict:
        h = {"Content-Type": "application/json", "User-Agent": "TestPilotAI-Webhook/1.0"}
        if self.secret:
            h["X-TestPilot-Signature"] = "sha256=" + hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        return h

    async def test_connection(self):
        body = json.dumps({"event": "testpilot.test", "message": "Connection test"}).encode()
        try:
            r = await self._req("POST", self.config["url"], headers=self._sign(body), content=body)
        except BlockedDestination as exc:
            return Outcome(False, f"Blocked: {exc}")
        return Outcome(_ok(r), f"Endpoint answered HTTP {r.status}" if _ok(r) else _err(r))

    async def notify(self, title, text, payload=None):
        body = json.dumps({"event": "testpilot.notification", "title": title, "text": text, "data": payload or {}}).encode()
        r = await self._req("POST", self.config["url"], headers=self._sign(body), content=body)
        return Outcome(_ok(r), "Delivered" if _ok(r) else _err(r))

    async def create_issue(self, f):
        body = json.dumps({"event": "testpilot.finding", "finding": f}, default=str).encode()
        r = await self._req("POST", self.config["url"], headers=self._sign(body), content=body)
        return Outcome(_ok(r), "Delivered finding" if _ok(r) else _err(r))


class EmailAdapter(Adapter):
    kind = "email"

    async def _guard(self) -> str | None:
        g = await check_destination(f"https://{self.config.get('host')}:{int(self.config.get('port') or 587)}/")
        return None if g.allowed else g.reason

    def _connect(self):
        port = int(self.config.get("port") or 587)
        ctx = ssl.create_default_context()
        if port == 465:
            s = smtplib.SMTP_SSL(self.config["host"], port, timeout=15, context=ctx)
        else:
            s = smtplib.SMTP(self.config["host"], port, timeout=15)
            s.ehlo()
            if str(self.config.get("starttls", "true")).lower() != "false":
                s.starttls(context=ctx)
                s.ehlo()
        if self.config.get("username"):
            s.login(self.config["username"], self.secret or "")
        return s

    async def test_connection(self):
        why = await self._guard()
        if why:
            return Outcome(False, why)
        try:
            s = await asyncio.to_thread(self._connect)
            await asyncio.to_thread(s.quit)
            return Outcome(True, "SMTP connection and login succeeded (no email sent)")
        except Exception as exc:  # noqa: BLE001
            return Outcome(False, f"{exc.__class__.__name__}: {str(exc)[:200]}")

    async def notify(self, title, text, payload=None):
        why = await self._guard()
        if why:
            return Outcome(False, why)
        msg = EmailMessage()
        msg["Subject"] = title[:200]
        msg["From"] = self.config["from_addr"]
        msg["To"] = self.config["to_addrs"]
        msg.set_content(text)

        def send():
            s = self._connect()
            try:
                s.send_message(msg)
            finally:
                s.quit()
        try:
            await asyncio.to_thread(send)
            return Outcome(True, "Email sent")
        except Exception as exc:  # noqa: BLE001
            return Outcome(False, f"{exc.__class__.__name__}: {str(exc)[:200]}")


ADAPTERS = {"jira": JiraAdapter, "github": GitHubAdapter, "gitlab": GitLabAdapter, "azure_devops": AzureDevOpsAdapter,
            "slack": SlackAdapter, "teams": TeamsAdapter, "webhook": WebhookAdapter, "email": EmailAdapter}


def make_adapter(kind: str, config: dict, secret: str | None, client: httpx.AsyncClient | None = None) -> Adapter:
    if kind not in ADAPTERS:
        raise ValueError(f"Unknown integration kind {kind}")
    return ADAPTERS[kind](config, secret, client)


def validate_config(kind: str, config: dict) -> str | None:
    spec = KINDS.get(kind)
    if not spec:
        return f"Unknown integration kind {kind}"
    required = {"jira": ["base_url", "email", "project_key"], "github": ["repo"], "gitlab": ["project_id"],
                "azure_devops": ["org_url", "project"], "email": ["host", "from_addr", "to_addrs"], "webhook": ["url"]}.get(kind, [])
    missing = [k for k in required if not str(config.get(k) or "").strip()]
    if missing:
        return f"Missing required field(s): {', '.join(missing)}"
    for k in ("base_url", "api_base", "org_url", "url"):
        v = config.get(k)
        if v and urlsplit(str(v)).scheme not in ("https", "http"):
            return f"{k} must be an http(s) URL"
    unknown = set(config) - set(spec["fields"])
    if unknown:
        return f"Unknown field(s): {', '.join(sorted(unknown))}"
    return None
