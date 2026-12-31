import hashlib
import hmac
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import UserError


def sha256_hex(value):
    """Hash hexadecimal de una credencial."""
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


class FerommisApiClient(models.Model):
    _name = "ferommis.api.client"
    _inherit = ["mail.thread"]
    _description = "Cliente de la API de gastos FEROMMIS"
    _order = "name"

    name = fields.Char(required=True, tracking=True)
    partner_id = fields.Many2one("res.partner", string="Proveedor", tracking=True)
    user_id = fields.Many2one(
        "res.users",
        string="Usuario técnico",
        required=True,
        tracking=True,
        help="Usuario con el que se ejecutan las peticiones de este cliente. "
        "Debe pertenecer al grupo de integración y no tener acceso al backend.",
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    active = fields.Boolean(default=True, tracking=True)

    # La API key sí se puede guardar como hash: la comparación es directa.
    api_key_hash = fields.Char(readonly=True, copy=False, groups="base.group_system")
    api_key_prefix = fields.Char(
        readonly=True,
        copy=False,
        help="Primeros ocho caracteres de la API key, para identificarla sin revelarla.",
    )
    # El secreto HMAC NO puede guardarse como hash: para validar la firma hay que
    # recalcular HMAC(secreto, cuerpo), lo que exige el valor original. Se guarda en
    # claro, restringido al grupo de administración de sistemas y nunca expuesto por
    # la API ni por la bitácora. Si se requiere cifrado en reposo, va a nivel de la
    # base de datos o del sistema de archivos, no de este campo.
    secret = fields.Char(readonly=True, copy=False, groups="base.group_system")

    allowed_ips = fields.Char(
        string="IPs autorizadas",
        help="Lista separada por comas. Vacío desactiva la restricción: "
        "sólo aceptable en el ambiente de pruebas.",
    )
    rate_limit_per_min = fields.Integer(
        string="Peticiones por minuto", default=120, required=True
    )
    last_call_at = fields.Datetime(readonly=True, copy=False)
    log_ids = fields.One2many("ferommis.api.log", "client_id", string="Bitácora")
    log_count = fields.Integer(compute="_compute_log_count")

    _api_key_prefix_uniq = models.Constraint(
        "UNIQUE(api_key_prefix)", "Ya existe un cliente con ese prefijo de API key."
    )

    @api.depends("log_ids")
    def _compute_log_count(self):
        data = self.env["ferommis.api.log"]._read_group(
            [("client_id", "in", self.ids)], groupby=["client_id"], aggregates=["__count"]
        )
        mapped = {client.id: count for client, count in data}
        for record in self:
            record.log_count = mapped.get(record.id, 0)

    def action_regenerate_credentials(self):
        """Genera API key y secreto nuevos y los muestra una sola vez."""
        self.ensure_one()
        api_key = secrets.token_urlsafe(32)
        secret = secrets.token_urlsafe(32)
        self.sudo().write(
            {
                "api_key_hash": sha256_hex(api_key),
                "api_key_prefix": api_key[:8],
                "secret": secret,
            }
        )
        self.message_post(
            body=_("Se generaron credenciales nuevas. Las anteriores dejaron de funcionar.")
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Credenciales generadas"),
                "message": _(
                    "API Key: %(key)s — Secreto HMAC: %(secret)s. "
                    "Cópielas ahora y entréguelas por un canal seguro: "
                    "la API key no se volverá a mostrar.",
                    key=api_key,
                    secret=secret,
                ),
                "sticky": True,
                "type": "warning",
            },
        }

    def action_view_logs(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Bitácora de %s", self.name),
            "res_model": "ferommis.api.log",
            "view_mode": "list,form",
            "domain": [("client_id", "=", self.id)],
        }

    # ------------------------------------------------------------------
    # Resolución de credenciales
    # ------------------------------------------------------------------
    @api.model
    def _find_by_api_key(self, api_key):
        """Devuelve el cliente activo cuya API key coincide, o un recordset vacío."""
        if not api_key:
            return self.browse()
        digest = sha256_hex(api_key)
        # El prefijo acota la búsqueda; la comparación real es sobre el hash completo,
        # en tiempo constante.
        # active_test=False: un cliente archivado debe resolverse para responder
        # AUTH_002 y no AUTH_001. sudo() porque quien llama aún no está autenticado.
        candidates = (
            self.sudo()
            .with_context(active_test=False)
            .search([("api_key_prefix", "=", api_key[:8])])
        )
        for candidate in candidates:
            if hmac.compare_digest(candidate.api_key_hash or "", digest):
                return candidate
        return self.browse()

    def _compute_signature(self, timestamp, raw_body):
        """Firma esperada para (timestamp, cuerpo), en hexadecimal.

        raw_body son los bytes tal como llegaron: no se reserializa el JSON, porque
        cualquier diferencia de espacios u orden de claves cambiaría la firma.
        """
        self.ensure_one()
        secret = (self.sudo().secret or "").encode("utf-8")
        payload = f"{timestamp}.".encode("utf-8") + (raw_body or b"")
        return hmac.new(secret, payload, hashlib.sha256).hexdigest()

    def _check_signature(self, timestamp, raw_body, signature):
        """Valida la firma recibida en tiempo constante."""
        self.ensure_one()
        expected = self._compute_signature(timestamp, raw_body)
        return hmac.compare_digest(expected, (signature or "").strip().lower())

    def _assert_configured(self):
        self.ensure_one()
        if not self.sudo().api_key_hash or not self.sudo().secret:
            raise UserError(_("El cliente %s no tiene credenciales generadas.", self.name))
