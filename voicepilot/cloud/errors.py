"""Errors a cloud backend raises. Callers fall back to the local model on these (config cloud.fallback_local)."""


class CloudError(RuntimeError):
    """The cloud model could not answer: no key, rejected key, network, rate limit, refusal, bad output."""
