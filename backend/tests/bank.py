"""A fake city whose banks act: they accept or reject requests, and answer with events."""

import asyncio
import json
from datetime import timedelta

import httpx
from conftest import KEY, FakeCity
from town import NOW, Town


async def send(app, event: dict) -> None:
    headers = {"Authorization": f"Bearer {KEY}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://b", headers=headers) as client:
        assert (await client.post("/events", json=event)).status_code == 200


def _found(raw: dict | None) -> httpx.Response:
    return httpx.Response(200, json=raw) if raw else httpx.Response(404, json={"error": "NOT_FOUND"})


class Bank(FakeCity):
    """Accepts what it is told to accept, and answers each action with an event."""

    def __init__(self) -> None:
        super().__init__()
        self.town = Town()
        self.status = "RUNNING"
        self.down = False
        self.app = None
        self.minutes = 8  # until the run ends
        self.cases: dict[str, dict] = {}
        self.requests: list[dict] = []
        self.freezes: dict[str, dict] = {}
        self.replies: list[tuple[str, str]] = []
        self.rejections: list[str] = []
        self.kind = "PERMANENT"
        self.silences = 0  # 504: the bank works but does not answer
        self.answers = {"HOW_IT_HAPPENED": "Somebody took my code."}
        self.copies = 1  # how often each event arrives
        self.slow: set[str] = set()  # kinds of actions whose result waits for `finish`
        self.n = 10

    async def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/runs/R-1").strip("/").split("/")
        body = json.loads(request.content) if request.content else {}
        if request.method == "GET" and path == [""]:
            cases = [{"case_id": key, "message_ids": value["message_ids"]} for key, value in self.cases.items()]
            return httpx.Response(200, json={"status": self.status, "at": NOW.isoformat(), "cases": cases})
        if self.down and path[0] in ("accounts", "transfers"):
            return httpx.Response(503, json={"error": "DOWN", "message": ""})
        if path[0] == "transfers":
            return _found(self.town.raw_transfer(path[1]))
        if path[0] == "accounts" and path[-1] == "transfers":
            return _found({"transfers": self.town.raw_transfers(path[1])})
        if path[0] == "accounts":
            raw = self.town.raw_account(path[1])
            for freeze in (raw or {}).get("freezes", []):
                freeze |= self.freezes.get(freeze["freeze_id"], {})
            return _found(raw)
        if path[0] == "freezes":
            return httpx.Response(200, json=self.freezes[path[1]])
        if path[0] == "actions":
            return httpx.Response(200, json=next(a for a in self.requests if a["action_id"] == path[1]))
        if path[-1] == "reply":
            self.replies.append((path[1], body["message"]))
            return httpx.Response(200, json={"message_id": path[1]})
        if path == ["cases"]:
            case_id = f"K-{len(self.cases) + 1}"
            self.cases[case_id] = {"message_ids": body["message_ids"], "closing": None}
            return httpx.Response(201, json={"case_id": case_id})
        if path[-1] == "messages":
            self.cases[path[1]]["message_ids"].append(body["message_id"])
            return httpx.Response(200, json={"case_id": path[1]})
        if path[-1] == "close":
            self.cases[path[1]]["closing"] = body
            return httpx.Response(200, json={"case_id": path[1], "outcome": body["outcome"]})
        if path[-1] == "actions":
            return self._act(body)
        return await super().answer(request)

    def _act(self, body: dict) -> httpx.Response:
        result = self._result(body)
        number = len(self.requests) + 1
        action = {"action_id": f"A-{number}", "ready_at": NOW.isoformat(), "request": body, "result": result}
        self.requests.append(action)
        if body["type"] == "REQUEST_FREEZE" and self.silences:
            self.silences -= 1
            return httpx.Response(504, json={"error": "BANK_TIMEOUT", "message": ""})
        if body["type"] not in self.slow:
            self.finish(action)
        return httpx.Response(202, json={"action_id": action["action_id"], "ready_at": action["ready_at"]})

    def finish(self, action: dict) -> None:
        self.tell("ACTION_RESULT", action_id=action["action_id"], result=action["result"])

    def _result(self, body: dict) -> dict:
        match body["type"]:
            case "REQUEST_FREEZE" if self.rejections:
                return {"status": "REJECTED", "reason": self.rejections.pop(0)}
            case "REQUEST_FREEZE":
                freeze_id = f"FZ-{len(self.freezes) + 1}"
                self.freezes[freeze_id] = {
                    "freeze_id": freeze_id, "account_id": body["account_id"], "amount": body["amount"],
                    "kind": self.kind, "basis": body["basis"], "status": "ACTIVE",
                }  # fmt: skip
                return {"status": "ACCEPTED", "freeze_id": freeze_id, "kind": self.kind}
            case "CONFIRM_FREEZE":
                self.freezes[body["freeze_id"]] |= {"status": "ACTIVE", "kind": "PERMANENT", "basis": body["basis"]}
                return {"status": "ACCEPTED", "freeze_id": body["freeze_id"], "kind": "PERMANENT"}
            case "RELEASE_FREEZE":
                self.freezes[body["freeze_id"]]["status"] = "RELEASED"
                return {"status": "ACCEPTED", "freeze_id": body["freeze_id"]}
            case "ASK_CALLER" if body["info"] in self.answers:
                answer = {"evidence_id": f"ST-{len(self.requests)}", "text": self.answers[body["info"]]}
                return {"status": "AVAILABLE", "attachments": []} | answer
            case "ASK_CALLER":
                return {"status": "NONE"}
            case "LIST_REQUESTS":
                return {"requests": [self._listed(a) for a in self.requests if a["request"]["type"] == "REQUEST_FREEZE"]}
        return {"status": "DONE"}

    @staticmethod
    def _listed(action: dict) -> dict:
        wanted = {key: action["request"][key] for key in ("account_id", "amount", "basis")}
        return {"sent_at": action["ready_at"]} | wanted | action["result"]

    def tell(self, kind: str, **payload) -> None:
        self.n += 1
        event = {"run_id": "R-1", "n": self.n, "kind": kind, "at": NOW.isoformat()} | payload
        self.events.append(event)
        if self.app is not None:  # otherwise we are down, and find it in the inbox later
            for _ in range(self.copies):
                asyncio.get_running_loop().create_task(send(self.app, event))

    def sent(self, type: str) -> list[dict]:
        return [action["request"] for action in self.requests if action["request"]["type"] == type]

    def closing(self, case_id: str = "K-1") -> dict | None:
        return self.cases.get(case_id, {}).get("closing")

    def started(self) -> dict:
        return {
            "run_id": "R-1", "n": 1, "kind": "RUN_STARTED", "at": NOW.isoformat(), "starts_at": NOW.isoformat(),
            "ends_at": (NOW + timedelta(minutes=self.minutes)).isoformat(), "seconds_per_minute": 1,
        }  # fmt: skip
