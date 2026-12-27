import assert from "node:assert/strict";
import test from "node:test";
import { useMatchStore } from "../src/stores/matchStore.ts";

const store = useMatchStore.getState;
function frame(seq, game_id = 1) {
  return {
    type: "ball", seq, game_id, runs_off_bat: 1, extras: 0, commentary: null,
    scoreboard: { last_seq: seq, game_id, runs: seq },
    prediction_window: { game_id, innings: 1, over: 2, open: true },
  };
}

test("only contiguous deliveries advance the score and offline cursor", () => {
  store().applyBall(frame(1));
  store().applyBall(frame(3));
  assert.equal(store().scoreboard.last_seq, 1);
  assert.equal(store().isSyncing, true);
  store().applyBall(frame(2));
  store().applyBall(frame(3));
  store().applyCommentary(2, "Single");
  store().applyBall(frame(2));
  assert.deepEqual(store().balls.map(b => b.seq), [3, 2, 1]);
  assert.equal(store().balls[1].commentary, "Single");
  assert.equal(store().scoreboard.last_seq, 3);
  assert.equal(store().isSyncing, false);

  store().applyBall(frame(4, 2));
  store().applyCommentary(3, "Late");
  store().applyBall(frame(3));
  assert.deepEqual(store().balls.map(b => b.seq), [4]);
  assert.equal(store().predictionWindow.game_id, 2);
});

test("late history cannot discard a live message or duplicate a sent one", () => {
  store().addChatMessage({ id: 52 });
  store().setChatMessages(Array.from({ length: 50 }, (_, i) => ({ id: i + 2 })));
  store().addChatMessage({ id: 52 });
  assert.deepEqual(store().chatMessages.map(m => m.id), Array.from({ length: 50 }, (_, i) => i + 3));
});

test("clearing chat drops every stored message", () => {
  store().addChatMessage({ id: 1, text: "Come on India!" });
  store().clearChatMessages();
  assert.deepEqual(store().chatMessages, []);
  store().setChatMessages([{ id: 2, text: "New game" }]);
  assert.deepEqual(store().chatMessages.map(m => m.id), [2]);
});
