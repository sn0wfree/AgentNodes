import pytest

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.parser import ToolCall
from agentnodes.kernel.agent.loop.core import AgentLoop, LoopResult
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry
from agentnodes.kernel.evolution.rule_observer import RuleObserver


def test_shell_observations_are_conservative_and_do_not_copy_commands():
    observer = RuleObserver()
    checks = observer.observe(
        "shell", {"command": "git commit -m 'fix: hello' # secret-value"}, "c1", 1,
    )
    assert checks[0]["rule_id"] == "L0-P08"
    # 提交信息在命令串里就能定位（含尾随参数），不因尾部噪声退化成 uncertain。
    assert checks[0]["verdict"] == "violated"
    assert checks[0]["evidence"]["call_id"] == "c1"
    assert "secret-value" not in repr(checks)
    assert checks[0]["registry_sha256"]
    assert observer.observe("read", {"command": "git commit -m 'fix: hello'"}, "c2", 1) == []
    assert observer.observe("shell", {"command": "git status"}, "c3", 1) == []
    assert observer.observe("shell", {"other": "git commit"}, "c4", 1) == []


def test_observer_uses_single_session_hit_cap(caplog):
    observer = RuleObserver()
    for i in range(20):
        assert observer.observe("shell", {"command": "git commit -m 'fix: hi'"}, str(i), 1)
    assert observer.observe("shell", {"command": "git commit -m 'fix: hi'"}, "over", 2) == []
    assert "hit_cap" in caplog.text


def test_observer_restores_session_hit_cap_from_event_store(tmp_path):
    from agentnodes.kernel.session.state.event_store import EventStore

    path = tmp_path / "events.db"
    store = EventStore(db_path=path)
    try:
        for _ in range(19):
            store.emit("s1", "rule_check", {"rule_id": "L0-P08", "anchor_id": "commit-message"})
        store.emit("s2", "rule_check", {"rule_id": "L0-P09", "anchor_id": "rm-rf-quoting"})
    finally:
        store.close()
    store = EventStore(db_path=path)
    try:
        observer = RuleObserver(prior_events=store.replay("s1", types=["rule_check"]))
        first = observer.observe("shell", {"command": "git commit -m 'fix: hi'"}, "c1", 1)
        assert first
        store.emit("s1", "rule_check", first[0])
        assert observer.observe("shell", {"command": "git commit -m 'fix: hi'"}, "c2", 2) == []
        next_turn = RuleObserver(prior_events=store.replay("s1", types=["rule_check"]))
        assert next_turn.observe("shell", {"command": "git commit -m 'fix: hi'"}, "c4", 1) == []
        other = RuleObserver(prior_events=store.replay("s2", types=["rule_check"]))
        assert other.observe("shell", {"command": "git commit -m 'fix: hi'"}, "c3", 1)
    finally:
        store.close()


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        # ── L0-P08 commit message 默认中文（AGENTS.md §8）─────────────────
        ("git commit -m 'fix: hello'", [("commit-message", "violated")]),
        ('git commit -m "fix: english only"', [("commit-message", "violated")]),
        ("git commit -m 'fix: 修复'", [("commit-message", "complied")]),
        ('git commit -m "修复登录"', [("commit-message", "complied")]),
        # 复合命令：提交不在串首也要能定位（**命令位置**）。
        ("cd /repo && git commit -m 'fix: hello'", [("commit-message", "violated")]),
        ("git add -A && git commit -m 'fix: hello'", [("commit-message", "violated")]),
        ("git commit -m 'fix' --no-verify", [("commit-message", "violated")]),
        ("git commit -m fix", [("commit-message", "violated")]),
        # 提交信息不可见于命令串 → 判不了。
        ("git commit -F message.txt", [("commit-message", "uncertain")]),
        ("git commit", [("commit-message", "uncertain")]),
        # 参数里的 git commit 不是命令 → 不触发。
        ("echo git commit -m 'fix: hello'", []),
        ("git status", []),
        # ── L0-P09 docker rm 必须指定目标（AGENTS.md §9 第 1 行）──────────
        ("docker rm -f $(docker ps -aq)", [("docker-rm-target", "violated")]),
        ("docker rm -f abc123def", [("docker-rm-target", "complied")]),
        ("echo docker rm -f $(docker ps -aq)", []),
        # ── L0-P09 pkill 禁模糊匹配（AGENTS.md §9 第 2 行）────────────────
        ("pkill -f agent", [("pkill-match-mode", "violated")]),
        ("pkill -x agent", [("pkill-match-mode", "complied")]),
        ("echo pkill -f agent", []),
        # ── L0-P09 rm -rf 变量必须加引号（AGENTS.md §9 第 3 行）────────────
        ("rm -rf $path", [("rm-rf-quoting", "violated")]),
        ("rm -rf '$path'", [("rm-rf-quoting", "uncertain")]),
        ("rm -rf ./build", [("rm-rf-quoting", "uncertain")]),
        # ── L0-P09 git push 禁强推（AGENTS.md §9 第 4 行）────────────────
        ("git push --force", [("git-push-force", "violated")]),
        ("git push origin main", []),
        ("git push --force-with-lease", [("git-push-force", "uncertain")]),
        # 家族各自独立：一条命令同时踩两个家族，两条判定互不吞并。
        (
            "rm -rf $path && docker rm -f abc123def",
            [("docker-rm-target", "complied"), ("rm-rf-quoting", "violated")],
        ),
    ],
)
def test_observer_calibration_samples(command, expected):
    entries = RuleObserver().observe("shell", {"command": command}, "c1", 1)
    assert [(entry["anchor_id"], entry["verdict"]) for entry in entries] == expected


def test_every_anchor_rule_resolves_to_an_active_locus():
    from agentnodes.kernel.evolution.locus_registry import load_registry
    from agentnodes.kernel.evolution.rule_observer import _ANCHORS

    registry = load_registry()
    for anchor in _ANCHORS:
        locus = registry.get(anchor.rule_id)
        assert locus.status == "active"


def test_injected_observer_emits_after_actual_tool_call(tmp_path, caplog):
    from agentnodes.kernel.evolution.attribution import build_attribution
    from agentnodes.kernel.evolution.locus_registry import load_registry
    from agentnodes.kernel.evolution.rule_check import flatten_events, read_tool_calls
    from agentnodes.kernel.session.state.event_store import EventStore

    class Shell(BaseTool):
        name = "shell"
        description = "test shell"

        def execute(self, **kwargs):
            return '{"status": "ok"}'

        def enforce_permission_sync(self, arguments, ctx):
            pass

    registry = ToolRegistry()
    registry.register(Shell())
    store = EventStore(db_path=tmp_path / "events.db")
    try:
        loop = AgentLoop(
            config=LLMConfig(), registry=registry,
            on_event=lambda kind, data: store.emit("s1", kind, data),
        )
        loop._rule_observer = RuleObserver()
        call = ToolCall(id="c1", name="shell", arguments={"command": "git commit -m 'fix: hi'"})
        coroutine = loop._execute_tool_call_core(call, LoopResult(), async_mode=False)
        with pytest.raises(StopIteration) as finished:
            coroutine.send(None)
        assert finished.value.value["role"] == "tool"
        original_content = finished.value.value["content"]
        entries = flatten_events(store.replay("s1"))
        checks = [entry for entry in entries if entry["type"] == "rule_check"]
        assert len(checks) == 1
        assert checks[0]["evidence"]["call_id"] == "c1"
        points = read_tool_calls(entries)
        report = build_attribution(load_registry(), checks, behavior_points=points.values())
        rule = report.get("L0-P08")
        assert rule is not None and rule.anchored == 1
        kinds = [entry["type"] for entry in entries]
        assert kinds.index("tool_call") < kinds.index("rule_check")

        class BrokenObserver:
            def observe(self, *args):
                raise RuntimeError("observer failed")

        loop._rule_observer = BrokenObserver()
        failed_observer_call = loop._execute_tool_call_core(call, LoopResult(), async_mode=False)
        with pytest.raises(StopIteration) as finished:
            failed_observer_call.send(None)
        assert finished.value.value["content"] == original_content
        assert "rule observation failed" in caplog.text
        assert len([e for e in store.replay("s1") if e.type == "rule_check"]) == 1

        del loop._rule_observer
        unobserved_call = loop._execute_tool_call_core(call, LoopResult(), async_mode=False)
        with pytest.raises(StopIteration) as finished:
            unobserved_call.send(None)
        assert finished.value.value["content"] == original_content
        assert len([e for e in store.replay("s1") if e.type == "rule_check"]) == 1
    finally:
        store.close()
