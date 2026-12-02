"""Case-graph schema — the typed model the case-analysis skill produces.

A case graph is a node/edge structure: Party / Claim / Event / Evidence /
Issue are the nodes, Relation edges connect parties, and the remaining
edges are typed references (event→party/evidence, evidence→claim,
limitation/fee→claim, claim→party). The host collects the graph via
chak structured output (``asend(..., returns=CaseGraph)``); the model
never writes raw JSON, so type/date/enum/reference validation lives in
this module only.

The cross-reference rules below mirror the former scripts/graph_validate.py;
they now run inside the model instead of as a separate CLI pass.
"""

from __future__ import annotations

import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

PartyRole = Literal["plaintiff", "defendant", "third"]
PartyKind = Literal["individual", "company", "organization"]
ClaimType = Literal["payment", "confirmation", "change"]
RelationType = Literal["contract", "tort", "employment", "family",
                       "property", "loan", "other"]
EvidenceForm = Literal["document", "electronic", "witness", "physical",
                       "audio_video"]
Verdict = Literal["in-time", "expired", "borderline"]


class Party(BaseModel):
    """当事人节点"""

    id: str = Field(description="节点 id，如 P1")
    name: str = Field(description="当事人名称")
    role: PartyRole = Field(description="诉讼地位：原告/被告/第三人")
    kind: PartyKind = Field(description="主体类型：个人/公司/组织")
    note: str | None = Field(default=None, description="补充说明，可空")


class Claim(BaseModel):
    """诉请节点"""

    id: str = Field(description="节点 id，如 C1")
    type: ClaimType = Field(description="诉的类型：给付/确认/变更")
    description: str = Field(description="诉请内容")
    amount: float | None = Field(
        default=None, description="标的金额（人民币元），无金额置 null")
    legal_basis: str | None = Field(default=None, description="法律依据条文，可空")
    party: str = Field(description="提出方 party id")
    against: str = Field(description="相对方 party id")


class Relation(BaseModel):
    """当事人之间的法律关系边（from→to）"""

    id: str = Field(description="边 id，如 R1")
    from_: str = Field(alias="from", description="起点 party id")
    to: str = Field(description="终点 party id")
    type: RelationType = Field(description="关系类型")
    description: str | None = Field(default=None, description="关系描述，可空")
    start: datetime.date | None = Field(default=None, description="起始日，可空")
    end: datetime.date | None = Field(default=None, description="终止日，可空")


class Event(BaseModel):
    """事实时间线节点"""

    id: str = Field(description="节点 id，如 E1")
    date: datetime.date = Field(description="发生日期，YYYY-MM-DD")
    title: str = Field(description="事件标题")
    description: str | None = Field(default=None, description="详情，可空")
    parties: list[str] = Field(
        default_factory=list, description="涉及的 party id 列表")
    evidence: list[str] = Field(
        default_factory=list, description="佐证的 evidence id 列表")


class Evidence(BaseModel):
    """证据节点"""

    id: str = Field(description="节点 id，如 V1")
    name: str = Field(description="证据名称")
    path: str | None = Field(
        default=None, description="文件在案卷目录内的实际相对路径，可空")
    form: EvidenceForm = Field(description="证据形式")
    proves: list[str] = Field(
        default_factory=list, description="指向被证明的 claim id 列表")
    note: str | None = Field(default=None, description="说明，可空")


class Issue(BaseModel):
    """争议焦点节点"""

    id: str = Field(description="节点 id，如 I1")
    title: str = Field(description="焦点标题")
    claims: list[str] = Field(
        default_factory=list, description="涉及的 claim id 列表")
    summary: str | None = Field(default=None, description="双方主张摘要，可空")


class Interruption(BaseModel):
    """时效中断事由"""

    date: datetime.date = Field(description="中断日期")
    type: Literal["suit", "demand", "agreement"] = Field(
        description="中断类型：起诉/主张权利/义务人同意履行")
    note: str | None = Field(default=None, description="说明，可空")


class Limitation(BaseModel):
    """诉请的诉讼时效判定（挂到 claim 节点上）"""

    claim: str = Field(description="claim id")
    period_years: int = Field(description="时效期间（年）")
    basis: str | None = Field(default=None, description="法律依据，可空")
    start: datetime.date | None = Field(default=None, description="起算日，可空")
    expiry: datetime.date = Field(description="到期日")
    interruptions: list[Interruption] = Field(
        default_factory=list, description="中断记录")
    verdict: Verdict = Field(description="判定结论")


class Fee(BaseModel):
    """诉请的诉讼费测算（挂到 claim 节点上）"""

    claim: str = Field(description="claim id")
    amount: float = Field(description="计费基数（元）")
    fee: float = Field(description="诉讼费（元）")
    halved: bool = Field(default=False, description="是否减半（调解/撤诉/简易程序）")
    breakdown: str | None = Field(default=None, description="分段累计明细，可空")


class CaseGraph(BaseModel):
    """案件图谱：节点表 + 边表。

    Nodes: parties / claims / events / evidence / issues.
    Edges: relations (party→party) plus typed references on the other
    tables. 时效与诉讼费必须来自确定性脚本的输出，禁止心算。
    """

    schema: Literal[1] = 1
    case: str = Field(description="案件名称")
    parties: list[Party] = Field(description="当事人节点")
    claims: list[Claim] = Field(description="诉请节点")
    relations: list[Relation] = Field(
        default_factory=list, description="当事人关系边")
    events: list[Event] = Field(
        default_factory=list, description="事实时间线节点")
    evidence: list[Evidence] = Field(
        default_factory=list, description="证据节点")
    issues: list[Issue] = Field(
        default_factory=list, description="争议焦点节点")
    limitation: list[Limitation] = Field(
        default_factory=list, description="各诉请时效判定")
    fees: list[Fee] = Field(
        default_factory=list, description="各诉请诉讼费测算")

    @model_validator(mode="after")
    def _check_references(self) -> "CaseGraph":
        """Cross-reference integrity: every edge must point at a real node."""
        party_ids = {p.id for p in self.parties}
        claim_ids = {c.id for c in self.claims}
        evidence_ids = {v.id for v in self.evidence}

        for i, r in enumerate(self.relations):
            for end in ("from_", "to"):
                ref = getattr(r, end)
                if party_ids and ref not in party_ids:
                    raise ValueError(
                        f"relations[{i}].{end} references unknown party {ref!r}")

        for i, c in enumerate(self.claims):
            for end in ("party", "against"):
                ref = getattr(c, end)
                if party_ids and ref not in party_ids:
                    raise ValueError(
                        f"claims[{i}].{end} references unknown party {ref!r}")

        for i, e in enumerate(self.events):
            for ref in e.parties:
                if party_ids and ref not in party_ids:
                    raise ValueError(
                        f"events[{i}].parties references unknown party {ref!r}")
            for ref in e.evidence:
                if evidence_ids and ref not in evidence_ids:
                    raise ValueError(
                        f"events[{i}].evidence references unknown evidence {ref!r}")

        for i, v in enumerate(self.evidence):
            for ref in v.proves:
                if claim_ids and ref not in claim_ids:
                    raise ValueError(
                        f"evidence[{i}].proves references unknown claim {ref!r}")

        for i, issue in enumerate(self.issues):
            for ref in issue.claims:
                if claim_ids and ref not in claim_ids:
                    raise ValueError(
                        f"issues[{i}].claims references unknown claim {ref!r}")

        for i, row in enumerate(self.limitation):
            if claim_ids and row.claim not in claim_ids:
                raise ValueError(
                    f"limitation[{i}].claim references unknown claim {row.claim!r}")

        for i, row in enumerate(self.fees):
            if claim_ids and row.claim not in claim_ids:
                raise ValueError(
                    f"fees[{i}].claim references unknown claim {row.claim!r}")

        return self
