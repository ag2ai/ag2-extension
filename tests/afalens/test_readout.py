# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import math

import pytest

from ag2_extensions.afalens import Conversation, Event, localize


def test_temporal_readout_distinguishes_introduction_from_later_propagation() -> None:
    conversation = Conversation.sequential(
        "Add 12, 18 and 20",
        [
            Event("Planner", "Add the values"),
            Event("Calculator", "50"),
            Event("Analyst", "12+18+20=60"),
            Event("Writer", "Final answer: 60"),
        ],
    )
    result = localize(conversation, [1, 1, 3, 3], [0, 0, 4, 5])
    assert result.agent == "Analyst"
    assert result.step == 2
    assert result.alpha == pytest.approx(1 / math.sqrt(5.1875))
    assert result.event_scores[3] > result.event_scores[2]
    assert dict(result.responsibility) == {"Planner": 1, "Calculator": 0.875, "Analyst": 2.25, "Writer": 1.125}


def test_final_event_is_reselected_within_the_chosen_owner() -> None:
    conversation = Conversation.sequential("task", [Event("A", "x"), Event("B", "y"), Event("A", "z")])
    result = localize(conversation, [3, 3.2, 1], [0, 0, 30])
    assert (result.agent, result.step) == ("A", 2)
    assert dict(result.responsibility)["A"] == 3


def test_only_visible_events_discount_responsibility() -> None:
    events = (Event("A", "x"), Event("B", "y"), Event("C", "z"))
    parallel = Conversation("task", events, ((), (), (0,)))
    sequential = Conversation.sequential("task", events)
    result = localize(parallel, [1, 4, 5], [0, 0, 0])
    assert dict(result.responsibility) == {"A": 1, "B": 4, "C": 4.5}
    assert result.agent == "C"
    assert localize(sequential, [1, 4, 5], [0, 0, 0]).agent == "B"


def test_log_compression_changes_step_and_preserves_agent() -> None:
    conversation = Conversation.sequential("task", [Event("A", "x"), Event("A", "y"), Event("B", "z")])
    result = localize(conversation, [9, 1, 1], [0, 2, 5])
    assert result.alpha == 1
    assert result.event_scores == pytest.approx([math.log(10), math.log(2) + 2, math.log(2) + 5])
    assert (result.agent, result.step) == ("A", 1)


@pytest.mark.parametrize(
    ("surprise", "evidence", "alpha"),
    [
        ([0, 2], [0, 4], 0.5),
        ([0, 4], [0, 2], 1),
        ([1, 1], [0, 2], 1),
        ([0, 2], [1, 1], 1),
    ],
)
def test_scale_bound_never_amplifies_d(surprise: list[float], evidence: list[float], alpha: float) -> None:
    conversation = Conversation.sequential("task", [Event("A", "x"), Event("B", "y")])
    assert localize(conversation, surprise, evidence).alpha == alpha


def test_extreme_scores_and_single_event_remain_defined() -> None:
    single = Conversation.sequential("task", [Event("A", "x")])
    assert localize(single, [1000], [-1000]).step == 0
    pair = Conversation.sequential("task", [Event("A", "x"), Event("B", "y")])
    result = localize(pair, [0, 0], [0, 1])
    assert result.step == 0
    assert dict(result.responsibility) == {"A": 0, "B": 0}
    with pytest.raises(ValueError, match="nonnegative"):
        localize(pair, [1, -1], [0, 0])


@pytest.mark.parametrize("evidence", [[1], [0, math.nan], [0, math.inf]])
def test_incomplete_or_nonfinite_factors_do_not_name_an_agent(evidence: list[float]) -> None:
    conversation = Conversation.sequential("task", [Event("A", "x"), Event("B", "y")])
    with pytest.raises(ValueError, match="finite"):
        localize(conversation, [0, 1], evidence)


@pytest.mark.parametrize("parents", [((), (1,)), ((), (0,), (1,)), ((), (0, 0))])
def test_visibility_must_be_strict_unique_and_transitively_closed(parents: tuple[tuple[int, ...], ...]) -> None:
    events = tuple(Event(str(i), "x") for i in range(len(parents)))
    with pytest.raises(ValueError, match="predecessor"):
        Conversation("task", events, parents)


def test_duplicate_coordinates_are_rejected() -> None:
    with pytest.raises(ValueError, match="unique"):
        Conversation.sequential("task", [Event("A", "x", "1"), Event("B", "y", "1")])


def test_tied_agents_use_first_appearance_and_tied_steps_prefer_higher_surprise() -> None:
    conversation = Conversation("task", (Event("A", "x"), Event("B", "y"), Event("A", "z")), ((), (), ()))
    result = localize(conversation, [1, 2, 2], [math.log(1.5) + 1e-13, 0, 0])
    assert (result.agent, result.step) == ("A", 2)
    assert localize(conversation, [2, 2, 2], [0, 0, 0]).step == 0
