"""One-time Merchant API developer registration for an authorized operator."""

import argparse
from getpass import getpass
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.database import get_supabase
from app.services import crypto, merchant_center


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", required=True, help="Canonical client slug")
    parser.add_argument("--merchant-id", required=True, help="Confirm the target Merchant Center account ID")
    parser.add_argument("--execute", action="store_true", required=True, help="Authorize the one-time registration")
    args = parser.parse_args()

    try:
        merchant_center._account_path(args.merchant_id)
        rows = (
            get_supabase().table("clients")
            .select("merchant_center_id,merchant_center_refresh_token")
            .eq("client_id", args.client).eq("is_active", True).limit(2).execute().data
        )
        if len(rows or []) != 1 or rows[0]["merchant_center_id"] != args.merchant_id:
            print("The client and Merchant account do not match.", file=sys.stderr)
            return 1
        refresh_token = crypto.decrypt_secret(rows[0].get("merchant_center_refresh_token"))
        if not refresh_token:
            print("Merchant OAuth credential unavailable.", file=sys.stderr)
            return 1

        # Read from the terminal so the address is not stored in shell history.
        email = getpass("Developer Google Account email (hidden): ").strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            print("Invalid developer email.", file=sys.stderr)
            return 1
        access_token = merchant_center._get_access_token(refresh_token)
        if not access_token:
            print("Google did not issue an access token.", file=sys.stderr)
            return 1
        merchant_center.register_developer(args.merchant_id, access_token, email)
    except merchant_center.MerchantRequestError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    except Exception as exc:
        print(f"Registration failed ({type(exc).__name__}).", file=sys.stderr)
        return 1

    print("Google accepted the Merchant developer registration.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
