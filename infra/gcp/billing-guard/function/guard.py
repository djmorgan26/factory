"""Decide what to do with a budget alert, and unlink billing when it passes the limit.

Kept free of Google libraries so the decision and the API calls are tested with a fake session.
"""

from __future__ import annotations

import base64
import binascii
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

UNDER_LIMIT = "under-limit"
SIMULATED = "simulated"
ALREADY_DISABLED = "already-disabled"
UNLINKED = "unlinked"
INVALID = "invalid"

REQUEST_TIMEOUT_SECONDS = 30


class Response(Protocol):
    def raise_for_status(self) -> Any: ...
    def json(self) -> Any: ...


class Session(Protocol):
    def get(self, url: str, **kwargs: Any) -> Response: ...
    def put(self, url: str, **kwargs: Any) -> Response: ...


@dataclass(frozen=True)
class Config:
    project_id: str
    cost_limit: float
    billing_api: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        return cls(
            project_id=env["PROJECT_ID"],
            cost_limit=float(env["COST_LIMIT"]),
            billing_api=env["BILLING_API"].rstrip("/"),
        )

    @property
    def billing_info_url(self) -> str:
        return f"{self.billing_api}/projects/{self.project_id}/billingInfo"


@dataclass(frozen=True)
class Alert:
    cost: float
    budget: float
    currency: str
    simulate: bool


def log(severity: str, message: str, **fields: Any) -> None:
    """One JSON object per line; Cloud Logging reads severity and message from it."""
    print(json.dumps({"severity": severity, "message": message, **fields}), file=sys.stdout)
    sys.stdout.flush()


def parse(data: Mapping[str, Any]) -> Alert:
    """Read a Pub/Sub CloudEvent payload from a budget notification."""
    message = data["message"]
    payload = json.loads(base64.b64decode(message["data"], validate=True))
    attributes = message.get("attributes") or {}
    return Alert(
        cost=float(payload["costAmount"]),
        budget=float(payload.get("budgetAmount", 0)),
        currency=str(payload.get("currencyCode", "")),
        simulate=str(attributes.get("simulate", "")).lower() == "true",
    )


def over_limit(alert: Alert, config: Config) -> bool:
    return alert.cost > config.cost_limit


def billing_enabled(session: Session, config: Config) -> bool:
    response = session.get(config.billing_info_url, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    return bool(response.json().get("billingEnabled"))


def unlink_billing(session: Session, config: Config) -> None:
    response = session.put(
        config.billing_info_url,
        json={"billingAccountName": ""},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()


def handle(data: Mapping[str, Any], config: Config, new_session: Callable[[], Session]) -> str:
    """Return the decision taken. A session is only created when the cost is over the limit."""
    try:
        alert = parse(data)
    except (KeyError, TypeError, ValueError, binascii.Error) as error:
        log("ERROR", "Ignoring a message that is not a budget notification", error=repr(error))
        return INVALID

    context = {
        "project": config.project_id,
        "cost": alert.cost,
        "budget": alert.budget,
        "currency": alert.currency,
        "limit": config.cost_limit,
        "simulate": alert.simulate,
    }
    if not over_limit(alert, config):
        log("INFO", "Cost is within the limit", decision=UNDER_LIMIT, **context)
        return UNDER_LIMIT

    session = new_session()
    # Reading billing info is safe in a simulation and proves the identity can reach the API.
    if not billing_enabled(session, config):
        log(
            "INFO",
            "Cost is over the limit but billing is already off",
            decision=ALREADY_DISABLED,
            **context,
        )
        return ALREADY_DISABLED

    if alert.simulate:
        log("WARNING", "Simulation: would unlink billing", decision=SIMULATED, **context)
        return SIMULATED

    log("WARNING", "Cost is over the limit; unlinking billing", **context)
    unlink_billing(session, config)
    log("CRITICAL", "Billing unlinked from the project", decision=UNLINKED, **context)
    return UNLINKED
