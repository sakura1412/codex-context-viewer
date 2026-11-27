"""Read Codex rollout metadata and emit one dashboard snapshot per request."""
from collections import defaultdict
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import selectors
import sqlite3
import subprocess
import sys
import time

UUID = re.compile(r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jsonl$")
FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
          "output_tokens", "reasoning_output_tokens", "total_tokens")

with Path(__file__).with_name("prices.json").open() as price_file:
    PRICES = json.load(price_file)


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0


def day_key(value):
    return datetime.fromtimestamp(value).date().isoformat()


def usage(value):
    value = value or {}
    return tuple(max(0, value.get(key, 0)) if isinstance(value.get(key), int) else 0
                 for key in FIELDS)


def totals(values):
    return list(map(sum, zip(*values))) if values else [0] * len(FIELDS)


def source_name(source, originator):
    if originator == "Codex Desktop" or source == {"custom": "atlas"}:
        return "desktop"
    if source in ("cli", "exec"):
        return "cli"
    return "other"


def is_agent(source):
    return isinstance(source, dict) and "subagent" in source


def estimate(model, value):
    price = PRICES.get(model)
    if price is None:
        return None
    incoming, cached, written, outgoing, _, _ = value
    # Cache-write tokens are a subset of uncached input on supported rollouts.
    written = min(written, max(0, incoming - cached))
    input_cost = max(0, incoming - cached - written) * price[0] + cached * price[1] + written * price[3]
    output_cost = outgoing * price[2]
    if incoming > 272_000:
        input_cost *= 2
        output_cost *= 1.5
    return (input_cost + output_cost) / 1_000_000


class Rollout:
    def __init__(self, path, session_id, stat):
        self.path = path
        self.id = session_id
        self.inode = (stat.st_dev, stat.st_ino)
        self.offset = 0
        self.meta = {}
        self.model = None
        self.current_turn = None
        self.turns = {}
        self.modern = {}
        self.legacy = {}
        self.previous_total = (0,) * len(FIELDS)
        self.rates = {}
        self.context = None
        self.detail = defaultdict(int)
        self.last_event = 0

    def read(self):
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    break
                self.offset = stream.tell()
                try:
                    entry = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                self.consume(entry)

    def consume(self, entry):
        if not isinstance(entry, dict) or not isinstance(entry.get("payload"), dict):
            return
        kind, payload = entry.get("type"), entry["payload"]
        at = timestamp(entry.get("timestamp", ""))
        self.last_event = max(self.last_event, at)
        if kind == "session_meta":
            self.meta = {key: payload.get(key) for key in ("source", "originator")}
        elif kind == "turn_context":
            self.model = payload.get("model") or self.model
            self.current_turn = payload.get("turn_id") or self.current_turn
            if self.current_turn and self.model:
                self.turns.setdefault(self.current_turn, {})["model"] = self.model
        elif kind == "token_usage_record":
            self.record_modern(payload, at)
        elif kind == "event_msg":
            self.consume_event(payload, at)
        elif kind == "response_item":
            self.count_item(payload)

    def record_modern(self, payload, at):
        response = payload.get("response_id")
        value = usage(payload.get("usage"))
        if not response or not value[-1]:
            return
        turn = payload.get("turn_id") or self.current_turn
        self.modern.setdefault(response, {
            "at": at, "model": self.turns.get(turn, {}).get("model") or self.model,
            "turn": turn, "value": value, "owner": payload.get("thread_id"),
            "cumulative": usage(payload.get("thread_token_usage")),
        })

    def consume_event(self, payload, at):
        kind = payload.get("type")
        if kind == "token_count":
            self.record_count(payload, at)
            return
        turn = payload.get("turn_id")
        if kind in ("task_started", "turn_started") and turn:
            self.current_turn = turn
            self.turns.setdefault(turn, {}).update({"start": at, "active": True})
        elif kind in ("task_complete", "turn_completed", "turn_aborted") and turn:
            self.turns.setdefault(turn, {}).update({
                "end": at, "active": False,
                "duration": payload.get("duration_ms"), "ttft": payload.get("time_to_first_token_ms"),
            })

    def record_count(self, payload, at):
        limits = payload.get("rate_limits")
        if isinstance(limits, dict) and (limits.get("primary") or limits.get("secondary")):
            key = limits.get("limit_id") or "codex"
            self.rates[key] = {
                "id": key, "name": limits.get("limit_name"), "plan": limits.get("plan_type"),
                "at": at, "windows": [window for key in ("primary", "secondary")
                                     if isinstance(window := limits.get(key), dict)],
            }
        info = payload.get("info")
        if not isinstance(info, dict):
            return
        current = usage(info.get("last_token_usage"))
        all_usage = usage(info.get("total_token_usage"))
        window = info.get("model_context_window")
        # The model window measures a single request, not lifetime usage.
        if window and current[-1]:
            self.context = {"used": current[-1], "max": window, "at": at, "model": self.model}
        if all_usage == self.previous_total or not all_usage[-1]:
            return
        value = tuple(max(0, x - y) for x, y in zip(all_usage, self.previous_total))
        self.previous_total = all_usage
        if value[-1]:
            key = (at, all_usage)
            self.legacy[key] = {"at": at, "model": self.model,
                                "turn": self.current_turn, "value": value, "cumulative": all_usage}

    def count_item(self, payload):
        kind = payload.get("type")
        role = payload.get("role")
        if kind == "message" and role in ("user", "assistant"):
            self.detail[role] += 1
            if role == "user":
                self.detail["attachments"] += sum(
                    isinstance(item, dict) and item.get("type") in ("input_image", "input_file")
                    for item in payload.get("content", [])
                )
        elif kind in ("function_call", "custom_tool_call", "web_search_call",
                      "image_generation_call", "mcp_tool_call"):
            self.detail["tools"] += 1
        elif kind == "reasoning":
            self.detail["reasoning"] += 1

    def records(self):
        # Codex can log usage in both formats for one turn. Cumulative
        # snapshots can lag or be batched, so prefer per-response records
        # throughout each turn that has them.
        modern_totals = {record["cumulative"] for record in self.modern.values()}
        modern_turns = {record["turn"] for record in self.modern.values() if record["turn"]}
        for response, record in self.modern.items():
            if not record["owner"] or record["owner"] == self.id:
                yield ("response", response), record
        for (at, cumulative), record in self.legacy.items():
            if record["turn"] not in modern_turns and cumulative not in modern_totals:
                yield ("legacy", at, cumulative), record

    def timing(self, records):
        completed = [(turn["end"], turn_id, turn) for turn_id, turn in self.turns.items()
                     if turn.get("end") and (turn.get("duration") is not None or turn.get("ttft") is not None)]
        if not completed:
            return None
        at, turn_id, turn = max(completed)
        output = sum(record["value"][3] for record in records if record["turn"] == turn_id)
        duration = turn.get("duration")
        return {"at": at, "duration": duration, "ttft": turn.get("ttft"),
                "output": output, "speed": output * 1000 / duration if duration and output else None}


class Collector:
    def __init__(self, home):
        self.home = Path(home)
        self.files = {}

    def metadata(self):
        databases = sorted(self.home.glob("state_*.sqlite"), key=lambda path: path.stat().st_mtime, reverse=True)
        if not databases:
            return {}
        try:
            with sqlite3.connect(databases[0].as_uri() + "?mode=ro", uri=True, timeout=0.5) as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
                extra = [name if name in columns else "NULL" for name in ("originator", "model")]
                label = "COALESCE(NULLIF(name, ''), title)" if "name" in columns else "title"
                rows = list(db.execute(f"SELECT id, {label}, source, " + ", ".join(extra) + " FROM threads"))
        except sqlite3.Error:
            return {}
        result = {}
        for thread, title, source, originator, model in rows:
            try:
                source = json.loads(source) if source and source.startswith("{") else source
            except ValueError:
                pass
            result[thread] = {"title": title, "source": source, "originator": originator, "model": model}
        return result

    def refresh(self):
        candidates = {}
        for folder in ("sessions", "archived_sessions"):
            for path in (self.home / folder).rglob("rollout-*.jsonl"):
                match = UUID.search(path.name)
                if not match:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                previous = candidates.get(match[1])
                if previous is None or stat.st_mtime_ns > previous[1].st_mtime_ns:
                    candidates[match[1]] = path, stat

        for session in self.files.keys() - candidates.keys():
            del self.files[session]
        for session, (path, stat) in candidates.items():
            rollout = self.files.get(session)
            if rollout is None or rollout.inode != (stat.st_dev, stat.st_ino) or stat.st_size < rollout.offset:
                rollout = self.files[session] = Rollout(path, session, stat)
            rollout.path = path
            try:
                if stat.st_size > rollout.offset:
                    rollout.read()
            except OSError:
                continue

    def snapshot(self):
        self.refresh()
        days = defaultdict(lambda: defaultdict(lambda: {"values": [], "sessions": set()}))
        models = defaultdict(lambda: defaultdict(lambda: {
            "values": [], "usd": 0.0, "priced": 0, "monthUsd": 0.0, "monthPriced": 0,
        }))
        today = date.today().isoformat()
        rates, sessions, seen = {}, [], set()
        meta = self.metadata()
        # Prefer original/older files when old forked rollouts repeat events.
        for rollout in sorted(self.files.values(), key=lambda entry: entry.id):
            info = {**rollout.meta, **{key: value for key, value in meta.get(rollout.id, {}).items()
                                    if value is not None}}
            source = source_name(info.get("source"), info.get("originator"))
            records = []
            for key, record in rollout.records():
                if key in seen or not record["at"]:
                    continue
                seen.add(key)
                records.append(record)
                value = record["value"]
                key_date = day_key(record["at"])
                day = days[key_date][source]
                day["values"].append(value)
                day["sessions"].add(rollout.id)
                model = record["model"] or info.get("model") or "未知模型"
                row = models[model][source]
                row["values"].append(value)
                cost = estimate(model, value)
                if cost is not None:
                    row["usd"] += cost
                    row["priced"] += value[-1]
                    if key_date[:7] == today[:7]:
                        row["monthUsd"] += cost
                        row["monthPriced"] += value[-1]
            if source in ("desktop", "cli") and not is_agent(info.get("source")):
                for key, rate in rollout.rates.items():
                    if rate["at"] > rates.get(key, {}).get("at", 0):
                        rates[key] = rate
            if not is_agent(info.get("source")) and (rollout.context or records):
                sessions.append({
                    "id": rollout.id, "title": info.get("title") or ("会话 " + rollout.id[-8:]),
                    "at": rollout.last_event, "source": source,
                    "model": rollout.model or info.get("model"), "context": rollout.context,
                    "total": totals([record["value"] for record in records]),
                    "timing": rollout.timing(records), "detail": dict(rollout.detail),
                    "active": bool(rollout.turns.get(rollout.current_turn, {}).get("active")),
                })
        return {
            "at": datetime.now().timestamp(), "today": today,
            "sessions": sorted(sessions, key=lambda row: -row["at"])[:100],
            "days": {day: {key: {"usage": totals(row["values"]), "sessions": len(row["sessions"])}
                           for key, row in sources.items()} for day, sources in days.items()},
            "models": {model: {key: {**{k: v for k, v in row.items() if k != "values"},
                                       "usage": totals(row["values"])}
                               for key, row in sources.items()} for model, sources in models.items()},
            "rates": sorted(rates.values(), key=lambda row: (row["id"] != "codex", row["id"])),
            "files": len(self.files),
            "missingMainRollouts": sum(
                session not in self.files and not is_agent(row.get("source"))
                for session, row in meta.items()
            ),
        }


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--quota":
        print(json.dumps(read_live_quota(sys.argv[2]), ensure_ascii=False))
        return
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    collector = Collector(home.resolve())
    if sys.argv[1:] == ["--once"]:
        print(json.dumps(collector.snapshot(), ensure_ascii=False))
        return
    for _ in sys.stdin:
        try:
            result = collector.snapshot()
        except (OSError, ValueError) as error:
            result = {"error": type(error).__name__}
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")), flush=True)


def read_live_quota(binary):
    """Ask the local Codex app-server for a read-only quota snapshot."""
    if not os.access(binary, os.X_OK):
        return {"quotaStatus": "找不到 Codex CLI，继续显示本地额度快照。"}
    for args, timeout in ((["proxy"], 4), (["--stdio"], 12)):
        rates = query_quota(binary, args, timeout)
        if rates:
            return {"rates": rates, "quotaStatus": "已从 Codex 账号刷新。"}
    return {"quotaStatus": "账号查询暂不可用，继续显示本地额度快照。"}


def query_quota(binary, args, timeout):
    try:
        process = subprocess.Popen([binary, "app-server", *args], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return []

    def send(value):
        process.stdin.write(json.dumps(value).encode() + b"\n")
        process.stdin.flush()

    try:
        send({"method": "initialize", "id": 1, "params": {
            "clientInfo": {"name": "codex_context_viewer", "title": "Codex Context Viewer", "version": "1.0.0"},
        }})
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            end = time.monotonic() + timeout
            buffer = b""
            while time.monotonic() < end and selector.select(max(0, end - time.monotonic())):
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    try:
                        reply = json.loads(line)
                    except ValueError:
                        continue
                    if reply.get("id") == 1:
                        if "result" not in reply:
                            return []
                        send({"method": "initialized"})
                        send({"method": "account/rateLimits/read", "id": 2})
                    elif reply.get("id") == 2:
                        result = reply.get("result", {})
                        pools = result.get("rateLimitsByLimitId") or {}
                        if not pools and result.get("rateLimits"):
                            pools["codex"] = result["rateLimits"]
                        now = time.time()
                        rates = [{"id": rate.get("limitId") or name, "name": rate.get("limitName"),
                                  "plan": rate.get("planType"), "at": now,
                                  "windows": [band for key in ("primary", "secondary")
                                              if isinstance(band := rate.get(key), dict)]}
                                 for name, rate in pools.items() if isinstance(rate, dict)]
                        return [rate for rate in rates if rate["windows"]]
    except OSError:
        pass
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
    return []


if __name__ == "__main__":
    main()
