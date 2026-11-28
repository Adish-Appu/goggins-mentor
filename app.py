import streamlit as st
import requests
from concurrent.futures import ThreadPoolExecutor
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
MODEL_ID = "gemini-3.6-flash"
NOTION_HEADERS = {
    "Authorization": f"Bearer {st.secrets['NOTION_TOKEN']}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}

st.set_page_config(page_title="Promise Vault Mentor", page_icon="⚔️", layout="centered")

# --- PIN Lock ---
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

    snapshot = (
        f"CURRENT TIME (IST): {datetime.now(IST).strftime('%Y-%m-%d %I:%M %p')}\n"
        f"STATS -> Active: {len(active)} | Kept: {len(kept)} | Broken: {len(broken)}\n\n"
        f"ACTIVE PROMISES:\n" + ("\n".join(active) or "None") + "\n\n"
        f"KEPT PROMISES (COOKIE JAR - latest 20):\n" + ("\n".join(kept[:20]) or "None yet") + "\n\n"
        f"BROKEN PROMISES (latest 15):\n" + ("\n".join(broken[:15]) or "None")
    )
    return snapshot, (len(active), len(kept), len(broken))

def get_chat_threads():
    url = f"https://api.notion.com/v1/databases/{st.secrets['CHATS_DB_ID']}/query"
    payload = {"sorts": [{"property": "Updated", "direction": "descending"}], "page_size": 30}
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

def rename_chat_page(page_id, new_title):
    requests.patch(
        f"https://api.notion.com/v1/pages/{page_id}",
        headers=NOTION_HEADERS,
        json={"properties": {"Title": {"title": [{"text": {"content": new_title.strip()[:80] or "Untitled Chat"}}]}}},
    )

def delete_chat_page(page_id):
    requests.patch(
        f"https://api.notion.com/v1/pages/{page_id}",
        headers=NOTION_HEADERS,
        json={"archived": True},
    )

def fetch_all_blocks(page_id):
    blocks, cursor = [], None
    while True:
        url = f"https://api.notion.com/v1/blocks/{page_id}/children?page_size=100"
        if cursor:
            url += f"&start_cursor={cursor}"
        res = requests.get(url, headers=NOTION_HEADERS).json()
        blocks.extend(res.get("results", []))
        if not res.get("has_more"):
            break
        cursor = res.get("next_cursor")
    return blocks

def load_messages(page_id):
    msgs = []
    for b in fetch_all_blocks(page_id):
        if b["type"] == "paragraph":
            txt = "".join(t["plain_text"] for t in b["paragraph"]["rich_text"])
            if txt.startswith("USER: "):
                msgs.append({"role": "user", "text": txt[6:]})
            elif txt.startswith("COACH: "):
                msgs.append({"role": "model", "text": txt[7:]})
            elif txt.startswith("CONT: ") and msgs:
                msgs[-1]["text"] += txt[6:]
    return msgs

def make_message_blocks(prefix, text):
    chunks = [text[i:i+1800] for i in range(0, len(text), 1800)] or [""]
    return [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": (prefix if idx == 0 else "CONT: ") + chunk}}]},
        }
        for idx, chunk in enumerate(chunks)
    ]

def append_message_blocks(page_id, prefix, text):
    children = make_message_blocks(prefix, text)
    for i in range(0, len(children), 100):
        requests.patch(
            f"https://api.notion.com/v1/blocks/{page_id}/children",
            headers=NOTION_HEADERS,
            json={"children": children[i:i+100]},
        )

def rewrite_chat_blocks(page_id, msgs):
    existing = fetch_all_blocks(page_id)
    if existing:
        def del_block(bid):
            requests.delete(f"https://api.notion.com/v1/blocks/{bid}", headers=NOTION_HEADERS)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(del_block, [b["id"] for b in existing]))

    all_children = []
    for m in msgs:
        prefix = "USER: " if m["role"] == "user" else "COACH: "
        all_children.extend(make_message_blocks(prefix, m["text"]))
    for i in range(0, len(all_children), 100):
        requests.patch(
            f"https://api.notion.com/v1/blocks/{page_id}/children",
            headers=NOTION_HEADERS,
            json={"children": all_children[i:i+100]},
        )

def update_thread_memory(page_id, current_title, msgs):
    if not msgs:
        requests.patch(
            f"https://api.notion.com/v1/pages/{page_id}",
            headers=NOTION_HEADERS,
            json={
                "properties": {
                    "Updated": {"date": {"start": datetime.now(IST).isoformat()}},
                    "Memory": {"rich_text": []},
                }
            },
        )
        return

    convo = "\n".join(f"{m['role']}: {m['text']}" for m in msgs[-10:])
    mem_prompt = (
        "Summarize this mentoring chat in 2-3 short, factual sentences for long-term memory "
        "(wins, excuses given, mindset, next commitment). Also suggest a 3-5 word chat title.\n"
        f"Format strictly as:\nTITLE: <short title>\nMEMORY: <summary>\n\n{convo}"
    )
    resp = client.models.generate_content(model=MODEL_ID, contents=mem_prompt)
    title_out, mem_out = current_title, ""
    for line in (resp.text or "").splitlines():
        if line.startswith("TITLE:") and current_title == "New Chat":
            title_out = line.replace("TITLE:", "").strip()[:60]
        elif line.startswith("MEMORY:"):
            mem_out = line.replace("MEMORY:", "").strip()[:1800]
    if not mem_out:
        mem_out = (resp.text or "")[:1500]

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

def generate_reply(threads, active_id, msgs):
    promises_ctx, _ = read_promises_snapshot()
    other_memories = [
        f"- [{t['title']}]: {t['memory']}"
        for t in threads
        if t["id"] != active_id and t["memory"]
    ][:12]
    full_system = (
        f"{SYSTEM_INSTRUCTIONS}\n\n"
        f"=== LIVE PROMISE VAULT DATA ===\n{promises_ctx}\n\n"
        f"=== MEMORY FROM PAST CHATS ===\n" + ("\n".join(other_memories) or "No prior chats yet.")
    )
    contents = [
        types.Content(role=m["role"], parts=[types.Part(text=m["text"])])
        for m in msgs
    ]
    return client.models.generate_content(
        model=MODEL_ID,
        contents=contents,
        config=types.GenerateContentConfig(system_instruction=full_system),
    ).text

# --- Init Session State ---
threads = get_chat_threads()
if "active_chat_id" not in st.session_state:
    st.session_state.active_chat_id = threads[0]["id"] if threads else create_chat_page()
    st.session_state.messages = load_messages(st.session_state.active_chat_id)
if "editing_idx" not in st.session_state:
    st.session_state.editing_idx = None

# Ensure active chat still exists
if threads and st.session_state.active_chat_id not in [t["id"] for t in threads]:
    st.session_state.active_chat_id = threads[0]["id"]
    st.session_state.messages = load_messages(st.session_state.active_chat_id)

# --- Sidebar: + New Chat, Stats, Rename & Delete ---
with st.sidebar:
    st.header("⚔️ Promise Mentor")
    _, (n_act, n_kept, n_brok) = read_promises_snapshot()
    st.caption(f"⚔️ Active: **{n_act}**  |  ✅ Kept: **{n_kept}**  |  ❌ Broken: **{n_brok}**")

    if st.button("➕ New Chat", use_container_width=True, type="primary"):
        new_id = create_chat_page()
        st.session_state.active_chat_id = new_id
        st.session_state.messages = []
        st.session_state.editing_idx = None
        st.rerun()

    st.divider()
    st.caption("Chats")
    for t in threads:
        is_current = t["id"] == st.session_state.active_chat_id
        col1, col2 = st.columns([5, 1])
        with col1:
            label = f"🟢 {t['title']}" if is_current else f"💬 {t['title']}"
            if st.button(label, key=f"sel_{t['id']}", use_container_width=True):
                st.session_state.active_chat_id = t["id"]
                st.session_state.messages = load_messages(t["id"])
                st.session_state.editing_idx = None
                st.rerun()
        with col2:
            with st.popover("⋮"):
                new_name = st.text_input("Rename", value=t["title"], key=f"rn_in_{t['id']}")
                if st.button("Save Name", key=f"rn_btn_{t['id']}", use_container_width=True):
                    rename_chat_page(t["id"], new_name)
                    st.rerun()
                if is_current and st.button("🧹 Clear Messages", key=f"clr_{t['id']}", use_container_width=True):
                    st.session_state.messages = []
                    rewrite_chat_blocks(t["id"], [])
                    update_thread_memory(t["id"], t["title"], [])
                    st.session_state.editing_idx = None
                    st.rerun()
                if st.button("🗑️ Delete Chat", key=f"del_{t['id']}", use_container_width=True):
                    delete_chat_page(t["id"])
                    remaining = [x for x in threads if x["id"] != t["id"]]
                    if is_current:
                        st.session_state.active_chat_id = remaining[0]["id"] if remaining else create_chat_page()
                        st.session_state.messages = load_messages(st.session_state.active_chat_id)
                        st.session_state.editing_idx = None
                    st.rerun()

# --- Main Chat Area ---
curr_title = next((t["title"] for t in threads if t["id"] == st.session_state.active_chat_id), "New Chat")
st.title("⚔️ Accountability Mirror")
st.caption(f"Thread: **{curr_title}**")

for i, m in enumerate(st.session_state.messages):
    is_user = m["role"] == "user"
    with st.chat_message("user" if is_user else "assistant"):
        if st.session_state.editing_idx == i and is_user:
            edited_text = st.text_area("Edit message", value=m["text"], key=f"ed_box_{i}")
            c1, c2 = st.columns(2)
            with c1:
                if st.button("✅ Save & Rerun", key=f"save_ed_{i}", use_container_width=True):
                    trimmed = st.session_state.messages[:i] + [{"role": "user", "text": edited_text}]
                    with st.spinner("Updating & re-evaluating..."):
                        reply = generate_reply(threads, st.session_state.active_chat_id, trimmed)
                    trimmed.append({"role": "model", "text": reply})
                    st.session_state.messages = trimmed
                    rewrite_chat_blocks(st.session_state.active_chat_id, trimmed)
                    update_thread_memory(st.session_state.active_chat_id, curr_title, trimmed)
                    st.session_state.editing_idx = None
                    st.rerun()
            with c2:
                if st.button("Cancel", key=f"can_ed_{i}", use_container_width=True):
                    st.session_state.editing_idx = None
                    st.rerun()
        else:
            st.markdown(m["text"])
            # Subtle compact action bar under each message
            if is_user:
                b1, b2, b3, _ = st.columns([1, 1, 1, 6])
                with b1:
                    if st.button("✏️", key=f"ed_{i}", help="Edit & rerun from here"):
                        st.session_state.editing_idx = i
                        st.rerun()
                with b2:
                    if st.button("🔄", key=f"rr_u_{i}", help="Rerun from this message"):
                        trimmed = st.session_state.messages[:i+1]
                        with st.spinner("Regenerating..."):
                            reply = generate_reply(threads, st.session_state.active_chat_id, trimmed)
                        trimmed.append({"role": "model", "text": reply})
                        st.session_state.messages = trimmed
                        rewrite_chat_blocks(st.session_state.active_chat_id, trimmed)
                        update_thread_memory(st.session_state.active_chat_id, curr_title, trimmed)
                        st.rerun()
                with b3:
                    if st.button("🗑️", key=f"dm_u_{i}", help="Delete this message"):
                        updated = st.session_state.messages[:i] + st.session_state.messages[i+1:]
                        st.session_state.messages = updated
                        rewrite_chat_blocks(st.session_state.active_chat_id, updated)
                        update_thread_memory(st.session_state.active_chat_id, curr_title, updated)
                        st.rerun()
            else:
                b1, b2, _ = st.columns([1, 1, 7])
                with b1:
                    can_retry = i > 0 and any(x["role"] == "user" for x in st.session_state.messages[:i])
                    if can_retry and st.button("🔄", key=f"rr_m_{i}", help="Regenerate this response"):
                        trimmed = st.session_state.messages[:i]
                        with st.spinner("Regenerating..."):
                            reply = generate_reply(threads, st.session_state.active_chat_id, trimmed)
                        trimmed.append({"role": "model", "text": reply})
                        st.session_state.messages = trimmed
                        rewrite_chat_blocks(st.session_state.active_chat_id, trimmed)
                        update_thread_memory(st.session_state.active_chat_id, curr_title, trimmed)
                        st.rerun()
                with b2:
                    if st.button("🗑️", key=f"dm_m_{i}", help="Delete this message"):
                        updated = st.session_state.messages[:i] + st.session_state.messages[i+1:]
                        st.session_state.messages = updated
                        rewrite_chat_blocks(st.session_state.active_chat_id, updated)
                        update_thread_memory(st.session_state.active_chat_id, curr_title, updated)
                        st.rerun()

# --- New Message Input ---
if user_msg := st.chat_input("Report in. What did you get done?"):
    st.session_state.editing_idx = None
    st.session_state.messages.append({"role": "user", "text": user_msg})
    with st.chat_message("user"):
        st.markdown(user_msg)
    append_message_blocks(st.session_state.active_chat_id, "USER: ", user_msg)

    with st.chat_message("assistant"):
        with st.spinner("Checking your Promise Vault..."):
            try:
                reply = generate_reply(threads, st.session_state.active_chat_id, st.session_state.messages)
            except Exception as e:
                st.error(f"Error talking to Gemini: {e}")
                st.stop()
        st.markdown(reply)

    st.session_state.messages.append({"role": "model", "text": reply})
    append_message_blocks(st.session_state.active_chat_id, "COACH: ", reply)
    update_thread_memory(st.session_state.active_chat_id, curr_title, st.session_state.messages)
    st.rerun()
