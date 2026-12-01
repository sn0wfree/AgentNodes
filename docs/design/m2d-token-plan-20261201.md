# M2-D token 吊销/刷新实施方案（2026-12-01）

> **性质**：实施方案（doc first，待批准）。G8（基线：token 无吊销/刷新，
> 改密后旧 token 仍有效——凭据泄露无法止损）。
> **业界对照**（m2-industry-practices 轴 1）：自托管产品主流 = 应用层
> 规则/版本化凭证；JWT jti denylist 属重型方案（需每请求查 denylist）。

## 0. 方案选择：token epoch（版本号吊销）+ refresh，不做 jti denylist

| 选项 | 机制 | 取舍 |
|---|---|---|
| **a. token epoch（本批）** | payload 加 `ver`；users 表加 `token_epoch` 列；middleware 比对 `token.ver == user.token_epoch`，不匹配即 401；改密/重置/登出全部设备 → epoch+1 → **所有旧 token 立即失效** | 零额外查询（middleware 本就查 users 表验禁用状态）；覆盖止损主场景；实现 S 级 |
| b. jti + denylist | 每 token 唯一 id + SQLite 黑名单表，每请求查 | 单 token 粒度吊销，但自托管威胁模型不需要（「登出本设备」客户端删 token 即可）；M 级另批可加 |
| c. access+refresh 双 token | 短 access + 长 refresh + 轮换 | 复杂度翻倍，自托管单机收益低；本批用「refresh 端点滑动续期」替代 |

## 1. 设计

### 1.1 users 表迁移 + epoch 递增方法（user_db.py）

- `_ensure_table` 补列：`token_epoch INTEGER NOT NULL DEFAULT 0`
  （`ALTER TABLE ... ADD COLUMN` 幂等模式，与 role/is_active 同款）；
- 新方法 `bump_token_epoch(user_id) -> int`：`token_epoch = token_epoch + 1`
  返回新值。

### 1.2 token 签发/校验带 ver（auth_tokens.py）

- `create_token(user_id, *, ttl, ver=0)`：payload 加 `"ver": ver`；
- `verify_token(token, *, expected_ver=None)`：验签+过期后，若
  `expected_ver` 非None 且 `payload.get("ver", 0) != expected_ver` → None；
- 兼容：旧 token 无 ver 视为 0；用户行 epoch 默认 0 → 平滑升级。

### 1.3 middleware 比对（middleware.py）

`_is_active` 改名/扩展为 `_check_user(user_id)`：现有 DB 查询里顺带取
`token_epoch`，与 token 的 ver 比对：
- user 不存在 → True（下游 401/404，既有语义）；
- `is_active` False → False（403，既有语义）；
- `token.ver != user.token_epoch` → False（403——与禁用同响应族；
  401 与 403 的语义区分：token 无效=401，token 被吊销=403 亦可接受，
  文档写明）；DB 错误 fail-closed（既有语义）。
- 需要把 ver 从 `_extract_user_id` 传递出来——改为返回
  `(user_id, ver)` 元组或 middleware 内部二次解码。实现取前者（少一次解码）。

### 1.4 epoch 触发点（三处 + 一个新端点）

| 触发 | 位置 |
|---|---|
| 用户改密 | `auth.py change_password`：update_password 后 bump |
| admin 重置密码 | `admin_users.py reset_password`：重置后 bump（踢掉被重置账号的登录） |
| 登出所有设备 | 新端点 `POST /api/auth/logout-all`（登录态即可调）：bump 自己的 epoch |

### 1.5 refresh 端点（滑动续期）

`POST /api/auth/refresh`：携当前有效 token（middleware 已验）→ 用
`get_current_user_id` 依赖取 user → 查当前 epoch → 签发新 token
（同 ver、新 exp）→ 旧 token 自然过期（无需显式吊销）。登录端点
`/login` 签发时带 `ver=user.token_epoch`。

## 2. 测试计划

| 类别 | 用例 |
|---|---|
| 签发/校验 | ver 进入 payload；expected_ver 不匹配 → None；旧格式 token（无 ver）= ver 0 兼容 |
| epoch 吊销 | 改密后旧 token 403；admin 重置后旧 token 403；logout-all 后旧 token 403、新签发 token 可用 |
| refresh | 有效 token → 新 token 且 exp 更晚；被吊销（ver 不匹配）→ 401；匿名 → 401 |
| 迁移 | users 表补列幂等；既有用户行 epoch=0 |
| 既有 | 登录/改密/admin 用户管理契约零破坏（响应形状不变） |

## 3. 真机验证

1. 登录拿 token A → 访问 OK；
2. `POST /change-password` → token A 访问 → **403**（止损生效）；
3. 重新登录拿 token B → refresh → token C → 访问 OK（滑动续期）；
4. `POST /logout-all` → token C 403 → 重新登录 token D OK。

## 4. 不做（裁决边界）

- jti 单 token 吊销 denylist（b 选项，M 级另批可加）；
- access+refresh 双 token 轮换（c 选项）；
- OIDC/OAuth 外部 IdP（A9/A11 范畴）；
- 前端 403 → 重登录的 UX 接线（前端已有 401 处理，403 同族可用；细化另批）。

## 5. 验证与提交

定向测试 → 串行全量 → batch_gate → 架构数字同步 →
路径限定中文 commit、不 push。
