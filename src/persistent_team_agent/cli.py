"""Command line entry point: offline demo, API server, worker and dev token tooling."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import signal
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.bootstrap import Container, build_container
from persistent_team_agent.clock import ManualClock
from persistent_team_agent.config import Settings
from persistent_team_agent.security.auth import JwksKeySource
from persistent_team_agent.security.mock_issuer import MockIssuer
from persistent_team_agent.security.redaction import install_redacting_log_filter
from persistent_team_agent.worker.runner import Worker

TENANT = "tenant-alpha"
SERVICE_URL = "https://teams-gateway.example.com"


def _teams_payload(
    activity_id: str,
    text: str,
    *,
    where: tuple[str, str],
    sender_id: str,
    sender_name: str,
    bot_id: str,
    mention: bool = False,
) -> dict[str, Any]:
    conversation_id, conversation_type = where
    payload: dict[str, Any] = {
        "type": "message",
        "id": activity_id,
        "serviceUrl": SERVICE_URL,
        "conversation": {
            "id": conversation_id,
            "conversationType": conversation_type,
            "tenantId": TENANT,
        },
        "from": {"id": sender_id, "name": sender_name},
        "recipient": {"id": bot_id},
        "text": (f"<at>Team Agent</at> {text}" if mention else text),
    }
    if mention:
        payload["entities"] = [{"type": "mention", "mentioned": {"id": bot_id}}]
    return payload


def run_demo(*, verbose: bool = False) -> int:
    """Offline end-to-end walkthrough. Returns a non-zero exit code if any expectation fails."""
    from fastapi.testclient import TestClient

    from persistent_team_agent.api.app import create_app

    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING)
    install_redacting_log_filter()
    failures: list[str] = []

    def expect(condition: bool, label: str) -> None:
        print(f"  [{'ok' if condition else 'FAIL'}] {label}")
        if not condition:
            failures.append(label)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db_url = f"sqlite:///{Path(tmp) / 'demo.db'}"
        settings = Settings(database_url=db_url)
        issuer = MockIssuer(issuer=settings.jwt_issuer, audience=settings.jwt_audience)
        clock = ManualClock(datetime(2026, 12, 14, 8, 0, tzinfo=UTC))  # a Monday
        transport = RecordingTransport()
        container = build_container(
            settings, key_source=issuer.key_source(), transport=transport, clock=clock
        )
        client = TestClient(create_app(container))
        token = issuer.mint(tenant_id=TENANT, service_url=SERVICE_URL)
        headers = {"Authorization": f"Bearer {token}"}
        bot = settings.bot_id
        channel = ("19:release-channel", "channel")
        dm = ("a:dm-avery", "personal")

        def post(payload: dict[str, Any], auth: dict[str, str] | None = None) -> dict[str, Any]:
            response = client.post("/api/teams/messages", json=payload, headers=auth or headers)
            body: dict[str, Any] = response.json()
            body["http"] = response.status_code
            return body

        def say(
            activity_id: str,
            text: str,
            *,
            sender: str,
            where: tuple[str, str],
            mention: bool = False,
            auth: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            name = sender.removeprefix("u-").title()
            payload = _teams_payload(
                activity_id,
                text,
                where=where,
                sender_id=sender,
                sender_name=name,
                bot_id=bot,
                mention=mention,
            )
            return post(payload, auth)

        print("1. Inbound policy, auth and dedup")
        r = say("a1", "Release train moves to Thursday.", sender="u-avery", where=channel)
        expect(r["status"] == "ingested", "unmentioned channel message is ingested, no reply")
        owner = "remember that the release owner is Jordan"
        r = say("a2", owner, sender="u-avery", where=channel, mention=True)
        expect(r["status"] == "queued", "mention in channel is queued for a reply")
        r = say("a2", owner, sender="u-avery", where=channel, mention=True)
        expect(r["status"] == "duplicate", "redelivered activity is deduplicated")
        bad = {"Authorization": "Bearer not-a-valid-token"}
        r = say("a3", "hello", sender="u-avery", where=channel, auth=bad)
        expect(r["http"] == 401, "invalid bearer token is rejected")
        remind = "remind the channel friday to publish the release notes"
        say("a4", remind, sender="u-blake", where=channel, mention=True)
        private = "remember privately that my review is on Wednesday"
        say("a5", private, sender="u-avery", where=dm)
        goal = "research summarize open release risks"
        say("a6", goal, sender="u-blake", where=channel, mention=True)
        say("a7", "what do you remember?", sender="u-avery", where=channel, mention=True)
        say("a8", "what do you remember?", sender="u-avery", where=dm)

        print("2. Worker: interactive replies and background goal")
        Worker(container).drain()
        texts = transport.texts()
        for line in texts:
            print(f"     -> {line}")
        channel_recall = texts[-2] if len(texts) >= 2 else ""
        expect(any("Scheduled" in t for t in texts), "follow-up was scheduled")
        expect(any("Background goal finished" in t for t in texts), "background goal reported")
        expect(
            "Jordan" in channel_recall and "Wednesday" not in channel_recall,
            "channel recall shows shared memory only",
        )
        expect(any("Wednesday" in t for t in texts), "private memory recalled in the 1:1 chat")
        before = len(transport.sent)
        container.close()

        print("3. Restart, then deliver the Friday follow-up exactly once")
        clock.set(datetime(2026, 12, 18, 9, 1, tzinfo=UTC))
        for attempt in range(2):
            restarted = build_container(
                settings, key_source=issuer.key_source(), transport=transport, clock=clock
            )
            delivered = Worker(restarted).run_scheduler_once()
            print(f"     restart {attempt + 1}: delivered {delivered}")
            restarted.close()
            clock.advance(timedelta(minutes=5))
        reminders = [t for t in transport.texts()[before:] if t.startswith("Reminder:")]
        expect(len(reminders) == 1, "reminder delivered once across two restarts")

        audit_container = build_container(
            settings, key_source=issuer.key_source(), transport=transport, clock=clock
        )
        events = audit_container.repo.list_audit(TENANT)
        audit_container.close()
        expect(
            all("Bearer ey" not in json.dumps(e.detail) for e in events),
            "audit records contain no bearer tokens",
        )
        print(
            f"     audit events recorded: {len(events)}; outbound messages: {len(transport.sent)}"
        )

    print("\nDemo " + ("passed" if not failures else f"FAILED: {failures}"))
    return 0 if not failures else 1


def _container_from_env() -> Container:
    settings = Settings.from_env()
    if settings.jwks_json:
        keys = JwksKeySource(json.loads(settings.jwks_json))
    elif settings.jwks_path:
        keys = JwksKeySource.from_file(settings.jwks_path)
    else:
        raise SystemExit("set PTA_JWKS_JSON or PTA_JWKS_PATH (see `team-agent dev-issuer`)")
    return build_container(settings, key_source=keys)


def serve_api(host: str, port: int) -> int:
    import uvicorn

    from persistent_team_agent.api.app import create_app

    logging.basicConfig(level=logging.INFO)
    install_redacting_log_filter()
    uvicorn.run(create_app(_container_from_env()), host=host, port=port)
    return 0


def run_worker() -> int:
    logging.basicConfig(level=logging.INFO)
    install_redacting_log_filter()
    container = _container_from_env()
    worker = Worker(container)

    async def main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):  # Windows event loops
                loop.add_signal_handler(sig, stop.set)
        await worker.run(stop)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    finally:
        container.close()
    return 0


def dev_issuer(out_dir: str) -> int:
    settings = Settings.from_env()
    issuer = MockIssuer(issuer=settings.jwt_issuer, audience=settings.jwt_audience)
    key_path, jwks_path = issuer.write(out_dir)
    print(f"wrote {key_path} (keep local) and {jwks_path}; set PTA_JWKS_PATH={jwks_path}")
    return 0


def dev_token(key_path: str, tenant: str | None, service_url: str | None) -> int:
    settings = Settings.from_env()
    issuer = MockIssuer.load(key_path, issuer=settings.jwt_issuer, audience=settings.jwt_audience)
    print(issuer.mint(tenant_id=tenant, service_url=service_url, expires_in=3600))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="team-agent", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="run the offline end-to-end demo")
    demo.add_argument("--verbose", action="store_true")
    api = sub.add_parser("serve-api", help="run the inbound API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    sub.add_parser("worker", help="run worker loops (interactive, background, scheduler)")
    issuer = sub.add_parser("dev-issuer", help="create a local development token issuer")
    issuer.add_argument("--out-dir", default=".team-agent-dev")
    token = sub.add_parser("dev-token", help="mint a development bearer token")
    token.add_argument("--key", default=".team-agent-dev/issuer-key.pem")
    token.add_argument("--tenant")
    token.add_argument("--service-url")
    args = parser.parse_args(argv)

    if args.command == "demo":
        return run_demo(verbose=args.verbose)
    if args.command == "serve-api":
        return serve_api(args.host, args.port)
    if args.command == "worker":
        return run_worker()
    if args.command == "dev-issuer":
        return dev_issuer(args.out_dir)
    if args.command == "dev-token":
        return dev_token(args.key, args.tenant, args.service_url)
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())
