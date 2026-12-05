// The caption's answer to a hold-to-talk question (job 990).
// It used to be history.slice(<history length at ask time>). When the question is asked inside a game or
// app whose chat isn't the open one, main.py send() -> _game_thread() opens that app's chat (history = [])
// and emits claude_chat; the frontend reloads a list SHORTER than the old length and the slice comes back
// empty: the answer was spoken but the caption showed only the question (job 988, Local turn in Radio).
// The 400-entry trim (MAX_HISTORY) does the same once the list is full.
// Now the answer is every reply entry stamped at or after the moment the question went out.

export interface PttEntry {
  kind: string;
  text: string;
  ts: number; // seconds (the backend's time.time())
}

/** Reply entries (assistant or error) that came after the question, sent at t0Ms (Date.now()). */
export function repliesSince<E extends PttEntry>(history: E[], t0Ms: number): E[] {
  if (!t0Ms) return [];
  const t0 = t0Ms / 1000; // the frontend and the backend run on the same Deck: one clock
  return history.filter((e) => (e.kind === "assistant" || e.kind === "error") && (e.ts || 0) >= t0);
}

/** The answer text so far. */
export function answerSince(history: PttEntry[], t0Ms: number): string {
  return repliesSince(history, t0Ms).map((e) => e.text).join("\n\n");
}
