"""Platform Admin console procedures.

    python -m scripts.platform_admin create --email admin@example.com   # prompts for the password
    python -m scripts.platform_admin reset-password                     # forgotten password
    python -m scripts.platform_admin reset-mfa                          # emergency MFA reset

The password is read from the terminal (or QQ_ADMIN_PASSWORD for automation); it is never echoed or logged.
"""
import argparse
import asyncio
import getpass
import os
import sys

from qq.admin.bootstrap import BootstrapError, create_platform_admin, reset_platform_admin_mfa, reset_platform_admin_password
from qq.control.db import control_sessionmaker
from qq.errors import AppError


def _new_password() -> str:
    given = os.environ.get("QQ_ADMIN_PASSWORD")
    if given:
        return given
    password = getpass.getpass("New password (12 characters or more): ")
    if getpass.getpass("Type it again: ") != password:
        raise BootstrapError("The two passwords aren't the same.")
    return password


async def _main(args) -> int:
    async with control_sessionmaker()() as session:
        try:
            if args.command == "create":
                password = _new_password()
                await create_platform_admin(session, args.email, password, args.name)
                print("Platform Admin created. Sign in to set up two-step verification.")
            elif args.command == "reset-password":
                email = await reset_platform_admin_password(session, _new_password())
                print(f"Password changed. Sign in as {email}.")
            else:
                if not args.yes and input("Reset the Platform Admin's MFA and end all admin sessions? [y/N] ") != "y":
                    return 1
                await reset_platform_admin_mfa(session)
                print("MFA reset. The next sign-in will set it up again.")
        except (BootstrapError, AppError) as exc:
            print(f"Error: {getattr(exc, 'message', exc)}", file=sys.stderr)
            return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--email", required=True)
    create.add_argument("--name")
    sub.add_parser("reset-password")
    reset = sub.add_parser("reset-mfa")
    reset.add_argument("--yes", action="store_true")
    sys.exit(asyncio.run(_main(parser.parse_args())))


if __name__ == "__main__":
    main()
