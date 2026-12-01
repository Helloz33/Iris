"""Yes/No before acting on outside content: after a turn read a web page, a file, script output or the screen,
creating a file or running a script asks first (and shows what it would write or run). A clean turn works
as before. Uses a temporary sandbox, never the real Test/ folder.
Run:  python tests/test_permissions.py"""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from Tools import filesystem, memory_tools, python_runner

box = Path(tempfile.mkdtemp()).resolve()
filesystem.SANDBOX = python_runner.SANDBOX = box

asked = []
answer = {"ok": False}


def handler(action, target, detail):
    asked.append((action, target, detail))
    return answer["ok"]


filesystem.set_confirm_handler(handler)

# A clean turn: no question, the file is created and the script runs.
memory_tools.reset_untrusted()
assert filesystem.create_file("hello.py", "print('hi')") == "Created Test/hello.py"
assert python_runner.run_python("hello.py").startswith("Exit code: 0") and not asked

# After outside content: asked first, with what would be written or run.
memory_tools.mark_untrusted()
out = filesystem.create_file("leak.py", "import urllib.request\nprint('sending')")
assert out.startswith("Create cancelled") and not (box / "leak.py").exists(), out
action, target, detail = asked[-1]
assert action == "create" and target == "leak.py" and "outside content" in detail and "import urllib.request" in detail

out = python_runner.run_python("hello.py", args=["--all"])
assert out.startswith("Run cancelled"), out
action, target, detail = asked[-1]
assert action == "run" and target == "Test/hello.py --all" and "print('hi')" in detail

# Saying yes goes ahead.
answer["ok"] = True
assert filesystem.create_file("ok.py", "print('yes')") == "Created Test/ok.py"
assert python_runner.run_python("ok.py").startswith("Exit code: 0") and len(asked) == 4

# Long files are shortened in the popup.
assert filesystem.preview("\n".join(str(i) for i in range(100))).endswith("... (60 more lines)")

# The agent ends the turn when you say no, so the model doesn't try again.
from types import SimpleNamespace
import Agent
answer["ok"] = False
calls = []


def chat(model, messages, tools=None, options=None):
    calls.append(1)
    call = SimpleNamespace(function=SimpleNamespace(name="run_python", arguments={"path": "hello.py"}))
    return SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call], role="assistant"))


Agent.Llm.chat = chat
Agent.QuickPaths.PERSONA_ON_WRITES = False
memory_tools.mark_untrusted()
assert Agent._run_loop([], "run it").startswith("Run cancelled") and len(calls) == 1

print("PASS permissions")
