"""Grok Build transport, tested against a fake `grok` on PATH."""
import asyncio
import json
import os
import stat
import sys
import textwrap

import pytest

from sellbird_alf import grok

FAKE = textwrap.dedent('''\
    #!{python}
    import json, os, sys
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_GROK_MODE", "ok")
    if args == ["--help"]:
        flags = ["--prompt-file", "--output-format", "--tools", "--disallowed-tools", "--deny",
                 "--max-turns", "--no-subagents", "--disable-web-search", "--no-plan", "--verbatim"]
        if mode == "old":
            flags.remove("--disallowed-tools")
        print("Usage: grok [OPTIONS]\\n" + "\\n".join("  " + f for f in flags))
        sys.exit(0)
    prompt = open(args[args.index("--prompt-file") + 1], encoding="utf-8").read()
    record = {{"argv": args, "cwd": os.getcwd(), "files": sorted(os.listdir(".")),
              "api_key": bool(os.environ.get("XAI_API_KEY") or os.environ.get("GROK_CODE_XAI_API_KEY")),
              "memory": os.environ.get("GROK_MEMORY"), "prompt": prompt}}
    with open(os.environ["FAKE_GROK_LOG"], "a") as log:
        log.write(json.dumps(record) + "\\n")
    if mode == "auth":
        print(json.dumps({{"type": "error", "message": "Not logged in. Run grok login."}})); sys.exit(1)
    if mode == "limit":
        print(json.dumps({{"type": "error", "message": "429 Too Many Requests: usage limit"}})); sys.exit(1)
    turns = 2 if mode == "tool" else 1
    print(json.dumps({{"text": "Echo: " + prompt[:40], "stopReason": "end_turn", "num_turns": turns,
                      "total_cost_usd": 0.0001}}))
''')


@pytest.fixture
def fake_grok(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "grok"
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GROK_LOG", str(log))
    monkeypatch.setenv("XAI_API_KEY", "xai-should-be-hidden")
    monkeypatch.delenv("ALF_GROK_USE_API_KEY", raising=False)
    grok.clear_cache()
    yield log
    grok.clear_cache()


def _calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_isolated_call_returns_text(fake_grok):
    out = asyncio.run(grok.GrokTransport()("Write a short note about Desert Rose", timeout=30))
    assert out.startswith("Echo: Write a short note")
    call = _calls(fake_grok)[0]
    argv = call["argv"]
    assert "Write a short note" not in " ".join(argv)          # prompt never in argv
    assert call["files"] == ["prompt.txt"]                      # fresh, empty working folder
    assert call["api_key"] is False                             # subscription login, no API billing
    assert call["memory"] == "0"
    assert argv[argv.index("--max-turns") + 1] == "1"
    assert "run_terminal_cmd" in argv[argv.index("--disallowed-tools") + 1]
    assert "Bash(*)" in argv and "WebFetch(*)" in argv and "MCPTool(*)" in argv
    assert "--no-subagents" in argv and "--disable-web-search" in argv
    assert "--yolo" not in argv and "--always-approve" not in argv
    assert "--no-plan" in argv and "--verbatim" in argv        # optional flags this Grok lists
    assert "--no-auto-update" not in argv                       # ...and not ones it doesn't


def test_api_key_passes_only_when_asked(fake_grok, monkeypatch):
    monkeypatch.setenv("ALF_GROK_USE_API_KEY", "1")
    asyncio.run(grok.GrokTransport()("hi", timeout=30))
    assert _calls(fake_grok)[0]["api_key"] is True


def test_reply_after_a_tool_turn_is_thrown_away(fake_grok, monkeypatch):
    monkeypatch.setenv("FAKE_GROK_MODE", "tool")
    assert asyncio.run(grok.GrokTransport()("hi", timeout=30)) == ""


def test_logged_out_pauses_until_fixed(fake_grok, monkeypatch):
    monkeypatch.setenv("FAKE_GROK_MODE", "auth")
    t = grok.GrokTransport()
    assert asyncio.run(t("hi", timeout=30)) == ""
    assert "grok login" in t.paused_reason
    assert asyncio.run(t("again", timeout=30)) == ""
    assert len(_calls(fake_grok)) == 1                          # paused: no second call


def test_usage_limit_pauses_an_hour(fake_grok, monkeypatch):
    monkeypatch.setenv("FAKE_GROK_MODE", "limit")
    t = grok.GrokTransport()
    asyncio.run(t("hi", timeout=30))
    assert "usage limit" in t.paused_reason


def test_daily_cap(fake_grok):
    t = grok.GrokTransport(max_calls_per_day=2)
    for _ in range(3):
        asyncio.run(t("hi", timeout=30))
    assert len(_calls(fake_grok)) == 2
    assert "daily cap" in t.paused_reason


def test_refuses_a_grok_without_isolation_flags(fake_grok, monkeypatch):
    monkeypatch.setenv("FAKE_GROK_MODE", "old")
    with pytest.raises(grok.GrokRuntimeError, match="--disallowed-tools"):
        grok.check_cli()
    t = grok.GrokTransport()
    assert asyncio.run(t("hi", timeout=30)) == ""
    assert _calls(fake_grok) == []                              # nothing was sent


def test_missing_grok(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    grok.clear_cache()
    assert "isn't on PATH" in asyncio.run(grok.GrokTransport().preflight())


def test_brain_uses_grok_when_selected(fake_grok, monkeypatch, tmp_path):
    from sellbird.brain import Brain
    from sellbird.state import StateManager

    grok.use_grok_for_brain()
    grok.use_grok_for_brain()                                   # idempotent
    monkeypatch.setenv("ALF_BRAIN", "grok")

    async def go():
        state = StateManager(str(tmp_path / "s.db"))
        await state.init_db()
        brain = Brain(state)
        assert isinstance(brain.transport, grok.GrokTransport)
        assert await brain.preflight() == ""
        assert await brain.is_within_budget(200, max_percent=80) is True
        return await brain.think("Say something about Mesa", agent="writer", task="t")

    assert asyncio.run(go()).startswith("Echo: Say something about Mesa")


def test_brain_untouched_without_grok(monkeypatch, tmp_path):
    from sellbird.brain import Brain
    from sellbird.state import StateManager

    grok.use_grok_for_brain()
    monkeypatch.setenv("ALF_BRAIN", "claude")
    brain = Brain(StateManager(str(tmp_path / "s.db")))
    assert brain.transport is None


def test_non_grok_model_never_runs(fake_grok):
    t = grok.GrokTransport(model="claude-sonnet-5-5")
    assert asyncio.run(t("hi", timeout=30)) == ""
    assert "prepaid credit" in t.paused_reason
    assert _calls(fake_grok) == []
