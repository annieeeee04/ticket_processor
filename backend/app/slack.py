"""Slack: post alerts through an incoming webhook, and verify Approve/Hold button clicks.

Level 3 alerts get Approve and Hold buttons. Clicks arrive at POST /api/slack/actions,
signed by Slack; the signature is checked before anything changes. Level 2 alerts post a
heads-up without buttons. Level 1 is never posted. With no webhook configured, nothing
is sent and the radar is the only place alerts appear.
"""

import hashlib
import hmac
import json
import logging
import urllib.request

from app.config import settings
from app.schemas import AlertOut

log = logging.getLogger(__name__)

MAX_SIGNATURE_AGE_SEC = 300  # Slack's guidance: reject older requests to stop replays


def _post(url: str, body: dict) -> None:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=5) as res:  # noqa: S310 (URL comes from our config or Slack)
        res.read()


def alert_message(alert: AlertOut) -> dict:
    change = alert.change
    if alert.level == 3:
        head = "*Needs your approval*"
    else:
        head = "*Heads-up*"
    lines = [
        f"{head} · {change['summary']}",
        f"Reads it: {', '.join(alert.direct) or 'none'}"
        + (f" · comes after them: {', '.join(alert.downstream)}" if alert.downstream else ""),
        f"Suggested fix: {alert.fix}",
    ]
    if alert.latency_sec is not None:
        lines.append(f"_Found by the watcher {alert.latency_sec}s after the change. Nobody announced it._")
    blocks: list[dict] = [{"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}}]
    buttons = [
        {"type": "button", "text": {"type": "plain_text", "text": "Open radar"}, "url": settings.site_url}
    ]
    if alert.level == 3:
        buttons = [
            {
                "type": "button",
                "style": "primary",
                "text": {"type": "plain_text", "text": "Approve"},
                "action_id": "alert_approve",
                "value": str(alert.id),
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Hold"},
                "action_id": "alert_hold",
                "value": str(alert.id),
            },
            *buttons,
        ]
    blocks.append({"type": "actions", "elements": buttons})
    return {"text": change["summary"], "blocks": blocks}


def notify(alerts: list[AlertOut]) -> int:
    """Post level 2 and 3 alerts. Never raises: a Slack outage must not break the watcher."""
    if not settings.slack_webhook_url:
        return 0
    sent = 0
    for alert in alerts:
        if alert.level < 2:
            continue
        try:
            _post(settings.slack_webhook_url, alert_message(alert))
            sent += 1
        except Exception:  # noqa: BLE001
            log.exception("Posting alert %s to Slack failed", alert.id)
    return sent


def signature_ok(secret: str, timestamp: str, body: bytes, signature: str, now: float) -> bool:
    """Slack's v0 request signature: HMAC-SHA256 of 'v0:{timestamp}:{body}'."""
    if not secret or not timestamp or not signature:
        return False
    try:
        if abs(now - int(timestamp)) > MAX_SIGNATURE_AGE_SEC:
            return False
    except ValueError:
        return False
    expected = (
        "v0=" + hmac.new(secret.encode(), f"v0:{timestamp}:".encode() + body, hashlib.sha256).hexdigest()
    )
    return hmac.compare_digest(expected, signature)


def reply(response_url: str, text: str) -> None:
    """Replace the original Slack message (and its buttons) with the outcome."""
    try:
        _post(response_url, {"replace_original": True, "text": text})
    except Exception:  # noqa: BLE001
        log.exception("Updating the Slack message failed")
