"""Configuration from environment variables.

devpilot never stores secrets. Every key and token is read from the
environment at start-up and only sent to the service it belongs to.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Provider:
    """How to reach one model provider.

    ``api`` is the wire protocol: ``openai`` (chat completions, used by almost
    every provider) or ``anthropic`` (Anthropic's Messages API). ``auth`` is
    how the key is sent: ``bearer`` (``Authorization: Bearer``) or ``api-key``
    (an ``api-key`` header, used by Azure OpenAI). ``key_env`` names the
    environment variable that holds the key; ``None`` means no key is needed.
    """

    name: str
    base_url: str
    key_env: str | None
    default_model: str
    api: str = "openai"
    auth: str = "bearer"
    note: str = ""


def _p(name: str, url: str, key_env: str | None, model: str, note: str = "", **kw: str) -> Provider:
    return Provider(name, url, key_env, model, note=note, **kw)


# Built-in presets. Any other OpenAI-compatible endpoint works with
# --base-url (provider "custom"), and you can name your own in a providers
# file (see load_custom_providers).
PROVIDERS: dict[str, Provider] = {p.name: p for p in [
    _p("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "gemini-2.5-flash",
       "Google Gemini; has a free tier"),
    _p("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "openrouter/auto",
       "hundreds of models behind one key; some are free"),
    _p("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4.1-mini", "OpenAI"),
    _p("anthropic", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", "claude-opus-5-5",
       "Anthropic Claude, through the native Messages API", api="anthropic"),
    _p("github", "https://models.github.ai/inference", "GITHUB_TOKEN", "openai/gpt-4.1-mini",
       "GitHub Models; free with a GitHub account"),
    _p("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "llama-3.3-70b-versatile", "Groq"),
    _p("mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-large-latest", "Mistral AI"),
    _p("deepseek", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", "deepseek-chat", "DeepSeek"),
    _p("together", "https://api.together.xyz/v1", "TOGETHER_API_KEY", "meta-llama/Llama-3.3-70B-Instruct-Turbo",
       "Together AI"),
    _p("fireworks", "https://api.fireworks.ai/inference/v1", "FIREWORKS_API_KEY",
       "accounts/fireworks/models/llama-v3p3-70b-instruct", "Fireworks AI"),
    _p("xai", "https://api.x.ai/v1", "XAI_API_KEY", "grok-4", "xAI Grok"),
    _p("cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", "llama-3.3-70b", "Cerebras"),
    _p("huggingface", "https://router.huggingface.co/v1", "HF_TOKEN", "openai/gpt-oss-120b",
       "Hugging Face inference providers"),
    _p("azure", "", "AZURE_OPENAI_API_KEY", "",
       "Azure OpenAI; set AZURE_OPENAI_ENDPOINT, and your deployment name as the model", auth="api-key"),
    _p("ollama", "http://localhost:11434/v1", None, "qwen2.5-coder:7b", "local models with Ollama; no key"),
    _p("lmstudio", "http://localhost:1234/v1", None, "", "local models with LM Studio; no key"),
    _p("vllm", "http://localhost:8000/v1", None, "", "a local or self-hosted vLLM server"),
    _p("llamacpp", "http://localhost:8080/v1", None, "local", "a llama.cpp server; no key"),
]}

# Picked in this order when no provider is chosen. GitHub Models and Hugging
# Face are left out on purpose: GITHUB_TOKEN and HF_TOKEN are often set for
# other reasons. Azure needs an endpoint, so it is never picked automatically.
AUTO_ORDER = ["gemini", "openrouter", "openai", "anthropic", "groq", "mistral", "deepseek", "together",
              "fireworks", "xai", "cerebras"]

API_STYLES = ("openai", "anthropic")
AUTH_STYLES = ("bearer", "api-key")

INTEGRATION_SECRET_VARS = ["VERCEL_TOKEN", "SUPABASE_ACCESS_TOKEN", "GITHUB_TOKEN", "GH_TOKEN",
                           "NETLIFY_AUTH_TOKEN", "SENTRY_AUTH_TOKEN"]

# Environment variables that hold secrets. They are kept out of commands the
# agent runs and masked in anything sent to the model. Keys named in a
# providers file are added at run time (Config.secret_env_vars).
SECRET_ENV_VARS = list(dict.fromkeys(
    ["DEVPILOT_API_KEY", *(p.key_env for p in PROVIDERS.values() if p.key_env), *INTEGRATION_SECRET_VARS]))

_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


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
    netlify_token: str | None = None
    netlify_site_id: str | None = None
    sentry_token: str | None = None
    sentry_org: str | None = None
    sentry_project: str | None = None
    sentry_url: str = "https://sentry.io"

    @property
    def netlify(self) -> bool:
        return bool(self.netlify_token)

    @property
    def sentry(self) -> bool:
        return bool(self.sentry_token and self.sentry_org)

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
    api: str = "openai"
    auth: str = "bearer"
    key_env: str | None = None
    extra_secret_env: list[str] = field(default_factory=list)
    env_secrets: list[str] = field(default_factory=list)  # every key that is set, not only the ones in use

    def secrets(self) -> list[str]:
        """Values to mask, longest first so a key inside another one can't leave part of it behind."""
        i = self.integrations
        vals = [self.api_key, i.vercel_token, i.supabase_token, i.github_token, i.netlify_token, i.sentry_token]
        found = {v for v in [*vals, *self.env_secrets] if v and len(v) >= 8}
        return sorted(found, key=lambda v: (-len(v), v))

    @property
    def secret_env_vars(self) -> list[str]:
        """Every variable to keep out of child processes, including providers-file keys."""
        return list(dict.fromkeys([*SECRET_ENV_VARS, *self.extra_secret_env]))


def _env(env: dict[str, str], name: str) -> str | None:
    value = env.get(name, "").strip()
    return value or None


def providers_file(env: dict[str, str]) -> Path:
    """Your own providers live in a per-user file, never in the repository.

    A file inside a repository could point your key at someone else's server,
    so devpilot only reads DEVPILOT_PROVIDERS_FILE or the user config folder.
    """
    explicit = _env(env, "DEVPILOT_PROVIDERS_FILE")
    if explicit:
        return Path(explicit).expanduser()
    base = _env(env, "XDG_CONFIG_HOME") or str(Path(env.get("HOME") or Path.home()) / ".config")
    return Path(base).expanduser() / "devpilot" / "providers.json"


def load_custom_providers(env: dict[str, str]) -> dict[str, Provider]:
    """Read named providers from the providers file, if there is one.

    Format::

        {"providers": {"work": {"base_url": "https://llm.example.com/v1",
                                "key_env": "WORK_LLM_KEY", "model": "gpt-4.1",
                                "api": "openai", "auth": "bearer"}}}

    The file names the variable that holds a key; it never holds the key.
    """
    path = providers_file(env)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"Could not read the providers file {path}: {e}") from e
    entries = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        raise ConfigError(f'{path} must be a JSON object with a "providers" object inside it.')
    out: dict[str, Provider] = {}
    for name, item in entries.items():
        key = str(name).strip().lower()
        where = f"Provider '{name}' in {path}"
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", key) or key == "custom":
            raise ConfigError(f"{where}: use a short name of letters, digits, dots, dashes or underscores.")
        if key in PROVIDERS:
            raise ConfigError(f"{where}: '{key}' is a built-in provider; pick another name.")
        if not isinstance(item, dict):
            raise ConfigError(f"{where} must be a JSON object.")
        for secret_field in ("api_key", "key", "token", "apiKey", "secret", "password"):
            if secret_field in item:
                raise ConfigError(f"{where} holds a key ({secret_field}). Keep keys out of files: put the key in an "
                                  "environment variable and name that variable in \"key_env\".")
        unknown = set(item) - {"base_url", "key_env", "model", "api", "auth", "note"}
        if unknown:
            raise ConfigError(f"{where} has unknown fields: {', '.join(sorted(unknown))}.")
        base_url = str(item.get("base_url") or "").strip()
        if not base_url.startswith(("http://", "https://")):
            raise ConfigError(f"{where} needs a base_url that starts with http:// or https://.")
        key_env = item.get("key_env")
        if key_env is not None and (not isinstance(key_env, str) or not _ENV_NAME.match(key_env)):
            raise ConfigError(f"{where}: key_env must be an environment variable name, like WORK_LLM_KEY.")
        api = str(item.get("api") or "openai")
        auth = str(item.get("auth") or "bearer")
        if api not in API_STYLES:
            raise ConfigError(f"{where}: api must be one of {', '.join(API_STYLES)}.")
        if auth not in AUTH_STYLES:
            raise ConfigError(f"{where}: auth must be one of {', '.join(AUTH_STYLES)}.")
        out[key] = Provider(key, base_url.rstrip("/"), key_env, str(item.get("model") or ""), api=api, auth=auth,
                            note=str(item.get("note") or f"from {path.name}"))
    return out


def all_providers(env: dict[str, str] | None = None) -> dict[str, Provider]:
    env = dict(os.environ) if env is None else env
    return {**PROVIDERS, **load_custom_providers(env)}


def split_model(spec: str | None, providers: dict[str, Provider]) -> tuple[str | None, str | None]:
    """Split ``provider:model`` into its parts.

    ``groq:llama-3.3-70b-versatile`` names Groq; ``qwen2.5-coder:7b`` is an
    Ollama model name, because ``qwen2.5-coder`` is not a provider.
    """
    if not spec:
        return None, None
    head, sep, tail = spec.partition(":")
    if sep and head.strip().lower() in [*providers, "custom"] and tail.strip():
        return head.strip().lower(), tail.strip()
    return None, spec.strip()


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
    providers = all_providers(env)

    model_provider, model = split_model(model, providers)
    env_provider, env_model = split_model(_env(env, "DEVPILOT_MODEL"), providers)
    explicit = (provider or "").strip().lower() or None
    if explicit and model_provider and explicit != model_provider:
        raise ConfigError(f"--provider {explicit} and --model {model_provider}:{model} name different providers.")
    name = explicit or model_provider or (_env(env, "DEVPILOT_PROVIDER") or "").lower() or env_provider
    explicit_url = base_url or _env(env, "DEVPILOT_BASE_URL")

    if name is None:
        if explicit_url:
            name = "custom"
        else:
            name = next((p for p in AUTO_ORDER if _env(env, providers[p].key_env or "")), "ollama")

    if name == "custom":
        if not explicit_url:
            raise ConfigError("Set DEVPILOT_BASE_URL (or --base-url) to use a custom provider.")
        api = (_env(env, "DEVPILOT_API") or "openai").lower()
        auth = (_env(env, "DEVPILOT_AUTH") or "bearer").lower()
        if api not in API_STYLES:
            raise ConfigError(f"DEVPILOT_API must be one of {', '.join(API_STYLES)}.")
        if auth not in AUTH_STYLES:
            raise ConfigError(f"DEVPILOT_AUTH must be one of {', '.join(AUTH_STYLES)}.")
        preset = Provider("custom", explicit_url, "DEVPILOT_API_KEY", "", api=api, auth=auth)
    elif name in providers:
        preset = providers[name]
    else:
        raise ConfigError(f"Unknown provider '{name}'. Choose one of: {', '.join([*providers, 'custom'])}. "
                          "Run 'devpilot providers' to see them all.")

    url = explicit_url or preset.base_url
    if preset.name == "azure" and not explicit_url:
        endpoint = _env(env, "AZURE_OPENAI_ENDPOINT")
        if not endpoint:
            raise ConfigError("Set AZURE_OPENAI_ENDPOINT (e.g. https://my-resource.openai.azure.com) to use Azure.")
        url = endpoint.rstrip("/") + "/openai/v1"

    api_key = _env(env, "DEVPILOT_API_KEY") or (_env(env, preset.key_env) if preset.key_env else None)
    if preset.key_env and preset.name != "custom" and not api_key:
        raise ConfigError(f"No API key for {preset.name}. Set {preset.key_env} or DEVPILOT_API_KEY.")

    if preset.name == "azure":
        model = model or env_model or _env(env, "AZURE_OPENAI_DEPLOYMENT")
    chosen_model = model or env_model or preset.default_model
    if not chosen_model:
        raise ConfigError(f"Choose a model for {preset.name}: set DEVPILOT_MODEL or pass --model. "
                          "'devpilot models' lists what the endpoint offers.")

    repo_path = Path(repo).expanduser().resolve()
    if not repo_path.is_dir():
        raise ConfigError(f"Repository path does not exist: {repo_path}")

    try:
        steps = max_steps or int(_env(env, "DEVPILOT_MAX_STEPS") or 25)
    except ValueError:
        raise ConfigError("DEVPILOT_MAX_STEPS must be a whole number, such as 25.") from None

    integrations = Integrations(
        vercel_token=_env(env, "VERCEL_TOKEN"),
        vercel_team_id=_env(env, "VERCEL_TEAM_ID"),
        vercel_project=_env(env, "VERCEL_PROJECT"),
        supabase_token=_env(env, "SUPABASE_ACCESS_TOKEN"),
        supabase_project_ref=_env(env, "SUPABASE_PROJECT_REF"),
        github_token=_env(env, "GITHUB_TOKEN") or _env(env, "GH_TOKEN"),
        netlify_token=_env(env, "NETLIFY_AUTH_TOKEN"),
        netlify_site_id=_env(env, "NETLIFY_SITE_ID"),
        sentry_token=_env(env, "SENTRY_AUTH_TOKEN"),
        sentry_org=_env(env, "SENTRY_ORG"),
        sentry_project=_env(env, "SENTRY_PROJECT"),
        sentry_url=(_env(env, "SENTRY_URL") or "https://sentry.io").rstrip("/"),
    )

    extra = [p.key_env for p in providers.values() if p.key_env and p.key_env not in SECRET_ENV_VARS]
    return Config(
        provider=preset.name,
        base_url=url.rstrip("/"),
        api_key=api_key,
        model=chosen_model,
        repo=repo_path,
        max_steps=max(1, steps),
        auto_approve=auto_approve,
        test_command=_env(env, "DEVPILOT_TEST_CMD"),
        integrations=integrations,
        api=preset.api,
        auth=preset.auth,
        key_env=preset.key_env,
        extra_secret_env=extra,
        env_secrets=[v for v in (_env(env, name) for name in [*SECRET_ENV_VARS, *extra]) if v],
    )
