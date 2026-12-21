#!/usr/bin/env python3
"""Run SQL over the existing ATA Adminer HTTPS endpoint."""

import argparse
import base64
import getpass
import http.client
import http.cookiejar
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, HTTPCookieProcessor
from urllib.request import ProxyHandler, Request, build_opener


HOST = "pg-ata.humaneconomy.ru"
PUBLIC_IP = "176.119.19.165"
ROOT = f"https://{HOST}/adminer/"
SQL_URL = ROOT + "?" + urlencode(
    {"pgsql": "127.0.0.1", "username": "ata_external_read",
     "db": "ata_logs", "ns": "public", "sql": ""}
)
CHECK_SQL = "SELECT current_user AS username, current_database() AS database"
CONFIG = Path.home() / ".config" / "pg-ata" / "credentials.json"
SECRET_NAMES = {
    "web": ("PG_ATA_ADMINER_PASSWORD", "Adminer password (ata_adminer): "),
    "db": ("PG_ATA_POSTGRESQL_PASSWORD", "PostgreSQL password (ata_external_read): "),
}


class ClientError(Exception):
    pass


class SameOriginRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc != HOST or not target.path.startswith("/adminer/"):
            raise ClientError("Adminer redirected outside the expected HTTPS site.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        sock = socket.create_connection((PUBLIC_IP, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=HOST)
        except BaseException:
            sock.close()
            raise


class PinnedHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(PinnedHTTPSConnection, req, context=self._context)


class SQLPage(HTMLParser):
    """Extract Adminer's form, query result tables and status messages."""

    def __init__(self, body):
        super().__init__()
        self.token = None
        self.results = []
        self.errors = []
        self.messages = []
        self.sql_form = False
        self.saw_sql = False
        self.div_depth = 0
        self.explain_depth = None
        self.notice = None
        self.table = None
        self.row = []
        self.cell = None
        self.feed(body)
        self.close()

    def finish_cell(self):
        if self.cell is not None:
            text = "".join(self.cell)
            value = None if self.null_markup and text == "NULL" else text
            self.row.append(value)
            self.cell = None

    def finish_row(self):
        self.finish_cell()
        if self.row:
            if self.is_header:
                self.table["columns"] = self.row
            else:
                self.table["rows"].append(self.row)
            self.row = []

    def finish_notice(self):
        _, _, dest, pieces = self.notice
        dest.append("".join(pieces).strip())
        self.notice = None

    def handle_starttag(self, tag, attrs):
        if self.notice is not None and self.notice[0] == "p" and tag in ("p", "form", "div", "pre", "table", "fieldset"):
            self.finish_notice()
        a = dict(attrs)
        classes = a.get("class", "").split()
        if tag == "form":
            self.sql_form = a.get("id") == "form"
        elif tag == "input" and self.sql_form and a.get("name") == "token":
            self.token = a.get("value")
        elif tag == "pre" and a.get("id", "").startswith("sql-"):
            self.saw_sql = True
        elif tag in ("div", "p"):
            if tag == "div":
                self.div_depth += 1
                if "explain" in classes:
                    self.explain_depth = self.div_depth
            if self.notice is None and ("error" in classes or "message" in classes):
                dest = self.errors if "error" in classes else self.messages
                self.notice = (tag, self.div_depth, dest, [])
        elif tag == "table" and self.saw_sql and self.explain_depth is None and "odds" in classes:
            self.table = {"columns": [], "rows": []}
        elif self.table is not None:
            if tag == "tr":
                self.finish_row()
            elif tag in ("td", "th"):
                self.finish_cell()
                self.is_header = tag == "th"
                self.cell = []
                self.null_markup = False
            elif tag == "i" and self.cell is not None:
                self.null_markup = True
            elif tag == "br" and self.cell is not None:
                self.cell.append("\n")
        if tag == "br" and self.notice is not None:
            self.notice[3].append("\n")

    def handle_endtag(self, tag):
        if self.notice is not None and self.notice[:2] == (tag, self.div_depth):
            self.finish_notice()
        if tag == "form":
            self.sql_form = False
        elif tag == "div":
            if self.explain_depth == self.div_depth:
                self.explain_depth = None
            self.div_depth -= 1
        elif self.table is not None:
            if tag in ("td", "th"):
                self.finish_cell()
            elif tag in ("tr", "thead", "tbody"):
                self.finish_row()
            elif tag == "table":
                self.finish_row()
                self.results.append(self.table)
                self.table = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        if self.notice is not None:
            self.notice[3].append(data)


def make_browser(context, web_password, pinned=False):
    https = PinnedHTTPSHandler(context=context) if pinned else HTTPSHandler(context=context)
    proxy = ProxyHandler({}) if pinned else ProxyHandler()
    browser = build_opener(proxy, https, HTTPCookieProcessor(http.cookiejar.CookieJar()), SameOriginRedirect())
    auth = base64.b64encode(f"ata_adminer:{web_password}".encode()).decode("ascii")
    browser.addheaders = [("Authorization", "Basic " + auth)]
    return browser


def fetch(browser, url, data=None, timeout=15, stage="HTTPS GET"):
    body = urlencode(data).encode() if data is not None else None
    try:
        with browser.open(Request(url, data=body), timeout=timeout) as response:
            return response.read().decode("utf-8")
    except HTTPError as exc:
        server = exc.headers.get("Server", "unknown")
        via = "yes" if exc.headers.get("Via") else "no"
        raise ClientError(f"{stage}: HTTP {exc.code}; Server={server}; Via={via}") from None


def execute(secrets, query, rows, ca, pinned=False):
    context = ssl.create_default_context()
    if ca is not None:
        context.load_verify_locations(cafile=str(ca))
    browser = make_browser(context, secrets["web"], pinned)
    try:
        fetch(browser, ROOT)
    except URLError as exc:
        if pinned or not isinstance(exc.reason, socket.gaierror):
            raise
        browser = make_browser(context, secrets["web"], pinned=True)
        fetch(browser, ROOT)

    fetch(browser, ROOT, {"auth[password]": secrets["db"]}, stage="PostgreSQL login POST")
    form = SQLPage(fetch(browser, SQL_URL, stage="SQL form GET"))
    if not form.token:
        raise ClientError("Adminer SQL form unavailable. Check the PostgreSQL password.")

    page = SQLPage(fetch(browser, SQL_URL, {
        "query": query, "limit": str(rows), "error_stops": "1", "token": form.token,
    }, timeout=75, stage="SQL execution POST"))
    if page.errors:
        raise ClientError("\n".join(page.errors))
    if not page.saw_sql:
        raise ClientError("Adminer did not report an executed SQL statement.")
    return {"results": page.results, "messages": page.messages}


def read_secrets(setup, credentials=None):
    saved = {}
    path = credentials or CONFIG
    if credentials is not None or (not setup and path.is_file()):
        if credentials is None and os.name != "nt" and path.stat().st_mode & 0o077:
            raise ClientError(f"Restrict the password file first: chmod 600 {path}")
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict):
            raise ClientError("Credentials JSON must be an object with web and db fields.")
        saved = {"web": doc.get("web") or doc.get("Adminer"),
                 "db": doc.get("db") or doc.get("PostgreSQL")}
        for value in saved.values():
            if value is not None and not isinstance(value, str):
                raise ClientError("Credential fields must contain password strings.")
            if value and value.lower().startswith("01000000d08c9ddf"):
                raise ClientError("Windows DPAPI JSON detected. Run --setup with the actual Adminer and PostgreSQL passwords or supply them as protected environment variables.")
    result = {}
    for field, (variable, prompt) in SECRET_NAMES.items():
        value = os.environ.get(variable) or saved.get(field)
        if not value and setup and sys.stdin.isatty():
            value = getpass.getpass(prompt)
        if not value:
            raise ClientError(f"Set a protected {variable} variable or run --setup in a terminal.")
        result[field] = value
    return result


def save_secrets(secrets):
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG.parent, delete=False) as target:
        staged = Path(target.name)
        try:
            json.dump(secrets, target)
            target.close()
            staged.replace(CONFIG)
        finally:
            staged.unlink(missing_ok=True)


def diagnose(ca):
    context = ssl.create_default_context()
    if ca is not None:
        context.load_verify_locations(cafile=str(ca))
    for label, pinned in (("default", False), ("direct IP", True)):
        https = PinnedHTTPSHandler(context=context) if pinned else HTTPSHandler(context=context)
        browser = build_opener(ProxyHandler({}) if pinned else ProxyHandler(), https, SameOriginRedirect())
        for method in ("GET", "POST"):
            request = Request(ROOT, data=b"" if method == "POST" else None, method=method)
            try:
                with browser.open(request, timeout=8) as response:
                    print(f"{label} {method}: HTTP {response.status} (expected 401 without credentials)")
            except HTTPError as exc:
                challenge = exc.headers.get("WWW-Authenticate", "").split(maxsplit=1)
                print(f"{label} {method}: HTTP {exc.code}; Server={exc.headers.get('Server', 'unknown')}; auth={challenge[0] if challenge else 'none'}")
            except (URLError, OSError, ClientError) as exc:
                print(f"{label} {method}: {exc}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sql", nargs="?", help="SQL statement. Defaults to a connection check.")
    parser.add_argument("--setup", action="store_true", help="Check and save the two issued passwords.")
    parser.add_argument("--credentials", type=Path, help="Use a local JSON with web and db password fields.")
    parser.add_argument("--diagnose", action="store_true", help="Test HTTPS GET and POST without sending passwords.")
    parser.add_argument("--sql-file", type=Path, help="Read SQL from a file. Use - for stdin.")
    parser.add_argument("--max-rows", type=int, default=100, help="Adminer result row limit (default 100).")
    parser.add_argument("--ca", type=Path, default=Path(__file__).with_name("pg-ata-ca.pem"))
    parser.add_argument("--direct-ip", action="store_true", help="Connect to the public IP while verifying the HTTPS name.")
    args = parser.parse_args()
    if args.max_rows < 1 or (args.sql is not None and args.sql_file is not None):
        parser.error("use one SQL source and a positive --max-rows")
    if args.setup and (args.sql is not None or args.sql_file is not None):
        parser.error("--setup performs its own connection check")
    try:
        ca = args.ca if args.ca.is_file() else None
        if args.diagnose:
            diagnose(ca)
            return 0
        secrets = read_secrets(args.setup, args.credentials)
        query = args.sql or CHECK_SQL
        if args.sql_file is not None:
            query = sys.stdin.read() if args.sql_file == Path("-") else args.sql_file.read_text(encoding="utf-8")
        result = execute(secrets, query, args.max_rows, ca, args.direct_ip)
        if args.setup:
            tableau = result["results"]
            if len(tableau) != 1 or tableau[0]["rows"] != [["ata_external_read", "ata_logs"]]:
                raise ClientError("The connection check did not return the expected database and login.")
            save_secrets(secrets)
            print(f"Connection verified. Passwords saved in {CONFIG}", file=sys.stderr)
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except (ClientError, URLError, OSError, ValueError) as exc:
        print(f"ATA HTTPS: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())