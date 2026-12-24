"""A fan sees one game. The public replay cursor spans every game."""

from app.db import AsyncSessionLocal
from app.models import Match
from app.services.match_ops import record_delivery


async def test_current_game_snapshot_and_channel_replay(async_client):
    url = "/api/matches/demo/balls"
    empty = (await async_client.get(url, params={"current": True})).json()
    assert empty["balls"] == []
    assert empty["scoreboard"]["last_seq"] == empty["last_seq"] == 0

    async with AsyncSessionLocal() as db:
        match = await db.get(Match, "demo")
        match.overs_limit = 1
        await db.commit()
        for runs in [1] * 6 + [6, 1, 4, 2]:
            event = await record_delivery(db, "demo", {
                "runs_off_bat": runs, "extras": 0, "extra_type": "none", "is_wicket": False,
            })
            snapshot = (await async_client.get(url, params={"current": True})).json()
            assert snapshot["last_seq"] == snapshot["scoreboard"]["last_seq"] == event["seq"]
            assert snapshot["scoreboard"] == event["scoreboard"]
            if event["seq"] == 6:
                assert event["innings"] == 1
                assert snapshot["scoreboard"]["innings"] == 2
                assert snapshot["scoreboard"]["target"] == 7
                assert snapshot["scoreboard"]["runs"] == 0
            assert snapshot["prediction_window"] == event["prediction_window"]
            assert snapshot["result_text"] == event.get("result_text")
            assert {b["game_id"] for b in snapshot["balls"]} == {event["game_id"]}

    assert [b["seq"] for b in snapshot["balls"]] == [9, 10]
    assert snapshot["scoreboard"]["runs"] == 6
    for query, expected in [("since=7", [8, 9, 10]), ("current=true&since=9", [10])]:
        response = (await async_client.get(f"{url}?{query}")).json()
        assert [b["seq"] for b in response["balls"]] == expected
        assert response["scoreboard"] == snapshot["scoreboard"]
