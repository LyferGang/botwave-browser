#!/usr/bin/env python3
"""
CHUY ↔ BotWave Bridge

Lets CHUY's bug bounty swarm use BotWave's fingerprinted browser profiles
for undetectable automated security testing.

Usage:
    from chuy_bridge import ChuyBotWaveBridge

    bridge = ChuyBotWaveBridge(base_url="http://localhost:8000", api_key="your-key")

    # Create a unique profile for a target
    profile_id = await bridge.create_profile_for_target("example.com")

    # Launch and navigate
    await bridge.launch_and_navigate(profile_id, "https://example.com")

    # Capture evidence
    screenshot, cookies = await bridge.capture_evidence(profile_id)

    # Cleanup when done
    await bridge.close_and_cleanup(profile_id)
"""

import httpx
import base64
import json
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime


class ChuyBotWaveBridge:
    """
    Bridge between CHUY swarm agents and BotWave browser API.

    Provides:
    - Unique fingerprinted profiles per target
    - Browser lifecycle management
    - Evidence collection (screenshots, cookies, headers)
    - Session warming for realistic footprints
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str = "default-key",  # Should be configured
        timeout: float = 60.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._client = None

        # Evidence storage
        self.evidence_dir = Path(__file__).parent.parent / "logs" / "evidence"
        self.evidence_dir.mkdir(parents=True, exist_ok=True)

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client with auth headers."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                headers={"X-API-Key": self.api_key}
            )
        return self._client

    async def close(self):
        """Close HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    # ═══════════════════════════════════════════════════════════════════
    # PROFILE MANAGEMENT
    # ═══════════════════════════════════════════════════════════════════

    async def create_profile_for_target(
        self,
        target: str,
        region: Optional[str] = None,
        proxy: Optional[str] = None,
    ) -> str:
        """
        Create a unique fingerprinted profile for a specific target.

        Args:
            target: Target domain (e.g., "example.com")
            region: Optional geographic region for fingerprint
            proxy: Optional proxy URL

        Returns:
            profile_id for use in other methods
        """
        client = await self._get_client()

        # Generate profile name from target
        profile_name = f"CHUY-{target.replace('.', '-')}"

        # Determine region from target or default
        if not region:
            region = "US"  # Default, could be smarter based on target TLD

        payload = {
            "name": profile_name,
            "platform": "chrome_windows",
            "noise_level": "medium",
            "region": region,
            "tags": ["chuy", "bugbounty", target],
            "group": "security-testing",
        }

        if proxy:
            payload["proxy"] = proxy

        response = await client.post(f"{self.base_url}/profiles", json=payload)
        response.raise_for_status()

        result = response.json()
        profile_id = result.get("profile_id")

        if not profile_id:
            raise RuntimeError(f"Failed to create profile: {result}")

        return profile_id

    async def delete_profile(self, profile_id: str) -> bool:
        """Delete a profile and all associated data."""
        client = await self._get_client()
        response = await client.delete(f"{self.base_url}/profiles/{profile_id}")
        return response.status_code == 200

    # ═══════════════════════════════════════════════════════════════════
    # BROWSER CONTROL
    # ═══════════════════════════════════════════════════════════════════

    async def launch_browser(
        self,
        profile_id: str,
        headless: bool = True,
    ) -> bool:
        """Launch browser with given profile."""
        client = await self._get_client()

        response = await client.post(
            f"{self.base_url}/profiles/{profile_id}/launch",
            json={"headless": headless}
        )
        response.raise_for_status()

        return response.json().get("success", False)

    async def close_browser(self, profile_id: str) -> bool:
        """Close browser for given profile."""
        client = await self._get_client()

        response = await client.post(
            f"{self.base_url}/profiles/{profile_id}/close"
        )
        response.raise_for_status()

        return response.json().get("success", False)

    async def navigate(self, profile_id: str, url: str, wait_until: str = "networkidle") -> bool:
        """Navigate to URL in the profile's browser."""
        client = await self._get_client()

        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        response = await client.post(
            f"{self.base_url}/profiles/{profile_id}/navigate",
            json={"url": url, "wait_until": wait_until}
        )
        response.raise_for_status()

        return response.json().get("success", False)

    async def launch_and_navigate(
        self,
        profile_id: str,
        url: str,
        headless: bool = True,
    ) -> bool:
        """Launch browser and navigate in one call."""
        await self.launch_browser(profile_id, headless=headless)
        return await self.navigate(profile_id, url)

    # ═══════════════════════════════════════════════════════════════════
    # EVIDENCE COLLECTION
    # ═══════════════════════════════════════════════════════════════════

    async def capture_evidence(
        self,
        profile_id: str,
        save_screenshot: bool = True,
    ) -> Tuple[Optional[str], List[Dict], Dict]:
        """
        Capture evidence from current browser state.

        Args:
            profile_id: Profile identifier
            save_screenshot: Whether to save screenshot to disk

        Returns:
            Tuple of (screenshot_path, cookies, session_info)
        """
        client = await self._get_client()

        # Screenshot
        screenshot_path = None
        if save_screenshot:
            response = await client.get(
                f"{self.base_url}/profiles/{profile_id}/screenshot"
            )
            if response.status_code == 200:
                data = response.json()
                screenshot_b64 = data.get("screenshot", "")
                if screenshot_b64:
                    # Save to evidence dir
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    screenshot_path = self.evidence_dir / f"{profile_id}_{timestamp}.png"
                    with open(screenshot_path, "wb") as f:
                        f.write(base64.b64decode(screenshot_b64))

        # Cookies
        cookies = []
        response = await client.get(f"{self.base_url}/profiles/{profile_id}/cookies")
        if response.status_code == 200:
            cookies = response.json().get("cookies", [])

        # Session info
        session_info = {}
        response = await client.get(f"{self.base_url}/profiles/{profile_id}/validate")
        if response.status_code == 200:
            session_info = response.json()

        return screenshot_path, cookies, session_info

    async def get_cookies(self, profile_id: str) -> List[Dict]:
        """Get all cookies from profile session."""
        client = await self._get_client()
        response = await client.get(f"{self.base_url}/profiles/{profile_id}/cookies")
        response.raise_for_status()
        return response.json().get("cookies", [])

    async def warm_session(
        self,
        profile_id: str,
        urls: Optional[List[str]] = None,
        delay: float = 2.0,
    ) -> int:
        """
        Warm the session by visiting popular sites.

        Args:
            profile_id: Profile identifier
            urls: List of URLs to visit (default: popular sites)
            delay: Delay between visits in seconds

        Returns:
            Number of cookies collected
        """
        client = await self._get_client()

        payload = {}
        if urls:
            payload["urls"] = urls
        if delay:
            payload["delay"] = delay

        response = await client.post(
            f"{self.base_url}/profiles/{profile_id}/warm",
            json=payload
        )
        response.raise_for_status()

        return response.json().get("cookies_count", 0)

    # ═══════════════════════════════════════════════════════════════════
    # AGENT INTEGRATION
    # ═══════════════════════════════════════════════════════════════════

    async def start_agent_task(
        self,
        profile_id: str,
        instruction: str,
    ) -> Dict:
        """
        Start an automation agent task on a profile.

        Args:
            profile_id: Profile identifier
            instruction: Natural language task description

        Returns:
            Task info with task_id
        """
        client = await self._get_client()

        response = await client.post(
            f"{self.base_url}/agent/start",
            json={"profile_id": profile_id, "instruction": instruction}
        )
        response.raise_for_status()

        return response.json()

    async def get_agent_status(self, profile_id: str) -> Dict:
        """Get status of agent running on profile."""
        client = await self._get_client()

        response = await client.get(
            f"{self.base_url}/agent/status/{profile_id}"
        )
        response.raise_for_status()

        return response.json()

    async def stop_agent(self, profile_id: str) -> bool:
        """Stop agent running on profile."""
        client = await self._get_client()

        response = await client.post(
            f"{self.base_url}/agent/stop/{profile_id}"
        )
        response.raise_for_status()

        return response.json().get("success", False)

    # ═══════════════════════════════════════════════════════════════════
    # HIGH-LEVEL HUNTING METHODS
    # ═══════════════════════════════════════════════════════════════════

    async def hunt_target(
        self,
        target: str,
        instruction: str = "Recon this target for security vulnerabilities",
        region: Optional[str] = None,
        proxy: Optional[str] = None,
        warm_urls: Optional[List[str]] = None,
    ) -> Dict:
        """
        Full hunting workflow: create profile → warm → execute agent → collect evidence.

        Args:
            target: Target domain
            instruction: What the agent should do
            region: Optional fingerprint region
            proxy: Optional proxy
            warm_urls: Optional URLs for session warming

        Returns:
            Dict with profile_id, task_id, evidence paths, and findings
        """
        result = {
            "target": target,
            "profile_id": None,
            "task_id": None,
            "status": "started",
            "evidence": [],
            "findings": [],
            "error": None,
        }

        try:
            # Step 1: Create unique profile
            profile_id = await self.create_profile_for_target(
                target, region=region, proxy=proxy
            )
            result["profile_id"] = profile_id

            # Step 2: Launch and warm session
            await self.launch_browser(profile_id)

            if warm_urls:
                cookie_count = await self.warm_session(profile_id, urls=warm_urls)
                result["warm_cookies"] = cookie_count

            # Step 3: Start agent task
            task_result = await self.start_agent_task(profile_id, instruction)
            result["task_id"] = task_result.get("task_id")

            # Step 4: Wait for completion (poll status)
            import asyncio
            max_wait = 300  # 5 minutes max
            waited = 0
            while waited < max_wait:
                await asyncio.sleep(5)
                waited += 5

                status = await self.get_agent_status(profile_id)
                if status.get("status") in ("completed", "failed", "idle"):
                    result["agent_status"] = status
                    break

            # Step 5: Collect evidence
            screenshot, cookies, session_info = await self.capture_evidence(profile_id)
            if screenshot:
                result["evidence"].append(str(screenshot))
            result["cookies_collected"] = len(cookies)
            result["session_info"] = session_info

            result["status"] = "completed"

        except Exception as e:
            result["status"] = "failed"
            result["error"] = str(e)

        finally:
            # Cleanup browser but keep profile for review
            try:
                await self.close_browser(profile_id)
            except:
                pass

        return result

    async def close_and_cleanup(
        self,
        profile_id: str,
        delete_profile: bool = False,
    ) -> bool:
        """
        Clean up after a hunting session.

        Args:
            profile_id: Profile to cleanup
            delete_profile: Whether to delete the profile entirely

        Returns:
            Success status
        """
        success = True

        # Close browser
        try:
            await self.close_browser(profile_id)
        except Exception as e:
            success = False

        # Delete profile if requested
        if delete_profile:
            try:
                await self.delete_profile(profile_id)
            except Exception as e:
                success = False

        return success


# ═══════════════════════════════════════════════════════════════════
# CLI / TESTING
# ═══════════════════════════════════════════════════════════════════

async def test_bridge():
    """Test the bridge with a real BotWave instance."""
    import asyncio

    print("=== CHUY ↔ BotWave Bridge Test ===\n")

    bridge = ChuyBotWaveBridge()

    try:
        # Test profile creation
        print("1. Creating profile for test target...")
        profile_id = await bridge.create_profile_for_target("example.com")
        print(f"   ✅ Profile created: {profile_id}")

        # Test browser launch
        print("2. Launching browser...")
        await bridge.launch_browser(profile_id)
        print("   ✅ Browser launched")

        # Test navigation
        print("3. Navigating to example.com...")
        await bridge.navigate(profile_id, "https://example.com")
        print("   ✅ Navigated")

        # Test evidence collection
        print("4. Capturing evidence...")
        screenshot, cookies, session = await bridge.capture_evidence(profile_id)
        print(f"   ✅ Screenshot: {screenshot}")
        print(f"   ✅ Cookies: {len(cookies)}")

        # Test agent
        print("5. Starting agent task...")
        task = await bridge.start_agent_task(
            profile_id,
            "Take a screenshot and report the page title"
        )
        print(f"   ✅ Task started: {task.get('task_id')}")

        # Wait and check status
        print("6. Waiting for agent...")
        for _ in range(10):
            await asyncio.sleep(2)
            status = await bridge.get_agent_status(profile_id)
            print(f"   Status: {status.get('status')}")
            if status.get("status") in ("completed", "failed"):
                break

        # Cleanup
        print("7. Cleaning up...")
        await bridge.close_browser(profile_id)
        print("   ✅ Done")

    except Exception as e:
        print(f"Error: {e}")
    finally:
        await bridge.close()


if __name__ == "__main__":
    import asyncio
    asyncio.run(test_bridge())
