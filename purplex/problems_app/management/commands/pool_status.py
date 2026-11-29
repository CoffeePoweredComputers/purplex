"""
Django management command to show Docker container pool status.

Read-only: it asks the Docker daemon which sandbox containers exist and never
creates a DockerExecutionService. A service built here would start a pool of
its own inside this command and remove containers again on exit. The counters
each worker keeps in memory (hit rate, health checks, ...) are not visible
from another process; the ``cleanup.log_pool_metrics`` task logs them.

Usage:
    python manage.py pool_status              # One-time check
    python manage.py pool_status --watch      # Continuous monitoring (refresh every 5s)
    python manage.py pool_status --json       # JSON output for scripts
"""

import json
import sys
import time
from collections import Counter

from django.conf import settings
from django.core.management.base import BaseCommand

from purplex.problems_app.services.docker_execution_service import (
    POOL_LABEL,
    POOL_OWNER_LABEL,
)

try:
    import docker

    DOCKER_AVAILABLE = True
except ImportError:
    DOCKER_AVAILABLE = False

try:
    import psutil

    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False

# Pool containers created before owner labels existed.
UNLABELLED_OWNER = "(no owner label)"


def assess_health(owner_counts: dict[str, int], non_pool: int, pool_size: int) -> str:
    """Rate the container counts against the configured pool size.

    Each process keeps at most ``pool_size`` warm containers. It can briefly
    hold a few more (runs that found the pool empty), so a pool is a WARNING
    above ``pool_size`` and CRITICAL above twice that. Sandbox containers
    outside any pool are single runs that should be gone within seconds.
    """
    largest_pool = max(owner_counts.values(), default=0)
    if largest_pool > 2 * pool_size or non_pool > 2 * pool_size:
        return "CRITICAL"
    if largest_pool > pool_size or non_pool > 0:
        return "WARNING"
    return "HEALTHY"


class Command(BaseCommand):
    help = "Show Docker container pool status (read-only)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--watch",
            action="store_true",
            help="Refresh every 5 seconds (press Ctrl+C to exit)",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Output as JSON",
        )
        parser.add_argument(
            "--compact",
            action="store_true",
            help="Compact output (one line)",
        )

    def handle(self, *args, **options):
        if not DOCKER_AVAILABLE:
            self.stdout.write(
                self.style.ERROR(
                    "Docker SDK not available. Install: pip install docker"
                )
            )
            return

        watch_mode = options["watch"]
        json_output = options["json"]
        compact = options["compact"]

        if watch_mode:
            try:
                while True:
                    self.show_status(json_output, compact)
                    if not json_output and not compact:
                        self.stdout.write("\n(Press Ctrl+C to exit)\n")
                    time.sleep(5)
            except KeyboardInterrupt:
                self.stdout.write("\nMonitoring stopped.")
                sys.exit(0)
        else:
            self.show_status(json_output, compact)

    def show_status(self, json_output=False, compact=False):
        """Collect and display pool status"""
        code_execution = settings.CODE_EXECUTION
        docker_image = code_execution.get(
            "DOCKER_IMAGE", "purplex/python-sandbox:latest"
        )
        pool_size = code_execution.get("POOL_SIZE", 5)

        try:
            client = docker.from_env()
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to connect to Docker: {e}"))
            return

        try:
            # Get all running sandbox containers. ignore_removed: pools
            # remove containers all the time, also while this list is built.
            all_containers = client.containers.list(
                filters={"ancestor": docker_image}, ignore_removed=True
            )
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to list containers: {e}"))
            return
        finally:
            client.close()

        # Get pool containers (labeled), grouped by the process that owns them
        pool_containers = [
            c for c in all_containers if c.labels.get(POOL_LABEL) == "true"
        ]
        owner_counts = dict(
            Counter(
                c.labels.get(POOL_OWNER_LABEL) or UNLABELLED_OWNER
                for c in pool_containers
            )
        )

        total = len(all_containers)
        pool = len(pool_containers)
        non_pool = total - pool

        if PSUTIL_AVAILABLE:
            mem = psutil.virtual_memory()
            mem_info = {
                "free_gb": round(mem.available / (1024**3), 2),
                "used_gb": round(mem.used / (1024**3), 2),
                "percent": mem.percent,
            }
        else:
            mem_info = {"error": "psutil not available"}

        status_data = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "containers": {
                "total": total,
                "pool": pool,
                "orphaned": non_pool,
                "pool_size_per_process": pool_size,
            },
            "pools": owner_counts,
            "memory": mem_info,
            "health": assess_health(owner_counts, non_pool, pool_size),
        }

        if json_output:
            self.stdout.write(json.dumps(status_data, indent=2))
        elif compact:
            self.print_compact(status_data)
        else:
            self.print_formatted(status_data)

    def print_compact(self, data):
        """Print one-line compact status"""
        containers = data["containers"]
        mem = data["memory"]
        health_symbol = (
            "✅"
            if data["health"] == "HEALTHY"
            else "⚠️"
            if data["health"] == "WARNING"
            else "🚨"
        )

        mem_str = (
            f"{mem.get('free_gb', '?')}GB free" if "free_gb" in mem else "mem: N/A"
        )

        self.stdout.write(
            f"{data['timestamp']} | {health_symbol} {data['health']} | "
            f"containers: {containers['total']} (pool: {containers['pool']} in "
            f"{len(data['pools'])} pools, orphans: {containers['orphaned']}) | "
            f"{mem_str}"
        )

    def print_formatted(self, data):
        """Print full formatted status"""
        # Clear screen for watch mode
        self.stdout.write("\033[2J\033[H")

        self.stdout.write(self.style.SUCCESS("=== Docker Container Pool Status ==="))
        self.stdout.write(f"Time: {data['timestamp']}\n")

        containers = data["containers"]
        mem = data["memory"]
        pool_size = containers["pool_size_per_process"]

        self.stdout.write(self.style.HTTP_INFO("CONTAINERS:"))
        self.stdout.write(f"  Total running:         {containers['total']} containers")
        self.stdout.write(f"  Pool (warm or in use): {containers['pool']} containers")

        orphan_status = "✅" if containers["orphaned"] == 0 else "⚠️"
        orphan_style = (
            self.style.SUCCESS if containers["orphaned"] == 0 else self.style.WARNING
        )
        self.stdout.write(
            f"  Orphaned:              {orphan_style(str(containers['orphaned']))} containers {orphan_status}"
        )
        self.stdout.write(f"  Pool size per process: {pool_size} containers\n")

        self.stdout.write(self.style.HTTP_INFO("POOLS (owner = hostname:pid:id):"))
        if not data["pools"]:
            self.stdout.write("  (none)")
        for owner, count in sorted(data["pools"].items()):
            count_style = (
                self.style.SUCCESS if count <= pool_size else self.style.WARNING
            )
            self.stdout.write(f"  {owner:<40} {count_style(f'{count}/{pool_size}')}")
        self.stdout.write("")

        # Memory info
        if "free_gb" in mem:
            self.stdout.write(self.style.HTTP_INFO("MEMORY:"))
            self.stdout.write(f"  System free:           {mem['free_gb']} GB")
            self.stdout.write(f"  System used:           {mem['used_gb']} GB")

            mem_status = "✅" if mem["percent"] < 75 else "⚠️"
            mem_style = (
                self.style.SUCCESS if mem["percent"] < 75 else self.style.WARNING
            )
            mem_percent = f"{mem['percent']}%"
            self.stdout.write(
                f"  Usage:                 {mem_style(mem_percent)} {mem_status}\n"
            )

        # Overall status
        status_style = {
            "HEALTHY": self.style.SUCCESS,
            "WARNING": self.style.WARNING,
            "CRITICAL": self.style.ERROR,
        }.get(data["health"], self.style.NOTICE)

        status_symbol = {
            "HEALTHY": "✅",
            "WARNING": "⚠️",
            "CRITICAL": "🚨",
        }.get(data["health"], "?")

        self.stdout.write(f"STATUS: {status_style(data['health'])} {status_symbol}")
