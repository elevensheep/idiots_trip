"""복불복 그래프의 입력 검증과 독립 실행을 확인한다."""

import asyncio
from uuid import uuid4

import pytest
from langsmith import get_tracing_context, tracing_context

from trip_app.agents.graph.builder.luck import LuckGraph
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.core.exceptions import InvalidGraphInputError


async def test_luck_draws_once_from_immutable_snapshot():
    candidates = [uuid4(), uuid4(), uuid4()]
    calls = []

    def choose(options):
        calls.append(options)
        return options[1]

    result = await LuckGraph(choose=choose).run(candidates)

    assert calls == [tuple(candidates)]
    assert result["candidate_ids"] == tuple(candidates)
    assert result["selected_candidate_id"] == candidates[1]
    assert result["status"] == GraphStatus.SUCCEEDED


async def test_luck_runs_keep_separate_candidate_sets():
    graph = LuckGraph()
    first, second = [uuid4()], [uuid4(), uuid4()]

    left, right = await asyncio.gather(graph.run(first), graph.run(second))

    assert left["selected_candidate_id"] == first[0]
    assert right["selected_candidate_id"] in second


@pytest.mark.parametrize("candidate_count", [0, 2])
async def test_luck_rejects_empty_or_duplicate_candidates_before_draw(candidate_count):
    def unexpected_draw(_options):
        pytest.fail("잘못된 후보로 추첨을 실행했습니다.")

    repeated_id = uuid4()
    with pytest.raises(InvalidGraphInputError):
        await LuckGraph(choose=unexpected_draw).run([repeated_id] * candidate_count)


async def test_luck_rejects_choice_outside_eligible_candidates():
    with pytest.raises(InvalidGraphInputError, match="후보 목록"):
        await LuckGraph(choose=lambda _options: uuid4()).run([uuid4()])


async def test_luck_keeps_candidate_ids_out_of_traces():
    def choose(options):
        assert get_tracing_context()["enabled"] is False
        return options[0]

    with tracing_context(enabled=True):
        await LuckGraph(choose=choose).run([uuid4()])
        assert get_tracing_context()["enabled"] is True
