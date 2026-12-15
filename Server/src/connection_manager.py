# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

from typing import Dict
from fastapi import WebSocket

###############################################################################
# SignalR WebSocket Manager
###############################################################################

class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}

    async def connect(self, client_id: str, websocket: WebSocket, subprotocol: str | None = None):
        await websocket.accept(subprotocol=subprotocol)
        self.active_connections[client_id] = websocket

    def disconnect(self, client_id: str):
        if client_id in self.active_connections:
            del self.active_connections[client_id]

    async def send_message(self, client_id: str, step:int, message: str, report_link: str, status: str):
        if client_id in self.active_connections:
            await self.active_connections[client_id].send_json({"step": step, "message": message, "reportLink": report_link, "status": status})

    async def send_message(self, client_id: str, step:int, message: str, status: str):
        if client_id in self.active_connections:
            await self.active_connections[client_id].send_json({"step": step, "message": message, "status": status})

manager = ConnectionManager()