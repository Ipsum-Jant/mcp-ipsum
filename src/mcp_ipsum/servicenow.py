"""Cliente mínimo de la Table API de ServiceNow."""

from __future__ import annotations

from typing import Any

import httpx

from .config import Instance


class ServiceNowError(Exception):
    pass


class ServiceNowClient:
    def __init__(self, instance: Instance, timeout: float = 30.0):
        self.instance = instance
        self._client = httpx.AsyncClient(
            base_url=f"{instance.url}/api/now",
            auth=(instance.user, instance.password),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=timeout,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict:
        try:
            resp = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ServiceNowError(f"No se pudo conectar a {self.instance.url}: {exc}") from exc

        if resp.status_code >= 400:
            detail = resp.text
            try:
                err = resp.json().get("error", {})
                detail = f"{err.get('message', '')} {err.get('detail', '')}".strip() or detail
            except ValueError:
                pass
            hint = {
                401: " (usuario o contraseña incorrectos)",
                403: " (el usuario no tiene permisos sobre esa tabla)",
                404: " (la tabla o el registro no existe)",
            }.get(resp.status_code, "")
            raise ServiceNowError(f"HTTP {resp.status_code}{hint}: {detail[:500]}")
        return resp.json()

    async def query(
        self,
        table: str,
        query: str = "",
        fields: list[str] | None = None,
        limit: int = 10,
        display_value: bool = True,
    ) -> list[dict]:
        params: dict[str, Any] = {
            "sysparm_limit": limit,
            "sysparm_display_value": "true" if display_value else "false",
            "sysparm_exclude_reference_link": "true",
        }
        if query:
            params["sysparm_query"] = query
        if fields:
            params["sysparm_fields"] = ",".join(fields)
        data = await self._request("GET", f"/table/{table}", params=params)
        return data.get("result", [])

    async def create(self, table: str, values: dict[str, Any]) -> dict:
        data = await self._request(
            "POST",
            f"/table/{table}",
            params={"sysparm_display_value": "true", "sysparm_exclude_reference_link": "true"},
            json=values,
        )
        return data.get("result", {})

    async def update(self, table: str, sys_id: str, values: dict[str, Any]) -> dict:
        data = await self._request(
            "PATCH",
            f"/table/{table}/{sys_id}",
            params={"sysparm_display_value": "true", "sysparm_exclude_reference_link": "true"},
            json=values,
        )
        return data.get("result", {})
