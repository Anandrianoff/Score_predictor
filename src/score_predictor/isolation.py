"""Select one explicit profile and validate its resources before use."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[2]
MODES = ("dev", "test", "prod")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
DB_KEYS = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER")
ARTIFACT_KEYS = (
    "GLICKO_RF_MODEL_PATH", "RF_THRESHOLDS_MODEL_PATH",
    "FORM_MODEL_PATH", "FORM_MATCHES_HISTORY_CSV", "DEFAULT_DATASET_CSV",
)


class IsolationError(RuntimeError):
    """Diagnostic whose fields contain identifiers, never resource values."""

    def __init__(self, mode: str, operation: str, parameter: str, reason: str):
        super().__init__(f"mode={mode} operation={operation} parameter={parameter}: {reason}")


@dataclass(frozen=True)
class Profile:
    mode: str
    operation: str
    run_id: str | None
    values: dict = field(repr=False)
    rules: dict = field(repr=False)

    def fail(self, parameter: str, reason: str):
        raise IsolationError(self.mode, self.operation, parameter, reason)

    def require(self, key: str) -> str:
        value = self.values.get(key)
        if not isinstance(value, str) or not value.strip():
            self.fail(key, "required profile value is missing")
        # An inherited value is never substituted for a file value.
        if self.mode != "dev" and key in os.environ and os.environ[key] != value:
            self.fail(key, "process and profile values conflict")
        return value

    def expected(self, key: str) -> str:
        value = self.rules.get(key)
        if not isinstance(value, (str, int)) or not str(value).strip():
            self.fail(key, "resource is missing from policy")
        return str(value)

    def match(self, key: str) -> str:
        value = self.require(key)
        if value != self.expected(key):
            self.fail(key, "value does not match allowed resource")
        return value

    def artifact(self, key: str) -> Path:
        try:
            path = (ROOT / self.require(key)).resolve(strict=True)
            expected = Path(os.path.abspath(ROOT / self.expected(key)))
        except (OSError, RuntimeError, ValueError) as error:
            if isinstance(error, IsolationError):
                raise
            self.fail(key, "cannot resolve artifact")
        if path != expected or not path.is_file():
            self.fail(key, "path does not match allowed artifact")
        return path

    def output(self, value: str | Path | None) -> Path:
        key = "TRAIN_OUTPUT_DIR"
        try:
            allowed = (ROOT / self.expected(key)).resolve(strict=True)
            expected = ROOT / self.expected(key)
            path = ROOT / value if value is not None else allowed / "glicko_rf_v2.pkl"
            resolved = path.resolve()
        except (OSError, RuntimeError, ValueError) as error:
            if isinstance(error, IsolationError):
                raise
            self.fail(key, "cannot resolve output")
        if (
            allowed != Path(os.path.abspath(expected)) or not allowed.is_dir()
            or resolved.parent != allowed or not resolved.name.endswith(".pkl")
            or path.is_symlink() or resolved.exists()
        ):
            self.fail(key, "output must be a new model file in the approved TEST directory")
        protected = self.rules.get("PROTECTED_ARTIFACTS", [])
        if not isinstance(protected, list) or any(
            not isinstance(item, str) or (ROOT / item).resolve() == resolved
            for item in protected
        ):
            self.fail(key, "output conflicts with protected artifact policy")
        return resolved

    def check_database(self) -> None:
        for key in ("PGHOSTADDR", "PGOPTIONS", "PGSERVICE", "PGSERVICEFILE"):
            if os.environ.get(key):
                self.fail(key, "libpq overrides are not part of the selected profile")
        for key in DB_KEYS:
            self.match(key)
        self.require("DB_PASSWORD")
        self.expected("DB_CLUSTER")
        try:
            valid_port = 1 <= int(self.require("DB_PORT")) <= 65535
        except ValueError:
            valid_port = False
        if not valid_port:
            self.fail("DB_PORT", "expected a valid PostgreSQL port")
        host, name = self.require("DB_HOST"), self.require("DB_NAME")
        if self.mode == "dev" and (host not in LOOPBACK or name != "DbScore_test"):
            self.fail("DB_NAME", "DEV requires the local DbScore_test")
        if self.mode == "test":
            local = os.environ.get("SCORE_DEPLOYMENT") != "server"
            if (local and host not in LOOPBACK) or (
                self.run_id is None and name != "DbScore"
            ) or (self.run_id is not None and name.casefold() in {"dbscore", "dbscore_test", "postgres"}):
                self.fail("DB_NAME", "database is outside the TEST profile")

    def check_sstats(self) -> None:
        url = urlsplit(self.match("SSTATS_BASE_URL"))
        if url.scheme not in {"http", "https"} or not url.netloc or url.username or url.query or url.fragment:
            self.fail("SSTATS_BASE_URL", "expected an API base URL without credentials")
        if self.rules.get("SSTATS_AUTH") == "header":
            self.require("SSTATS_API_KEY")
        elif self.rules.get("SSTATS_AUTH") != "none":
            self.fail("SSTATS_AUTH", "credential source is missing from policy")


_profile: Profile | None = None


class _SelectMode(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        chosen = getattr(namespace, self.dest, None)
        if chosen is None:
            setattr(namespace, self.dest, values)
        elif chosen != values:
            namespace.env_conflict = True


def add_mode(parser: argparse.ArgumentParser, *, temporary: bool = False) -> None:
    parser.add_argument("--env", metavar="{dev,test,prod}", action=_SelectMode, help="Required environment")
    parser.add_argument("--test", action="store_true", help=argparse.SUPPRESS)
    if temporary:
        parser.add_argument("--run-id", help="Use the policy-approved temporary TEST database")


def cli_profile(args, operation: str, *, modes=MODES, temporary=False) -> Profile:
    if getattr(args, "test", False):
        raise IsolationError("unset", operation, "--test", "replaced by --env test")
    if getattr(args, "env_conflict", False):
        raise IsolationError("unset", operation, "--env", "conflicting environment selections")
    return select_profile(operation, args.env, modes=modes, run_id=getattr(args, "run_id", None), temporary=temporary)


def select_profile(operation, mode=None, *, service=False, modes=MODES, run_id=None, temporary=False):
    global _profile
    inherited = os.environ.get("SCORE_ENV")
    if service and mode is None:
        mode = inherited
    label = mode if mode in MODES else "unset"

    def fail(key, why):
        raise IsolationError(label, operation, key, why)

    if mode not in MODES or mode not in modes:
        fail("SCORE_ENV" if service else "--env", "missing or disallowed mode")
    if inherited is not None and inherited != mode:
        fail("SCORE_ENV", "process mode conflicts with the selected mode")
    server = os.environ.get("SCORE_DEPLOYMENT") == "server"
    if mode == "prod" and not server:
        fail("SCORE_DEPLOYMENT", "PROD requires the server deployment")
    if mode == "dev" and server:
        fail("SCORE_DEPLOYMENT", "DEV requires the local deployment")
    if service and run_id is None:
        run_id = os.environ.get("SCORE_RUN_ID")
    if (temporary and not run_id) or (run_id is not None and (
        mode != "test" or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", run_id)
    )):
        fail("run-id", "expected an approved temporary TEST run identifier")
    if _profile is not None:
        if (mode, operation, run_id) != (_profile.mode, _profile.operation, _profile.run_id):
            fail("SCORE_ENV", "a different profile is already active")
        return _profile

    policy_path = os.environ.get("SCORE_POLICY_FILE")
    if not policy_path:
        fail("SCORE_POLICY_FILE", "required path is missing")
    try:
        policy_file = Path(policy_path).resolve(strict=True)
        policy = json.loads(policy_file.read_text(encoding="utf-8"))
        if policy["mode"] != mode or not isinstance(policy["resources"], dict):
            fail("SCORE_POLICY_FILE", "policy is not for the selected mode")
        target = (
            f"prepare:{run_id}" if operation == "init" else
            f"run:{run_id}" if run_id else
            "train" if operation == "train" else "main"
        )
        overrides = policy.get("targets", {})
        rules = dict(policy["resources"])
        if target != "main":
            rules.update(overrides[target])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        fail("SCORE_POLICY_FILE", "cannot read policy or approved target")

    if mode == "dev":
        used = (*DB_KEYS, "DB_PASSWORD", *ARTIFACT_KEYS)
        values = {key: os.environ[f"SCORE_DEV_{key}"] for key in used if f"SCORE_DEV_{key}" in os.environ}
    else:
        chosen = os.environ.get("SCORE_CONFIG_FILE")
        if server and not chosen:
            fail("SCORE_CONFIG_FILE", "required server profile path is missing")
        try:
            source = Path(chosen).resolve(strict=True) if server else (ROOT / ".env.test").resolve(strict=True)
            if source == policy_file or (
                not server and (source != ROOT / ".env.test" or chosen is not None)
            ):
                fail("SCORE_CONFIG_FILE", "profile and policy must be independent")
            values = dict(dotenv_values(source, interpolate=False, encoding="utf-8"))
        except (OSError, ValueError):
            fail("SCORE_CONFIG_FILE", "cannot read the selected settings file")
    if "SCORE_ENV" in values and values["SCORE_ENV"] != mode:
        fail("SCORE_ENV", "settings file conflicts with the selected mode")
    _profile = Profile(mode, operation, run_id, values, rules)
    return _profile


def profile() -> Profile:
    if _profile is None:
        raise IsolationError("unset", "runtime", "SCORE_ENV", "no operation has selected a profile")
    return _profile


def guarded(entry):
    """Keep arbitrary client errors and tracebacks out of command diagnostics."""
    from functools import wraps

    @wraps(entry)
    def invoke(*args, **kwargs):
        try:
            return entry(*args, **kwargs)
        except (KeyboardInterrupt, IsolationError) as error:
            print(str(error) or "Operation interrupted", file=sys.stderr)
            return 1
        except Exception as error:
            mode = _profile.mode if _profile else "unset"
            operation = _profile.operation if _profile else entry.__module__
            print(
                f"mode={mode} operation={operation} parameter=runtime: "
                f"operation failed ({type(error).__name__})",
                file=sys.stderr,
            )
            return 1

    return invoke
