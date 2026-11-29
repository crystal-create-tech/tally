from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db_session
from app.logging_config import configure_logging
from app.middleware import RequestContextMiddleware
from app.routers import auth, exception_cases, organizations, shifts, users

configure_logging(settings.log_level)

app = FastAPI(title="Tally")
app.add_middleware(RequestContextMiddleware)
app.include_router(auth.router)
app.include_router(organizations.router)
app.include_router(users.router)
app.include_router(shifts.router)
app.include_router(exception_cases.router)

@app.get("/health")
def health_check(db_session: Session = Depends(get_db_session)):
    db_session.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}