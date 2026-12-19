# -*- coding: utf-8 -*-
"""Update announcements bundled with the app (no network required)."""
from __future__ import annotations

CHANGELOG = [
    {
        "version": "1.1.0",
        "date": "2026-12-19",
        "title": "应用内更新、GitHub 发布与全新品牌",
        "notes": [
            "新增应用内检查更新：发现新版本时弹窗提示，可一键下载并自动替换、重启。",
            "设置 → 账号与数据 新增「版本更新」，可随时手动检查更新，并直达 GitHub 仓库。",
            "设置中新增「为项目点个 Star 吧」入口。",
            "每个新版本第一次启动时，自动弹出本次更新公告。",
            "项目更名为「思绪锚点 / ThoughtAnchor」，启用新的「气泡锚」应用图标。",
            "修复 QQ 数据库快照失败：先复制主库与 WAL 再解密；WAL 异常时自动回退到主库快照。",
        ],
    },
    {
        "version": "1.0.1",
        "date": "2026-12-19",
        "title": "修复 QQ 数据库快照失败",
        "notes": [
            "修复 QQ 运行过程中构建数据库快照失败（database disk image is malformed）的问题。",
            "先复制主数据库与 WAL 成稳定副本再解密；WAL 异常时自动回退到主数据库快照。",
        ],
    },
    {
        "version": "1.0.0",
        "date": "2026-12-19",
        "title": "思绪锚点首个版本",
        "notes": [
            "项目更名为「思绪锚点 / ThoughtAnchor」。",
            "QQ 聊天锚点记录、上下文回看与 AI 个人画像。",
        ],
    },
]


def entry_for(version: str) -> dict:
    for item in CHANGELOG:
        if str(item.get("version")) == str(version):
            return {
                "version": item["version"],
                "date": item.get("date") or "",
                "title": item.get("title") or "更新公告",
                "notes": list(item.get("notes") or []),
            }
    return {"version": str(version), "date": "", "title": "更新公告", "notes": ["若干问题修复与体验调整。"]}
