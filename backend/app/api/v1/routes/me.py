"""The signed-in user: profile, password, company picker."""

from __future__ import annotations

from fastapi import APIRouter, status
from fastapi.responses import Response

from app.api.deps import PrincipalDep, SessionFactoryDep, UserDb
from app.core.errors import NotFound, error_responses
from app.repositories import users
from app.schemas.auth import ChangePasswordRequest, UserRead
from app.schemas.company import MembershipRead
from app.services import auth_service, company_service

router = APIRouter(prefix="/me", tags=["me"])


@router.get("", response_model=UserRead, summary="Current user",
            responses=error_responses(401))
def read_me(db: UserDb, principal: PrincipalDep) -> UserRead:
    user = users.get(db, principal.user_id)
    if user is None:  # pragma: no cover - the active session guarantees the user exists
        raise NotFound()
    return UserRead.model_validate(user)


@router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change password",
    description=(
        "Verifies the current password, stores the new one and revokes every other login "
        "session of the user. Repeated wrong current passwords are rate-limited (429)."
    ),
    responses=error_responses(401, 403, 422, 429),
)
def change_password(body: ChangePasswordRequest, principal: PrincipalDep,
                    session_factory: SessionFactoryDep) -> Response:
    auth_service.change_password(
        user_id=principal.user_id, session_id=principal.session_id,
        current_password=body.current_password.get_secret_value(),
        new_password=body.new_password.get_secret_value(),
        session_factory=session_factory,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/companies", response_model=list[MembershipRead], summary="My companies",
            description="Companies the user belongs to (company picker), including disabled memberships.",
            responses=error_responses(401))
def my_companies(db: UserDb, principal: PrincipalDep) -> list[MembershipRead]:
    return company_service.list_my_companies(db, principal.user_id)
