"""Reads runs from the local database and prepares them for the dashboard pages."""
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, func, or_, select

from glasspipe.instruments.anthropic_patch import _PRICING as _ANTHROPIC_PRICING, _normalize_model as _norm_anthropic
from glasspipe.instruments.openai_patch import _PRICING as _OPENAI_PRICING, _normalize_model as _norm_openai
from glasspipe.storage import Run, Span, get_session

PAGE_SIZE = 20
_SIDE_AGENTS = 12  # most agents named in the sidebar


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def as_utc(moment: datetime) -> datetime:
    """SQLite drops the time zone, so times come back without one. They are UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def ms_between(start: datetime, end: datetime) -> float:
    return max((as_utc(end) - as_utc(start)).total_seconds() * 1000, 0.0)


def parse_json(text):
    """The stored value, or the raw text if it is not valid JSON."""
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def parse_object(text) -> dict:
    """Details are normally an object. Anything else is kept under "value"."""
    value = parse_json(text)
    if value is None:
        return {}
    return value if isinstance(value, dict) else {"value": value}


def _number(value) -> float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------

def _price(model):
    for prices, normalize in ((_OPENAI_PRICING, _norm_openai), (_ANTHROPIC_PRICING, _norm_anthropic)):
        price = prices.get(model) or prices.get(normalize(model))
        if price:
            return price
    return None


def step_usage(meta: dict) -> dict:
    """Tokens and cost of one AI call. The cost is None when it isn't known."""
    tokens_in = int(_number(meta.get("prompt_tokens")))
    tokens_out = int(_number(meta.get("completion_tokens")))
    model = meta.get("model") if isinstance(meta.get("model"), str) else None
    cost = _number(meta.get("cost_usd")) or None
    if cost is None and model and (tokens_in or tokens_out):
        price = _price(model)
        if price:
            cost = (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000
    return {"model": model, "tokens_in": tokens_in, "tokens_out": tokens_out,
            "tokens": tokens_in + tokens_out, "cost": cost}


def total_usage(usages: list[dict]) -> dict:
    known = [u["cost"] for u in usages if u["cost"] is not None]
    return {
        "calls": len(usages),
        "tokens_in": sum(u["tokens_in"] for u in usages),
        "tokens_out": sum(u["tokens_out"] for u in usages),
        "tokens": sum(u["tokens"] for u in usages),
        "cost": sum(known) if known else (None if usages else 0),
        # Models used without a known price, so the total is too low
        "unpriced": sorted({u["model"] or "an unnamed model" for u in usages
                            if u["cost"] is None and u["tokens"]}),
    }


# ---------------------------------------------------------------------------
# How full the model's memory (context window) was
# ---------------------------------------------------------------------------

CONTEXT_LIMITS = {
    "gpt-4o": 128_000,
    "gpt-4o-mini": 128_000,
    "gpt-4-turbo": 128_000,
    "gpt-4": 8_192,
    "gpt-3.5-turbo": 16_385,
    "gpt-4.1": 1_047_576,
    "gpt-4.1-mini": 1_047_576,
    "gpt-4.1-nano": 1_047_576,
    "o3-mini": 200_000,
    "o4-mini": 200_000,
    "claude-opus-4": 200_000,
    "claude-sonnet-4": 200_000,
    "claude-haiku-4": 200_000,
    "claude-opus-4-5": 200_000,
    "claude-sonnet-4-5": 200_000,
    "claude-haiku-4-5": 200_000,
}


def context_use(usage: dict) -> dict | None:
    limit = CONTEXT_LIMITS.get((usage["model"] or "").lower().split("-202")[0])
    if not limit or not usage["tokens_in"]:
        return None
    return {"limit": limit, "percent": min(usage["tokens_in"] / limit * 100, 100)}


# ---------------------------------------------------------------------------
# One run as a timeline
# ---------------------------------------------------------------------------

def _tree_order(spans: list[Span]) -> list[tuple[Span, int]]:
    """Every step right after the step that started it, with its depth."""
    ids = {sp.id for sp in spans}
    children = defaultdict(list)
    for sp in sorted(spans, key=lambda s: s.started_at):
        children[sp.parent_span_id if sp.parent_span_id in ids else None].append(sp)
    ordered, seen = [], set()

    def add(top):
        stack = [(top, 1)]
        while stack:
            sp, depth = stack.pop()
            if sp.id in seen:
                continue
            seen.add(sp.id)
            ordered.append((sp, depth))
            stack.extend((child, depth + 1) for child in reversed(children[sp.id]))

    for sp in children[None]:
        add(sp)
    for sp in spans:  # damaged data, such as two steps that started each other
        add(sp)
    return ordered


def load_steps(session, run: Run, now: datetime | None = None) -> tuple[list[dict], float]:
    """The steps of a run in tree order, and how long the run took in ms."""
    end = run.ended_at or now or datetime.now(timezone.utc)
    spans = session.execute(select(Span).where(Span.run_id == run.id)).scalars().all()
    total = max([ms_between(run.started_at, end), 1.0]
                + [ms_between(run.started_at, sp.ended_at) for sp in spans if sp.ended_at])
    parents = {sp.parent_span_id for sp in spans}

    steps = []
    for sp, depth in _tree_order(spans):
        start = ms_between(run.started_at, sp.started_at)
        duration = ms_between(sp.started_at, sp.ended_at or end)
        meta = parse_object(sp.metadata_json)
        left = min(start / total * 100, 99.7)
        steps.append({
            "id": sp.id, "name": sp.name, "kind": sp.kind, "status": sp.status, "depth": depth,
            "parent_id": sp.parent_span_id, "has_children": sp.id in parents,
            "start_ms": start, "duration_ms": duration,
            "left": round(left, 3), "width": round(min(max(duration / total * 100, 0.3), 100 - left), 3),
            "usage": step_usage(meta) if sp.kind == "llm" else None,
        })
    return steps, total


def mark_steps(steps: list[dict], finished_run: bool = True) -> str | None:
    """Mark what to look at first, and return its id: the step where a failure
    began, or else the slowest step."""
    failed = [s for s in steps if s["status"] == "error"]
    passed_up = {s["parent_id"] for s in failed}
    for step in failed:
        step["mark"] = "failed"
        step["loud"] = step["id"] not in passed_up  # the failure began here
    if failed:
        return max(failed, key=lambda s: s["depth"])["id"]
    finished = [s for s in steps if not s["has_children"] and s["status"] != "running"]
    if len(finished) < 2 or not finished_run:
        return finished[-1]["id"] if finished else None
    slowest = max(finished, key=lambda s: s["duration_ms"])
    slowest["mark"] = "slowest"
    slowest["loud"] = True
    return slowest["id"]


# ---------------------------------------------------------------------------
# The list of runs
# ---------------------------------------------------------------------------

def _day(moment: datetime, today) -> str:
    day = as_utc(moment).astimezone().date()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    if day > today - timedelta(days=7):
        return day.strftime("%A")
    return f"{day.day} {day:%B %Y}"


def _matching(query, status, version, agent):
    """The filters for a search. Searches every run, not only the ones on screen."""
    filters = []
    if query:
        def has(column):
            return column.icontains(query, autoescape=True)
        filters.append(or_(
            has(Run.name), has(Run.error_message), has(Run.agent_version),
            Run.id.startswith(query, autoescape=True),
            exists().where(Span.run_id == Run.id, or_(has(Span.name), has(Span.error_message))),
        ))
    if status in ("ok", "error", "running"):
        filters.append(Run.status == status)
    if version:
        filters.append(Run.agent_version == version)
    if agent:
        filters.append(Run.name == agent)
    return filters


def load_sidebar() -> dict:
    """How many runs there are of each kind, and the agents used most recently."""
    with get_session() as session:
        counts = dict(session.execute(select(Run.status, func.count()).group_by(Run.status)).all())
        agents = session.execute(
            select(Run.name, func.count()).group_by(Run.name)
            .order_by(func.max(Run.started_at).desc()).limit(_SIDE_AGENTS)
        ).all()
    return {
        "all": sum(counts.values()), "error": counts.get("error", 0), "running": counts.get("running", 0),
        "agents": [{"name": name, "runs": n} for name, n in agents],
    }


def previous_run(session, run: Run) -> Run | None:
    """The finished run of the same agent before this one."""
    return session.execute(
        select(Run).where(Run.name == run.name, Run.started_at < run.started_at, Run.status != "running")
        .order_by(Run.started_at.desc()).limit(1)
    ).scalar_one_or_none()


def load_runs(query="", status="", version="", agent="", show=PAGE_SIZE) -> dict:
    """Everything the run list needs."""
    now = datetime.now(timezone.utc)
    today = datetime.now().date()
    filters = _matching(query, status, version, agent)
    with get_session() as session:
        total = session.execute(select(func.count()).select_from(Run).where(*filters)).scalar_one()
        runs = session.execute(
            select(Run).where(*filters).order_by(Run.started_at.desc()).limit(show)
        ).scalars().all()
        versions = session.execute(
            select(Run.agent_version).where(Run.agent_version.is_not(None)).distinct()
        ).scalars().all()
        rows = []
        # SQLite allows a limited number of values in one query
        for i in range(0, len(runs), 500):
            rows += session.execute(
                select(Span.run_id, Span.id, Span.parent_span_id, Span.name, Span.kind, Span.status,
                       Span.started_at, Span.ended_at, Span.metadata_json)
                .where(Span.run_id.in_([r.id for r in runs[i:i + 500]]))
                .order_by(Span.started_at)
            ).all()

    by_run = defaultdict(list)
    for row in rows:
        by_run[row.run_id].append(row)

    days = []
    for run in runs:
        spans = by_run[run.id]
        end = run.ended_at or now
        duration = max(ms_between(run.started_at, end), 1.0)
        failed = [sp for sp in spans if sp.status == "error"]
        passed_up = {sp.parent_span_id for sp in failed}
        item = {
            "id": run.id, "name": run.name, "version": run.agent_version, "status": run.status,
            "error": run.error_message, "started_at": run.started_at, "duration_ms": duration,
            "steps": len(spans),
            "usage": total_usage([step_usage(parse_object(sp.metadata_json)) for sp in spans if sp.kind == "llm"]),
            # Where the failure began, not the steps around it that failed because of it
            "failed_step": next((sp.name for sp in failed if sp.id not in passed_up), None),
            "last_step": spans[-1].name if spans else None,
            "warnings": check_anomalies(run.id) if run.status == "running" else [],
        }
        day = _day(run.started_at, today)
        if not days or days[-1]["label"] != day:
            days.append({"label": day, "runs": []})
        days[-1]["runs"].append(item)

    return {"days": days, "shown": len(runs), "total": total, "versions": sorted(versions)}


# ---------------------------------------------------------------------------
# Comparing two runs
# ---------------------------------------------------------------------------

def compare_steps(steps_a: list[dict], steps_b: list[dict]) -> list[dict]:
    """Pair up the steps of two runs. The same step has the same name and kind,
    under the same parent, and is the same one in line when it repeats."""
    def keyed(steps):
        keys, result, count = {}, {}, Counter()
        for step in steps:
            base = (keys.get(step["parent_id"]), step["name"], step["kind"])
            key = (*base, count[base])
            count[base] += 1
            keys[step["id"]] = key
            result[key] = step
        return result

    a, b = keyed(steps_a), keyed(steps_b)
    order = list(a)
    for i, key in enumerate(keys_b := list(b)):  # put steps only in B after the one before them
        if key not in a:
            before = keys_b[i - 1] if i else None
            order.insert(order.index(before) + 1 if before else 0, key)

    longest = max([s["duration_ms"] for s in steps_a + steps_b], default=0) or 1
    pairs = []
    for key in order:
        one, two = a.get(key), b.get(key)
        step = one or two
        pairs.append({
            "name": step["name"], "kind": step["kind"], "depth": step["depth"], "a": one, "b": two,
            "width_a": one["duration_ms"] / longest * 100 if one else 0,
            "width_b": two["duration_ms"] / longest * 100 if two else 0,
            "change_ms": two["duration_ms"] - one["duration_ms"] if one and two else None,
        })
    both = [p for p in pairs if p["change_ms"] is not None]
    if both:
        biggest = max(both, key=lambda p: abs(p["change_ms"]))
        # Tiny differences are noise, not news
        if abs(biggest["change_ms"]) > max(20, longest * 0.05):
            biggest["mark"] = "biggest change"
    return pairs


# ---------------------------------------------------------------------------
# Warnings about a run that is still going
# ---------------------------------------------------------------------------

def check_anomalies(run_id: str) -> list[dict]:
    try:
        now = datetime.now(timezone.utc)
        with get_session() as session:
            run = session.get(Run, run_id)
            if run is None or run.status != "running":
                return []

            spans = session.execute(
                select(Span)
                .where(Span.run_id == run_id)
                .order_by(Span.started_at)
            ).scalars().all()

            anomalies = []

            # CHECK 1 — Repeated tool call
            tool_names = [sp.name for sp in spans if sp.kind == "tool" and sp.status == "ok"]
            if tool_names:
                best_name = None
                best_count = 0
                cur_name = tool_names[0]
                cur_count = 1
                for n in tool_names[1:]:
                    if n == cur_name:
                        cur_count += 1
                    else:
                        if cur_count > best_count:
                            best_count = cur_count
                            best_name = cur_name
                        cur_name = n
                        cur_count = 1
                if cur_count > best_count:
                    best_count = cur_count
                    best_name = cur_name
                if best_count >= 5:
                    anomalies.append({
                        "code": "LOOP_SUSPECTED",
                        "message": f"'{best_name}' was called {best_count} times in a row. It may be stuck in a loop.",
                        "severity": "danger",
                    })

            # CHECK 2 — Cost spike
            total_cost = 0.0
            for sp in spans:
                if sp.metadata_json and sp.status == "ok":
                    meta = parse_object(sp.metadata_json)
                    if meta:
                        cost = meta.get("cost_usd")
                        if cost is not None:
                            try:
                                total_cost += float(cost)
                            except (TypeError, ValueError):
                                pass
            threshold = float(os.environ.get("GLASSPIPE_COST_ALERT_USD", "0.50"))
            if total_cost > threshold:
                anomalies.append({
                    "code": "COST_SPIKE",
                    "message": f"This run has cost ${total_cost:.2f}, more than your ${threshold:.2f} limit.",
                    "severity": "warn",
                })

            # CHECK 3 — Step count spike
            completed_count = sum(1 for sp in spans if sp.status == "ok")
            if completed_count > 10:
                past_ids = session.execute(
                    select(Run.id)
                    .where(Run.name == run.name)
                    .where(Run.status == "ok")
                    .where(Run.id != run_id)
                    .order_by(Run.started_at.desc())
                    .limit(20)
                ).scalars().all()
                if past_ids:
                    count_rows = session.execute(
                        select(Span.run_id, func.count().label("n"))
                        .where(Span.run_id.in_(past_ids))
                        .where(Span.status == "ok")
                        .group_by(Span.run_id)
                    ).all()
                    span_counts = [r.n for r in count_rows]
                    if span_counts:
                        avg = sum(span_counts) / len(span_counts)
                        if completed_count > avg * 2.5:
                            anomalies.append({
                                "code": "STEP_COUNT",
                                "message": f"{completed_count} steps so far. This agent normally takes about {avg:.0f}.",
                                "severity": "warn",
                            })

            # CHECK 4 — Long running
            if run.started_at:
                elapsed = now - as_utc(run.started_at)
                minutes = elapsed.total_seconds() / 60.0
                if minutes > 5:
                    anomalies.append({
                        "code": "LONG_RUNNING",
                        "message": f"Still running after {minutes:.0f} minutes.",
                        "severity": "warn",
                    })

            return anomalies
    except Exception:
        return []
