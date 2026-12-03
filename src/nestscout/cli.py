"""NestScout command-line entry point."""

import argparse
import os
import sys

import openai
import psycopg

from .agents import OpenAIAgents
from .catalogue import CatalogueError, initialize_catalogue
from .conversation import run_conversation


class ConfigurationError(ValueError):
    """A required connection setting is missing or invalid."""


def _model_settings():
    provider = os.environ.get("NESTSCOUT_MODEL_PROVIDER", "").strip()
    model = os.environ.get("NESTSCOUT_MODEL", "").strip()
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not provider:
        raise ConfigurationError("Missing required setting: NESTSCOUT_MODEL_PROVIDER")
    if provider != "openai":
        raise ConfigurationError("Unsupported NESTSCOUT_MODEL_PROVIDER. Supported provider: openai.")
    if not model:
        raise ConfigurationError("Missing required setting: NESTSCOUT_MODEL")
    if not api_key:
        raise ConfigurationError("Missing required setting: OPENAI_API_KEY")
    return model, api_key


def check_model():
    try:
        model, api_key = _model_settings()
        with openai.OpenAI(api_key=api_key, timeout=15, max_retries=0) as client:
            client.models.retrieve(model)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except openai.AuthenticationError:
        print("Model authentication failed. Check OPENAI_API_KEY.", file=sys.stderr)
        return 1
    except openai.NotFoundError:
        print("Model unavailable. Check NESTSCOUT_MODEL and access permissions.", file=sys.stderr)
        return 1
    except openai.APIError:
        print("Could not access the model provider. Check the connection and provider settings.", file=sys.stderr)
        return 1
    print("Model provider and model are accessible.")
    return 0


def _database_settings():
    names = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER")
    settings = {name: os.environ.get(name, "").strip() for name in names}
    for name, value in settings.items():
        if not value:
            raise ConfigurationError(f"Missing required setting: {name}")
    try:
        port = int(settings["DB_PORT"])
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ConfigurationError("DB_PORT must be an integer between 1 and 65535") from None
    sslmode = os.environ.get("DB_SSLMODE", "").strip()
    if sslmode and sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        raise ConfigurationError("Invalid DB_SSLMODE")
    options = {
        "host": settings["DB_HOST"],
        "port": port,
        "dbname": settings["DB_NAME"],
        "user": settings["DB_USER"],
        "connect_timeout": 5,
    }
    password = os.environ.get("DB_PASSWORD")
    if password:
        options["password"] = password
    if sslmode:
        options["sslmode"] = sslmode
    return options


def _use_database(*, initialize, action=None):
    connected = False
    try:
        with psycopg.connect(**_database_settings(), autocommit=True) as connection:
            connected = True
            connection.execute("SELECT 1")
            if initialize:
                initialize_catalogue(connection, os.environ.get("NESTSCOUT_CSV_DIR") or "data/archive")
            print("PostgreSQL connection successful.")
            if action is not None:
                return action(connection)
    except (CatalogueError, ConfigurationError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except psycopg.Error:
        if connected:
            print("PostgreSQL catalogue operation failed. Check database permissions and schema state.", file=sys.stderr)
        else:
            print("Cannot connect to PostgreSQL. Check DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD and DB_SSLMODE.", file=sys.stderr)
        return 1
    return 0


def check_database(initialize=False):
    return _use_database(initialize=initialize)


def _start_conversation():
    try:
        model, api_key = _model_settings()
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    def start(connection):
        with openai.OpenAI(api_key=api_key, timeout=30, max_retries=0) as client:
            return run_conversation(connection, OpenAIAgents(client, model))

    return _use_database(initialize=True, action=start)


def main():
    parser = argparse.ArgumentParser(description="NestScout historical apartment catalogue")
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--check-db", action="store_true", help="Check the PostgreSQL connection")
    checks.add_argument("--check-model", action="store_true", help="Check external model access")
    checks.add_argument("--init-catalogue", action="store_true", help="Initialize or reuse the historical catalogue")
    args = parser.parse_args()

    if args.check_model:
        return check_model()
    if args.check_db or args.init_catalogue:
        return check_database(initialize=args.init_catalogue)
    return _start_conversation()
