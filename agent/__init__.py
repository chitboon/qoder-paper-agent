"""Overnight event-driven trading agent — deterministic control plane.

Split of responsibility, enforced by structure rather than by convention:

  * the LLM proposes (research/plan only),
  * this package disposes: sizing, risk gating, order state machines,
    breaker evaluation, accounting and reconciliation are all here, in code,
  * the agent runtime is the transport: it performs MCP calls, hands the raw
    JSON to `agent.cli`, and executes only what this package returns.

Nothing in this package imports an LLM or a network client, so every decision
it makes is reproducible from a journal directory alone.
"""

__all__ = ["tz", "policy", "identity", "ledger", "gate", "executor", "cli"]
__version__ = "0.1.0"
