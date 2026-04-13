# Clickstream Analytics MCP Server

Query S3 (or local) user clickstream logs — logins, logouts, page views — directly from
VS Code Copilot using natural language.

---

## What is MCP?

**Model Context Protocol (MCP)** is an open standard by Anthropic.
It lets AI assistants (Copilot, Claude, etc.) talk to *your* tools and data.

```
You (in VS Code)  →  GitHub Copilot Chat  →  MCP Server (this project)  →  AWS S3
```

---

## Project structure

```
clickstream-mcp/
├── .vscode/
│   └── mcp.json            ← VS Code discovers the server from here
├── data/
│   └── clickstream_*.jsonl ← Generated sample data (one file per day)
├── scripts/
│   ├── generate_data.py    ← Creates random clickstream logs locally
│   └── upload_to_s3.py     ← Pushes ./data/ files to your S3 bucket
└── src/
    └── server.py           ← The MCP server — all 5 tools live here
```

---

## Quick start (local mode — no AWS needed)

```bash
# 1. Install dependencies
pip install mcp

# 2. Generate sample data
python scripts/generate_data.py

# 3. Open this folder in VS Code
code .

# 4. Open Copilot Chat and ask:
#    "What are the peak login hours this week?"
#    "Show me session duration stats"
#    "Which pages have the highest error rate?"
```

---

## AWS S3 setup (optional)

```bash
# Install AWS SDK
pip install boto3

# Configure credentials
aws configure

# Upload data
python scripts/upload_to_s3.py --bucket YOUR_BUCKET_NAME

# Update .vscode/mcp.json — replace:
#   "--local"
# with:
#   "--bucket", "YOUR_BUCKET_NAME"
```

---

## Available tools (what you can ask Copilot)

| Tool | Example questions |
|------|------------------|
| `get_login_summary` | "How many logins failed this week?" / "What are the peak login hours?" |
| `get_session_durations` | "How long do users stay on average?" / "Show session duration distribution" |
| `get_error_report` | "Which pages have the most errors?" / "Show me HTTP 500 errors" |
| `get_user_activity` | "Who are the most active users?" / "Show top 5 users by sessions" |
| `get_page_popularity` | "Which pages are most popular?" / "What's the bounce rate on /checkout?" |

All tools accept a `days` parameter (default 7) to control the lookback window.

---

## MCP concepts explained

| Term | Meaning |
|------|---------|
| **Server** | Your Python process that exposes tools |
| **Tool** | A function the AI can call; has a name, description, and JSON schema for arguments |
| **Transport** | How the AI talks to the server — this project uses `stdio` (stdin/stdout) |
| **Client** | VS Code Copilot — it reads `.vscode/mcp.json` to discover servers |
| **JSON-RPC** | The wire protocol: requests and responses formatted as JSON |
