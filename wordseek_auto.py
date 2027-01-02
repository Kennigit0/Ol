# Needs: pip install -U "telethon>=1.46" wordfreq
import asyncio, json, os, random, re, unicodedata
from collections import Counter

from telethon import TelegramClient, events, __version__ as TELETHON
from wordfreq import top_n_list

VERSION = "12"
if tuple(map(int, TELETHON.split(".")[:2])) < (1, 46):
    raise SystemExit(f"Telethon {TELETHON} cannot read the buttons. Run: pip install -U telethon")

def api_details():
    """Use env vars or the saved file; otherwise ask once and remember."""
    if os.environ.get("API_ID") and os.environ.get("API_HASH"):
        return int(os.environ["API_ID"]), os.environ["API_HASH"]
    path = os.path.expanduser("~/.wordseek.json")  # outside the repo
    if os.path.exists(path):
        with open(path) as f:
            return tuple(json.load(f))
    details = int(input("API ID: ").strip()), input("API hash: ").strip()
    with open(path, "w") as f:
        json.dump(details, f)
    os.chmod(path, 0o600)
    return details


API_ID, API_HASH = api_details()
BOTS = {"wordseekbot", "wordseek2bot"}

ALL_WORDS = [w for w in top_n_list("en", 200000) if w.isascii() and w.isalpha()]
client = TelegramClient("wordseek", API_ID, API_HASH)
games = {}  # chat_id -> state
GROUP = "Squad 011"  # the only chat this script plays in


async def allowed(event):
    chat = await event.get_chat()
    return (getattr(chat, "title", "") or "").strip() == GROUP
rejected = set()  # words WordSeek refused, skipped in later games too
stopped = set()  # chats where .stop turned auto-start off


async def runs_group(chat):
    """True only if this account owns or administers the group."""
    try:
        rights = await client.get_permissions(chat, "me")
        return rights.is_creator or rights.is_admin
    except Exception:
        return False


async def auto_start(event, text):
    if not await allowed(event):
        return
    """Start by itself on "Game started", only in a group you run."""
    found = re.search(r"game started.*?([456])-letter", text, re.S)
    if not found or not event.is_group or event.chat_id in stopped:
        return
    if not await runs_group(event.chat_id):
        return
    state = {"length": int(found.group(1)), "rows": [], "bad": set(), "last": None}
    games[event.chat_id] = state
    await guess(event.chat_id, state)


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


def walk(node):
    """Yield every dict inside a Telegram object, in reading order."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def plain(node):
    return "".join(d["text"] for d in walk(node) if isinstance(d.get("text"), str))


def clean(text):
    """Drop the invisible characters WordSeek pads its text with."""
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def parse_board(message, length):
    """Read the colored letter buttons: green, red, or no color (wrong spot)."""
    letters = []
    for d in walk(message.to_dict()):
        if "Button" not in str(d.get("_")) or "text" not in d:
            continue
        label = d["text"] if isinstance(d["text"], str) else plain(d["text"])
        label = clean(unicodedata.normalize("NFKC", label)).strip().lower()
        if len(label) != 1 or not "a" <= label <= "z":
            continue
        style = d.get("style") or {}
        mark = "G" if style.get("bg_success") else "R" if style.get("bg_danger") else "Y"
        letters.append((label, mark))
    rows = []
    for i in range(0, len(letters) - length + 1, length):
        row = letters[i:i + length]
        rows.append(("".join(l for l, _ in row), "".join(m for _, m in row)))
    return rows


def pick(state):
    options = [w for w in ALL_WORDS
               if len(w) == state["length"] and w not in state["bad"] and w not in rejected
               and all(score(g, w) == m for g, m in state["rows"])]
    if not options:
        return None
    if not state["rows"]:  # vary the opener: a common word with no repeated letter
        return random.choice([w for w in options if len(set(w)) == len(w)][:200])
    # early on, prefer common words with many different letters
    top = options[:40]
    return max(top, key=lambda w: len(set(w)))


async def guess(chat, state):
    if state.get("pending"):  # a guess is already waiting to be sent
        return
    state["pending"] = True
    await asyncio.sleep(random.uniform(2, 4))
    state["pending"] = False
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
    if not await allowed(event):
        return
    length = int(event.pattern_match.group(1) or 5)
    state = {"length": length, "rows": [], "bad": set(), "last": None}
    games[event.chat_id] = state
    stopped.discard(event.chat_id)
    await event.delete()
    await guess(event.chat_id, state)


@client.on(events.NewMessage(outgoing=True, pattern=r"^\.stop$"))
async def stop(event):
    games.pop(event.chat_id, None)
    stopped.add(event.chat_id)
    await event.delete()


@client.on(events.NewMessage(outgoing=True, pattern=r"^\.dump$"))
async def dump(event):
    """Reply .dump to a bot message to save its raw structure for debugging."""
    target = await event.get_reply_message()
    await event.delete()
    if target:
        await client.send_message("me", target.stringify()[:4000], parse_mode=None)


@client.on(events.NewMessage(incoming=True))
@client.on(events.MessageEdited(incoming=True))
async def on_bot(event):
    sender = await event.get_sender()
    if (getattr(sender, "username", "") or "").lower() not in BOTS:
        return
    low = clean(event.raw_text + " " + plain(event.message.to_dict())).lower()
    state = games.get(event.chat_id)
    if "game started" in low:
        games.pop(event.chat_id, None)  # drop any old round
        await auto_start(event, low)
        return
    if not state:
        return

    if "congrat" in low or "game over" in low or "game ended" in low:
        games.pop(event.chat_id, None)
        return
    if re.search(r"not a valid (\d-letter )?word", low) or "invalid word" in low or "already guessed" in low:
        if state["last"]:
            state["bad"].add(state["last"])
            if "not a valid" in low:
                rejected.add(state["last"])
            await guess(event.chat_id, state)
        return

    rows = parse_board(event.message, state["length"])
    print(f"bot message: {low[:80]!r} | rows read: {rows}")
    if "guesses" in low and not rows:
        # a board we could not read: save its structure for debugging
        with open("board_dump.txt", "w") as f:
            f.write(event.message.stringify())
        print("Could not read this board. Details saved in board_dump.txt")
    # only trust a board that contains our own last guess (skips /help examples)
    if any(w == state["last"] for w, _ in rows) and rows != state["rows"]:
        state["rows"] = rows
        if any(set(m) == {"G"} for _, m in rows):
            games.pop(event.chat_id, None)
            return
        await guess(event.chat_id, state)


client.start()
print(f"v{VERSION}, Telethon {TELETHON}. Running. Send .auto (or .auto 4 / .auto 6) in the chat, .stop to stop.")
client.run_until_disconnected()
