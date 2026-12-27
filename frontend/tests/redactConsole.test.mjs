import assert from "node:assert/strict";
import test from "node:test";
import { redactText } from "../src/logging/redactConsole.ts";

test("redactText masks API keys and bearer tokens in console strings", () => {
  const gemini = "AIzaSyDummyKeyValue1234567890";
  const groq = "gsk_abcdefghijklmnopqrstuvwxyz123456";
  const raw = `request ?key=${gemini} Authorization: Bearer ${groq}`;
  const cleaned = redactText(raw);
  assert.equal(cleaned.includes(gemini), false);
  assert.equal(cleaned.includes(groq), false);
  assert.match(cleaned, /\[REDACTED\]/);
});
