from typing import cast

from fastapi import APIRouter, Request, Response

from relay.infrastructure.app_update import AppUpdate

router = APIRouter(tags=["Phone apps"])


@router.get("/app-update")
async def app_update(request: Request, response: Response) -> dict[str, object]:
    """Public, like the release page it points to: the phone app version to
    install, null until a few minutes after a deploy. The phones ask about
    every 15 minutes and update themselves without anyone tapping."""
    update = cast(AppUpdate, request.app.state.app_update)
    response.headers["Cache-Control"] = "no-store"
    return update.announce()
