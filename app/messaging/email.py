"""Email connectors: one active mailbox sends outreach and receives replies.

- Microsoft 365: Microsoft Graph (app registration with Mail.Send and Mail.Read application permissions).
- Google Workspace: Gmail API with an OAuth refresh token for the hiring mailbox.
- SMTP/IMAP: any mailbox that allows SMTP sending and IMAP reading (app password recommended).
- Practice: a mailbox in memory; candidates "reply" so the whole flow can be tried without real mail.

Every connector has: send(to, subject, body, reply_to=None) -> message id; fetch_new(cursor) -> (messages, cursor);
test_connection().
"""

from __future__ import annotations

import asyncio
import base64
import email as email_lib
import imaplib
import re
import smtplib
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any

import httpx

from app.connectors.base import ConnectorNotConfigured
from app.hiring.base import ConnectorSpec, FieldSpec, TokenCache, first, rows

Msg = dict[str, Any]  # {id, from, to, subject, body, received_at, in_reply_to}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plain(body: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>", "\n", body or "", flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    # drop quoted history so the agents read only the new reply
    return re.split(r"\n(?:On .+wrote:|-----Original Message-----|From: )", text)[0].strip()


class PracticeMailbox:
    """Sends nowhere. Each candidate email gets one reply, chosen from the address so it's repeatable."""

    REPLIES = [
        "Yes, I'm interested! Saturday or Sunday morning works best for me.",
        "Thanks for reaching out. What are the shift timings, and is there a staff discount?",
        "Thank you, but I've just accepted another job.",
    ]

    def __init__(self) -> None:
        self.sent: list[Msg] = []
        self.inbox: list[Msg] = []
        self.address = "careers@practice.local"
        self._reply_kind: dict[str, int] = {}

    async def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> str:
        mid = f"<{uuid.uuid4().hex[:12]}@practice.local>"
        self.sent.append({"id": mid, "to": to, "subject": subject, "body": body, "at": _now(), "in_reply_to": reply_to})
        if "interview" in subject.lower() and "time" in subject.lower():
            text = "The first option works for me, thank you."
        elif "confirmed" in subject.lower() or subject.lower().startswith("re:"):
            text = None  # confirmations and our answers don't need a reply
        else:
            # first-contact replies follow a fixed mix: interested, question, interested, declined
            if to not in self._reply_kind:
                self._reply_kind[to] = (0, 1, 0, 2)[len(self._reply_kind) % 4]
            text = self.REPLIES[self._reply_kind[to]]
        if text:
            self.inbox.append({"id": f"<r{uuid.uuid4().hex[:12]}@practice.local>", "from": to, "to": self.address,
                               "subject": f"Re: {subject}", "body": text, "received_at": _now(), "in_reply_to": mid})
        return mid

    async def fetch_new(self, cursor: Any) -> tuple[list[Msg], Any]:
        start = int(cursor or 0)
        return self.inbox[start:], len(self.inbox)

    async def test_connection(self) -> dict[str, Any]:
        return {"message": "Practice mailbox ready. Sent mail stays on this computer; candidates reply automatically."}


class GraphMailbox:
    """Microsoft 365 through Microsoft Graph, using application permissions on one hiring mailbox."""

    def __init__(self, tenant_id: str, client_id: str, client_secret: str, mailbox: str, http: httpx.AsyncClient | None = None) -> None:
        if not all([tenant_id, client_id, client_secret, mailbox]):
            raise ConnectorNotConfigured("Microsoft 365 mail settings are not complete")
        self.tenant, self.cid, self.secret, self.mailbox = tenant_id, client_id, client_secret, mailbox
        self.http = http or httpx.AsyncClient(timeout=30)
        self.tokens = TokenCache(self._token)

    async def _token(self) -> tuple[str, int]:
        r = await self.http.post(f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token",
                                 data={"grant_type": "client_credentials", "client_id": self.cid, "client_secret": self.secret,
                                       "scope": "https://graph.microsoft.com/.default"})
        r.raise_for_status()
        b = r.json()
        return b["access_token"], int(b.get("expires_in", 3600))

    async def _h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self.tokens.get()}"}

    async def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> str:
        mid = f"<{uuid.uuid4().hex}@hiredesk>"
        msg = {"subject": subject, "body": {"contentType": "Text", "content": body},
               "toRecipients": [{"emailAddress": {"address": to}}],
               "internetMessageHeaders": [{"name": "X-HireDesk-Id", "value": mid}]}
        r = await self.http.post(f"https://graph.microsoft.com/v1.0/users/{self.mailbox}/sendMail", headers=await self._h(),
                                 json={"message": msg, "saveToSentItems": True})
        r.raise_for_status()
        return mid

    async def fetch_new(self, cursor: Any) -> tuple[list[Msg], Any]:
        since = cursor or _now()
        r = await self.http.get(f"https://graph.microsoft.com/v1.0/users/{self.mailbox}/mailFolders/inbox/messages", headers=await self._h(),
                                params={"$filter": f"receivedDateTime gt {since}", "$orderby": "receivedDateTime asc", "$top": "50",
                                        "$select": "id,from,subject,body,receivedDateTime,internetMessageId"})
        r.raise_for_status()
        out = [{"id": m.get("internetMessageId") or m["id"], "from": (((m.get("from") or {}).get("emailAddress")) or {}).get("address", ""),
                "to": self.mailbox, "subject": m.get("subject", ""), "body": _plain((m.get("body") or {}).get("content", "")),
                "received_at": m.get("receivedDateTime"), "in_reply_to": None} for m in rows(r.json(), "value")]
        return out, (out[-1]["received_at"] if out else since)

    async def test_connection(self) -> dict[str, Any]:
        r = await self.http.get(f"https://graph.microsoft.com/v1.0/users/{self.mailbox}/mailFolders/inbox", headers=await self._h())
        r.raise_for_status()
        return {"message": f"Connected to {self.mailbox} on Microsoft 365."}


class GmailMailbox:
    """Google Workspace through the Gmail API, using an OAuth refresh token for the hiring mailbox."""

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, mailbox: str, http: httpx.AsyncClient | None = None) -> None:
        if not all([client_id, client_secret, refresh_token, mailbox]):
            raise ConnectorNotConfigured("Google Workspace mail settings are not complete")
        self._c, self.mailbox = (client_id, client_secret, refresh_token), mailbox
        self.http = http or httpx.AsyncClient(timeout=30)
        self.tokens = TokenCache(self._token)

    async def _token(self) -> tuple[str, int]:
        cid, secret, refresh = self._c
        r = await self.http.post("https://oauth2.googleapis.com/token",
                                 data={"grant_type": "refresh_token", "client_id": cid, "client_secret": secret, "refresh_token": refresh})
        r.raise_for_status()
        b = r.json()
        return b["access_token"], int(b.get("expires_in", 3600))

    async def _h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self.tokens.get()}"}

    async def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> str:
        m = EmailMessage()
        m["To"], m["From"], m["Subject"] = to, self.mailbox, subject
        mid = f"<{uuid.uuid4().hex}@hiredesk>"
        m["Message-ID"] = mid
        if reply_to:
            m["In-Reply-To"] = m["References"] = reply_to
        m.set_content(body)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
        r = await self.http.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", headers=await self._h(), json={"raw": raw})
        r.raise_for_status()
        return mid

    async def fetch_new(self, cursor: Any) -> tuple[list[Msg], Any]:
        since = int(cursor or datetime.now(timezone.utc).timestamp())
        r = await self.http.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", headers=await self._h(),
                                params={"q": f"in:inbox after:{since}", "maxResults": "50"})
        r.raise_for_status()
        out, newest = [], since
        for ref in rows(r.json(), "messages"):
            g = await self.http.get(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{ref['id']}", headers=await self._h(),
                                    params={"format": "raw"})
            g.raise_for_status()
            parsed = email_lib.message_from_bytes(base64.urlsafe_b64decode(g.json()["raw"] + "=="))
            out.append(_parse_mime(parsed, self.mailbox))
            newest = max(newest, int(int(g.json().get("internalDate", 0)) / 1000))
        return out, newest

    async def test_connection(self) -> dict[str, Any]:
        r = await self.http.get("https://gmail.googleapis.com/gmail/v1/users/me/profile", headers=await self._h())
        r.raise_for_status()
        return {"message": f"Connected to {r.json().get('emailAddress', self.mailbox)} on Google Workspace."}


def _parse_mime(m: Any, to: str) -> Msg:
    body = ""
    for part in (m.walk() if m.is_multipart() else [m]):
        if part.get_content_type() == "text/plain":
            body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
            break
    return {"id": m.get("Message-ID", ""), "from": parseaddr(m.get("From", ""))[1], "to": to, "subject": m.get("Subject", ""),
            "body": _plain(body), "received_at": _now(), "in_reply_to": m.get("In-Reply-To")}


class SmtpImapMailbox:
    """Any mailbox with SMTP (sending) and IMAP (reading). Use an app password where the provider requires one."""

    def __init__(self, smtp_host: str, smtp_port: str, imap_host: str, imap_port: str, username: str, password: str, from_address: str) -> None:
        if not all([smtp_host, imap_host, username, password, from_address]):
            raise ConnectorNotConfigured("SMTP/IMAP settings are not complete")
        self.smtp, self.imap = (smtp_host, int(smtp_port or 587)), (imap_host, int(imap_port or 993))
        self._login, self.from_address = (username, password), from_address

    def _send_sync(self, to: str, subject: str, body: str, reply_to: str | None) -> str:
        m = EmailMessage()
        m["To"], m["From"], m["Subject"] = to, self.from_address, subject
        mid = f"<{uuid.uuid4().hex}@hiredesk>"
        m["Message-ID"] = mid
        if reply_to:
            m["In-Reply-To"] = m["References"] = reply_to
        m.set_content(body)
        with smtplib.SMTP(*self.smtp, timeout=30) as s:
            s.starttls()
            s.login(*self._login)
            s.send_message(m)
        return mid

    async def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> str:
        return await asyncio.to_thread(self._send_sync, to, subject, body, reply_to)

    def _fetch_sync(self, cursor: Any) -> tuple[list[Msg], Any]:
        with imaplib.IMAP4_SSL(*self.imap) as im:
            im.login(*self._login)
            im.select("INBOX", readonly=True)
            last = int(cursor or 0)
            if not last:  # first run: start from now, don't import the whole inbox
                _, data = im.uid("search", None, "ALL")
                uids = data[0].split()
                return [], int(uids[-1]) if uids else 0
            _, data = im.uid("search", None, f"UID {last + 1}:*")
            out = []
            for uid in [u for u in data[0].split() if int(u) > last]:
                _, msg = im.uid("fetch", uid, "(RFC822)")
                out.append(_parse_mime(email_lib.message_from_bytes(msg[0][1]), self.from_address))
                last = int(uid)
            return out, last

    async def fetch_new(self, cursor: Any) -> tuple[list[Msg], Any]:
        return await asyncio.to_thread(self._fetch_sync, cursor)

    def _test_sync(self) -> None:
        with smtplib.SMTP(*self.smtp, timeout=30) as s:
            s.starttls()
            s.login(*self._login)
        with imaplib.IMAP4_SSL(*self.imap) as im:
            im.login(*self._login)

    async def test_connection(self) -> dict[str, Any]:
        await asyncio.to_thread(self._test_sync)
        return {"message": f"Signed in to SMTP and IMAP as {self._login[0]}."}


CAPS = frozenset({"send", "receive"})
EMAIL_CONNECTORS: dict[str, ConnectorSpec] = {s.id: s for s in (
    ConnectorSpec("practice", "Practice mailbox", "Sample mailbox: nothing is sent; candidates reply automatically.", (),
                  lambda v, h: PracticeMailbox(), CAPS, setup_steps=("Nothing to set up.",), provisional=False),
    ConnectorSpec("microsoft365", "Microsoft 365 (Outlook)", "Sends and reads the hiring mailbox through Microsoft Graph.",
                  (FieldSpec("tenant_id", "Directory (tenant) ID"), FieldSpec("client_id", "Application (client) ID"),
                   FieldSpec("client_secret", "Client secret", "secret"), FieldSpec("mailbox", "Hiring mailbox", placeholder="careers@yourcompany.com")),
                  lambda v, h: GraphMailbox(v["tenant_id"], v["client_id"], v["client_secret"], v["mailbox"], h), CAPS,
                  setup_steps=("In Microsoft Entra, register an app for HireDesk and create a client secret.",
                               "Grant it Mail.Send and Mail.Read application permissions, and have an admin consent.",
                               "Limit it to the hiring mailbox with an application access policy.",
                               "Copy the tenant ID, client ID, secret and mailbox address here."),
                  docs_url="https://learn.microsoft.com/en-us/graph/api/user-sendmail", provisional=False),
    ConnectorSpec("google_workspace", "Google Workspace (Gmail)", "Sends and reads the hiring mailbox through the Gmail API.",
                  (FieldSpec("client_id", "OAuth client ID"), FieldSpec("client_secret", "OAuth client secret", "secret"),
                   FieldSpec("refresh_token", "Refresh token", "secret", help="For the hiring mailbox, scopes gmail.send and gmail.readonly"),
                   FieldSpec("mailbox", "Hiring mailbox", placeholder="careers@yourcompany.com")),
                  lambda v, h: GmailMailbox(v["client_id"], v["client_secret"], v["refresh_token"], v["mailbox"], h), CAPS,
                  setup_steps=("In Google Cloud, create an OAuth client and enable the Gmail API.",
                               "Sign in once as the hiring mailbox with scopes gmail.send and gmail.readonly to get a refresh token.",
                               "Paste the client ID, secret, refresh token and mailbox here."),
                  docs_url="https://developers.google.com/gmail/api/reference/rest", provisional=False),
    ConnectorSpec("smtp_imap", "SMTP / IMAP", "Any mailbox with SMTP sending and IMAP reading.",
                  (FieldSpec("smtp_host", "SMTP server", placeholder="smtp.example.com"), FieldSpec("smtp_port", "SMTP port", default="587"),
                   FieldSpec("imap_host", "IMAP server", placeholder="imap.example.com"), FieldSpec("imap_port", "IMAP port", default="993"),
                   FieldSpec("username", "User name"), FieldSpec("password", "Password or app password", "secret"),
                   FieldSpec("from_address", "From address", placeholder="careers@yourcompany.com")),
                  lambda v, h: SmtpImapMailbox(v["smtp_host"], v["smtp_port"], v["imap_host"], v["imap_port"], v["username"], v["password"], v["from_address"]),
                  CAPS, setup_steps=("Ask IT for the SMTP and IMAP server names and an app password for the hiring mailbox.",), provisional=False),
)}
