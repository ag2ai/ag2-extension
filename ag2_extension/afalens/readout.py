# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Select a responsible agent, then locate the decisive event among its actions."""

import math
from collections.abc import Sequence

from .types import Conversation, Localization

__all__ = ("localize",)


def localize(
    conversation: Conversation, surprise: Sequence[float], diagnostic_evidence: Sequence[float]
) -> Localization:
    """Score each agent by its strongest action after discounting visible prior surprise.

    Rank the selected agent's actions using log-compressed surprise and
    diagnostic evidence. The scale is computed over the whole conversation.
    """
    count = len(conversation.events)
    if any(
        len(values) != count or any(not math.isfinite(v) for v in values) for values in (surprise, diagnostic_evidence)
    ):
        raise ValueError("one finite surprise and diagnostic score per observed event are required")
    if any(value < 0 for value in surprise):
        raise ValueError("surprise must be nonnegative")

    total = math.fsum(surprise)
    responsibility: dict[str, float] = {}
    for i, event in enumerate(conversation.events):
        prior = math.fsum(surprise[j] for j in conversation.predecessors[i]) / total if total else 0.0
        score = surprise[i] * (1 - prior)
        responsibility[event.agent] = max(responsibility.get(event.agent, 0.0), score)
    agent = max(responsibility, key=responsibility.__getitem__)

    var_s, var_d = _variance(surprise), _variance(diagnostic_evidence)
    alpha = min(1.0, math.sqrt(var_s / var_d)) if var_s and var_d else 1.0
    scores = tuple(math.log1p(s) + alpha * d for s, d in zip(surprise, diagnostic_evidence, strict=True))
    candidates = [i for i, event in enumerate(conversation.events) if event.agent == agent]
    peak = max(scores[i] for i in candidates)
    tied = (i for i in candidates if math.isclose(scores[i], peak, rel_tol=0.0, abs_tol=1e-12))
    step = max(tied, key=surprise.__getitem__)
    return Localization(step, agent, alpha, scores, tuple(responsibility.items()))


def _variance(values: Sequence[float]) -> float:
    mean = math.fsum(values) / len(values)
    return math.fsum((value - mean) ** 2 for value in values) / len(values)
