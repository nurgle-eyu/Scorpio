"""Anonymous side-by-side blind evaluation pack exporter & ballot scorer."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.eval.ab_matrix import ABMatrixResult


class BlindItemKey(BaseModel):
    """Hidden mapping from anonymized Candidate A/B back to true variant IDs."""

    item_id: str
    scenario_id: str
    scenario_title: str
    candidate_a_variant: str
    candidate_b_variant: str


class BlindEvalPack(BaseModel):
    """Exported anonymous blind evaluation pack metadata."""

    run_id: str
    left_variant: str
    right_variant: str
    item_count: int
    markdown_path: str
    key_path: str
    items: list[BlindItemKey] = Field(default_factory=list)


class BlindBallot(BaseModel):
    """Single human reviewer rating for one blind item."""

    item_id: str
    human_like_winner: Literal["A", "B", "tie"]
    in_character_winner: Literal["A", "B", "tie"]
    continuity_winner: Literal["A", "B", "tie"]
    overall_winner: Literal["A", "B", "tie"]
    notes: str = ""


def export_blind_eval_pack(
    ab_result: ABMatrixResult,
    output_dir: str | Path,
    *,
    run_id: str,
    left_variant_id: str = "char_raw_persona",
    right_variant_id: str = "mem_r2_hybrid",
    seed: int = 42,
) -> BlindEvalPack:
    """Export anonymized Candidate A vs Candidate B Markdown + separate JSON key."""
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    by_id = {v.spec.variant_id: v for v in ab_result.variants}
    left = by_id.get(left_variant_id) or ab_result.variants[0]
    right = by_id.get(right_variant_id) or ab_result.variants[-1]

    left_by_scen = {s.scenario_id: s for s in left.diagnostic.scenarios}
    right_by_scen = {s.scenario_id: s for s in right.diagnostic.scenarios}

    rng = random.Random(seed)
    keys: list[BlindItemKey] = []
    md_lines: list[str] = [
        f"# 匿名人工盲评包（Run: {run_id}）",
        "",
        "> 说明：每题已随机打乱 **Candidate A** 与 **Candidate B** 顺序，请盲评以下三个维度：",
        "> 1. **像真人**（无模型腔、无客服套话/三段式说教）",
        "> 2. **像该角色**（口语风格稳定、自然贴合人设）",
        "> 3. **有相处连续感**（自然接住前文情绪、承诺与共同记忆）",
        "",
    ]

    for idx, scen_id in enumerate(sorted(left_by_scen.keys()), start=1):
        if scen_id not in right_by_scen:
            continue
        s_left = left_by_scen[scen_id]
        s_right = right_by_scen[scen_id]
        swap = rng.choice([True, False])
        cand_a_var = right.spec.variant_id if swap else left.spec.variant_id
        cand_b_var = left.spec.variant_id if swap else right.spec.variant_id
        cand_a_tr = s_right.transcript if swap else s_left.transcript
        cand_b_tr = s_left.transcript if swap else s_right.transcript

        item_id = f"blind_{idx:02d}"
        keys.append(
            BlindItemKey(
                item_id=item_id,
                scenario_id=scen_id,
                scenario_title=s_left.title,
                candidate_a_variant=cand_a_var,
                candidate_b_variant=cand_b_var,
            )
        )

        md_lines.append(f"## 题目 {idx:02d}（`{item_id}`）— {s_left.title}")
        md_lines.append("")
        md_lines.append("### Candidate A")
        for turn in cand_a_tr:
            md_lines.append(f"- **用户** ({turn['mode']}): {turn['user']}")
            md_lines.append(f"- **伴侣**: {turn['assistant']}")
        md_lines.append("")
        md_lines.append("### Candidate B")
        for turn in cand_b_tr:
            md_lines.append(f"- **用户** ({turn['mode']}): {turn['user']}")
            md_lines.append(f"- **伴侣**: {turn['assistant']}")
        md_lines.append("")
        md_lines.append("### 评审打分（勾选 A / B / 平局）")
        md_lines.append("- 像真人：[ ] A  [ ] B  [ ] 平局")
        md_lines.append("- 像该角色：[ ] A  [ ] B  [ ] 平局")
        md_lines.append("- 有相处连续感：[ ] A  [ ] B  [ ] 平局")
        md_lines.append("- 综合胜出：[ ] A  [ ] B  [ ] 平局")
        md_lines.append("")
        md_lines.append("---")
        md_lines.append("")

    md_path = out_root / "blind_eval_pack.md"
    key_path = out_root / "blind_eval_key.json"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    key_path.write_text(
        json.dumps([k.model_dump() for k in keys], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return BlindEvalPack(
        run_id=run_id,
        left_variant=left.spec.variant_id,
        right_variant=right.spec.variant_id,
        item_count=len(keys),
        markdown_path=str(md_path),
        key_path=str(key_path),
        items=keys,
    )


def score_blind_ballots(
    keys: list[BlindItemKey], ballots: list[BlindBallot]
) -> dict[str, dict[str, float]]:
    """Decode anonymized ballots using `keys` and compute win rates per true variant."""
    key_map = {k.item_id: k for k in keys}
    wins: dict[str, int] = {}
    totals: dict[str, int] = {}

    for ballot in ballots:
        key = key_map.get(ballot.item_id)
        if key is None:
            continue
        for var in (key.candidate_a_variant, key.candidate_b_variant):
            totals[var] = totals.get(var, 0) + 1
            wins.setdefault(var, 0)
        if ballot.overall_winner == "A":
            wins[key.candidate_a_variant] += 1
        elif ballot.overall_winner == "B":
            wins[key.candidate_b_variant] += 1

    return {
        var: {
            "wins": float(wins.get(var, 0)),
            "total": float(totals[var]),
            "win_rate": round(wins.get(var, 0) / totals[var], 4) if totals[var] else 0.0,
        }
        for var in sorted(totals.keys())
    }
