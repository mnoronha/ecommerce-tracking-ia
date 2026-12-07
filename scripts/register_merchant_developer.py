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
    parser.add_argument("--client", required=True, help="Client slug used only to load the OAuth credential")
    parser.add_argument("--merchant-account-id", required=True, help="Agency's primary Merchant Center account ID")
    parser.add_argument("--execute", action="store_true", help="Register after verifying direct ADMIN access")
    parser.add_argument("--project-number", help="Expected Google Cloud project number for verification")
    args = parser.parse_args()
    if args.execute and not re.fullmatch(r"[0-9]+", args.project_number or ""):
        parser.error("--execute requires a numeric --project-number")

    try:
        account = merchant_center._account_path(args.merchant_account_id)
        rows = (
            get_supabase().table("clients")
            .select("merchant_center_refresh_token")
            .eq("client_id", args.client).eq("is_active", True).limit(2).execute().data
        )
        if len(rows or []) != 1:
            print("Could not identify an active client for OAuth.", file=sys.stderr)
            return 1
        refresh_token = crypto.decrypt_secret(rows[0].get("merchant_center_refresh_token"))
        if not refresh_token:
            print("Merchant OAuth credential unavailable.", file=sys.stderr)
            return 1

        access_token = merchant_center._get_access_token(refresh_token)
        if not access_token:
            print("Google did not issue an access token.", file=sys.stderr)
            return 1
        identity = merchant_center._request(
            "GET", f"accounts/v1/{account}/users/me", access_token, "verify direct ADMIN",
        )
        if ("ADMIN" not in identity.get("accessRights", [])
                or identity.get("state") != "VERIFIED"
                or not identity.get("name", "").startswith(f"{account}/users/")):
            print("Direct ADMIN access was not verified.", file=sys.stderr)
            return 1
        print("Verified direct ADMIN access.")
        if not args.execute:
            return 0

        email = getpass("Developer Google Account email (hidden): ").strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            print("Invalid developer email.", file=sys.stderr)
            return 1
        merchant_center.register_developer(args.merchant_account_id, access_token, email)
        print("Google accepted the registration request.")
        registration = merchant_center._request(
            "GET", f"accounts/v1/{account}/developerRegistration", access_token, "verify registration",
        )
        if args.project_number not in {str(number) for number in registration.get("gcpIds", [])}:
            print("Project number not verified. Check the registration before retrying.", file=sys.stderr)
            return 1
    except merchant_center.MerchantRequestError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    except Exception as exc:
        print(f"Registration failed ({type(exc).__name__}).", file=sys.stderr)
        return 1

    print("Expected project number verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
