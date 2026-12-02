"""NestScout command-line entry point."""

import argparse
import os
import sys

import openai
import psycopg


def check_model():
    provider = os.environ.get("NESTSCOUT_MODEL_PROVIDER", "").strip()
    model = os.environ.get("NESTSCOUT_MODEL", "").strip()
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not provider:
        print("Missing required setting: NESTSCOUT_MODEL_PROVIDER", file=sys.stderr)
        return 1
    if provider != "openai":
        print("Unsupported NESTSCOUT_MODEL_PROVIDER. Supported provider: openai.", file=sys.stderr)
        return 1
    if not model:
        print("Missing required setting: NESTSCOUT_MODEL", file=sys.stderr)
        return 1
    if not api_key:
        print("Missing required setting: OPENAI_API_KEY", file=sys.stderr)
        return 1
    try:
        with openai.OpenAI(api_key=api_key, timeout=15, max_retries=0) as client:
            client.models.retrieve(model)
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


def check_database():
    names = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
    settings = {name: os.environ.get(name, "").strip() for name in names}
    for name, value in settings.items():
        if not value:
            print(f"Missing required setting: {name}", file=sys.stderr)
            return 1
    try:
        port = int(settings["DB_PORT"])
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print("DB_PORT must be an integer between 1 and 65535", file=sys.stderr)
        return 1
    sslmode = os.environ.get("DB_SSLMODE", "").strip()
    if sslmode and sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        print("Invalid DB_SSLMODE", file=sys.stderr)
        return 1
    options = {
        "host": settings["DB_HOST"],
        "port": port,
        "dbname": settings["DB_NAME"],
        "user": settings["DB_USER"],
        "password": settings["DB_PASSWORD"],
        "connect_timeout": 5,
    }
    if sslmode:
        options["sslmode"] = sslmode
    try:
        with psycopg.connect(**options) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        print("Cannot connect to PostgreSQL. Check DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD and DB_SSLMODE.", file=sys.stderr)
        return 1
    print("PostgreSQL connection successful.")
    return 0


def main():
    parser = argparse.ArgumentParser(description="NestScout historical apartment catalogue")
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--check-db", action="store_true", help="Check the PostgreSQL connection")
    checks.add_argument("--check-model", action="store_true", help="Check external model access")
    args = parser.parse_args()

    if args.check_model:
        return check_model()
    result = check_database()
    if result or args.check_db:
        return result
    print("Catalogue initialization is not implemented yet. See development plan point 2.", file=sys.stderr)
    return 1
