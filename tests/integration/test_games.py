"""실제 PostgreSQL에서 게임 권한, 집계 및 저장 결과를 검증한다."""

import asyncio
from uuid import uuid4

import pytest
from test_reconnect import clients_for_app, guest, location
from test_reconnect import prepared_database as prepared_database
from test_reconnect import pytestmark as pytestmark

from trip_app.agents.graph import RecommendationGraph, SourceCandidate


@pytest.fixture
async def game_graph(recommendation_pool):
    async def search(_context):
        return [
            SourceCandidate(title="첫 번째 후보", source_url="https://one.example/info"),
            SourceCandidate(title="두 번째 후보", source_url="https://two.example/info"),
        ]

    return RecommendationGraph(search=search, pool=await recommendation_pool())


async def prepare_game(first, second):
    owner, owner_id = await guest(first, "생성자")
    member, member_id = await guest(second, "참여자")
    created = await first.post(
        "/api/v1/meetings",
        headers=owner | {"Idempotency-Key": str(uuid4())},
        json={"purpose": "cafe", "location": location()},
    )
    assert created.status_code == 201, created.text
    meeting = created.json()
    prefix = f"/api/v1/meetings/{meeting['id']}"
    invitation = await first.post(f"{prefix}/invites", headers=owner)
    assert invitation.status_code == 201, invitation.text
    joined = await second.post(
        "/api/v1/meetings/join",
        headers=member,
        json={"invite_token": invitation.json()["invite_token"], "location": location()},
    )
    assert joined.status_code in {200, 201}, joined.text
    run = await first.post(
        f"{prefix}/recommendations", headers=owner | {"Idempotency-Key": str(uuid4())}
    )
    assert run.status_code == 201, run.text
    recommendation = run.json()
    assert recommendation["status"] == "succeeded"
    assert len(recommendation["candidates"]) == 2
    return meeting, prefix, (owner, owner_id), (member, member_id), recommendation


async def test_game_retries_and_tie_are_persisted_with_single_timeline_event(
    prepared_database, game_graph
):
    settings, _db, _schema = prepared_database
    async with clients_for_app(settings, game_graph) as (_app, first, second):
        meeting, prefix, (owner, owner_id), (member, member_id), run = await prepare_game(
            first, second
        )
        games = f"{prefix}/games"
        outsider, _ = await guest(second, "외부 사용자")
        creation = {"round_id": str(uuid4()), "recommendation_id": run["id"]}
        path = f"{games}/{creation['round_id']}"

        forbidden = await second.post(games, headers=member, json=creation)
        assert forbidden.status_code == 403, forbidden.text
        opened, retried = await asyncio.gather(
            first.post(games, headers=owner, json=creation),
            second.post(games, headers=owner, json=creation),
        )
        assert all(item.status_code in {200, 201} for item in (opened, retried)), (
            opened.text,
            retried.text,
        )
        assert opened.json() == retried.json()
        game = opened.json()
        assert game["status"] == "open"
        assert game["result"] is None
        assert game["submission_status"] == "pending"
        assert set(game["round"]["participant_ids"]) == {owner_id, member_id}
        assert (await second.get(path, headers=outsider)).status_code == 403
        current = await second.get(games, headers=member)
        assert current.status_code == 200, current.text
        assert current.json()["round"] == game["round"]

        first_id, second_id = (item["id"] for item in run["candidates"])
        assert {item["candidate_id"] for item in game["round"]["candidates"]} == {
            first_id,
            second_id,
        }
        submit = f"{path}/submission"
        owner_vote = {"scores": {first_id: 2, second_id: 0}}
        member_vote = {"scores": {first_id: 0, second_id: 2}}
        assert (await second.put(submit, headers=outsider, json=member_vote)).status_code == 403
        incomplete = await first.put(submit, headers=owner, json={"scores": {first_id: 2}})
        assert incomplete.status_code == 422, incomplete.text
        forged = await second.put(
            submit, headers=member, json=member_vote | {"participant_id": owner_id}
        )
        assert forged.status_code == 422, forged.text
        voted = await first.put(submit, headers=owner, json=owner_vote)
        assert voted.status_code == 200, voted.text
        assert voted.json()["submission_status"] == "submitted"
        assert voted.json()["status"] == "open"
        assert voted.json()["result"] is None
        refreshed = await second.put(
            f"{prefix}/members/me/location", headers=member, json=location() | {"latitude": 35}
        )
        assert refreshed.status_code == 200, refreshed.text
        waiting = await second.get(path, headers=member)
        assert waiting.json()["round"] == game["round"]
        assert waiting.json()["status"] == "open"
        assert waiting.json()["submission_status"] == "pending"
        changed = await first.put(submit, headers=owner, json=member_vote)
        assert changed.status_code == 409, changed.text

        writes = await asyncio.gather(
            *(second.put(submit, headers=member, json=member_vote) for _ in range(3))
        )
        assert all(write.status_code == 200 for write in writes), [write.text for write in writes]
        completed = writes[0].json()
        assert all(write.json() == completed for write in writes)
        assert completed["status"] == "completed"
        result = completed["result"]
        assert result["participant_count"] == 2
        assert set(result["winning_candidate_ids"]) == {first_id, second_id}
        assert {row["candidate_id"]: row["score"] for row in result["scores"]} == {
            first_id: 2,
            second_id: 2,
        }
        assert (await second.put(submit, headers=member, json=owner_vote)).status_code == 409

        replay = {
            **creation,
            "round_id": str(uuid4()),
            "parent_round_id": creation["round_id"],
        }
        rematch = await first.post(games, headers=owner, json=replay)
        assert rematch.status_code == 201, rematch.text
        assert rematch.json()["round"]["parent_round_id"] == creation["round_id"]
        assert {item["candidate_id"] for item in rematch.json()["round"]["candidates"]} == set(
            result["winning_candidate_ids"]
        )
        decision_payload = {
            "run_id": run["id"],
            "candidate_id": first_id,
            "game_round_id": creation["round_id"],
        }
        uncompleted = await first.post(
            f"{prefix}/decisions",
            headers=owner,
            json=decision_payload | {"game_round_id": replay["round_id"]},
        )
        assert uncompleted.status_code == 409, uncompleted.text
        decided = await first.post(
            f"{prefix}/decisions",
            headers=owner,
            json=decision_payload,
        )
        assert decided.status_code == 201, decided.text
        assert decided.json()["game_round_id"] == creation["round_id"]

    async with clients_for_app(settings) as (_app, _first, second):
        restored = await second.get(path, headers=member)
        assert restored.status_code == 200, restored.text
        assert restored.json() == completed
        timeline = await second.get(f"/api/v1/trips/{meeting['trip_id']}/timeline", headers=member)
        assert timeline.status_code == 200, timeline.text
        items = timeline.json()["items"]
        assert [item["type"] for item in items] == ["decision", "game_result"]
        assert items[0]["decision"] == decided.json()
        assert items[1]["game_result"] == result


async def test_explicit_abstention_and_context_change(prepared_database, game_graph):
    settings, _db, _schema = prepared_database
    async with clients_for_app(settings, game_graph) as (_app, first, second):
        _meeting, prefix, (owner, _owner_id), (member, _member_id), run = await prepare_game(
            first, second
        )
        games = f"{prefix}/games"
        first_id, second_id = (item["id"] for item in run["candidates"])
        creation = {"round_id": str(uuid4()), "recommendation_id": run["id"]}
        path = f"{games}/{creation['round_id']}"
        opened = await first.post(games, headers=owner, json=creation)
        assert opened.status_code == 201, opened.text
        submit = f"{path}/submission"
        abstained = await second.put(submit, headers=member, json={"scores": None})
        assert abstained.status_code == 200, abstained.text
        assert abstained.json()["submission_status"] == "abstained"
        assert abstained.json()["status"] == "open"
        vote = {"scores": {first_id: 0, second_id: 2}}
        completed = await first.put(submit, headers=owner, json=vote)
        assert completed.status_code == 200, completed.text
        assert completed.json()["result"]["participant_count"] == 1
        assert completed.json()["result"]["winning_candidate_ids"] == [second_id]

        replay = {**creation, "round_id": str(uuid4())}
        opened = await first.post(games, headers=owner, json=replay)
        assert opened.status_code == 201, opened.text
        new_path = f"{games}/{replay['round_id']}"
        changed = await first.patch(
            f"{prefix}/context",
            headers=owner,
            json={
                "purpose": "restaurant",
                "expected_version": opened.json()["round"]["context_version"],
            },
        )
        assert changed.status_code == 200, changed.text
        late = await first.put(f"{new_path}/submission", headers=owner, json=vote)
        assert late.status_code == 409, late.text
        invalidated = await second.get(new_path, headers=member)
        assert invalidated.status_code == 200, invalidated.text
        assert invalidated.json()["status"] == "invalidated"
        assert (await first.get(path, headers=owner)).json() == completed.json()


async def test_all_abstain_and_retry_without_creating_a_result(prepared_database, game_graph):
    settings, _db, _schema = prepared_database
    async with clients_for_app(settings, game_graph) as (_app, first, second):
        meeting, prefix, (owner, owner_id), (member, member_id), run = await prepare_game(
            first, second
        )
        games = f"{prefix}/games"
        creation = {"round_id": str(uuid4()), "recommendation_id": run["id"]}
        path = f"{games}/{creation['round_id']}"
        opened = await first.post(games, headers=owner, json=creation)
        assert opened.status_code == 201, opened.text
        assert (await second.delete(path, headers=member)).status_code == 403
        abstention = {"scores": None}
        submit = f"{path}/submission"
        responses = await asyncio.gather(
            first.put(submit, headers=owner, json=abstention),
            second.put(submit, headers=member, json=abstention),
        )
        assert all(response.status_code == 200 for response in responses)
        assert sorted(response.json()["status"] for response in responses) == [
            "invalidated",
            "open",
        ]
        for client, headers in ((first, owner), (second, member)):
            retried = await client.put(submit, headers=headers, json=abstention)
            assert retried.status_code == 200, retried.text
            assert retried.json()["status"] == "invalidated"
            assert retried.json()["result"] is None
            assert retried.json()["submission_status"] == "abstained"
            assert retried.json()["participant_statuses"] == {
                owner_id: "abstained",
                member_id: "abstained",
            }
        assert (await first.get(games, headers=owner)).json() is None
        timeline = await second.get(f"/api/v1/trips/{meeting['trip_id']}/timeline", headers=member)
        assert timeline.status_code == 200, timeline.text
        assert timeline.json()["items"] == []
