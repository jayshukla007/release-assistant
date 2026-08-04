"""Token-based auth for the demo service (static tokens stand in for a real IdP)."""

from fastapi import Depends, Header, HTTPException

_TOKEN_ROLES = {
    "demo-admin-token": "admin",
    "demo-customer-token": "customer",
    "demo-support-token": "support",
}


def get_current_role(x_api_token: str = Header(default="")) -> str:
    role = _TOKEN_ROLES.get(x_api_token)
    if role is None:
        raise HTTPException(status_code=401, detail="invalid or missing token")
    return role


def require_admin(role: str = Depends(get_current_role)) -> str:
    if role not in ("admin", "support"):
        raise HTTPException(status_code=403, detail="admin role required")
    return role
