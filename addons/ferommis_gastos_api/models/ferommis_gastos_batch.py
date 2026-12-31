"""El lote de comprobación (reembolso al colaborador). Secciones 5.2, 5.5 y 10 de CLAUDE.md.

El lote vive en Odoo como UNA línea de extracto bancario por el importe del
reembolso. Al abrirse, todo el importe queda en la cuenta transitoria del diario;
ese saldo es el pendiente que las comprobaciones van cubriendo. Después del corte
de mes (fase 6) el pendiente es el residual del apunte deudor en 107.01.001.
"""

from odoo import _, api, fields, models

LOT_STATES = [
    ("abierto", "Abierto"),
    ("en_deudor", "En deudor"),
    ("conciliado", "Conciliado"),
    ("cerrado", "Cerrado"),
    ("cancelado", "Cancelado"),
]


class FerommisGastosBatch(models.Model):
    _name = "ferommis.gastos.batch"
    _inherit = ["mail.thread"]
    _description = "Lote de comprobación de DataPixel"
    _order = "date desc, id desc"
    _rec_name = "external_id"

    external_id = fields.Char(
        string="Lote DataPixel",
        required=True,
        index=True,
        readonly=True,
        help="Identificador del lote en DataPixel. Clave de idempotencia del lote.",
    )
    client_id = fields.Many2one("ferommis.api.client", readonly=True)
    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(related="company_id.currency_id", readonly=True)

    collaborator_id = fields.Many2one(
        "ferommis.collaborator.map",
        string="Colaborador",
        required=True,
        readonly=True,
        ondelete="restrict",
    )
    partner_id = fields.Many2one(related="statement_line_id.partner_id", string="Contacto")
    journal_id = fields.Many2one(
        "account.journal", string="Diario", required=True, readonly=True, ondelete="restrict"
    )
    date = fields.Date(string="Fecha", required=True, readonly=True)
    periodo_inicio = fields.Date(readonly=True)
    periodo_fin = fields.Date(readonly=True)
    description = fields.Char(string="Descripción", readonly=True)
    amount = fields.Monetary(
        string="Importe", required=True, readonly=True, currency_field="currency_id"
    )

    statement_line_id = fields.Many2one(
        "account.bank.statement.line",
        string="Línea de extracto",
        readonly=True,
        index=True,
        ondelete="restrict",
        copy=False,
    )
    move_name = fields.Char(related="statement_line_id.move_id.name", string="Asiento")

    state = fields.Selection(
        LOT_STATES, string="Estado", default="abierto", required=True, readonly=True,
        tracking=True,
    )
    received_at = fields.Datetime(string="Recibido", readonly=True, default=fields.Datetime.now)

    # Corte de mes (fase 6, sección 5.8).
    cut_date = fields.Date(string="Fecha de corte", readonly=True, copy=False)
    debtor_line_id = fields.Many2one(
        "account.move.line", string="Apunte deudor", readonly=True, copy=False,
        ondelete="restrict",
    )

    amount_pending = fields.Monetary(
        string="Pendiente", compute="_compute_amounts", currency_field="currency_id"
    )
    amount_checked = fields.Monetary(
        string="Comprobado", compute="_compute_amounts", currency_field="currency_id"
    )

    move_ids = fields.One2many("account.move", "ferommis_batch_id", string="Facturas")
    voucher_ids = fields.One2many("ferommis.gastos.voucher", "batch_id", string="Comprobaciones")
    statement_line_ids = fields.One2many(
        "account.bank.statement.line", "ferommis_batch_id", string="Líneas de extracto"
    )
    log_ids = fields.One2many("ferommis.api.log", "batch_id", string="Peticiones")
    move_count = fields.Integer(compute="_compute_move_count")

    _external_id_company_uniq = models.Constraint(
        "UNIQUE(external_id, company_id)", "Ese lote ya existe en esta compañía."
    )
    _statement_line_uniq = models.UniqueIndex(
        "(statement_line_id) WHERE statement_line_id IS NOT NULL",
        "Esa línea de extracto ya pertenece a otro lote.",
    )
    _amount_positive = models.Constraint(
        "CHECK(amount > 0)", "El importe del lote debe ser positivo."
    )

    # ------------------------------------------------------------------
    @api.depends(
        "amount",
        "state",
        "statement_line_id.move_id.line_ids.balance",
        "statement_line_id.move_id.line_ids.account_id",
        "debtor_line_id.amount_residual",
    )
    def _compute_amounts(self):
        for batch in self:
            pending = batch._pending_amount()
            batch.amount_pending = pending
            batch.amount_checked = batch.amount - pending

    def _pending_amount(self):
        """Pendiente del lote, en moneda de la compañía (sección 5.5).

        Antes del corte: saldo de la transitoria de la línea del lote (V2). La línea
        lleva −importe, así que la transitoria queda con cargo = importe.
        Después del corte: residual del apunte deudor en 107.01.001.
        """
        self.ensure_one()
        if self.debtor_line_id:
            return self.debtor_line_id.amount_residual
        if not self.statement_line_id:
            return self.amount
        _liquidity, suspense, _other = self.statement_line_id._seek_for_lines()
        return self.currency_id.round(sum(suspense.mapped("balance")))

    @api.depends("move_ids")
    def _compute_move_count(self):
        for batch in self:
            batch.move_count = len(batch.move_ids)

    # ------------------------------------------------------------------
    def action_view_moves(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Facturas del lote %s", self.external_id),
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("ferommis_batch_id", "=", self.id)],
        }

    def action_view_statement_line(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Asiento del lote %s", self.external_id),
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.statement_line_id.move_id.id,
        }
