"""First-party page-view analytics; no cookies or cross-site visitor identifiers."""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import urlsplit

import geoip2.database
import geoip2.errors
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from user_agents import parse
from pymongo.errors import OperationFailure

import database

log = logging.getLogger(__name__)
ENABLED = os.getenv('VISITOR_ANALYTICS_ENABLED', 'true').lower() == 'true'
RETENTION_DAYS = max(0, int(os.getenv('VISITOR_RETENTION_DAYS', '0')))
COLLECTION = database.db['visits']
TEXT_FIELDS = {'language', 'languages', 'timezone', 'platform', 'device_model', 'platform_version',
               'architecture', 'browser_full_version', 'gpu_vendor', 'gpu_renderer', 'network_type', 'network_effective_type'}
NUMBER_FIELDS = {'screen_width', 'screen_height', 'viewport_width', 'viewport_height', 'pixel_ratio',
                 'cpu_cores', 'ram_gb', 'touch_points', 'network_downlink_mbps', 'network_rtt_ms', 'battery_percent'}
BOOL_FIELDS = {'touch_support', 'prefers_dark', 'save_data', 'battery_charging'}


def clean_details(data):
    if not isinstance(data, dict) or set(data) - (TEXT_FIELDS | NUMBER_FIELDS | BOOL_FIELDS):
        raise ValueError('Unknown analytics fields.')
    cleaned = {}
    for key, value in data.items():
        if value is None:
            cleaned[key] = None
        elif key in TEXT_FIELDS and isinstance(value, str) and len(value) <= 512:
            cleaned[key] = value
        elif key in BOOL_FIELDS and isinstance(value, bool):
            cleaned[key] = value
        elif key in NUMBER_FIELDS and type(value) in (int, float) and 0 <= value <= 100000:
            cleaned[key] = value
        else:
            raise ValueError('Invalid analytics value.')
    return cleaned


def referral_origin(value):
    """Keep the referring website, never query strings, credentials, or fragments."""
    try:
        url = urlsplit(value[:4096])
        if url.scheme in ('http', 'https') and url.hostname:
            return f'{url.scheme}://{url.hostname}'
    except ValueError:
        pass
    return None


@lru_cache(maxsize=4)
def geo_reader(path):
    return geoip2.database.Reader(path)


def ip_details(address):
    result = {}
    try:
        if not ipaddress.ip_address(address).is_global:
            return result
    except ValueError:
        return result
    for kind in ('CITY', 'ISP', 'ASN', 'ANONYMOUS'):
        path = os.getenv(f'GEOIP_{kind}_DB')
        if not path:
            continue
        try:
            reader = geo_reader(path)
            if kind == 'CITY':
                info = reader.city(address)
                result.update(country=info.country.name, country_code=info.country.iso_code,
                              region=info.subdivisions.most_specific.name, city=info.city.name,
                              postal_code=info.postal.code, location_accuracy_km=info.location.accuracy_radius)
            elif kind == 'ISP':
                info = reader.isp(address)
                result.update(isp=info.isp, organization=info.organization)
            elif kind == 'ASN':
                info = reader.asn(address)
                result.update(asn=info.autonomous_system_number, network_organization=info.autonomous_system_organization)
            else:
                info = reader.anonymous_ip(address)
                result.update(is_vpn=info.is_anonymous_vpn, is_proxy=info.is_public_proxy,
                              is_tor=info.is_tor_exit_node, is_hosting_provider=info.is_hosting_provider)
        except geoip2.errors.AddressNotFoundError:
            pass
        except Exception:
            log.warning('GeoIP %s database lookup unavailable', kind)
    return result


def sign_visit(visit_id, secret):
    payload = f'{visit_id}.{int(time.time())}'
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f'{payload}.{signature}'


def verify_visit(token, secret):
    try:
        visit_id, timestamp, signature = token.split('.')
        if len(visit_id) != 32 or uuid.UUID(hex=visit_id).hex != visit_id:
            return None
        if not 0 <= time.time() - int(timestamp) <= 3600:
            return None
        expected = hmac.new(secret.encode(), f'{visit_id}.{timestamp}'.encode(), hashlib.sha256).hexdigest()
        return visit_id if hmac.compare_digest(signature, expected) else None
    except (ValueError, AttributeError):
        return None


def register_analytics(app, templates, is_authenticated):
    secret = os.getenv("VISITOR_SIGNING_SECRET") or secrets.token_hex(32)
    @app.on_event('startup')
    async def prepare_analytics():
        if RETENTION_DAYS == 0:
            # Disable deletion before clearing expiry dates on existing visits.
            try:
                try:
                    await asyncio.wait_for(COLLECTION.drop_index('expires_at_1'), timeout=10)
                except OperationFailure as exc:
                    if exc.code not in (26, 27):  # Collection/index does not exist yet.
                        raise
                await asyncio.wait_for(COLLECTION.update_many(
                    {'expires_at': {'$exists': True}}, {'$unset': {'expires_at': ''}}
                ), timeout=30)
            except Exception:
                log.exception('Could not disable visitor expiry; check MongoDB permissions and restart')
        if not ENABLED:
            return
        try:
            await asyncio.wait_for(COLLECTION.create_index([('visited_at', -1), ('_id', -1)]), timeout=3)
            if RETENTION_DAYS:
                await asyncio.wait_for(COLLECTION.create_index('expires_at', expireAfterSeconds=0), timeout=3)
        except Exception:
            log.warning('Visitor analytics indexes could not be prepared')

    @app.middleware('http')
    async def record_visit(request, call_next):
        public_page = request.url.path == '/' or request.url.path.startswith('/post/')
        track = (ENABLED and request.method == 'GET' and public_page and not is_authenticated(request)
                 and request.headers.get('dnt') != '1' and request.headers.get('sec-gpc') != '1')
        request.state.visit_token = sign_visit(uuid.uuid4().hex, secret) if track else None
        response = await call_next(request)
        if public_page and 'text/html' in response.headers.get('content-type', ''):
            response.headers['Cache-Control'] = 'private, no-store'
        if track and response.status_code == 200 and 'text/html' in response.headers.get('content-type', ''):
            # Per-response tokens must never be reused by browser or shared page caches.
            response.headers['Cache-Control'] = 'private, no-store'
            agent = parse(request.headers.get('user-agent', '')[:2048])
            address = request.client.host if request.client else None
            now = datetime.now(timezone.utc)
            visit = {
                '_id': request.state.visit_token.split('.')[0], 'visited_at': now,
                'path': request.url.path[:2048], 'ip_address': address,
                'referrer': referral_origin(request.headers.get('referer', '')),
                'user_agent': request.headers.get('user-agent', '')[:2048],
                'preferred_language': request.headers.get('accept-language', '')[:512],
                'browser': agent.browser.family, 'browser_version': agent.browser.version_string,
                'operating_system': agent.os.family, 'os_version': agent.os.version_string,
                'device_type': 'bot' if agent.is_bot else 'tablet' if agent.is_tablet else 'mobile' if agent.is_mobile else 'desktop' if agent.is_pc else 'unknown',
                'device_manufacturer': agent.device.brand, 'device_model': agent.device.model,
                'is_bot': agent.is_bot, 'details': {},
            }
            if RETENTION_DAYS:
                visit['expires_at'] = now + timedelta(days=RETENTION_DAYS)
            try:
                visit['ip_details'] = await asyncio.wait_for(asyncio.to_thread(ip_details, address or ''), timeout=.5)
            except Exception:
                visit['ip_details'] = {}
                log.warning('Visitor IP enrichment unavailable')
            try:
                await asyncio.wait_for(COLLECTION.insert_one(visit), timeout=1)
            except Exception:
                log.warning('A visitor analytics record could not be saved')
        return response

    @app.post('/api/visit-details')
    async def visit_details(request: Request):
        if not ENABLED or request.headers.get('dnt') == '1' or request.headers.get('sec-gpc') == '1':
            return JSONResponse({}, status_code=202)
        visit_id = verify_visit(request.headers.get('x-visit-token', ''), secret)
        if not visit_id:
            raise HTTPException(403, 'Invalid or expired visit token.')
        if request.headers.get('sec-fetch-site') == 'cross-site':
            raise HTTPException(403, 'Cross-site analytics requests are not accepted.')
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 8192:
                raise HTTPException(413, 'Analytics payload too large.')
        try:
            details = clean_details(json.loads(body))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, 'Invalid analytics details.')
        try:
            await asyncio.wait_for(COLLECTION.update_one(
                {'_id': visit_id, 'details_received_at': {'$exists': False}},
                {'$set': {'details': details, 'details_received_at': datetime.now(timezone.utc)}}
            ), timeout=2)
        except Exception:
            log.warning('Visitor browser details could not be saved')
            return JSONResponse({'saved': False}, status_code=503)
        return JSONResponse({}, status_code=202)

    @app.get('/admin/visitors')
    async def visitors(request: Request, page: int = 1):
        if not is_authenticated(request):
            return RedirectResponse('/admin', status_code=303)
        page = max(1, min(page, 10000))
        error = None
        try:
            rows = await asyncio.wait_for(COLLECTION.find().sort([('visited_at', -1), ('_id', -1)]).skip((page-1)*50).limit(51).to_list(length=51), timeout=4)
        except Exception:
            rows, error = [], 'Visitor data is temporarily unavailable. Please try again.'
        return templates.TemplateResponse(request=request, name='visitors.html', context={
            'request': request, 'visits': rows[:50], 'has_next': len(rows) > 50, 'page': page,
            'error': error, 'enabled': ENABLED, 'retention': RETENTION_DAYS,
        }, headers={'Cache-Control': 'private, no-store'})
