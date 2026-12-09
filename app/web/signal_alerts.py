"""Trade signals by email, to the address you sign in to T58 with.

Two ways the mail can leave this computer, picked automatically:
  1. your own mailbox (SMTP), once you have pasted an app password on the Start Trading page or filled in Settings -> Notifications;
  2. otherwise the T58 mail relay (the license sheet's web app), which only ever mails the address on your own license.

Every attempt is remembered, so the page can say whether the last signal email really went out instead of failing silently.
"""
from __future__ import annotations

import html
import json
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Optional
from urllib import request as urllib_request

from app.data.storage import get_app_base_dir

SMTP_HOSTS = {"gmail.com": "smtp.gmail.com", "googlemail.com": "smtp.gmail.com", "yahoo.com": "smtp.mail.yahoo.com",
              "icloud.com": "smtp.mail.me.com", "me.com": "smtp.mail.me.com", "mac.com": "smtp.mail.me.com"}
APP_PASSWORD_HELP = {"smtp.gmail.com": "https://myaccount.google.com/apppasswords",
                     "smtp.mail.yahoo.com": "https://login.yahoo.com/account/security",
                     "smtp.mail.me.com": "https://account.apple.com/account/manage"}
TIMEOUT = 20


def _path(name: str) -> Path:
    d = get_app_base_dir() / "data" / "config"
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def _read(name: str) -> dict:
    try:
        data = json.loads(_path(name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name: str, data: dict) -> None:
    _path(name).write_text(json.dumps(data), encoding="utf-8")


def enabled() -> bool:
    return bool(_read("notification_signals.json").get("email", True))


def set_enabled(on: bool) -> None:
    _write("notification_signals.json", {"email": bool(on)})


def login_email() -> str:
    """The address on file for signing in (the license first, then the local account)."""
    try:
        from app.licensing import client as lic
        got = (lic.load_state().email or "").strip()
        if "@" in got:
            return got
    except Exception:  # noqa: BLE001 -- no license state is a normal situation
        pass
    try:
        from app.accounts.settings import load_account_settings
        got = (load_account_settings().email or "").strip()
        if "@" in got:
            return got
    except Exception:  # noqa: BLE001
        pass
    return ""


def _settings():
    from app.web.notifications import load_notification_settings
    return load_notification_settings()


def _smtp_ready(s) -> bool:
    return bool(s.smtp_host.strip() and s.smtp_from.strip() and (s.smtp_password or s.email_enabled))


def recipients(s=None) -> list:
    """Your sign-in address, plus a different address if you set one under Settings -> Notifications."""
    s = s or _settings()
    out = [login_email()]
    if s.email_enabled and s.notify_email.strip():
        out.append(s.notify_email.strip())
    seen: dict = {}
    for a in out:
        if "@" in a:
            seen.setdefault(a.lower(), a)
    return list(seen.values())


def _relay() -> Optional[dict]:
    """What the mail relay needs, or None when this sign-in cannot use it (not signed in with a license-sheet key)."""
    try:
        from app.licensing import client as lic
        url = lic.resolve_sheet_url()
        state = lic.load_state()
        if not url or lic.resolve_allowlist_url() or lic.master_key_active() or not state.license_key or not state.email:
            return None
        return {"url": url, "license_key": state.license_key, "email": state.email.strip(), "device_id": lic.device_id()}
    except Exception:  # noqa: BLE001
        return None


def route(s=None) -> str:
    """"smtp", "relay" or "none"."""
    s = s or _settings()
    if _smtp_ready(s) and recipients(s):
        return "smtp"
    return "relay" if _relay() else "none"


def html_body(subject: str, text: str) -> str:
    """The same message in large type: the action first, then one fact per line."""
    lines = [ln for ln in str(text).split("\n") if ln.strip()] or [subject]
    head = lines[0]
    word = head.split(" ")[0].upper()
    colour = "#0b7a3e" if word in ("BUY", "LONG") else "#b3261e" if word in ("SELL", "SHORT", "EXIT") else "#8a5a00"
    rows = "".join(f'<div style="font-size:20px;line-height:1.7;font-family:Consolas,Menlo,monospace">{html.escape(ln)}</div>' for ln in lines[1:])
    return ('<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;color:#111">'
            f'<div style="background:{colour};color:#fff;border-radius:10px;padding:16px 18px;font-size:30px;font-weight:700">{html.escape(head)}</div>'
            f'<div style="padding:12px 4px">{rows}</div>'
            '<div style="font-size:12px;color:#777">T58 sends signals only. It does not place this trade for you unless the bot is connected to a broker.</div></div>')


def _send_smtp(s, to: list, subject: str, text: str) -> str:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, s.smtp_from.strip(), ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(html_body(subject, text), subtype="html")
    port = int(s.smtp_port or 587)
    cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    with cls(s.smtp_host.strip(), port, timeout=TIMEOUT) as server:
        if port != 465:
            server.starttls()
        if s.smtp_username.strip():
            server.login(s.smtp_username.strip(), s.smtp_password)
        server.send_message(msg)
    return ", ".join(to)


_RELAY_ERRORS = {"rate_limited": "the daily limit of relay emails is used up. Add an app password to send from your own mailbox.",
                 "quota": "the relay cannot send any more email today. Add an app password to send from your own mailbox.",
                 "no_email": "your license has no email address on file.",
                 "not_found": "the license sheet does not know this key.", "device_mismatch": "this key is active on another computer.",
                 "expired": "this license has expired.", "revoked": "this license is not active.", "suspended": "this license is not active.",
                 "inactive": "sign in again to reactivate this computer."}
_RELAY_OFF = "the T58 mail relay is not switched on yet. Add an app password to send from your own mailbox."


def _send_relay(r: dict, subject: str, text: str) -> str:
    body = json.dumps({"action": "signal", "license_key": r["license_key"], "email": r["email"], "device_id": r["device_id"],
                       "subject": subject[:200], "text": text[:1500]}).encode("utf-8")
    req = urllib_request.Request(r["url"], data=body, method="POST", headers={"Content-Type": "text/plain", "User-Agent": "T58-Signals/1"})
    with urllib_request.urlopen(req, timeout=TIMEOUT) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if not isinstance(got, dict) or "ok" not in got:
        raise RuntimeError(_RELAY_OFF)
    if not got.get("ok"):
        raise RuntimeError(_RELAY_ERRORS.get(str(got.get("error")), _RELAY_OFF))
    return str(got.get("to") or r["email"])


def send_email(subject: str, text: str) -> dict:
    """Send now (blocking). Returns {"ok", "via", "to", "note", "at"} and remembers it. Never raises."""
    out = {"ok": False, "via": "none", "to": "", "note": "", "at": time.time()}
    try:
        s = _settings()
        how = out["via"] = route(s)
        if how == "none":
            out["note"] = ("No way to send email yet: add an app password below." if login_email() else
                           "No email address is on file: sign in with your license, or add an address under Settings -> Notifications.")
        else:
            for attempt in (1, 2):
                try:
                    out["to"] = _send_smtp(s, recipients(s), subject, text) if how == "smtp" else _send_relay(_relay(), subject, text)
                    out["ok"], out["note"] = True, "sent"
                    break
                except smtplib.SMTPAuthenticationError:
                    out["note"] = "Your mail provider refused the password. Use an APP password, not your normal one."
                    break
                except Exception as exc:  # noqa: BLE001
                    out["note"] = f"Not sent: {exc}"
                    if attempt == 1 and how == "smtp":
                        time.sleep(2)
                    else:
                        break
        _write("notification_signal_last.json", out)
    except Exception as exc:  # noqa: BLE001 -- a mail problem must never reach the bot
        out["note"] = f"Not sent: {exc}"
    return out


def save_app_password(password: str) -> dict:
    """Set up sending from your own mailbox with only an app password (Gmail, Yahoo, iCloud). Returns {"ok", "error"}."""
    from app.web.notifications import save_notification_settings
    email = login_email()
    password = "".join(str(password or "").split())          # Google shows app passwords in groups of four
    if not email:
        return {"ok": False, "error": "No email address is on file to send from. Use Settings -> Notifications."}
    host = SMTP_HOSTS.get(email.rsplit("@", 1)[-1].lower())
    if not host:
        return {"ok": False, "error": f"T58 does not know the mail server for {email}. Fill it in under Settings -> Notifications."}
    if len(password) < 8:
        return {"ok": False, "error": "Paste the whole app password your mail provider showed you."}
    s = _settings()
    s.smtp_host, s.smtp_port, s.smtp_username, s.smtp_from, s.smtp_password = host, 587, email, email, password
    s.notify_email = s.notify_email or email
    save_notification_settings(s)
    return {"ok": True, "error": ""}


def status() -> dict:
    s = _settings()
    email = login_email()
    host = SMTP_HOSTS.get(email.rsplit("@", 1)[-1].lower()) if "@" in email else None
    return {"enabled": enabled(), "login_email": email, "to": recipients(s), "route": route(s), "last": _read("notification_signal_last.json"),
            "can_app_password": bool(host), "app_password_url": APP_PASSWORD_HELP.get(host or "", ""),
            "telegram": s.telegram_is_usable, "discord": s.discord_is_usable}
