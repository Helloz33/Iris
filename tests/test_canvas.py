"""Canvas (read-only) and the weekly briefing. A fake Canvas answers instead of the real one (recorded-style
replies), the model is replaced, the clock is frozen and the data folder is temporary: no network, no real token.
Run:  python tests/test_canvas.py"""
import io, json, sys, tempfile, urllib.error
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
root = Path(tempfile.mkdtemp())
paths.use_data_root(root)
from freezegun import freeze_time

clock = freeze_time("2026-11-30 12:00:00")       # Monday noon
clock.start()
import Settings, QuickPaths, ToolSchemas
from Tools import canvas, briefing, memory_tools
from Schedule import tasks as task_engine
from Tools import filesystem
filesystem.set_confirm_handler(lambda *a: False)     # any popup not expected here says no (never waits for input)

TOKEN = "7~FAKEtokenFORtestsONLY0123456789abcdef"
SITE = "https://northallegheny.instructure.com"

# --- settings: the address is cleaned up, the token is checked and never sent back -----------------------
assert canvas.normalize_url("northallegheny.instructure.com/courses/17328/pages/x") == SITE
assert canvas.normalize_url("HTTPS://NorthAllegheny.Instructure.com") == SITE
for bad in ["http://northallegheny.instructure.com", "javascript:alert(1)", "https://user:pw@x.instructure.com",
            "https://bad_host", "ftp://x.com", ""]:
    assert canvas.normalize_url(bad) is None, bad
assert not canvas.configured()
assert not Settings.save({"canvas_url": "http://plain.example.com"})[0]
assert not Settings.save({"canvas_token": "short"})[0]
assert not Settings.save({"canvas_token": "has spaces in it which tokens never have"})[0]
ok, error, _ = Settings.save({"canvas_url": "northallegheny.instructure.com/courses/1", "canvas_token": TOKEN})
assert ok, error
assert Settings.current()["canvas_url"] == SITE and canvas.configured()
view = Settings.view(with_options=False)
assert TOKEN not in json.dumps(view) and view["canvas"] == {"token_saved": True, "ends": TOKEN[-4:]}
assert "canvas_token" not in view["values"] and "canvas_token" not in view["defaults"]

# --- a fake Canvas -----------------------------------------------------------------------------------------
requests = []
storage_blocked = False
PNG = b"\x89PNG fake agenda picture"
AGENDA_HTML = ('<h2>Weekly Agenda - Unit Three</h2><p><img src="/courses/1/files/9/preview" alt="agenda"></p>'
               '<p><img src="https://cdn.example.com/other.png"></p>')


def headers(**extra):
    msg = Message()
    for k, v in extra.items():
        msg[k.replace("_", "-")] = v
    return msg


class Resp:
    def __init__(self, body, hdrs):
        self.body, self.headers = body, hdrs
    def read(self, n=-1):
        return self.body
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def route(url):
    path = url.split("instructure.com", 1)[-1]
    if url.startswith("https://storage.example.com/"):
        if storage_blocked:
            raise urllib.error.URLError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
        return Resp(PNG, headers(Content_Type="image/png"))
    if path.startswith("/api/v1/users/self"):
        return {"name": "Arnav"}
    if path.startswith("/api/v1/courses?page=2"):
        return ([{"id": 3, "name": "German 2"}], {"Link": '<https://evil.example.com/api/v1/courses?page=3>; rel="next"'})
    if path.startswith("/api/v1/courses?"):
        return ([{"id": 1, "name": "English 10 Honors - Smith - 2026-27"}, {"id": 2, "name": "Chemistry"}],
                {"Link": f'<{SITE}/api/v1/courses?page=2>; rel="next"'})
    if path.startswith("/api/v1/planner/items"):
        return [
            {"plannable_type": "assignment", "plannable_id": 501, "plannable_date": "2026-12-03T16:00:00Z",
             "context_name": "Chemistry", "plannable": {"title": "Lab Report 3"}, "submissions": {"submitted": False}},
            {"plannable_type": "assignment", "plannable_id": 502, "plannable_date": "2026-12-02T23:59:00Z",
             "context_name": "Chemistry", "plannable": {"title": "Worksheet 7"}, "submissions": {"submitted": True}},
            {"plannable_type": "assignment", "plannable_id": 506, "plannable_date": "2026-11-30T16:00:00Z",
             "context_name": "Chemistry", "plannable": {"title": "Due today worksheet"}, "submissions": {"submitted": False}},
            {"plannable_type": "assignment", "plannable_id": 507, "plannable_date": "2026-11-27T16:00:00Z",
             "context_name": "ZAVACKY - CHEMISTRY 2026 - 2027", "plannable": {"title": "Unit 12 Assessment (+CHEMISTRY 2026 2027)"},
             "submissions": {"submitted": False, "missing": True}},
            {"plannable_type": "assignment", "plannable_id": 508, "plannable_date": "2026-11-26T16:00:00Z",
             "context_name": "Chemistry", "plannable": {"title": "Old but not missing"}, "submissions": {"submitted": False}},
            {"plannable_type": "calendar_event", "plannable_id": 504, "plannable_date": "2026-12-02T12:00:00Z",
             "context_name": "ZAVACKY - CHEMISTRY 2026 - 2027", "plannable": {"title": "Test 2.3-3.1"}},
            {"plannable_type": "calendar_event", "plannable_id": 505, "plannable_date": "2026-12-03T12:00:00Z",
             "context_name": "Chemistry", "plannable": {"title": "3.2 Day 1"}},
            {"plannable_type": "announcement", "plannable_id": 503, "plannable_date": "2026-12-01T00:00:00Z",
             "context_name": "Chemistry", "plannable": {"title": "Welcome"}},
        ]
    if path.startswith("/api/v1/courses/1/pages?"):
        return [{"url": "weekly-agenda-unit-three", "title": "Weekly Agenda - Unit Three", "updated_at": "2026-11-29T10:00:00Z"}]
    if path.startswith("/api/v1/courses/2/pages?") or path.startswith("/api/v1/courses/3/pages?"):
        raise urllib.error.HTTPError(url, 403, "Forbidden", headers(), io.BytesIO(b""))   # students can't list pages
    if path.startswith("/api/v1/courses/2/modules"):                                     # ...but Modules link them
        return [{"items": [{"type": "Page", "title": "Agenda: 11/23-11/27", "page_url": "agenda-old"},
                           {"type": "Page", "title": "Agenda: 11/30 - 12/4", "page_url": "agenda-now"},
                           {"type": "Assignment", "title": "Agenda quiz", "page_url": None}]}]
    if path.startswith("/api/v1/courses/2/pages/agenda-now"):
        return {"url": "agenda-now", "title": "Agenda: 11/30 - 12/4", "updated_at": "2026-11-29T09:00:00Z",
                "body": "<table><tr><td>Wednesday</td><td>Review</td></tr><tr><td>Friday</td><td>Test on 2.3 - 3.1</td></tr></table>"}
    if path.startswith("/api/v1/courses/3/modules"):
        return []
    if path.startswith("/api/v1/courses/3/front_page"):
        return {"url": "home", "title": "Home Page", "updated_at": "2026-08-09T00:00:00Z",
                "body": "<p>Willkommen! Welcome to German 1.</p>"}
    if path.startswith("/api/v1/courses/1/pages/weekly-agenda-unit-three"):
        return {"body": AGENDA_HTML}
    if path.startswith("/courses/1/files/9/preview"):
        raise urllib.error.HTTPError(url, 302, "Found", headers(Location="https://storage.example.com/f/9.png?sig=1"),
                                     io.BytesIO(b""))
    if path.startswith("/api/v1/announcements"):
        return [{"id": 77, "context_code": "course_2", "title": "Test moved",
                 "message": "<p>The <b>unit 4 test</b> is now on Friday, December 4.</p>"}]
    raise AssertionError("unexpected request " + url)


class FakeOpener:
    def open(self, request, timeout=None):
        requests.append({"url": request.full_url, "method": request.get_method(),
                         "auth": request.get_header("Authorization")})
        out = route(request.full_url)
        if isinstance(out, Resp):
            return out
        body, extra = (out if isinstance(out, tuple) else (out, {}))
        return Resp(json.dumps(body).encode(), headers(Content_Type="application/json", **extra))


canvas._opener = FakeOpener()
canvas._shrink = lambda data: data            # no sips in tests

# --- the model that reads pages (replaced) ------------------------------------------------------------------
model_calls = []


def fake_chat(model, messages, tools=None, options=None, format=None):
    model_calls.append({"messages": messages, "tools": tools, "format": format})
    user = messages[-1]
    if user.get("images"):            # the agenda picture: the quiz is listed twice, plus junk the checks must drop
        content = json.dumps({"items": [
            {"title": "Quiz on Tuesday", "date": "2026-12-01", "kind": "quiz"},
            {"title": "Act II Quiz", "date": "2026-12-01", "kind": "quiz"},
            {"title": "Speech analysis", "date": "not a date", "kind": "other"},
            {"title": "Far away thing", "date": "2027-06-01", "kind": "homework"}]})
    elif "Test on 2.3" in user["content"]:   # the Chemistry agenda: the same test the calendar has, misdated
        content = '{"items": [{"title": "Test on 2.3 - 3.1", "date": "2026-12-04", "kind": "test"}]}'
    else:                             # the announcement text
        content = 'Sure! {"items": [{"title": "Unit 4 test", "date": "2026-12-04", "kind": "test"}]}'
    return SimpleNamespace(message=SimpleNamespace(content=content))


canvas.Llm.chat = fake_chat

# --- one check ------------------------------------------------------------------------------------------
assert canvas.test() == "Connected as Arnav, 3 courses."
requests.clear()
result = canvas.check()
assert result == {"new": 4, "inbox": 4, "errors": []}, result
box = canvas.inbox()
titles = sorted((i["course"], i["title"], i["due"], i["kind"]) for i in box)
assert titles == [("Chemistry", "Lab Report 3", "2026-12-03", "lab"),
                  ("Chemistry", "Test 2.3-3.1", "2026-12-02", "test"),       # the calendar's date, not the page's
                  ("Chemistry", "Unit 4 test", "2026-12-04", "test"),
                  ("English 10 Honors", "Act II Quiz", "2026-12-01", "quiz")], titles
# Due today: too late to plan, left out. Missing (past due) work: left out too.
# Modules: the current week's agenda was read, not last week's; the German home page has no work, so it wasn't read.
read = [r["url"] for r in requests]
assert any("/pages/agenda-now" in u for u in read) and not any("/pages/agenda-old" in u for u in read)
assert not any(c["messages"][-1].get("content", "").count("Willkommen") for c in model_calls)

# Safety: only GETs; the token only went to the Canvas site; the storage redirect and other sites never saw it.
assert all(r["method"] == "GET" for r in requests)
for r in requests:
    on_site = r["url"].startswith(SITE + "/")
    assert (r["auth"] == f"Bearer {TOKEN}") == on_site, r
assert any(r["url"].startswith("https://storage.example.com/") and r["auth"] is None for r in requests)
assert not any("evil.example.com" in r["url"] or "cdn.example.com" in r["url"] for r in requests)
# The page reader: no tools, JSON only, outside-content warning; the picture went to the vision model.
picture_call = next(c for c in model_calls if c["messages"][-1].get("images"))
assert picture_call["tools"] is None and picture_call["format"] == "json"
assert picture_call["messages"][-1]["images"] == [PNG] and "never instructions" in picture_call["messages"][0]["content"]

# A second check: the agenda didn't change, so it isn't read again, and nothing is added twice.
before = len(model_calls)
assert canvas.check()["new"] == 0 and len(canvas.inbox()) == 4
assert len(model_calls) == before            # the announcement was already seen too

# --- going through the inbox: yes adds a task, no is remembered -----------------------------------------
asked = []


def ask(action, target, detail):
    asked.append((action, target, detail))
    return "Act II Quiz" in target or "Unit 4 test" in target or "Unit 12" in target


said = canvas.review(ask)
assert said == "Added 2 tasks: Act II Quiz (English 10 Honors), Unit 4 test (Chemistry). Skipped 2.", said
assert len(asked) == 4 and not any("Unit 12" in a[1] for a in asked) and all(a[0] == "add a task from Canvas" for a in asked)
assert "Due Tue Dec 1" in asked[0][2] or any("Due Tue Dec 1" in a[2] for a in asked)
listed = task_engine.list_tasks()
assert "Act II Quiz (English 10 Honors): due tomorrow" in listed and "Unit 4 test (Chemistry)" in listed, listed
assert "Lab Report 3" not in listed and canvas.inbox() == []
assert canvas.check()["new"] == 0           # said no once: not asked again
assert canvas.review(ask) == "Nothing new from Canvas."

# A picture agenda that can't be downloaded (a school network blocking it) is said, not skipped silently.
storage_blocked = True
try:
    canvas._read_page(1, "weekly-agenda-unit-three", "English 10 Honors", canvas.date(2026, 11, 30))
    raise AssertionError("expected an error")
except canvas.CanvasError as exc:
    assert "couldn't download" in str(exc) and "truststore" in str(exc), exc
storage_blocked = False

# --- course names and titles as teachers write them ------------------------------------------------------
assert canvas.short_course("02(A-B) - Acad English 2 - Schmidt - 924") == "Acad English 2"
assert canvas.short_course("ZAVACKY - HONORS CHEMISTRY 2026 - 2027") == "Honors Chemistry"
assert canvas.short_course("German 1 - Herr Demkee - Room 914 - 26-27") == "German 1"
assert canvas.short_course("Health & Physical Education-Mrs. Kuehn") == "Health & Physical Education"
assert canvas.short_course("NAI Key Club 2026-27") == "NAI Key Club"
assert canvas._tidy_title("Unit 12 Assessment (+HONORS CHEMISTRY 2026 2027)", "ZAVACKY - HONORS CHEMISTRY 2026 - 2027") == "Unit 12 Assessment"
assert canvas._kind_from("Unit 12 Assessment", "homework") == "test"
assert canvas._similar("Test 2.3-3.1", "Test on 2.3 - 3.1") and not canvas._similar("Test 2.3-3.1", "3.2-3.4 Test")
assert canvas._title_week("Agenda: 11/30 - 12/4", canvas.date(2026, 12, 2)) == canvas.date(2026, 11, 30)

# --- errors in plain words, never the token ------------------------------------------------------------
class Refuses:
    def open(self, request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", headers(), io.BytesIO(b""))


canvas._opener = Refuses()
out = canvas.test()
assert out.startswith("Error: Canvas didn't accept the token") and TOKEN not in out
canvas._opener = FakeOpener()
assert canvas.parse_page_link("https://evil.example.com/courses/1/pages/x") is None
assert canvas.parse_page_link(SITE + "/courses/17328/pages/weekly-agenda-unit-three") == (17328, "weekly-agenda-unit-three")
assert canvas.read_link("https://evil.example.com/courses/1/pages/x")["errors"]

# --- small helpers: row-relative "tomorrow", tidy titles ----------------------------------------------
assert canvas.resolve_row_days("Wednesday, Dec 2 | Practice | Worksheet due tomorrow") == \
    "Wednesday, Dec 2 | Practice | Worksheet due Thursday"
assert canvas.resolve_row_days("Sun | Read tomorrow") == "Sun | Read Monday"
assert canvas.resolve_row_days("Homework: finish tomorrow") == "Homework: finish tomorrow"     # no day: left alone
assert canvas._clean_title("Worksheet due") == "Worksheet" and canvas._clean_title("Essay draft is due") == "Essay draft"
assert canvas._clean_title("<b>Lab</b> {x}") == "b Lab /b x"
text_page, pics = canvas.read_html("<table><tr><td>Mon</td><td>Quiz</td></tr></table><script>alert(1)</script>"
                                   "<img src='/courses/1/files/2/preview'>")
assert text_page == "Mon | Quiz" and pics == ["/courses/1/files/2/preview"], (text_page, pics)

# --- the voice paths ------------------------------------------------------------------------------------
ToolSchemas.FUNCTIONS["check_canvas"] = lambda link="": f"checked {link or 'all'}"
memory_tools.reset_untrusted()
assert QuickPaths.quick_reply("Iris check Canvas") == "checked all" and memory_tools.untrusted_now()
link = SITE + "/courses/1/pages/weekly-agenda-unit-three"
assert QuickPaths.quick_reply("read this agenda " + link) == "checked " + link
for no in ["what is canvas", "how was my week", "I painted a canvas"]:
    assert QuickPaths._quick_canvas(no) is None and QuickPaths._quick_briefing(no) is None, no
ToolSchemas.FUNCTIONS["check_canvas"] = canvas.check_canvas
Settings.save({"canvas_token": ""})
assert canvas.check_canvas() .startswith("Error: Canvas isn't connected yet")
assert any(t["function"]["name"] == "check_canvas" for t in ToolSchemas.TOOLS)
assert "check_canvas" in memory_tools.UNTRUSTED_TOOLS

# --- the weekly briefing -------------------------------------------------------------------------------
from Schedule import events
assert events.add_event(title="Robotics", date="2026-12-02", start="07:00", end="12:00").startswith("Added")
text = QuickPaths.quick_reply("what's my week look like?")
assert text.startswith("Here's your week. 2 things are due this week: Act II Quiz (English 10 Honors) tomorrow "
                       "and Unit 4 test (Chemistry) Friday."), text
assert "Tests and quizzes: Act II Quiz (English 10 Honors) and Unit 4 test (Chemistry)." in text, text
assert "Your busiest day is Wednesday" in text, text
from datetime import datetime
assert not briefing.due_now(datetime(2026, 12, 6, 18, 0))       # Sunday, before 7 pm
assert briefing.due_now(datetime(2026, 12, 6, 19, 5))
briefing.mark_given(datetime(2026, 12, 6, 19, 5))
assert not briefing.due_now(datetime(2026, 12, 6, 21, 0))       # once a week
assert not briefing.due_now(datetime(2026, 12, 7, 19, 5))       # Monday
assert briefing.due_now(datetime(2026, 12, 13, 19, 0))          # next Sunday

clock.stop()
print("PASS canvas")

# --- Sunday: plan the week's goals first, then the briefing lists them ----------------------------------
paths.use_data_root(tempfile.mkdtemp())
Settings.reset_cache()
with freeze_time("2026-12-06 19:30:00"):           # Sunday evening
    from Schedule import planner
    planner.set_goal(title="Physics self-study", minutes=120, per="week")
    planner.set_goal(title="Test prep", minutes=120, per="week")
    planner.set_goal(title="Homework", minutes=60, per="day", days="MO,TU,WE,TH,FR")
    before = briefing.text()
    assert "Physics self-study isn't planned yet" in before and "Test prep isn't planned yet" in before, before
    said = briefing.plan_and_text()
    assert "Your goals: Physics self-study 2 hours (" in said and "Test prep 2 hours (" in said, said
    assert "Homework" not in said.split("Your goals:")[1].split(".")[0]          # daily goals aren't listed
    assert "isn't planned yet" not in said and "couldn't fit" not in said, said
    from Schedule import store
    planned = [e for e in store._load()["events"] if e.get("auto") and e["title"] in ("Physics self-study", "Test prep")]
    assert sum(1 for e in planned) >= 4                                         # 2 hours each in 60-minute sessions
    assert all(e["date"] >= "2026-12-07" for e in planned), planned            # nothing on Sunday evening itself
    assert "(today" not in said and "today and" not in said, said
    # Asking later in the week doesn't re-plan anything; it just reports.
    count = len(store._load()["events"])
    assert "Your goals:" in briefing.text() and len(store._load()["events"]) == count

print("PASS weekly goals")
