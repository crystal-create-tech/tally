from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db_session
from app.models import User
from app.schemas import TokenResponse, normalize_email
from app.security import DUMMY_PASSWORD_HASH, create_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/login", response_model=TokenResponse)
def login(
    login_form: OAuth2PasswordRequestForm = Depends(),
    db_session: Session = Depends(get_db_session),
):
    matching_user = db_session.scalars(
        select(User).where(User.email == normalize_email(login_form.username))
    ).one_or_none()
    password_hash_to_check = matching_user.password_hash if matching_user else DUMMY_PASSWORD_HASH
    password_matches = verify_password(login_form.password, password_hash_to_check)
    if matching_user is None or not password_matches:
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(matching_user.id))