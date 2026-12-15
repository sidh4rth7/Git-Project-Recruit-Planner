"""Allowlisted Google REST adapters. No Google dependency is imported offline."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

from ..domain import Interval
from ..workflow import ValidationError
from .calendar import RemoteConflict, Unavailable, Uncertain

SCOPES = ["https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/spreadsheets.readonly"]


def login(client_secrets, token_file):
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise RuntimeError("Install the google extra: pip install -e '.[google]'") from exc
    target = Path(token_file).expanduser()
    if target.exists():
        raise ValidationError("Token file already exists; choose a new path")
    flow = InstalledAppFlow.from_client_secrets_file(client_secrets, SCOPES)
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(credentials.to_json())
    return {"oauth_complete": True, "token_file": str(target), "scopes": SCOPES}


class GoogleHTTP:
    def __init__(self, token_file, sleep=time.sleep):
        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import AuthorizedSession
        except ImportError as exc:
            raise RuntimeError("Install the google extra: pip install -e '.[google]'") from exc
        credentials = Credentials.from_authorized_user_file(str(token_file), SCOPES)
        self.session = AuthorizedSession(credentials)
        self.sleep = sleep

    def request(self, method, url, *, allow_missing=False, **kwargs):
        # Only known Google API hosts and paths are constructed by this module.
        if not url.startswith(("https://www.googleapis.com/calendar/v3/", "https://sheets.googleapis.com/v4/")):
            raise ValidationError("Unsupported API target")
        for attempt in range(3):
            try:
                response = self.session.request(method, url, timeout=20, **kwargs)
            except Exception as exc:
                # Never log OAuth objects, headers or arbitrary response bodies.
                raise (Unavailable if method == "GET" else Uncertain)("Google request failed; credentials or network may be unavailable") from exc
            if allow_missing and response.status_code in {404, 410}:
                return None
            if response.status_code in {409, 412}:
                raise RemoteConflict("Calendar identity or event-version conflict")
            if method == "GET" and (response.status_code == 429 or response.status_code >= 500) and attempt < 2:
                self.sleep(min(2 ** attempt, 4))
                continue
            if response.status_code >= 500 and method != "GET":
                raise Uncertain("Google returned a server error after a write; reconcile by event ID")
            if response.status_code >= 400:
                raise Unavailable("Google API unavailable (HTTP " + str(response.status_code) + ")")
            if response.status_code == 204:
                return {}
            return response.json()
        raise Unavailable("Google read retry budget exhausted")


class GoogleCalendar:
    def __init__(self, http, calendars):
        self.http = http
        self.calendars = dict(calendars)
        if "organizer" not in calendars or any(not v or v == "primary" or not v.endswith("@group.calendar.google.com") for v in calendars.values()):
            raise ValidationError("Use explicit dedicated test calendar IDs, never primary or personal email IDs")
        if len(set(calendars.values())) != len(calendars):
            raise ValidationError("Each resource requires a distinct test calendar")

    def _url(self, person, identity=None):
        if person not in self.calendars:
            raise Unavailable("No allowlisted calendar for " + person)
        base = "https://www.googleapis.com/calendar/v3/calendars/" + quote(self.calendars[person], safe="") + "/events"
        return base + "/" + quote(identity, safe="") if identity else base

    def _read(self, event, person, timezone="Asia/Kolkata"):
        if event.get("status") == "cancelled" or event.get("transparency") == "transparent":
            return None
        private = event.get("extendedProperties", {}).get("private", {})
        try:
            people = json.loads(private["coordinator_people"]) if private.get("coordinator_people") else [person]
            if not isinstance(people, list) or not all(isinstance(p, str) for p in people):
                raise ValueError("Invalid people")
            def parse_boundary(value):
                if "dateTime" in value:
                    return value["dateTime"]
                return datetime.fromisoformat(value["date"]).replace(tzinfo=ZoneInfo(timezone)).isoformat()
            span = Interval.read([parse_boundary(event["start"]), parse_boundary(event["end"])])
        except (KeyError, TypeError, ValueError) as exc:
            raise Unavailable("Calendar contains an unreadable busy event") from exc
        return {"id": event["id"], "booking_id": private.get("coordinator_booking"),
                "interval": span.json(), "people": people, "etag": event["etag"], "status": "confirmed"}

    def list_events(self, person, horizon):
        # Candidate windows are explicit; candidate calendars are never requested.
        if person not in self.calendars:
            if person.startswith("candidate-"):
                return []
            raise Unavailable("No allowlisted calendar for " + person)
        params = {"timeMin": horizon.start.isoformat(), "timeMax": horizon.end.isoformat(),
                  "singleEvents": "true", "showDeleted": "false", "maxResults": 2500}
        result = []
        while True:
            page = self.http.request("GET", self._url(person), params=params)
            for raw in page.get("items", []):
                event = self._read(raw, person, page.get("timeZone", "Asia/Kolkata"))
                if event:
                    result.append(event)
            if not page.get("nextPageToken"):
                return result
            params["pageToken"] = page["nextPageToken"]

    def get(self, identity):
        raw = self.http.request("GET", self._url("organizer", identity), allow_missing=True)
        return self._read(raw, "organizer") if raw else None

    def put(self, event, etag=None):
        body = {"summary": "Interview · " + event["application"] + " · " + event["round"],
                "start": {"dateTime": event["interval"][0]}, "end": {"dateTime": event["interval"][1]},
                "extendedProperties": {"private": {"coordinator_booking": event["booking_id"],
                                                    "coordinator_people": json.dumps(event["people"])}}}
        if etag:
            raw = self.http.request("PUT", self._url("organizer", event["id"]),
                                    params={"sendUpdates": "none"}, json=body, headers={"If-Match": etag})
        else:
            body["id"] = event["id"]
            raw = self.http.request("POST", self._url("organizer"), params={"sendUpdates": "none"}, json=body)
        return self._read(raw, "organizer")

    def delete(self, identity, etag):
        self.http.request("DELETE", self._url("organizer", identity), allow_missing=True,
                          params={"sendUpdates":"none"}, headers={"If-Match":etag})


class GoogleSheets:
    def __init__(self, http, sheet_id, input_range):
        self.http, self.sheet_id, self.input_range = http, sheet_id, input_range
        if not sheet_id or not input_range:
            raise ValidationError("Explicit decision spreadsheet and input range are required")

    def decisions(self):
        url = "https://sheets.googleapis.com/v4/spreadsheets/" + quote(self.sheet_id, safe="") + "/values/" + quote(self.input_range, safe="")
        values = self.http.request("GET", url).get("values", [])
        if not values:
            raise Unavailable("Decision input tab has no header; availability is unknown")
        header = values[0]
        required = {"id", "application", "attempt", "outcome", "timestamp"}
        if not required.issubset(header) or len(header) != len(set(header)):
            raise ValidationError("Decision sheet header is invalid")
        return [dict(zip(header, row)) for row in values[1:] if any(str(cell).strip() for cell in row)]


def workspace(config_file):
    path = Path(config_file).resolve()
    config = json.loads(path.read_text())
    if config.get("dedicated_test_resources") is not True:
        raise ValidationError("Workspace config must explicitly designate dedicated test resources")
    token_file = Path(config["token_file"]).expanduser()
    if not token_file.is_absolute():
        token_file = path.parent / token_file
    http = GoogleHTTP(token_file)
    calendar = GoogleCalendar(http, config["calendars"])
    sheet = GoogleSheets(http, config["spreadsheet_id"], config["decision_range"])
    return calendar, sheet.decisions, config.get("recruiter", "recruiter")
