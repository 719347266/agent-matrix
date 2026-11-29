"""Real Apple identity verification on a loopback development deployment, with no fake providers.

Only explicit configuration is accepted. This factory intentionally does not mount dev_preview
or test_login routes and never substitutes a printed/logged email code for SMTP delivery.
"""
import os
from .config import Settings
from .main import create_app
from .adapters import DisabledCodeSender,SmtpCodeSender,smtp_ready

def create_local_app():
    path=os.environ.get('SUPERLIST_AUTH_ENV')
    if not path:raise RuntimeError('Set SUPERLIST_AUTH_ENV to the protected local service configuration')
    s=Settings(_env_file=path)
    if s.dev_test_login or s.environment!='development' or s.public_url not in ('http://127.0.0.1:48020','http://localhost:48020'):
        raise RuntimeError('Local real-auth service requires loopback development settings without test accounts')
    return create_app(s,code_sender=SmtpCodeSender(s) if smtp_ready(s) else DisabledCodeSender())
