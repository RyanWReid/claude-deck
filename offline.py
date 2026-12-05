"""Offline brain (job 988, Ryan 2026-12-04 5:26 PM: "keep using my Red Room stuff if the Claude subscription runs out").

A small model on the Deck itself: llama.cpp's llama-server (Vulkan build) + Qwen3.5-4B Q4_K_M, both in the app's own data
folder (no root). Started as a user unit on demand, stopped when he leaves Offline so Kali and the radio get the memory back.
Listens on 127.0.0.2 only: userspace Tailscale on the Deck forwards tailnet traffic to 127.0.0.1 (job 977 note)."""
import asyncio
import json
import os
import re
import time
import urllib.request

import deck_tools

DIR = os.path.join(deck_tools.HOME, ".local/share/claude-deck/offline")
BIN = os.path.join(DIR, "llama", "llama-server")
MODEL = os.path.join(DIR, "Qwen3.5-4B-Q4_K_M.gguf")
MODEL_NAME = "Qwen3.5 4B"
HOST, PORT = "127.0.0.2", 8091
URL = f"http://{HOST}:{PORT}"
UNIT = "claude-deck-offline"
CTX = 8192
HISTORY = 12  # messages kept for the offline conversation (6 back-and-forths)
SYSTEM = ("You are the offline helper in Claude Deck, running on Ryan's Steam Deck with no internet and no Claude. "
          "Answer in plain, short sentences. You cannot run tools, open apps or change settings; if he asks for that, "
          "say so in one line and tell him which Deck app or button does it. If you don't know, say you don't know.")


def installed():
    return os.path.exists(BIN) and os.path.exists(MODEL)


def _get(path, timeout=2):
    with urllib.request.urlopen(URL + path, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def ready():
    try:
        return _get("/health").get("status") == "ok"
    except Exception:  # noqa: BLE001
        return False


async def start(wait_s=90):
    """Start llama-server as a user unit (survives a plugin reload) and wait until it answers /health."""
    if ready():
        return True
    if not installed():
        return False
    env = deck_tools.clean_env()
    await (await asyncio.create_subprocess_exec("systemctl", "--user", "reset-failed", UNIT, env=env,
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)).wait()
    p = await asyncio.create_subprocess_exec(
        "systemd-run", "--user", f"--unit={UNIT}", "--collect", f"--setenv=LD_LIBRARY_PATH={os.path.dirname(BIN)}",
        BIN, "-m", MODEL, "--host", HOST, "--port", str(PORT), "-ngl", "99", "-c", str(CTX), "--jinja",
        "--chat-template-kwargs", '{"enable_thinking": false}', "--no-webui",
        env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    await p.wait()
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if await asyncio.to_thread(ready):
            return True
        await asyncio.sleep(0.5)
    return False


async def stop():
    p = await asyncio.create_subprocess_exec("systemctl", "--user", "stop", UNIT, env=deck_tools.clean_env(),
                                             stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await p.wait()


def chat(messages, max_tokens=400, timeout=180):
    """One reply from the local model. Returns (text, stats) where stats has tokens and tokens per second."""
    body = json.dumps({"messages": messages, "max_tokens": max_tokens, "temperature": 0.6, "top_p": 0.95,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(URL + "/v1/chat/completions", data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    text = re.sub(r"<think>.*?</think>", "", d["choices"][0]["message"].get("content") or "", flags=re.S).strip()
    tm = d.get("timings") or {}
    return text, {"tokens": (d.get("usage") or {}).get("completion_tokens"), "tok_s": round(tm.get("predicted_per_second") or 0, 1),
                  "prompt_tok_s": round(tm.get("prompt_per_second") or 0, 1), "secs": round(time.time() - t0, 1)}
