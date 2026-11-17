"""Read-only public-data context, not an active probe or full RIS ingest."""

import ipaddress
import json
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import urlopen


def prefix_overview(prefix):
    network = ipaddress.ip_network(prefix, strict=False)
    if not network.is_global:
        raise ValueError("Public prefix required")
    url = "https://stat.ripe.net/data/prefix-overview/data.json?" + urlencode({"resource": str(network)})
    with urlopen(url, timeout=15) as response:
        payload = json.loads(response.read(2_000_000))
    if payload.get("status") != "ok":
        raise ValueError("RIPE query unsuccessful")
    return {
        "source_url": url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "kind": "public_routing_context",
        "payload": payload,
        "limitations": "Snapshot context; not a route-change history or outage measurement.",
    }
