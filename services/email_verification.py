import hashlib
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urljoin, urlsplit

from disposable_email_domains import blocklist
from flask import current_app, url_for

from database import get_db


TOKEN_LIFETIME = timedelta(hours=1)
RESEND_COOLDOWN = timedelta(minutes=1)


def is_disposable_email(email):
    domain = email.rsplit("@", 1)[-1].rstrip(".").lower()
    labels = domain.split(".")
    return any(".".join(labels[index:]) in blocklist for index in range(len(labels)))


def is_email_verified(user_id):
    row = get_db().execute(
        "SELECT verified_at FROM email_verifications WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return bool(row and row["verified_at"])


def issue_verification_token(user_id, reset=False):
    db = get_db()
    row = db.execute(
        "SELECT verified_at, last_sent_at FROM email_verifications WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    now = datetime.now(timezone.utc)
    if row and row["verified_at"] and not reset:
        return None
    if row and row["last_sent_at"] and not reset:
        last_sent_at = datetime.fromisoformat(row["last_sent_at"])
        if now - last_sent_at < RESEND_COOLDOWN:
            return None

    token = secrets.token_urlsafe(32)
    db.execute(
        """INSERT INTO email_verifications
           (user_id, token_hash, expires_at, last_sent_at, verified_at)
           VALUES (?, ?, ?, ?, NULL)
           ON CONFLICT(user_id) DO UPDATE SET
             token_hash = excluded.token_hash,
             expires_at = excluded.expires_at,
             last_sent_at = excluded.last_sent_at,
             verified_at = NULL""",
        (
            user_id,
            hashlib.sha256(token.encode("utf-8")).hexdigest(),
            (now + TOKEN_LIFETIME).isoformat(),
            now.isoformat(),
        ),
    )
    db.commit()
    return token


def release_verification_cooldown(user_id, token):
    if not token:
        return
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    db = get_db()
    db.execute(
        """UPDATE email_verifications SET last_sent_at = ''
           WHERE user_id = ? AND token_hash = ? AND verified_at IS NULL""",
        (user_id, token_hash),
    )
    db.commit()


def email_delivery_configuration_error():
    if current_app.testing and current_app.config.get("MAIL_SUPPRESS_SEND"):
        return None
    base_url = current_app.config.get("PUBLIC_URL", "").strip()
    parsed = urlsplit(base_url)
    if (
        not parsed.netloc
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return "Set APPLYX_PUBLIC_URL to the canonical application URL."
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
        return "APPLYX_PUBLIC_URL must use HTTPS outside local development."
    smtp_host = current_app.config.get("SMTP_HOST", "").strip().lower()
    if not smtp_host:
        return "Set SMTP_HOST in the service environment."
    username = current_app.config.get("SMTP_USERNAME", "").strip()
    password = current_app.config.get("SMTP_PASSWORD", "")
    is_gmail = smtp_host in {"smtp.gmail.com", "smtp.googlemail.com"}
    if is_gmail and not username:
        return "Set SMTP_USERNAME to your Gmail address."
    if is_gmail and not password:
        return "Gmail requires a Google App Password in SMTP_PASSWORD."
    if not current_app.config.get("SMTP_FROM", "").strip():
        return "Set SMTP_FROM to a sender address verified with your mail provider."
    if not 1 <= current_app.config.get("SMTP_PORT", 587) <= 65535:
        return "Set SMTP_PORT to a valid mail server port."
    if current_app.config.get("SMTP_USE_TLS", True) and current_app.config.get("SMTP_USE_SSL", False):
        return "Choose SMTP STARTTLS or SMTP SSL, not both."
    if bool(username) != bool(password):
        return "Configure both SMTP_USERNAME and SMTP_PASSWORD, or neither."
    return None


def verification_url(token):
    base_url = current_app.config.get("PUBLIC_URL", "").strip()
    parsed = urlsplit(base_url)
    if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError("Set APPLYX_PUBLIC_URL to the canonical application URL.")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("APPLYX_PUBLIC_URL must use HTTPS outside local development.")
    path = url_for("auth.verify_email", token=token)
    return urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))


def send_verification_email(recipient, name, token):
    configuration_error = email_delivery_configuration_error()
    if configuration_error:
        raise RuntimeError(configuration_error)
    verify_url = verification_url(token)
    if current_app.testing and current_app.config.get("MAIL_SUPPRESS_SEND"):
        current_app.extensions.setdefault("email_outbox", []).append(
            {"to": recipient, "url": verify_url}
        )
        return

    host = current_app.config.get("SMTP_HOST", "").strip()
    sender = current_app.config.get("SMTP_FROM", "").strip()
    username = current_app.config.get("SMTP_USERNAME", "").strip()
    password = current_app.config.get("SMTP_PASSWORD", "")
    use_tls = current_app.config.get("SMTP_USE_TLS", True)
    use_ssl = current_app.config.get("SMTP_USE_SSL", False)

    message = EmailMessage()
    message["Subject"] = "Verify your ApplyX email address"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "Hello {name},\n\n"
        "Confirm your email address to activate your ApplyX account. "
        "This link expires in one hour:\n\n{url}\n\n"
        "If you did not request this, you can ignore this email.\n".format(
            name=name or "there",
            url=verify_url,
        )
    )

    if use_ssl:
        smtp_client = smtplib.SMTP_SSL(
            host,
            current_app.config.get("SMTP_PORT", 587),
            timeout=15,
            context=ssl.create_default_context(),
        )
    else:
        smtp_client = smtplib.SMTP(
            host, current_app.config.get("SMTP_PORT", 587), timeout=15
        )
    with smtp_client as client:
        if use_tls:
            client.starttls(context=ssl.create_default_context())
        if username:
            client.login(username, password)
        client.send_message(message)


def token_is_valid(token):
    if not token:
        return False
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    row = get_db().execute(
        """SELECT expires_at FROM email_verifications
           WHERE token_hash = ? AND verified_at IS NULL""",
        (token_hash,),
    ).fetchone()
    if not row:
        return False
    return datetime.fromisoformat(row["expires_at"]) > datetime.now(timezone.utc)


def confirm_verification_token(token):
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    db = get_db()
    row = db.execute(
        """SELECT user_id, expires_at FROM email_verifications
           WHERE token_hash = ? AND verified_at IS NULL""",
        (token_hash,),
    ).fetchone()
    now = datetime.now(timezone.utc)
    if not row or datetime.fromisoformat(row["expires_at"]) <= now:
        return None
    cursor = db.execute(
        """UPDATE email_verifications
           SET verified_at = ?, token_hash = ''
           WHERE user_id = ? AND token_hash = ? AND verified_at IS NULL
             AND expires_at > ?""",
        (now.isoformat(), row["user_id"], token_hash, now.isoformat()),
    )
    if cursor.rowcount != 1:
        db.rollback()
        return None
    db.commit()
    return row["user_id"]
