#!/usr/bin/env python3
"""
BotWave Browser - Enterprise Profile Manager v2.0

Features:
 - Full CRUD for browser profiles
 - Bulk profile creation
 - Cookie persistence per-profile
 - Profile tagging, searching, filtering
 - Team management with role-based access
 - Cloud sync (pluggable backend)
 - Import / Export for backup and transfer
"""

import json
import os
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Callable
from datetime import datetime

from fingerprint import generate_fingerprint, generate_profile_id


# ═══════════════════════════════════════════════════════════════════
#  TEAM / ROLES
# ═══════════════════════════════════════════════════════════════════

class Role:
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"

    PERMISSIONS = {
        "owner":  {"create", "read", "update", "delete", "launch", "manage_team", "export", "import", "bulk_create"},
        "admin":  {"create", "read", "update", "delete", "launch", "export", "import", "bulk_create"},
        "member": {"create", "read", "update", "launch", "export"},
        "viewer": {"read"},
    }

    @classmethod
    def can(cls, role: str, action: str) -> bool:
        return action in cls.PERMISSIONS.get(role, set())


# ═══════════════════════════════════════════════════════════════════
#  CLOUD SYNC INTERFACE
# ═══════════════════════════════════════════════════════════════════

class CloudSyncBackend:
    """
    Abstract cloud sync interface.
    Subclass this for S3, GCS, Supabase, etc.
    """

    async def upload_profile(self, profile_id: str, data: Dict) -> bool:
        raise NotImplementedError

    async def download_profile(self, profile_id: str) -> Optional[Dict]:
        raise NotImplementedError

    async def list_remote_profiles(self) -> List[str]:
        raise NotImplementedError

    async def delete_remote_profile(self, profile_id: str) -> bool:
        raise NotImplementedError


class LocalSyncBackend(CloudSyncBackend):
    """Local filesystem 'cloud' sync for development."""

    def __init__(self, sync_dir: str = None):
        self.sync_dir = Path(sync_dir or "/tmp/botwave_cloud_sync")
        self.sync_dir.mkdir(parents=True, exist_ok=True)

    async def upload_profile(self, profile_id: str, data: Dict) -> bool:
        path = self.sync_dir / f"{profile_id}.json"
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        return True

    async def download_profile(self, profile_id: str) -> Optional[Dict]:
        path = self.sync_dir / f"{profile_id}.json"
        if not path.exists():
            return None
        with open(path, "r") as f:
            return json.load(f)

    async def list_remote_profiles(self) -> List[str]:
        return [p.stem for p in self.sync_dir.glob("*.json")]

    async def delete_remote_profile(self, profile_id: str) -> bool:
        path = self.sync_dir / f"{profile_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False


# ═══════════════════════════════════════════════════════════════════
#  PROFILE MANAGER
# ═══════════════════════════════════════════════════════════════════

class ProfileManager:
    """
    Enterprise profile management with team support and cloud sync.
    """

    def __init__(self, base_dir: str = None, cloud_backend: CloudSyncBackend = None):
        if base_dir is None:
            base_dir = Path(__file__).parent.parent
        self.base_dir = Path(base_dir)
        self.profiles_dir = self.base_dir / "profiles"
        self.cookies_dir = self.base_dir / "cookies"
        self.team_file = self.base_dir / "team.json"

        self.profiles_dir.mkdir(exist_ok=True)
        self.cookies_dir.mkdir(exist_ok=True)

        self.cloud = cloud_backend
        self._team = self._load_team()

    # ── Team management ──────────────────────────────────────────

    def _load_team(self) -> Dict:
        if self.team_file.exists():
            with open(self.team_file, "r") as f:
                return json.load(f)
        return {"members": {}, "created_at": datetime.now().isoformat()}

    def _save_team(self):
        with open(self.team_file, "w") as f:
            json.dump(self._team, f, indent=2)

    def add_team_member(self, user_id: str, role: str = Role.MEMBER, name: str = ""):
        self._team["members"][user_id] = {
            "role": role, "name": name,
            "added_at": datetime.now().isoformat(),
        }
        self._save_team()

    def remove_team_member(self, user_id: str):
        self._team["members"].pop(user_id, None)
        self._save_team()

    def get_team(self) -> Dict:
        return self._team

    def check_permission(self, user_id: str, action: str) -> bool:
        member = self._team["members"].get(user_id)
        if not member:
            return True  # No team configured → allow all
        return Role.can(member["role"], action)

    # ── Profile CRUD ─────────────────────────────────────────────

    def create_profile(
        self,
        name: str,
        platform: str = "chrome_windows",
        noise_level: str = "medium",
        region: str = "US",
        proxy: Optional[str] = None,
        tags: Optional[List[str]] = None,
        notes: str = "",
        group: str = "",
    ) -> Dict:
        """Create a new browser profile."""
        fingerprint = generate_fingerprint(
            platform=platform, noise_level=noise_level, region=region,
        )
        profile_id = generate_profile_id(fingerprint)

        profile = {
            "profile_id": profile_id,
            "name": name,
            "fingerprint": fingerprint,
            "proxy": proxy,
            "tags": tags or [],
            "notes": notes,
            "group": group,
            "cookies_file": f"{profile_id}.json",
            "created_at": datetime.now().isoformat(),
            "last_used": None,
            "usage_count": 0,
            "warmed": False,
            "status": "ready",  # ready / active / suspended
        }

        self.save_profile(profile)
        return profile

    def bulk_create_profiles(
        self,
        count: int,
        name_prefix: str = "Profile",
        platform: str = "chrome_windows",
        noise_level: str = "medium",
        region: str = "US",
        tags: Optional[List[str]] = None,
        group: str = "",
    ) -> List[Dict]:
        """Create multiple profiles at once."""
        profiles = []
        for i in range(count):
            p = self.create_profile(
                name=f"{name_prefix} #{i + 1}",
                platform=platform,
                noise_level=noise_level,
                region=region,
                tags=tags,
                group=group,
            )
            profiles.append(p)
        return profiles

    def save_profile(self, profile: Dict) -> str:
        path = self.profiles_dir / f"{profile['profile_id']}.json"
        with open(path, "w") as f:
            json.dump(profile, f, indent=2)
        return profile["profile_id"]

    def load_profile(self, profile_id: str) -> Optional[Dict]:
        path = self.profiles_dir / f"{profile_id}.json"
        if not path.exists():
            return None
        with open(path, "r") as f:
            return json.load(f)

    def delete_profile(self, profile_id: str) -> bool:
        profile_path = self.profiles_dir / f"{profile_id}.json"
        cookies_path = self.cookies_dir / f"{profile_id}.json"
        deleted = False
        if profile_path.exists():
            profile_path.unlink()
            deleted = True
        if cookies_path.exists():
            cookies_path.unlink()
        return deleted

    def list_profiles(
        self,
        tag: str = None,
        group: str = None,
        platform: str = None,
        region: str = None,
        status: str = None,
    ) -> List[Dict]:
        """List profiles with optional filters."""
        profiles = []
        for pf in self.profiles_dir.glob("*.json"):
            with open(pf, "r") as f:
                profile = json.load(f)
            fp = profile.get("fingerprint", {})

            # Apply filters
            if tag and tag not in profile.get("tags", []):
                continue
            if group and profile.get("group", "") != group:
                continue
            if platform and fp.get("platform", "") != platform:
                continue
            if region and fp.get("region", "") != region:
                continue
            if status and profile.get("status", "ready") != status:
                continue

            profiles.append({
                "profile_id": profile["profile_id"],
                "name": profile["name"],
                "platform": fp.get("platform", "unknown"),
                "region": fp.get("region", "US"),
                "is_mobile": fp.get("is_mobile", False),
                "tags": profile.get("tags", []),
                "group": profile.get("group", ""),
                "notes": profile.get("notes", ""),
                "status": profile.get("status", "ready"),
                "warmed": profile.get("warmed", False),
                "created_at": profile["created_at"],
                "last_used": profile.get("last_used"),
                "usage_count": profile.get("usage_count", 0),
            })
        return sorted(profiles, key=lambda p: p.get("created_at", ""), reverse=True)

    def update_profile(self, profile_id: str, updates: Dict) -> Optional[Dict]:
        profile = self.load_profile(profile_id)
        if not profile:
            return None
        for key, value in updates.items():
            if key in ("profile_id", "created_at"):
                continue
            profile[key] = value
        self.save_profile(profile)
        return profile

    def touch_profile(self, profile_id: str):
        """Mark as used."""
        profile = self.load_profile(profile_id)
        if profile:
            profile["last_used"] = datetime.now().isoformat()
            profile["usage_count"] = profile.get("usage_count", 0) + 1
            self.save_profile(profile)

    def set_profile_status(self, profile_id: str, status: str):
        """Set status: ready / active / suspended."""
        self.update_profile(profile_id, {"status": status})

    def mark_warmed(self, profile_id: str):
        """Mark profile as warmed (cookies built)."""
        self.update_profile(profile_id, {"warmed": True})

    # ── Cookie management ────────────────────────────────────────

    def save_cookies(self, profile_id: str, cookies: List[Dict]) -> str:
        path = self.cookies_dir / f"{profile_id}.json"
        with open(path, "w") as f:
            json.dump(cookies, f, indent=2)
        return str(path)

    def load_cookies(self, profile_id: str) -> List[Dict]:
        path = self.cookies_dir / f"{profile_id}.json"
        if not path.exists():
            return []
        with open(path, "r") as f:
            return json.load(f)

    def clear_cookies(self, profile_id: str):
        path = self.cookies_dir / f"{profile_id}.json"
        if path.exists():
            path.unlink()

    # ── Import / Export ──────────────────────────────────────────

    def export_profile(self, profile_id: str) -> Optional[Dict]:
        profile = self.load_profile(profile_id)
        if not profile:
            return None
        profile["cookies"] = self.load_cookies(profile_id)
        return profile

    def import_profile(self, export_data: Dict) -> str:
        cookies = export_data.pop("cookies", [])
        new_id = generate_profile_id(export_data["fingerprint"])
        export_data["profile_id"] = new_id
        export_data["created_at"] = datetime.now().isoformat()
        export_data["last_used"] = None
        export_data["usage_count"] = 0
        self.save_profile(export_data)
        if cookies:
            self.save_cookies(new_id, cookies)
        return new_id

    def export_all(self) -> List[Dict]:
        """Export every profile (for full backup)."""
        results = []
        for pf in self.profiles_dir.glob("*.json"):
            pid = pf.stem
            results.append(self.export_profile(pid))
        return [r for r in results if r]

    # ── Search ───────────────────────────────────────────────────

    def search_profiles(self, query: str) -> List[Dict]:
        query = query.lower()
        results = []
        for profile in self.list_profiles():
            if (query in profile["name"].lower()
                or any(query in t.lower() for t in profile.get("tags", []))
                or query in profile.get("group", "").lower()
                or query in profile.get("notes", "").lower()):
                results.append(profile)
        return results

    # ── Cloud sync ───────────────────────────────────────────────

    async def sync_to_cloud(self, profile_id: str = None):
        """Push profile(s) to cloud backend."""
        if not self.cloud:
            raise RuntimeError("No cloud backend configured")
        if profile_id:
            data = self.export_profile(profile_id)
            if data:
                await self.cloud.upload_profile(profile_id, data)
        else:
            for pf in self.profiles_dir.glob("*.json"):
                data = self.export_profile(pf.stem)
                if data:
                    await self.cloud.upload_profile(pf.stem, data)

    async def sync_from_cloud(self, profile_id: str = None):
        """Pull profile(s) from cloud backend."""
        if not self.cloud:
            raise RuntimeError("No cloud backend configured")
        if profile_id:
            data = await self.cloud.download_profile(profile_id)
            if data:
                self.import_profile(data)
        else:
            remote_ids = await self.cloud.list_remote_profiles()
            for pid in remote_ids:
                data = await self.cloud.download_profile(pid)
                if data:
                    self.import_profile(data)

    # ── Stats ────────────────────────────────────────────────────

    def stats(self) -> Dict:
        profiles = self.list_profiles()
        return {
            "total_profiles": len(profiles),
            "active_profiles": sum(1 for p in profiles if p.get("status") == "active"),
            "warmed_profiles": sum(1 for p in profiles if p.get("warmed")),
            "mobile_profiles": sum(1 for p in profiles if p.get("is_mobile")),
            "platforms": list(set(p["platform"] for p in profiles)),
            "regions": list(set(p["region"] for p in profiles)),
            "groups": list(set(p.get("group", "") for p in profiles if p.get("group"))),
            "total_sessions": sum(p.get("usage_count", 0) for p in profiles),
        }


# ═══════════════════════════════════════════════════════════════════
#  CLI TEST
# ═══════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=== BotWave Enterprise Profile Manager v2.0 ===\n")

    pm = ProfileManager()

    # Single profile
    p1 = pm.create_profile(
        name="Bug Bounty — Stripe", platform="chrome_windows",
        region="US", tags=["bugbounty", "hackerone"], group="security",
    )
    print(f"Created: {p1['name']} (ID: {p1['profile_id'][:12]}...)")

    # Mobile profile
    p2 = pm.create_profile(
        name="Mobile — Instagram", platform="chrome_android",
        region="US", tags=["social", "mobile"], group="marketing",
    )
    print(f"Created: {p2['name']} (mobile={p2['fingerprint']['is_mobile']})")

    # Bulk creation
    bulk = pm.bulk_create_profiles(
        count=5, name_prefix="E-Commerce EU",
        platform="firefox_windows", region="EU", tags=["ecommerce"],
        group="sales",
    )
    print(f"Bulk created: {len(bulk)} profiles")

    # Team
    pm.add_team_member("user_1", Role.ADMIN, "Alice")
    pm.add_team_member("user_2", Role.MEMBER, "Bob")
    pm.add_team_member("user_3", Role.VIEWER, "Charlie")
    print(f"\nTeam: {len(pm.get_team()['members'])} members")
    print(f"  Alice (admin) can delete? {pm.check_permission('user_1', 'delete')}")
    print(f"  Charlie (viewer) can launch? {pm.check_permission('user_3', 'launch')}")

    # Stats
    s = pm.stats()
    print(f"\nStats: {s['total_profiles']} profiles, {s['total_sessions']} sessions")
    print(f"  Platforms: {s['platforms']}")
    print(f"  Groups: {s['groups']}")

    # Search
    results = pm.search_profiles("mobile")
    print(f"\nSearch 'mobile': {len(results)} results")

    print("\n✅ Enterprise profile manager ready!")
