"""Opening apps and links: what counts as an 'open' request, saved links, and the safety rules.
Run:  python tests/test_opener.py"""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from Tools import memory_tools, opener, system
import Tools.opener as op
import QuickPaths

# The real functions refuse anything that is not a plain app name or a web address.
assert system.open_app("-a Terminal") is False and system.open_app("/bin/sh") is False
assert system.open_url("file:///x") is False and system.open_url("javascript:alert(1)") is False

# Pretend to be a Mac with a few apps, and record what would be opened instead of opening it.
system.IS_MAC = True
system._apps = ["Spotify", "Google Chrome", "Visual Studio Code", "Xcode", "Notes", "Microsoft Word", "Finder"]
opened = []
system.open_app = lambda name: (opened.append(("app", name)), True)[1]
system.open_url = lambda url: (opened.append(("url", url)), True)[1]
asked = []
op.ask_permission = lambda action, target, detail="": (asked.append(target), False)[1]

parse = opener.parse_open_request
assert parse("open Spotify") == {"action": "open", "what": "Spotify"}
assert parse("can you open chrome please")["what"] == "chrome"
assert parse("launch vs code")["what"] == "vs code"
assert parse("open youtube.com")["what"] == "youtube.com"
# Not ours: files, unknown things, and ordinary sentences that start with "start" or "open".
for text in ("open calculator.py", "open notes.md", "start my essay", "start a study session at 5",
             "open the pod bay doors", "open my school portal", "what time is it"):
    assert parse(text) is None, text

assert opener.open_item("spotify") == "Opened Spotify."
assert opener.open_item("chrome") == "Opened Google Chrome."
assert opener.open_item("code") == "Opened Visual Studio Code."        # alias wins over Xcode
assert opener.open_item("youtube.com") == "Opened youtube.com in the browser."
assert opened[-1] == ("url", "https://youtube.com")

# Saved links
saved = parse("save https://canvas.example.edu/courses as my school portal")
assert saved == {"action": "save", "name": "school portal", "url": "https://canvas.example.edu/courses"}
assert opener.save_link(saved["name"], saved["url"]).startswith("Saved link: school portal")
assert parse("pull up my school portal") == {"action": "open", "what": "my school portal"}
assert opener.open_item("the school portal") == "Opened school portal in the browser."
assert opened[-1] == ("url", "https://canvas.example.edu/courses")
assert "school portal: https://canvas.example.edu/courses" in opener.list_links()
assert parse("remove the link school portal") == {"action": "remove", "name": "school portal"}
assert opener.save_link("school portal", "").startswith("Removed")
assert opener.find_link("school portal") is None

# Safety: only web addresses, app names are never paths or options.
before = len(opened)
for bad in ("javascript:alert(1)", "file:///etc/passwd", "../../evil", "-a Terminal", "/Applications/Evil.app", ""):
    assert opener.open_item(bad).startswith("Error"), bad
assert opener.save_link("x", "file:///etc/passwd").startswith("Error")
assert len(opened) == before
# A web address that arrives after the turn read web/file content is only opened with a yes.
memory_tools.mark_untrusted()
before = len(opened)
assert opener.open_item("evil.example.com").startswith("Opening cancelled") and asked == ["https://evil.example.com"]
assert len(opened) == before
memory_tools.reset_untrusted()

# The direct path speaks the result.
reply = QuickPaths.quick_reply("open spotify")
assert reply and reply.startswith("Opened Spotify"), reply
assert QuickPaths._quick_open("open calculator.py") is None
print("PASS opener")
