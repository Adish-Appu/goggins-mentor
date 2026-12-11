# ⚔️ Promise Vault AI — Stateful Accountability Mentor

A lightweight, $0-infrastructure AI accountability agent built with **Python, Streamlit, Google Gemini API, and the Notion REST API**.

Instead of using a separate SQL or vector database, this app turns **Notion itself** into both a live task-state engine and a persistent **cross-session memory store**—delivering no-excuse coaching inspired by David Goggins' *Can't Hurt Me*.

## 🧠 How It Works (Architecture)

```mermaid
flowchart LR
    U[User on Laptop or Phone] -->|PIN Auth| S[Streamlit Web App]
    S -->|Query Active, Kept, Broken| N1[(Notion: Promises DB)]
    S -->|Load Threads & Past Memories| N2[(Notion: Mentor Chats DB)]
    S -->|System Prompt + Vault + Memory| G[Google Gemini API]
    G -->|Mentoring Reply| S
    S -->|Chunked Block Append or Rewrite| N2
    G -->|Summarize Thread Memory| N2
```

## ✨ Key Features
* **Live Notion State Injection:** Reads `Active`, `Kept` ("Cookie Jar"), and `Broken` promises with IST deadline awareness on every turn.
* **Cross-Session Memory:** Automatically summarizes each conversation into Notion so new chat threads remember past excuses, wins, and commitments.
* **Full Chat Controls:** Supports `+ New Chat`, renaming/archiving threads, deleting individual messages, and **Edit & Rerun** / **Regenerate** workflows.
* **Notion API Engineering:** Handles paginated block reads, `<1800`-char payload chunking (respecting Notion's 2,000-char rich-text ceiling), and concurrent block cleanup using `ThreadPoolExecutor`.
* **Tightly Scoped Security:** Connected via a Notion Internal Integration Token locked strictly to a single parent page, plus PIN authentication on the web UI.

## 🛠️ Tech Stack
* **Frontend / Hosting:** Streamlit Community Cloud
* **LLM:** Google Gemini (`google-genai`, `gemini-3.6-flash`)
* **Backend / Memory:** Notion REST API (`2022-06-28`) via `requests`

## ⚙️ Setup Locally
1. Clone the repo & install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Create `.streamlit/secrets.toml` using `.streamlit/secrets.example.toml` as a reference.
3. Run:
   ```bash
   streamlit run app.py
   ```
