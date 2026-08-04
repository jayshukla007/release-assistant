from fastapi import APIRouter, Depends

from .. import database
from ..auth import require_admin

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users/export")
def export_users(role: str = Depends(require_admin)) -> list[dict]:
    """Export user records for the ops team (admin only)."""
    rows = []
    for user in database.USERS.values():
        rows.append(
            {
                "id": user.id,
                "username": user.username,
                "role": user.role,
                "legacy_id": user.legacy_id,
            }
        )
    return rows
