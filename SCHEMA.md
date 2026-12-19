# 思绪锚点（ThoughtAnchor）数据 Schema（v1）

数据目录：单文件 exe 在普通机器上默认使用 `%LOCALAPPDATA%\ThoughtAnchor\`；如果 exe 同级存在 `data\` 则使用便携模式；源码模式使用 `source\data\`。以下路径均相对于数据目录。

- SQLite 主库：`qq_thoughts.db`
- 导出文件：`exports\segments.jsonl`、`messages.jsonl`、`chats.json`、`manifest.json`
- 应用配置：`config.json`
- AI 配置（可选）：`state\ai_config.json`（保存到本机时包含 API Key）
- 密钥缓存：`state\db_keys.json`

## config.json（应用配置）

| 字段 | 说明 |
|---|---|
| account_uin | 要记录的 QQ 号；留空自动选择最近活跃账号目录 |
| qq_data_root | QQ 数据根目录；留空默认 `%USERPROFILE%\Documents\Tencent Files` |
| context_window | 锚点上下文条数（0–100，界面可调 0–50，默认 10）：每个锚点前后各取 N 条消息 |
| anchor_rules | 我的锚点规则：self_sent / at_me / reply_to_me / text_terms / keywords / at_me_names / include_at_all |
| other_anchors | 其他人的锚点用户列表；每项含 uin / uid / name / remark / nick / is_friend / group_count 以及独立的 rules（user_sent / at_user / reply_to_user / qq_mentioned / keywords / include_at_all） |
| schedule_time | 每日自动抓取时间（HH:mm） |
| timezone | 时区；留空使用系统时区 |
| onboarding_done | 是否已完成首次使用引导 |
| last_seen_version | 已显示过更新公告的版本 |
| skip_update_version | 自动更新弹窗中勾选「本次更新不再弹出」时跳过的版本 |
| log_level | 日志级别 |

## 表关系

    chats 1 ── N messages 1 ── N message_anchors
                     │
                     └── N segment_messages N ── 1 segments
    sync_state       记录每个会话的扫描水位
    runs             每次运行记录

## 表字段

### chats（会话）

| 字段 | 类型 | 说明 |
|---|---|---|
| chat_key | TEXT PK | `c2c:<peer_uid>` 或 `group:<群号>` |
| chat_type | TEXT | `c2c` 私聊 / `group` 群聊 |
| peer_uid | TEXT | 私聊对方 UID / 群号字符串 |
| peer_uin | INTEGER | 私聊对方 QQ 号 / 群号 |
| name | TEXT | 显示名（好友备注优先，其次昵称；群聊为群名） |
| remark | TEXT | 好友备注（若有） |
| self_message_count | INTEGER | 该会话中我发出的消息总数（全量） |
| anchor_count | INTEGER | 该会话中锚点消息数 |
| first_ts / last_ts | INTEGER | 会话最早/最晚消息时间（Unix 秒） |
| raw_chat_type | INTEGER | QQ 原始 40010 类型（1 普通私聊，100/103 特殊私聊等） |
| updated_at | TEXT | 更新时间（本地时区 ISO） |

### messages（只保存锚点 + 上下文消息）

| 字段 | 说明 |
|---|---|
| msg_uid | TEXT PK，格式 `nt:<QQ消息ID>` |
| raw_msg_id | QQ 消息表 `40001` |
| chat_key / chat_type / chat_name | 所属会话 |
| ts / ts_iso / day | Unix 秒 / 本地 ISO 时间 / 本地日期 `YYYY-MM-DD` |
| seq | QQ 消息序号 `40003`，与 ts 一起用于排序 |
| sender_uid / sender_uin / sender_name | 发送者 UID / QQ号 / 解析出的显示名 |
| is_me | 1=我发出的消息（按我的 UID 或 QQ 号判定） |
| kind | `text` / `image` / `file` / `voice` / `video` / `sticker` / `reply` / `card` / `call` / `poke` / `mixed` / `system` / `other` |
| text | 纯文本内容（含占位符；回复消息带 `[回复 名称: 引用]` 前缀） |
| reply_to_uin / reply_to_name / reply_to_uid / reply_to_msg_id | 被回复人信息 |
| reply_preview | 被引用消息的文本摘要 |
| is_anchor | 是否锚点 |
| anchor_reasons | JSON 数组：`self_sent`、`at_me`、`reply_to_me`、`qq_mentioned`、`text_mentioned`、`keyword_mentioned`、`at_all` |
| raw_type_1/2/3 | QQ 原始 `40011/40012/40013` 类型码 |
| first_seen_at / updated_at | 首次入库时间 / 最近更新时间 |

索引：`(chat_key, ts, seq)`、`is_anchor`、`ts`、`sender_uin`。

### message_anchors

`(msg_uid, reason)` 联合主键。与 `messages.is_anchor / anchor_reasons` 保持一致，方便前端按原因筛选（如只看别人 @ 我或回复我）。

### segments（上下文片段）

| 字段 | 说明 |
|---|---|
| segment_id | TEXT PK，由会话 + 首尾消息 UID 哈希得到 |
| chat_key / chat_type / chat_name | 所属会话 |
| start_ts / end_ts | 片段首尾消息时间（Unix 秒） |
| message_count / anchor_count | 片段内消息数 / 锚点数 |
| anchor_msg_uids | JSON 数组，片段内锚点的 msg_uid |
| updated_at | 更新时间 |

每个片段由若干锚点的「前后 N 条（默认 10）」窗口合并而来；重叠或相邻窗口自动合并。

### segment_messages

`(segment_id, msg_uid)` 主键，`position` 为片段内顺序（0 起），`is_anchor` 标记该位置是否锚点。

### sync_state

每个会话最近一次扫描到的 `last_ts / last_msg_id / message_count`。

### runs

每次运行记录：`run_id, started_at, finished_at, status, chats, anchors, segments, messages, scanned, error`。
## 常用查询

最近 50 条锚点消息：

    SELECT ts_iso, chat_name, sender_name, text, anchor_reasons
    FROM messages
    WHERE is_anchor = 1
    ORDER BY ts DESC
    LIMIT 50;

某个片段内的完整时间线：

    SELECT sm.position, m.ts_iso, m.sender_name, m.is_me, m.kind, m.text
    FROM segment_messages sm
    JOIN messages m ON m.msg_uid = sm.msg_uid
    WHERE sm.segment_id = 'seg_xxxxxxxxxxxxxxxx'
    ORDER BY sm.position;

只看别人 @我 或回复我的消息：

    SELECT ts_iso, chat_name, sender_name, text, anchor_reasons
    FROM messages m
    WHERE EXISTS (
      SELECT 1 FROM message_anchors a
      WHERE a.msg_uid = m.msg_uid AND a.reason IN ('at_me','reply_to_me')
    )
    ORDER BY ts DESC;

按天统计我的消息数：

    SELECT day, COUNT(*) AS my_msgs
    FROM messages
    WHERE is_me = 1
    GROUP BY day
    ORDER BY day DESC;

## JSONL 导出格式

`segments.jsonl` 每行一个片段，结构示例：

    {
      "schema_version": 1,
      "segment_id": "seg_...",
      "chat": {"key": "group:123456", "type": "group", "name": "某群"},
      "start_time": "2026-12-01T12:00:00+08:00",
      "end_time": "2026-12-01T12:20:00+08:00",
      "start_ts": 1796000000,
      "end_ts": 1796001200,
      "message_count": 21,
      "anchor_count": 3,
      "messages": [
        {
          "msg_uid": "nt:7696...",
          "raw_msg_id": 7696,
          "chat_key": "group:123456",
          "chat_type": "group",
          "chat_name": "某群",
          "time": "2026-12-01T12:00:00+08:00",
          "ts": 1796000000,
          "day": "2026-12-01",
          "seq": 12345,
          "sender": {"uid": "u_xxx", "uin": 123456, "name": "张三", "is_me": true},
          "kind": "text",
          "text": "……",
          "is_anchor": true,
          "anchor_reasons": ["self_sent"],
          "reply": null
        }
      ]
    }

`messages.jsonl` 每行一条消息，额外带 `segment_ids: ["seg_..."]`。回复消息的 `reply` 字段结构为 `{to_uin, to_name, to_uid, to_msg_id, preview}`。
## ai_evaluations（AI 评价历史，前端自动创建）

由前端服务在 `data/qq_thoughts.db` 中自动创建，用来保存 AI 评价历史。

| 字段 | 说明 |
|---|---|
| id | 自增主键 |
| created_at | 生成时间（本地时区 ISO） |
| target_kind | 分析对象类型：`me`（我）/ `other`（已添加的其他锚点） |
| target_key | 分析对象标识：`me` 或 `u:<QQ号>` / `d:<uid>` |
| target_name | 生成时的分析对象显示名 |
| scope_type | `day` / `range` / `all` |
| date_from / date_to | 评价范围起止日期（整体为 NULL） |
| mode | `fast` / `standard` / `deep` |
| focus | `comprehensive` / `thinking` / `social` / `emotion` |
| model | 使用的模型名 |
| base_url | 使用的 AI 接口地址（不含 API Key） |
| stats_json | 本次纳入范围的统计摘要（消息数、我的消息数、会话、Top 会话等） |
| response_markdown | AI 返回的完整文本（含 JSON 代码块与 Markdown 正文） |
| parsed_json | 从返回文本中解析出的结构化 JSON（评分、标签、亮点、建议等） |
| duration_seconds | 生成耗时 |
| status | `success` / `failed` |
| error | 失败时的错误信息 |

API Key 不会写入该表，也不会出现在评价文本中。