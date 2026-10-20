from __future__ import annotations

import argparse
import json

from src.services.ops.auth_service import bootstrap_admin


def main() -> None:
    parser = argparse.ArgumentParser(description="AUTH-001 local administration helpers")
    subparsers = parser.add_subparsers(dest="command", required=True)

    admin_parser = subparsers.add_parser("bootstrap-admin", help="create the first ADMIN in an empty app_users table")
    admin_parser.add_argument("--username", required=True)
    admin_parser.add_argument("--password", required=True)
    admin_parser.add_argument("--email", default=None)
    admin_parser.add_argument("--display-name", default=None)

    args = parser.parse_args()
    if args.command == "bootstrap-admin":
        result = bootstrap_admin(
            username=args.username,
            password=args.password,
            email=args.email,
            display_name=args.display_name,
        )
        print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
