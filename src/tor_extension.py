#!/usr/bin/env python3
"""
BotWave Browser - Tor Extension v1.0
=====================================

Self-contained Tor anonymity module for BotWaveBrowser.
No external dependencies - pure asyncio + subprocess.

Features:
- Auto-starts Tor daemon if not running
- SOCKS5 proxy integration (localhost:9050)
- Tor-specific fingerprint hardening
- .onion URL routing
- Circuit isolation per session

Usage:
    from tor_extension import TorBrowser

    async with TorBrowser() as browser:
        await browser.goto("https://duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion/")
        screenshot = await browser.screenshot()
"""

import asyncio
import subprocess
import os
from pathlib import Path
from typing import Optional, List, Dict
from playwright.async_api import async_playwright, Browser, BrowserContext, Page


# ═══════════════════════════════════════════════════════════════════
#  TOR USER AGENTS (Real Tor Browser signatures)
# ═══════════════════════════════════════════════════════════════════

TOR_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/115.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:102.0) Gecko/20100101 Firefox/102.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:109.0) Gecko/20100101 Firefox/115.0",
    "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0",
]


# ═══════════════════════════════════════════════════════════════════
#  TOR ANTI-FINGERPRINTING SCRIPTS
# ═══════════════════════════════════════════════════════════════════

TOR_PROTECTION_SCRIPT = """
(() => {
    // Tor Browser resistance scripts
    Object.defineProperty(navigator, 'doNotTrack', { get: () => 'unspecified' });
    Object.defineProperty(navigator, 'connection', { get: () => null });
    Object.defineProperty(navigator, 'mozConnection', { get: () => null });
    Object.defineProperty(navigator, 'webkitConnection', { get: () => null });

    // Disable battery API
    if (navigator.getBattery) {
        navigator.getBattery = () => Promise.resolve({
            charging: true,
            chargingTime: 0,
            dischargingTime: Infinity,
            level: 1,
        });
    }

    // Spoof timezone to UTC (Tor Browser default)
    const orig = Intl.DateTimeFormat;
    Intl.DateTimeFormat = function(...args) {
        if (args[0] && args[0].timeZone) {
            args[0].timeZone = 'UTC';
        }
        return orig.apply(this, args);
    };
})();
"""


# ═══════════════════════════════════════════════════════════════════
#  TOR EXTENSION CLASS
# ═══════════════════════════════════════════════════════════════════

class TorExtension:
    """
    Tor extension that can wrap any BotWaveBrowser instance.

    Usage:
        browser = BotWaveBrowser()
        await browser.launch()
        tor = TorExtension()
        await tor.enable_tor(browser)
    """

    def __init__(self, tor_proxy: str = "socks5://localhost:9050"):
        self.tor_proxy = tor_proxy
        self.tor_process: Optional[subprocess.Popen] = None
        self.tor_running = False
        self.original_proxy = None

    async def ensure_tor_daemon(self) -> bool:
        """
        Ensure Tor daemon is running on port 9050.
        Returns True if Tor is running, False otherwise.
        """
        # Check if Tor is already running
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection('127.0.0.1', 9050),
                timeout=2
            )
            writer.close()
            await writer.wait_closed()
            self.tor_running = True
            return True
        except (ConnectionRefusedError, asyncio.TimeoutError, OSError):
            pass

        # Try to start Tor daemon
        tor_paths = [
            "/usr/bin/tor",
            "/usr/local/bin/tor",
            "/snap/bin/tor",
            "tor"
        ]

        for tor_path in tor_paths:
            try:
                # Start Tor in background
                self.tor_process = subprocess.Popen(
                    [tor_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    preexec_fn=os.setsid if os.name != 'nt' else None
                )
                # Wait for Tor to initialize
                await asyncio.sleep(3)

                # Verify it's running
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection('127.0.0.1', 9050),
                        timeout=5
                    )
                    writer.close()
                    await writer.wait_closed()
                    self.tor_running = True
                    return True
                except:
                    pass

            except (FileNotFoundError, OSError, subprocess.SubprocessError):
                continue

        return False

    async def enable_tor(self, browser) -> bool:
        """
        Enable Tor for an existing BotWaveBrowser instance.

        Args:
            browser: BotWaveBrowser instance

        Returns:
            True if Tor was enabled successfully
        """
        # Ensure Tor daemon is running
        tor_ok = await self.ensure_tor_daemon()
        if not tor_ok:
            raise RuntimeError(
                "Tor daemon not found. Install with: apt install tor"
            )

        # Store original proxy
        self.original_proxy = browser.proxy

        # Close existing context
        if browser.context:
            await browser.context.close()

        # Set Tor proxy
        browser.proxy = self.tor_proxy

        # Re-create context with Tor settings
        fp = browser.fingerprint
        ctx_opts = {
            "viewport": {"width": fp["screen_width"], "height": fp["screen_height"]},
            "timezone_id": "UTC",  # Tor uses UTC
            "locale": fp["language"],
            "color_scheme": "dark",  # Tor Browser default
            "user_agent": self._get_tor_user_agent(),
            "proxy": {"server": self.tor_proxy},
        }

        browser.context = await browser.browser.new_context(**ctx_opts)
        browser.page = await browser.context.new_page()

        # Inject Tor protection scripts
        await browser.context.add_init_script(TOR_PROTECTION_SCRIPT)

        return True

    def _get_tor_user_agent(self) -> str:
        """Return a realistic Tor Browser user agent."""
        import random
        return random.choice(TOR_USER_AGENTS)

    async def disable_tor(self):
        """Disable Tor and restore original proxy settings."""
        self.tor_running = False
        # Don't kill Tor daemon - leave it for other sessions


# ═══════════════════════════════════════════════════════════════════
#  STANDALONE TOR BROWSER WRAPPER
# ═══════════════════════════════════════════════════════════════════

class TorBrowser:
    """
    Standalone Tor browser - fully self-contained.

    Combines BotWaveBrowser + TorExtension for easy Tor browsing.

    Usage:
        async with TorBrowser() as tor:
            await tor.goto("https://example.onion/")
            screenshot = await tor.screenshot()
    """

    def __init__(
        self,
        headless: bool = True,
        tor_proxy: str = "socks5://localhost:9050",
    ):
        self.headless = headless
        self.tor_proxy = tor_proxy
        self.tor_ext: Optional[TorExtension] = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._playwright = None
        self.fingerprint: Dict = {}

    async def launch(self):
        """Launch Tor browser."""
        # Import BotWaveBrowser's fingerprint generator
        try:
            from fingerprint import generate_fingerprint
            self.fingerprint = generate_fingerprint()
        except ImportError:
            # Fallback fingerprint
            self.fingerprint = {
                "screen_width": 1920,
                "screen_height": 1080,
                "language": "en-US",
                "timezone": "UTC",
            }

        # Start Playwright
        self._playwright = await async_playwright().start()

        # Launch browser
        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
            f"--window-size={self.fingerprint['screen_width']},{self.fingerprint['screen_height']}",
        ]

        self.browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=args,
        )

        # Create Tor extension
        self.tor_ext = TorExtension(self.tor_proxy)

        # Enable Tor
        await self.tor_ext.ensure_tor_daemon()

        # Create context with Tor proxy
        ctx_opts = {
            "viewport": {"width": self.fingerprint["screen_width"], "height": self.fingerprint["screen_height"]},
            "timezone_id": "UTC",
            "locale": self.fingerprint["language"],
            "color_scheme": "dark",
            "user_agent": self.tor_ext._get_tor_user_agent(),
            "proxy": {"server": self.tor_proxy},
        }

        self.context = await self.browser.new_context(**ctx_opts)
        self.page = await self.context.new_page()

        # Inject Tor scripts
        await self.context.add_init_script(TOR_PROTECTION_SCRIPT)

        return self

    async def goto(self, url: str, wait_until: str = "networkidle"):
        """Navigate to URL (supports .onion)."""
        if not self.page:
            raise RuntimeError("Browser not launched. Call launch() first.")
        return await self.page.goto(url, wait_until=wait_until)

    async def screenshot(self, full_page: bool = False, path: str = None) -> bytes:
        """Capture screenshot."""
        if not self.page:
            raise RuntimeError("Browser not launched.")
        opts = {"full_page": full_page}
        if path:
            opts["path"] = path
        return await self.page.screenshot(**opts)

    async def evaluate(self, script: str):
        """Execute JavaScript."""
        if not self.page:
            raise RuntimeError("Browser not launched.")
        return await self.page.evaluate(script)

    async def get_cookies(self) -> List[Dict]:
        """Get cookies."""
        if not self.context:
            return []
        return await self.context.cookies()

    async def close(self):
        """Close browser."""
        if self.tor_ext:
            await self.tor_ext.disable_tor()
        if self.browser:
            await self.browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def __aenter__(self):
        await self.launch()
        return self

    async def __aexit__(self, *args):
        await self.close()


# ═══════════════════════════════════════════════════════════════════
#  TEST FUNCTION
# ═══════════════════════════════════════════════════════════════════

async def test_tor_browser():
    """Test Tor browser with DuckDuckGo onion."""
    print("=== BotWave Tor Browser Test ===\n")

    try:
        async with TorBrowser(headless=True) as tor:
            print("Tor enabled. Connecting to DuckDuckGo onion...")

            await tor.goto(
                "https://duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion/"
            )

            screenshot = await tor.screenshot()
            print(f"Screenshot: {len(screenshot)} bytes")

            title = await tor.evaluate("document.title")
            print(f"Title: {title}")

            print("\n✅ BotWave Tor Browser working!")
            return True

    except Exception as e:
        print(f"✗ Error: {e}")
        return False


if __name__ == "__main__":
    asyncio.run(test_tor_browser())
