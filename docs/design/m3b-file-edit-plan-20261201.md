# M3-B file_edit 事件接线方案（2026-12-01）

> **性质**：实施方案（doc first，待批准）。A6「展示真实 diff」的前置。
> **取证**：断头管线的**两侧都已就绪**，只缺工具侧一次 emit：
>
> | 环节 | 状态 | 证据 |
> |---|---|---|
> | `EventType.FILE_EDIT = "file_edit"` | **已注册** | kernel/events/event_v2.py:155 |
> | 投影 handler `_on_file_edit` | **已就绪**（写 file_edit part 到 assistant message） | kernel/session/projection_handlers.py:496-516 |
> | 前端 `FileEditPart` 类型 | **已就绪**（type/file_path/old_content/new_content） | webui/frontend/src/stores/chat.ts:47-52 |
> | 前端 `FileEditBlock` 组件 | **已就绪**（逐行 diff + 增删计数 + 复制） | webui/frontend/src/components/chat/FileEditBlock.tsx |
> | SSE 链路 | **已通**（types.ts / handlers.ts / messageHandlers.ts） | sse/types.ts:27,121、handlers.ts:108 |
> | **工具侧 emit** | **缺失** ← 本批补 | projection_handlers.py:488-494 自认「后端不 emit file_edit」 |

## 1. 设计

### 1.1 emit 点：write / edit 工具成功后

在 `file_tools.py`：

- `WriteFileTool.execute` 成功后：若**有旧内容**（覆盖写）→ emit
  `file_edit{file_path, old_content, new_content}`；首写（新文件）→ 不发
  （无 diff 可展示）。
- `EditFileTool.execute` 成功后：总是 emit（old/new 已知）。

**通道**：复用 `ctx.emit_event`（工具侧既有 SSE 出口，`tool.denied` 已验证
该路径：事件名直进 event_bus → 投影 → SSE → 前端）。**不新增通道**。

**载荷**（与前端 FileEditPart 严格同形）：

```python
{
    "id": f"file_edit_{uuid4().hex[:12]}",   # part 唯一 id（投影用）
    "type": "file_edit",
    "file_path": str(resolved),               # 绝对路径（前端只展示）
    "old_content": old_text,
    "new_content": new_text,
}
```

### 1.2 旧内容的获取

write 工具现在**写前备份**（M3-A），备份即原文——但备份是文件路径，
event 需要**内容**。两种取法：

- a. 写前读一次原文（多一次 IO，但内容已在手——`_backup_existing` 内部
  读过）；改 `_backup_existing` 返回 `(backup_path, original_content)`，
  write/edit 直接拿内容，**不额外 IO**；
- b. 事后读备份文件。

取 a：把 `_backup_existing` 改为返回二元组，调用点同步（M3-A 已落地，
改动小）。

### 1.3 大小护栏（防 SSE 膨胀）

`old_content`/`new_content` 各限 **64KB**（超出截断并置
`truncated: true` 标记）——大文件整内容进 SSE 会撑爆前端与 event_log。
超过阈值时仍 emit，但内容截断并明示（前端照常展示截断内容）。

### 1.4 与 M3-C 的关系

M3-C（有限回退）会复用同一份「写前原文」——届时备份目录结构与
restore 契约一起定。M3-B 只管 emit，不动备份结构。

## 2. 测试计划

| 类别 | 用例 |
|---|---|
| write emit | 覆盖写 → emit file_edit（old/new 内容正确、file_path 正确、有 id）；首写 → 不 emit |
| edit emit | 唯一替换成功 → emit（old/new 为替换前后全文） |
| 通道 | ctx.emit_event 为 None 时不报错（工具仍成功） |
| 护栏 | >64KB 内容截断 + truncated 标记 |
| 端到端（契约级） | emit 的载荷形状与前端 FileEditPart 类型一致（键集合断言）；投影 handler 能消费（投喂 event → message part 出现 file_edit） |
| 回归 | M3-A 25 例零破坏（write/edit 响应形状变了吗——加 backup 字段后需同步断言） |

## 3. 不做

- 前端改动（组件已就绪，本批只补后端 emit）；
- diff 算法升级（前端是逐行简单 diff，M3-B 不动）；
- shell 侧改动的追踪（D7=a：工具侧 only）。
