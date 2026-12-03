"""Calendar connectors: interviewers' free/busy and interview events.

- Microsoft 365: Microsoft Graph getSchedule and events (Calendars.ReadWrite application permission).
- Google Calendar: freeBusy and events with an OAuth refresh token that can manage interviewers' calendars.
- Practice: calendars in memory, with lunch and a few meetings already booked.

Every connector has: busy(emails, start, end) -> {email: [(start, end)]}; create_event(...) -> event id;
move_event(...); cancel_event(...); test_connection(). Times are timezone-aware datetimes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.connectors.base import ConnectorNotConfigured
from app.hiring.base import ConnectorSpec, FieldSpec, TokenCache, rows

IST = ZoneInfo("Asia/Kolkata")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class PracticeCalendar:
    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}

    def _seeded(self, email: str, day: datetime) -> list[tuple[datetime, datetime]]:
        d = day.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
        busy = [(d.replace(hour=13), d.replace(hour=14))]  # lunch
        if d.weekday() in (0, 2, 4):
            busy.append((d.replace(hour=10), d.replace(hour=11, minute=30)))  # store opening and briefing
        if hash(email) % 2:
            busy.append((d.replace(hour=16), d.replace(hour=17)))
        return busy

    async def busy(self, emails: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, datetime]]]:
        out = {}
        for e in emails:
            blocks, day = [], start
            while day < end:
                blocks += self._seeded(e, day)
                day += timedelta(days=1)
            blocks += [(ev["start"], ev["end"]) for ev in self.events.values() if ev["calendar"] == e and ev["status"] != "cancelled"]
            out[e] = [(a, b) for a, b in blocks if b > start and a < end]
        return out

    async def create_event(self, calendar: str, title: str, start: datetime, end: datetime, attendees: list[str],
                           location: str, description: str) -> str:
        eid = f"evt_{uuid.uuid4().hex[:8]}"
        self.events[eid] = {"calendar": calendar, "title": title, "start": start, "end": end, "attendees": attendees,
                            "location": location, "description": description, "status": "confirmed"}
        return eid

    async def move_event(self, calendar: str, event_id: str, start: datetime, end: datetime) -> None:
        self.events[event_id].update(start=start, end=end)

    async def cancel_event(self, calendar: str, event_id: str) -> None:
        self.events[event_id]["status"] = "cancelled"

    async def test_connection(self) -> dict[str, Any]:
        return {"message": "Practice calendars ready: lunch 1-2 pm daily, briefings Mon/Wed/Fri mornings."}


class GraphCalendar:
    def __init__(self, tenant_id: str, client_id: str, client_secret: str, organizer: str, http: httpx.AsyncClient | None = None) -> None:
        if not all([tenant_id, client_id, client_secret, organizer]):
            raise ConnectorNotConfigured("Microsoft 365 calendar settings are not complete")
        self.tenant, self.cid, self.secret, self.organizer = tenant_id, client_id, client_secret, organizer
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
        return {"Authorization": f"Bearer {await self.tokens.get()}", "Prefer": 'outlook.timezone="UTC"'}

    async def busy(self, emails: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, datetime]]]:
        r = await self.http.post(f"https://graph.microsoft.com/v1.0/users/{self.organizer}/calendar/getSchedule", headers=await self._h(),
                                 json={"schedules": emails, "startTime": {"dateTime": _iso(start)[:-1], "timeZone": "UTC"},
                                       "endTime": {"dateTime": _iso(end)[:-1], "timeZone": "UTC"}, "availabilityViewInterval": 30})
        r.raise_for_status()
        out = {}
        for s in rows(r.json(), "value"):
            out[s["scheduleId"]] = [(_parse(i["start"]["dateTime"] + "Z"), _parse(i["end"]["dateTime"] + "Z"))
                                    for i in s.get("scheduleItems", []) if i.get("status") != "free"]
        return out

    async def create_event(self, calendar: str, title: str, start: datetime, end: datetime, attendees: list[str],
                           location: str, description: str) -> str:
        body = {"subject": title, "body": {"contentType": "Text", "content": description},
                "start": {"dateTime": _iso(start)[:-1], "timeZone": "UTC"}, "end": {"dateTime": _iso(end)[:-1], "timeZone": "UTC"},
                "location": {"displayName": location}, "attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in attendees]}
        r = await self.http.post(f"https://graph.microsoft.com/v1.0/users/{calendar}/events", headers=await self._h(), json=body)
        r.raise_for_status()
        return r.json()["id"]

    async def move_event(self, calendar: str, event_id: str, start: datetime, end: datetime) -> None:
        r = await self.http.patch(f"https://graph.microsoft.com/v1.0/users/{calendar}/events/{event_id}", headers=await self._h(),
                                  json={"start": {"dateTime": _iso(start)[:-1], "timeZone": "UTC"}, "end": {"dateTime": _iso(end)[:-1], "timeZone": "UTC"}})
        r.raise_for_status()

    async def cancel_event(self, calendar: str, event_id: str) -> None:
        r = await self.http.post(f"https://graph.microsoft.com/v1.0/users/{calendar}/events/{event_id}/cancel", headers=await self._h(),
                                 json={"comment": "Cancelled by the hiring team"})
        r.raise_for_status()

    async def test_connection(self) -> dict[str, Any]:
        r = await self.http.get(f"https://graph.microsoft.com/v1.0/users/{self.organizer}/calendar", headers=await self._h())
        r.raise_for_status()
        return {"message": f"Connected to {self.organizer}'s calendar on Microsoft 365."}


class GoogleCalendar:
    API = "https://www.googleapis.com/calendar/v3"

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, http: httpx.AsyncClient | None = None) -> None:
        if not all([client_id, client_secret, refresh_token]):
            raise ConnectorNotConfigured("Google Calendar settings are not complete")
        self._c = (client_id, client_secret, refresh_token)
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

    async def busy(self, emails: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, datetime]]]:
        r = await self.http.post(f"{self.API}/freeBusy", headers=await self._h(),
                                 json={"timeMin": _iso(start), "timeMax": _iso(end), "items": [{"id": e} for e in emails]})
        r.raise_for_status()
        cals = r.json().get("calendars", {})
        return {e: [(_parse(b["start"]), _parse(b["end"])) for b in cals.get(e, {}).get("busy", [])] for e in emails}

    async def create_event(self, calendar: str, title: str, start: datetime, end: datetime, attendees: list[str],
                           location: str, description: str) -> str:
        r = await self.http.post(f"{self.API}/calendars/{calendar}/events", headers=await self._h(), params={"sendUpdates": "all"},
                                 json={"summary": title, "description": description, "location": location,
                                       "start": {"dateTime": _iso(start)}, "end": {"dateTime": _iso(end)},
                                       "attendees": [{"email": a} for a in attendees]})
        r.raise_for_status()
        return r.json()["id"]

    async def move_event(self, calendar: str, event_id: str, start: datetime, end: datetime) -> None:
        r = await self.http.patch(f"{self.API}/calendars/{calendar}/events/{event_id}", headers=await self._h(), params={"sendUpdates": "all"},
                                  json={"start": {"dateTime": _iso(start)}, "end": {"dateTime": _iso(end)}})
        r.raise_for_status()

    async def cancel_event(self, calendar: str, event_id: str) -> None:
        r = await self.http.delete(f"{self.API}/calendars/{calendar}/events/{event_id}", headers=await self._h(), params={"sendUpdates": "all"})
        r.raise_for_status()

    async def test_connection(self) -> dict[str, Any]:
        r = await self.http.get(f"{self.API}/users/me/calendarList", headers=await self._h(), params={"maxResults": "1"})
        r.raise_for_status()
        return {"message": "Connected to Google Calendar."}


CAPS = frozenset({"free_busy", "create_event"})
CALENDAR_CONNECTORS: dict[str, ConnectorSpec] = {s.id: s for s in (
    ConnectorSpec("practice", "Practice calendars", "Sample calendars with lunch and a few meetings already booked.", (),
                  lambda v, h: PracticeCalendar(), CAPS, setup_steps=("Nothing to set up.",), provisional=False),
    ConnectorSpec("microsoft365", "Microsoft 365 (Outlook calendar)", "Reads interviewers' free/busy and books interviews in their calendars.",
                  (FieldSpec("tenant_id", "Directory (tenant) ID"), FieldSpec("client_id", "Application (client) ID"),
                   FieldSpec("client_secret", "Client secret", "secret"),
                   FieldSpec("organizer", "Scheduling mailbox", placeholder="careers@yourcompany.com", help="Used to read interviewers' schedules")),
                  lambda v, h: GraphCalendar(v["tenant_id"], v["client_id"], v["client_secret"], v["organizer"], h), CAPS,
                  setup_steps=("Use the same Entra app as for email, or a new one, with Calendars.ReadWrite application permission.",
                               "Restrict it to interviewers' mailboxes with an application access policy.",
                               "Copy the tenant ID, client ID, secret and a scheduling mailbox here."),
                  docs_url="https://learn.microsoft.com/en-us/graph/api/calendar-getschedule", provisional=False),
    ConnectorSpec("google_calendar", "Google Calendar", "Reads interviewers' free/busy and books interviews in their calendars.",
                  (FieldSpec("client_id", "OAuth client ID"), FieldSpec("client_secret", "OAuth client secret", "secret"),
                   FieldSpec("refresh_token", "Refresh token", "secret", help="From an account that can manage interviewers' calendars")),
                  lambda v, h: GoogleCalendar(v["client_id"], v["client_secret"], v["refresh_token"], h), CAPS,
                  setup_steps=("Enable the Google Calendar API and create an OAuth client.",
                               "Interviewers share their calendars (make changes) with the scheduling account.",
                               "Sign in once as that account with the calendar scope to get a refresh token, and paste it here."),
                  docs_url="https://developers.google.com/calendar/api/v3/reference/freebusy/query", provisional=False),
)}
