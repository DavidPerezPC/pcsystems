"""Rutas de la API de gastos FEROMMIS. Sección 6 de CLAUDE.md.

Se usa `type='http'` y no `type='jsonrpc'`: el tipo JSON-RPC impone su propia
envoltura y no permite fijar el código HTTP de respuesta, que aquí es parte del
contrato con DataPixel.

`readonly=False` en TODAS las rutas: en Odoo 19 una ruta `auth='none'` corre por
omisión en un cursor de sólo lectura, y aquí hasta un GET escribe la bitácora (de la
que depende el límite de peticiones).
"""

from odoo import _, http
from odoo.http import request

from ..services.catalog import CatalogService
from ..services.lot_service import LotService
from ..services.voucher_service import VoucherService
from .auth import ApiError, ferommis_api_endpoint

BASE = "/api/v1/ferommis"

ROUTE = {
    "type": "http",
    "auth": "none",
    "csrf": False,
    "save_session": False,
    "readonly": False,
}


class FerommisGastosApi(http.Controller):

    # ------------------------------------------------------------------
    # Salud y catálogos
    # ------------------------------------------------------------------
    @http.route(f"{BASE}/salud", methods=["GET"], **ROUTE)
    @ferommis_api_endpoint()
    def salud(self, payload=None, client=None, **kwargs):
        """Prueba de vida: confirma credenciales, versión y compañía."""
        module = (
            request.env["ir.module.module"]
            .sudo()
            .search([("name", "=", "ferommis_gastos_api")], limit=1)
        )
        return {
            "status": "ok",
            "modulo": "ferommis_gastos_api",
            "version": module.latest_version or module.installed_version or "desconocida",
            "cliente": client.name,
            "compania": client.company_id.name,
            "rfc": client.company_id.vat or "",
        }, []

    @http.route(f"{BASE}/catalogos", methods=["GET"], **ROUTE)
    @ferommis_api_endpoint()
    def catalogos(self, payload=None, client=None, desde=None, **kwargs):
        """Productos publicados y catálogos de apoyo (6.7). `?desde=` sincroniza cambios."""
        return CatalogService(request.env, client).build(desde=desde)

    # ------------------------------------------------------------------
    # Lotes
    # ------------------------------------------------------------------
    @http.route(f"{BASE}/lotes", methods=["POST"], **ROUTE)
    @ferommis_api_endpoint(requires_idempotency=True)
    def lote_abrir(self, payload=None, client=None, **kwargs):
        """Abre un lote: crea su línea de extracto con el importe en la transitoria (6.1)."""
        return LotService(request.env, client).open(payload)

    @http.route(f"{BASE}/lotes/<string:lote>", methods=["GET"], **ROUTE)
    @ferommis_api_endpoint()
    def lote_detalle(self, lote=None, payload=None, client=None, **kwargs):
        """Estado del lote: importe, comprobado, pendiente y comprobaciones (6.3)."""
        return LotService(request.env, client).get(lote)

    @http.route(f"{BASE}/lotes/<string:lote>/comprobaciones", methods=["POST"], **ROUTE)
    @ferommis_api_endpoint(requires_idempotency=True)
    def comprobacion_agregar(self, lote=None, payload=None, client=None, **kwargs):
        """Agrega una comprobación al lote (6.2): factura, no deducible o depósito."""
        return VoucherService(request.env, client).add(lote, payload)

    # ------------------------------------------------------------------
    # Pendientes de fase: responden SRV_002 para que DataPixel vea el contrato.
    # ------------------------------------------------------------------

    @http.route(f"{BASE}/lotes/<string:lote>/cierre", methods=["POST"], **ROUTE)
    @ferommis_api_endpoint(requires_idempotency=True)
    def lote_cierre(self, lote=None, payload=None, client=None, **kwargs):
        """Cierra un lote con pendiente 0 (6.4). Fase 6."""
        raise ApiError("SRV_002", _("El cierre de lotes se entrega en la fase 6."), ref=lote)

    @http.route(f"{BASE}/lotes/<string:lote>/corte", methods=["POST"], **ROUTE)
    @ferommis_api_endpoint(requires_idempotency=True)
    def lote_corte(self, lote=None, payload=None, client=None, **kwargs):
        """Corte de mes contra Funcionarios y Empleados (6.5). Fase 6."""
        raise ApiError("SRV_002", _("El corte de mes se entrega en la fase 6."), ref=lote)

    @http.route(
        f"{BASE}/lotes/<string:lote>/comprobaciones/<string:comprobacion>/reversion",
        methods=["POST"],
        **ROUTE,
    )
    @ferommis_api_endpoint(requires_idempotency=True)
    def comprobacion_reversion(self, lote=None, comprobacion=None, payload=None, client=None,
                               **kwargs):
        """Revierte una comprobación (6.6). Fase 7."""
        raise ApiError("SRV_002", _("La reversión se entrega en la fase 7."), ref=comprobacion)
