import hashlib
import hmac
from datetime import datetime, timedelta

MAX_FAILED_LOGINS = 5
# Far too low for a real shop. The only password here is public, and checks log in often.
HASH_ROUNDS = 1_000

# The only account. Its password is shown on the login page.
USERS = {
    "demo@lantern.example": {
        "name": "Asha",
        "salt": "lantern",
        "password_hash": "8738dc95f75707ead2ad659789586aa187401c3718c7bba2d080b718c91b7f07",
    }
}


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), HASH_ROUNDS).hex()


def log_in(session: dict, email: str, password: str, now: datetime) -> str | None:
    """Sign the session in, or return the reason it was refused."""
    if session.get("failed_logins", 0) >= MAX_FAILED_LOGINS:
        return "Too many attempts. Please try again later."
    email = email.strip().lower()
    user = USERS.get(email)
    if user is None or not hmac.compare_digest(
        hash_password(password, user["salt"]), user["password_hash"]
    ):
        session["failed_logins"] = session.get("failed_logins", 0) + 1
        return "Email or password is incorrect."
    session["email"] = email
    session["last_seen"] = now.isoformat()
    session["failed_logins"] = 0
    return None


def log_out(session: dict) -> None:
    session["email"] = None
    session["last_seen"] = None


def current_user(session: dict, now: datetime, session_minutes: int) -> dict | None:
    if not session["email"]:
        return None
    idle = now - datetime.fromisoformat(session["last_seen"])
    if idle > timedelta(minutes=session_minutes):
        log_out(session)
        return None
    session["last_seen"] = now.isoformat()
    return {"email": session["email"], "name": USERS[session["email"]]["name"]}
