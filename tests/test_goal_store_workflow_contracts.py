"""goal 域 store/workflow 主干契约测试（P2-1 · 2026-12-05）。

对应 ``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P2-1：
``apps/goal/store.py``（116 行未覆盖）与 ``apps/goal/workflow.py``
（88 行未覆盖）是 B 研究域剩余的全部缺口。本文件不重跑既有测试覆盖的
CRUD 幸福路径，只钉此前未被断言的行为边界：

store.py（源码行号依据）
  - ``_require_mutable_goal`` (1137-1160)：expected_goal_id 一致 +
    status ∈ _CURRENT_STATUSES (42-50) 才可写；
  - ``_verification_status`` (1163-1184)：真实 artifact + hash / 合法
    bare run id 目录才算 verified；
  - ``append_evidence`` (755-855)：count/list 一致、criterion 覆盖、
    progress_percent 重算；
  - ``update_status`` (858-932) / ``complete_lite`` (934-1028)：完成态
    不可变、审计校验；
  - ``decompose_goal`` (1333-1383) / ``list_parent_goals`` (1394-1417)：
    父子关系的直接/全链语义；
  - ``check_novelty`` (1564-1593) / ``check_regression`` (1596-1610)：
    判重与回归的边界。

workflow.py（源码行号依据）
  - ``GoalWorkflowState.set_agent_status`` (161-165)：status/error 更新；
  - ``GoalEvidenceCollector.collect`` (190-225)：证据计数与回流；
  - ``add_directive`` / ``consume_directives`` (387-406)：FIFO + 清空；
  - ``pause`` / ``resume`` (907-932)：状态翻转 + 事件发射；
  - ``get_progress`` (492-524)：进度聚合。

隔离：每个用例用 tmp_path 下的显式 db_path（store fixture），checkpoint
用例用 monkeypatch 把 ``AGENTNODES_CHECKPOINTS_DIR`` 指到 tmp_path，绝不
写全局 home。按 R-009，断言均带正向前提（先证明行为真的触发）；当前
实现全部满足契约，无 strict xfail。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from agentnodes.apps.goal.event_bus import CollectingObserver
from agentnodes.apps.goal.models import (
    AuditRow,
    EvidenceInput,
    GoalStatus,
    StaleGoalError,
)
from agentnodes.apps.goal.store import GoalStore
from agentnodes.apps.goal.workflow import (
    GoalAgentConfig,
    GoalEvidenceCollector,
    GoalWorkflowConfig,
    GoalWorkflowRunner,
    GoalWorkflowState,
)

_CRITERIA = ["criterion one", "criterion two"]


@pytest.fixture
def store(tmp_path: Path) -> GoalStore:
    """Fresh GoalStore on an explicit tmp_path DB (never global home)."""
    return GoalStore(db_path=tmp_path / "goals.db")


def _goal(store: GoalStore, session: str = "session-1") -> Any:
    return store.replace_goal(
        session_id=session,
        objective="research objective",
        criteria=_CRITERIA,
    )


def _evidence(
    store: GoalStore,
    goal_id: str,
    text: str = "evidence text",
    **kwargs: Any,
) -> Any:
    return store.append_evidence(
        session_id="session-1",
        goal_id=goal_id,
        expected_goal_id=goal_id,
        evidence=EvidenceInput(text=text, **kwargs),
    )


def _runner(tmp_path: Path, store: GoalStore | None = None) -> GoalWorkflowRunner:
    """Minimal runner: one-agent DAG, no swarm started."""
    config = GoalWorkflowConfig(
        name="contract-wf",
        description="",
        agents=[GoalAgentConfig(id="researcher", prompt_file=".prompts/a.md")],
        dag={"researcher": []},
    )
    return GoalWorkflowRunner(config=config, session_id="session-1", store=store, workspace=tmp_path)


# ── store: 状态机不变量 ────────────────────────────────────────────────────


class TestStoreStatusTransitions:
    def test_legal_transitions_are_persisted(self, store: GoalStore):
        """不变量：_CURRENT_STATUSES 内的状态迁移均成功并落盘（store.py:42-50,858-932）。

        正向前提：逐个迁移后立即 get_goal 读到新值，防止「没执行」的空集合通过。
        """
        goal = _goal(store)
        # 前提：初始状态确为 active（不是上一用例残留）
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE
        for status in (
            GoalStatus.PAUSED,
            GoalStatus.WAITING_USER,
            GoalStatus.NEEDS_REFRESH,
            GoalStatus.INSUFFICIENT_EVIDENCE,
            GoalStatus.COMPLIANCE_BLOCKED,
            GoalStatus.BUDGET_LIMITED,
            GoalStatus.ACTIVE,
        ):
            updated = store.update_status(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                status=status,
            )
            assert updated.status is status
            assert store.get_goal(goal.goal_id).status is status

    def test_illegal_transition_sets_completed_at(self, store: GoalStore):
        """不变量：终态 BLOCKED/CANCELLED/COMPLETE 写入 completed_at（store.py:877-883）。

        正向前提：BLOCKED 前 completed_at 为空；迁移后非空且状态落盘。
        """
        goal = _goal(store)
        assert store.get_goal(goal.goal_id).completed_at is None
        updated = store.update_status(
            session_id="session-1",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
            status=GoalStatus.BLOCKED,
        )
        assert updated.status is GoalStatus.BLOCKED
        assert updated.completed_at is not None

    def test_wrong_expected_id_rejected_before_status_change(self, store: GoalStore):
        """不变量：expected_goal_id 不一致 → StaleGoalError 且原状态不变（store.py:1151-1152）。

        正向前提：目标当前确为 active，证明拒绝后读到的 active 是原值而非空库。
        """
        goal = _goal(store)
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE
        with pytest.raises(StaleGoalError, match="does not match"):
            store.update_status(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id="goal_other",
                status=GoalStatus.COMPLETE,
            )
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE

    def test_unknown_goal_rejected(self, store: GoalStore):
        """不变量：不存在的 goal_id → StaleGoalError（store.py:1155-1157）。"""
        with pytest.raises(StaleGoalError, match="goal not found"):
            store.update_goal(
                session_id="session-1",
                goal_id="goal_missing",
                expected_goal_id="goal_missing",
                objective="x",
            )

    @pytest.mark.parametrize("terminal", [GoalStatus.COMPLETE, GoalStatus.CANCELLED, GoalStatus.SUPERSEDED])
    def test_terminal_status_is_not_mutable(self, store: GoalStore, terminal: GoalStatus):
        """不变量：_CURRENT_STATUSES 外的状态写入被拒（store.py:1158-1159）。

        正向前提：先合法迁移到终态，随后写操作必须抛错，证明拒绝来自状态而非空库。
        """
        goal = _goal(store)
        if terminal is GoalStatus.COMPLETE:
            # COMPLETE 需先满足覆盖校验（store.py:966-982），走 lite 路径到达终态。
            for criterion in store.list_criteria(goal.goal_id):
                _evidence(store, goal.goal_id, criterion_id=criterion.criterion_id)
            store.complete_lite(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
            )
        else:
            store.update_status(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                status=terminal,
            )
        assert store.get_goal(goal.goal_id).status is terminal
        with pytest.raises(StaleGoalError, match="not mutable"):
            store.update_goal(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                objective="after terminal",
            )

    def test_budget_limited_is_still_mutable(self, store: GoalStore):
        """不变量：BUDGET_LIMITED 属于可写集合，不被误锁（store.py:42-50）。

        正向前提：迁移到 BUDGET_LIMITED 后仍能追加证据并写入成功。
        """
        goal = _goal(store)
        store.update_status(
            session_id="session-1",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
            status=GoalStatus.BUDGET_LIMITED,
        )
        assert store.get_goal(goal.goal_id).status is GoalStatus.BUDGET_LIMITED
        criteria = store.list_criteria(goal.goal_id)
        _evidence(store, goal.goal_id, criterion_id=criteria[0].criterion_id)
        assert store.count_evidence(goal.goal_id) == 1
        assert store.list_criteria(goal.goal_id)[0].status == "covered"

    def test_cross_session_write_uses_goal_session(self, store: GoalStore):
        """不变量：写入方 session 不参与 guard，证据仍归 goal 自身 session（store.py:1143-1150）。

        正向前提：传入不同 session_id 但写入成功，且入库后 session_id 是目标的 session。
        """
        goal = _goal(store, session="chat-owner")
        ev = store.append_evidence(
            session_id="study:executor",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
            evidence=EvidenceInput(text="cross session evidence"),
        )
        assert ev.session_id == "chat-owner"
        assert store.count_evidence(goal.goal_id) == 1


# ── store: 证据计数与 verification_status ─────────────────────────────────


class TestStoreEvidenceContracts:
    def test_count_and_list_agree_after_appends(self, store: GoalStore):
        """不变量：count_evidence == len(list_evidence)，limit 只截断视图（store.py:629-665）。

        正向前提：先证明 5 条证据确实入库（count==5），再看 limit 截断。
        """
        goal = _goal(store)
        for i in range(5):
            _evidence(store, goal.goal_id, text=f"evidence {i}")
        assert store.count_evidence(goal.goal_id) == 5
        assert len(store.list_evidence(goal.goal_id)) == 5
        limited = store.list_evidence(goal.goal_id, limit=3)
        assert len(limited) == 3
        assert store.count_evidence(goal.goal_id) == 5

    def test_limit_must_be_positive(self, store: GoalStore):
        """不变量：limit<=0 抛 ValueError（store.py:632-633）。"""
        goal = _goal(store)
        with pytest.raises(ValueError, match="must be positive"):
            store.list_evidence(goal.goal_id, limit=0)

    def test_evidence_marks_criterion_covered_and_advances_progress(self, store: GoalStore):
        """不变量：带 criterion_id 的证据覆盖该 criterion 并重算 progress_percent（store.py:838-850）。

        正向前提：入库前 criterion=pending / progress=0.0，入库后两者都变化。
        """
        goal = _goal(store)
        first = store.list_criteria(goal.goal_id)[0]
        assert first.status == "pending"
        assert store.get_goal(goal.goal_id).progress_percent == 0.0
        _evidence(store, goal.goal_id, criterion_id=first.criterion_id)
        assert store.list_criteria(goal.goal_id)[0].status == "covered"
        assert store.get_goal(goal.goal_id).progress_percent == 50.0

    def test_verification_status_unverified_without_source(self, store: GoalStore):
        """不变量：无 artifact/run_id → unverified（store.py:1170-1174）。"""
        goal = _goal(store)
        ev = _evidence(store, goal.goal_id, text="bare evidence")
        assert ev.verification_status == "unverified"
        assert ev.freshness_status == "unknown"

    def test_verification_status_verified_with_hashed_artifact(self, store: GoalStore, tmp_path: Path):
        """不变量：真实 artifact + 正确 sha256 → verified（store.py:1165-1169,1177-1184）。

        正向前提：文件真实存在且 hash 匹配，确认走的是 artifact 分支。
        """
        goal = _goal(store)
        artifact = tmp_path / "artifact.txt"
        artifact.write_text("verified payload")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        ev = _evidence(
            store,
            goal.goal_id,
            text="hashed artifact evidence",
            artifact_path=str(artifact),
            artifact_hash=f"sha256:{digest}",
            data_as_of="2026-12-05T00:00:00Z",
        )
        assert ev.verification_status == "verified"
        assert ev.freshness_status == "fresh"

    def test_verification_status_unverified_with_wrong_hash(self, store: GoalStore, tmp_path: Path):
        """不变量：artifact 存在但 hash 不符 → unverified（store.py:1168-1169）。"""
        goal = _goal(store)
        artifact = tmp_path / "artifact.txt"
        artifact.write_text("payload")
        ev = _evidence(
            store,
            goal.goal_id,
            text="bad hash evidence",
            artifact_path=str(artifact),
            artifact_hash="sha256:" + "0" * 64,
        )
        assert ev.verification_status == "unverified"

    def test_verification_status_verified_with_bare_run_id_dir(self, store: GoalStore, monkeypatch, tmp_path: Path):
        """不变量：bare run_id 指向真实目录 → verified（store.py:1170-1173）。

        正向前提：目录真实存在；用 monkeypatch.chdir 让相对 run id 解析到 tmp_path。
        """
        monkeypatch.chdir(tmp_path)
        (tmp_path / "run-001").mkdir()
        goal = _goal(store)
        ev = _evidence(store, goal.goal_id, text="run evidence", run_id="run-001")
        assert ev.verification_status == "verified"

    def test_verification_status_unverified_with_traversal_run_id(self, store: GoalStore, tmp_path: Path):
        """不变量：路径穿越形态的 run_id 一律 unverified（store.py:1171-1173）。"""
        goal = _goal(store)
        ev = _evidence(store, goal.goal_id, text="traversal", run_id="../run-001")
        assert ev.verification_status == "unverified"

    def test_evidence_text_is_stripped(self, store: GoalStore):
        """不变量：入库文本 strip 后保存（store.py:783-785）。"""
        goal = _goal(store)
        ev = _evidence(store, goal.goal_id, text="  padded text  ")
        assert ev.text == "padded text"


# ── store: 完成态不可变 + 审计 ─────────────────────────────────────────────


class TestStoreCompletionContracts:
    def test_complete_lite_requires_every_required_criterion(self, store: GoalStore):
        """不变量：有 required criterion 未覆盖 → 拒绝 lite 完成（store.py:966-982）。

        正向前提：先证明有 2 条 required criterion 且只覆盖 1 条，拒绝来自缺口而非空集合。
        """
        goal = _goal(store)
        criteria = store.list_criteria(goal.goal_id)
        assert len(criteria) == 2 and all(c.required for c in criteria)
        _evidence(store, goal.goal_id, criterion_id=criteria[0].criterion_id)
        with pytest.raises(ValueError, match="lacks evidence"):
            store.complete_lite(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
            )
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE

    def test_complete_lite_succeeds_and_freezes_goal(self, store: GoalStore):
        """不变量：覆盖全部 criterion 后 lite 完成成功，随后任何写入被拒（store.py:984-1028,1158-1159）。

        正向前提：先确认完成前可写（evidence 可追加），完成后状态 COMPLETE。
        """
        goal = _goal(store)
        for criterion in store.list_criteria(goal.goal_id):
            _evidence(store, goal.goal_id, text=f"for {criterion.text}", criterion_id=criterion.criterion_id)
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE
        done = store.complete_lite(
            session_id="session-1",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
            recap="lite done",
        )
        assert done.status is GoalStatus.COMPLETE
        assert done.completed_at is not None
        assert done.recap == "lite done"
        assert store.get_goal(goal.goal_id).progress_percent == 100.0
        with pytest.raises(StaleGoalError, match="not mutable"):
            _evidence(store, goal.goal_id, text="after complete")

    def test_complete_lite_writes_synthetic_audit(self, store: GoalStore):
        """不变量：lite 完成写 completion_lite 审计行，含合成 satisfied 结果（store.py:995-1020）。

        正向前提：审计行确实存在（非空），再核对内容与行级结构。
        """
        goal = _goal(store)
        for criterion in store.list_criteria(goal.goal_id):
            _evidence(store, goal.goal_id, criterion_id=criterion.criterion_id)
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE
        rows = store._conn.execute(
            "SELECT audit_type, result, rows_json FROM goal_audits WHERE goal_id = ?",
            (goal.goal_id,),
        ).fetchall()
        assert rows == []
        store.complete_lite(
            session_id="session-1",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
        )
        rows = store._conn.execute(
            "SELECT audit_type, result, rows_json FROM goal_audits WHERE goal_id = ?",
            (goal.goal_id,),
        ).fetchall()
        assert len(rows) == 1
        audit = rows[0]
        assert audit["audit_type"] == "completion_lite"
        assert audit["result"] == "complete"
        assert json.loads(audit["rows_json"])[0]["result"] == "satisfied"

    def test_update_status_complete_requires_audit_row(self, store: GoalStore):
        """不变量：COMPLETE 缺审计行 → ValueError（store.py:873-874,1219-1224）。

        正向前提：目标 active 且无审计行。
        """
        goal = _goal(store)
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE
        with pytest.raises(ValueError, match="missing audit row"):
            store.update_status(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                status=GoalStatus.COMPLETE,
            )

    def test_update_status_complete_with_verified_audit(self, store: GoalStore, tmp_path: Path):
        """不变量：每个 required criterion 有 verified 证据 + 审计行才能 COMPLETE（store.py:1225-1243）。

        正向前提：证据 verification_status == verified，确认没有走「unverified 也放行」的捷径。
        """
        goal = _goal(store)
        audit_rows = []
        for criterion in store.list_criteria(goal.goal_id):
            artifact = tmp_path / f"{criterion.criterion_id}.txt"
            artifact.write_text("verified")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            ev = _evidence(
                store,
                goal.goal_id,
                text="verified evidence",
                criterion_id=criterion.criterion_id,
                artifact_path=str(artifact),
                artifact_hash=f"sha256:{digest}",
            )
            assert ev.verification_status == "verified"
            audit_rows.append(
                AuditRow(
                    criterion_id=criterion.criterion_id,
                    result="satisfied",
                    evidence_ids=[ev.evidence_id],
                )
            )
        done = store.update_status(
            session_id="session-1",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
            status=GoalStatus.COMPLETE,
            audit=audit_rows,
            recap="full audit",
        )
        assert done.status is GoalStatus.COMPLETE
        assert done.completed_at is not None
        assert done.recap == "full audit"
        with pytest.raises(StaleGoalError, match="not mutable"):
            store.update_goal(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                objective="mutate after complete",
            )


# ── store: 子目标关系 ──────────────────────────────────────────────────────


class TestStoreDecompositionContracts:
    def test_decompose_children_link_to_parent_only(self, store: GoalStore):
        """不变量：子目标 parent_goal_id 指向父目标，list_sub_goals 只返回直接子级（store.py:1333-1392）。

        正向前提：父目标存在且子目标确实创建成功，再核对链接与查询形状。
        """
        parent = _goal(store)
        children = store.decompose_goal(
            parent_goal_id=parent.goal_id,
            sub_objectives=["child one", "child two"],
            default_criteria=["sub criterion"],
        )
        assert len(children) == 2
        assert all(c.parent_goal_id == parent.goal_id for c in children)
        assert {c.goal_id for c in store.list_sub_goals(parent.goal_id)} == {c.goal_id for c in children}
        assert store.list_parent_goals(parent.goal_id) == []

    def test_parent_chain_is_ordered_nearest_first(self, store: GoalStore):
        """不变量：list_parent_goals 返回[直接父, 祖父...]（store.py:1394-1417）。

        正向前提：三级目标链真实建立，再核对顺序。
        """
        root = _goal(store)
        middle = store.decompose_goal(parent_goal_id=root.goal_id, sub_objectives=["middle"])[0]
        leaf = store.decompose_goal(parent_goal_id=middle.goal_id, sub_objectives=["leaf"])[0]
        chain = store.list_parent_goals(leaf.goal_id)
        assert [g.goal_id for g in chain] == [middle.goal_id, root.goal_id]

    def test_unknown_parent_rejected(self, store: GoalStore):
        """不变量：未知 parent_goal_id → ValueError（store.py:1354-1358）。"""
        with pytest.raises(ValueError, match="unknown parent_goal_id"):
            store.decompose_goal(parent_goal_id="goal_missing", sub_objectives=["x"])


# ── store: novelty / regression ────────────────────────────────────────────


class TestStoreNoveltyRegressionContracts:
    def test_empty_journal_is_novel(self, store: GoalStore):
        """不变量：无历史条目 → novel（store.py:1564-1593）。"""
        goal = _goal(store)
        assert store.list_journal_entries(goal.goal_id) == []
        is_novel, reason = store.check_novelty(goal.goal_id, "h1", ["lever"], ["task"])
        assert is_novel is True
        assert reason is None

    def test_exact_hypothesis_id_is_not_novel(self, store: GoalStore):
        """不变量：重复 hypothesis_id → not novel + 明确原因（store.py:1579-1581）。"""
        goal = _goal(store)
        store.append_journal_entry(goal.goal_id, "session-1", 1, "h1", "label-a", ["lever"], ["task"])
        assert len(store.list_journal_entries(goal.goal_id)) == 1
        is_novel, reason = store.check_novelty(goal.goal_id, "h1", ["other"], ["other"])
        assert is_novel is False
        assert reason == "duplicate hypothesis_id: h1"

    def test_reverted_signature_duplicate_is_not_novel(self, store: GoalStore):
        """不变量：levers+predicted 相同且 gating=reverted → not novel（store.py:1582-1588）。

        正向前提：先证明条目 gating_outcome 真的变成 reverted，排空集合通过。
        """
        goal = _goal(store)
        store.append_journal_entry(goal.goal_id, "session-1", 1, "h1", "label-a", ["lever"], ["task"])
        assert store.fill_journal_attribution(
            goal.goal_id, "session-1", 1, "reverted", {}, levers=["lever"]
        ) is True
        assert store.get_latest_journal_entry(goal.goal_id).gating_outcome == "reverted"
        is_novel, reason = store.check_novelty(goal.goal_id, "h2", ["lever"], ["task"])
        assert is_novel is False
        assert "signature duplicate (reverted)" in reason

    def test_accepted_signature_duplicate_is_novel(self, store: GoalStore):
        """不变量：同签名但 gating=accepted → 仍 novel（store.py:1584-1588）。

        正向前提：先确认 outcome 是 accepted 而非 pending，证明差异来自 gating 值。
        """
        goal = _goal(store)
        store.append_journal_entry(goal.goal_id, "session-1", 1, "h1", "label-a", ["lever"], ["task"])
        assert store.fill_journal_attribution(
            goal.goal_id, "session-1", 1, "accepted", {}, levers=["lever"]
        ) is True
        assert store.get_latest_journal_entry(goal.goal_id).gating_outcome == "accepted"
        is_novel, _ = store.check_novelty(goal.goal_id, "h2", ["lever"], ["task"])
        assert is_novel is True

    def test_high_label_similarity_is_not_novel(self, store: GoalStore):
        """不变量：label 与 hypothesis_id 三元组 Jaccard > 0.85 → not novel（store.py:1589-1592）。"""
        goal = _goal(store)
        label = "momentum_signal_v2"
        store.append_journal_entry(goal.goal_id, "session-1", 1, "h1", label, ["a"], ["b"])
        assert store.list_journal_entries(goal.goal_id)[0].label == label
        is_novel, reason = store.check_novelty(goal.goal_id, label, ["other"], ["other"])
        assert is_novel is False
        assert reason.startswith("similar label:")

    def test_regression_flags_and_passes(self, store: GoalStore):
        """不变量：仅 regressed 项被挑出；无回归则 passes=True（store.py:1596-1610）。

        正向前提：先证明有 regressed 项时确实被标记，再断言空集合的通过态。
        """
        goal = _goal(store)
        passes, regressed = store.check_regression(
            goal.goal_id, {"t1": "improved", "t2": "regressed", "t3": "noop"}
        )
        assert passes is False
        assert regressed == ["t2"]
        ok, none = store.check_regression(goal.goal_id, {"t1": "improved"})
        assert ok is True
        assert none == []


# ── workflow: 状态与证据收集 ───────────────────────────────────────────────


class TestWorkflowStateAndCollector:
    def test_set_agent_status_updates_both_maps(self):
        """不变量：set_agent_status 写 agent_statuses，带 error 时写 agent_errors（workflow.py:161-165）。"""
        state = GoalWorkflowState()
        state.set_agent_status("researcher", "running")
        assert state.agent_statuses["researcher"] == "running"
        assert state.agent_errors == {}
        state.set_agent_status("researcher", "failed", error="boom")
        assert state.agent_statuses["researcher"] == "failed"
        assert state.agent_errors["researcher"] == "boom"

    def test_get_summary_omits_error_details_but_copies_statuses(self):
        """不变量：summary 是快照，agent_statuses 拷贝且不含 agent_errors（workflow.py:167-176）。"""
        state = GoalWorkflowState()
        state.status = "running"
        state.set_agent_status("a", "success")
        summary = state.get_summary()
        assert "agent_errors" not in summary
        summary["agent_statuses"]["a"] = "mutated"
        assert state.agent_statuses["a"] == "success"

    def test_collect_appends_evidence_to_real_store(self, store: GoalStore):
        """不变量：collect 返回 1 且 store 计数增 1（workflow.py:190-225, store.py:659-665）。

        正向前提：先确认 0 条，collect 后 count==1，排除「返回 1 但没落库」的假绿。
        """
        goal = _goal(store)
        criterion = store.list_criteria(goal.goal_id)[0]
        assert store.count_evidence(goal.goal_id) == 0
        collector = GoalEvidenceCollector(store, "session-1", goal.goal_id)
        added = collector.collect("researcher", {"answer": "a sufficiently long answer"}, 0)
        assert added == 1
        assert store.count_evidence(goal.goal_id) == 1
        ev = store.list_evidence(goal.goal_id)[0]
        assert ev.criterion_id == criterion.criterion_id
        assert ev.source_provider == "workflow"
        assert ev.source_type == "researcher"

    def test_collect_returns_zero_for_each_guard(self, store: GoalStore):
        """不变量：短答案 / 越界索引 / 无 criterion_id → 0 且不写库（workflow.py:194-208）。

        正向前提：store 初始 0 条且 snapshot 有 criterion，证明 0 来自 guard 而非空库。
        """
        goal = _goal(store)
        collector = GoalEvidenceCollector(store, "session-1", goal.goal_id)
        assert store.count_evidence(goal.goal_id) == 0
        assert collector.collect("a", {"answer": "short"}, 0) == 0
        assert collector.collect("a", {"answer": "a sufficiently long answer"}, 99) == 0
        assert collector.collect("a", {"answer": "a sufficiently long answer"}, -1) == 0
        assert store.count_evidence(goal.goal_id) == 0

    def test_collect_truncates_answer_to_2000_chars(self, store: GoalStore):
        """不变量：collect 写入文本截断为 2000 字符（workflow.py:217）。"""
        goal = _goal(store)
        collector = GoalEvidenceCollector(store, "session-1", goal.goal_id)
        assert collector.collect("a", {"answer": "x" * 5000}, 0) == 1
        assert len(store.list_evidence(goal.goal_id)[0].text) == 2000


# ── workflow: directive / pause / progress ─────────────────────────────────


class TestWorkflowRunnerContracts:
    def test_directives_are_fifo_and_consumed_once(self, tmp_path: Path):
        """不变量：consume_directives 按插入顺序拼接，且清空后返回 None（workflow.py:387-406）。"""
        runner = _runner(tmp_path)
        assert runner.consume_directives() is None
        runner.add_directive("first")
        runner.add_directive("second")
        assert runner.consume_directives() == "first\nsecond"
        assert runner.consume_directives() is None
        runner.add_directive("third")
        assert runner.consume_directives() == "third"

    def test_pause_resume_flip_flags_and_emit_events(self, tmp_path: Path):
        """不变量：pause/resume 翻转 paused/cancelled 并发事件（workflow.py:907-932）。"""
        runner = _runner(tmp_path)
        observer = CollectingObserver()
        runner.subscribe(observer)
        runner.state.status = "running"
        runner.state.current_layer = 2
        runner.pause()
        assert runner.state.paused is True
        assert runner.state.cancelled is False
        pause_events = [e for e, _ in observer.events]
        assert "workflow_paused" in pause_events
        runner.resume()
        assert runner.state.paused is False
        assert runner.state.cancelled is False
        assert "workflow_resumed" in [e for e, _ in observer.events]

    def test_immediate_pause_sets_cancelled_and_can_be_resumed(self, tmp_path: Path):
        """不变量：immediate pause 设置 cancelled + 发事件；resume 清除（workflow.py:915-920,927-932）。"""
        runner = _runner(tmp_path)
        observer = CollectingObserver()
        runner.subscribe(observer)
        assert runner.is_cancelled() is False
        runner.pause(immediate=True)
        assert runner.state.paused is True
        assert runner.is_cancelled() is True
        assert "workflow_cancelled" in [e for e, _ in observer.events]
        runner.resume()
        assert runner.is_cancelled() is False
        assert runner.state.paused is False

    def test_set_agent_status_and_current_layer_via_public_api(self, tmp_path: Path):
        """不变量：runner 的窄接口转发到 state（workflow.py:342-351）。"""
        runner = _runner(tmp_path)
        runner.current_layer = 3
        runner.set_agent_status("researcher", "success")
        assert runner.state.current_layer == 3
        assert runner.state.agent_statuses == {"researcher": "success"}

    def test_get_progress_aggregates_state_and_hook(self, tmp_path: Path):
        """不变量：get_progress 聚合 status/layer/agent 计数（workflow.py:492-524）。

        正向前提：先设置真实状态（running + 2 agents 中 1 success），断言绝对值而非对偶。
        """
        config = GoalWorkflowConfig(
            name="progress-wf",
            description="",
            agents=[
                GoalAgentConfig(id="a", prompt_file=".prompts/a.md"),
                GoalAgentConfig(id="b", prompt_file=".prompts/b.md"),
            ],
            dag={"a": [], "b": ["a"]},
        )
        runner = GoalWorkflowRunner(config=config, session_id="session-1", workspace=tmp_path)
        runner.state.status = "running"
        runner.state.current_layer = 1
        runner.set_agent_status("a", "success")
        assert runner.state.status == "running"
        progress = runner.get_progress()
        assert progress["status"] == "running"
        assert progress["current_layer"] == 1
        assert progress["total_layers"] == 2
        assert progress["agents_total"] == 2
        assert progress["agents_completed"] == 1
        assert progress["evidence_count"] == 0
        assert progress["paused"] is False

    def test_get_progress_reflects_paused_and_hook_evidence(self, tmp_path: Path, store: GoalStore):
        """不变量：progress 反映 paused 与 hook 提供的 evidence_count（workflow.py:495-521）。"""
        runner = _runner(tmp_path, store=store)
        runner.state.status = "paused"
        runner.pause()
        hook = type("Hook", (), {"evidence_count": 3, "completed": False})()
        runner._hook = hook
        progress = runner.get_progress()
        assert progress["paused"] is True
        assert progress["evidence_count"] == 3
        assert progress["hook_completed"] is False

    def test_config_conversion_keeps_branches_and_budget(self):
        """不变量：to_swarm_preset 保留 branches / budget / completion 配置（workflow.py:94-140）。"""
        from agentnodes.apps.goal.workflow import BranchConfig, CompletionConfig

        config = GoalWorkflowConfig(
            name="cfg-wf",
            description="",
            agents=[GoalAgentConfig(id="a", prompt_file=".prompts/a.md", tools=["t"])],
            dag={"a": []},
            completion=CompletionConfig(mode="lite", auto_audit=False, require_all_evidence=False),
            branches=[BranchConfig(condition="x > 1", action="skip", target="b")],
            budget_token=500,
        )
        preset = config.to_swarm_preset()
        assert preset.completion["mode"] == "lite"
        assert preset.completion["require_all_evidence"] is False
        assert preset.branches == [{"condition": "x > 1", "action": "skip", "target": "b", "reason": ""}]
        assert preset.budget_token == 500
        assert preset.agents[0].context["tools"] == ["t"]
