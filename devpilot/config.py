"""Configuration from environment variables.

devpilot never stores secrets. Every key and token is read from the
environment at start-up and only sent to the service it belongs to.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    key_env: str | None
    default_model: str


# Every provider here speaks the OpenAI chat-completions protocol.
PROVIDERS: dict[str, Provider] = {
    "gemini": Provider(
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY",
        "gemini-2.5-flash",
    ),
    "openrouter": Provider("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "openrouter/auto"),
    "openai": Provider("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4.1-mini"),
    "github": Provider("github", "https://models.github.ai/inference", "GITHUB_TOKEN", "openai/gpt-4.1-mini"),
    "ollama": Provider("ollama", "http://localhost:11434/v1", None, "qwen2.5-coder:7b"),
}

# Picked in this order when DEVPILOT_PROVIDER is not set. GitHub Models is
# left out on purpose: GITHUB_TOKEN is often set for other reasons.
AUTO_ORDER = ["gemini", "openrouter", "openai"]

# Environment variables that hold secrets. They are kept out of commands the
# agent runs and masked in anything sent to the model.
SECRET_ENV_VARS = [
    "DEVPILOT_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "VERCEL_TOKEN",
    "SUPABASE_ACCESS_TOKEN",
    "GITHUB_TOKEN",
    "GH_TOKEN",
]


class ConfigError(Exception):
    pass


@dataclass
class Integrations:
    vercel_token: str | None = None
    vercel_team_id: str | None = None
    vercel_project: str | None = None
    supabase_token: str | None = None
    supabase_project_ref: str | None = None
    github_token: str | None = None

    @property
    def vercel(self) -> bool:
        return bool(self.vercel_token)

    @property
    def supabase(self) -> bool:
        return bool(self.supabase_token and self.supabase_project_ref)

    @property
    def github(self) -> bool:
        return bool(self.github_token)


@dataclass
class Config:
    provider: str
    base_url: str
    api_key: str | None
    model: str
    repo: Path
    max_steps: int = 25
    auto_approve: bool = False
    test_command: str | None = None
    integrations: Integrations = field(default_factory=Integrations)

    def secrets(self) -> list[str]:
        vals = [self.api_key, self.integrations.vercel_token, self.integrations.supabase_token,
                self.integrations.github_token]
        return [v for v in vals if v and len(v) >= 8]


def _env(env: dict[str, str], name: str) -> str | None:
    value = env.get(name, "").strip()
    return value or None


def load_config(
    *,
    repo: str | Path = ".",
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    max_steps: int | None = None,
    auto_approve: bool = False,
    env: dict[str, str] | None = None,
) -> Config:
    env = dict(os.environ) if env is None else env

    name = (provider or _env(env, "DEVPILOT_PROVIDER") or "").lower() or None
    explicit_url = base_url or _env(env, "DEVPILOT_BASE_URL")

    if name is None:
        if explicit_url:
            name = "custom"
        else:
            name = next((p for p in AUTO_ORDER if _env(env, PROVIDERS[p].key_env or "")), "ollama")

    if name == "custom":
        if not explicit_url:
            raise ConfigError("Set DEVPILOT_BASE_URL (or --base-url) to use a custom provider.")
        preset = Provider("custom", explicit_url, "DEVPILOT_API_KEY", "")
    elif name in PROVIDERS:
        preset = PROVIDERS[name]
    else:
        raise ConfigError(f"Unknown provider '{name}'. Choose one of: {', '.join([*PROVIDERS, 'custom'])}.")

    api_key = _env(env, "DEVPILOT_API_KEY") or (_env(env, preset.key_env) if preset.key_env else None)
    if preset.key_env and preset.name != "ollama" and not api_key:
        raise ConfigError(f"No API key for {preset.name}. Set {preset.key_env} or DEVPILOT_API_KEY.")

    chosen_model = model or _env(env, "DEVPILOT_MODEL") or preset.default_model
    if not chosen_model:
        raise ConfigError("Set DEVPILOT_MODEL (or --model) to choose a model.")

    repo_path = Path(repo).expanduser().resolve()
    if not repo_path.is_dir():
        raise ConfigError(f"Repository path does not exist: {repo_path}")

    steps = max_steps or int(_env(env, "DEVPILOT_MAX_STEPS") or 25)

    integrations = Integrations(
        vercel_token=_env(env, "VERCEL_TOKEN"),
        vercel_team_id=_env(env, "VERCEL_TEAM_ID"),
        vercel_project=_env(env, "VERCEL_PROJECT"),
        supabase_token=_env(env, "SUPABASE_ACCESS_TOKEN"),
        supabase_project_ref=_env(env, "SUPABASE_PROJECT_REF"),
        github_token=_env(env, "GITHUB_TOKEN") or _env(env, "GH_TOKEN"),
    )

    return Config(
        provider=preset.name,
        base_url=(explicit_url or preset.base_url).rstrip("/"),
        api_key=api_key,
        model=chosen_model,
        repo=repo_path,
        max_steps=max(1, steps),
        auto_approve=auto_approve,
        test_command=_env(env, "DEVPILOT_TEST_CMD"),
        integrations=integrations,
    )
