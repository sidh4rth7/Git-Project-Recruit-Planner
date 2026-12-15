import json
import unittest

from interview_coordinator.domain import Interval
from interview_coordinator.integrations.calendar import RemoteConflict, Unavailable, Uncertain
from interview_coordinator.integrations.google_workspace import GoogleCalendar, GoogleHTTP, GoogleSheets
from interview_coordinator.store import Store
from interview_coordinator.validation import load_fixture


class StubHTTP:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class GoogleAdapterTests(unittest.TestCase):
    def test_personal_calendars_are_rejected(self):
        with self.assertRaises(ValueError):
            GoogleCalendar(StubHTTP([]), {"organizer":"primary"})

    def test_sheet_headers_and_row_identity(self):
        http = StubHTTP([{"values":[["id","application","attempt","outcome","timestamp"],
                                    ["decision-1","E","E-r1","advance","2026-12-14T09:00:00+05:30"]]}])
        rows = GoogleSheets(http, "explicit-sheet", "Decisions!A:F").decisions()
        self.assertEqual(rows[0]["id"], "decision-1")
        self.assertIn("explicit-sheet", http.calls[0][1])

    def test_blank_sheet_is_unknown(self):
        with self.assertRaises(Unavailable):
            GoogleSheets(StubHTTP([{}]), "sheet", "Decisions!A:F").decisions()

    def test_event_write_uses_stable_id_and_etag(self):
        target = {"id":"a"*40,"booking_id":"attempt-A","interval":["2026-12-18T04:30:00+00:00","2026-12-18T05:30:00+00:00"],"people":["candidate-a","dev","organizer"],"application":"A","round":"r2"}
        raw = {"id":target["id"],"etag":"v1","start":{"dateTime":target["interval"][0]},"end":{"dateTime":target["interval"][1]},"extendedProperties":{"private":{"coordinator_booking":"attempt-A","coordinator_people":json.dumps(target["people"])}}}
        http = StubHTTP([raw, dict(raw, etag="v2")])
        cal = GoogleCalendar(http, {"organizer":"demo@group.calendar.google.com"})
        self.assertEqual(cal.put(target)["etag"], "v1")
        self.assertEqual(http.calls[0][2]["json"]["id"], target["id"])
        cal.put(target, "v1")
        self.assertEqual(http.calls[1][2]["headers"], {"If-Match":"v1"})
        self.assertEqual(http.calls[1][0], "PUT")
        self.assertEqual(http.calls[1][2]["params"]["sendUpdates"], "none")

    def test_busy_pagination_and_all_day_timezone(self):
        event = {"id":"holiday","etag":"1","start":{"date":"2026-12-18"},"end":{"date":"2026-12-19"}}
        http = StubHTTP([{"items":[event],"timeZone":"Asia/Kolkata","nextPageToken":"next"},{"items":[]}])
        cal = GoogleCalendar(http, {"organizer":"demo@group.calendar.google.com","dev":"dev@group.calendar.google.com"})
        events = cal.list_events("dev", Interval.read(["2026-12-18T00:00:00+05:30","2026-12-19T00:00:00+05:30"]))
        self.assertEqual(events[0]["interval"][0], "2026-12-17T18:30:00+00:00")
        self.assertEqual(http.calls[1][2]["params"]["pageToken"], "next")

    def transport(self, statuses):
        class Response:
            def __init__(self, status): self.status_code = status
            def json(self): return {"ok":True}
        class Session:
            def __init__(self): self.calls = 0
            def request(self, *args, **kwargs):
                self.calls += 1
                return Response(statuses.pop(0))
        transport = GoogleHTTP.__new__(GoogleHTTP)
        transport.session = Session()
        transport.sleep = lambda duration: None
        return transport

    def test_quota_reads_have_bounded_retry(self):
        transport = self.transport([429, 503, 200])
        self.assertTrue(transport.request("GET", "https://www.googleapis.com/calendar/v3/example")["ok"])
        self.assertEqual(transport.session.calls, 3)
        transport = self.transport([429,429,429])
        with self.assertRaises(Unavailable):
            transport.request("GET", "https://www.googleapis.com/calendar/v3/example")
        self.assertEqual(transport.session.calls, 3)

    def test_server_error_on_write_is_uncertain(self):
        transport = self.transport([503])
        with self.assertRaises(Uncertain):
            transport.request("POST", "https://www.googleapis.com/calendar/v3/example")
        self.assertEqual(transport.session.calls, 1)

    def test_etag_conflict_is_visible(self):
        transport = self.transport([412])
        with self.assertRaises(RemoteConflict):
            transport.request("PUT", "https://www.googleapis.com/calendar/v3/example")

    def test_revoked_credentials_are_unavailable(self):
        transport = self.transport([401])
        with self.assertRaises(Unavailable):
            transport.request("GET", "https://www.googleapis.com/calendar/v3/example")

    def test_non_google_url_is_rejected(self):
        with self.assertRaises(ValueError):
            self.transport([]).request("GET", "https://example.com/collect")


if __name__ == "__main__":
    unittest.main()
