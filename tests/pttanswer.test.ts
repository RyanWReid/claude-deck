// Caption answer by time (job 990). Run: python3 tests/test_pttanswer990.py
import { answerSince, repliesSince } from "./pttanswer.ts";

let pass = 0, total = 0;
const check = (name: string, ok: boolean) => { total++; if (ok) pass++; console.log((ok ? "ok   " : "FAIL ") + name); };

const T = 1_765_000_000; // seconds
const e = (kind: string, text: string, ts: number) => ({ kind, text, ts });

// A full history (400 entries, the backend's MAX_HISTORY), all before the question.
const full = Array.from({ length: 400 }, (_, i) => e(i % 2 ? "assistant" : "user", "old " + i, T - 1000 + i));
const askMs = T * 1000; // the question goes out at T
const fromIndex = full.length; // what the old code kept

// The backend adds the question + answer and trims to 400; a refresh hands that list to the frontend.
const after = [...full, e("user", "Mode test local", T + 0.2), e("tool", "Read", T + 1), e("assistant", "Local answer here.", T + 4)].slice(-400);

const oldWay = after.slice(fromIndex).filter((x) => x.kind === "assistant" || x.kind === "error").map((x) => x.text).join("\n\n");
check("repro: the old index slice is empty on a trimmed history", oldWay === "");
check("fix: the answer text is found by time", answerSince(after, askMs) === "Local answer here.");
check("fix: one reply counted (drives the caption's fade timer)", repliesSince(after, askMs).length === 1);

// The question opens the app's own chat: the frontend had 37 entries, the reloaded list has 3 (job 988's Local turn).
const before = Array.from({ length: 37 }, (_, i) => e(i % 2 ? "assistant" : "user", "other app " + i, T - 900 + i));
const opened = [e("user", "Mode test local", T + 0.1), e("assistant", "The radio job is building a Radio app.", T + 5), e("done", "4s", T + 5.5)];
const oldOpened = opened.slice(before.length).filter((x) => x.kind === "assistant").map((x) => x.text).join("");
check("repro: new app chat, the old index slice is empty", oldOpened === "");
check("fix: new app chat, the answer text is found", answerSince(opened, askMs) === "The radio job is building a Radio app.");

// Untrimmed history still works.
const short = [e("user", "hi", T - 50), e("assistant", "earlier", T - 49), e("user", "q", T + 0.1), e("assistant", "a1", T + 2), e("error", "boom", T + 3)];
check("short history: earlier replies are left out", answerSince(short, askMs) === "a1\n\nboom");
check("errors show on the caption too", repliesSince(short, askMs).some((x) => x.kind === "error"));
check("no question yet (t0 = 0): nothing", answerSince(short, 0) === "");
check("before the reply arrives: empty, so the caption keeps 'thinking'", answerSince(short.slice(0, 3), askMs) === "");

console.log(`${pass}/${total} ok`);
if (pass !== total) process.exit(1);
