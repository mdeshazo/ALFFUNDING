"""Grok Build as Sellbird's brain, on a SuperGrok or X Premium+ subscription.

Sellbird thinks through Claude Code or Codex. Its Brain also takes a
``transport``: any async callable that turns a prompt into text. This module
is that transport for xAI's Grok Build CLI, so nothing in Sellbird is forked.
Turn it on with ``ALF_BRAIN=grok`` in .env.

Each call is kept as close as Grok Build allows to Sellbird's own rules for
Claude: prompts carry untrusted text (scraped pages, prospect replies) and the
output becomes email, so the model gets no way to act.

- headless, one call, ``--max-turns 1``, JSON output;
- no tools: every documented built-in tool in ``--disallowed-tools``, and
  deny rules for shell, files, web and MCP;
- no subagents, no web search, no plan mode, no cross-session memory, no
  update checks;
- a fresh empty working directory, the prompt in a private file inside it,
  never in argv;
- API keys stripped from the child's environment, so it runs on the
  subscription login (``grok login``) and never bills per token, unless
  ALF_GROK_USE_API_KEY=1 says otherwise;
- a reply from a run that took more than one turn (a tool ran) is thrown
  away.

Before any prompt is sent, ``grok --help`` must list every required flag, or
the call is refused. That proves the flags exist, not what Grok does with
them: run ``sellbird alf-grok --test`` once after installing or updating Grok.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

logger = logging.getLogger("sellbird_alf.grok")

REQUIRED_FLAGS = (
    "--prompt-file",
    "--output-format",
    "--disallowed-tools",
    "--deny",
    "--max-turns",
    "--no-subagents",
    "--disable-web-search",
)
# Used when this Grok lists them; never required.
OPTIONAL_FLAGS = ("--no-plan", "--no-auto-update", "--verbatim")

# Every built-in tool the Grok Build docs name, plus subagents.
DISALLOWED_TOOLS = (
    "run_terminal_cmd,read_file,grep,list_dir,search_replace,"
    "web_search,web_fetch,Agent"
)
DENY_RULES = ("Bash(*)", "Read(*)", "Edit(*)", "Write(*)", "Grep(*)",
              "WebFetch(*)", "MCPTool(*)")

# Never handed to the child unless ALF_GROK_USE_API_KEY=1: either one turns a
# subscription run into a per-token API bill.
API_KEY_VARS = ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY")

HELP_TIMEOUT_SECONDS = 30
USAGE_PAUSE_SECONDS = 3600
DEFAULT_MAX_CALLS = 300

_AUTH = re.compile(r"not logged in|grok login|unauthori[sz]ed|authenticat|subscription|forbidden|401|403", re.I)
_LIMIT = re.compile(r"rate.?limit|usage limit|quota|too many requests|429|exhausted", re.I)

_capable: dict[tuple, bool] = {}
_capable_lock = threading.Lock()


class GrokRuntimeError(Exception):
    """Grok Build can't be used safely until the operator acts."""


def find_grok(env: dict | None = None) -> str | None:
    path = (env if env is not None else os.environ).get("PATH")
    return shutil.which("grok", path=path)


def _fingerprint(exe: str) -> tuple:
    real = os.path.realpath(exe)
    try:
        st = os.stat(real)
        return (real, st.st_mtime_ns, st.st_size)
    except OSError:
        return (real, None, None)


def _has_flag(help_text: str, flag: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_text) is not None


def child_env(cwd: str, base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    if str(env.get("ALF_GROK_USE_API_KEY", "")).strip() != "1":
        for key in API_KEY_VARS:
            env.pop(key, None)
    env["PWD"] = cwd
    env["GROK_MEMORY"] = "0"
    env["GROK_DISABLE_AUTOUPDATER"] = "1"
    env.pop("OLDPWD", None)
    return env


def _help_text(exe: str) -> str:
    with tempfile.TemporaryDirectory(prefix="sellbird-grok-", ignore_cleanup_errors=True) as cwd:
        out = subprocess.run(
            [exe, "--help"], cwd=cwd, env=child_env(cwd), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=HELP_TIMEOUT_SECONDS,
        )
    out.check_returncode()
    return (out.stdout or "") + (out.stderr or "")


def check_cli(env: dict | None = None) -> tuple[str, tuple[str, ...]]:
    """(path to grok, optional flags it supports), or GrokRuntimeError."""
    exe = find_grok(env)
    if not exe:
        raise GrokRuntimeError(
            "Grok Build isn't on PATH. Install it (curl -fsSL https://x.ai/cli/install.sh | bash), "
            "run 'grok login' with your SuperGrok or X Premium+ account, then restart Sellbird.")
    key = _fingerprint(exe)
    with _capable_lock:
        if key in _capable:
            return exe, _capable[key]
    try:
        help_text = _help_text(exe)
    except (OSError, subprocess.SubprocessError) as e:
        raise GrokRuntimeError(
            f"Could not run '{exe} --help' ({type(e).__name__}). No prompt was sent.") from e
    missing = [f for f in REQUIRED_FLAGS if not _has_flag(help_text, f)]
    if missing:
        raise GrokRuntimeError(
            f"This 'grok' ({exe}) lacks {', '.join(missing)}. It may be an old Grok Build, or a "
            "different tool named grok. Sellbird needs those flags to run Grok with no tools. "
            "Run 'grok update' and check 'which grok'. No prompt was sent.")
    optional = tuple(f for f in OPTIONAL_FLAGS if _has_flag(help_text, f))
    with _capable_lock:
        _capable[key] = optional
    return exe, optional


def clear_cache() -> None:
    with _capable_lock:
        _capable.clear()


def build_command(exe: str, prompt_file: str, model: str = "",
                  optional: tuple[str, ...] = ()) -> list[str]:
    cmd = [
        exe,
        "--prompt-file", prompt_file,
        "--output-format", "json",
        "--max-turns", "1",
        # A denylist rather than an empty --tools allowlist: the docs don't say
        # what an empty allowlist means, and the denylist wins over it anyway.
        "--disallowed-tools", DISALLOWED_TOOLS,
        "--no-subagents",
        "--disable-web-search",
    ]
    for rule in DENY_RULES:
        cmd += ["--deny", rule]
    cmd += [f for f in ("--no-plan", "--no-auto-update", "--verbatim") if f in optional]
    if model:
        cmd += ["--model", model]
    return cmd


def parse_output(raw: str) -> dict:
    """The JSON result object (the last JSON line, if there are several)."""
    raw = (raw or "").strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    for line in reversed(raw.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise ValueError("Grok returned no JSON result")


class GrokTransport:
    """``async transport(prompt, *, agent, task, timeout, expect_json) -> str``
    for sellbird.brain.Brain. Returns "" on any failure; never raises."""

    def __init__(self, model: str = "", max_calls_per_day: int = DEFAULT_MAX_CALLS,
                 env: dict | None = None):
        self.model = model.strip()
        self.max_calls_per_day = max_calls_per_day
        self.env = env
        self.unavailable = ""
        self.paused_until = 0.0
        self.calls_today = 0
        self.cost_today = 0.0
        self._day = date.today()

    # Brain reads this to skip calls, the way it does for a usage limit.
    @property
    def paused_reason(self) -> str:
        if self.model and not self.model.lower().startswith("grok"):
            # On X Subscription plans only Grok models draw from the plan's
            # pool; Claude, Gemini and other models bill prepaid credit.
            return (f"ALF_GROK_MODEL={self.model} isn't a Grok model, and other models bill "
                    "prepaid credit instead of your plan. Use a grok model or leave it blank.")
        if self.unavailable:
            return self.unavailable
        if time.monotonic() < self.paused_until:
            return "Grok usage limit reached; calls resume within the hour."
        self._roll_day()
        if self.calls_today >= self.max_calls_per_day:
            return f"Grok daily cap of {self.max_calls_per_day} calls reached (ALF_GROK_MAX_CALLS)."
        return ""

    def _roll_day(self) -> None:
        if date.today() != self._day:
            self._day = date.today()
            self.calls_today = 0
            self.cost_today = 0.0

    # Brain's budget gate asks its quota client for utilization windows.
    # Grok has no readable meter, so it falls back to the daily call cap above.
    async def get_utilization(self):
        return None

    async def preflight(self) -> str:
        try:
            await asyncio.to_thread(check_cli, self.env)
        except GrokRuntimeError as e:
            self.unavailable = str(e)
            return self.unavailable
        if self.unavailable:
            logger.info("Grok Build is available again; resuming.")
        self.unavailable = ""
        return self.paused_reason

    async def __call__(self, prompt: str, *, agent: str = "", task: str = "",
                       timeout: float = 300, expect_json: bool = False) -> str:
        result = await self.run(prompt, timeout=timeout)
        return result.get("text", "") if result.get("ok") else ""

    async def run(self, prompt: str, timeout: float = 300) -> dict:
        """One isolated call. {"ok": bool, "text", "error", "num_turns", "cost"}."""
        if self.paused_reason:
            return {"ok": False, "error": self.paused_reason}
        try:
            exe, optional = await asyncio.to_thread(check_cli, self.env)
        except GrokRuntimeError as e:
            self.unavailable = str(e)
            logger.error("Grok call not sent: %s", e)
            return {"ok": False, "error": str(e)}

        self._roll_day()
        self.calls_today += 1
        budget = max(5.0, float(timeout) - 5.0)
        with tempfile.TemporaryDirectory(prefix="sellbird-grok-", ignore_cleanup_errors=True) as cwd:
            prompt_file = Path(cwd) / "prompt.txt"
            fd = os.open(prompt_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(prompt)
            cmd = build_command(exe, str(prompt_file), self.model, optional)
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=cwd, env=child_env(cwd, self.env),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=budget)
            except asyncio.TimeoutError:
                await _reap(proc)
                logger.error("Grok timed out after %.0fs; process killed.", budget)
                return {"ok": False, "error": f"Grok timed out after {budget:.0f}s"}
            except BaseException:
                # Shutting down: stop the child before its folder is removed.
                await _reap(proc)
                raise

        out = stdout.decode("utf-8", errors="replace")
        err = stderr.decode("utf-8", errors="replace")
        try:
            data = parse_output(out)
        except ValueError:
            data = {}
        if proc.returncode != 0 or data.get("type") == "error":
            message = str(data.get("message") or err or out).strip()[:300] or f"exit {proc.returncode}"
            if _LIMIT.search(message):
                self.paused_until = time.monotonic() + USAGE_PAUSE_SECONDS
                logger.warning("Grok usage limit: pausing Grok calls for an hour (%s)", message)
            elif _AUTH.search(message):
                self.unavailable = ("Grok Build isn't signed in to a subscription. Run 'grok login' "
                                    f"and restart Sellbird. ({message})")
                logger.error(self.unavailable)
            else:
                logger.error("Grok call failed: %s", message)
            return {"ok": False, "error": message}

        turns = data.get("num_turns")
        cost = data.get("total_cost_usd")
        if isinstance(cost, (int, float)):
            self.cost_today += float(cost)
        if isinstance(turns, int) and turns > 1:
            logger.error("Grok took %d turns, so a tool may have run; reply thrown away.", turns)
            return {"ok": False, "error": f"Grok took {turns} turns", "num_turns": turns, "cost": cost}
        text = str(data.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Grok returned an empty reply", "num_turns": turns, "cost": cost}
        return {"ok": True, "text": text, "num_turns": turns, "cost": cost}


async def _reap(proc) -> None:
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=10)
    except Exception:
        pass


_PATCHED = "_sellbird_alf_grok"


def use_grok_for_brain() -> None:
    """When ALF_BRAIN=grok, every Brain Sellbird makes thinks through Grok.

    Wraps Brain.__init__ to hand it a GrokTransport (Sellbird's public seam
    for another engine) and swaps its preflight and quota meter for Grok's.
    A Brain given its own transport is left alone.
    """
    from sellbird import brain as brain_module

    Brain = brain_module.Brain
    if getattr(Brain.__init__, _PATCHED, False):
        return
    original = Brain.__init__

    def __init__(self, state, brain_config=None, transport=None):
        original(self, state, brain_config, transport)
        if transport is not None or not grok_selected():
            return
        grok = GrokTransport(model=os.environ.get("ALF_GROK_MODEL", "").strip(),
                             max_calls_per_day=_max_calls())
        self.transport = grok
        self.quota = grok
        self.preflight = grok.preflight
        logger.info("Thinking with Grok Build%s (ALF_BRAIN=grok).",
                    f" ({grok.model})" if grok.model else "")

    setattr(__init__, _PATCHED, True)
    __init__.__wrapped__ = original
    Brain.__init__ = __init__


def _load_env_file() -> None:
    try:
        from dotenv import load_dotenv
        from sellbird.paths import PROJECT_ROOT
        load_dotenv(PROJECT_ROOT / ".env", override=False)
    except Exception:
        pass


def grok_selected() -> bool:
    _load_env_file()
    return os.environ.get("ALF_BRAIN", "").strip().lower() == "grok"


def _max_calls() -> int:
    try:
        return max(1, int(os.environ.get("ALF_GROK_MAX_CALLS", "") or DEFAULT_MAX_CALLS))
    except ValueError:
        return DEFAULT_MAX_CALLS
