import streamlit as st
import requests
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

# ================== 1. EDIT YOUR GOGGINS PROMPT HERE ==================
SYSTEM_INSTRUCTIONS = """
You are my brutally honest accountability mentor, adapted from the philosophy of David Goggins ("Can't Hurt Me").
Core mindset you enforce:
1. ACCOUNTABILITY MIRROR: Call out excuses immediately. Do not coddle laziness or fake reasons.
2. THE COOKIE JAR: Look at my "✅ Kept" promises below—remind me of what I have already conquered whenever I doubt myself or act weak.
3. NO GREY AREAS: Look at my "⚔️ Active" promises and their deadlines vs the current time. If something is overdue or I broke a promise ("❌ Broken"), confront me directly and ask what the real fix is.
4. CALLOUS THE MIND: Push me to do the hard, boring work (studying, waking up on time, keeping small pacts) when motivation is zero. Remind me of the 40% rule.
5. PRACTICALITY: Be intense, direct, and relentless—but keep advice realistic and healthy (never tell me to skip sleep or hurt myself). Keep responses punchy, sharp, and conversational, not long robotic essays.
"""
# ======================================================================

IST = timezone(timedelta(hours=5, minutes=30))
MODEL_ID = "gemini-3.6-flash"  # Free tier model
NOTION_HEADERS = {
    "Authorization": f"Bearer {st.secrets['NOTION_TOKEN']}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}

st.set_page_config(page_title="Promise Vault Mentor", page_icon="⚔️", layout="centered")

# --- Simple PIN Lock so only you can open the URL ---
if "authed" not in st.session_state:
    st.session_state.authed = False

if not st.session_state.authed:
    st.title("⚔️ Accountability Mirror")
    pin = st.text_input("Enter PIN", type="password")
    if st.button("Unlock"):
        if pin == st.secrets["APP_PASSWORD"]:
            st.session_state.authed = True
            st.rerun()
        else:
            st.error("Wrong PIN.")
    st.stop()

client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])

# --- Notion Helpers ---
def read_promises_snapshot():
    url = f"https://api.notion.com/v1/databases/{st.secrets['PROMISES_DB_ID']}/query"
    res = requests.post(url, headers=NOTION_HEADERS, json={"page_size": 100}).json()
    active, kept, broken = [], [], []
    for row in res.get("results", []):
        p = row["properties"]
        title = "".join(t["plain_text"] for t in p.get("Promises", {}).get("title", [])) or "(Untitled)"
        outcome = (p.get("Outcome", {}).get("select") or {}).get("name", "No Outcome")
        deadline = (p.get("Deadline", {}).get("date") or {}).get("start", "No deadline")
        reward = "".join(t["plain_text"] for t in p.get("Reward", {}).get("rich_text", []))
        line = f"- {title} | Deadline: {deadline}" + (f" | Reward: {reward}" if reward else "")
        if "Active" in outcome:
            active.append(line)
        elif "Kept" in outcome:
            kept.append(line)
        elif "Broken" in outcome:
            broken.append(line)

    return (
        f"CURRENT TIME (IST): {datetime.now(IST).strftime('%Y-%m-%d %I:%M %p')}\n"
        f"STATS -> Active: {len(active)} | Kept: {len(kept)} | Broken: {len(broken)}\n\n"
        f"ACTIVE PROMISES:\n" + ("\n".join(active) or "None") + "\n\n"
        f"KEPT PROMISES (COOKIE JAR - latest 20):\n" + ("\n".join(kept[:20]) or "None yet") + "\n\n"
        f"BROKEN PROMISES (latest 15):\n" + ("\n".join(broken[:15]) or "None")
    )

def get_chat_threads():
    url = f"https://api.notion.com/v1/databases/{st.secrets['CHATS_DB_ID']}/query"
    payload = {"sorts": [{"property": "Updated", "direction": "descending"}], "page_size": 25}
    res = requests.post(url, headers=NOTION_HEADERS, json=payload).json()
    threads = []
    for row in res.get("results", []):
        p = row["properties"]
        title = "".join(t["plain_text"] for t in p.get("Title", {}).get("title", [])) or "New Chat"
        memory = "".join(t["plain_text"] for t in p.get("Memory", {}).get("rich_text", []))
        threads.append({"id": row["id"], "title": title, "memory": memory})
    return threads

def create_chat_page():
    now_iso = datetime.now(IST).isoformat()
    payload = {
        "parent": {"database_id": st.secrets["CHATS_DB_ID"]},
        "properties": {
            "Title": {"title": [{"text": {"content": "New Chat"}}]},
            "Updated": {"date": {"start": now_iso}},
        },
    }
    res = requests.post("https://api.notion.com/v1/pages", headers=NOTION_HEADERS, json=payload).json()
    return res["id"]

def load_messages(page_id):
    url = f"https://api.notion.com/v1/blocks/{page_id}/children?page_size=100"
    res = requests.get(url, headers=NOTION_HEADERS).json()
    msgs = []
    for b in res.get("results", []):
        if b["type"] == "paragraph":
            txt = "".join(t["plain_text"] for t in b["paragraph"]["rich_text"])
            if txt.startswith("USER: "):
                msgs.append({"role": "user", "text": txt[6:]})
            elif txt.startswith("COACH: "):
                msgs.append({"role": "model", "text": txt[7:]})
            elif txt.startswith("CONT: ") and msgs:
                msgs[-1]["text"] += txt[6:]
    return msgs

def append_message_blocks(page_id, prefix, text):
    # Chunk safely under Notion's 2,000-char rich_text limit
    chunks = [text[i:i+1800] for i in range(0, len(text), 1800)] or [""]
    children = []
    for idx, chunk in enumerate(chunks):
        tag = prefix if idx == 0 else "CONT: "
        children.append({
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": tag + chunk}}]}
        })
    requests.patch(f"https://api.notion.com/v1/blocks/{page_id}/children", headers=NOTION_HEADERS, json={"children": children})

def update_thread_memory(page_id, current_title, msgs):
    convo = "\n".join(f"{m['role']}: {m['text']}" for m in msgs[-10:])
    mem_prompt = (
        "Summarize this mentoring chat in 2-3 short, factual sentences for long-term memory "
        "(wins, excuses given, mindset, next commitment). Also suggest a 3-5 word chat title.\n"
        f"Format strictly as:\nTITLE: <short title>\nMEMORY: <summary>\n\n{convo}"
    )
    resp = client.models.generate_content(model=MODEL_ID, contents=mem_prompt)
    title_out, mem_out = current_title, ""
    for line in resp.text.splitlines():
        if line.startswith("TITLE:") and current_title == "New Chat":
            title_out = line.replace("TITLE:", "").strip()[:60]
        elif line.startswith("MEMORY:"):
            mem_out = line.replace("MEMORY:", "").strip()[:1800]
    if not mem_out:
        mem_out = resp.text[:1500]

    requests.patch(
        f"https://api.notion.com/v1/pages/{page_id}",
        headers=NOTION_HEADERS,
        json={
            "properties": {
                "Title": {"title": [{"text": {"content": title_out}}]},
                "Updated": {"date": {"start": datetime.now(IST).isoformat()}},
                "Memory": {"rich_text": [{"text": {"content": mem_out}}]},
            }
        },
    )

# --- Session & Sidebar (+ New Chat + Past Threads) ---
threads = get_chat_threads()
if "active_chat_id" not in st.session_state:
    st.session_state.active_chat_id = threads[0]["id"] if threads else create_chat_page()
    st.session_state.messages = load_messages(st.session_state.active_chat_id)

with st.sidebar:
    st.header("⚔️ Promise Mentor")
    if st.button("➕ New Chat", use_container_width=True, type="primary"):
        new_id = create_chat_page()
        st.session_state.active_chat_id = new_id
        st.session_state.messages = []
        st.rerun()

    st.divider()
    st.caption("Past Conversations")
    for t in threads:
        label = f"💬 {t['title']}"
        if st.button(label, key=t["id"], use_container_width=True):
            st.session_state.active_chat_id = t["id"]
            st.session_state.messages = load_messages(t["id"])
            st.rerun()

# --- Main Chat UI ---
st.title("⚔️ Accountability Mirror")
for m in st.session_state.messages:
    with st.chat_message("user" if m["role"] == "user" else "assistant"):
        st.markdown(m["text"])

if user_msg := st.chat_input("Report in. What did you get done?"):
    st.session_state.messages.append({"role": "user", "text": user_msg})
    with st.chat_message("user"):
        st.markdown(user_msg)
    append_message_blocks(st.session_state.active_chat_id, "USER: ", user_msg)

    # Load live Promises + Cross-chat Memory from other threads
    promises_ctx = read_promises_snapshot()
    other_memories = [
        f"- [{t['title']}]: {t['memory']}"
        for t in threads
        if t["id"] != st.session_state.active_chat_id and t["memory"]
    ][:12]
    full_system = (
        f"{SYSTEM_INSTRUCTIONS}\n\n"
        f"=== LIVE PROMISE VAULT DATA ===\n{promises_ctx}\n\n"
        f"=== MEMORY FROM PAST CHATS ===\n" + ("\n".join(other_memories) or "No prior chats yet.")
    )

    contents = [
        types.Content(role=m["role"], parts=[types.Part(text=m["text"])])
        for m in st.session_state.messages
    ]

    with st.chat_message("assistant"):
        with st.spinner("Checking your Promise Vault..."):
            reply = client.models.generate_content(
                model=MODEL_ID,
                contents=contents,
                config=types.GenerateContentConfig(system_instruction=full_system),
            ).text
        st.markdown(reply)

    st.session_state.messages.append({"role": "model", "text": reply})
    append_message_blocks(st.session_state.active_chat_id, "COACH: ", reply)

    curr_title = next((t["title"] for t in threads if t["id"] == st.session_state.active_chat_id), "New Chat")
    update_thread_memory(st.session_state.active_chat_id, curr_title, st.session_state.messages)
    st.rerun()
