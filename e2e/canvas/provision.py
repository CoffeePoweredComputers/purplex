#!/usr/bin/env python3
"""Register Purplex in the local Canvas and make a course that uses it.

Run by ``canvas.sh provision``, with Purplex already running with LTI on: the
registration is made from Purplex's own ``/embed/lti/config.json`` and its
public key, as an administrator would. Creates, through Canvas's REST API:

- the LTI registration (developer key), switched on;
- a published course with the tool installed in it by client ID, one teacher
  and two students with generated passwords;
- one published External Tool assignment per embed of ``ASSIGNMENTS``, worth 10
  points, whose address is the embed's.

What it made goes to ``provision.json`` in the state directory (mode 600; it
holds the passwords, which are never printed). ``manage.py seed_e2e_lti`` and
``canvas.spec.ts`` read it. Running it again keeps what is still there and
gives Canvas Purplex's present key: do that after making a new tool key.

Standard library only.
"""

import json
import os
import secrets
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PURPLEX_URL = os.environ.get("PURPLEX_URL", "http://localhost:5173").rstrip("/")
STATE_DIR = Path(os.environ["CANVAS_STATE_DIR"])
STATE_FILE = STATE_DIR / "provision.json"

# The issuer of every Canvas that does not set another (config/security.yml).
ISSUER = "https://canvas.instructure.com"
TOOL_NAME = "Purplex (local E2E)"
POINTS = 10

# The embeds seed_e2e_lti creates, and what their assignments are called.
ASSIGNMENTS = {
    "canvas-mcq": "Purplex multiple choice",
    "canvas-refute": "Purplex Refute",
    "canvas-debugfix": "Purplex Debug-fix",
    "canvas-eipl": "Purplex Explain in plain language",
}
PEOPLE = {
    "teacher": "TeacherEnrollment",
    "student1": "StudentEnrollment",
    "student2": "StudentEnrollment",
}


class Refused(Exception):
    """An HTTP answer other than 2xx."""

    def __init__(self, method: str, url: str, status: int, said: str):
        self.status = status
        super().__init__(f"{method} {url}: {status} {said[:500]}")


def fetch(method: str, url: str, token: str = "", body: Any = None) -> Any:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        # The first request to a cold Canvas compiles what it needs.
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        said = error.read().decode("utf-8", "replace")
        raise Refused(method, url, error.code, said) from error


def read_canvas_env() -> dict[str, str]:
    path = STATE_DIR / "canvas.env"
    if not path.exists():
        sys.exit(f"{path} is missing: run canvas.sh build, start and token first")
    lines = path.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def save(state: dict[str, Any]) -> None:
    """Replace the state file in one step; mkstemp makes it mode 600."""
    handle, name = tempfile.mkstemp(dir=STATE_DIR, prefix=".provision.")
    with os.fdopen(handle, "w") as file:
        json.dump(state, file, indent=2)
        file.write("\n")
    os.replace(name, STATE_FILE)


def purplex(path: str) -> Any:
    try:
        return fetch("GET", f"{PURPLEX_URL}{path}")
    except (Refused, urllib.error.URLError, ValueError) as error:
        sys.exit(
            f"{PURPLEX_URL}{path} does not answer ({error}). Start Purplex with "
            "DEMO_EMBED_ENABLED, LTI_EMBED_ENABLED, LTI_TOOL_BASE_URL and "
            "LTI_TOOL_PRIVATE_KEY set."
        )


def tool_configuration() -> dict[str, Any]:
    """Purplex's configuration, with its key itself instead of the key's
    address: Canvas, in its container, cannot fetch that, and prefers the
    address when it is given both."""
    configuration = purplex("/embed/lti/config.json")
    keys = purplex("/embed/lti/jwks/")["keys"]
    if not keys:
        sys.exit("Purplex publishes no key: set LTI_TOOL_PRIVATE_KEY")
    del configuration["public_jwk_url"]
    configuration["public_jwk"] = keys[0]
    return configuration


class Provisioner:
    def __init__(self) -> None:
        env = read_canvas_env()
        if not env.get("CANVAS_ADMIN_TOKEN"):
            sys.exit("no admin token: run canvas.sh token first")
        self.canvas_url = env["CANVAS_URL"]
        self._token = env["CANVAS_ADMIN_TOKEN"]
        known = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
        self.state: dict[str, Any] = {
            "canvas_url": self.canvas_url,
            "purplex_url": PURPLEX_URL,
            "issuer": ISSUER,
            "users": known.get("users", {}),
            "assignments": known.get("assignments", {}),
        }
        for name in ("registration_id", "client_id", "course_id", "deployment_id"):
            if name in known:
                self.state[name] = known[name]

    def canvas(self, method: str, path: str, body: Any = None) -> Any:
        return fetch(method, f"{self.canvas_url}/api/v1{path}", self._token, body)

    def is_there(self, path: str) -> bool:
        """Whether Canvas still has something made before."""
        try:
            found = self.canvas("GET", path)
        except Refused as error:
            if error.status in (401, 404):
                return False
            raise
        return found.get("workflow_state") != "deleted"

    def registration(self) -> None:
        path = "/accounts/1/lti_registrations"
        body = {
            "name": TOOL_NAME,
            # Otherwise "locked by an administrator" when a course installs it.
            "lock_deploying": False,
            "workflow_state": "on",
            "configuration": tool_configuration(),
        }
        known = self.state.get("registration_id")
        if known and self.is_there(f"{path}/{known}"):
            self.canvas("PUT", f"{path}/{known}", body)
            return
        made = self.canvas("POST", path, body)
        self.state |= {
            "registration_id": made["id"],
            "client_id": str(made["developer_key_id"]),
        }
        self.state.pop("deployment_id", None)
        save(self.state)

    def course(self) -> None:
        known = self.state.get("course_id")
        if known and self.is_there(f"/courses/{known}"):
            return
        made = self.canvas(
            "POST",
            "/accounts/1/courses",
            {
                "course": {"name": "Purplex E2E", "course_code": "PLX-E2E"},
                "offer": True,
            },
        )
        # Everything in a course goes with it.
        self.state |= {"course_id": made["id"], "users": {}, "assignments": {}}
        self.state.pop("deployment_id", None)
        save(self.state)

    def installation(self) -> None:
        if "deployment_id" in self.state:
            return
        made = self.canvas(
            "POST",
            f"/courses/{self.state['course_id']}/external_tools",
            {"client_id": self.state["client_id"]},
        )
        self.state["deployment_id"] = made["deployment_id"]
        save(self.state)

    def people(self) -> None:
        for who, enrollment in PEOPLE.items():
            if who in self.state["users"]:
                continue
            login = f"{who}-{secrets.token_hex(4)}@canvas.invalid"
            password = secrets.token_urlsafe(18)
            made = self.canvas(
                "POST",
                "/accounts/1/users",
                {
                    "user": {
                        "name": f"E2E {who}",
                        "skip_registration": True,
                        "terms_of_use": True,
                    },
                    "pseudonym": {"unique_id": login, "password": password},
                },
            )
            self.canvas(
                "POST",
                f"/courses/{self.state['course_id']}/enrollments",
                {
                    "enrollment": {
                        "user_id": made["id"],
                        "type": enrollment,
                        "enrollment_state": "active",
                        "notify": False,
                    }
                },
            )
            self.state["users"][who] = {
                "id": made["id"],
                "login": login,
                "password": password,
            }
            save(self.state)

    def course_assignments(self) -> None:
        course = f"/courses/{self.state['course_id']}/assignments"
        for embed, name in ASSIGNMENTS.items():
            known = self.state["assignments"].get(embed)
            if known and self.is_there(f"{course}/{known}"):
                continue
            made = self.canvas(
                "POST",
                course,
                {
                    "assignment": {
                        "name": name,
                        "points_possible": POINTS,
                        "submission_types": ["external_tool"],
                        "external_tool_tag_attributes": {
                            "url": f"{PURPLEX_URL}/embed/{embed}/",
                            "new_tab": False,
                        },
                        "published": True,
                    }
                },
            )
            self.state["assignments"][embed] = made["id"]
            save(self.state)

    def run(self) -> None:
        self.registration()
        self.course()
        self.installation()
        self.people()
        self.course_assignments()
        save(self.state)


def main() -> None:
    provisioner = Provisioner()
    try:
        provisioner.run()
    except (Refused, urllib.error.URLError) as error:
        sys.exit(f"Canvas: {error}")
    state = provisioner.state
    print(f"course: {state['canvas_url']}/courses/{state['course_id']}")
    print(f"client ID: {state['client_id']}, deployment: {state['deployment_id']}")
    print(f"logins and passwords: {STATE_FILE}")
    print(f"next, in Purplex's environment: python manage.py seed_e2e_lti {STATE_FILE}")


if __name__ == "__main__":
    main()
