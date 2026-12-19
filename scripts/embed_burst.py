#!/usr/bin/env python
"""Burst test for the embedded demo: a classroom opening one embed at once.

Opens N demo visitor sessions spread over a time window, and has each visitor
submit M answers to the embed's problem, one after another (wait for the
graded result, think, submit again), the way the embed page does it:

    POST /api/embed/session/        -> token
    POST /api/embed/consent/        (the notice's Start button)
    POST /api/submit/               -> task_id   (Authorization: Embed <token>)
    POST /api/auth/sse-token/       -> sse_token
    GET  /api/tasks/<id>/stream/?sse_token=...   until completed/failed/timeout

Reports latency percentiles (session, submit, submit-to-graded), the status
codes of every request (429 and 503 with their error codes), and the depth of
the demo queue (LLEN of DEMO_CELERY_QUEUE on the broker) sampled every second.

Scratch-quality tooling for a LOCAL real-worker stack (docs/integrations/
EMBED.md, "Burst test"); never point it at production. It creates demo users
and submissions and uses up the demo caps.

Distinct client addresses: with --distinct-ips each visitor sends its own
X-Forwarded-For address (10.77.x.y). Django honours that header only under
TRUSTED_PROXY_MODE=x-forwarded-for, the development default; production
refuses to run the demo in that mode. Without the flag every visitor shares
the script's address, which is what a classroom behind one NAT looks like.

Usage (stack running, see EMBED.md):
    python scripts/embed_burst.py --embed e2e-debugfix --visitors 40 \\
        --submissions 3 --window 120 --distinct-ips \\
        --broker redis://localhost:6390/0
"""

import argparse
import json
import random
import statistics
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

import redis
import requests

# Correct answers for the seeded E2E Debug-fix problems (seed_e2e_data).
DEFAULT_ANSWERS = {
    "e2e-debugfix-1": (
        "def sum_to_n(n):\n"
        "    total = 0\n"
        "    for i in range(1, n + 1):\n"
        "        total += i\n"
        "    return total"
    ),
    "e2e-java-debugfix-1": (
        "public static boolean isSorted(int[] nums) {\n"
        "    for (int i = 0; i + 1 < nums.length; i++) {\n"
        "        if (nums[i] > nums[i + 1]) {\n"
        "            return false;\n"
        "        }\n"
        "    }\n"
        "    return true;\n"
        "}"
    ),
    "e2e-c-debugfix-1": (
        "int sumArray(const int* nums, int nums_len) {\n"
        "    int total = 0;\n"
        "    for (int i = 0; i < nums_len; i++) {\n"
        "        total += nums[i];\n"
        "    }\n"
        "    return total;\n"
        "}"
    ),
}

HTTP_TIMEOUT = 30


@dataclass
class Results:
    lock: threading.Lock = field(default_factory=threading.Lock)
    statuses: Counter = field(default_factory=Counter)
    outcomes: Counter = field(default_factory=Counter)
    session_s: list = field(default_factory=list)
    submit_s: list = field(default_factory=list)
    graded_s: list = field(default_factory=list)
    depth: list = field(default_factory=list)

    def status(self, step: str, response: requests.Response) -> None:
        code = ""
        if response.status_code >= 400:
            try:
                code = response.json().get("code", "")
            except ValueError:
                code = ""
        with self.lock:
            self.statuses[(step, response.status_code, code)] += 1

    def add(self, name: str, value) -> None:
        with self.lock:
            if name == "outcome":
                self.outcomes[value] += 1
            else:
                getattr(self, name).append(value)


def wait_for_result(base, session, token, task_id, results) -> str:
    """Follow the task's SSE stream until a final event; return its name."""
    auth = {"Authorization": f"Embed {token}"}
    response = session.post(
        f"{base}/api/auth/sse-token/", headers=auth, timeout=HTTP_TIMEOUT
    )
    results.status("sse_token", response)
    if response.status_code != 200:
        return "no_sse_token"
    sse_token = response.json()["sse_token"]
    with session.get(
        f"{base}/api/tasks/{task_id}/stream/",
        params={"sse_token": sse_token},
        stream=True,
        timeout=(HTTP_TIMEOUT, 900),
    ) as stream:
        results.status("stream", stream)
        if stream.status_code != 200:
            return "no_stream"
        event = None
        for line in stream.iter_lines(decode_unicode=True):
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and event in (
                "completed",
                "failed",
                "timeout",
                "error",
            ):
                if event == "completed":
                    data = json.loads(line.split(":", 1)[1])
                    result = data.get("result") or {}
                    return "correct" if result.get("is_correct") else "graded"
                return event
    return "stream_closed"


def visitor(index, args, answer, results, start_at) -> None:
    time.sleep(max(0.0, start_at - time.monotonic()))
    session = requests.Session()
    if args.distinct_ips:
        session.headers["X-Forwarded-For"] = f"10.77.{index // 250}.{index % 250 + 1}"

    started = time.monotonic()
    response = session.post(
        f"{args.base}/api/embed/session/",
        json={"public_id": args.embed},
        timeout=HTTP_TIMEOUT,
    )
    results.status("session", response)
    if response.status_code != 201:
        results.add("outcome", "no_session")
        return
    results.add("session_s", time.monotonic() - started)
    data = response.json()
    token, slug = data["token"], data["problem_slug"]
    auth = {"Authorization": f"Embed {token}"}

    response = session.post(
        f"{args.base}/api/embed/consent/", headers=auth, timeout=HTTP_TIMEOUT
    )
    results.status("consent", response)

    for attempt in range(args.submissions):
        if attempt:
            time.sleep(random.uniform(0, args.think))
        started = time.monotonic()
        response = session.post(
            f"{args.base}/api/submit/",
            headers=auth,
            json={"problem_slug": slug, "raw_input": answer},
            timeout=HTTP_TIMEOUT,
        )
        results.status("submit", response)
        if response.status_code != 202:
            results.add("outcome", f"submit_{response.status_code}")
            continue
        results.add("submit_s", time.monotonic() - started)
        outcome = wait_for_result(
            args.base, session, token, response.json()["task_id"], results
        )
        results.add("outcome", outcome)
        if outcome in ("correct", "graded"):
            results.add("graded_s", time.monotonic() - started)


def sample_depth(broker, queue, results, stop, t0) -> None:
    client = redis.Redis.from_url(broker)
    while not stop.is_set():
        try:
            depth = int(client.llen(queue))
        except redis.RedisError:
            depth = -1
        results.add("depth", (round(time.monotonic() - t0), depth))
        stop.wait(1.0)


def percentiles(values) -> str:
    if not values:
        return "n=0"
    ordered = sorted(values)
    if len(ordered) > 1:
        cuts = statistics.quantiles(ordered, n=100, method="inclusive")
    else:
        cuts = ordered * 99

    def pick(p):
        return cuts[p - 1]

    return (
        f"n={len(ordered)} p50={pick(50):.1f}s p90={pick(90):.1f}s "
        f"p95={pick(95):.1f}s max={ordered[-1]:.1f}s"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--embed", required=True, help="Embed public_id")
    parser.add_argument("--visitors", type=int, default=40)
    parser.add_argument("--submissions", type=int, default=3)
    parser.add_argument(
        "--window", type=float, default=120, help="Seconds over which visitors arrive"
    )
    parser.add_argument(
        "--think",
        type=float,
        default=20,
        help="Up to this many seconds between a visitor's submissions",
    )
    parser.add_argument("--answer-file", help="Answer to submit (default: built in)")
    parser.add_argument("--distinct-ips", action="store_true")
    parser.add_argument("--broker", default="redis://localhost:6379/0")
    parser.add_argument("--queue", default="demo")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    random.seed(args.seed)

    session = requests.post(
        f"{args.base}/api/embed/session/",
        json={"public_id": args.embed},
        timeout=HTTP_TIMEOUT,
    )
    if session.status_code != 201:
        raise SystemExit(f"Cannot start a session: {session.status_code}")
    slug = session.json()["problem_slug"]
    if args.answer_file:
        with open(args.answer_file, encoding="utf-8") as handle:
            answer = handle.read()
    elif slug in DEFAULT_ANSWERS:
        answer = DEFAULT_ANSWERS[slug]
    else:
        raise SystemExit(f"No built-in answer for {slug}; pass --answer-file")

    results = Results()
    stop = threading.Event()
    t0 = time.monotonic()
    sampler = threading.Thread(
        target=sample_depth,
        args=(args.broker, args.queue, results, stop, t0),
        daemon=True,
    )
    sampler.start()
    threads = []
    for index in range(args.visitors):
        start_at = t0 + random.uniform(0, args.window)
        thread = threading.Thread(
            target=visitor, args=(index, args, answer, results, start_at)
        )
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - t0
    stop.set()
    sampler.join()

    print(
        f"embed={args.embed} problem={slug} visitors={args.visitors} "
        f"submissions_each={args.submissions} window={args.window:.0f}s "
        f"think<={args.think:.0f}s distinct_ips={args.distinct_ips} "
        f"elapsed={elapsed:.0f}s"
    )
    print(f"session latency:          {percentiles(results.session_s)}")
    print(f"submit accepted (202):    {percentiles(results.submit_s)}")
    print(f"submit to graded result:  {percentiles(results.graded_s)}")
    print("responses (step, status, code):")
    for (step, status, code), count in sorted(results.statuses.items()):
        print(f"  {step:10} {status} {code:20} {count}")
    print("outcomes:", dict(sorted(results.outcomes.items())))
    depths = [d for _, d in results.depth if d >= 0]
    print(f"queue depth: max={max(depths, default=0)}")
    timeline = " ".join(f"{t}s:{d}" for t, d in results.depth if t % 10 == 0)
    print(f"queue depth every 10 s: {timeline}")


if __name__ == "__main__":
    main()
