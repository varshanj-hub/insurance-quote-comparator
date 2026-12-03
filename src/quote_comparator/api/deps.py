"""FastAPI dependencies: container injection and (demo) identity.

Identity comes from X-User / X-Role headers. This is deliberately simple for the demo; production would put an
identity provider (OIDC/SSO) in front and map its claims to these roles.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException

from quote_comparator.bootstrap import Container, get_container
from quote_comparator.governance import User

ContainerDep = Annotated[Container, Depends(get_container)]


def current_user(
    x_user: Annotated[str | None, Header()] = None,
    x_role: Annotated[str | None, Header()] = None,
) -> User:
    name = (x_user or "demo.reviewer").strip()
    role = (x_role or "reviewer").strip().lower()
    if role not in ("reviewer", "approver", "admin"):
        raise HTTPException(status_code=403, detail=f"Unknown role '{role}'")
    return User(name=name, role=role)  # type: ignore[arg-type]


UserDep = Annotated[User, Depends(current_user)]
