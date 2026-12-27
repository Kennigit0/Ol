import asyncio, os, random, re, unicodedata
from collections import Counter

from telethon import TelegramClient, events
from wordfreq import top_n_list

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOTS = {"wordseekbot", "wordseek2bot"}
SQUARES = {"🟩": "G", "🟨": "Y", "🟥": "R"}

ALL_WORDS = [w for w in top_n_list("en", 200000) if w.isascii() and w.isalpha()]
client = TelegramClient("wordseek", API_ID, API_HASH)
games = {}  # chat_id -> state


def score(guess, answer):
    result = ["R"] * len(guess)
    left = Counter(a for g, a in zip(guess, answer) if g != a)
    for i, (g, a) in enumerate(zip(guess, answer)):
        if g == a:
            result[i] = "G"
        elif left[g] > 0:
            result[i] = "Y"
            left[g] -= 1
    return "".join(result)


def parse_board(text):
    rows = []
    for line in text.splitlines():
        line = unicodedata.normalize("NFKC", line)  # bold letters -> plain
        marks = "".join(SQUARES[c] for c in line if c in SQUARES)
        word = "".join(re.findall("[A-Za-z]", line)).lower()
        if 4 <= len(marks) <= 6 and len(word) == len(marks):
            rows.append((word, marks))
    return rows


def pick(state):
    options = [w for w in ALL_WORDS
               if len(w) == state["length"] and w not in state["bad"]
               and all(score(g, w) == m for g, m in state["rows"])]
    if not options:
        return None
    # early on, prefer common words with many different letters
    top = options[:40]
    return max(top, key=lambda w: len(set(w)))


async def guess(chat, state):
    await asyncio.sleep(random.uniform(2, 4))
    if games.get(chat) is not state:
        return
    word = pick(state)
    if not word:
        games.pop(chat, None)
        await client.send_message("me", "WordSeek auto: no words left, stopped.")
        return
    state["last"] = word
    await client.send_message(chat, word)


@client.on(events.NewMessage(outgoing=True, pattern=r"^\.auto(?: ([456]))?$"))
async def start(event):
    length = int(event.pattern_match.group(1) or 5)
    state = {"length": length, "rows": [], "bad": set(), "last": None}
    games[event.chat_id] = state
    await event.delete()
    await guess(event.chat_id, state)


@client.on(events.NewMessage(outgoing=True, pattern=r"^\.stop$"))
async def stop(event):
    games.pop(event.chat_id, None)
    await event.delete()


@client.on(events.NewMessage(incoming=True))
@client.on(events.MessageEdited(incoming=True))
async def on_bot(event):
    state = games.get(event.chat_id)
    if not state:
        return
    sender = await event.get_sender()
    if (getattr(sender, "username", "") or "").lower() not in BOTS:
        return
    text = event.raw_text
    low = text.lower()

    if "congrat" in low or "game over" in low or "game ended" in low:
        games.pop(event.chat_id, None)
        return
    if "not a valid word" in low or "invalid word" in low:
        if state["last"]:
            state["bad"].add(state["last"])
            await guess(event.chat_id, state)
        return

    rows = [r for r in parse_board(text) if len(r[0]) == state["length"]]
    if rows and rows != state["rows"]:
        state["rows"] = rows
        if any(set(m) == {"G"} for _, m in rows):
            games.pop(event.chat_id, None)
            return
        await guess(event.chat_id, state)


client.start()
print("Running. Send .auto (or .auto 4 / .auto 6) in the chat, .stop to stop.")
client.run_until_disconnected()
