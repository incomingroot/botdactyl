#!/usr/bin/env python3
"""OpenAPI 3.0.3 specification for BotDactyl REST API v1."""

from __future__ import annotations

from typing import Any


def build_openapi_spec(version: str = "1.0.0") -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "BotDactyl REST API",
            "version": version,
            "description": "Scoped Bearer-token REST API for managing Python bot containers, VPS metrics, and backups.",
        },
        "servers": [{"url": "/"}],
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "bd_<token>",
                }
            }
        },
        "security": [{"bearerAuth": []}],
        "paths": {
            "/api/v1/vps": {
                "get": {
                    "summary": "Get current VPS snapshot",
                    "description": "Requires scope: vps:read",
                    "responses": {"200": {"description": "VPS telemetry snapshot"}},
                }
            },
            "/api/v1/instances": {
                "get": {
                    "summary": "List accessible bot containers",
                    "description": "Requires scope: instances:read",
                    "responses": {"200": {"description": "List of containers"}},
                },
                "post": {
                    "summary": "Create a new bot container",
                    "description": "Requires scope: instances:write",
                    "responses": {"200": {"description": "Created container"}},
                },
            },
            "/api/v1/instances/{id}": {
                "get": {
                    "summary": "Get container details",
                    "description": "Requires scope: instances:read",
                    "responses": {"200": {"description": "Container state"}},
                },
                "patch": {
                    "summary": "Update container settings/limits",
                    "description": "Requires scope: instances:write",
                    "responses": {"200": {"description": "Updated container"}},
                },
                "delete": {
                    "summary": "Delete container",
                    "description": "Requires scope: instances:write",
                    "responses": {"200": {"description": "Deleted"}},
                },
            },
            "/api/v1/instances/{id}/{action}": {
                "post": {
                    "summary": "Control container power (start|stop|restart|kill)",
                    "description": "Requires scope: instances:control",
                    "parameters": [
                        {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                        {
                            "name": "action",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "enum": ["start", "stop", "restart", "kill"]},
                        },
                    ],
                    "responses": {"200": {"description": "Updated container state"}},
                }
            },
            "/api/v1/instances/{id}/logs": {
                "get": {
                    "summary": "Fetch scrubbed container logs",
                    "description": "Requires scope: instances:read",
                    "parameters": [
                        {"name": "tail", "in": "query", "schema": {"type": "integer", "default": 200}},
                        {"name": "level", "in": "query", "schema": {"type": "string", "enum": ["ALL", "DEBUG", "INFO", "WARN", "ERROR"]}},
                    ],
                    "responses": {"200": {"description": "Log lines"}},
                }
            },
            "/api/v1/backups": {
                "get": {
                    "summary": "List backups",
                    "description": "Requires scope: backups:read (admin only)",
                    "responses": {"200": {"description": "Backup entries"}},
                },
                "post": {
                    "summary": "Create backup",
                    "description": "Requires scope: backups:write (admin only)",
                    "responses": {"200": {"description": "Created backup record"}},
                },
            },
        },
    }
