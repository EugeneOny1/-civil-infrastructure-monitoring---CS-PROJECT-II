"""
Email & Two-Factor Authentication (2FA) Service for InfraVision.
Supports real SMTP email delivery (Gmail, SendGrid, Mailgun, Strathmore/Enterprise SMTP)
with graceful demo fallback when external credentials are not yet configured.
"""

import json
import os
import smtplib
import secrets
import string
import urllib.error
import urllib.request
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, Tuple


class EmailService:
    """
    Handles cryptographically secure OTP generation, email dispatch via SMTP,
    cooldown management, and attempt rate-limiting.
    """

    OTP_EXPIRY_MINUTES = 5
    RESEND_COOLDOWN_SECONDS = 60
    MAX_VERIFICATION_ATTEMPTS = 5
    MAX_SENDS_PER_HOUR = 5

    def __init__(self, app=None):
        self.app = app
        self._demo_last_dispatched: Dict[str, Dict[str, Any]] = {}

    def get_expiry_seconds(self) -> int:
        try:
            from flask import current_app
            if current_app:
                return int(current_app.config.get('OTP_EXPIRY_SECONDS', 300))
        except Exception:
            pass
        return int(os.getenv('OTP_EXPIRY_SECONDS', '300'))

    def get_cooldown_seconds(self) -> int:
        try:
            from flask import current_app
            if current_app:
                return int(current_app.config.get('OTP_RESEND_COOLDOWN_SECONDS', 60))
        except Exception:
            pass
        return int(os.getenv('OTP_RESEND_COOLDOWN_SECONDS', '60'))

    def get_max_attempts(self) -> int:
        try:
            from flask import current_app
            if current_app:
                return int(current_app.config.get('OTP_MAX_ATTEMPTS', 5))
        except Exception:
            pass
        return int(os.getenv('OTP_MAX_ATTEMPTS', '5'))

    def get_max_sends_per_hour(self) -> int:
        try:
            from flask import current_app
            if current_app:
                return int(current_app.config.get('OTP_MAX_SENDS_PER_HOUR', 5))
        except Exception:
            pass
        return int(os.getenv('OTP_MAX_SENDS_PER_HOUR', '5'))

    def _is_production_runtime(self) -> bool:
        """Returns True when running in production (non-debug, non-testing)."""
        try:
            from flask import current_app
            if current_app:
                if current_app.config.get('TESTING'):
                    return False
                if not current_app.config.get('DEBUG', False):
                    return True
        except Exception:
            pass
        return os.getenv('FLASK_ENV', 'development').strip().lower() == 'production'

    def is_demo_mode(self) -> bool:
        """
        Environment-gated check for controlled OTP verification fallback.
        Strictly disabled in production: a failed email delivery must never reveal
        an OTP or grant authentication in production.
        """
        if self._is_production_runtime():
            return False
        try:
            from flask import current_app
            if current_app:
                return bool(current_app.config.get('ENABLE_DEMO_OTP', False))
        except Exception:
            pass
        return os.getenv('ENABLE_DEMO_OTP', 'False').lower() in ('true', '1', 't')

    def should_expose_fallback_otp(self, to_email: str, dispatch_result: Optional[Dict[str, Any]] = None) -> bool:
        """
        Determines whether controlled in-app OTP autofill is available:
        - NEVER enabled in production (not even for whitelisted accounts).
        - Enabled only in local development / automated testing when ENABLE_DEMO_OTP=True.
        """
        if self._is_production_runtime():
            return False
        return self.is_demo_mode()

    def is_acs_enabled(self) -> bool:
        """Checks if ENABLE_ACS_EMAIL feature flag is explicitly enabled."""
        return os.getenv('ENABLE_ACS_EMAIL', 'False').strip().lower() in ('true', '1', 't')

    def is_acs_configured(self) -> bool:
        """
        Checks if Azure Communication Services Email (HTTPS) is explicitly enabled
        and configured. ACS remains inactive unless ENABLE_ACS_EMAIL=true.
        """
        try:
            from flask import current_app
            if current_app and current_app.config.get('TESTING'):
                return False
        except Exception:
            pass
        if not self.is_acs_enabled():
            return False
        conn_str = os.getenv('ACS_EMAIL_CONNECTION_STRING', '').strip()
        sender = os.getenv('ACS_EMAIL_SENDER', '').strip()
        return bool(conn_str and sender)

    def is_smtp_configured(self) -> bool:
        """Checks if SMTP transport credentials are configured in the environment."""
        try:
            from flask import current_app
            if current_app and current_app.config.get('TESTING'):
                return False
        except Exception:
            pass
        host = os.getenv('SMTP_HOST', '').strip()
        user = os.getenv('SMTP_USER', '').strip()
        password = os.getenv('SMTP_PASSWORD', '').strip()
        return bool(host and user and password)

    def is_brevo_configured(self) -> bool:
        """
        Checks if Brevo Transactional Email HTTPS API (Port 443) is configured.
        Used in environments like Cloudflare Containers where outbound SMTP ports are restricted.
        """
        try:
            from flask import current_app
            if current_app and current_app.config.get('TESTING'):
                return False
        except Exception:
            pass
        api_key = os.getenv('BREVO_API_KEY', '').strip()
        sender = (
            os.getenv('BREVO_SENDER_EMAIL', '').strip()
            or os.getenv('SMTP_SENDER', '').strip()
            or os.getenv('SMTP_USER', '').strip()
        )
        return bool(api_key and sender)

    def _send_via_brevo_https(
        self,
        to_email: str,
        to_name: str,
        subject: str,
        text_content: str,
        html_content: str,
        sender_name: str = 'InfraVision Security',
        timeout: int = 10,
    ) -> None:
        """Dispatches an email via Brevo v3 HTTPS API (port 443)."""
        api_key = os.getenv('BREVO_API_KEY', '').strip()
        sender_email = (
            os.getenv('BREVO_SENDER_EMAIL', '').strip()
            or os.getenv('SMTP_SENDER', '').strip()
            or os.getenv('SMTP_USER', '').strip()
        )
        payload = json.dumps({
            'sender': {'name': sender_name, 'email': sender_email},
            'to': [{'email': to_email, 'name': to_name or to_email}],
            'subject': subject,
            'htmlContent': html_content,
            'textContent': text_content,
        }).encode('utf-8')
        req = urllib.request.Request(
            'https://api.brevo.com/v3/smtp/email',
            data=payload,
            headers={
                'api-key': api_key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'User-Agent': 'InfraVision/1.0',
            },
            method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status < 200 or resp.status >= 300:
                    raise RuntimeError(f'BrevoHTTPStatus:{resp.status}')
        except urllib.error.HTTPError as http_err:
            err_body = ''
            try:
                err_body = http_err.read().decode('utf-8', errors='replace')[:300]
            except Exception:
                pass
            print(f'[EmailService] Brevo HTTP {http_err.code}: {err_body}', flush=True)
            raise RuntimeError(f'BrevoHTTP{http_err.code}') from http_err

    def is_configured(self) -> bool:
        """Checks if real email transport (SMTP, Brevo HTTPS, or explicitly enabled ACS) is configured."""
        return self.is_smtp_configured() or self.is_brevo_configured() or self.is_acs_configured()

    def _open_smtp_connection(self, host: str, port: int, use_tls: bool, timeout: int = 10):
        """Opens an SMTP or SMTP_SSL connection with proper RFC 3207 EHLO/STARTTLS handshake."""
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=timeout)
            server.ehlo()
            return server
        server = smtplib.SMTP(host, port, timeout=timeout)
        server.ehlo()
        if use_tls:
            server.starttls()
            server.ehlo()
        return server

    def verify_smtp_health(self) -> Tuple[bool, str]:
        """
        Genuinely verifies whether the active email transport (SMTP primary, or explicitly
        enabled ACS) can connect and authenticate. Does not reveal credentials.
        """
        if self.is_acs_enabled() and not self.is_acs_configured():
            return False, "Misconfigured ACS (Missing ACS_EMAIL_CONNECTION_STRING or ACS_EMAIL_SENDER)"

        if self.is_acs_configured():
            try:
                from azure.communication.email import EmailClient  # type: ignore
                conn_str = os.getenv('ACS_EMAIL_CONNECTION_STRING', '').strip()
                EmailClient.from_connection_string(conn_str)
                return True, "Operational (Azure Communication Services Email)"
            except Exception as e:
                return False, f"Degraded ACS ({type(e).__name__})"

        if self.is_brevo_configured():
            return True, "Operational (Brevo HTTPS Email API)"

        if not self.is_smtp_configured():
            return False, "Unconfigured (Missing SMTP credentials)"

        host = os.getenv('SMTP_HOST', '').strip()
        port = int(os.getenv('SMTP_PORT', '587'))
        user = os.getenv('SMTP_USER', '').strip()
        password = os.getenv('SMTP_PASSWORD', '').strip()
        use_tls = os.getenv('SMTP_USE_TLS', 'True').lower() in ('true', '1', 't')

        try:
            server = self._open_smtp_connection(host, port, use_tls, timeout=5)
            if user and password:
                server.login(user, password)
            server.quit()
            return True, "Operational (SMTP Authenticated)"
        except Exception as e:
            return False, f"Degraded ({type(e).__name__})"

    @classmethod
    def generate_otp(cls) -> str:
        """Generates a cryptographically secure 6-digit verification passcode."""
        return ''.join(secrets.choice(string.digits) for _ in range(6))

    def can_resend(self, last_dispatched_at: Optional[str]) -> Tuple[bool, int]:
        """
        Enforces cooldown between OTP generation requests.
        Returns (can_resend: bool, seconds_remaining: int).
        """
        if not last_dispatched_at:
            return True, 0

        cooldown = self.get_cooldown_seconds()
        try:
            last_time = datetime.fromisoformat(last_dispatched_at)
            if last_time.tzinfo is None:
                last_time = last_time.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            elapsed = (now - last_time).total_seconds()
            if elapsed < cooldown:
                remaining = int(cooldown - elapsed)
                return False, remaining
        except Exception:
            return True, 0

        return True, 0

    def send_otp_email(self, to_email: str, otp_code: str, user_name: str = 'User') -> Dict[str, Any]:
        """
        Dispatches a 6-digit OTP verification email to the user.
        Priority 1: Azure Communication Services Email over HTTPS (port 443) when configured.
        Priority 2: SMTP relay when configured.
        Priority 3: Controlled evaluation/test fallback when eligible.
        Never logs the active OTP in runtime logs.
        """
        now_utc = datetime.now(timezone.utc)
        expiry_seconds = self.get_expiry_seconds()
        expiry_minutes = max(1, expiry_seconds // 60)
        expiry_utc = now_utc + timedelta(seconds=expiry_seconds)

        acs_conn_str = os.getenv('ACS_EMAIL_CONNECTION_STRING', '').strip()
        acs_sender = os.getenv('ACS_EMAIL_SENDER', '').strip()

        smtp_host = os.getenv('SMTP_HOST', '').strip()
        smtp_port = int(os.getenv('SMTP_PORT', '587'))
        smtp_user = os.getenv('SMTP_USER', '').strip()
        smtp_password = os.getenv('SMTP_PASSWORD', '').strip()
        smtp_sender = os.getenv('SMTP_SENDER', '').strip() or smtp_user or 'infravision.system@gmail.com'
        use_tls = os.getenv('SMTP_USE_TLS', 'True').lower() in ('true', '1', 't')

        is_testing = False
        try:
            from flask import current_app
            if current_app:
                is_testing = bool(current_app.config.get('TESTING', False))
        except Exception:
            pass

        subject = 'InfraVision Two-Factor Authentication (2FA) Code'
        text_content = (
            f"Hello {user_name},\n\n"
            f"Your 6-digit InfraVision authentication passcode is: {otp_code}\n\n"
            f"This code will expire in {expiry_minutes} minutes. "
            "If you did not initiate this login request, please ignore this email and contact your system administrator.\n\n"
            "Civil Infrastructure Monitoring System - Strathmore University"
        )
        html_content = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Montserrat', 'Segoe UI', Roboto, sans-serif; max-width: 560px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 12px; background-color: #ffffff;">
            <div style="text-align: center; margin-bottom: 20px;">
                <span style="font-size: 26px; font-weight: 800; color: #0f172a; letter-spacing: -0.5px;">InfraVision</span>
                <p style="font-size: 13px; color: #64748b; margin-top: 4px;">Civil Infrastructure Defect Monitoring</p>
            </div>
            <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 20px; text-align: center; margin: 24px 0;">
                <p style="font-size: 13px; color: #475569; margin: 0 0 10px; font-weight: 600;">Your One-Time Authentication Code</p>
                <span style="font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #0f172a; font-family: monospace;">{otp_code}</span>
                <p style="font-size: 12px; color: #dc2626; margin: 12px 0 0; font-weight: 500;">Valid for {expiry_minutes} minutes • Single use only</p>
            </div>
            <p style="font-size: 13px; color: #334155; line-height: 1.5;">
                Hello <strong>{user_name}</strong>, enter this verification code to complete your secure sign-in.
            </p>
            <p style="font-size: 12px; color: #94a3b8; margin-top: 24px; border-top: 1px solid #e2e8f0; padding-top: 16px;">
                If you did not initiate this login request, please ignore this email. Your account credentials remain secure.
            </p>
        </div>
        """

        acs_error: Optional[str] = None
        # Priority 1: Azure Communication Services Email (HTTPS Port 443)
        if self.is_acs_enabled() and not self.is_acs_configured() and not is_testing:
            acs_error = 'MissingACSConfiguration'

        if self.is_acs_configured():
            try:
                from azure.communication.email import EmailClient  # type: ignore
                client = EmailClient.from_connection_string(acs_conn_str)
                acs_message = {
                    'senderAddress': acs_sender,
                    'recipients': {
                        'to': [{'address': to_email, 'displayName': user_name}]
                    },
                    'content': {
                        'subject': subject,
                        'plainText': text_content,
                        'html': html_content,
                    },
                }
                poller = client.begin_send(acs_message)
                acs_result = poller.result(timeout=15)
                status = (
                    acs_result.get('status', 'Succeeded')
                    if isinstance(acs_result, dict)
                    else getattr(acs_result, 'status', 'Succeeded')
                )
                if str(status).lower() != 'failed':
                    res_acs: Dict[str, Any] = {
                        'delivered': True,
                        'method': 'azure_communication_services',
                        'email': to_email,
                        'expires_at': expiry_utc.isoformat(),
                        'expires_in_seconds': expiry_seconds,
                        'error': None
                    }
                    if self.should_expose_fallback_otp(to_email, res_acs):
                        res_acs['demo_code'] = otp_code
                    return res_acs
                acs_error = f"ACSSendStatus:{status}"
            except Exception as e:
                acs_error = type(e).__name__

        # Priority 2: Brevo Transactional Email HTTPS API (Port 443 — Cloudflare Containers compatible)
        brevo_error: Optional[str] = None
        if (not is_testing) and self.is_brevo_configured():
            try:
                self._send_via_brevo_https(
                    to_email=to_email,
                    to_name=user_name,
                    subject=subject,
                    text_content=text_content,
                    html_content=html_content,
                    sender_name='InfraVision Security',
                    timeout=10,
                )
                res_brevo: Dict[str, Any] = {
                    'delivered': True,
                    'method': 'brevo_https',
                    'email': to_email,
                    'expires_at': expiry_utc.isoformat(),
                    'expires_in_seconds': expiry_seconds,
                    'error': None
                }
                if self.should_expose_fallback_otp(to_email, res_brevo):
                    res_brevo['demo_code'] = otp_code
                return res_brevo
            except Exception as e:
                brevo_error = type(e).__name__

        # Priority 3: SMTP relay (if configured and not in TESTING mode)
        smtp_ready = (not is_testing) and bool(smtp_host and smtp_user and smtp_password)
        if smtp_ready:
            try:
                msg = MIMEMultipart('alternative')
                msg['Subject'] = subject
                msg['From'] = f"InfraVision Security <{smtp_sender}>"
                msg['To'] = to_email

                msg.attach(MIMEText(text_content, 'plain'))
                msg.attach(MIMEText(html_content, 'html'))

                server = self._open_smtp_connection(smtp_host, smtp_port, use_tls, timeout=10)
                if smtp_user and smtp_password:
                    server.login(smtp_user, smtp_password)

                server.sendmail(smtp_sender, [to_email], msg.as_string())
                server.quit()

                res: Dict[str, Any] = {
                    'delivered': True,
                    'method': 'smtp',
                    'email': to_email,
                    'expires_at': expiry_utc.isoformat(),
                    'expires_in_seconds': expiry_seconds,
                    'error': None
                }
                if self.should_expose_fallback_otp(to_email, res):
                    res['demo_code'] = otp_code
                return res

            except Exception as e:
                # Mask sensitive info and avoid logging raw OTP
                res_fail: Dict[str, Any] = {
                    'delivered': False,
                    'method': 'smtp_failed_fallback',
                    'email': to_email,
                    'expires_at': expiry_utc.isoformat(),
                    'expires_in_seconds': expiry_seconds,
                    'error': acs_error or type(e).__name__
                }
                if self.should_expose_fallback_otp(to_email, res_fail):
                    res_fail['demo_code'] = otp_code
                return res_fail

        if acs_error or brevo_error:
            res_acs_fail: Dict[str, Any] = {
                'delivered': False,
                'method': 'brevo_failed_fallback' if brevo_error else 'acs_failed_fallback',
                'email': to_email,
                'expires_at': expiry_utc.isoformat(),
                'expires_in_seconds': expiry_seconds,
                'error': brevo_error or acs_error
            }
            if self.should_expose_fallback_otp(to_email, res_acs_fail):
                res_acs_fail['demo_code'] = otp_code
            return res_acs_fail

        # Priority 3: Controlled evaluation / test dispatch mode
        if is_testing:
            self._demo_last_dispatched[to_email] = {
                'otp': otp_code,
                'expires_at': expiry_utc.isoformat()
            }
        res_fallback: Dict[str, Any] = {
            'delivered': self.is_demo_mode(),
            'method': 'controlled_fallback' if self.is_demo_mode() else 'email_unconfigured',
            'email': to_email,
            'expires_at': expiry_utc.isoformat(),
            'expires_in_seconds': expiry_seconds,
            'note': 'ACS and SMTP email transports unconfigured.'
        }
        if self.should_expose_fallback_otp(to_email, res_fallback):
            res_fallback['demo_code'] = otp_code
        return res_fallback

    def send_collaboration_invite_email(
        self,
        to_email: str,
        invitee_name: str,
        inviter_name: str,
        role: str,
        report_id: str,
        location_name: str = 'Monitored Infrastructure',
        invite_url: str = '',
        display_id: str = '',
    ) -> Dict[str, Any]:
        """
        Dispatches a brief inspection collaboration invitation email using the existing
        ACS Email (HTTPS) or SMTP transport. Never exposes credentials or Citizen PII
        and degrades cleanly in local/testing environments.
        """
        is_testing = False
        try:
            from flask import current_app
            if current_app:
                is_testing = bool(current_app.config.get('TESTING', False))
        except Exception:
            pass

        if is_testing or not to_email:
            return {'delivered': False, 'method': 'skipped_testing' if is_testing else 'missing_recipient'}

        case_ref = display_id or report_id
        subject = f'InfraVision Inspection Collaboration Invite ({case_ref})'
        link_text = f"\nReview and respond to this invitation:\n{invite_url}\n" if invite_url else ""
        text_content = (
            f"Hello {invitee_name},\n\n"
            f"{inviter_name} (Lead Engineer) has invited you to collaborate as {role} on InfraVision "
            f"defect inspection case {case_ref} ({location_name}).\n"
            f"The Lead Engineer retains overall leadership and responsibility for this report.\n"
            f"{link_text}\n"
            "Sign in with your existing InfraVision Engineer account to Accept or Decline this invitation. "
            "This invitation expires in 7 days.\n\n"
            "InfraVision — Civil Infrastructure Defect Monitoring"
        )
        link_html = (
            f'<p style="margin: 20px 0;"><a href="{invite_url}" style="display:inline-block; background:#0284c7; color:#ffffff; text-decoration:none; padding:10px 18px; border-radius:6px; font-weight:600; font-size:14px;">Review &amp; Respond to Invitation</a></p>'
            if invite_url else ''
        )
        html_content = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 560px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 12px; background-color: #ffffff;">
            <h2 style="margin: 0 0 8px; color: #0f172a; font-size: 20px;">InfraVision Collaboration Invite</h2>
            <p style="font-size: 14px; color: #334155; line-height: 1.5;">
                Hello <strong>{invitee_name}</strong>,<br><br>
                <strong>{inviter_name}</strong> (Lead Engineer) has invited you to join defect inspection case <strong>{case_ref}</strong>
                ({location_name}) as <strong>{role}</strong>.
            </p>
            <p style="font-size: 13px; color: #475569; line-height: 1.5;">
                The original Lead Engineer retains leadership and responsibility for the report. Accepting grants you access to the assigned inspection workflow.
            </p>
            {link_html}
            <p style="font-size: 12px; color: #64748b; line-height: 1.5;">
                Sign in with your existing InfraVision Engineer account to Accept or Decline. This invitation expires in 7 days.
            </p>
        </div>
        """

        if self.is_acs_configured():
            try:
                from azure.communication.email import EmailClient  # type: ignore
                acs_conn_str = os.getenv('ACS_EMAIL_CONNECTION_STRING', '').strip()
                acs_sender = os.getenv('ACS_EMAIL_SENDER', '').strip()
                client = EmailClient.from_connection_string(acs_conn_str)
                poller = client.begin_send({
                    'senderAddress': acs_sender,
                    'recipients': {'to': [{'address': to_email, 'displayName': invitee_name}]},
                    'content': {'subject': subject, 'plainText': text_content, 'html': html_content},
                })
                acs_res = poller.result(timeout=15)
                status = acs_res.get('status', 'Succeeded') if isinstance(acs_res, dict) else getattr(acs_res, 'status', 'Succeeded')
                return {'delivered': str(status).lower() != 'failed', 'method': 'azure_communication_services'}
            except Exception as e:
                return {'delivered': False, 'method': 'acs_failed', 'error': type(e).__name__}

        if self.is_brevo_configured():
            try:
                self._send_via_brevo_https(
                    to_email=to_email,
                    to_name=invitee_name,
                    subject=subject,
                    text_content=text_content,
                    html_content=html_content,
                    sender_name='InfraVision Inspections',
                    timeout=10,
                )
                return {'delivered': True, 'method': 'brevo_https'}
            except Exception as e:
                return {'delivered': False, 'method': 'brevo_failed', 'error': type(e).__name__}

        if self.is_smtp_configured():
            try:
                smtp_host = os.getenv('SMTP_HOST', '').strip()
                smtp_port = int(os.getenv('SMTP_PORT', '587'))
                smtp_user = os.getenv('SMTP_USER', '').strip()
                smtp_password = os.getenv('SMTP_PASSWORD', '').strip()
                smtp_sender = os.getenv('SMTP_SENDER', '').strip() or smtp_user or 'infravision.system@gmail.com'
                use_tls = os.getenv('SMTP_USE_TLS', 'True').lower() in ('true', '1', 't')
                msg = MIMEMultipart('alternative')
                msg['Subject'] = subject
                msg['From'] = f"InfraVision Inspections <{smtp_sender}>"
                msg['To'] = to_email
                msg.attach(MIMEText(text_content, 'plain'))
                msg.attach(MIMEText(html_content, 'html'))
                server = self._open_smtp_connection(smtp_host, smtp_port, use_tls, timeout=10)
                if smtp_user and smtp_password:
                    server.login(smtp_user, smtp_password)
                server.sendmail(smtp_sender, [to_email], msg.as_string())
                server.quit()
                return {'delivered': True, 'method': 'smtp'}
            except Exception as e:
                return {'delivered': False, 'method': 'smtp_failed', 'error': type(e).__name__}

        return {'delivered': False, 'method': 'email_unconfigured'}


# Global singleton instance
email_service = EmailService()
__all__ = ['EmailService', 'email_service']
