# CI 分片与 Flaky 治理策略

> 适用版本：v0.6.0+
> 维护：CI / Eval 工作组

## 1. 背景

`tests/` 当前 **599 个文件、9,804 个 case**（`.pytest_cache/v/cache/nodeids` 口径，含
llm/e2e/slow 三条车道；实际全量跑 8,992 passed + 185 skipped + 2 xfailed），
单进程跑一次 **~8 分钟**（2026-12-04 串行实测，见 `docs/design/test-suite-analysis-20261204.md`）。
GitHub Actions 单 job 上限 6 小时，PR feedback 窗口 30 分钟内必须有结果。
矩阵策略：**4 分片 × 3 Python = 12 个 unit job**（lint 与 eval-sim 另算）。

## 2. 分片算法

`scripts/pytest_shard.py` 提供两种模式，由 `--mode` 选择：

| 模式 | 何时用 | 行为 |
|---|---|---|
| `round-robin`（默认） | 第一次跑、缺 timing 数据 | 按文件名排序后 mod 4 取第 N 桶。**稳定但时间不均衡**：大文件被压在同一桶时会拉跨那个 shard |
| `time-aware` | 已经收集过 `.shard-timings.json` | LPT 贪心装箱（最重文件先入桶 + 入当前最轻桶），保证预估耗时均衡 |

**为什么不用 `pytest-split`（已装但不强求）？** pytest-split 是按测试函数切而非文件，对慢函数更细；但 LPT 文件级够用且不依赖额外 plugin 协议。如果未来分片数 > 8 或希望函数级均衡，再切到 pytest-split。

## 3. 生成 timing 基线

```bash
# 一次性，跑全量 (5-10 分钟)
$py scripts/collect_shard_timings.py --root tests --output .shard-timings.json
```

输出形如：

```
wrote .shard-timings.json — 543 files, total 312.4s
  (max 18.7s, median 0.4s)
```

写完 commit 到仓库根即可。**CI 用的就是 `time-aware` 模式**
（`.github/workflows/tests.yml` 的 `unit` job 里 `--mode time-aware --shard N --shards 4`）——
早期版本「CI 默认走 round-robin、不读 timings」的说法已失效，那会让成本模型白建。

> **基线必须与执行口径一致**：CI 的每个 shard job 是**串行**跑 pytest 的（没有 `-n`），
> 所以采集基线也要**串行**跑。并行采到的数字带着 CPU 争用噪声，
> 会把「重文件」的相对关系量歪。

> **pytest ≥ 9 的坑（2026-12-04 实测并已修）**：`--durations=0` 只表示「不截断条数」，
> **仍会隐藏 < 5ms 的时长**（输出尾部有 `N durations < 0.005s hidden`）。
> 于是「一个文件里所有用例都快」⇒ 该文件在基线里**整条消失**⇒ LPT 按默认 1.0s 计。
> 实测 **217/599 个文件**因此消失。`collect_shard_timings.py` 已补 `--durations-min=0`，
> 并在采集完打印**覆盖率自检**（`coverage: N/M test files have timing data`）——
> 重建基线后请**确认这行是 complete**，否则成本模型是残的。

> **2026-12-04（阶段 3 批 2）**：本基线此前严重失真——313 条里 **202 条**指向已删文件
> （占时间预算 69.1%），另有 288 个文件从未计时。已按上表口径**重建**，
> 详见 `docs/design/test-suite-analysis-20261204.md` §6。


## 4. CI workflow

`.github/workflows/tests.yml` 的 `unit` job：

```yaml
- run: |
    python -m pytest $(tr '\n' ' ' < /tmp/shard_files.txt) \
      -q --tb=short --reruns=2 --reruns-delay=1 --durations=20
```

参数语义：

| 标志 | 作用 |
|---|---|
| `--reruns=2` | 单 case 失败最多重试 2 次。**flaky 不会阻塞门禁**，但仍上报失败 |
| `--reruns-delay=1` | 重试间隔 1 秒，缓解「前一个测试把端口/文件占住」类时序问题 |
| `--durations=20` | 跑完后打印最慢 20 个 case 到 stderr |

artifact 上传：

- `tui-screenshots-py{ver}-s{shard}` — 已有（TUI 截图）
- `pytest-report-py{ver}-s{shard}` — 新增，`.pytest_cache/v/cache/lastfailed` + `nodeids`，失败时供 `pytest --lf` 复跑

## 5. Flaky 治理

### 5.1 临时兜底

`--reruns=2` 让偶发失败不阻塞 PR，但**不是免死金牌**：

- 同一 case 3 次都失败 → 真 bug，按常规流程修
- 同一 case 第 1-2 次失败、第 3 次过 → 记到 `.known-flaky.md`，下文流程处理

### 5.2 已知 flaky 名单

`tests/_fixtures/known_flaky.py`（未来建）放显式 flaky 标记：

```python
import pytest
flaky = pytest.mark.flaky(retries=2, condition=lambda: ...)
```

目前 `test_session_triggers.py` 因历史 flake 太多直接从 shard 中**排除**（见 `pytest_shard.py::DEFAULT_SKIP`），改在 nightly LLM eval job 单跑。

### 5.3 根因修

收到 3 次以上同一测试 flaky 信号后，按这个顺序查：

1. **时序**：sleep 时间不够 → 改用 polling / `eventually()`
2. **共享状态**：port / file / DB → 用 fixture scope 隔离
3. **环境敏感**：`time.time()` / `os.urandom()` → mock 或注入
4. **CI only**：Windows / Linux 差异 → 用 `pytest.mark.skipif` 显式标

## 6. 迭代循环

```
1. 跑全量 collect → 生成 .shard-timings.json（基线）
2. CI 跑通 → 看 shard 耗时是否均衡
3. 不均衡 → 调整 .shard-timings.json（如手动把超慢文件标大值）→ 重跑
4. 出现 flaky → 收信号 → 修根因 / 加重试 / 排除
5. 新增/删除测试文件 → 跑一次 collect 刷新基线
```

## 7. 已知 Caveat

- **Windows 跑 collect_timings 慢**：12K 测试 ~10 分钟；建议在 Linux 跑或周末跑
- **大测试文件不能拆**：例如 `test_study_*` 几个文件单跑 30s+，分片只能让其他 shard 更快
- **新增测试**：CI 默认 round-robin，不依赖 .shard-timings.json；time-aware 是本地调试
- **分片数变更**：改 `--shards` 后必须重跑 collect；否则历史 timings 漂移

## 8. TODO

- [ ] `tests/_fixtures/known_flaky.py` + 把 `test_session_triggers.py` 切到那里
- [ ] night job 加 `pytest --lf` 复跑 lastfailed，作为 flaky 二次确认
- [ ] 分片数 4→6 评估（等 12K+ 增长再说）
- [ ] PR 评论自动贴「最慢 5 个 case」与「flaky 列表」



## 9. 全量测试由 GitHub Actions 接管（2026-12-17）

**本地不再跑全量**：全量（3 版本 × 4 分片 + 门禁车道）交给 CI；本地只跑「受影响范围」。

### 9.1 车道分层

| 事件 | 跑什么 | 墙钟 |
|---|---|---|
| PR → main | lint + architecture-gates + eval-sim + unit（**只 3.12**，4 job） | ~5 分钟 |
| push main | 上面 + unit 的 3.10/3.11 全矩阵 + e2e | ~8-12 分钟 |
| push 其它分支 | 同 PR 车道（只 3.12） | ~5 分钟 |

被跳过的矩阵组合记为 **skipped** ⇒ 仍满足 main 的 required checks。

### 9.2 本地怎么替代全量

```bash
# 只跑「这次改动影响到的测试」（src 模块名 ↔ tests/test_<模块名>*.py）
python scripts/dev/pytest_related.py --base origin/main

# 只想看清单不执行
python scripts/dev/pytest_related.py --base origin/main --print
```

实测：改 2 个 src 文件 ⇒ 本地跑 **2** 个测试文件（而不是 691 个）。
`scripts/run_test_matrix.py`（本地全量矩阵）保留，但**不再是常规路径**。

### 9.3 分片计时由 CI 产出

- 每个 unit job 输出 `--junitxml` ⇒ 解析成本分片的「每文件耗时」⇒ 上传为
  `shard-timings-py<版本>-s<分片>` artifact；
- `shard-timings` job（**只在 push main 跑**：PR 车道排除了 llm/e2e/slow 车道，
  计时不完整，混进来会把那些文件算成「很快」）合并各分片 ⇒ 产出
  `shard-timings-merged` artifact（**只出 artifact，不自动提交** ⇒ 无提交噪音）；
- 合并规则：同一文件取各版本里**最慢**的一次（保守估计——LPT 装箱宁可高估，
  不可低估成墙钟超支）。

### 9.4 失败怎么看

- unit job 的 **job summary** 直接列出失败用例（`scripts/dev/pytest_failure_summary.py`）；
- 完整报告看该 job 的 `pytest-report-*` artifact。


### 9.5 合并到 main 走 PR（分支保护）

main 已开分支保护（2026-12-17）：

- 必须走 **PR**——直推 main 被拒（`enforce_admins` 开着）；
- 必需检查 7 个：`lint` / `architecture-gates` / `eval-sim` / `unit (3.12, 0..3)`
  —— 正是 **PR 车道**会跑的那 4 个 unit（push main 才跑 3 版本全矩阵）；
- `required_approving_review_count = 0`（不卡人工 approve）、`dismiss_stale_reviews` 开；
- 禁 force push / 禁删分支 / 需先解决对话。

⇒ 合并流程：开发分支推上去 → 开 PR → 等 7 个必需检查绿 → 合并（merge commit）。
   PR 车道只有 4 个 unit job ⇒ 反馈 ~5 分钟。
