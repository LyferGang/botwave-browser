#!/usr/bin/env python3
"""
BotWave Browser — Enterprise FastAPI Server v2.0

REST API for managing browser profiles, controlling browsers remotely,
team management, proxy rotation, cookie warming, cloud sync, and the
Smart Automation Assistant.

Endpoints:
  /profiles/*       — Profile CRUD, bulk create, import/export
  /profiles/{id}/*  — Browser launch, navigate, screenshot, warm, JS eval
  /proxies/*        — Proxy pool management
  /team/*           — Team / role management
  /agent/*          — Automation assistant control
  /ws/agent/{id}    — WebSocket for live agent log streaming
  /stats, /health   — Dashboard data
"""

from fastapi import FastAPI, HTTPException, Depends, Header, WebSocket, WebSocketDisconnect, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional, List, Dict
from pathlib import Path
import asyncio
import base64
import json
import time
import logging

from profile_manager import ProfileManager, Role
from browser import BotWaveBrowser
from proxy_manager import ProxyManager
from fingerprint import validate_fingerprint
from agent import (
    AutomationAgent,
    AgentStatus,
    OllamaClient,
    get_agent,
    register_agent,
    unregister_agent,
    store_task,
    get_task,
    list_tasks,
    subscribe_logs,
    unsubscribe_logs,
    OLLAMA_BASE,
    OLLAMA_MODEL,
)

logger = logging.getLogger("botwave.api")


# ═══════════════════════════════════════════════════════════════════
#  APP INIT
# ═══════════════════════════════════════════════════════════════════

app = FastAPI(
    title="BotWave Browser API",
    description=(
        "Enterprise anti-detect browser management — profiles, fingerprints, "
        "proxies, team, cloud sync, and AI-powered automation assistant"
    ),
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

pm = ProfileManager()
proxy_mgr = ProxyManager()
active_browsers: Dict[str, BotWaveBrowser] = {}


# ═══════════════════════════════════════════════════════════════════
#  AUTH
# ═══════════════════════════════════════════════════════════════════

async def verify_api_key(x_api_key: Optional[str] = Header(None)):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="API key required (X-API-Key header)")
    return x_api_key


# ═══════════════════════════════════════════════════════════════════
#  REQUEST / RESPONSE MODELS
# ═══════════════════════════════════════════════════════════════════

class ProfileCreate(BaseModel):
    name: str
    platform: str = "chrome_windows"
    noise_level: str = "medium"
    region: str = "US"
    proxy: Optional[str] = None
    tags: Optional[List[str]] = None
    notes: str = ""
    group: str = ""

class BulkProfileCreate(BaseModel):
    count: int = Field(ge=1, le=100)
    name_prefix: str = "Profile"
    platform: str = "chrome_windows"
    noise_level: str = "medium"
    region: str = "US"
    tags: Optional[List[str]] = None
    group: str = ""

class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    proxy: Optional[str] = None
    tags: Optional[List[str]] = None
    notes: Optional[str] = None
    group: Optional[str] = None
    status: Optional[str] = None

class NavigateRequest(BaseModel):
    url: str
    wait_until: str = "networkidle"

class CookieRequest(BaseModel):
    cookies: List[Dict]

class LaunchRequest(BaseModel):
    headless: bool = True

class WarmRequest(BaseModel):
    urls: Optional[List[str]] = None
    delay: float = 2.0

class ProxyAdd(BaseModel):
    url: str
    protocol: str = "http"
    country: str = "US"
    label: str = ""
    username: Optional[str] = None
    password: Optional[str] = None

class TeamMemberAdd(BaseModel):
    user_id: str
    role: str = "member"
    name: str = ""

class AgentStartRequest(BaseModel):
    instruction: str
    profile_id: str


# ═══════════════════════════════════════════════════════════════════
#  HEALTH
# ═══════════════════════════════════════════════════════════════════

@app.get("/")
def root():
    return {
        "service": "BotWave Browser API",
        "version": "2.0.0",
        "status": "running",
        "features": ["profiles", "browser", "proxies", "team", "agent"],
        "docs": "/docs",
    }

@app.get("/health")
def health():
    return {"status": "healthy", "active_browsers": len(active_browsers)}


# ═══════════════════════════════════════════════════════════════════
#  PROFILE ENDPOINTS
# ═══════════════════════════════════════════════════════════════════

@app.post("/profiles", dependencies=[Depends(verify_api_key)])
def create_profile(body: ProfileCreate):
    try:
        result = pm.create_profile(
            name=body.name, platform=body.platform, noise_level=body.noise_level,
            region=body.region, proxy=body.proxy, tags=body.tags,
            notes=body.notes, group=body.group,
        )
        return {"success": True, "profile_id": result["profile_id"], "name": result["name"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/profiles/bulk", dependencies=[Depends(verify_api_key)])
def bulk_create_profiles(body: BulkProfileCreate):
    try:
        results = pm.bulk_create_profiles(
            count=body.count, name_prefix=body.name_prefix,
            platform=body.platform, noise_level=body.noise_level,
            region=body.region, tags=body.tags, group=body.group,
        )
        return {
            "success": True,
            "count": len(results),
            "profile_ids": [r["profile_id"] for r in results],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/profiles", dependencies=[Depends(verify_api_key)])
def list_profiles_endpoint(
    tag: Optional[str] = None, group: Optional[str] = None,
    platform: Optional[str] = None, region: Optional[str] = None,
    status: Optional[str] = None,
):
    profiles = pm.list_profiles(tag=tag, group=group, platform=platform, region=region, status=status)
    return {"profiles": profiles, "count": len(profiles)}


@app.get("/profiles/{profile_id}", dependencies=[Depends(verify_api_key)])
def get_profile(profile_id: str):
    profile = pm.load_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"profile": profile}


@app.put("/profiles/{profile_id}", dependencies=[Depends(verify_api_key)])
def update_profile(profile_id: str, body: ProfileUpdate):
    updates = body.dict(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No updates provided")
    result = pm.update_profile(profile_id, updates)
    if not result:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"success": True, "profile": result}


@app.delete("/profiles/{profile_id}", dependencies=[Depends(verify_api_key)])
def delete_profile(profile_id: str):
    if not pm.delete_profile(profile_id):
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"success": True}


@app.get("/profiles/search/{query}", dependencies=[Depends(verify_api_key)])
def search_profiles(query: str):
    results = pm.search_profiles(query)
    return {"results": results, "count": len(results)}


# ── Cookies ──────────────────────────────────────────────────────

@app.get("/profiles/{profile_id}/cookies", dependencies=[Depends(verify_api_key)])
def get_cookies(profile_id: str):
    cookies = pm.load_cookies(profile_id)
    return {"cookies": cookies, "count": len(cookies)}


@app.post("/profiles/{profile_id}/cookies", dependencies=[Depends(verify_api_key)])
def set_cookies(profile_id: str, body: CookieRequest):
    pm.save_cookies(profile_id, body.cookies)
    return {"success": True, "count": len(body.cookies)}


@app.delete("/profiles/{profile_id}/cookies", dependencies=[Depends(verify_api_key)])
def clear_cookies(profile_id: str):
    pm.clear_cookies(profile_id)
    return {"success": True}


# ── Import / Export ──────────────────────────────────────────────

@app.post("/profiles/{profile_id}/export", dependencies=[Depends(verify_api_key)])
def export_profile(profile_id: str):
    data = pm.export_profile(profile_id)
    if not data:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"profile": data}


@app.post("/profiles/import", dependencies=[Depends(verify_api_key)])
def import_profile(export_data: Dict):
    try:
        new_id = pm.import_profile(export_data)
        return {"success": True, "profile_id": new_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/profiles/export/all", dependencies=[Depends(verify_api_key)])
def export_all():
    data = pm.export_all()
    return {"profiles": data, "count": len(data)}


# ── Fingerprint Validation ───────────────────────────────────────

@app.get("/profiles/{profile_id}/validate", dependencies=[Depends(verify_api_key)])
def validate_profile_fingerprint(profile_id: str):
    profile = pm.load_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    warnings = validate_fingerprint(profile["fingerprint"])
    return {
        "valid": len(warnings) == 0,
        "warnings": warnings,
        "fingerprint_id": profile["fingerprint"].get("fingerprint_id"),
    }


# ═══════════════════════════════════════════════════════════════════
#  BROWSER CONTROL
# ═══════════════════════════════════════════════════════════════════

@app.post("/profiles/{profile_id}/launch", dependencies=[Depends(verify_api_key)])
async def launch_browser(profile_id: str, body: LaunchRequest = None):
    if profile_id in active_browsers:
        return {"success": True, "message": "Browser already running", "session_id": profile_id}
    try:
        browser = BotWaveBrowser(profile_id=profile_id, headless=body.headless if body else True)
        await browser.launch()
        active_browsers[profile_id] = browser
        pm.set_profile_status(profile_id, "active")
        return {"success": True, "session_id": profile_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/profiles/{profile_id}/navigate", dependencies=[Depends(verify_api_key)])
async def navigate(profile_id: str, body: NavigateRequest):
    if profile_id not in active_browsers:
        raise HTTPException(status_code=400, detail="Browser not launched")
    try:
        await active_browsers[profile_id].goto(body.url, wait_until=body.wait_until)
        return {"success": True, "url": body.url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/profiles/{profile_id}/screenshot", dependencies=[Depends(verify_api_key)])
async def screenshot(profile_id: str, full_page: bool = False):
    if profile_id not in active_browsers:
        raise HTTPException(status_code=400, detail="Browser not launched")
    try:
        data = await active_browsers[profile_id].screenshot(full_page=full_page)
        return {"success": True, "screenshot": base64.b64encode(data).decode(), "size": len(data)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/profiles/{profile_id}/check", dependencies=[Depends(verify_api_key)])
async def check_browser_fingerprint(profile_id: str):
    if profile_id not in active_browsers:
        raise HTTPException(status_code=400, detail="Browser not launched")
    try:
        result = await active_browsers[profile_id].check_fingerprint()
        return {"success": True, "browser_fingerprint": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/profiles/{profile_id}/warm", dependencies=[Depends(verify_api_key)])
async def warm_session(profile_id: str, body: WarmRequest = None):
    if profile_id not in active_browsers:
        browser = BotWaveBrowser(profile_id=profile_id, headless=True)
        await browser.launch()
        active_browsers[profile_id] = browser

    browser = active_browsers[profile_id]
    try:
        await browser.warm_session(
            urls=body.urls if body else None,
            delay=body.delay if body else 2.0,
        )
        pm.mark_warmed(profile_id)
        return {"success": True, "message": "Session warmed", "cookies_count": len(await browser.get_cookies())}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/profiles/{profile_id}/evaluate", dependencies=[Depends(verify_api_key)])
async def evaluate(profile_id: str, script: str = Query(...)):
    if profile_id not in active_browsers:
        raise HTTPException(status_code=400, detail="Browser not launched")
    try:
        result = await active_browsers[profile_id].evaluate(script)
        return {"success": True, "result": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/profiles/{profile_id}/close", dependencies=[Depends(verify_api_key)])
async def close_browser(profile_id: str):
    if profile_id not in active_browsers:
        return {"success": True, "message": "Browser not running"}
    await active_browsers[profile_id].close()
    del active_browsers[profile_id]
    pm.set_profile_status(profile_id, "ready")
    return {"success": True}


# ═══════════════════════════════════════════════════════════════════
#  WEBSOCKET — Browser Control
# ═══════════════════════════════════════════════════════════════════

@app.websocket("/ws/{profile_id}")
async def websocket_endpoint(websocket: WebSocket, profile_id: str):
    await websocket.accept()
    if profile_id not in active_browsers:
        await websocket.send_json({"error": "Browser not launched"})
        await websocket.close()
        return

    browser = active_browsers[profile_id]
    try:
        while True:
            data = await websocket.receive_json()
            action = data.get("action")

            if action == "navigate":
                await browser.goto(data.get("url", ""))
                await websocket.send_json({"status": "navigated", "url": data.get("url")})
            elif action == "screenshot":
                img = await browser.screenshot()
                await websocket.send_json({"status": "screenshot", "data": base64.b64encode(img).decode()})
            elif action == "evaluate":
                result = await browser.evaluate(data.get("script", ""))
                await websocket.send_json({"status": "evaluated", "result": result})
            elif action == "cookies":
                cookies = await browser.get_cookies()
                await websocket.send_json({"status": "cookies", "data": cookies})
            elif action == "check":
                result = await browser.check_fingerprint()
                await websocket.send_json({"status": "check", "data": result})
            else:
                await websocket.send_json({"error": f"Unknown action: {action}"})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"error": str(e)})
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════
#  AUTOMATION AGENT ENDPOINTS
# ═══════════════════════════════════════════════════════════════════

@app.get("/agent/health")
async def agent_health():
    """Check if the Ollama backend is reachable and the model is available."""
    client = OllamaClient()
    available = await client.check_available()
    return {
        "ollama_available": available,
        "model": OLLAMA_MODEL,
        "base_url": OLLAMA_BASE,
    }


@app.post("/agent/start", dependencies=[Depends(verify_api_key)])
async def agent_start(body: AgentStartRequest):
    """
    Start an automation task on a profile.
    The browser must be launched first (or will be auto-launched headless).
    """
    profile_id = body.profile_id

    # Auto-launch browser if needed
    if profile_id not in active_browsers:
        try:
            browser = BotWaveBrowser(profile_id=profile_id, headless=True)
            await browser.launch()
            active_browsers[profile_id] = browser
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to launch browser: {e}")

    browser = active_browsers[profile_id]

    # Check if agent is already running for this profile
    existing = get_agent(profile_id)
    if existing and existing.status == AgentStatus.RUNNING:
        raise HTTPException(status_code=409, detail="Agent already running for this profile")

    # Create log collector for WebSocket streaming
    log_queue: asyncio.Queue = asyncio.Queue(maxsize=1000)

    def log_callback(entry):
        try:
            log_queue.put_nowait(entry)
        except asyncio.QueueFull:
            pass

    agent = AutomationAgent(
        browser=browser,
        profile_id=profile_id,
        log_callback=log_callback,
    )
    register_agent(profile_id, agent)

    # Run the task in background
    async def _run_task():
        try:
            task = await agent.run(body.instruction)
            store_task(task)
        except Exception as e:
            logger.error(f"Agent task error: {e}")
        finally:
            unregister_agent(profile_id)

    asyncio.create_task(_run_task())

    # Wait briefly to get the task_id
    await asyncio.sleep(0.2)
    task = agent.current_task

    return {
        "success": True,
        "task_id": task.task_id if task else "pending",
        "profile_id": profile_id,
        "instruction": body.instruction,
        "status": "running",
    }


@app.get("/agent/status/{profile_id}", dependencies=[Depends(verify_api_key)])
async def agent_status(profile_id: str):
    """Get the current status of the automation agent for a profile."""
    agent = get_agent(profile_id)
    if not agent or not agent.current_task:
        # Check task history
        tasks = list_tasks(profile_id=profile_id)
        if tasks:
            return {"status": "idle", "last_task": tasks[0]}
        return {"status": "idle", "last_task": None}

    task = agent.current_task
    return {
        "status": task.status.value,
        "task_id": task.task_id,
        "instruction": task.instruction,
        "steps_completed": len(task.steps),
        "current_step": task.steps[-1].to_dict() if task.steps else None,
        "started_at": task.started_at,
        "result": task.result,
        "error": task.error,
    }


@app.post("/agent/stop/{profile_id}", dependencies=[Depends(verify_api_key)])
async def agent_stop(profile_id: str):
    """Stop the running agent for a profile."""
    agent = get_agent(profile_id)
    if not agent:
        return {"success": False, "message": "No agent running for this profile"}
    agent.stop()
    return {"success": True, "message": "Stop signal sent"}


@app.get("/agent/tasks", dependencies=[Depends(verify_api_key)])
async def agent_list_tasks(profile_id: Optional[str] = None):
    """List all agent task history."""
    tasks = list_tasks(profile_id=profile_id)
    return {"tasks": tasks, "count": len(tasks)}


@app.get("/agent/tasks/{task_id}", dependencies=[Depends(verify_api_key)])
async def agent_get_task(task_id: str):
    """Get detailed info about a specific task."""
    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task.to_dict()}


# ═══════════════════════════════════════════════════════════════════
#  WEBSOCKET — Agent Live Logs
# ═══════════════════════════════════════════════════════════════════

@app.websocket("/ws/agent/{profile_id}")
async def ws_agent_logs(websocket: WebSocket, profile_id: str):
    """
    WebSocket endpoint for streaming live agent logs.
    Connect while an agent is running to receive real-time updates.
    """
    await websocket.accept()

    try:
        while True:
            agent = get_agent(profile_id)

            if not agent:
                await websocket.send_json({
                    "type": "status",
                    "status": "idle",
                    "message": "No agent running. Start one via POST /agent/start",
                })
                # Wait and check again
                await asyncio.sleep(1)
                continue

            task = agent.current_task
            if not task:
                await asyncio.sleep(0.5)
                continue

            # Send current status
            await websocket.send_json({
                "type": "status",
                "status": task.status.value,
                "task_id": task.task_id,
                "steps": len(task.steps),
            })

            # Stream steps as they happen
            last_step_count = 0
            while agent.status == AgentStatus.RUNNING:
                current_steps = len(task.steps)
                if current_steps > last_step_count:
                    for step in task.steps[last_step_count:]:
                        await websocket.send_json({
                            "type": "step",
                            "step": {
                                "number": step.step_number,
                                "thought": step.thought,
                                "action": step.action,
                                "args": step.args,
                                "observation": step.observation,
                                "duration_ms": step.duration_ms,
                            },
                        })
                    last_step_count = current_steps
                await asyncio.sleep(0.3)

            # Send final result
            await websocket.send_json({
                "type": "complete",
                "status": task.status.value,
                "result": task.result,
                "error": task.error,
                "total_steps": len(task.steps),
            })
            break

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════
#  PROXY ENDPOINTS
# ═══════════════════════════════════════════════════════════════════

@app.get("/proxies", dependencies=[Depends(verify_api_key)])
def list_proxies(country: Optional[str] = None):
    proxies = proxy_mgr.list_proxies(country=country)
    return {"proxies": proxies, "count": len(proxies)}


@app.post("/proxies", dependencies=[Depends(verify_api_key)])
def add_proxy(body: ProxyAdd):
    entry = proxy_mgr.add_proxy(
        url=body.url, protocol=body.protocol, country=body.country,
        label=body.label, username=body.username, password=body.password,
    )
    return {"success": True, "proxy": entry.to_dict()}


@app.delete("/proxies", dependencies=[Depends(verify_api_key)])
def remove_proxy(url: str):
    if not proxy_mgr.remove_proxy(url):
        raise HTTPException(status_code=404, detail="Proxy not found")
    return {"success": True}


@app.post("/proxies/assign/{profile_id}", dependencies=[Depends(verify_api_key)])
def assign_proxy(profile_id: str, country: Optional[str] = None, strategy: str = "best"):
    proxy_url = proxy_mgr.get_proxy(country=country, strategy=strategy)
    if not proxy_url:
        raise HTTPException(status_code=404, detail="No proxies available")
    result = pm.update_profile(profile_id, {"proxy": proxy_url})
    if not result:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"success": True, "proxy": proxy_url, "profile_id": profile_id}


# ═══════════════════════════════════════════════════════════════════
#  TEAM ENDPOINTS
# ═══════════════════════════════════════════════════════════════════

@app.get("/team", dependencies=[Depends(verify_api_key)])
def get_team():
    return pm.get_team()


@app.post("/team/members", dependencies=[Depends(verify_api_key)])
def add_team_member(body: TeamMemberAdd):
    pm.add_team_member(body.user_id, body.role, body.name)
    return {"success": True}


@app.delete("/team/members/{user_id}", dependencies=[Depends(verify_api_key)])
def remove_team_member(user_id: str):
    pm.remove_team_member(user_id)
    return {"success": True}


# ═══════════════════════════════════════════════════════════════════
#  STATS
# ═══════════════════════════════════════════════════════════════════

@app.get("/stats")
def stats():
    s = pm.stats()
    s["active_browsers"] = len(active_browsers)
    s["total_proxies"] = len(proxy_mgr.list_proxies())
    s["agent_tasks"] = len(list_tasks())
    return s


# ═══════════════════════════════════════════════════════════════════
#  RUN
# ═══════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
