"""Provider quota failover uses complete profile snapshots and durable calls."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from test_task_run_v2 import owner
from test_task_run_v2_guards import queued


def _profile(profile_id, *, model, endpoint, key, effort="high", context=1048576, input_tokens=1048576, output=393216):
    return {
        "id": profile_id,
        "name": profile_id,
        "base_url": endpoint,
        "model": model,
        "api_key": key,
        "model_family": "fixture-family",
        "thinking": "enabled",
        "reasoning_effort": effort,
        "output_limit_tokens": output,
        "max_context_tokens": context,
        "max_input_tokens": input_tokens,
        "timeout": 120,
    }


def _capacity(*_args):
    return {
        "max_output_tokens": 393216,
        "context_tokens": 1048576,
        "safety_margin_tokens": 4096,
        "estimate_method": "fixture",
        "source_uri_or_config": "fixture model_capacities.json",
        "output_limit_parameter": "max_tokens",
    }


def _configure(tmp_path, monkeypatch, *, fallback=True):
    public = tmp_path / "quota-model-settings.json"
    private = tmp_path / "quota-private-roles.json"
    primary = _profile(
        "primary-key", model="primary-model", endpoint="https://primary.example/v1",
        key="primary-private-secret", effort="high", context=1048576, input_tokens=1048576,
    )
    backup = _profile(
        "backup-key", model="backup-model", endpoint="https://backup.example/v1",
        key="backup-private-secret", effort="max", context=1048576, input_tokens=1048576,
    )
    config = {
        "active_id": "primary-key",
        "profiles": [primary, backup],
        "model_roles": {"generation": "primary-key"},
        "workflow_roles": {"generation_repair": "primary-key"},
    }
    if fallback:
        config["workflow_role_fallbacks"] = {"generation_repair": ["backup-key"]}
    public.write_text(json.dumps(config), encoding="utf-8")
    private.write_text(json.dumps({"profiles": [], "roles": {}}), encoding="utf-8")
    monkeypatch.setenv("MODEL_SETTINGS_FILE", str(public))
    monkeypatch.setenv("AIEDU_ROLE_SETTINGS_FILE", str(private))
    monkeypatch.setenv("AIEDU_PROVIDER_RATE_LIMIT_COOLDOWN_FILE", str(tmp_path / "provider-rate-limit-cooldowns.json"))
    monkeypatch.setattr("app.v2.inference.get_capacity", _capacity)
    from app.config import settings
    from app.v2 import inference
    with inference._QUOTA_COOLDOWN_LOCK:
        inference._QUOTA_COOLDOWN.clear()
    with inference._RATE_LIMIT_COOLDOWN_LOCK:
        inference._RATE_LIMIT_COOLDOWN.clear()
    monkeypatch.setattr(settings, "v2_allow_paid", True)
    return primary, backup


def _run_state(client):
    from app.db import SessionLocal
    from app.v2.runtime import claim_root, job, load
    created, run = queued(client)
    lease = claim_root(run["run_id"], "quota-failover-worker")
    with SessionLocal() as db:
        state = load(job(db, run["run_id"]).state_json)
    return created, run, lease, state


def _invoke(client, monkeypatch, provider_factory, *, profile=None):
    from app.v2.inference import invoke
    created, run, lease, state = _run_state(client)
    kwargs = dict(stage="fixture", unit_id="unit", data={"fixture": True}, system="fixture",
                  role="generation", provider_factory=provider_factory, key="quota-fixture")
    if profile is not None:
        kwargs["profile"] = profile
    output, audit = invoke(run["run_id"], "quota-failover-worker", lease["epoch"], state, **kwargs)
    return output, audit, created


def test_primary_success_keeps_primary_profile_identity(client, tmp_path, monkeypatch):
    primary, _ = _configure(tmp_path, monkeypatch)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def complete_json(self, *_args, **_kwargs):
            seen.append("primary")
            return {"ok": True}, 1, {"total_tokens": 2}

    output, audit, _ = _invoke(client, monkeypatch, lambda _profile: Provider())
    assert output == {"ok": True}
    assert seen == ["primary"]
    assert audit["profile_id"] == "primary-key"
    assert audit["used_profile_id"] == "primary-key"
    assert "quota_failover" not in audit
    assert primary["api_key"] not in json.dumps(audit)


def test_quota_429_fails_over_to_max_profile_with_new_durable_call(client, tmp_path, monkeypatch):
    _, backup = _configure(tmp_path, monkeypatch)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            seen.append({
                "profile_id": self.profile.llm_profile_id,
                "endpoint": self.profile.llm_base_url,
                "key": self.profile.llm_api_key,
                "effort": self.profile.llm_reasoning_effort,
            })
            if self.profile.llm_profile_id == "primary-key":
                from app.v2.inference import AttemptFailure
                raise AttemptFailure(
                    "PROVIDER_HTTP_429", "failed",
                    diagnostics={
                        "http_status": 429,
                        "provider_error_excerpt": '{"error":{"code":"insufficient_quota","message":"quota exhausted"}}',
                        "quota_exhausted": True,
                    },
                )
            return {"ok": True, "used": "backup-key"}, 1, {"total_tokens": 3}

    monkeypatch.setattr("app.v2.inference.time.sleep", lambda _seconds: None)
    output, audit, run = _invoke(client, monkeypatch, lambda profile: Provider(profile))
    assert output["used"] == "backup-key"
    assert [row["profile_id"] for row in seen] == ["primary-key", "backup-key"]
    assert seen[1]["endpoint"] == "https://backup.example/v1"
    assert seen[1]["key"] == backup["api_key"]
    assert seen[1]["effort"] == "max"
    assert audit["used_profile_id"] == "backup-key"
    assert audit["quota_failover"]["failed_profiles"][0]["profile_id"] == "primary-key"
    assert "primary-private-secret" not in json.dumps(audit)
    assert "backup-private-secret" not in json.dumps(audit)

    snap = client.get(f"/api/v2/tasks/{run['task_id']}/snapshot").json()
    calls = snap["calls"]
    assert len(calls) == 2
    assert {call["profile_id"] for call in calls} == {"primary-key", "backup-key"}
    assert len({call["call_id"] for call in calls}) == 2
    assert "primary-private-secret" not in json.dumps(snap)
    assert "backup-private-secret" not in json.dumps(snap)


@pytest.mark.parametrize(("code", "status", "quota"), [
    ("PROVIDER_HTTP_401", 401, False),
    ("PROVIDER_HTTP_402", 402, False),
    ("PROVIDER_HTTP_403", 403, False),
    ("PROVIDER_HTTP_400", 400, True),
])
def test_explicit_auth_or_quota_400_failures_fail_over_once(client, tmp_path, monkeypatch, code, status, quota):
    _configure(tmp_path, monkeypatch)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            from app.v2.inference import AttemptFailure
            seen.append(self.profile.llm_profile_id)
            if self.profile.llm_profile_id == "primary-key":
                raise AttemptFailure(code, "failed", diagnostics={
                    "http_status": status,
                    "provider_error_excerpt": "balance exhausted" if quota else "explicit rejection",
                    "quota_exhausted": quota,
                })
            return {"ok": True}, 1, {"total_tokens": 2}

    output, audit, _ = _invoke(client, monkeypatch, lambda profile: Provider(profile))
    assert output == {"ok": True}
    assert seen == ["primary-key", "backup-key"]
    assert audit["used_profile_id"] == "backup-key"


def test_same_run_skips_profile_already_known_quota_exhausted(client, tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    from app.db import SessionLocal
    from app.v2.inference import AttemptFailure, invoke
    from app.v2.runtime import claim_root, job, load
    created, run = queued(client)
    lease = claim_root(run["run_id"], "quota-single-run-worker")
    with SessionLocal() as db:
        state = load(job(db, run["run_id"]).state_json)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            seen.append(self.profile.llm_profile_id)
            if self.profile.llm_profile_id == "primary-key":
                raise AttemptFailure("PROVIDER_HTTP_429", "failed", diagnostics={
                    "http_status": 429, "quota_exhausted": True,
                    "provider_error_excerpt": "insufficient_quota",
                })
            return {"ok": True}, 1, {"total_tokens": 2}

    factory = lambda profile: Provider(profile)
    invoke(run["run_id"], "quota-single-run-worker", lease["epoch"], state,
           stage="fixture-one", unit_id="unit-one", data={"n": 1}, system="fixture",
           role="generation", provider_factory=factory, key="quota-single-run-one")
    output, audit = invoke(run["run_id"], "quota-single-run-worker", lease["epoch"], state,
           stage="fixture-two", unit_id="unit-two", data={"n": 2}, system="fixture",
           role="generation", provider_factory=factory, key="quota-single-run-two")
    assert output == {"ok": True}
    assert seen == ["primary-key", "backup-key", "backup-key"]
    assert audit["used_profile_id"] == "backup-key"
    assert audit["quota_failover"]["skipped_profiles"] == [
        {"profile_id": "primary-key", "reason": "quota_failed_in_run"}
    ]


def test_generic_429_fails_once_and_sets_cooldown_without_fallback(client, tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            from app.v2.inference import AttemptFailure
            seen.append(self.profile.llm_profile_id)
            raise AttemptFailure("PROVIDER_HTTP_429", "failed", diagnostics={
                "http_status": 429,
                "provider_error_excerpt": "rate limit exceeded; retry later",
                "quota_exhausted": False,
                "retry_after_seconds": 7,
                "rate_limit_kind": "generic_rate_limit",
            })

    with pytest.raises(Exception) as raised:
        _invoke(client, monkeypatch, lambda profile: Provider(profile))
    assert getattr(raised.value, "code", None) == "PROVIDER_CALL_FAILED"
    assert seen == ["primary-key"]
    diagnostics = raised.value.details["failure_diagnostics"]
    assert diagnostics["rate_limit_kind"] == "generic_rate_limit"
    assert diagnostics["retry_after_seconds"] == 7
    assert diagnostics["cooldown_seconds"] == 7
    assert diagnostics["cooldown_until"]
    assert (tmp_path / "provider-rate-limit-cooldowns.json").exists()


def test_generic_502_is_retried_without_cooldown(client, tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            from app.v2.inference import AttemptFailure
            seen.append(self.profile.llm_profile_id)
            if len(seen) < 3:
                raise AttemptFailure("PROVIDER_HTTP_502", "failed", diagnostics={
                    "http_status": 502,
                    "quota_exhausted": False,
                })
            return {"ok": True}, 1, {"total_tokens": 2}

    output, audit, _ = _invoke(client, monkeypatch, lambda profile: Provider(profile))
    assert output == {"ok": True}
    assert seen == ["primary-key", "primary-key", "primary-key"]
    assert audit["transient_retry"]["attempts"] == 3
    assert audit["used_profile_id"] == "primary-key"
    assert not (tmp_path / "provider-rate-limit-cooldowns.json").exists()


def test_rate_limit_cooldown_blocks_same_run_dispatch_before_provider_call(client, tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    from app.db import SessionLocal
    from app.v2.inference import AttemptFailure, invoke
    from app.v2.runtime import claim_root, job, load

    created, run = queued(client)
    lease = claim_root(run["run_id"], "rate-limit-worker")
    with SessionLocal() as db:
        state = load(job(db, run["run_id"]).state_json)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            seen.append(self.profile.llm_profile_id)
            raise AttemptFailure("PROVIDER_HTTP_429", "failed", diagnostics={
                "http_status": 429,
                "quota_exhausted": False,
                "retry_after_seconds": 30,
            })

    with pytest.raises(Exception):
        invoke(run["run_id"], "rate-limit-worker", lease["epoch"], state,
               stage="rate-limit-first", unit_id="unit-one", data={"n": 1}, system="fixture",
               role="generation", provider_factory=lambda profile: Provider(profile), key="rate-limit-one")
    with pytest.raises(Exception) as raised:
        invoke(run["run_id"], "rate-limit-worker", lease["epoch"], state,
               stage="rate-limit-second", unit_id="unit-two", data={"n": 2}, system="fixture",
               role="generation", provider_factory=lambda profile: Provider(profile), key="rate-limit-two")

    assert seen == ["primary-key"]
    assert raised.value.details.get("failure_code") == "PROVIDER_RATE_LIMIT_COOLDOWN", raised.value.details
    assert raised.value.details["dispatch_suppressed"] is True
    assert raised.value.details["failure_diagnostics"]["cooldown_scope"].endswith("|primary-model")
    with SessionLocal() as db:
        obj = job(db, run["run_id"])
        obj.status = "failed"
        obj.lease_until = None
        db.commit()

def test_transport_unknown_is_not_retried_or_failed_over(client, tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    seen = []

    class Provider:
        response_normalization = None
        provider_request_id = None

        def __init__(self, profile):
            self.profile = profile

        def complete_json(self, *_args, **_kwargs):
            from app.v2.inference import AttemptFailure
            seen.append(self.profile.llm_profile_id)
            raise AttemptFailure("PROVIDER_TRANSPORT_UNKNOWN", diagnostics={
                "transport_exception": "ReadError",
                "remote_outcome": "unknown",
            })

    with pytest.raises(Exception) as raised:
        _invoke(client, monkeypatch, lambda profile: Provider(profile))
    assert getattr(raised.value, "code", None) == "UNKNOWN_CALL"
    assert seen == ["primary-key"]


def test_candidate_snapshots_preserve_profile_identity_without_crossing_secrets(tmp_path, monkeypatch):
    primary, backup = _configure(tmp_path, monkeypatch)
    from app.v2.model_roles import for_role_candidates
    candidates = for_role_candidates("generation")
    assert [candidate.llm_profile_id for candidate in candidates] == ["primary-key", "backup-key"]
    assert [candidate.llm_fallback_index for candidate in candidates] == [0, 1]
    assert candidates[0].llm_base_url == primary["base_url"]
    assert candidates[0].llm_api_key == primary["api_key"]
    assert candidates[1].llm_base_url == backup["base_url"]
    assert candidates[1].llm_api_key == backup["api_key"]
    assert candidates[1].llm_fallback_from == "primary-key"
    assert candidates[1].llm_reasoning_effort == "max"
    assert candidates[0].llm_max_context_tokens == 1048576
    assert candidates[1].llm_max_input_tokens == 1048576


def test_model_settings_persist_capacity_fields_and_redact_key(client):
    headers = owner(client)
    current = client.get("/api/v2/model-settings", headers=headers).json()
    profile = _profile(
        "deepseek-capacity", model="DeepSeek-V4.1-Flash-HS",
        endpoint="https://capacity.example/v1", key="capacity-private-secret",
        effort="max", context=1048576, input_tokens=1048576, output=393216,
    )

    def put(payload, key):
        return client.put("/api/v2/model-settings", headers={**headers, "Idempotency-Key": key}, json=payload)

    saved = put({"expected_config_hash": current["config_hash"], "action": "profile", "value": profile}, "capacity-save")
    assert saved.status_code == 200, saved.text
    readback = client.get("/api/v2/model-settings", headers=headers)
    assert readback.status_code == 200
    assert "capacity-private-secret" not in readback.text
    public_profile = readback.json()["config"]["profiles"][0]
    assert public_profile["max_context_tokens"] == 1048576
    assert public_profile["max_input_tokens"] == 1048576
    assert public_profile["output_limit_tokens"] == 393216

    # A later settings-page save that omits the non-secret capacity fields must
    # retain them rather than silently dropping the operator declaration.
    current = readback.json()
    sparse = {
        "id": "deepseek-capacity",
        "name": "DeepSeek capacity",
        "base_url": "https://capacity.example/v1",
        "model": "DeepSeek-V4.1-Flash-HS",
        "model_family": "deepseek-v4.1-flash",
    }
    updated = put({"expected_config_hash": current["config_hash"], "action": "profile", "value": sparse}, "capacity-resave")
    assert updated.status_code == 200, updated.text
    retained = client.get("/api/v2/model-settings", headers=headers).json()["config"]["profiles"][0]
    assert retained["max_context_tokens"] == 1048576
    assert retained["max_input_tokens"] == 1048576
    assert retained["output_limit_tokens"] == 393216


def test_workflow_fallback_chain_is_non_secret_and_read_back(client, tmp_path, monkeypatch):
    headers = owner(client)
    current = client.get("/api/v2/model-settings", headers=headers).json()
    profiles = [
        _profile("primary-key", model="primary-model", endpoint="https://primary.example/v1", key="one-private"),
        _profile("backup-key", model="backup-model", endpoint="https://backup.example/v1", key="two-private"),
    ]
    for index, profile in enumerate(profiles):
        response = client.put("/api/v2/model-settings", headers={
            **headers, "Idempotency-Key": f"fallback-profile-{index}",
        }, json={"expected_config_hash": current["config_hash"], "action": "profile", "value": profile})
        assert response.status_code == 200, response.text
        current = client.get("/api/v2/model-settings", headers=headers).json()
    response = client.put("/api/v2/model-settings", headers={
        **headers, "Idempotency-Key": "fallback-chain-save",
    }, json={
        "expected_config_hash": current["config_hash"],
        "action": "workflow_role_fallbacks",
        "value": {"generation_repair": ["backup-key"]},
    })
    assert response.status_code == 200, response.text
    body = client.get("/api/v2/model-settings", headers=headers)
    assert body.status_code == 200
    assert body.json()["workflow_role_fallbacks"] == {"generation_repair": ["backup-key"]}
    assert "one-private" not in body.text and "two-private" not in body.text

def test_audited_provider_parses_retry_after_header_and_marks_generic_rate_limit(tmp_path, monkeypatch):
    from app.v2 import inference
    from app.v2.inference import AuditedProvider, AttemptFailure

    monkeypatch.setenv("AIEDU_PROVIDER_RATE_LIMIT_COOLDOWN_FILE", str(tmp_path / "provider-cooldown.json"))
    with inference._RATE_LIMIT_COOLDOWN_LOCK:
        inference._RATE_LIMIT_COOLDOWN.clear()
    profile = SimpleNamespace(
        llm_base_url="https://new-provider.example/v1",
        llm_model="DeepSeek-V4.1-Flash-HS",
        llm_api_key="never-print-this-key",
        llm_timeout=10,
        llm_read_timeout=10,
        llm_max_tokens=0,
        llm_temperature=0,
        llm_json_mode=True,
        llm_thinking=None,
        llm_reasoning_effort=None,
        llm_output_limit_parameter="max_tokens",
    )
    response = SimpleNamespace(
        status_code=429,
        headers={"retry-after": "11", "x-request-id": "request-rate-limit"},
        text='{"error":{"message":"rate limit exceeded"}}',
    )
    monkeypatch.setattr(inference.httpx, "post", lambda *_args, **_kwargs: response)

    with pytest.raises(AttemptFailure) as raised:
        AuditedProvider(profile).complete_json("system", "user")

    diagnostics = raised.value.diagnostics
    assert diagnostics["http_status"] == 429
    assert diagnostics["quota_exhausted"] is False
    assert diagnostics["rate_limit_kind"] == "generic_rate_limit"
    assert diagnostics["retry_after_seconds"] == 11
    assert "never-print-this-key" not in json.dumps(diagnostics)

