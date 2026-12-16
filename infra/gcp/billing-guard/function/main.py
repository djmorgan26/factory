"""Cloud Run function entry point: the budget topic triggers it with each spend update."""

import os

import functions_framework
import google.auth
import guard
from google.auth.transport.requests import AuthorizedSession

SCOPES = ["https://www.googleapis.com/auth/cloud-billing"]


def new_session() -> AuthorizedSession:
    credentials, _ = google.auth.default(scopes=SCOPES)
    return AuthorizedSession(credentials)


@functions_framework.cloud_event
def on_budget_alert(cloud_event) -> None:
    guard.handle(cloud_event.data, guard.Config.from_env(os.environ), new_session)
