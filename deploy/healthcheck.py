"""Container health check for the API: exits 0 when ``GET /healthz`` on the local server answers 200.

The request carries the public host name because the trusted-host check (``ALMANAC_ALLOWED_HOSTS``) usually
does not list 127.0.0.1 in production. Proxy environment variables are ignored: the probe must reach this
container, not an egress proxy.
"""

import os
import sys
import urllib.request
from urllib.parse import urlsplit


def main() -> int:
    port = os.environ.get("ALMANAC_PORT", "8000")
    host = urlsplit(os.environ.get("ALMANAC_PUBLIC_URL", "http://localhost")).hostname or "localhost"
    request = urllib.request.Request(f"http://127.0.0.1:{port}/healthz", headers={"Host": host})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=4) as response:
            return 0 if response.status == 200 else 1
    except OSError as exc:
        print(f"healthcheck: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
