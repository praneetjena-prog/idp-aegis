"""
AEGIS Security & Cryptographic Authentication Utilities.
Uses Python standard library (hmac, hashlib, base64, secrets) for zero-dependency
JWT HS256 verification, signed OAuth state validation, and constant-time secret checks.
Supports fallback verification against Supabase Auth /auth/v1/user when asymmetric
tokens are issued and SUPABASE_URL is configured.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.request

# Ephemeral per-process fallback secret ensures unsigned/forged tokens (e.g. ".signature")
# ALWAYS fail verification when no explicit JWT secret is configured in environment.
_EPHEMERAL_FALLBACK_SECRET = secrets.token_hex(32)

# Bounded short-lived cache for verified remote Supabase JWTs: {sha256_token: (expires_at, claims)}
_REMOTE_TOKEN_CACHE = {}
_REMOTE_CACHE_MAX = 256
_REMOTE_CACHE_TTL_SECONDS = 60


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def get_jwt_secret(app_config=None) -> str:
    if app_config and app_config.get("JWT_SECRET"):
        return str(app_config["JWT_SECRET"])
    env_secret = (
        os.environ.get("SUPABASE_JWT_SECRET")
        or os.environ.get("AEGIS_JWT_SECRET")
        or ""
    ).strip()
    return env_secret if env_secret else _EPHEMERAL_FALLBACK_SECRET


def get_admin_secret(app_config=None) -> str:
    if app_config and app_config.get("ADMIN_SECRET"):
        return str(app_config["ADMIN_SECRET"])
    return (os.environ.get("AEGIS_ADMIN_SECRET") or "").strip()


def is_valid_admin_secret(header_value: str, app_config=None) -> bool:
    configured = get_admin_secret(app_config)
    provided = (header_value or "").strip()
    if not configured or not provided:
        return False
    return hmac.compare_digest(configured, provided)


def create_hs256_jwt(claims: dict, secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def _verify_via_supabase_auth(token: str) -> dict | None:
    sb_url = (os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL") or "").strip().rstrip("/")
    sb_key = (
        os.environ.get("SUPABASE_ANON_KEY")
        or os.environ.get("VITE_SUPABASE_PUBLISHABLE_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or ""
    ).strip()
    if not sb_url or not sb_key:
        return None

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.time()
    cached = _REMOTE_TOKEN_CACHE.get(token_hash)
    if cached and cached[0] > now:
        return cached[1]

    try:
        req = urllib.request.Request(
            f"{sb_url}/auth/v1/user",
            headers={
                "Authorization": f"Bearer {token}",
                "apikey": sb_key,
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            if resp.status != 200:
                return None
            user_data = json.loads(resp.read().decode("utf-8"))
            uid = user_data.get("id")
            if not uid:
                return None
            claims = {
                "sub": uid,
                "email": user_data.get("email"),
                "role": user_data.get("role"),
                "verified_by": "supabase_auth_api",
            }
            if len(_REMOTE_TOKEN_CACHE) >= _REMOTE_CACHE_MAX:
                _REMOTE_TOKEN_CACHE.clear()
            _REMOTE_TOKEN_CACHE[token_hash] = (now + _REMOTE_CACHE_TTL_SECONDS, claims)
            return claims
    except Exception:
        return None


def verify_jwt_token(token: str, app_config=None) -> dict | None:
    """
    Validates a JWT bearer token strictly:
    - Requires 3 dot-separated sections (header.payload.signature)
    - Rejects alg='none' and empty signatures
    - Verifies exp timestamp if present
    - Verifies HS256 HMAC signature against SUPABASE_JWT_SECRET / AEGIS_JWT_SECRET / app_config['JWT_SECRET']
    - Falls back to live Supabase /auth/v1/user check only when SUPABASE_URL is configured
    """
    if not token or not isinstance(token, str):
        return None

    parts = token.strip().split(".")
    if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
        return None

    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        claims = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    except Exception:
        return None

    if not isinstance(header, dict) or not isinstance(claims, dict):
        return None

    alg = str(header.get("alg") or "").upper()
    if not alg or alg == "NONE":
        return None

    exp = claims.get("exp")
    if exp is not None:
        try:
            if time.time() > float(exp):
                return None
        except (TypeError, ValueError):
            return None

    nbf = claims.get("nbf")
    if nbf is not None:
        try:
            if time.time() < float(nbf) - 5:
                return None
        except (TypeError, ValueError):
            return None

    if alg == "HS256":
        secret = get_jwt_secret(app_config)
        signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
        expected_sig = _b64url_encode(
            hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        )
        if hmac.compare_digest(expected_sig, parts[2]):
            return claims

    # If HS256 secret is unset/mismatched or asymmetric alg (RS256/ES256) used by Supabase Auth
    if app_config and app_config.get("TESTING"):
        return None
    return _verify_via_supabase_auth(token)


def load_local_env(root_dir=None):
    """
    Zero-dependency .env / .env.local loader for local backend execution.
    Uses os.environ.setdefault so explicit shell/test environment variables always win.
    """
    base = root_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for fname in (".env", ".env.local", os.path.join("backend", ".env")):
        fpath = os.path.join(base, fname)
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip()
                    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                        val = val[1:-1]
                    if key and key not in os.environ and val:
                        os.environ[key] = val
        except Exception:
            pass


def build_supabase_headers(api_key: str, extra=None) -> dict:
    """
    Builds Supabase REST headers safely for both legacy JWT keys (eyJ...)
    and modern opaque sb_publishable_ / sb_secret_ keys.
    """
    headers = {"apikey": api_key}
    if api_key and not api_key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {api_key}"
    if extra:
        headers.update(extra)
    return headers


def sign_oauth_state(payload: dict, app_config=None) -> str:
    secret = get_jwt_secret(app_config)
    raw_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), raw_b64.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{raw_b64}.{sig}"


def verify_oauth_state(state_str: str, app_config=None) -> dict | None:
    if not state_str or "." not in state_str:
        return None
    raw_b64, sig = state_str.rsplit(".", 1)
    secret = get_jwt_secret(app_config)
    expected = _b64url_encode(
        hmac.new(secret.encode("utf-8"), raw_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        data = json.loads(_b64url_decode(raw_b64).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    redirect_target = str(data.get("redirect") or "/#maintenance-calendar")
    # Prevent open-redirect abuse: allow only same-origin relative paths
    if not redirect_target.startswith("/") or redirect_target.startswith("//"):
        redirect_target = "/#maintenance-calendar"
    data["redirect"] = redirect_target
    return data
