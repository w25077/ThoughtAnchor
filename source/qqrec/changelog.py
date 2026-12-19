# -*- coding: utf-8 -*-
"""Update announcements bundled with the app (no network required)."""
from __future__ import annotations

CHANGELOG = [
    {
        "version": "1.2.1",
        "date": "2026-12-19",
        "title": "修复部分 QQ 版本取不到数据库密钥",
        "notes": [
            "修复部分 QQ 版本抓取时提示「无法获取数据库密钥」、所有库密钥都取不到的问题。",
            "密钥提取不再只依赖特定 QQ 版本的内存结构：优先用原来的快速方式，失败后自动改用 QQ 内存中的数据库口令推导各库密钥。",
            "自动优先扫描已登录的 QQ 主进程，并新增更明确的失败诊断日志，方便定位权限或登录状态问题。",
            "密钥仍会缓存到本机，之后即使 QQ 没有运行也可用缓存读取本地数据库；已有数据与配置不受影响。",
        ],
    },
    {
        "version": "1.2.0",
        "date": "2026-12-19",
        "title": "其他人的锚点",
        "notes": [
            "新增「其他人的锚点」：可以把 QQ 好友或群聊成员添加为锚点，不再只记录关于自己的消息。",
            "添加弹窗里可以直接浏览 QQ 好友和群聊成员，支持按昵称、备注或 QQ 号搜索。",
            "每个添加的人都可以单独编辑锚点规则：TA 发出的消息、别人 @ TA、回复 / 引用 TA、正文含 TA 的 QQ 号、关键词和 @全体成员。",
            "记录时间线新增「他人发言 / 他人被@ / 回复他人 / 提到他人QQ号 / 他人关键词」等原因筛选。",
            "每个人的规则独立保存、可随时修改或移除；保存后下次抓取生效。",
        ],
    },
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
