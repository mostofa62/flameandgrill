"""Generate a Gmail API refresh token locally, without registering a redirect URI.

Use this with a **Desktop app** OAuth client created in Google's Personal mode. Google allows
Desktop app clients to use http://localhost:<port>/ as the redirect URI without pre-registration,
so this avoids `redirect_uri_mismatch` in the OAuth 2.0 Playground.

Run on your own computer while signed in to Google as the sending mailbox
(grilledempire111@gmail.com):

    python scripts/get_gmail_refresh_token.py --client-id "..." --client-secret "..."

The script opens your browser for consent, catches the callback on localhost, exchanges the
authorization code, and prints GOOGLE_REFRESH_TOKEN to paste into Admin -> Email settings
(or the GOOGLE_REFRESH_TOKEN environment variable on Render).
"""

import argparse
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

SCOPE = "https://www.googleapis.com/auth/gmail.send"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-id", required=True, help="Google OAuth client ID")
    parser.add_argument("--client-secret", required=True, help="Google OAuth client secret")
    parser.add_argument("--port", type=int, default=8080, help="Local callback port (default: 8080)")
    args = parser.parse_args()
    redirect_uri = f"http://localhost:{args.port}/"

    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": args.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
        }
    )

    result = {}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            params = parse_qs(urlsplit(self.path).query)
            result["code"] = params.get("code", [None])[0]
            result["error"] = params.get("error", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"Authorization complete. Close this tab and return to the terminal.\n"
            )

        def log_message(self, *args):
            pass

    server = HTTPServer(("localhost", args.port), CallbackHandler)
    print("Open this URL in a browser signed in as the sending Gmail account:\n")
    print(auth_url)
    webbrowser.open(auth_url)
    server.handle_request()
    server.server_close()

    if result.get("error") or not result.get("code"):
        raise SystemExit(f"Authorization failed: {result.get('error') or 'no code returned'}")

    data = urlencode(
        {
            "client_id": args.client_id,
            "client_secret": args.client_secret,
            "code": result["code"],
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
    ).encode("utf-8")
    request = Request(TOKEN_URL, data=data, method="POST")
    with urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))

    refresh_token = payload.get("refresh_token")
    if not refresh_token:
        raise SystemExit(
            "Google did not return a refresh_token; re-authorize with access_type=offline."
        )

    print("\nGOOGLE_REFRESH_TOKEN=" + refresh_token)
    print("\nPaste that into Admin -> Email settings -> Google OAuth refresh token,")
    print("or set GOOGLE_REFRESH_TOKEN in Render.")


if __name__ == "__main__":
    main()
