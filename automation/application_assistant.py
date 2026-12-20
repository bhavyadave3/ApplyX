import ipaddress
import socket
import threading
import time
import uuid
from urllib.parse import urlsplit


_lock = threading.Lock()
_sessions = {}


def _is_public_https(url):
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return False
        hostname = parsed.hostname.rstrip(".").lower()
        if hostname == "localhost" or hostname.endswith(".localhost"):
            return False
        try:
            addresses = [ipaddress.ip_address(hostname)]
        except ValueError:
            addresses = [
                ipaddress.ip_address(result[4][0])
                for result in socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
            ]
        return bool(addresses) and all(address.is_global for address in addresses)
    except (ValueError, OSError):
        return False


def _field_value(element, profile):
    kind = (element.get_attribute("type") or "text").lower()
    if kind in {"hidden", "password", "file", "submit", "button", "checkbox", "radio"}:
        return None
    if not element.is_visible() or not element.is_enabled():
        return None
    attributes = [
        element.get_attribute("name") or "",
        element.get_attribute("id") or "",
        element.get_attribute("autocomplete") or "",
        element.get_attribute("aria-label") or "",
        element.get_attribute("placeholder") or "",
    ]
    labels = element.evaluate(
        "(element) => Array.from(element.labels || []).map(label => label.innerText).join(' ')"
    )
    label = " ".join(attributes + [labels]).lower().replace("-", " ").replace("_", " ")
    if kind == "email" or "email" in label or "e mail" in label:
        return profile.get("email")
    if any(term in label for term in ("full name", "your name", "applicant name")):
        return profile.get("full_name")
    if kind in {"text", "search"} and any(term in label for term in ("location", "city")):
        return profile.get("location")
    return None


def _browser_worker(token, url, profile, entry):
    browser = None
    deadline = time.monotonic() + 15 * 60
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=False)
            page = browser.new_page()

            def guard_request(route):
                if _is_public_https(route.request.url):
                    route.continue_()
                else:
                    route.abort()

            page.route("**/*", guard_request)
            page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            filled = 0
            for element in page.locator("input, textarea").all():
                value = _field_value(element, profile)
                if value:
                    element.fill(value, timeout=1_000)
                    filled += 1
            with _lock:
                entry["state"] = "ready"
                entry["filled"] = filled
            while not entry["stop"].wait(0.5) and time.monotonic() < deadline:
                if page.is_closed() or not browser.is_connected():
                    break
    except Exception as error:
        with _lock:
            entry["state"] = "error"
            entry["error"] = (
                "Could not open the application page (" + type(error).__name__ + "). "
                "Check Chromium and the network, or use the manual application link."
            )
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        with _lock:
            if entry["state"] == "starting":
                entry["state"] = "closed"
            elif entry["state"] == "ready":
                entry["state"] = "closed"


def start_assistance(user_id, job_id, url, profile):
    if not _is_public_https(url):
        raise ValueError("This application link is not a verified public HTTPS address.")
    token = uuid.uuid4().hex
    entry = {
        "owner_id": user_id,
        "job_id": job_id,
        "state": "starting",
        "filled": 0,
        "error": "",
        "stop": threading.Event(),
    }
    with _lock:
        _sessions[token] = entry
    thread = threading.Thread(
        target=_browser_worker,
        args=(token, url, profile, entry),
        daemon=True,
        name="applyx-browser-assist",
    )
    thread.start()
    return token


def assistance_state(token, user_id, job_id):
    with _lock:
        entry = _sessions.get(token)
        if not entry or entry["owner_id"] != user_id or entry["job_id"] != job_id:
            return None
        return {"state": entry["state"], "filled": entry["filled"], "error": entry["error"]}


def stop_assistance(token, user_id, job_id=None):
    with _lock:
        entry = _sessions.get(token)
        if (
            not entry
            or entry["owner_id"] != user_id
            or (job_id is not None and entry["job_id"] != job_id)
        ):
            return False
        entry["stop"].set()
        entry["state"] = "closed"
        _sessions.pop(token, None)
    return True
