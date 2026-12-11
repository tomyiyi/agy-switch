#!/usr/bin/env python3
"""版本一致性守卫：防止 build.sh / Models.swift / CHANGELOG / README / DESIGN 五处版本号再次漂移。

用法:
    python3 scripts/check_version_consistency.py            # 校验，不一致则退出码 1
    python3 scripts/check_version_consistency.py --fix-changelog-header

退出码: 0 一致 / 1 不一致 / 2 无法定位某个锚点（说明文件结构被改动，需人工确认）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ANCHORS = {
    "build.sh (APP_VERSION)": (ROOT / "build.sh", r'^APP_VERSION="([\d.]+)"'),
    "macos/Sources/Models.swift (fallback)": (
        ROOT / "macos/Sources/Models.swift",
        r'let APP_VERSION: String = .*?\?\?\s*"([\d.]+)"',
    ),
    "CHANGELOG.md (首个版本条目)": (ROOT / "CHANGELOG.md", r"^## v([\d.]+)"),
    "README.md (Version 徽章)": (ROOT / "README.md", r"badge/version-v([\d.]+)-"),
    "DESIGN.md (标题)": (ROOT / "DESIGN.md", r"^# .*?\(v([\d.]+)\)"),
}


def extract(path: Path, pattern: str) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.search(pattern, line, re.MULTILINE)
        if m:
            return m.group(1).strip()
    return None


def main() -> int:
    found: dict[str, str | None] = {}
    missing: list[str] = []
    for name, (path, pattern) in ANCHORS.items():
        value = extract(path, pattern)
        found[name] = value
        if value is None:
            missing.append(name)

    width = max(len(k) for k in found)
    for name, value in found.items():
        print(f"  {name.ljust(width)} : {value if value else '❌ 未找到'}")

    if missing:
        print(f"\n❌ 无法定位版本锚点: {', '.join(missing)}")
        print("   文件结构可能已改动，请人工确认后再放行。")
        return 2

    values = {v for v in found.values() if v}
    if len(values) == 1:
        print(f"\n✅ 版本一致性通过: v{values.pop()}")
        return 0

    print("\n❌ 版本号漂移，必须统一为同一版本：")
    for name, value in found.items():
        print(f"   - {name}: {value}")
    print("\n修复建议：以 build.sh 的 APP_VERSION 为准，同步其余四处。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
