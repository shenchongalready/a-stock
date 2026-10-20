"""阶段8 通知中心。

提供统一 `notify()` 入口，支持：
- local_log：写日志和本地 JSON 文件，离线可用。
- email：SMTP 邮件，HTML/plain text。
- pushplus：PushPlus 微信推送（https://www.pushplus.plus）。
- serverchan：Server 酱·Turbo（https://sct.ftqq.com）。
- wecom：企业微信群机器人 Webhook。

每次调用都会写一行 `notification_logs` 审计：channel、target、status、error、response、attempt_count。
失败会按 `NOTIFY_MAX_RETRIES` 重试，并在最后一次失败时仍然落库审计。
"""
from __future__ import annotations

import json
import logging
import smtplib
import ssl
import time
from contextlib import nullcontext
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

from sqlalchemy import text

from src.config.settings import project_relative_path, resolve_project_path, settings
from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.infrastructure.postgres import session_scope
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, db_role_context

logger = logging.getLogger(__name__)


NOTIFICATIONS_DIR = resolve_project_path("reports/notifications")


class NotifierError(RuntimeError):
    pass


class BaseNotifier:
    name: str = "base"

    def send(self, *, title: str, content: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        raise NotImplementedError

    def target(self) -> str | None:
        return None

    def enabled(self) -> bool:
        return True


class LocalLogNotifier(BaseNotifier):
    name = "local_log"

    def send(self, *, title: str, content: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        NOTIFICATIONS_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        safe_title = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in title)[:60]
        file_path = NOTIFICATIONS_DIR / f"{timestamp}_{safe_title}.json"
        record = {
            "channel": self.name,
            "title": title,
            "content": content,
            "payload": payload or {},
            "sent_at": timestamp,
        }
        file_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("notification sent channel=%s title=%s file=%s", self.name, title, file_path)
        return {"channel": self.name, "ok": True, "target": project_relative_path(file_path)}

    def target(self) -> str | None:
        return project_relative_path(NOTIFICATIONS_DIR)


class EmailNotifier(BaseNotifier):
    name = "email"

    def __init__(self) -> None:
        self.host = settings.smtp_host
        self.port = settings.smtp_port
        self.use_ssl = settings.smtp_use_ssl
        self.username = settings.smtp_username
        self.password = settings.smtp_password
        self.sender = settings.smtp_from or self.username
        self.to = settings.smtp_to

    def enabled(self) -> bool:
        return bool(self.host and self.username and self.password and self.sender and self.to)

    def target(self) -> str | None:
        return self.to or None

    def send(self, *, title: str, content: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled():
            raise NotifierError("EmailNotifier 未配置，请设置 SMTP_HOST/SMTP_USERNAME/SMTP_PASSWORD/SMTP_FROM/SMTP_TO")
        recipients = [item.strip() for item in self.to.split(",") if item.strip()]
        message = MIMEMultipart("alternative")
        message["Subject"] = title
        message["From"] = self.sender
        message["To"] = ", ".join(recipients)
        message.attach(MIMEText(content, "plain", "utf-8"))
        from html import escape

        html = "<pre style='font-family:Consolas,Monaco,monospace;white-space:pre-wrap'>" + escape(content) + "</pre>"
        message.attach(MIMEText(html, "html", "utf-8"))

        try:
            if self.use_ssl:
                context = ssl.create_default_context()
                with smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=30) as server:
                    server.login(self.username, self.password)
                    server.sendmail(self.sender, recipients, message.as_string())
            else:
                with smtplib.SMTP(self.host, self.port, timeout=30) as server:
                    server.starttls(context=ssl.create_default_context())
                    server.login(self.username, self.password)
                    server.sendmail(self.sender, recipients, message.as_string())
        except (smtplib.SMTPException, OSError) as exc:
            raise NotifierError(f"SMTP 发送失败: {exc}") from exc

        return {"channel": self.name, "ok": True, "target": self.to}


def _http_post_json(url: str, body: dict[str, Any], *, timeout: int = 20) -> dict[str, Any]:
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "AStockAssistant/0.1"}
    try:
        response = get_shared_http_client().request(
            "POST",
            url,
            data=payload,
            headers=headers,
            timeout=timeout,
        )
        raw = response.text("utf-8", errors="replace")
    except HttpClientError as exc:
        if exc.status_code is not None:
            detail = (exc.body or "")[:300]
            raise NotifierError(f"HTTP {exc.status_code} {detail}") from exc
        raise NotifierError(f"网络不可达: {exc}") from exc
    except TimeoutError as exc:
        raise NotifierError(f"网络不可达: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw[:500]}


class PushPlusNotifier(BaseNotifier):
    name = "pushplus"

    def __init__(self) -> None:
        self.token = settings.pushplus_token

    def enabled(self) -> bool:
        return bool(self.token)

    def target(self) -> str | None:
        return f"pushplus:{self.token[:6]}***" if self.token else None

    def send(self, *, title: str, content: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled():
            raise NotifierError("PUSHPLUS_TOKEN 未配置")
        response = _http_post_json(
            "https://www.pushplus.plus/send",
            {"token": self.token, "title": title, "content": content, "template": "markdown"},
        )
        if response.get("code") not in (200, None):
            raise NotifierError(f"PushPlus 返回错误: {response}")
        return {"channel": self.name, "ok": True, "target": self.target(), "response": response}


class ServerChanNotifier(BaseNotifier):
    name = "serverchan"

    def __init__(self) -> None:
        self.send_key = settings.serverchan_send_key

    def enabled(self) -> bool:
        return bool(self.send_key)

    def target(self) -> str | None:
        return f"serverchan:{self.send_key[:6]}***" if self.send_key else None

    def send(self, *, title: str, content: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled():
            raise NotifierError("SERVERCHAN_SEND_KEY 未配置")
        url = f"https://sctapi.ftqq.com/{self.send_key}.send"
        response = _http_post_json(url, {"title": title, "desp": content})
        if response.get("code") not in (0, None):
            raise NotifierError(f"ServerChan 返回错误: {response}")
        return {"channel": self.name, "ok": True, "target": self.target(), "response": response}


class WeComNotifier(BaseNotifier):
    name = "wecom"

    def __init__(self) -> None:
        self.webhook = settings.wecom_webhook_url

    def enabled(self) -> bool:
        return bool(self.webhook)

    def target(self) -> str | None:
        return "wecom_webhook" if self.webhook else None

    def send(self, *, title: str, content: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled():
            raise NotifierError("WECOM_WEBHOOK_URL 未配置")
        body = {
            "msgtype": "markdown",
            "markdown": {"content": f"# {title}\n\n{content[:3500]}"},
        }
        response = _http_post_json(self.webhook, body)
        if response.get("errcode") not in (0, None):
            raise NotifierError(f"企业微信返回错误: {response}")
        return {"channel": self.name, "ok": True, "target": self.target(), "response": response}


_NOTIFIERS: dict[str, BaseNotifier] = {
    LocalLogNotifier.name: LocalLogNotifier(),
    EmailNotifier.name: EmailNotifier(),
    PushPlusNotifier.name: PushPlusNotifier(),
    ServerChanNotifier.name: ServerChanNotifier(),
    WeComNotifier.name: WeComNotifier(),
}


def notification_delivery_status(results: list[dict[str, Any]]) -> str:
    """Classify one in-memory delivery attempt without changing channel audits."""
    if not results:
        return "SKIPPED"
    succeeded = sum(item.get("ok") is True for item in results)
    if succeeded == len(results):
        return "SENT"
    if succeeded:
        return "PARTIAL"
    return "FAILED"


def list_available_channels() -> list[dict[str, Any]]:
    return [
        {"channel": name, "enabled": notifier.enabled(), "target": notifier.target()}
        for name, notifier in _NOTIFIERS.items()
    ]


def _record_notification_log(
    *,
    family_id: int | None,
    user_id: int | None,
    account_id: int | None = None,
    report_id: int | None = None,
    channel: str,
    title: str,
    target: str | None,
    status: str,
    error_message: str | None,
    response_payload: Any,
    attempt_count: int,
) -> dict[str, Any] | None:
    try:
        payload_text = json.dumps(response_payload or {}, ensure_ascii=False, default=str)[:4000]
    except Exception:
        payload_text = json.dumps({"raw": str(response_payload)[:4000]}, ensure_ascii=False)
    with session_scope() as session:
        row = session.execute(
            text(
                """
            INSERT INTO notification_logs (
                family_id, user_id, account_id, report_id, channel, title, target,
                status, error_message, response_payload, attempt_count
            )
            VALUES (
                :family_id, :user_id, :account_id, :report_id, :channel, :title, :target,
                :status, :error_message, CAST(:response_payload AS jsonb), :attempt_count
            )
            RETURNING *
            """,
            ),
            {
                "family_id": family_id,
                "user_id": user_id,
                "account_id": account_id,
                "report_id": report_id,
                "channel": channel,
                "title": title,
                "target": target,
                "status": status,
                "error_message": error_message,
                "response_payload": payload_text,
                "attempt_count": int(attempt_count),
            },
        ).mappings().one_or_none()
    return dict(row) if row else None


def _default_channels() -> list[str]:
    raw = settings.notify_default_channels or "local_log"
    return [item.strip() for item in raw.split(",") if item.strip()]


def notify(
    *,
    title: str,
    content: str,
    channels: list[str] | None = None,
    payload: dict[str, Any] | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    report_id: int | None = None,
) -> list[dict[str, Any]]:
    selected = channels or _default_channels()
    results: list[dict[str, Any]] = []
    for channel in selected:
        notifier = _NOTIFIERS.get(channel)
        if notifier is None:
            log = _record_notification_log(
                family_id=family_id, user_id=user_id, account_id=account_id, report_id=report_id, channel=channel,
                title=title, target=None, status="UNKNOWN_CHANNEL",
                error_message="channel not registered", response_payload=None, attempt_count=0,
            )
            results.append({"channel": channel, "ok": False, "error": "channel not registered", "log_id": (log or {}).get("id")})
            continue
        if not notifier.enabled():
            log = _record_notification_log(
                family_id=family_id, user_id=user_id, account_id=account_id, report_id=report_id, channel=channel,
                title=title, target=notifier.target(), status="DISABLED",
                error_message="channel not configured", response_payload=None, attempt_count=0,
            )
            results.append({"channel": channel, "ok": False, "error": "channel not configured", "log_id": (log or {}).get("id")})
            continue

        last_error: str | None = None
        last_response: Any = None
        attempts = 0
        max_retries = max(0, settings.notify_max_retries)
        for attempt in range(max_retries + 1):
            attempts = attempt + 1
            try:
                result = notifier.send(title=title, content=content, payload=payload)
                log = _record_notification_log(
                    family_id=family_id, user_id=user_id, account_id=account_id, report_id=report_id, channel=channel,
                    title=title, target=result.get("target") or notifier.target(),
                    status="OK", error_message=None,
                    response_payload=result.get("response") or {"target": result.get("target")},
                    attempt_count=attempts,
                )
                results.append({**result, "log_id": (log or {}).get("id"), "attempt_count": attempts})
                break
            except NotifierError as exc:
                last_error = str(exc)[:500]
                last_response = None
                if attempt < max_retries:
                    time.sleep(min(2 ** attempt, 4))
                    continue
            except Exception as exc:  # noqa: BLE001
                logger.exception("notify channel=%s unexpected error", channel)
                last_error = f"unexpected: {exc}"[:500]
                last_response = None
                break
        else:
            last_error = last_error or "unknown"
        if last_error is not None and (not results or results[-1].get("channel") != channel or not results[-1].get("ok")):
            log = _record_notification_log(
                family_id=family_id, user_id=user_id, account_id=account_id, report_id=report_id, channel=channel,
                title=title, target=notifier.target(),
                status="FAILED", error_message=last_error, response_payload=last_response, attempt_count=attempts,
            )
            results.append({"channel": channel, "ok": False, "error": last_error, "log_id": (log or {}).get("id"), "attempt_count": attempts})
    return results


def send_report_document(
    *,
    report: dict[str, Any],
    channels: list[str] | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    title = report.get("title") or f"report {report.get('id')}"
    content = report.get("content_markdown") or ""
    extra_payload = {
        "report_id": report.get("id"),
        "legacy_report_id": report.get("legacy_report_id"),
        "report_type": report.get("report_type"),
        "file_path": report.get("file_path"),
    }
    if payload:
        extra_payload.update(payload)
    results = notify(
        title=title,
        content=content,
        channels=channels,
        payload=extra_payload,
        family_id=report.get("user_id"),
        user_id=report.get("user_id"),
        account_id=report.get("account_id"),
        report_id=report.get("id"),
    )
    return {"report_id": report.get("id"), "any_ok": any(r.get("ok") for r in results), "results": results}


def list_notification_logs(
    limit: int = 50,
    channel: str | None = None,
    status: str | None = None,
    report_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    include_all_users: bool = False,
) -> list[dict[str, Any]]:
    if user_id is None and not include_all_users:
        raise ValueError("user_id is required unless include_all_users=True")
    where: list[str] = []
    params: dict[str, Any] = {"limit": int(limit)}
    if channel:
        where.append("channel = :channel")
        params["channel"] = channel
    if status:
        where.append("status = :status")
        params["status"] = status
    if report_id is not None:
        where.append("report_id = :report_id")
        params["report_id"] = report_id
    if user_id is not None and not include_all_users:
        where.append("user_id = :user_id")
        params["user_id"] = user_id
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = account_id
    # tenant-ok: diagnostic notification log helper requires user_id unless include_all_users=True.
    sql = "SELECT * FROM notification_logs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    context = db_role_context(DB_ROLE_BYPASS) if include_all_users else nullcontext()
    with context:
        with session_scope() as session:
            rows = session.execute(text(sql), params).mappings().all()
    return [dict(row) for row in rows]
