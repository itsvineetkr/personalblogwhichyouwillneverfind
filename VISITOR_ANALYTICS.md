# Visitor analytics deployment

Public GET requests to `/` and existing `/post/...` pages are stored in the MongoDB `visits` collection. Open **Dashboard → Visitors** (`/admin/visitors`) to inspect records, 50 per page. Admin authentication is required. Visits are page views, not unique people; bots can be included and user-agent detection is only an indication.

## Deploy

Deploy the changed source and rebuild the image:

```sh
docker compose up -d --build
```

The new Python dependencies are installed during the Docker build. MongoDB credentials need insert, update, find, and create-index access for the `visits` collection. Check container logs for analytics database/index errors. An analytics failure does not fail the public page; unsuccessful writes are logged and are not queued for retry.

## Configuration

Set in `.env` before rebuilding/restarting:

```dotenv
VISITOR_ANALYTICS_ENABLED=true
VISITOR_RETENTION_DAYS=0
```

For multiple app workers or replicas, set `VISITOR_SIGNING_SECRET` to the same securely generated random secret on each instance (at least 32 random bytes). Otherwise the single-worker deployment generates a process-local signing key and pending page tokens expire on restart. Do not reuse your admin password as this secret.

`0` (the default) retains visits indefinitely. On startup, the app removes its existing expiry index and clears expiry timestamps from previously stored visits. MongoDB credentials need drop-index and update access for this migration; check startup logs for failures. Records already deleted cannot be recovered. A positive value enables retention for that many days for new visits, using MongoDB’s asynchronous TTL deletion. Disabling collection does not hide or delete old records.

Authenticated admin visits, Do Not Track (`DNT: 1`), and Global Privacy Control (`Sec-GPC: 1`) are excluded. Browser-side opt-out signals also prevent the detail report. If only the JavaScript signal is available, the initial server record may already exist. No cookies, persistent visitor IDs, canvas fingerprints, or incognito detection are used. Each page response has a short-lived signed token, and only one detail report can update its existing record.

## Real client IP behind a reverse proxy

The application records `request.client.host`; it does not trust arbitrary incoming `X-Forwarded-For` or Cloudflare headers. If using Nginx, Caddy, Cloudflare, or a load balancer, configure Uvicorn's `FORWARDED_ALLOW_IPS` environment variable to the actual trusted proxy IP addresses/networks. The proxy must supply sanitized forwarded headers and prevent clients from bypassing the proxy. Do not set `*` on a publicly reachable app. With multiple proxies, configure the edge/origin proxy to resolve the actual visitor IP using only trusted upstreams.

Otherwise the recorded IP can be the proxy or Docker gateway. Test with a known external connection after deployment. Public HTML now sends `Cache-Control: private, no-store` so each visit receives its own token; configure CDN rules to honor this and exclude `/api/visit-details` and `/admin/*` from caching. A CDN that serves cached HTML without reaching the app cannot produce complete server-side visit records.

## Optional location, ISP, and VPN enrichment

No visitor IP is sent to an external lookup service. Supply locally stored MaxMind-compatible `.mmdb` databases and mount them read-only into the container. Add this volume alongside the existing uploads volume in `docker-compose.yml`:

```yaml
- ./geoip:/app/geoip:ro
```

Set paths for the databases you actually have in `.env`:

```dotenv
GEOIP_CITY_DB=/app/geoip/GeoLite2-City.mmdb
GEOIP_ASN_DB=/app/geoip/GeoLite2-ASN.mmdb
# Optional commercial datasets:
# GEOIP_ISP_DB=/app/geoip/GeoIP2-ISP.mmdb
# GEOIP_ANONYMOUS_DB=/app/geoip/GeoIP2-Anonymous-IP.mmdb
```

Obtain datasets from MaxMind under its licensing terms. Keep them current and restart the app after replacement. GeoLite City supplies approximate country, region, city, postal code, and accuracy radius when available. ASN gives a network organization, which is not necessarily the visitor's ISP. ISP and Anonymous IP datasets supply their respective additional fields. No dataset configured, unlisted IP, private IP, or failed lookup means unavailable—not a negative VPN finding. Location is not GPS and cannot establish a person's physical address.

## What is collected

Server: UTC visit time, URL path (no query string), client IP, referring website origin (no path/query/credentials), user agent, language header, parsed browser/version, OS/version, device type/manufacturer/model, and bot indication.

Browser, where exposed: languages, time zone, platform and client hints, screen/window dimensions in CSS pixels, pixel ratio, logical cores, approximate RAM in GB, WebGL GPU metadata, touchscreen support, system color preference, connection type/effective type, estimated downlink in Mbps/RTT in milliseconds, data saver, battery percent/charging.

Browser reports are untrusted and approximate. APIs can be absent, reduced, blocked, or spoofed; browser reports can also be lost when a page closes or a blocker prevents delivery. No permission-requesting geolocation, camera, microphone, or notification APIs are called. Incognito mode is not detected. Exact device model, ISP, postal code, and VPN status are not guaranteed.

The existing blog ZIP backup continues to contain posts and uploads only. Use your MongoDB backup process for analytics. Review your public privacy notice and applicable collection/retention requirements before deploying; an API without a permission prompt is not a legal consent exemption.

## Validation

With application requirements and `httpx` installed:

```sh
python -m unittest discover -s tests -v
node tests/test_analytics_client.cjs
```

Analytics tests use mocks and do not read or write live visitor records.
