from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # No hardcoded defaults for these three: a missing .env should fail
    # loudly at startup, not silently fall back to a well-known admin
    # password or someone else's Tailscale address on a public deployment.
    ollama_base_url: str
    admin_email: str
    admin_password: str

    grading_model: str = "qwen3.6:35b"
    # How much the model "thinks" before it answers, for models that
    # do: "none", "low", "medium", "high", or empty for the model's own
    # default. The model here spends about five times as long thinking
    # as answering, so this is the biggest lever on grading speed. Any
    # change must be re-run through evals/ before it is deployed.
    grading_reasoning_effort: str = ""
    question_bank_path: Path = Path(__file__).resolve().parent.parent / "data" / "question_bank.json"

    # Optional. Without this file the scenario mode is not offered.
    scenario_bank_path: Path = Path(__file__).resolve().parent.parent / "data" / "scenarios.json"

    db_path: Path = Path(__file__).resolve().parent.parent / "data" / "app.db"

    # The grading model handles one answer at a time; extra answers wait
    # in line up to this many deep, and anything beyond is turned away.
    grading_concurrency: int = 1
    grading_max_waiting: int = 12
    # How often the background monitor probes the grading backend. 0
    # turns the monitor off (the test suite does this).
    grader_probe_interval_seconds: int = 60

    # Optional bearer token for scraping /metrics from another host.
    # Unset, /metrics answers only to a scraper on the same machine.
    metrics_token: str = ""

    session_cookie_name: str = "dis_session"
    session_ttl_days: int = 30
    # True in production (HTTPS). Set to false in local dev's .env, since
    # a Secure cookie is never sent back over plain http://localhost.
    session_cookie_secure: bool = True

    # Outgoing email, used only for password-reset links. Leave the host
    # empty and no email is sent and no reset is offered.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    # Where links in emails point.
    site_url: str = "http://localhost:8010"

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8010/api/auth/google/callback"


settings = Settings()
