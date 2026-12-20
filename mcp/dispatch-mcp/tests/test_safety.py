"""Dry-run plans, plan tokens and the in-process idempotency cache."""

from __future__ import annotations

import threading
import time

import pytest

from dispatch_mcp import idempotency, safety
from dispatch_mcp.runtime import DispatchMcpError


def _plan(**overrides):
    values = {
        "tool": "delete_task",
        "action": "soft-delete task",
        "arguments": {"task_id": 5},
        "target": {"id": 5, "key": "DSP-5", "version": 3},
    }
    values.update(overrides)
    return safety.Plan(**values)


class TestPlanTokens:
    def test_preview_is_a_non_delete_envelope_with_a_plan(self):
        preview = _plan().preview()
        assert preview["deleted"] is False
        assert preview["status"] == 0
        assert preview["dry_run"] is True
        plan = preview["plan"]
        assert plan["tool"] == "delete_task"
        assert plan["affected_count"] == 1
        assert plan["target"]["key"] == "DSP-5"
        assert plan["plan_token"]
        assert plan["plan_token_expires_at"]

    def test_a_fresh_token_verifies(self):
        plan = _plan()
        token, _ = plan.token()
        plan.verify(token)

    def test_a_token_for_another_target_is_a_conflict(self):
        token, _ = _plan().token()
        changed = _plan(target={"id": 5, "key": "DSP-5", "version": 4})
        with pytest.raises(DispatchMcpError) as caught:
            changed.verify(token)
        assert caught.value.code == "CONFLICT"
        assert "Current state" in str(caught.value)
        assert "version" in str(caught.value)

    def test_a_token_for_other_arguments_is_a_conflict(self):
        token, _ = _plan().token()
        other = _plan(arguments={"task_id": 6})
        with pytest.raises(DispatchMcpError) as caught:
            other.verify(token)
        assert caught.value.code == "CONFLICT"

    def test_an_expired_token_is_rejected(self):
        token, _ = _plan().token(now=time.time() - safety.PLAN_TOKEN_TTL_SECONDS - 10)
        with pytest.raises(DispatchMcpError) as caught:
            _plan().verify(token)
        assert caught.value.code == "INVALID_INPUT"
        assert "expired" in str(caught.value)

    @pytest.mark.parametrize("token", ["", "nope", "123", ".abc", "abc.def", "123.\u00e9"])
    def test_a_malformed_token_is_rejected(self, token):
        with pytest.raises(DispatchMcpError) as caught:
            _plan().verify(token)
        assert caught.value.code == "INVALID_INPUT"
        assert "malformed" in str(caught.value)

    def test_the_token_is_not_the_target_and_cannot_be_forged(self):
        plan = _plan()
        token, _ = plan.token()
        expires, _, digest = token.partition(".")
        forged = f"{expires}.{'0' * len(digest)}"
        with pytest.raises(DispatchMcpError) as caught:
            plan.verify(forged)
        assert caught.value.code == "CONFLICT"


class TestIdempotencyCache:
    def test_without_a_key_every_call_runs(self):
        calls = []
        assert idempotency.run("create_x", None, {}, lambda: calls.append(1) or "ok") == "ok"
        assert idempotency.run("create_x", None, {}, lambda: calls.append(1) or "ok") == "ok"
        assert calls == [1, 1]

    def test_a_repeated_key_replays_the_first_result(self):
        calls = []

        def call():
            calls.append(1)
            return {"id": len(calls)}

        first = idempotency.run("create_x", "k1", {"name": "a"}, call)
        second = idempotency.run("create_x", "k1", {"name": "a"}, call)
        assert first == {"id": 1}
        assert second == {"id": 1, "idempotency_replayed": True}
        assert calls == [1]

    def test_a_reused_key_with_other_arguments_is_rejected(self):
        idempotency.run("create_x", "k1", {"name": "a"}, lambda: {"id": 1})
        with pytest.raises(DispatchMcpError) as caught:
            idempotency.run("create_x", "k1", {"name": "b"}, lambda: {"id": 2})
        assert caught.value.code == "INVALID_INPUT"
        assert "idempotency_key_reused" in str(caught.value)

    def test_a_failed_call_is_not_cached(self):
        attempts = []

        def failing():
            attempts.append(1)
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            idempotency.run("create_x", "k1", {}, failing)
        assert idempotency.run("create_x", "k1", {}, lambda: "ok") == "ok"
        assert attempts == [1]

    @pytest.mark.parametrize("key", ["", "x" * (idempotency.MAX_KEY_LENGTH + 1)])
    def test_an_invalid_key_is_rejected(self, key):
        with pytest.raises(DispatchMcpError) as caught:
            idempotency.run("create_x", key, {}, lambda: "ok")
        assert caught.value.code == "INVALID_INPUT"

    def test_an_expired_entry_is_not_replayed(self):
        assert idempotency.run("create_x", "k1", {}, lambda: {"id": 1}) == {"id": 1}
        slot = ("create_x", "k1")
        entry = idempotency._entries[slot]
        idempotency._entries[slot] = idempotency._Entry(
            entry.fingerprint, time.time() - idempotency.TTL_SECONDS - 1, entry.result
        )
        calls = []
        result = idempotency.run("create_x", "k1", {}, lambda: calls.append(1) or {"id": 2})
        assert result == {"id": 2}
        assert calls == [1]

    def test_expiry_scans_past_a_live_entry(self):
        now = time.time()
        with idempotency._lock:
            idempotency._entries[("a", "1")] = idempotency._Entry(
                "f", now - idempotency.TTL_SECONDS - 1, {"id": 1}
            )
            idempotency._entries[("b", "2")] = idempotency._Entry("f", now, {"id": 2})
            idempotency._expire(now)
            assert ("a", "1") not in idempotency._entries
            assert ("b", "2") in idempotency._entries

    def test_concurrent_duplicates_are_single_flight(self):
        started = threading.Event()
        release = threading.Event()
        calls = []
        results = []

        def call():
            calls.append(1)
            started.set()
            assert release.wait(5)
            return {"id": 1}

        def invoke():
            results.append(idempotency.run("create_x", "k1", {"a": 1}, call))

        leader = threading.Thread(target=invoke)
        leader.start()
        assert started.wait(5)
        follower = threading.Thread(target=invoke)
        follower.start()
        follower.join(0.1)
        assert follower.is_alive()  # waiting, not executing a second create
        release.set()
        leader.join(5)
        follower.join(5)
        assert calls == [1]
        assert results[0] == {"id": 1}
        assert results[1] == {"id": 1, "idempotency_replayed": True}

    def test_a_wait_that_times_out_is_a_conflict(self, monkeypatch):
        monkeypatch.setattr(idempotency, "INFLIGHT_WAIT_SECONDS", 0)
        pending = idempotency._Pending(idempotency._fingerprint({"a": 1}), threading.Event())
        idempotency._inflight[("create_x", "k1")] = pending
        with pytest.raises(DispatchMcpError) as caught:
            idempotency.run("create_x", "k1", {"a": 1}, lambda: "ok")
        assert caught.value.code == "CONFLICT"
        assert "idempotency_in_progress" in str(caught.value)

    def test_a_reused_key_while_in_flight_is_rejected(self):
        pending = idempotency._Pending(idempotency._fingerprint({"a": 1}), threading.Event())
        idempotency._inflight[("create_x", "k1")] = pending
        with pytest.raises(DispatchMcpError) as caught:
            idempotency.run("create_x", "k1", {"a": 2}, lambda: "ok")
        assert caught.value.code == "INVALID_INPUT"
        assert "idempotency_key_reused" in str(caught.value)
