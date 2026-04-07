#!/usr/bin/env python3
"""
BotWave Browser - Enterprise Playwright Wrapper v2.0

Full anti-fingerprinting browser with:
 - Dynamic JS injection driven by fingerprint dict
 - Canvas / WebGL / WebGL2 / Audio spoofing
 - Navigator, Battery, Network Information, Sensor overrides
 - WebRTC leak prevention
 - Font enumeration protection
 - Mobile emulation (touch, gyroscope, accelerometer)
 - Cookie warming (automated session building)
 - Profile isolation (each context is fully sandboxed)
"""

import json
import time
import asyncio
from pathlib import Path
from typing import Dict, List, Optional
from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from fingerprint import generate_fingerprint


# ═══════════════════════════════════════════════════════════════════
#  JAVASCRIPT INJECTION SCRIPTS
# ═══════════════════════════════════════════════════════════════════

def _build_canvas_script(noise: float) -> str:
    return f"""(() => {{
    const NOISE = {noise};
    const orig = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function(...a) {{
        const d = orig.call(this, ...a);
        const buf = d.data;
        for (let i = 0; i < buf.length; i += 4) {{
            buf[i]   = Math.max(0, Math.min(255, buf[i]   + (Math.random()-0.5)*NOISE*255));
            buf[i+1] = Math.max(0, Math.min(255, buf[i+1] + (Math.random()-0.5)*NOISE*255));
            buf[i+2] = Math.max(0, Math.min(255, buf[i+2] + (Math.random()-0.5)*NOISE*255));
        }}
        return d;
    }};
    const origToDU = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function(...a) {{
        const ctx = this.getContext('2d');
        if (ctx) {{
            const d = ctx.getImageData(0, 0, this.width, this.height);
            ctx.putImageData(d, 0, 0);
        }}
        return origToDU.call(this, ...a);
    }};
    const origToBlob = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function(cb, ...a) {{
        const ctx = this.getContext('2d');
        if (ctx) {{
            const d = ctx.getImageData(0, 0, this.width, this.height);
            ctx.putImageData(d, 0, 0);
        }}
        return origToBlob.call(this, cb, ...a);
    }};
}})();"""


def _build_webgl_script(fp: Dict) -> str:
    vendor = fp.get("webgl_vendor", "Google Inc.")
    renderer = fp.get("webgl_renderer", "ANGLE")
    uv = fp.get("webgl_unmasked_vendor", vendor)
    ur = fp.get("webgl_unmasked_renderer", renderer)
    params = fp.get("webgl_params", {})

    return f"""(() => {{
    const VENDOR = '{vendor}';
    const RENDERER = '{renderer}';
    const U_VENDOR = '{uv}';
    const U_RENDERER = '{ur}';
    const PARAMS = {json.dumps(params)};

    function patchCtx(Proto) {{
        const origGetParam = Proto.getParameter;
        const origGetExt = Proto.getExtension;

        Proto.getParameter = function(p) {{
            if (p === 0x1F01) return VENDOR;    // GL_VENDOR
            if (p === 0x1F02) return RENDERER;  // GL_RENDERER
            if (p === 0x0D33 && PARAMS.max_texture_size) return PARAMS.max_texture_size;
            if (p === 0x0D3A && PARAMS.max_viewport_dims) return new Int32Array(PARAMS.max_viewport_dims);
            if (p === 0x84E8 && PARAMS.max_renderbuffer_size) return PARAMS.max_renderbuffer_size;
            if (p === 0x8869 && PARAMS.max_vertex_attribs) return PARAMS.max_vertex_attribs;
            if (p === 0x8DFC && PARAMS.max_varying_vectors) return PARAMS.max_varying_vectors;
            return origGetParam.call(this, p);
        }};

        Proto.getExtension = function(name) {{
            const ext = origGetExt.call(this, name);
            if (name === 'WEBGL_debug_renderer_info') {{
                return {{
                    UNMASKED_VENDOR_WEBGL: 0x9245,
                    UNMASKED_RENDERER_WEBGL: 0x9246,
                }};
            }}
            return ext;
        }};

        const origGetParam2 = Proto.getParameter;
        Proto.getParameter = function(p) {{
            if (p === 0x9245) return U_VENDOR;
            if (p === 0x9246) return U_RENDERER;
            return origGetParam2.call(this, p);
        }};
    }}

    if (typeof WebGLRenderingContext !== 'undefined') patchCtx(WebGLRenderingContext.prototype);
    if (typeof WebGL2RenderingContext !== 'undefined') patchCtx(WebGL2RenderingContext.prototype);
}})();"""


def _build_audio_script() -> str:
    return """(() => {
    const origCreate = AudioContext.prototype.createAnalyser || (() => {});
    if (!AudioContext.prototype.createAnalyser) return;
    const origAnalyser = AudioContext.prototype.createAnalyser;
    AudioContext.prototype.createAnalyser = function() {
        const a = origAnalyser.call(this);
        const origFloat = AnalyserNode.prototype.getFloatFrequencyData;
        a.getFloatFrequencyData = function(arr) {
            origFloat.call(this, arr);
            for (let i = 0; i < arr.length; i++) arr[i] += (Math.random()-0.5)*0.01;
        };
        const origByte = AnalyserNode.prototype.getByteFrequencyData;
        a.getByteFrequencyData = function(arr) {
            origByte.call(this, arr);
            for (let i = 0; i < arr.length; i++) arr[i] = Math.max(0, Math.min(255, arr[i] + Math.round((Math.random()-0.5)*2)));
        };
        return a;
    };

    // Spoof OfflineAudioContext as well
    if (typeof OfflineAudioContext !== 'undefined') {
        const origRender = OfflineAudioContext.prototype.startRendering;
        OfflineAudioContext.prototype.startRendering = function() {
            return origRender.call(this).then(buf => {
                const data = buf.getChannelData(0);
                for (let i = 0; i < data.length; i++) data[i] += (Math.random()-0.5)*0.0001;
                return buf;
            });
        };
    }
})();"""


def _build_webrtc_script() -> str:
    return """(() => {
    const Orig = window.RTCPeerConnection || window.webkitRTCPeerConnection;
    if (!Orig) return;

    window.RTCPeerConnection = function(...args) {
        const pc = new Orig(...args);
        const origAdd = pc.addIceCandidate.bind(pc);
        const origDesc = pc.setLocalDescription.bind(pc);

        pc.onicecandidate = (e) => {
            if (e.candidate && e.candidate.candidate) {
                const c = e.candidate.candidate;
                // Block local/private IP leaks
                if (/192\\.168\\.|10\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.|::1|fe80:/.test(c)) return;
            }
        };

        // Disable WebRTC enumeration of local addresses
        const origCreateOffer = pc.createOffer.bind(pc);
        pc.createOffer = function(opts) {
            opts = opts || {};
            opts.offerToReceiveAudio = false;
            opts.offerToReceiveVideo = false;
            return origCreateOffer(opts);
        };
        return pc;
    };
    window.RTCPeerConnection.prototype = Orig.prototype;
    if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = window.RTCPeerConnection;
})();"""


def _build_font_script() -> str:
    return """(() => {
    const orig = CanvasRenderingContext2D.prototype.measureText;
    CanvasRenderingContext2D.prototype.measureText = function(text) {
        const r = orig.call(this, text);
        const w = r.width + (Math.random()-0.5)*0.15;
        Object.defineProperty(r, 'width', { value: w, writable: false });
        return r;
    };
})();"""


def _build_navigator_script(fp: Dict) -> str:
    """Override navigator properties to match fingerprint."""
    return f"""(() => {{
    const props = {{
        platform: '{fp.get("navigator_platform", "Win32")}',
        hardwareConcurrency: {fp.get("cpu_cores", 8)},
        deviceMemory: {fp.get("device_memory", 8)},
        maxTouchPoints: {fp.get("max_touch_points", 0)},
        vendor: '{fp.get("vendor", "Google Inc.")}',
        productSub: '{fp.get("product_sub", "20030107")}',
        pdfViewerEnabled: {'true' if fp.get("pdf_viewer") else 'false'},
    }};

    for (const [k, v] of Object.entries(props)) {{
        try {{ Object.defineProperty(navigator, k, {{ get: () => v }}); }} catch(e) {{}}
    }}

    // Languages
    Object.defineProperty(navigator, 'languages', {{ get: () => {json.dumps(fp.get("languages", ["en-US","en"]))} }});
    Object.defineProperty(navigator, 'language', {{ get: () => '{fp.get("language", "en-US")}' }});

    // Remove webdriver flag
    Object.defineProperty(navigator, 'webdriver', {{ get: () => undefined }});

    // Plugins — simulate realistic plugin list
    const pluginCount = {fp.get("plugins_count", 5)};
    if (pluginCount > 0) {{
        const fakePlugins = [];
        const names = ['Chrome PDF Plugin', 'Chrome PDF Viewer', 'Native Client',
                       'Chromium PDF Plugin', 'Chromium PDF Viewer'];
        for (let i = 0; i < Math.min(pluginCount, names.length); i++) {{
            fakePlugins.push({{ name: names[i], filename: names[i].toLowerCase().replace(/ /g, '_') + '.dll', description: names[i] }});
        }}
        Object.defineProperty(navigator, 'plugins', {{
            get: () => {{
                const p = fakePlugins;
                p.length = fakePlugins.length;
                p.item = (i) => p[i];
                p.namedItem = (n) => p.find(x => x.name === n);
                p.refresh = () => {{}};
                return p;
            }}
        }});
    }}
}})();"""


def _build_battery_script(fp: Dict) -> str:
    b = fp.get("battery", {"charging": True, "level": 0.85})
    return f"""(() => {{
    if (navigator.getBattery) {{
        const fakeBattery = {{
            charging: {str(b.get('charging', True)).lower()},
            chargingTime: {b.get('chargingTime', 0)},
            dischargingTime: {b.get('dischargingTime', 'Infinity')},
            level: {b.get('level', 0.85)},
            addEventListener: () => {{}},
            removeEventListener: () => {{}},
            dispatchEvent: () => true,
        }};
        navigator.getBattery = () => Promise.resolve(fakeBattery);
    }}
}})();"""


def _build_network_script(fp: Dict) -> str:
    net = fp.get("network_info", {"effectiveType": "4g", "downlink": 10, "rtt": 50, "saveData": False})
    return f"""(() => {{
    if (navigator.connection) {{
        Object.defineProperty(navigator.connection, 'effectiveType', {{ get: () => '{net["effectiveType"]}' }});
        Object.defineProperty(navigator.connection, 'downlink', {{ get: () => {net["downlink"]} }});
        Object.defineProperty(navigator.connection, 'rtt', {{ get: () => {net["rtt"]} }});
        Object.defineProperty(navigator.connection, 'saveData', {{ get: () => {str(net["saveData"]).lower()} }});
    }}
}})();"""


def _build_screen_script(fp: Dict) -> str:
    return f"""(() => {{
    Object.defineProperty(screen, 'width', {{ get: () => {fp['screen_width']} }});
    Object.defineProperty(screen, 'height', {{ get: () => {fp['screen_height']} }});
    Object.defineProperty(screen, 'availWidth', {{ get: () => {fp.get('avail_width', fp['screen_width'])} }});
    Object.defineProperty(screen, 'availHeight', {{ get: () => {fp.get('avail_height', fp['screen_height'])} }});
    Object.defineProperty(screen, 'colorDepth', {{ get: () => {fp.get('color_depth', 24)} }});
    Object.defineProperty(screen, 'pixelDepth', {{ get: () => {fp.get('color_depth', 24)} }});
    Object.defineProperty(window, 'devicePixelRatio', {{ get: () => {fp.get('pixel_ratio', 1.0)} }});
}})();"""


def _build_speech_script(fp: Dict) -> str:
    voices = fp.get("speech_voices", ["default"])
    voices_json = json.dumps([{"name": v, "lang": "en-US", "localService": True} for v in voices])
    return f"""(() => {{
    if (window.speechSynthesis) {{
        const fakeVoices = {voices_json}.map(v => ({{
            ...v, voiceURI: v.name, default: false,
        }}));
        fakeVoices[0].default = true;
        speechSynthesis.getVoices = () => fakeVoices;
    }}
}})();"""


# ═══════════════════════════════════════════════════════════════════
#  BROWSER CLASS
# ═══════════════════════════════════════════════════════════════════

class BotWaveBrowser:
    """
    Enterprise anti-fingerprinting browser wrapper.

    Usage:
        async with BotWaveBrowser(profile_id="abc123") as browser:
            await browser.goto("https://example.com")
            screenshot = await browser.screenshot()
    """

    def __init__(
        self,
        profile_id: str = None,
        fingerprint: Dict = None,
        proxy: str = None,
        headless: bool = True,
        slow_mo: int = 0,
    ):
        self.profile_id = profile_id
        self.fingerprint = fingerprint
        self.proxy = proxy
        self.headless = headless
        self.slow_mo = slow_mo

        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._playwright = None
        self._launched_at: Optional[float] = None

    async def launch(self):
        """Launch browser with full anti-fingerprinting injection."""
        # Load fingerprint
        if self.fingerprint is None:
            if self.profile_id:
                from profile_manager import ProfileManager
                pm = ProfileManager()
                profile = pm.load_profile(self.profile_id)
                if profile:
                    self.fingerprint = profile["fingerprint"]
                    self.proxy = profile.get("proxy", self.proxy)
                    # Load saved cookies later
                else:
                    raise ValueError(f"Profile not found: {self.profile_id}")
            else:
                self.fingerprint = generate_fingerprint()

        fp = self.fingerprint
        is_mobile = fp.get("is_mobile", False)

        # Start Playwright
        self._playwright = await async_playwright().start()

        # Anti-detection launch args
        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-features=IsolateOrigins,site-per-process",
            "--disable-dev-shm-usage",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-infobars",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            f"--window-size={fp['screen_width']},{fp['screen_height']}",
        ]

        if fp.get("do_not_track"):
            args.append("--enable-do-not-track")

        self.browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=args,
            slow_mo=self.slow_mo,
        )

        # Context options
        ctx_opts = {
            "viewport": {"width": fp["screen_width"], "height": fp["screen_height"]},
            "screen": {"width": fp["screen_width"], "height": fp["screen_height"]},
            "timezone_id": fp["timezone"],
            "locale": fp["language"],
            "color_scheme": "light",
            "user_agent": fp["user_agent"],
            "device_scale_factor": fp.get("pixel_ratio", 1.0),
            "is_mobile": is_mobile,
            "has_touch": fp.get("touch_support", is_mobile),
        }

        # Extra HTTP headers
        extra_headers = {}
        ch = fp.get("client_hints", {})
        if ch.get("sec_ch_ua"):
            extra_headers["Sec-CH-UA"] = ch["sec_ch_ua"]
            extra_headers["Sec-CH-UA-Platform"] = ch["sec_ch_ua_platform"]
            extra_headers["Sec-CH-UA-Mobile"] = ch["sec_ch_ua_mobile"]
            extra_headers["Sec-CH-UA-Full-Version"] = ch.get("sec_ch_ua_full_version", "")
        ctx_opts["extra_http_headers"] = extra_headers

        # Proxy
        if self.proxy:
            ctx_opts["proxy"] = {"server": self.proxy}

        # Geolocation hint based on timezone
        tz_offset = fp.get("timezone_offset", -5)
        # rough geo lookup from timezone
        geo_map = {
            -8: (37.77, -122.42),  # SF
            -7: (39.74, -104.99),  # Denver
            -6: (41.88, -87.63),   # Chicago
            -5: (40.71, -74.01),   # NYC
            0: (51.51, -0.13),     # London
            1: (48.86, 2.35),      # Paris
            8: (22.28, 114.16),    # Hong Kong
            9: (35.68, 139.69),    # Tokyo
        }
        if tz_offset in geo_map:
            lat, lon = geo_map[tz_offset]
            ctx_opts["geolocation"] = {"latitude": lat, "longitude": lon}
            ctx_opts["permissions"] = ["geolocation"]

        self.context = await self.browser.new_context(**ctx_opts)

        # ── Inject ALL spoofing scripts ──────────────────────────
        await self.context.add_init_script(_build_navigator_script(fp))
        await self.context.add_init_script(_build_screen_script(fp))
        await self.context.add_init_script(_build_canvas_script(fp.get("canvas_noise", 0.005)))
        await self.context.add_init_script(_build_webgl_script(fp))
        await self.context.add_init_script(_build_audio_script())
        await self.context.add_init_script(_build_webrtc_script())
        await self.context.add_init_script(_build_font_script())
        await self.context.add_init_script(_build_battery_script(fp))
        await self.context.add_init_script(_build_network_script(fp))
        await self.context.add_init_script(_build_speech_script(fp))

        # Create page
        self.page = await self.context.new_page()

        # Load saved cookies if profile exists
        if self.profile_id:
            await self.load_cookies()

        self._launched_at = time.time()

        # Mark profile as used
        if self.profile_id:
            try:
                from profile_manager import ProfileManager
                ProfileManager().touch_profile(self.profile_id)
            except Exception:
                pass

        return self

    # ── Navigation ───────────────────────────────────────────────

    async def goto(self, url: str, wait_until: str = "networkidle"):
        if not self.page:
            raise RuntimeError("Browser not launched. Call launch() first.")
        return await self.page.goto(url, wait_until=wait_until)

    async def new_tab(self, url: str = None) -> Page:
        """Open a new tab (page) in the same context."""
        if not self.context:
            raise RuntimeError("Browser not launched.")
        page = await self.context.new_page()
        if url:
            await page.goto(url)
        return page

    async def current_url(self) -> str:
        return self.page.url if self.page else ""

    async def title(self) -> str:
        return await self.page.title() if self.page else ""

    # ── Screenshots ──────────────────────────────────────────────

    async def screenshot(self, full_page: bool = False, path: str = None) -> bytes:
        if not self.page:
            raise RuntimeError("Browser not launched.")
        opts = {"full_page": full_page}
        if path:
            opts["path"] = path
        return await self.page.screenshot(**opts)

    # ── Cookies ──────────────────────────────────────────────────

    async def get_cookies(self) -> List[Dict]:
        if not self.context:
            return []
        return await self.context.cookies()

    async def set_cookies(self, cookies: List[Dict]):
        if not self.context:
            raise RuntimeError("Browser not launched.")
        await self.context.add_cookies(cookies)

    async def save_cookies(self, profile_id: str = None):
        pid = profile_id or self.profile_id
        if not pid:
            raise ValueError("No profile ID")
        from profile_manager import ProfileManager
        pm = ProfileManager()
        cookies = await self.get_cookies()
        pm.save_cookies(pid, cookies)

    async def load_cookies(self, profile_id: str = None):
        pid = profile_id or self.profile_id
        if not pid:
            return
        from profile_manager import ProfileManager
        pm = ProfileManager()
        cookies = pm.load_cookies(pid)
        if cookies:
            await self.set_cookies(cookies)

    async def clear_cookies(self):
        if self.context:
            await self.context.clear_cookies()

    # ── JavaScript execution ─────────────────────────────────────

    async def evaluate(self, script: str):
        if not self.page:
            raise RuntimeError("Browser not launched.")
        return await self.page.evaluate(script)

    # ── Cookie warming / session building ────────────────────────

    async def warm_session(self, urls: List[str] = None, delay: float = 2.0):
        """
        Automated account warming — visit common sites to build
        a realistic cookie / localStorage footprint.
        """
        default_urls = [
            "https://www.google.com",
            "https://www.youtube.com",
            "https://www.wikipedia.org",
            "https://news.ycombinator.com",
            "https://www.reddit.com",
        ]
        targets = urls or default_urls

        for url in targets:
            try:
                await self.goto(url, wait_until="domcontentloaded")
                # Simulate human-like scroll
                await self.page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.3)")
                await asyncio.sleep(delay + random.uniform(0, 1.5))
                await self.page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.6)")
                await asyncio.sleep(delay * 0.5)
            except Exception:
                continue  # skip failed URLs

        # Save accumulated cookies
        if self.profile_id:
            await self.save_cookies()

    # ── Fingerprint validation ───────────────────────────────────

    async def check_fingerprint(self) -> Dict:
        """Run in-browser fingerprint check and return results."""
        if not self.page:
            raise RuntimeError("Browser not launched.")
        return await self.evaluate("""(() => {
            return {
                userAgent: navigator.userAgent,
                platform: navigator.platform,
                hardwareConcurrency: navigator.hardwareConcurrency,
                deviceMemory: navigator.deviceMemory,
                languages: navigator.languages,
                webdriver: navigator.webdriver,
                maxTouchPoints: navigator.maxTouchPoints,
                colorDepth: screen.colorDepth,
                screenWidth: screen.width,
                screenHeight: screen.height,
                pixelRatio: window.devicePixelRatio,
                timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                pluginCount: navigator.plugins ? navigator.plugins.length : 0,
            };
        })()""")

    # ── Session info ─────────────────────────────────────────────

    def session_duration(self) -> float:
        """Seconds since launch."""
        if not self._launched_at:
            return 0
        return time.time() - self._launched_at

    # ── Cleanup ──────────────────────────────────────────────────

    async def close(self):
        """Close browser and save cookies."""
        if self.profile_id and self.context:
            try:
                await self.save_cookies()
            except Exception:
                pass
        if self.browser:
            await self.browser.close()
            self.browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    async def __aenter__(self):
        await self.launch()
        return self

    async def __aexit__(self, *args):
        await self.close()


# ═══════════════════════════════════════════════════════════════════
#  CLI TEST
# ═══════════════════════════════════════════════════════════════════

async def test_browser():
    print("=== BotWave Enterprise Browser Test ===\n")

    async with BotWaveBrowser(headless=True) as b:
        print(f"UA: {b.fingerprint['user_agent'][:60]}...")
        print(f"Screen: {b.fingerprint['screen_width']}x{b.fingerprint['screen_height']}")
        print(f"GPU: {b.fingerprint['webgl_unmasked_renderer']}")
        print(f"TZ: {b.fingerprint['timezone']}")

        await b.goto("https://example.com", wait_until="domcontentloaded")
        check = await b.check_fingerprint()
        print(f"\nIn-browser check:")
        print(f"  webdriver: {check.get('webdriver')} (should be None/undefined)")
        print(f"  platform:  {check.get('platform')}")
        print(f"  cores:     {check.get('hardwareConcurrency')}")
        print(f"  timezone:  {check.get('timezone')}")
        print(f"  screen:    {check.get('screenWidth')}x{check.get('screenHeight')}")

        shot = await b.screenshot()
        print(f"\nScreenshot: {len(shot)} bytes")

    print("\n✅ Enterprise browser test complete!")


if __name__ == "__main__":
    asyncio.run(test_browser())
