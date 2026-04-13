"""
server.py — Clickstream Analytics MCP Server
=============================================

What is MCP?
------------
MCP (Model Context Protocol) is a standard that lets AI assistants (like GitHub Copilot
or Claude) talk to external tools and data sources.  Think of it as a plug-in system:
you write a "server" that exposes TOOLS, and any MCP-compatible AI client can call
those tools to get real data.

How this server works:
    1. The AI client (VS Code Copilot) sends a JSON-RPC request: "call tool X with args Y"
    2. This server handles the request, reads data from S3 (or local files), runs analysis
    3. Returns structured text back to the AI, which uses it to answer your questions

Architecture:
    VS Code Copilot  ──MCP protocol──►  This server (server.py)  ──boto3──►  AWS S3

Run locally (no S3 needed — uses local ./data/ folder):
    pip install mcp boto3
    python src/server.py --local

Run against real S3:
    python src/server.py --bucket YOUR_BUCKET --prefix clickstream/raw/
"""

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

# ── MCP SDK
try:
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import Tool, TextContent
except ImportError:
    sys.exit(
        "MCP SDK not installed.\n"
        "Run:  pip install mcp\n"
        "Docs: https://github.com/modelcontextprotocol/python-sdk"
    )

# ── AWS SDK (optional — only needed for S3 mode)
try:
    import boto3
    from botocore.exceptions import ClientError, NoCredentialsError
    HAS_BOTO3 = True
except ImportError:
    HAS_BOTO3 = False


# ═══════════════════════════════════════════════════════════════════════════════
# DATA LOADER  — abstracts local files vs. S3
# ═══════════════════════════════════════════════════════════════════════════════

class DataLoader:
    """
    Loads JSONL clickstream files.

    In LOCAL mode  → reads from  ./data/*.jsonl
    In S3 mode     → downloads from  s3://<bucket>/<prefix>*.jsonl

    Each .jsonl file is one day of events. An event looks like:
        {"event_type": "login", "user_id": "user_001", "timestamp": "2026-04-01T08:23:11Z", ...}
    """

    def __init__(self, local_dir: str | None = None,
                 bucket: str | None = None, prefix: str = "clickstream/raw/"):
        self.local_dir = local_dir
        self.bucket    = bucket
        self.prefix    = prefix
        self._cache: dict[str, list[dict]] = {}   # filename → list of event dicts

    # ──────────────────────────────────────────
    # PUBLIC
    # ──────────────────────────────────────────
    def load_days(self, days: int = 7) -> list[dict]:
        """Return all events from the last `days` days, sorted by timestamp."""
        filenames = self._recent_filenames(days)
        events: list[dict] = []
        for fn in filenames:
            events.extend(self._load_file(fn))
        events.sort(key=lambda e: e.get("timestamp", ""))
        return events

    def available_dates(self) -> list[str]:
        """Return list of available date strings (YYYY-MM-DD)."""
        return sorted({
            fn.replace("clickstream_", "").replace(".jsonl", "")
            for fn in self._list_files()
        })

    # ──────────────────────────────────────────
    # PRIVATE
    # ──────────────────────────────────────────
    def _recent_filenames(self, days: int) -> list[str]:
        today = datetime.utcnow().date()
        wanted = {
            f"clickstream_{(today - timedelta(days=i)).isoformat()}.jsonl"
            for i in range(days)
        }
        available = set(self._list_files())
        return sorted(wanted & available)

    def _list_files(self) -> list[str]:
        if self.local_dir:
            return [
                f for f in os.listdir(self.local_dir)
                if f.startswith("clickstream_") and f.endswith(".jsonl")
            ]
        # S3 mode
        if not HAS_BOTO3:
            return []
        s3 = boto3.client("s3")
        resp = s3.list_objects_v2(Bucket=self.bucket, Prefix=self.prefix)
        return [
            os.path.basename(obj["Key"])
            for obj in resp.get("Contents", [])
            if obj["Key"].endswith(".jsonl")
        ]

    def _load_file(self, filename: str) -> list[dict]:
        if filename in self._cache:
            return self._cache[filename]

        lines: list[str] = []
        if self.local_dir:
            path = os.path.join(self.local_dir, filename)
            if not os.path.exists(path):
                return []
            with open(path) as f:
                lines = f.readlines()
        else:
            if not HAS_BOTO3:
                return []
            s3 = boto3.client("s3")
            key = self.prefix + filename
            obj = s3.get_object(Bucket=self.bucket, Key=key)
            lines = obj["Body"].read().decode().splitlines()

        events = []
        for line in lines:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass

        self._cache[filename] = events
        return events


# ═══════════════════════════════════════════════════════════════════════════════
# ANALYTICS ENGINE  — all the number-crunching lives here
# ═══════════════════════════════════════════════════════════════════════════════

class ClickstreamAnalytics:
    """
    Pure Python analytics on the in-memory list of event dicts.
    No Spark, no Pandas required — keeps dependencies minimal.
    """

    def __init__(self, events: list[dict]):
        self.events  = events
        self.logins  = [e for e in events if e["event_type"] == "login"]
        self.logouts = [e for e in events if e["event_type"] == "logout"]
        self.views   = [e for e in events if e["event_type"] == "page_view"]
        self.errors  = [e for e in events if e["event_type"] == "error"]

    # ── TOOL 1 ────────────────────────────────
    def login_summary(self) -> str:
        """High-level login statistics."""
        total    = len(self.logins)
        success  = sum(1 for e in self.logins if e.get("status") == "success")
        failed   = total - success
        fail_pct = round(failed / total * 100, 1) if total else 0

        # Logins per hour of day
        hour_counts: dict[int, int] = defaultdict(int)
        for e in self.logins:
            ts = e.get("timestamp", "")
            if len(ts) >= 13:
                try:
                    hour = int(ts[11:13])
                    hour_counts[hour] += 1
                except ValueError:
                    pass

        # Top 3 peak hours
        peak_hours = sorted(hour_counts.items(), key=lambda x: -x[1])[:3]
        peak_str   = ", ".join(f"{h:02d}:00 ({c} logins)" for h, c in peak_hours)

        # Daily login counts
        day_counts: dict[str, int] = defaultdict(int)
        for e in self.logins:
            ts = e.get("timestamp", "")
            if len(ts) >= 10:
                day_counts[ts[:10]] += 1

        day_lines = "\n".join(f"  {d}: {c}" for d, c in sorted(day_counts.items()))

        # Device split
        device_counts: dict[str, int] = defaultdict(int)
        for e in self.logins:
            device_counts[e.get("device", "unknown")] += 1
        device_str = ", ".join(f"{d}: {c}" for d, c in sorted(device_counts.items(), key=lambda x: -x[1]))

        return (
            f"=== LOGIN SUMMARY ===\n"
            f"Total login attempts : {total}\n"
            f"Successful           : {success}\n"
            f"Failed               : {failed}  ({fail_pct}%)\n\n"
            f"Peak login hours     : {peak_str}\n\n"
            f"Daily breakdown:\n{day_lines}\n\n"
            f"Device split         : {device_str}\n"
        )

    # ── TOOL 2 ────────────────────────────────
    def session_duration_stats(self) -> str:
        """
        Estimate session duration by pairing each session's first login
        with its last logout timestamp.
        """
        first_login:  dict[str, datetime] = {}
        last_logout:  dict[str, datetime] = {}

        fmt = "%Y-%m-%dT%H:%M:%SZ"
        for e in self.logins:
            sid = e.get("session_id")
            try:
                ts = datetime.strptime(e["timestamp"], fmt)
            except (ValueError, KeyError):
                continue
            if sid not in first_login or ts < first_login[sid]:
                first_login[sid] = ts

        for e in self.logouts:
            sid = e.get("session_id")
            try:
                ts = datetime.strptime(e["timestamp"], fmt)
            except (ValueError, KeyError):
                continue
            if sid not in last_logout or ts > last_logout[sid]:
                last_logout[sid] = ts

        durations = []
        for sid in first_login:
            if sid in last_logout:
                d = (last_logout[sid] - first_login[sid]).total_seconds()
                if 0 < d < 7200:       # cap at 2h to filter outliers
                    durations.append(d)

        if not durations:
            return "Not enough paired login/logout data to compute durations."

        durations.sort()
        n       = len(durations)
        avg_s   = sum(durations) / n
        median  = durations[n // 2]
        p90     = durations[int(n * 0.90)]

        # Histogram buckets (minutes)
        buckets = [0, 5, 10, 20, 30, 60, 120]
        hist: dict[str, int] = defaultdict(int)
        for d in durations:
            m = d / 60
            label = "60–120 min" if m >= 60 else f"{int(buckets[i])}–{int(buckets[i+1])} min" \
                    if (i := next((i for i, b in enumerate(buckets[:-1]) if b <= m < buckets[i+1]), None)) is not None \
                    else "other"
            # simpler bucket assignment
            if m < 5:        label = "<5 min"
            elif m < 10:     label = "5–10 min"
            elif m < 20:     label = "10–20 min"
            elif m < 30:     label = "20–30 min"
            elif m < 60:     label = "30–60 min"
            else:            label = "60–120 min"
            hist[label] += 1

        hist_str = "\n".join(
            f"  {lbl:<14}: {'█' * (c * 20 // max(hist.values()))} {c}"
            for lbl, c in sorted(hist.items())
        )

        # Logout reasons
        reason_counts: dict[str, int] = defaultdict(int)
        for e in self.logouts:
            reason_counts[e.get("reason", "unknown")] += 1
        reason_str = ", ".join(f"{r}: {c}" for r, c in sorted(reason_counts.items(), key=lambda x: -x[1]))

        return (
            f"=== SESSION DURATION STATS ===\n"
            f"Sessions analysed: {n}\n"
            f"Average duration : {avg_s/60:.1f} min\n"
            f"Median duration  : {median/60:.1f} min\n"
            f"90th percentile  : {p90/60:.1f} min\n\n"
            f"Duration distribution:\n{hist_str}\n\n"
            f"Logout reasons   : {reason_str}\n"
        )

    # ── TOOL 3 ────────────────────────────────
    def error_report(self) -> str:
        """Which pages/error codes are causing the most pain?"""
        if not self.errors:
            return "No error events found in the selected time range."

        code_counts: dict[int, int]  = defaultdict(int)
        page_counts: dict[str, int]  = defaultdict(int)
        msg_counts:  dict[str, int]  = defaultdict(int)
        day_counts:  dict[str, int]  = defaultdict(int)

        for e in self.errors:
            code_counts[e.get("error_code", 0)] += 1
            page_counts[e.get("page", "unknown")] += 1
            msg_counts[e.get("error_msg", "unknown")] += 1
            ts = e.get("timestamp", "")
            if len(ts) >= 10:
                day_counts[ts[:10]] += 1

        top_codes = sorted(code_counts.items(), key=lambda x: -x[1])[:5]
        top_pages = sorted(page_counts.items(), key=lambda x: -x[1])[:5]
        top_msgs  = sorted(msg_counts.items(),  key=lambda x: -x[1])[:5]

        def fmt_list(items):
            return "\n".join(f"  {k}: {v}" for k, v in items)

        daily_str = "\n".join(f"  {d}: {c} errors" for d, c in sorted(day_counts.items()))

        # Error rate vs total events
        error_rate = round(len(self.errors) / max(len(self.events), 1) * 100, 2)

        return (
            f"=== ERROR REPORT ===\n"
            f"Total errors   : {len(self.errors)}\n"
            f"Error rate     : {error_rate}% of all events\n\n"
            f"By HTTP code:\n{fmt_list(top_codes)}\n\n"
            f"By page:\n{fmt_list(top_pages)}\n\n"
            f"By message:\n{fmt_list(top_msgs)}\n\n"
            f"Daily trend:\n{daily_str}\n"
        )

    # ── TOOL 4 ────────────────────────────────
    def user_activity_report(self, top_n: int = 10) -> str:
        """Per-user activity breakdown: sessions, pages viewed, errors hit."""
        sessions_per_user: dict[str, set]  = defaultdict(set)
        views_per_user:    dict[str, int]  = defaultdict(int)
        errors_per_user:   dict[str, int]  = defaultdict(int)
        last_seen:         dict[str, str]  = {}

        for e in self.events:
            uid = e.get("user_id", "unknown")
            sid = e.get("session_id", "")
            ts  = e.get("timestamp", "")
            if e["event_type"] == "login" and e.get("status") == "success":
                sessions_per_user[uid].add(sid)
            elif e["event_type"] == "page_view":
                views_per_user[uid] += 1
            elif e["event_type"] == "error":
                errors_per_user[uid] += 1
            if ts > last_seen.get(uid, ""):
                last_seen[uid] = ts

        # Sort by sessions descending
        all_users = sorted(
            sessions_per_user.keys(),
            key=lambda u: -len(sessions_per_user[u])
        )[:top_n]

        rows = []
        for uid in all_users:
            rows.append(
                f"  {uid:<12} sessions={len(sessions_per_user[uid]):<4} "
                f"page_views={views_per_user[uid]:<5} "
                f"errors={errors_per_user[uid]:<3} "
                f"last_seen={last_seen.get(uid, 'N/A')[:10]}"
            )

        return (
            f"=== TOP {top_n} ACTIVE USERS ===\n"
            f"{'user':<12} {'sessions':<12} {'page_views':<14} {'errors':<9} {'last_seen'}\n"
            f"{'-'*65}\n" +
            "\n".join(rows) + "\n"
        )

    # ── TOOL 5 ────────────────────────────────
    def page_popularity(self) -> str:
        """Which pages get the most traffic and keep users longest?"""
        view_count:     dict[str, int]   = defaultdict(int)
        total_duration: dict[str, float] = defaultdict(float)
        bounce_count:   dict[str, int]   = defaultdict(int)   # duration < 10s

        for e in self.views:
            page = e.get("page", "unknown")
            dur  = e.get("duration_sec", 0)
            view_count[page] += 1
            total_duration[page] += dur
            if dur < 10:
                bounce_count[page] += 1

        pages = sorted(view_count.keys(), key=lambda p: -view_count[p])

        lines = []
        for p in pages:
            cnt      = view_count[p]
            avg_dur  = round(total_duration[p] / cnt, 1)
            bounce   = round(bounce_count[p] / cnt * 100, 1)
            lines.append(f"  {p:<20} views={cnt:<5} avg_dur={avg_dur:<7}s bounce={bounce}%")

        return (
            f"=== PAGE POPULARITY ===\n"
            f"  {'page':<20} {'views':<10} {'avg_duration':<15} {'bounce_rate'}\n"
            f"  {'-'*60}\n" +
            "\n".join(lines) + "\n"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# MCP SERVER  — registers tools and handles requests
# ═══════════════════════════════════════════════════════════════════════════════

def build_server(loader: DataLoader) -> Server:
    """
    Creates and configures the MCP Server with all tools.

    MCP Tools registered here:
        get_login_summary        — login counts, peak hours, device split
        get_session_durations    — session length stats and distribution
        get_error_report         — error codes, pages, messages
        get_user_activity        — top users by sessions / page views
        get_page_popularity      — page views, avg duration, bounce rate
    """
    server = Server("clickstream-analytics")

    # ─────────────────────────────────────────────────────────────────────────
    # LIST TOOLS  (the AI client calls this to discover what tools exist)
    # ─────────────────────────────────────────────────────────────────────────
    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(
                name="get_login_summary",
                description=(
                    "Returns login statistics: total attempts, success/failure rates, "
                    "peak login hours, daily counts, and device breakdown."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of recent days to analyse (default 7)",
                            "default": 7,
                        }
                    },
                },
            ),
            Tool(
                name="get_session_durations",
                description=(
                    "Analyses how long users stay in each session: average, median, "
                    "90th-percentile duration, histogram by bucket, and logout reasons."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of recent days to analyse (default 7)",
                            "default": 7,
                        }
                    },
                },
            ),
            Tool(
                name="get_error_report",
                description=(
                    "Shows which HTTP error codes, pages, and error messages are most frequent, "
                    "plus daily error trend and overall error rate."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of recent days to analyse (default 7)",
                            "default": 7,
                        }
                    },
                },
            ),
            Tool(
                name="get_user_activity",
                description=(
                    "Lists the most active users ranked by session count, showing their "
                    "page views, error count, and last-seen timestamp."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of recent days to analyse (default 7)",
                            "default": 7,
                        },
                        "top_n": {
                            "type": "integer",
                            "description": "How many top users to return (default 10)",
                            "default": 10,
                        },
                    },
                },
            ),
            Tool(
                name="get_page_popularity",
                description=(
                    "Shows page traffic: total views, average time-on-page, and bounce rate "
                    "(sessions that left in under 10 seconds) for every tracked URL."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of recent days to analyse (default 7)",
                            "default": 7,
                        }
                    },
                },
            ),
        ]

    # ─────────────────────────────────────────────────────────────────────────
    # CALL TOOL  (the AI client sends tool name + args, we return results)
    # ─────────────────────────────────────────────────────────────────────────
    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        days  = int(arguments.get("days",  7))
        top_n = int(arguments.get("top_n", 10))

        # Load & analyse
        events    = loader.load_days(days)
        analytics = ClickstreamAnalytics(events)

        if name == "get_login_summary":
            result = analytics.login_summary()
        elif name == "get_session_durations":
            result = analytics.session_duration_stats()
        elif name == "get_error_report":
            result = analytics.error_report()
        elif name == "get_user_activity":
            result = analytics.user_activity_report(top_n=top_n)
        elif name == "get_page_popularity":
            result = analytics.page_popularity()
        else:
            result = f"Unknown tool: {name}"

        # MCP tools always return a list of TextContent blocks
        return [TextContent(type="text", text=result)]

    return server


# ═══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

async def main():
    parser = argparse.ArgumentParser(description="Clickstream Analytics MCP Server")
    parser.add_argument("--local",  action="store_true",        help="Use local ./data/ directory instead of S3")
    parser.add_argument("--bucket", default="",                 help="S3 bucket name")
    parser.add_argument("--prefix", default="clickstream/raw/", help="S3 key prefix")
    args = parser.parse_args()

    # Decide data source
    if args.local or not args.bucket:
        data_dir = os.path.join(os.path.dirname(__file__), "..", "data")
        loader   = DataLoader(local_dir=data_dir)
        print(f"[MCP] Data source: local  ({data_dir})", flush=True)
    else:
        if not HAS_BOTO3:
            sys.exit("boto3 not installed — cannot use S3 mode. Run: pip install boto3")
        loader = DataLoader(bucket=args.bucket, prefix=args.prefix)
        print(f"[MCP] Data source: s3://{args.bucket}/{args.prefix}", flush=True)

    server = build_server(loader)

    # stdio_server() reads JSON-RPC from stdin, writes to stdout
    # This is exactly how VS Code Copilot communicates with the server
    print("[MCP] Server starting on stdio transport...", flush=True)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
