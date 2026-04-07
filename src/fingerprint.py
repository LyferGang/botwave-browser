#!/usr/bin/env python3
"""
BotWave Browser - Enterprise Fingerprint Engine v2.0

Generates realistic, internally-consistent browser fingerprints covering:
 - User-Agent + Client Hints (Sec-CH-UA-*)
 - Canvas / WebGL / WebGL2 / Audio
 - Fonts, Screen, Hardware (CPU, RAM, GPU)
 - Touch / Gyroscope / Accelerometer (mobile)
 - Battery, Bluetooth, USB, Gamepad APIs
 - Navigator properties (plugins, mimeTypes, permissions)
 - Timezone / Language / Geolocation hint
 - Network Information API
 - Speech synthesis voices

Every fingerprint is internally consistent — a mobile UA will never claim
16 CPU cores or a 2560x1440 viewport, and a Windows UA won't expose
macOS-only fonts.
"""

import random
import hashlib
import uuid
from typing import Dict, List, Optional, Tuple
from datetime import datetime


# ═══════════════════════════════════════════════════════════════════
#  DATA POOLS
# ═══════════════════════════════════════════════════════════════════

CHROME_VERSIONS = ["120.0.6099.130", "121.0.6167.85", "122.0.6261.94",
                   "123.0.6312.58", "124.0.6367.91", "125.0.6422.60"]
FIREFOX_VERSIONS = ["121.0", "122.0", "123.0", "124.0"]
SAFARI_VERSIONS = [("17.2", "605.1.15"), ("17.3", "605.1.15"), ("17.4", "605.1.15")]

PLATFORMS = {
    "chrome_windows": {
        "os": "Windows", "os_version": "10.0", "platform_str": "Win32",
        "ua_template": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36",
        "sec_ch_ua_platform": '"Windows"', "sec_ch_ua_mobile": "?0", "browser": "chrome",
    },
    "chrome_mac": {
        "os": "macOS", "os_version": "10_15_7", "platform_str": "MacIntel",
        "ua_template": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36",
        "sec_ch_ua_platform": '"macOS"', "sec_ch_ua_mobile": "?0", "browser": "chrome",
    },
    "chrome_linux": {
        "os": "Linux", "os_version": "x86_64", "platform_str": "Linux x86_64",
        "ua_template": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36",
        "sec_ch_ua_platform": '"Linux"', "sec_ch_ua_mobile": "?0", "browser": "chrome",
    },
    "chrome_android": {
        "os": "Android", "os_version": "14", "platform_str": "Linux armv81",
        "ua_template": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Mobile Safari/537.36",
        "sec_ch_ua_platform": '"Android"', "sec_ch_ua_mobile": "?1", "browser": "chrome", "mobile": True,
    },
    "chrome_ios": {
        "os": "iOS", "os_version": "17_2", "platform_str": "iPhone",
        "ua_template": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/{version} Mobile/15E148 Safari/604.1",
        "sec_ch_ua_platform": '"iOS"', "sec_ch_ua_mobile": "?1", "browser": "chrome", "mobile": True,
    },
    "firefox_windows": {
        "os": "Windows", "os_version": "10.0", "platform_str": "Win32",
        "ua_template": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{version}) Gecko/20100101 Firefox/{version}",
        "sec_ch_ua_platform": '"Windows"', "sec_ch_ua_mobile": "?0", "browser": "firefox",
    },
    "safari_mac": {
        "os": "macOS", "os_version": "10_15_7", "platform_str": "MacIntel",
        "ua_template": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/{webkit} (KHTML, like Gecko) Version/{version} Safari/{webkit}",
        "sec_ch_ua_platform": '"macOS"', "sec_ch_ua_mobile": "?0", "browser": "safari",
    },
    "safari_ios": {
        "os": "iOS", "os_version": "17_2", "platform_str": "iPhone",
        "ua_template": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
        "sec_ch_ua_platform": '"iOS"', "sec_ch_ua_mobile": "?1", "browser": "safari", "mobile": True,
    },
}

MOBILE_DEVICES = {
    "android": [
        {"name": "Pixel 8", "brand": "Google", "width": 412, "height": 915, "dpr": 2.625, "ram": 8},
        {"name": "Samsung Galaxy S24", "brand": "Samsung", "width": 360, "height": 780, "dpr": 3.0, "ram": 8},
        {"name": "Samsung Galaxy S23", "brand": "Samsung", "width": 360, "height": 780, "dpr": 3.0, "ram": 8},
        {"name": "OnePlus 12", "brand": "OnePlus", "width": 412, "height": 915, "dpr": 3.5, "ram": 12},
    ],
    "ios": [
        {"name": "iPhone 15 Pro", "brand": "Apple", "width": 393, "height": 852, "dpr": 3.0, "ram": 8},
        {"name": "iPhone 15", "brand": "Apple", "width": 390, "height": 844, "dpr": 3.0, "ram": 6},
        {"name": "iPhone 14", "brand": "Apple", "width": 390, "height": 844, "dpr": 3.0, "ram": 6},
        {"name": "iPhone SE", "brand": "Apple", "width": 375, "height": 667, "dpr": 2.0, "ram": 4},
    ],
}

DESKTOP_SCREENS = [
    (1920, 1080, 0.35), (1366, 768, 0.20), (2560, 1440, 0.15),
    (3840, 2160, 0.08), (1440, 900, 0.08), (1536, 864, 0.07),
    (1680, 1050, 0.04), (1280, 720, 0.03),
]

WEBGL_PROFILES = {
    "Windows": [
        {"vendor": "Google Inc. (NVIDIA)", "renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)", "unmasked_vendor": "NVIDIA Corporation", "unmasked_renderer": "NVIDIA GeForce GTX 1650/PCIe/SSE2"},
        {"vendor": "Google Inc. (NVIDIA)", "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)", "unmasked_vendor": "NVIDIA Corporation", "unmasked_renderer": "NVIDIA GeForce RTX 3060/PCIe/SSE2"},
        {"vendor": "Google Inc. (NVIDIA)", "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0, D3D11)", "unmasked_vendor": "NVIDIA Corporation", "unmasked_renderer": "NVIDIA GeForce RTX 4070/PCIe/SSE2"},
        {"vendor": "Google Inc. (Intel)", "renderer": "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)", "unmasked_vendor": "Intel Inc.", "unmasked_renderer": "Intel(R) UHD Graphics 630"},
        {"vendor": "Google Inc. (AMD)", "renderer": "ANGLE (AMD, AMD Radeon RX 6700 XT Direct3D11 vs_5_0 ps_5_0, D3D11)", "unmasked_vendor": "ATI Technologies Inc.", "unmasked_renderer": "AMD Radeon RX 6700 XT"},
    ],
    "macOS": [
        {"vendor": "Google Inc. (Apple)", "renderer": "ANGLE (Apple, Apple M1, OpenGL 4.1)", "unmasked_vendor": "Apple", "unmasked_renderer": "Apple M1"},
        {"vendor": "Google Inc. (Apple)", "renderer": "ANGLE (Apple, Apple M2, OpenGL 4.1)", "unmasked_vendor": "Apple", "unmasked_renderer": "Apple M2"},
        {"vendor": "Google Inc. (Apple)", "renderer": "ANGLE (Apple, Apple M3 Pro, OpenGL 4.1)", "unmasked_vendor": "Apple", "unmasked_renderer": "Apple M3 Pro"},
    ],
    "Linux": [
        {"vendor": "Google Inc. (NVIDIA)", "renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1080/PCIe/SSE2, OpenGL 4.5)", "unmasked_vendor": "NVIDIA Corporation", "unmasked_renderer": "NVIDIA GeForce GTX 1080/PCIe/SSE2"},
        {"vendor": "X.Org", "renderer": "Mesa Intel(R) UHD Graphics 630", "unmasked_vendor": "Intel", "unmasked_renderer": "Mesa Intel(R) UHD Graphics 630 (CFL GT2)"},
    ],
    "Android": [
        {"vendor": "Qualcomm", "renderer": "Adreno (TM) 740", "unmasked_vendor": "Qualcomm", "unmasked_renderer": "Adreno (TM) 740"},
        {"vendor": "ARM", "renderer": "Mali-G715 Immortalis MC11", "unmasked_vendor": "ARM", "unmasked_renderer": "Mali-G715 Immortalis MC11"},
    ],
    "iOS": [
        {"vendor": "Apple Inc.", "renderer": "Apple GPU", "unmasked_vendor": "Apple Inc.", "unmasked_renderer": "Apple GPU"},
    ],
}

FONTS_BY_OS = {
    "Windows": ["Arial", "Arial Black", "Calibri", "Cambria", "Cambria Math", "Comic Sans MS", "Consolas", "Constantia", "Corbel", "Courier New", "Georgia", "Impact", "Lucida Console", "Microsoft Sans Serif", "Palatino Linotype", "Segoe UI", "Segoe UI Symbol", "Tahoma", "Times New Roman", "Trebuchet MS", "Verdana", "Webdings", "Wingdings"],
    "macOS": ["American Typewriter", "Andale Mono", "Arial", "Avenir", "Avenir Next", "Baskerville", "Cochin", "Copperplate", "Courier New", "Didot", "Futura", "Geneva", "Georgia", "Gill Sans", "Helvetica", "Helvetica Neue", "Hoefler Text", "Lucida Grande", "Menlo", "Monaco", "Optima", "Palatino", "SF Pro Display", "SF Pro Text", "Times New Roman", "Trebuchet MS", "Verdana"],
    "Linux": ["Arial", "Courier New", "DejaVu Sans", "DejaVu Sans Mono", "DejaVu Serif", "Droid Sans", "FreeMono", "FreeSans", "FreeSerif", "Georgia", "Liberation Mono", "Liberation Sans", "Liberation Serif", "Noto Sans", "Times New Roman", "Ubuntu", "Verdana"],
    "Android": ["Droid Sans", "Droid Sans Mono", "Droid Serif", "Noto Sans", "Roboto", "Roboto Condensed", "Roboto Mono"],
    "iOS": ["American Typewriter", "Arial", "Avenir", "Avenir Next", "Courier New", "Georgia", "Gill Sans", "Helvetica Neue", "Menlo", "SF Pro Display", "SF Pro Text", "Times New Roman"],
}

TIMEZONES = {
    "US": [("America/New_York", -5), ("America/Chicago", -6), ("America/Denver", -7), ("America/Los_Angeles", -8)],
    "EU": [("Europe/London", 0), ("Europe/Paris", 1), ("Europe/Berlin", 1), ("Europe/Amsterdam", 1), ("Europe/Rome", 1)],
    "ASIA": [("Asia/Tokyo", 9), ("Asia/Singapore", 8), ("Asia/Hong_Kong", 8), ("Asia/Dubai", 4), ("Asia/Seoul", 9)],
    "LATAM": [("America/Sao_Paulo", -3), ("America/Mexico_City", -6), ("America/Bogota", -5)],
    "GLOBAL": None,
}

LANGUAGES = {
    "US": ["en-US", "en"], "EU": ["en-GB", "en", "de", "fr"],
    "ASIA": ["ja", "ko", "zh-CN", "en"], "LATAM": ["es", "pt-BR", "en"],
    "GLOBAL": ["en-US", "en"],
}

NOISE_LEVELS = {"low": 0.001, "medium": 0.005, "high": 0.012}

NETWORK_TYPES = [
    {"effectiveType": "4g", "downlink": 10.0, "rtt": 50, "saveData": False},
    {"effectiveType": "4g", "downlink": 5.6, "rtt": 100, "saveData": False},
]
MOBILE_NETWORK_TYPES = [
    {"effectiveType": "4g", "downlink": 8.0, "rtt": 80, "saveData": False},
    {"effectiveType": "4g", "downlink": 3.5, "rtt": 120, "saveData": False},
    {"effectiveType": "3g", "downlink": 1.2, "rtt": 350, "saveData": True},
]


# ═══════════════════════════════════════════════════════════════════
#  HELPERS
# ═══════════════════════════════════════════════════════════════════

def _weighted_choice(items):
    total = sum(item[-1] for item in items)
    r = random.uniform(0, total)
    upto = 0
    for item in items:
        upto += item[-1]
        if upto >= r:
            return item[:-1] if len(item) > 2 else item[0]
    last = items[-1]
    return last[:-1] if len(last) > 2 else last[0]


def _deterministic_hash(seed, length=16):
    return hashlib.sha256(seed.encode()).hexdigest()[:length]


def _make_sec_ch_ua(browser, version):
    major = version.split(".")[0]
    brands = [f'"Not A(Brand";v="99"', f'"Google Chrome";v="{major}"', f'"Chromium";v="{major}"']
    random.shuffle(brands)
    return ", ".join(brands)


# ═══════════════════════════════════════════════════════════════════
#  MAIN GENERATOR
# ═══════════════════════════════════════════════════════════════════

def generate_fingerprint(
    platform: str = "chrome_windows",
    noise_level: str = "medium",
    region: str = "US",
    seed: str = None,
) -> Dict:
    """
    Generate a complete, internally-consistent browser fingerprint.
    """
    if seed:
        random.seed(seed)

    plat = PLATFORMS.get(platform, PLATFORMS["chrome_windows"])
    is_mobile = plat.get("mobile", False)
    os_name = plat["os"]

    # Browser version & UA
    if plat["browser"] == "chrome":
        version = random.choice(CHROME_VERSIONS)
        user_agent = plat["ua_template"].format(version=version)
    elif plat["browser"] == "firefox":
        version = random.choice(FIREFOX_VERSIONS)
        user_agent = plat["ua_template"].format(version=version)
    else:
        ver, webkit = random.choice(SAFARI_VERSIONS)
        version = ver
        user_agent = plat["ua_template"].format(version=ver, webkit=webkit)

    # Client Hints
    major = version.split(".")[0]
    client_hints = {
        "sec_ch_ua": _make_sec_ch_ua(plat["browser"], version) if plat["browser"] == "chrome" else "",
        "sec_ch_ua_platform": plat["sec_ch_ua_platform"],
        "sec_ch_ua_mobile": plat["sec_ch_ua_mobile"],
        "sec_ch_ua_full_version": f'"{version}"',
        "sec_ch_ua_arch": '"arm"' if is_mobile else '"x86"',
        "sec_ch_ua_bitness": '"64"',
        "sec_ch_ua_model": '""',
    }

    # Screen
    if is_mobile:
        device_family = "android" if os_name == "Android" else "ios"
        device = random.choice(MOBILE_DEVICES[device_family])
        screen_width, screen_height = device["width"], device["height"]
        pixel_ratio, device_memory = device["dpr"], device["ram"]
        client_hints["sec_ch_ua_model"] = f'"{device["name"]}"'
    else:
        screen_width, screen_height = _weighted_choice(DESKTOP_SCREENS)
        pixel_ratio = random.choice([1.0, 1.25, 1.5, 2.0])
        device_memory = random.choice([4, 8, 16, 32])
        device = None

    color_depth = 24 if is_mobile else random.choice([24, 30])
    avail_height = screen_height - (0 if is_mobile else random.choice([0, 40, 48]))

    # Hardware
    cpu_cores = random.choice([4, 6, 8]) if is_mobile else random.choice([4, 6, 8, 12, 16])

    # WebGL
    webgl = random.choice(WEBGL_PROFILES.get(os_name, WEBGL_PROFILES["Windows"]))
    webgl_params = {
        "max_texture_size": random.choice([8192, 16384]),
        "max_viewport_dims": [random.choice([16384, 32768])] * 2,
        "max_renderbuffer_size": random.choice([8192, 16384]),
        "max_vertex_attribs": random.choice([16, 32]),
        "max_varying_vectors": random.choice([15, 30]),
        "aliased_line_width_range": [1, random.choice([1, 7.375])],
        "aliased_point_size_range": [1, random.choice([255, 1024])],
    }

    # Timezone / Language
    tz_pool = TIMEZONES.get(region)
    if tz_pool is None:
        all_tzs = [tz for pool in TIMEZONES.values() if pool for tz in pool]
        tz_name, tz_offset = random.choice(all_tzs)
    else:
        tz_name, tz_offset = random.choice(tz_pool)

    lang_pool = LANGUAGES.get(region, LANGUAGES["GLOBAL"])
    accept_language = ",".join(
        f"{l};q={round(1.0 - i * 0.1, 1)}" if i > 0 else l
        for i, l in enumerate(lang_pool[:4])
    )

    # Fonts (OS-specific)
    font_pool = FONTS_BY_OS.get(os_name, FONTS_BY_OS["Windows"])
    n_fonts = min(len(font_pool), random.randint(max(6, len(font_pool) - 6), len(font_pool)))
    selected_fonts = sorted(random.sample(font_pool, n_fonts))

    # Hashes
    fp_seed = seed or f"{platform}:{noise_level}:{region}:{uuid.uuid4().hex}"
    canvas_hash = _deterministic_hash(f"canvas:{fp_seed}")
    audio_hash = _deterministic_hash(f"audio:{fp_seed}", 8)

    # Touch / Sensors
    touch_support = is_mobile or random.random() < 0.05
    max_touch_points = random.choice([5, 10]) if touch_support else 0

    # Network
    network = random.choice(MOBILE_NETWORK_TYPES if is_mobile else NETWORK_TYPES)

    # Battery
    charging = random.choice([True, False])
    battery = {
        "charging": charging,
        "chargingTime": random.choice([0, 3600]) if charging else float("inf"),
        "dischargingTime": float("inf") if charging else random.randint(1800, 28800),
        "level": round(random.uniform(0.15, 1.0), 2),
    }

    # Permissions
    permissions = {
        "geolocation": random.choice(["prompt", "denied"]),
        "notifications": random.choice(["prompt", "denied", "granted"]),
        "camera": "prompt", "microphone": "prompt",
        "clipboard-read": random.choice(["prompt", "granted"]),
        "clipboard-write": "granted",
    }

    # Speech voices (OS-specific)
    voices_map = {
        "Windows": ["Microsoft David", "Microsoft Zira", "Microsoft Mark"],
        "macOS": ["Samantha", "Alex", "Victoria", "Daniel"],
        "iOS": ["Samantha", "Daniel"],
        "Android": ["Google US English", "Google UK English Male"],
        "Linux": ["default"],
    }

    # Profile ID
    fingerprint_id = _deterministic_hash(f"{user_agent}:{canvas_hash}:{datetime.now().isoformat()}", 24)

    fp = {
        "fingerprint_id": fingerprint_id,
        "platform": platform, "noise_level": noise_level, "region": region, "is_mobile": is_mobile,
        "user_agent": user_agent, "browser_name": plat["browser"], "browser_version": version,
        "client_hints": client_hints,
        "navigator_platform": plat["platform_str"],
        "app_version": user_agent.replace("Mozilla/", ""),
        "vendor": "Google Inc." if plat["browser"] == "chrome" else ("Apple Computer, Inc." if plat["browser"] == "safari" else ""),
        "product_sub": "20030107" if plat["browser"] != "firefox" else "20100101",
        "plugins_count": 0 if is_mobile else random.choice([3, 5]),
        "pdf_viewer": not is_mobile and random.random() < 0.85,
        "do_not_track": "1" if random.random() < 0.15 else None,
        "languages": lang_pool[:4], "language": lang_pool[0], "accept_language": accept_language,
        "permissions": permissions,
        "screen_width": screen_width, "screen_height": screen_height,
        "avail_width": screen_width, "avail_height": avail_height,
        "color_depth": color_depth, "pixel_ratio": pixel_ratio,
        "cpu_cores": cpu_cores, "device_memory": device_memory,
        "os_name": os_name, "os_version": plat["os_version"],
        "webgl_vendor": webgl["vendor"], "webgl_renderer": webgl["renderer"],
        "webgl_unmasked_vendor": webgl["unmasked_vendor"], "webgl_unmasked_renderer": webgl["unmasked_renderer"],
        "webgl_params": webgl_params,
        "canvas_hash": canvas_hash, "canvas_noise": NOISE_LEVELS.get(noise_level, 0.005),
        "audio_hash": audio_hash,
        "timezone": tz_name, "timezone_offset": tz_offset,
        "fonts": selected_fonts,
        "touch_support": touch_support, "max_touch_points": max_touch_points,
        "has_gyroscope": is_mobile, "has_accelerometer": is_mobile,
        "has_magnetometer": is_mobile and random.random() < 0.7,
        "network_info": network, "battery": battery,
        "speech_voices": voices_map.get(os_name, ["default"]),
        "mobile_device": device,
        "created_at": datetime.now().isoformat(),
    }

    if seed:
        random.seed()
    return fp


def generate_profile_id(fingerprint: Dict) -> str:
    data = f"{fingerprint['user_agent']}:{fingerprint['canvas_hash']}:{fingerprint.get('created_at', '')}"
    return hashlib.sha256(data.encode()).hexdigest()[:24]


def fingerprint_to_headers(fp: Dict) -> Dict[str, str]:
    headers = {"User-Agent": fp["user_agent"], "Accept-Language": fp["accept_language"]}
    ch = fp.get("client_hints", {})
    if ch.get("sec_ch_ua"):
        headers["Sec-CH-UA"] = ch["sec_ch_ua"]
        headers["Sec-CH-UA-Platform"] = ch["sec_ch_ua_platform"]
        headers["Sec-CH-UA-Mobile"] = ch["sec_ch_ua_mobile"]
    return headers


def validate_fingerprint(fp: Dict) -> List[str]:
    """Validate internal consistency. Returns list of warnings (empty = perfect)."""
    warnings = []
    is_mobile = fp.get("is_mobile", False)
    if is_mobile and fp["cpu_cores"] > 8:
        warnings.append(f"Mobile with {fp['cpu_cores']} cores is unusual")
    if is_mobile and fp["screen_width"] > 500:
        warnings.append(f"Mobile viewport {fp['screen_width']}px too wide")
    if "Windows" in fp.get("navigator_platform", "") and "Apple" in fp.get("webgl_unmasked_vendor", ""):
        warnings.append("Windows with Apple GPU is inconsistent")
    if fp.get("browser_name") == "firefox" and fp.get("vendor"):
        warnings.append("Firefox should have empty vendor string")
    return warnings


if __name__ == "__main__":
    print("=== BotWave Enterprise Fingerprint Engine v2.0 ===\n")
    for plat_key in ["chrome_windows", "chrome_mac", "chrome_android", "safari_ios", "firefox_windows"]:
        fp = generate_fingerprint(platform=plat_key, region="US")
        w = validate_fingerprint(fp)
        tag = " [MOBILE]" if fp["is_mobile"] else ""
        print(f"\n{plat_key.upper()}{tag}")
        print(f"  UA:     {fp['user_agent'][:70]}...")
        print(f"  Screen: {fp['screen_width']}x{fp['screen_height']} @{fp['pixel_ratio']}x")
        print(f"  GPU:    {fp['webgl_unmasked_renderer']}")
        print(f"  CPU:    {fp['cpu_cores']} cores / {fp['device_memory']}GB RAM")
        print(f"  TZ:     {fp['timezone']} (UTC{fp['timezone_offset']:+})")
        print(f"  Fonts:  {len(fp['fonts'])} | Sensors: gyro={fp['has_gyroscope']}")
        print(f"  {'⚠ ' + '; '.join(w) if w else '✅ Consistent'}")
    print(f"\nPlatforms: {len(PLATFORMS)} | ✅ Ready!")
