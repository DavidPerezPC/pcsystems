from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Claves cuyo contenido jamás se guarda en la bitácora: archivos en base64 y
# cualquier credencial que pudiera venir embebida por error.
MASKED_KEYS = {"contenido_base64", "xml_base64", "pdf_base64", "api_key", "secret", "password"}


class FerommisApiLog(models.Model):
    _name = "ferommis.api.log"
    _description = "Bitácora de peticiones de la API de gastos"
    _order = "create_date desc, id desc"
    _rec_name = "request_id"

    client_id = fields.Many2one("ferommis.api.client", index=True, ondelete="restrict")
    request_id = fields.Char(index=True, readonly=True)
    endpoint = fields.Char(readonly=True)
    method = fields.Char(readonly=True)
    idempotency_key = fields.Char(index=True, readonly=True)
    remote_ip = fields.Char(readonly=True)
    request_body = fields.Text(readonly=True)
    response_body = fields.Text(readonly=True)
    status_code = fields.Integer(readonly=True)
    error_code = fields.Char(index=True, readonly=True)
    duration_ms = fields.Integer(readonly=True)
    batch_id = fields.Many2one("ferommis.gastos.batch", readonly=True, ondelete="set null")

    # El índice parcial es lo que de verdad cierra la ventana de concurrencia: dos
    # peticiones simultáneas con la misma clave no pueden crear dos renglones. Se
    # limita a las filas con clave para que los errores (que la guardan en nulo)
    # no compitan entre sí.
    _idempotency_uniq = models.UniqueIndex(
        "(client_id, idempotency_key) WHERE idempotency_key IS NOT NULL",
        "Ya existe una petición con esa clave de idempotencia para este cliente.",
    )

    # ------------------------------------------------------------------
    # Inmutabilidad
    # ------------------------------------------------------------------
    def write(self, vals):
        """La bitácora es de auditoría: sólo el sistema la completa al cerrar la petición."""
        if not self.env.su and not self.env.user._is_system():
            raise UserError(_("La bitácora de peticiones no se puede modificar."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and not self.env.user._is_system():
            raise UserError(_("La bitácora de peticiones no se puede eliminar."))
        return super().unlink()

    # ------------------------------------------------------------------
    # Enmascarado
    # ------------------------------------------------------------------
    @api.model
    def _mask(self, value):
        """Sustituye el contenido de los campos sensibles por su tamaño.

        Recorre diccionarios y listas en profundidad. Se aplica antes de guardar, de
        modo que el contenido sensible nunca llega a la base.
        """
        if isinstance(value, dict):
            masked = {}
            for key, item in value.items():
                if key in MASKED_KEYS and isinstance(item, str):
                    masked[key] = "<omitido, %d bytes>" % len(item)
                else:
                    masked[key] = self._mask(item)
            return masked
        if isinstance(value, list):
            return [self._mask(item) for item in value]
        return value

    # ------------------------------------------------------------------
    # Purga
    # ------------------------------------------------------------------
    @api.model
    def _cron_purge(self, months=24):
        """Elimina la bitácora anterior al periodo de conservación acordado."""
        limit = fields.Datetime.subtract(fields.Datetime.now(), days=30 * months)
        stale = self.sudo().search([("create_date", "<", limit)])
        count = len(stale)
        stale.unlink()
        return count
