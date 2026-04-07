#!/usr/bin/env python3
"""
BotWave — Smart Automation Assistant (agent.py)

A ReAct-style automation agent powered by a local Ollama LLM (heretic:8b).
It automates ONLY legitimate browser tasks:
  - Account warming (visiting sites to build cookie footprints)
  - Navigating to URLs and interacting with pages
  - Taking screenshots for monitoring / QA
  - Filling forms with provided data
  - Collecting publicly available data (titles, text, metadata)
  - Generating simple marketing / session reports
  - Monitoring active browser sessions

The agent runs a Thought → Action → Observation loop, never calls
external services, and stays strictly within the BotWave browser sandbox.
"""

import asyncio
import json
import time
import logging
import uuid
import traceback
from enum import Enum
from typing import Dict, List, Optional, Callable, Any
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

try:
    import httpx
except ImportError:
    httpx = None  # fallback: use urllib

logger = logging.getLogger("botwave.agent")


# ═══════════════════════════════════════════════════════════════════
#  CONSTANTS
# ═══════════════════════════════════════════════════════════════════

OLLAMA_BASE = "http://localhost:11434"
OLLAMA_MODEL = "heretic:8b"

SYSTEM_PROMPT = """You are BotWave Assistant — a local AI automation helper for the BotWave
enterprise anti-detect browser. Your job is to help users automate LEGITIMATE
browser tasks across their managed profiles.

## What you CAN do
- Navigate to websites and interact with public pages
- Warm accounts by visiting popular sites to build realistic cookie footprints
- Take screenshots of pages for monitoring or documentation
- Fill forms with data the user provides (name, email, etc.)
- Extract publicly visible text, titles, links, and metadata from pages
- Generate session reports (pages visited, cookies collected, timing)
- Monitor browser sessions (check status, uptime, fingerprint health)

## What you MUST NOT do
- Access private / authenticated areas without explicit user credentials
- Perform any action that violates a website's Terms of Service
- Scrape data behind paywalls or login walls
- Automate credential stuffing, spam, or any malicious activity
- Make requests to external APIs or services outside BotWave

## How you work
You follow a Thought → Action → Observation loop:
1. THOUGHT: Reason about what to do next
2. ACTION: Choose exactly one action from the available tools
3. OBSERVATION: Read the result and decide the next step

When the task is complete, use the "finish" action with a summary.

## Available Actions (use EXACTLY these names)
- navigate(url): Go to a URL in the active browser
- screenshot(): Take a screenshot of the current page
- get_page_info(): Get current URL, title, and page text snippet
- fill_field(selector, value): Fill a form field by CSS selector
- click(selector): Click an element by CSS selector
- scroll(direction): Scroll "up" or "down"
- wait(seconds): Wait for a number of seconds (max 30)
- warm_session(urls): Visit a list of URLs to build cookies (comma-separated)
- get_cookies(): List all cookies in the current session
- get_session_info(): Get browser session details (uptime, fingerprint summary)
- evaluate_js(script): Run a JavaScript snippet and return the result
- finish(summary): Complete the task with a summary report

## Response Format
Always respond with valid JSON:
{"thought": "...", "action": "action_name", "args": {"key": "value"}}

When finished:
{"thought": "Task complete.", "action": "finish", "args": {"summary": "..."}}
"""

MAX_STEPS = 25  # Safety limit on ReAct loop iterations
STEP_TIMEOUT = 60  # Max seconds per step


# ═══════════════════════════════════════════════════════════════════
#  DATA CLASSES
# ═══════════════════════════════════════════════════════════════════

class AgentStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class AgentStep:
    """A single step in the ReAct loop."""
    step_number: int
    thought: str
    action: str
    args: Dict[str, Any]
    observation: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    duration_ms: int = 0


@dataclass
class AgentTask:
    """Represents a running automation task."""
    task_id: str
    profile_id: str
    instruction: str
    status: AgentStatus = AgentStatus.IDLE
    steps: List[AgentStep] = field(default_factory=list)
    result: str = ""
    error: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["steps"] = [asdict(s) for s in self.steps]
        return d


# ═══════════════════════════════════════════════════════════════════
#  OLLAMA CLIENT
# ═══════════════════════════════════════════════════════════════════

class OllamaClient:
    """Minimal async client for the local Ollama API."""

    def __init__(self, base_url: str = OLLAMA_BASE, model: str = OLLAMA_MODEL):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._available = None

    async def check_available(self) -> bool:
        """Check if Ollama is running and the model is available."""
        if self._available is not None:
            return self._available
        try:
            if httpx:
                async with httpx.AsyncClient(timeout=5) as client:
                    r = await client.get(f"{self.base_url}/api/tags")
                    if r.status_code == 200:
                        data = r.json()
                        models = [m.get("name", "") for m in data.get("models", [])]
                        self._available = any(self.model.split(":")[0] in m for m in models)
                    else:
                        self._available = False
            else:
                # Fallback: assume available if we can connect
                import urllib.request
                urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=5)
                self._available = True
        except Exception:
            self._available = False
        return self._available

    async def chat(self, messages: List[Dict[str, str]], temperature: float = 0.3) -> str:
        """Send a chat completion request to Ollama."""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": 512,
            },
        }

        try:
            if httpx:
                async with httpx.AsyncClient(timeout=STEP_TIMEOUT) as client:
                    r = await client.post(
                        f"{self.base_url}/api/chat",
                        json=payload,
                    )
                    r.raise_for_status()
                    data = r.json()
                    return data.get("message", {}).get("content", "")
            else:
                import urllib.request
                req = urllib.request.Request(
                    f"{self.base_url}/api/chat",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=STEP_TIMEOUT) as resp:
                    data = json.loads(resp.read())
                    return data.get("message", {}).get("content", "")
        except Exception as e:
            logger.error(f"Ollama chat error: {e}")
            raise RuntimeError(f"Ollama request failed: {e}")


# ═══════════════════════════════════════════════════════════════════
#  AUTOMATION AGENT
# ═══════════════════════════════════════════════════════════════════

class AutomationAgent:
    """
    ReAct-style automation agent for BotWave browser control.

    Usage:
        agent = AutomationAgent(browser=browser_instance, profile_id="abc123")
        task = await agent.run("Warm this profile by visiting 5 popular sites and take a screenshot")
    """

    def __init__(
        self,
        browser=None,
        profile_id: str = "",
        ollama_base: str = OLLAMA_BASE,
        ollama_model: str = OLLAMA_MODEL,
        log_callback: Optional[Callable] = None,
    ):
        self.browser = browser
        self.profile_id = profile_id
        self.llm = OllamaClient(base_url=ollama_base, model=ollama_model)
        self.log_callback = log_callback

        # Task state
        self._current_task: Optional[AgentTask] = None
        self._stop_requested = False
        self._task_lock = asyncio.Lock()

    # ── Properties ───────────────────────────────────────────────

    @property
    def current_task(self) -> Optional[AgentTask]:
        return self._current_task

    @property
    def status(self) -> AgentStatus:
        if self._current_task:
            return self._current_task.status
        return AgentStatus.IDLE

    # ── Logging ──────────────────────────────────────────────────

    def _log(self, message: str, level: str = "info"):
        """Emit a log message via callback (for WebSocket streaming)."""
        entry = {
            "timestamp": datetime.now().isoformat(),
            "level": level,
            "message": message,
            "task_id": self._current_task.task_id if self._current_task else None,
        }
        logger.log(getattr(logging, level.upper(), logging.INFO), message)
        if self.log_callback:
            try:
                self.log_callback(entry)
            except Exception:
                pass

    # ── Action Handlers ──────────────────────────────────────────

    async def _action_navigate(self, args: Dict) -> str:
        url = args.get("url", "")
        if not url:
            return "Error: No URL provided"
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            await self.browser.goto(url, wait_until="domcontentloaded")
            title = await self.browser.title()
            return f"Navigated to {url} — Page title: '{title}'"
        except Exception as e:
            return f"Navigation error: {str(e)}"

    async def _action_screenshot(self, args: Dict) -> str:
        try:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = Path(__file__).parent.parent / "logs" / f"screenshot_{self.profile_id}_{ts}.png"
            path.parent.mkdir(exist_ok=True)
            data = await self.browser.screenshot(path=str(path))
            return f"Screenshot saved ({len(data)} bytes) at {path.name}"
        except Exception as e:
            return f"Screenshot error: {str(e)}"

    async def _action_get_page_info(self, args: Dict) -> str:
        try:
            url = await self.browser.current_url()
            title = await self.browser.title()
            snippet = await self.browser.evaluate(
                "document.body ? document.body.innerText.slice(0, 500) : ''"
            )
            return json.dumps({
                "url": url,
                "title": title,
                "text_snippet": snippet[:500] if snippet else "",
            })
        except Exception as e:
            return f"Page info error: {str(e)}"

    async def _action_fill_field(self, args: Dict) -> str:
        selector = args.get("selector", "")
        value = args.get("value", "")
        if not selector:
            return "Error: No selector provided"
        try:
            await self.browser.page.fill(selector, value)
            return f"Filled '{selector}' with value (length={len(value)})"
        except Exception as e:
            return f"Fill error: {str(e)}"

    async def _action_click(self, args: Dict) -> str:
        selector = args.get("selector", "")
        if not selector:
            return "Error: No selector provided"
        try:
            await self.browser.page.click(selector, timeout=10000)
            return f"Clicked element: {selector}"
        except Exception as e:
            return f"Click error: {str(e)}"

    async def _action_scroll(self, args: Dict) -> str:
        direction = args.get("direction", "down").lower()
        try:
            if direction == "up":
                await self.browser.evaluate("window.scrollBy(0, -window.innerHeight * 0.8)")
            else:
                await self.browser.evaluate("window.scrollBy(0, window.innerHeight * 0.8)")
            return f"Scrolled {direction}"
        except Exception as e:
            return f"Scroll error: {str(e)}"

    async def _action_wait(self, args: Dict) -> str:
        seconds = min(float(args.get("seconds", 2)), 30)
        await asyncio.sleep(seconds)
        return f"Waited {seconds}s"

    async def _action_warm_session(self, args: Dict) -> str:
        urls_raw = args.get("urls", "")
        if isinstance(urls_raw, str):
            urls = [u.strip() for u in urls_raw.split(",") if u.strip()]
        elif isinstance(urls_raw, list):
            urls = urls_raw
        else:
            urls = []
        try:
            await self.browser.warm_session(urls=urls if urls else None, delay=2.0)
            cookies = await self.browser.get_cookies()
            return f"Session warmed — visited sites, collected {len(cookies)} cookies"
        except Exception as e:
            return f"Warm session error: {str(e)}"

    async def _action_get_cookies(self, args: Dict) -> str:
        try:
            cookies = await self.browser.get_cookies()
            summary = [
                {"domain": c.get("domain", ""), "name": c.get("name", ""), "secure": c.get("secure", False)}
                for c in cookies[:20]
            ]
            return json.dumps({"count": len(cookies), "sample": summary})
        except Exception as e:
            return f"Cookie error: {str(e)}"

    async def _action_get_session_info(self, args: Dict) -> str:
        try:
            duration = self.browser.session_duration()
            fp = self.browser.fingerprint or {}
            return json.dumps({
                "profile_id": self.profile_id,
                "uptime_seconds": round(duration, 1),
                "user_agent": fp.get("user_agent", "")[:80],
                "platform": fp.get("platform", "unknown"),
                "region": fp.get("region", "US"),
                "is_mobile": fp.get("is_mobile", False),
                "timezone": fp.get("timezone", ""),
                "screen": f"{fp.get('screen_width', '?')}x{fp.get('screen_height', '?')}",
            })
        except Exception as e:
            return f"Session info error: {str(e)}"

    async def _action_evaluate_js(self, args: Dict) -> str:
        script = args.get("script", "")
        if not script:
            return "Error: No script provided"
        # Safety: reject dangerous patterns
        blocked = ["fetch(", "XMLHttpRequest", "import(", "eval(", "Function("]
        for pattern in blocked:
            if pattern in script:
                return f"Blocked: script contains disallowed pattern '{pattern}'"
        try:
            result = await self.browser.evaluate(script)
            if isinstance(result, (dict, list)):
                return json.dumps(result)[:2000]
            return str(result)[:2000]
        except Exception as e:
            return f"JS eval error: {str(e)}"

    # ── Action Dispatch ──────────────────────────────────────────

    ACTIONS = {
        "navigate": "_action_navigate",
        "screenshot": "_action_screenshot",
        "get_page_info": "_action_get_page_info",
        "fill_field": "_action_fill_field",
        "click": "_action_click",
        "scroll": "_action_scroll",
        "wait": "_action_wait",
        "warm_session": "_action_warm_session",
        "get_cookies": "_action_get_cookies",
        "get_session_info": "_action_get_session_info",
        "evaluate_js": "_action_evaluate_js",
    }

    async def _execute_action(self, action: str, args: Dict) -> str:
        handler_name = self.ACTIONS.get(action)
        if not handler_name:
            return f"Unknown action: {action}. Available: {', '.join(self.ACTIONS.keys())}, finish"
        handler = getattr(self, handler_name)
        return await handler(args)

    # ── ReAct Loop ───────────────────────────────────────────────

    def _parse_llm_response(self, text: str) -> Dict:
        """Extract JSON from the LLM response (handles markdown fences)."""
        text = text.strip()
        # Strip markdown code fences
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines).strip()

        # Try direct JSON parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Try to find JSON object in text
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                pass

        # Fallback: treat entire response as a thought, ask to finish
        return {
            "thought": text[:200],
            "action": "finish",
            "args": {"summary": "Agent could not parse action — ending task."},
        }

    async def run(self, instruction: str) -> AgentTask:
        """
        Execute an automation task using the ReAct loop.

        Args:
            instruction: Natural language task description

        Returns:
            AgentTask with full execution history
        """
        async with self._task_lock:
            task = AgentTask(
                task_id=uuid.uuid4().hex[:16],
                profile_id=self.profile_id,
                instruction=instruction,
                status=AgentStatus.RUNNING,
                started_at=datetime.now().isoformat(),
            )
            self._current_task = task
            self._stop_requested = False

        self._log(f"▶ Starting task: {instruction[:100]}")

        # Check Ollama availability
        if not await self.llm.check_available():
            task.status = AgentStatus.FAILED
            task.error = (
                f"Ollama not available at {self.llm.base_url} or model "
                f"'{self.llm.model}' not found. "
                "Install Ollama and run: ollama pull heretic:8b"
            )
            task.completed_at = datetime.now().isoformat()
            self._log(f"✗ {task.error}", "error")
            return task

        # Build conversation
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {instruction}"},
        ]

        for step_num in range(1, MAX_STEPS + 1):
            if self._stop_requested:
                task.status = AgentStatus.STOPPED
                task.result = "Task stopped by user."
                self._log("⏹ Task stopped by user")
                break

            self._log(f"Step {step_num}/{MAX_STEPS}")

            try:
                t0 = time.monotonic()
                response_text = await self.llm.chat(messages, temperature=0.3)
                elapsed_ms = int((time.monotonic() - t0) * 1000)
            except Exception as e:
                task.status = AgentStatus.FAILED
                task.error = f"LLM error at step {step_num}: {str(e)}"
                self._log(f"✗ LLM error: {e}", "error")
                break

            # Parse the response
            parsed = self._parse_llm_response(response_text)
            thought = parsed.get("thought", "")
            action = parsed.get("action", "finish")
            args = parsed.get("args", {})

            self._log(f"  💭 {thought[:120]}")
            self._log(f"  🎯 Action: {action}({json.dumps(args)[:100]})")

            # Handle finish
            if action == "finish":
                summary = args.get("summary", thought)
                step = AgentStep(
                    step_number=step_num,
                    thought=thought,
                    action="finish",
                    args=args,
                    observation=summary,
                    duration_ms=elapsed_ms,
                )
                task.steps.append(step)
                task.status = AgentStatus.COMPLETED
                task.result = summary
                task.completed_at = datetime.now().isoformat()
                self._log(f"✅ Task completed: {summary[:150]}")
                break

            # Execute the action
            try:
                observation = await asyncio.wait_for(
                    self._execute_action(action, args),
                    timeout=STEP_TIMEOUT,
                )
            except asyncio.TimeoutError:
                observation = f"Action '{action}' timed out after {STEP_TIMEOUT}s"
            except Exception as e:
                observation = f"Action error: {str(e)}"

            self._log(f"  👁 Observation: {observation[:150]}")

            step = AgentStep(
                step_number=step_num,
                thought=thought,
                action=action,
                args=args,
                observation=observation,
                duration_ms=elapsed_ms,
            )
            task.steps.append(step)

            # Feed observation back to LLM
            messages.append({"role": "assistant", "content": response_text})
            messages.append({
                "role": "user",
                "content": f"Observation: {observation}\n\nContinue with the next step (or finish if done).",
            })
        else:
            # Reached max steps
            task.status = AgentStatus.COMPLETED
            task.result = f"Reached maximum steps ({MAX_STEPS}). Partial results in step history."
            self._log(f"⚠ Max steps reached ({MAX_STEPS})", "warning")

        task.completed_at = task.completed_at or datetime.now().isoformat()
        return task

    # ── Control ──────────────────────────────────────────────────

    def stop(self):
        """Request the agent to stop after the current step."""
        self._stop_requested = True
        self._log("⏹ Stop requested")

    def reset(self):
        """Reset agent state."""
        self._current_task = None
        self._stop_requested = False


# ═══════════════════════════════════════════════════════════════════
#  MODULE-LEVEL AGENT REGISTRY (used by api.py)
# ═══════════════════════════════════════════════════════════════════

_active_agents: Dict[str, AutomationAgent] = {}
_task_history: Dict[str, AgentTask] = {}
_log_subscribers: Dict[str, List[Callable]] = {}


def get_agent(profile_id: str) -> Optional[AutomationAgent]:
    """Get an active agent for a profile."""
    return _active_agents.get(profile_id)


def register_agent(profile_id: str, agent: AutomationAgent):
    """Register an agent for a profile."""
    _active_agents[profile_id] = agent


def unregister_agent(profile_id: str):
    """Remove an agent for a profile."""
    _active_agents.pop(profile_id, None)


def store_task(task: AgentTask):
    """Store a completed task in history."""
    _task_history[task.task_id] = task


def get_task(task_id: str) -> Optional[AgentTask]:
    """Retrieve a task from history."""
    return _task_history.get(task_id)


def list_tasks(profile_id: str = None) -> List[Dict]:
    """List all tasks, optionally filtered by profile."""
    tasks = list(_task_history.values())
    if profile_id:
        tasks = [t for t in tasks if t.profile_id == profile_id]
    return [t.to_dict() for t in sorted(tasks, key=lambda t: t.created_at, reverse=True)]


def subscribe_logs(task_id: str, callback: Callable):
    """Subscribe to live log updates for a task."""
    if task_id not in _log_subscribers:
        _log_subscribers[task_id] = []
    _log_subscribers[task_id].append(callback)


def unsubscribe_logs(task_id: str, callback: Callable):
    """Unsubscribe from log updates."""
    if task_id in _log_subscribers:
        _log_subscribers[task_id] = [c for c in _log_subscribers[task_id] if c is not callback]


# ═══════════════════════════════════════════════════════════════════
#  CLI TEST
# ═══════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    async def test():
        print("=== BotWave Smart Automation Assistant ===\n")

        client = OllamaClient()
        available = await client.check_available()
        print(f"Ollama available: {available}")
        print(f"Model: {OLLAMA_MODEL}")

        if available:
            print("\nSending test prompt...")
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Task: Take a screenshot of the current page."},
            ]
            try:
                response = await client.chat(messages)
                print(f"Response: {response[:200]}")
            except Exception as e:
                print(f"Error: {e}")
        else:
            print(f"\nOllama not running at {OLLAMA_BASE}")
            print("Install: curl -fsSL https://ollama.com/install.sh | sh")
            print(f"Pull model: ollama pull {OLLAMA_MODEL}")

        print("\n✅ Agent module ready!")

    asyncio.run(test())
