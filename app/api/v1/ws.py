from datetime import datetime, timezone
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import get_settings
from app.core.security import verify_auth_token

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/downloads")
async def downloads_ws(websocket: WebSocket) -> None:
    settings = getattr(websocket.app.state, "settings", get_settings())
    if settings.auth_required:
        token = websocket.query_params.get("token")
        if not verify_auth_token(token, settings):
            await websocket.close(code=1008, reason="Unauthorized")
            return

    ws_manager = websocket.app.state.ws_manager
    dl_manager = websocket.app.state.download_manager
    await ws_manager.connect(websocket)
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "event": "connection.ready",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {"active_downloads": dl_manager.active_count},
                }
            )
        )
        while True:
            text = await websocket.receive_text()
            if text.strip().lower() == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        await ws_manager.disconnect(websocket)
