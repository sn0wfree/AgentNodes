"""locus 坐标系 —— 基因位点的稳定身份与内容校验（基因系统仪表①）。

**为什么存在**：共识文档 §5 的三件仪表里，locus 坐标系是另两件的引用底座。
没有它，`rule_check` 里的 `rule_id` 只是一个字符串，
无法回答「这条规则是哪个位点的哪一版」。

**它是什么**：给基因位点一个**稳定 ID + 内容哈希**，让「规则被引用」
这件事可寻址、可 diff、可在目标变异后立刻失配报警。

**它不是什么**（边界来自共识文档 §5 / 裁决③）：

- **不是变异靶面**。AGENTS.md / .rules/rules.md 是**基因组的定义源**，
  按裁决③「登记现状、只读可哈希」——本模块只**读**，不回写，
  不提供任何写入定义源的入口。
- **不是第二套编号**。位点 ID 直接沿用清单里已有的
  `L0-P01…L0-P10` 与 `R-001…R-020`；
  清单的 `content_sha256` 就是本模块的 `text_sha256`。
  同一份事实、一个名字（零平行账本）。
- **不是快照存储**。坐标引用带**哈希短前缀**（`rule:R-002@f6e53199`），
  不复制正文——否则目标变异后要同步两处（与 P5 单一中枢冲突）。

**数据源**：`src/agentnodes/kernel/evolution/gene-locus-manifest-20261206.json`
（与本模块同目录 ⇒ 随包分发；由 `scripts/dev/gene_locus_inventory.py` 生成，
漂移由该脚本的 `--check` 负责）。

**为什么清单在包内**：清单是**运行期数据**（唯一运行时消费方就是本模块），
放在 `docs/` 下等于把运行期依赖放在不会被安装的位置——实测装包布局下
`RuleObserver()` 直接 `FileNotFoundError`。与人读侧的 `.md` 渲染分离：
`docs/design/gene-locus-manifest-20261206.md` 是给人看的，本 JSON 是给机器读的。

**层**：L3（kernel），与 `genome_version.py` 同带——
坐标系是基因组的身份层，版本链是它的历史，两者同层同源。

**只读**：本模块不写任何文件，只读清单 + 校验。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 位点清单 JSON 的文件名（与本模块同目录，随包分发）。
MANIFEST_FILENAME = "gene-locus-manifest-20261206.json"

#: 位点清单 JSON 相对**包目录**的路径（``kernel/evolution/<file>``）。
#: 供打包声明与门禁核对用——包目录相对路径在源码树与装包布局下同义。
MANIFEST_PACKAGE_RELATIVE_PATH = Path("kernel") / "evolution" / MANIFEST_FILENAME


def default_manifest_path() -> Path:
    """默认清单路径（**相对本模块文件解析**，不是相对当前工作目录）。

    **为什么不用 CWD 相对路径**：那样从别的工作目录调用就找不到清单
    （加载失败 → 坐标系整体不可用，而症状是「查不到位点」，难定位）。
    以模块位置反推清单，与调用方的 CWD 无关。

    **为什么不用仓库根相对路径**（旧口径是 `parents[4]`）：那在源码树布局下
    恰好成立（`<repo>/src/agentnodes/kernel/evolution/` 向上 4 层 = 仓库根），
    但装包布局下向上 4 层落到 `site-packages` 的上一级 ⇒ 清单路径错位 ⇒
    `RuleObserver()` 抛 `FileNotFoundError`（实测复现）。
    清单随包分发后，**模块同级**是源码树与装包布局下同一条成立的规则。
    """
    return Path(__file__).resolve().parent / MANIFEST_FILENAME

#: 坐标引用形态：`<gene_id>@<sha8>`。
#: 哈希短前缀是**必须**的——只有 gene_id 不足以定位版本（目标变异后失配），
#: 而复制正文会造成双份真相（与 P5 单一中枢冲突）。
REF_RE = re.compile(
    r"^(?P<gene_id>[A-Za-z0-9][A-Za-z0-9_.-]*)(?:@(?P<sha>[0-9a-f]{8,64}))?$"
)

__all__ = [
    "MANIFEST_FILENAME",
    "MANIFEST_PACKAGE_RELATIVE_PATH",
    "GeneRef",
    "Locus",
    "LocusNotFound",
    "LocusRegistry",
    "default_manifest_path",
    "format_ref",
    "load_registry",
]


class LocusNotFound(KeyError):
    """位点 ID 不在登记集中。"""


@dataclass(frozen=True)
class Locus:
    """一个基因位点（locus）的登记条目。

    字段与清单 JSON 一一对应——这是「同一份事实、一个名字」的落法：
    清单里的 `id` → `gene_id`，
    `content_sha256` → `text_sha256`。
    """

    gene_id: str
    kind: str
    tier: str
    source: str
    start_line: int
    end_line: int
    title: str
    level: str | None
    text_sha256: str
    char_count: int
    version: int
    status: str

    @property
    def text_sha_short(self) -> str:
        """哈希短前缀（坐标引用用）。"""
        return self.text_sha256[:8]

    def ref(self) -> str:
        """本位点的坐标引用（`gene_id@sha8`）。"""
        return format_ref(self.gene_id, self.text_sha256)


@dataclass(frozen=True)
class GeneRef:
    """解析后的坐标引用。"""

    gene_id: str
    text_sha256: str | None = None

    def __str__(self) -> str:
        if self.text_sha256:
            return f"{self.gene_id}@{self.text_sha256[:8]}"
        return self.gene_id


def format_ref(gene_id: str, text_sha256: str) -> str:
    """拼坐标引用：`gene_id@sha8`。"""
    return f"{gene_id}@{text_sha256[:8]}"


@dataclass(frozen=True)
class LocusRegistry:
    """位点登记集（只读）。

    构造后**不可变**——坐标系是身份层，不是状态层；
    位点内容变了就是**另一个版本**，靠 `version` / `text_sha256` 表达，
    不靠改这张表。
    """

    loci: tuple[Locus, ...]
    structural_blocks: tuple[Locus, ...]
    locus_set_sha256: str
    generated_at: str = ""
    policy: str = ""

    # ── 查 ──────────────────────────────────────────────────────────

    @property
    def active_loci(self) -> tuple[Locus, ...]:
        """登记为 active 的位点（不含结构区块）。"""
        return tuple(x for x in self.loci if x.status == "active")

    def get(self, gene_id: str) -> Locus:
        """按 gene_id 取位点；不存在抛 `LocusNotFound`。

        **显式失败**：坐标系答错比答不响更糟——把「没登记」当成「登记了但
        内容不同」会指向错误的修复方向。
        """
        for x in self.loci:
            if x.gene_id == gene_id:
                return x
        for x in self.structural_blocks:
            if x.gene_id == gene_id:
                return x
        raise LocusNotFound(gene_id)

    def find(self, gene_id: str) -> Locus | None:
        """按 gene_id 取位点；不存在返回 None。"""
        try:
            return self.get(gene_id)
        except LocusNotFound:
            return None

    def list_loci(self) -> tuple[Locus, ...]:
        """全部登记位点（原则级 + 结构区块）。"""
        return self.loci + self.structural_blocks

    # ── 坐标引用 ────────────────────────────────────────────────────

    def resolve(self, ref: str) -> GeneRef:
        """解析坐标引用。

        接受两种形态：裸 `gene_id`（无版本锚）与 `gene_id@sha8`。
        裸引用**不校验哈希**（它本来就没有版本信息）。
        """
        m = REF_RE.match(ref.strip())
        if not m:
            raise ValueError(f"malformed gene reference: {ref!r}")
        return GeneRef(m.group("gene_id"), m.group("sha"))

    def resolve_strict(self, ref: str) -> Locus:
        """解析坐标引用并**校验版本锚**。

        带哈希前缀时：位点必须已登记，且当前哈希必须与引用一致——
        目标变异后立刻失配报警（这是「可 diff」的落点）。
        不带前缀时：只要求位点已登记（宽松模式，允许跨版本引用）。
        """
        parsed = self.resolve(ref)
        locus = self.get(parsed.gene_id)
        if parsed.text_sha256:
            if not locus.text_sha256.startswith(parsed.text_sha256):
                raise ValueError(
                    f"stale gene reference {ref!r}: "
                    f"{parsed.gene_id} is now {locus.text_sha_short}"
                )
        return locus

    def verify_text_sha256(self, gene_id: str, text: str) -> bool:
        """校验某段文本是否就是该位点当前的内容。

        规范化口径与清单生成器一致（去行尾空白、去首尾空行、统一 LF），
        因此这里的判定与 `--check` 的判定同口径。
        """
        locus = self.get(gene_id)
        return _sha256_normalized(text) == locus.text_sha256

    def ref_for(self, gene_id: str) -> str:
        """该位点的当前坐标引用。"""
        return self.get(gene_id).ref()

    # ── 集合指纹 ────────────────────────────────────────────────────

    def compute_set_sha256(self) -> str:
        """按清单口径重算集合指纹。

        与清单里的 `locus_set_sha256` 同算法（逐条 `id=sha` 串起来
        再哈希），所以能用来判断「登记集与清单是否还一致」。
        """
        return _sha256_text(
            "\n".join(f"{x.gene_id}={x.text_sha256}" for x in self.loci)
        )

    def verify_set_sha256(self) -> bool:
        """登记集自洽性：重算指纹 == 清单登记的指纹。"""
        return self.compute_set_sha256() == self.locus_set_sha256


def _normalize(text: str) -> str:
    """规范化：统一 LF → 去行尾空白 → 去首尾空行 → 末尾补一个换行。

    **必须与清单生成器同口径**（`gene_locus_inventory.py` 的 `_normalize`），
    否则这里算出的哈希与清单里的对不上——两处口径分叉是这类模块最常见的坑。
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    body = [line.rstrip() for line in lines]
    while body and not body[0]:
        body.pop(0)
    while body and not body[-1]:
        body.pop()
    return "\n".join(body) + "\n"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_normalized(text: str) -> str:
    return _sha256_text(_normalize(text))


def _locus_from_dict(raw: dict[str, Any]) -> Locus:
    """清单条目 → `Locus`（字段改名，不改语义）。"""
    return Locus(
        gene_id=str(raw["id"]),
        kind=str(raw.get("kind") or ""),
        tier=str(raw.get("tier") or ""),
        source=str(raw.get("source") or ""),
        start_line=int(raw["start_line"]),
        end_line=int(raw["end_line"]),
        title=str(raw.get("title") or ""),
        level=raw.get("level"),
        text_sha256=str(raw["content_sha256"]),
        char_count=int(raw.get("char_count") or 0),
        version=int(raw.get("version") or 1),
        status=str(raw.get("status") or "active"),
    )


def load_registry(
    manifest_path: str | Path | None = None,
) -> LocusRegistry:
    """从位点清单 JSON 载入坐标系。

    :param manifest_path: 清单路径；None = 走默认路径
        （相对本模块目录，源码树与装包布局同义）。
    :raises FileNotFoundError: 清单不存在（消息含排查提示）。
    :raises ValueError: 清单结构不合法（缺字段 / ID 重复）。
    """
    path = Path(manifest_path) if manifest_path is not None else default_manifest_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"locus manifest not found: {path}（位点清单是运行期数据，"
            f"应随包分发在 agentnodes/{MANIFEST_PACKAGE_RELATIVE_PATH.as_posix()}；"
            f"源码仓可用 python scripts/dev/gene_locus_inventory.py --write 重新生成）"
        )
    raw = json.loads(path.read_text(encoding="utf-8"))
    return registry_from_payload(raw)


def registry_from_payload(raw: dict[str, Any]) -> LocusRegistry:
    """清单 dict → `LocusRegistry`（校验 ID 唯一）。"""
    loci = tuple(_locus_from_dict(x) for x in raw.get("loci") or ())
    blocks = tuple(_locus_from_dict(x) for x in raw.get("structural_blocks") or ())
    ids = [x.gene_id for x in loci + blocks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate gene_id in manifest: {sorted(dupes)}")
    return LocusRegistry(
        loci=loci,
        structural_blocks=blocks,
        locus_set_sha256=str(raw.get("locus_set_sha256") or ""),
        generated_at=str(raw.get("generated_at") or ""),
        policy=str(raw.get("policy") or ""),
    )
