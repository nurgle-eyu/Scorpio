import asyncio
import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest

from companion_core.config import load_config
from companion_core.eval.budget import RealEvalBudget

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("phase_handoff", ROOT / "scripts/phase_handoff.py")
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


@pytest.mark.parametrize("slot", ["chat", "writing", "memory", "embedding"])
def test_reject_inline_credential_before_validation(tmp_path, slot):
    path = tmp_path / "config.yaml"
    path.write_text(f"models:\n  {slot}:\n    api_key: private-test-value\n", encoding="utf-8")
    with pytest.raises(ValueError, match="api_key_env") as error:
        load_config(path, load_env=False)
    assert "private-test-value" not in str(error.value)


@pytest.mark.parametrize("enabled,limit", [("", "1"), ("1", ""), ("1", "NaN"), ("1", "-1")])
def test_real_eval_requires_opt_in_and_budget(monkeypatch, tmp_path, enabled, limit):
    monkeypatch.setenv("COMPANION_CHAT_API_KEY", "test-only")
    monkeypatch.setenv("COMPANION_REAL_EVAL", enabled)
    monkeypatch.setenv("COMPANION_REAL_EVAL_MAX_USD", limit)
    with pytest.raises(ValueError):
        RealEvalBudget(tmp_path)


async def test_paid_calls_share_budget_and_lost_response_stays_reserved(monkeypatch, tmp_path):
    monkeypatch.setenv("COMPANION_REAL_EVAL", "1")
    monkeypatch.setenv("COMPANION_REAL_EVAL_MAX_USD", "1.05")
    budget = RealEvalBudget(tmp_path)
    sent = []

    async def send():
        sent.append(1)
        await asyncio.sleep(0)
        raise TimeoutError

    results = await asyncio.gather(
        *(budget.dispatch(Decimal("0.55"), send) for _ in range(2)), return_exceptions=True
    )
    assert len(sent) == 1
    assert {type(result) for result in results} == {TimeoutError, ValueError}
    with pytest.raises(ValueError, match="exhausted"):
        await RealEvalBudget(tmp_path).dispatch(Decimal("0.55"), send)
    assert len(sent) == 1


def test_one_handoff_claim_then_resume_existing_receipt(tmp_path):
    path = tmp_path / "state.json"
    state = json.loads((ROOT / "docs/PHASE_STATE.json").read_text(encoding="utf-8"))
    state.update(auto_handoff_enabled=True, overall_status="running", current_phase="phase_1")
    state["phases"]["phase_1"] = dict(
        status="completed",
        exit_gate_passed=True,
        next_phase="phase_2",
        handoff_conversation_id=None,
    )
    state["phases"]["phase_2"]["status"] = "pending"
    path.write_text(json.dumps(state), encoding="utf-8")

    def claim(_):
        try:
            return handoff.transition(path, "phase_1", "claim")
        except (ValueError, OSError):
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        tokens = [token for token in pool.map(claim, range(8)) if token]
    assert len(tokens) == 1
    token = tokens[0]
    with pytest.raises(ValueError):
        handoff.transition(path, "phase_3", "send", token)
    assert handoff.transition(path, "phase_2", "send", token) == token
    with pytest.raises(ValueError):
        handoff.transition(path, "phase_2", "send", token)
    with pytest.raises(ValueError):
        handoff.transition(path, "phase_1", "activate", token, "target", "turbo")
    handoff.transition(path, "phase_1", "receipt", token, "target")
    with pytest.raises(ValueError):
        handoff.transition(path, "phase_1", "activate", token, "target", "default")
    with pytest.raises(ValueError):
        handoff.transition(path, "phase_1", "receipt", token, "other")
    assert json.loads(path.read_text(encoding="utf-8"))["current_phase"] == "phase_1"
    handoff.transition(path, "phase_1", "activate", token, "target", "turbo")
    assert json.loads(path.read_text(encoding="utf-8"))["current_phase"] == "phase_2"
