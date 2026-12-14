"""Sourced model capacities. Unknown means no dispatch, not guessed from model names."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .contracts import DomainError, canonical

# The provider-facing output allowance is never an AI Edu policy cap. It is the
# sourced model maximum, optionally reduced by the user's explicit profile
# override. Per-call ``requested_tokens`` values are planning hints only: they
# let a caller say "about this much output is expected" for batching, capacity
# estimation and traceability, but they must never silently truncate a response.
MIN_USABLE_OUTPUT_TOKENS = 1


def get_capacity(base_url, model):
    data = json.loads(Path(__file__).with_name("model_capacities.json").read_text(encoding="utf-8"))
    return data["models"].get(base_url.rstrip("/")+"|"+model)


def request_capacity(messages, capacity, output_tokens=None):
    """Estimate input size and return the largest output the context can hold.

    ``reserved_output_tokens`` is the value that may actually be sent to the
    provider. When the model maximum cannot fit beside the estimated input, the
    allowance is reduced to the remaining context and flagged explicitly; if
    even a minimal response cannot fit, the dispatch fails instead of sending a
    request that would be rejected or silently truncated.
    """
    if not capacity:
        raise DomainError("CAPACITY_UNKNOWN", 422)
    requested_output = output_tokens or capacity["max_output_tokens"]
    estimated = len(canonical(messages))+capacity["safety_margin_tokens"]
    context = capacity["context_tokens"]
    if estimated >= context:
        raise DomainError("CALL_CAPACITY_EXCEEDED", 422, estimate_method=capacity["estimate_method"],
                          estimated_input_tokens=estimated, reserved_output_tokens=0,
                          context_tokens=context)
    available = context - estimated
    allowed = min(requested_output, available)
    if allowed < MIN_USABLE_OUTPUT_TOKENS:
        raise DomainError("CALL_CAPACITY_EXCEEDED", 422, estimate_method=capacity["estimate_method"],
                          estimated_input_tokens=estimated, reserved_output_tokens=allowed,
                          context_tokens=context, requested_output_tokens=requested_output)
    return {"estimated_input_tokens": estimated, "reserved_output_tokens": allowed,
            "requested_reserved_output_tokens": requested_output,
            "context_limited": allowed < requested_output,
            "estimate_method": capacity["estimate_method"], "capacity_source": capacity["source_uri_or_config"]}


def planned_output_tokens(profile, requested_tokens=None, capacity=None):
    """Resolve the provider-facing output allowance.

    Precedence is: the sourced model maximum, reduced only by an explicit user
    ``output_limit_tokens`` override. ``requested_tokens`` no longer caps the
    dispatch; it is recorded as the caller's expected-output hint. This keeps a
    stage such as research scope review from imposing an internal 8k ceiling
    that truncates a reasoning model's response.
    """
    capacity = capacity or get_capacity(profile.llm_base_url, profile.llm_model)
    if not capacity:
        raise DomainError("CAPACITY_UNKNOWN", 422)
    maximum = capacity.get("max_output_tokens")
    if type(maximum) is not int or maximum <= 0:
        raise DomainError("CAPACITY_UNKNOWN", 422)
    override = getattr(profile, "llm_output_limit_tokens", None)
    if override is not None:
        if type(override) is not int or override <= 0 or override > maximum:
            raise DomainError(
                "MODEL_OUTPUT_LIMIT_INVALID", 422,
                configured=override, max_output_tokens=maximum,
            )
    if requested_tokens is not None and (type(requested_tokens) is not int or requested_tokens <= 0):
        raise DomainError("MODEL_OUTPUT_REQUEST_INVALID", 422)
    ceiling = maximum if override is None else min(maximum, override)
    parameter = capacity.get("output_limit_parameter", "max_tokens")
    if parameter not in {"max_tokens", "max_completion_tokens"}:
        raise DomainError("CAPACITY_PARAMETER_INVALID", 422)
    return {
        "requested_output_tokens": requested_tokens,
        "user_output_limit_tokens": override,
        "reserved_output_tokens": ceiling,
        "capacity_max_output_tokens": maximum,
        "output_limit_parameter": parameter,
        "capacity_source": capacity.get("source_uri_or_config"),
    }


def _positive_int(value, *, source):
    """Validate an explicitly supplied concurrency integer.

    No upper bound is encoded here: a provider/key may legitimately expose a
    different limit.  Unknown or malformed values fail closed instead of being
    silently replaced by a guessed business number.
    """
    if type(value) is bool:
        raise DomainError("CONCURRENCY_INVALID", 422, source=source)
    if isinstance(value, str):
        value = value.strip()
        if not value.isdigit():
            raise DomainError("CONCURRENCY_INVALID", 422, source=source)
        value = int(value)
    if type(value) is not int or value < 1:
        raise DomainError("CONCURRENCY_INVALID", 422, source=source)
    return value


def concurrency_capacity(config=None):
    """Resolve provider and root capacity without assuming a business limit.

    Precedence is deliberately explicit:
      1. ``AIEDU_PROVIDER_CONCURRENCY`` environment override;
      2. persisted top-level ``max_concurrency`` (the existing settings UI);
      3. the active profile's ``provider_concurrency`` declaration;
      4. a conservative one-slot, explicitly unknown fallback.

    ``AIEDU_MAX_ACTIVE_ROOTS`` and top-level ``max_active_roots`` can further
    reduce root admission independently of provider-call concurrency.  A root
    value above the provider value is capped by the provider value.
    """
    config = config or {}
    provider = None
    provider_source = None
    known = False

    raw_env = os.getenv("AIEDU_PROVIDER_CONCURRENCY")
    if raw_env is not None and raw_env.strip():
        provider = _positive_int(raw_env, source="environment.AIEDU_PROVIDER_CONCURRENCY")
        provider_source = "environment.AIEDU_PROVIDER_CONCURRENCY"
        known = True
    else:
        configured = config.get("max_concurrency")
        if configured is not None:
            provider = _positive_int(configured, source="config.max_concurrency")
            provider_source = "config.max_concurrency"
            known = True
        else:
            active_id = config.get("active_id")
            profile = next((item for item in (config.get("profiles") or [])
                            if item.get("id") == active_id), None)
            if profile is not None:
                declared = profile.get("provider_concurrency")
                if declared is not None:
                    provider = _positive_int(
                        declared, source="profile.provider_concurrency")
                    provider_source = "profile.provider_concurrency:" + str(active_id)
                    known = True

    if provider is None:
        # This is not a claim that the provider supports one request.  It is a
        # conservative admission policy until the operator declares capacity.
        provider = 1
        provider_source = "conservative_unknown_fallback"

    root_limit = provider
    root_source = "provider_concurrency"
    raw_root_env = os.getenv("AIEDU_MAX_ACTIVE_ROOTS")
    if raw_root_env is not None and raw_root_env.strip():
        root_limit = _positive_int(raw_root_env, source="environment.AIEDU_MAX_ACTIVE_ROOTS")
        root_source = "environment.AIEDU_MAX_ACTIVE_ROOTS"
    elif config.get("max_active_roots") is not None:
        root_limit = _positive_int(
            config.get("max_active_roots"), source="config.max_active_roots")
        root_source = "config.max_active_roots"
    root_limit = min(root_limit, provider)
    return {
        "method_version": "dynamic-concurrency-capacity.v1",
        "provider_concurrency": provider,
        "max_active_roots": root_limit,
        "known": known,
        "source": provider_source,
        "provider_source": provider_source,
        "root_source": root_source,
        "conservative_fallback": not known,
    }
