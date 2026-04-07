#!/usr/bin/env python3
"""
BotWave Browser - Proxy Manager
Manages proxy rotation, health checks, and assignment to profiles.
"""

import json
import random
import time
from pathlib import Path
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict, field
from enum import Enum


class ProxyProtocol(str, Enum):
    HTTP = "http"
    HTTPS = "https"
    SOCKS5 = "socks5"


@dataclass
class ProxyEntry:
    """A single proxy configuration."""
    url: str
    protocol: ProxyProtocol = ProxyProtocol.HTTP
    country: str = "US"
    label: str = ""
    username: Optional[str] = None
    password: Optional[str] = None
    last_used: Optional[float] = None
    fail_count: int = 0
    success_count: int = 0
    avg_latency_ms: float = 0.0
    active: bool = True

    @property
    def server_url(self) -> str:
        """Build the full proxy URL with auth if needed."""
        if self.username and self.password:
            # Insert credentials into URL
            proto, rest = self.url.split("://", 1) if "://" in self.url else (self.protocol.value, self.url)
            return f"{proto}://{self.username}:{self.password}@{rest}"
        if "://" not in self.url:
            return f"{self.protocol.value}://{self.url}"
        return self.url

    @property
    def health_score(self) -> float:
        """0.0 to 1.0 score based on success rate and latency."""
        total = self.success_count + self.fail_count
        if total == 0:
            return 0.5  # Unknown — neutral score
        success_rate = self.success_count / total
        # Penalise high latency (>5s is bad)
        latency_penalty = min(self.avg_latency_ms / 5000.0, 1.0)
        return max(0.0, success_rate - latency_penalty * 0.3)

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["protocol"] = self.protocol.value
        return d

    @classmethod
    def from_dict(cls, d: Dict) -> "ProxyEntry":
        d["protocol"] = ProxyProtocol(d.get("protocol", "http"))
        return cls(**d)


class ProxyManager:
    """
    Manages a pool of proxies with rotation strategies.

    Usage:
        pm = ProxyManager()
        pm.add_proxy("http://1.2.3.4:8080", country="US", label="datacenter-1")
        proxy = pm.get_proxy(country="US")  # returns best available proxy
    """

    def __init__(self, config_path: str = None):
        if config_path is None:
            config_path = Path(__file__).parent.parent / "proxies.json"
        self.config_path = Path(config_path)
        self.proxies: List[ProxyEntry] = []
        self._load()

    # ── Persistence ──────────────────────────────────────────────

    def _load(self):
        """Load proxies from disk."""
        if self.config_path.exists():
            with open(self.config_path, "r") as f:
                data = json.load(f)
            self.proxies = [ProxyEntry.from_dict(p) for p in data]

    def _save(self):
        """Persist proxies to disk."""
        with open(self.config_path, "w") as f:
            json.dump([p.to_dict() for p in self.proxies], f, indent=2)

    # ── CRUD ─────────────────────────────────────────────────────

    def add_proxy(
        self,
        url: str,
        protocol: str = "http",
        country: str = "US",
        label: str = "",
        username: str = None,
        password: str = None,
    ) -> ProxyEntry:
        """Add a proxy to the pool."""
        entry = ProxyEntry(
            url=url,
            protocol=ProxyProtocol(protocol),
            country=country,
            label=label,
            username=username,
            password=password,
        )
        self.proxies.append(entry)
        self._save()
        return entry

    def remove_proxy(self, url: str) -> bool:
        """Remove a proxy by URL."""
        before = len(self.proxies)
        self.proxies = [p for p in self.proxies if p.url != url]
        removed = len(self.proxies) < before
        if removed:
            self._save()
        return removed

    def list_proxies(self, country: str = None, active_only: bool = True) -> List[Dict]:
        """List proxies, optionally filtered."""
        results = self.proxies
        if active_only:
            results = [p for p in results if p.active]
        if country:
            results = [p for p in results if p.country.upper() == country.upper()]
        return [p.to_dict() for p in results]

    # ── Selection strategies ─────────────────────────────────────

    def get_proxy(self, country: str = None, strategy: str = "best") -> Optional[str]:
        """
        Get a proxy URL using the chosen strategy.

        Args:
            country: Filter by country code
            strategy: "best" (highest health score), "random", "round_robin"

        Returns:
            Full proxy URL string or None
        """
        pool = [p for p in self.proxies if p.active]
        if country:
            pool = [p for p in pool if p.country.upper() == country.upper()]
        if not pool:
            return None

        if strategy == "random":
            chosen = random.choice(pool)
        elif strategy == "round_robin":
            # Pick the least-recently-used proxy
            pool.sort(key=lambda p: p.last_used or 0)
            chosen = pool[0]
        else:  # "best"
            pool.sort(key=lambda p: p.health_score, reverse=True)
            chosen = pool[0]

        chosen.last_used = time.time()
        self._save()
        return chosen.server_url

    # ── Health tracking ──────────────────────────────────────────

    def report_success(self, url: str, latency_ms: float = 0):
        """Record a successful request through a proxy."""
        for p in self.proxies:
            if p.url == url or p.server_url == url:
                p.success_count += 1
                if latency_ms > 0:
                    total = p.success_count + p.fail_count
                    p.avg_latency_ms = (p.avg_latency_ms * (total - 1) + latency_ms) / total
                self._save()
                return

    def report_failure(self, url: str):
        """Record a failed request; auto-disable after 5 consecutive failures."""
        for p in self.proxies:
            if p.url == url or p.server_url == url:
                p.fail_count += 1
                # Auto-disable if health is very bad
                if p.fail_count >= 5 and p.health_score < 0.2:
                    p.active = False
                self._save()
                return

    def reset_stats(self, url: str = None):
        """Reset health stats for one or all proxies."""
        targets = self.proxies if url is None else [p for p in self.proxies if p.url == url]
        for p in targets:
            p.fail_count = 0
            p.success_count = 0
            p.avg_latency_ms = 0.0
            p.active = True
        self._save()


# ── CLI test ─────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=== BotWave Proxy Manager ===\n")

    pm = ProxyManager(config_path="/tmp/botwave_proxies_test.json")

    pm.add_proxy("1.2.3.4:8080", country="US", label="datacenter-1")
    pm.add_proxy("5.6.7.8:3128", country="EU", label="residential-1", protocol="socks5")
    pm.add_proxy("9.10.11.12:8080", country="US", label="datacenter-2", username="user", password="pass")

    print("All proxies:")
    for p in pm.list_proxies():
        print(f"  [{p['country']}] {p['url']} — {p['label']}")

    print(f"\nBest US proxy: {pm.get_proxy(country='US', strategy='best')}")
    print(f"Random proxy:  {pm.get_proxy(strategy='random')}")

    # Simulate health tracking
    pm.report_success("1.2.3.4:8080", latency_ms=120)
    pm.report_success("1.2.3.4:8080", latency_ms=95)
    pm.report_failure("5.6.7.8:3128")

    print(f"\nAfter health reports, best proxy: {pm.get_proxy(strategy='best')}")
    print("\n✅ Proxy manager ready!")
